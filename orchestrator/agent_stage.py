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
import logging
from typing import Any, Callable, Iterable

import psycopg
from claude_agent_sdk import ResultError, ResultMessage, SystemMessage
from pydantic import BaseModel, ValidationError

from agents.options import build_agent_options
from agents.schemas import json_schema
from db.client import log_event
from orchestrator.state_machine import complete_stage, fail_stage

logger = logging.getLogger(__name__)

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


class AgentStageFailed(RuntimeError):
    """
    A stage driven with `owns_transition=False` produced no usable output.

    Carries the same `payload` dict that would otherwise have gone straight to
    `dead_letter`, so the forensics survive the hand-off. See the
    `owns_transition` section of `run_agent_stage`'s docstring for why this
    exists and when it is the correct behaviour.
    """

    def __init__(self, message: str, *, payload: dict[str, Any]) -> None:
        super().__init__(message)
        self.payload = payload


def _failure_payload(
    run_id: int,
    stage_id: int,
    *,
    reason: str,
    subtype: str | None,
    **extra: Any,
) -> dict[str, Any]:
    """
    Assemble the dead-letter payload for one non-success outcome.

    Field by field on purpose. `ResultMessage` carries a `session_id`, so
    dumping the message wholesale -- the obvious shortcut -- would persist a
    session id in `dead_letter`, breaking REQ-031 through the back door of an
    error path nobody reviews.
    """
    return {
        "error": f"{reason}: {subtype}" if subtype else reason,
        "reason": reason,
        "subtype": subtype,
        "run_id": run_id,
        "stage_id": stage_id,
        "requirement": "REQ-030",
        **extra,
    }


def _route_failure(
    conn: psycopg.Connection,
    run_id: int,
    stage_id: int,
    *,
    reason: str,
    subtype: str | None,
    **extra: Any,
) -> None:
    """Write the dead letter and mark the stage failed."""
    payload = _failure_payload(
        run_id, stage_id, reason=reason, subtype=subtype, **extra
    )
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
    model: str | None = None,
    on_cost: Callable[[float | None], None] | None = None,
    owns_transition: bool = True,
) -> BaseModel | None:
    """
    Drive one stage as one fresh agent session. Returns the validated output,
    or None if the stage was failed and dead-lettered.

    With the default `owns_transition=True` this never raises for an agent-side
    outcome. A raise from here would mean a bug in this module, not a bad answer
    from a model.

    `on_cost` -- the same contract `run_structured_call` documents
    -------------------------------------------------------------
    Invoked with `result.total_cost_usd` for EVERY outcome that produced a
    `ResultMessage`, including the failing ones: a call that came back
    `max_budget` or `error_max_structured_output_retries` still burned tokens,
    and those are exactly the paths a fixed per-call estimate under-records.
    Invoked with `None` when the SDK reported no cost, so a caller records the
    ABSENCE of a measurement instead of substituting a plausible number --
    04-VERIFICATION measured what the alternative costs (a `$0.0050` ledger row
    for a call the SDK refused at `$0.10`, so REQ-009's breaker was reading a
    number 20x too small). NOT invoked when no `ResultMessage` ever arrived;
    there is nothing measured to report and inventing a zero is the same
    laundering in the other direction.

    `owns_transition` -- and why this parameter had to exist
    ---------------------------------------------------------
    The default is the original behaviour and the contract at the top of this
    module: this function calls `complete_stage`/`fail_stage` itself, so it is a
    stage DRIVER and must never be registered in `STAGE_REGISTRY`.

    Phase 5 needs the CMO's monthly session to be a stage INSIDE a pipeline that
    `resume_run` drives, which makes that rule an impasse rather than a
    guideline. `resume_run` claims the stage, calls the body, and then completes
    it from what the body returned -- so a registered body that called this
    function with the default would transition the same stage twice, and on the
    failure path the second transition marks a dead-lettered stage 'completed'.
    That is the precise disaster the module docstring names.

    The alternatives were worse, and both were tried on paper first. Letting the
    body re-raise gives `resume_run` a second `fail_stage` for one fault: two
    `dead_letter` rows and `retry_count` incremented twice. Dropping down to
    `run_structured_call` loses the REQ-031 session fingerprint -- the only
    attribution this system keeps for a deliberative session -- and loses
    `extra_allowed` with it.

    So with `owns_transition=False` this function performs NO stage transition
    at all. On success it returns the validated output and the caller returns a
    dict for `resume_run` to persist. On any non-success it raises
    `AgentStageFailed` with the full dead-letter payload attached AND
    interpolated into the message, so the single `dead_letter` row `resume_run`
    writes carries the same forensics the two-row version would have.

    This is a change to the chokepoint, made in the chokepoint, which is the
    policy `agents/options.py` states for exactly this situation -- not a
    keyword smuggled in at a call site.
    """
    query_fn = query_fn or _default_query_fn()

    options = build_agent_options(
        output_schema=json_schema(schema),
        max_budget_usd=max_budget_usd,
        extra_allowed=extra_allowed,
        system_prompt=system_prompt,
        model=model,
    )

    def _fail(*, reason: str, subtype: str | None, **extra: Any) -> None:
        """
        Route one non-success outcome, per `owns_transition`.

        Returns None when this function owns the transition (the caller then
        returns None too); raises otherwise. Written as one closure rather than
        branched at four call sites so the two modes cannot drift apart -- a
        failure path that behaves differently in one of four places is the kind
        of divergence nothing tests until it matters.
        """
        if owns_transition:
            _route_failure(
                conn, run_id, stage_id, reason=reason, subtype=subtype, **extra
            )
            return None
        payload = _failure_payload(
            run_id, stage_id, reason=reason, subtype=subtype, **extra
        )
        log_event(
            conn,
            "agent.stage.failed_to_caller",
            run_id=run_id,
            stage_id=stage_id,
            reason=reason,
            subtype=subtype,
        )
        raise AgentStageFailed(
            f"the agent stage produced no usable output ({payload['error']}). "
            f"Diagnostics: {payload}",
            payload=payload,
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
    except AgentStageFailed:
        raise
    except Exception as exc:
        # No `ResultMessage` ever arrived, so `on_cost` is deliberately NOT
        # invoked -- there is nothing measured to report.
        return _fail(
            reason="transport_error",
            subtype=None,
            exception=f"{type(exc).__name__}: {exc}",
        )

    if result is None:
        # The stream ended without a verdict. Silence is not success: leaving
        # this unrouted parks the stage in 'running' until the reaper notices.
        return _fail(reason="no_result_message", subtype=None)

    if on_cost is not None:
        # BEFORE the failure branches, for the reason `run_structured_call`
        # documents: a call that returned `max_budget` spent the whole budget,
        # and reporting the cost only on the success path would under-record
        # precisely the outcomes that cost the most.
        on_cost(result.total_cost_usd)

    if result.subtype != "success":
        # REQ-030's named case, plus max_turns / max_budget / execution errors,
        # which all mean the same thing here: no trustworthy output.
        return _fail(
            reason="agent_result_error",
            subtype=result.subtype,
            cost_usd=result.total_cost_usd,
            num_turns=result.num_turns,
        )

    if not result.structured_output:
        return _fail(
            reason="empty_structured_output",
            subtype=result.subtype,
            cost_usd=result.total_cost_usd,
        )

    try:
        output = schema.model_validate(result.structured_output)
    except ValidationError as exc:
        return _fail(
            reason="schema_validation_failed",
            subtype=result.subtype,
            schema=schema.__name__,
            # errors(), not str(exc): a structured list survives a JSONB round
            # trip legibly, and an operator reading dead_letter wants the field
            # names, not a formatted paragraph.
            validation_errors=exc.errors(include_url=False),
        )

    if owns_transition:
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


class StructuredCallFailed(RuntimeError):
    """A bounded structured call produced no usable output. Never a pass."""


#: Hard ceiling on how long ONE bounded model call may run before it is treated
#: as a FAILED call rather than allowed to hang. Added 2026-09-12 after the SMM
#: channel-strategy call for the Facebook channel hung indefinitely: a single
#: SDK query that never returned, reserving its full budget, accumulating
#: orphaned subprocesses, and blocking the whole cascade -- and therefore the
#: unattended monthly run -- forever. The other channel's identical call had
#: just succeeded, so this is a transport/model hang, not a schema retry. 600s
#: is far above any legitimate bounded call measured on this project (the
#: slowest observed were ~400s) and far below "forever". A timeout raises
#: `StructuredCallFailed`, which every caller already handles and which
#: dead-letters the stage RESUMABLY instead of wedging it.
STRUCTURED_CALL_TIMEOUT_S = 600.0

#: How many extra attempts a HUNG call gets before it is failed for good.
#: Measured 2026-09-12: the hang is TRANSIENT -- the same SMM call that stalled
#: on one cascade run had succeeded on another, and the stall moved between
#: calls (asset level one run, a channel the next). So a hung call is very
#: likely to succeed on a fresh attempt, and a cascade makes enough calls (~6)
#: that WITHOUT this retry it reliably hits one hang and fails. Retries apply
#: ONLY to a timeout -- a budget refusal, a validation failure or a dead
#: transport is final and is never retried here, because those do not get
#: better by asking again. Each retry is a fresh SDK query; its cost is
#: reported by `on_cost` only for the attempt that actually returns.
STRUCTURED_CALL_HANG_RETRIES = 2


def run_structured_call(
    prompt: str,
    schema: type[BaseModel],
    *,
    system_prompt: str | None = None,
    model: str | None = None,
    max_budget_usd: float | None = None,
    query_fn: Callable[..., Any] | None = None,
    on_cost: Callable[[float | None], None] | None = None,
    timeout_s: float = STRUCTURED_CALL_TIMEOUT_S,
    readable_images: tuple[str, ...] = (),
) -> BaseModel:
    """
    One bounded, schema-constrained model call. No stage, no dead letter, no run.

    Why this lives HERE rather than in the package that needs it
    -------------------------------------------------------------
    `tests/test_permission_discipline.py` asserts that the SDK's `query`
    entrypoint appears in exactly one module, and it is right to: "every query
    carries a budget and a schema" is only checkable if the call sites are
    enumerable. Phase 3's QA gates needed a model call and importing `query`
    into `generation/qa_gates.py` would have broken that -- the tempting fix
    being to widen the tripwire's allowed set, which converts a structural
    guarantee into a list somebody appends to.

    So the second CALLER gets a second FUNCTION here instead. The tripwire
    keeps passing for the reason it was written, not because it was told about
    an exception.

    Why it is not `run_agent_stage`
    ---------------------------------
    That function OWNS the terminal transition of a `pipeline_stages` row -- it
    calls `complete_stage`/`fail_stage` and requires a claimed stage. A QA gate
    is not a stage; it is one bounded question asked several times inside a
    stage that already exists. Reusing it would mean inventing a stage row per
    gate, and the stage machine would then be recording five transitions for
    one unit of work.

    Why it RAISES where `run_agent_stage` returns None
    ----------------------------------------------------
    `run_agent_stage` routes every failure to `dead_letter` because a stage
    that fails must leave the run resumable. A gate has no such row to write
    to, and the caller MUST NOT be able to mistake a failed call for a pass --
    a QA gate that silently returns "fine" when the model never answered is the
    worst possible failure in this file's neighbourhood. So it raises, and
    `generation/qa_gates.py` lets it abort the variant.

    `on_cost` -- reporting what the call ACTUALLY cost
    ---------------------------------------------------
    `ResultMessage.total_cost_usd` is the only measurement of a call's price
    that exists anywhere in this system, and until this callback it was read,
    dropped on the floor, and replaced downstream by a hardcoded per-call
    constant. 04-VERIFICATION measured the consequence: `research/tagging.py`
    ledgered `$0.0050` for a call the SDK refused at `$0.10`, so REQ-009's
    rolling-sum breaker was reading a number at least 20x too small -- which
    authorises 20x too much spend before it trips.

    The callback is invoked with `result.total_cost_usd` for EVERY outcome that
    produced a `ResultMessage`, including the failing ones below. That is
    deliberate: a call that came back `max_budget` or `error_max_structured
    _output_retries` still burned tokens, and those are exactly the paths a
    fixed estimate under-records. It is invoked with `None` when the SDK
    reported no cost, so a caller can record the ABSENCE of a measurement
    rather than substitute a plausible number for it.

    It is NOT invoked when no `ResultMessage` ever arrived (transport death, or
    an exception raised out of the SDK's own iterator -- which is how a budget
    refusal surfaces as `ResultError`). There is nothing measured to report in
    that case, and inventing a zero would be the same laundering in the other
    direction.
    """
    import asyncio

    query_fn = query_fn or _default_query_fn()
    options = build_agent_options(
        output_schema=json_schema(schema),
        max_budget_usd=max_budget_usd,
        system_prompt=system_prompt,
        model=model,
        # D-0119: the vision gates name the one image this call may Read.
        readable_images=readable_images,
    )

    async def _drive() -> BaseModel:
        result: ResultMessage | None = None
        async for message in query_fn(prompt=prompt, options=options):
            if isinstance(message, ResultMessage):
                result = message
        if result is None:
            raise StructuredCallFailed(
                "the stream ended with no ResultMessage -- the transport died. "
                "Silence is not success."
            )
        if on_cost is not None:
            # BEFORE the failure branches, not after. A call that returned
            # `max_budget` spent the whole budget, and reporting the cost only
            # on the success path would under-record precisely the outcomes
            # that cost the most.
            on_cost(result.total_cost_usd)
        if result.subtype != "success":
            raise StructuredCallFailed(
                f"the call returned subtype {result.subtype!r} "
                f"(REQ-030: max structured-output retries, budget or turns)."
            )
        if not result.structured_output:
            raise StructuredCallFailed(
                "the call succeeded with empty structured_output, which looks "
                "like success from a distance and carries no answer."
            )
        try:
            return schema.model_validate(result.structured_output)
        except ValidationError as exc:
            raise StructuredCallFailed(
                f"output failed {schema.__name__} validation: "
                f"{exc.errors(include_url=False)}"
            ) from exc

    async def _drive_with_timeout() -> BaseModel:
        # A hung SDK query -- the async iterator that never yields a
        # ResultMessage and never ends -- would otherwise block `asyncio.run`
        # forever. `wait_for` cancels it at the ceiling and raises
        # TimeoutError, converted below to the failure every caller handles.
        return await asyncio.wait_for(_drive(), timeout=timeout_s)

    last_timeout: BaseException | None = None
    for attempt in range(STRUCTURED_CALL_HANG_RETRIES + 1):
        try:
            return asyncio.run(_drive_with_timeout())
        except (asyncio.TimeoutError, TimeoutError) as exc:
            # A hang is TRANSIENT (see STRUCTURED_CALL_HANG_RETRIES): retry on a
            # fresh query rather than failing the whole cascade over one stuck
            # call. No ResultMessage arrived, so `on_cost` is not invoked for
            # the timed-out attempt -- the reservation stays at the ceiling,
            # the conservative record of a call that burned time. Only a
            # timeout loops; every other outcome below is final.
            last_timeout = exc
            remaining = STRUCTURED_CALL_HANG_RETRIES - attempt
            logger.warning(
                "structured call hung past %.0fs (attempt %d of %d)%s",
                timeout_s,
                attempt + 1,
                STRUCTURED_CALL_HANG_RETRIES + 1,
                "; retrying on a fresh query" if remaining else "; giving up",
            )
            continue
        except ResultError as exc:
            return _raise_budget_refusal(exc, max_budget_usd)
    # Every attempt hung. Now it is a failed call -- the stage dead-letters and
    # stays resumable rather than the run being blocked forever.
    raise StructuredCallFailed(
        f"the call did not return within {timeout_s:.0f}s on any of "
        f"{STRUCTURED_CALL_HANG_RETRIES + 1} attempts -- treated as a hang. A "
        f"bounded model call that runs this long is stuck, not slow."
    ) from last_timeout


def _raise_budget_refusal(exc: ResultError, max_budget_usd: float | None) -> BaseModel:
    """
    Convert a budget refusal / SDK abort into the failure every caller handles.

    A BUDGET REFUSAL IS A FAILED CALL, and every caller already knows how to
    handle one of those. A budget refusal "surfaces as ResultError" -- raised
    out of the SDK's own iterator, so it never reached the `subtype != "success"`
    branch that converts every other unusable outcome into `StructuredCallFailed`.
    It therefore flew past `strategy.cascade.bounded_specialist_call`'s
    `except StructuredCallFailed`, past every caller's handler, and out through
    the stage.

    Measured 2026-09-10, not reasoned about: the first live per-post brief
    exceeded its ceiling, and instead of that item being recorded undirected and
    the tick moving on, the whole generation stage dead-lettered with
    `category=ResultError`. At MAX_ITEMS_PER_TICK = 1 the item stays claimable,
    so the next tick picks the same item and dies the same way -- a permanently
    wedged queue from a per-item fact.

    Converted HERE rather than in each caller, because the alternative is every
    call site growing a second except clause for the one failure mode the shared
    seam declined to normalise. A budget refusal is NEVER retried (unlike a
    timeout): asking again does not make a too-small ceiling bigger. `on_cost`
    is deliberately not invoked: no ResultMessage arrived, so there is nothing
    measured, and inventing a zero would be the laundering the docstring refuses.
    """
    raise StructuredCallFailed(
        f"the call was refused by its own budget or aborted by the SDK "
        f"before any ResultMessage arrived: {exc}. The ceiling handed to "
        f"this call was max_budget_usd={max_budget_usd}."
    ) from exc
