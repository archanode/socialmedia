"""
Running one pipeline stage as one agent session (REQ-030, REQ-031, REQ-009).

Contract -- read this before calling
-------------------------------------
`run_agent_stage` OWNS the terminal transition of the stage it is given. It calls
`complete_stage` on success and `fail_stage` on every other outcome, and it
returns the validated output or `None`. It is therefore a stage DRIVER, not a
body to register in `STAGE_REGISTRY`: `resume_run` completes whatever its body
returns, so calling this from inside a registered body would transition the same
stage twice -- marking a dead-lettered stage 'completed', or writing a second
dead_letter row for one fault. The caller must have already claimed the stage.

Why every non-success outcome is a stage failure and never an exception
------------------------------------------------------------------------
REQ-030's substance is that `error_max_structured_output_retries` -- the SDK
giving up after retrying to produce schema-conforming JSON -- is an ordinary,
expected outcome of asking a language model for structured data. Letting it raise
would take down the scheduler process, and with it every other asset's pipeline,
over one stage that produced bad JSON. So it lands in `dead_letter` with the
stage marked failed and the run left resumable: an operator fixes the cause and
re-drives the run without redoing the stages that already succeeded.

The same reasoning covers three outcomes the SDK does not label as errors at all:
a `success` result with an empty `structured_output`, one that fails Pydantic
validation, and a stream that ends with no `ResultMessage` because the transport
died. All three look like success from a distance, which is what makes them worth
routing explicitly rather than falling through to a happy path.

Why the session id is fingerprinted rather than logged (REQ-031)
-----------------------------------------------------------------
There is a genuine tension in the plan here and it is resolved deliberately.
The forensic log wants session attribution (the repudiation control: "which
agent session did this"). REQ-031 wants no session id persisted beyond the
stage, and the plan's own behaviour clause requires that no ops table contain a
session-id-shaped value.

Writing the raw id would satisfy the first and break the other two. So what is
logged is `sha256(session_id)[:16]`: two events from the same session still
correlate, and the value is structurally useless for `resume` -- you cannot hand
a fingerprint to the SDK. Correlation without a resumable handle is exactly the
part worth keeping, and the part worth discarding is the part that tempts
somebody to resume a week-old session.

Async, and the sync bridge
---------------------------
`claude_agent_sdk.query` is an async iterator, so this is a coroutine. The DB
calls inside it are the ordinary blocking psycopg ones -- deliberately, because
D-04 puts exactly one orchestrator process here and the state machine around it
is synchronous. `run_agent_stage_sync` is the bridge for the scheduler's thread.
"""

from __future__ import annotations

import hashlib
from typing import Any, Callable, Iterable

import psycopg
from claude_agent_sdk import ResultMessage, SystemMessage
from pydantic import BaseModel, ValidationError

from agents.options import build_agent_options
from agents.schemas import json_schema
from db.client import log_event
from orchestrator.state_machine import complete_stage, fail_stage

# Truncated to 16 hex chars: collision-free at any volume this system will ever
# see, and short enough that nobody mistakes it for an identifier the SDK would
# accept.
_FINGERPRINT_CHARS = 16


def session_fingerprint(session_id: str) -> str:
    """A stable, irreversible correlation handle for one agent session."""
    return hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:_FINGERPRINT_CHARS]


def _default_query_fn() -> Callable[..., Any]:
    # Imported lazily so that importing this module does not require the Claude
    # Code CLI to be present -- tests inject `query_fn` and never touch it.
    from claude_agent_sdk import query

    return query


def _route_failure(
    conn: psycopg.Connection,
    run_id: int,
    stage_id: int,
    *,
    reason: str,
    subtype: str | None,
    **extra: Any,
) -> None:
    """
    Write the dead letter and mark the stage failed.

    The payload is assembled field by field on purpose. `ResultMessage` carries
    a `session_id`, so dumping the message wholesale -- the obvious shortcut --
    would persist a session id in `dead_letter`, breaking REQ-031 through the
    back door of an error path nobody reviews.
    """
    payload: dict[str, Any] = {
        "error": f"{reason}: {subtype}" if subtype else reason,
        "reason": reason,
        "subtype": subtype,
        "run_id": run_id,
        "stage_id": stage_id,
        "requirement": "REQ-030",
        **extra,
    }
    fail_stage(conn, stage_id, payload)
    log_event(
        conn,
        "agent.stage.dead_lettered",
        run_id=run_id,
        stage_id=stage_id,
        reason=reason,
        subtype=subtype,
    )


async def run_agent_stage(
    conn: psycopg.Connection,
    run_id: int,
    stage_id: int,
    prompt: str,
    schema: type[BaseModel],
    *,
    query_fn: Callable[..., Any] | None = None,
    max_budget_usd: float | None = None,
    extra_allowed: Iterable[str] = (),
    system_prompt: str | None = None,
) -> BaseModel | None:
    """
    Drive one stage as one fresh agent session. Returns the validated output,
    or None if the stage was failed and dead-lettered.

    Never raises for an agent-side outcome. A raise from here would mean a bug in
    this module, not a bad answer from a model.
    """
    query_fn = query_fn or _default_query_fn()

    options = build_agent_options(
        output_schema=json_schema(schema),
        max_budget_usd=max_budget_usd,
        extra_allowed=extra_allowed,
        system_prompt=system_prompt,
    )

    result: ResultMessage | None = None
    try:
        async for message in query_fn(prompt=prompt, options=options):
            if isinstance(message, SystemMessage) and message.subtype == "init":
                # Read, fingerprinted, logged, dropped. The raw value is a local
                # that dies with this frame -- there is deliberately nowhere in
                # this module for it to be stored.
                raw_session_id = message.data.get("session_id")
                if raw_session_id:
                    log_event(
                        conn,
                        "agent.session.started",
                        run_id=run_id,
                        stage_id=stage_id,
                        session_fingerprint=session_fingerprint(raw_session_id),
                    )
            elif isinstance(message, ResultMessage):
                result = message
    except Exception as exc:
        _route_failure(
            conn,
            run_id,
            stage_id,
            reason="transport_error",
            subtype=None,
            exception=f"{type(exc).__name__}: {exc}",
        )
        return None

    if result is None:
        # The stream ended without a verdict. Silence is not success: leaving
        # this unrouted parks the stage in 'running' until the reaper notices.
        _route_failure(
            conn, run_id, stage_id, reason="no_result_message", subtype=None
        )
        return None

    if result.subtype != "success":
        # REQ-030's named case, plus max_turns / max_budget / execution errors,
        # which all mean the same thing here: no trustworthy output.
        _route_failure(
            conn,
            run_id,
            stage_id,
            reason="agent_result_error",
            subtype=result.subtype,
            cost_usd=result.total_cost_usd,
            num_turns=result.num_turns,
        )
        return None

    if not result.structured_output:
        _route_failure(
            conn,
            run_id,
            stage_id,
            reason="empty_structured_output",
            subtype=result.subtype,
            cost_usd=result.total_cost_usd,
        )
        return None

    try:
        output = schema.model_validate(result.structured_output)
    except ValidationError as exc:
        _route_failure(
            conn,
            run_id,
            stage_id,
            reason="schema_validation_failed",
            subtype=result.subtype,
            schema=schema.__name__,
            # errors(), not str(exc): a structured list survives a JSONB round
            # trip legibly, and an operator reading dead_letter wants the field
            # names, not a formatted paragraph.
            validation_errors=exc.errors(include_url=False),
        )
        return None

    complete_stage(conn, stage_id, output.model_dump(mode="json"))
    return output


def run_agent_stage_sync(*args: Any, **kwargs: Any) -> BaseModel | None:
    """
    Blocking bridge for the synchronous scheduler thread.

    `asyncio.run` rather than a reused loop: one stage is one session is one
    loop, which keeps the REQ-031 boundary true at the runtime level too --
    there is no long-lived loop for a session to survive in.
    """
    import asyncio

    return asyncio.run(run_agent_stage(*args, **kwargs))
