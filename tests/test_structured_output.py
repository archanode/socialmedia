"""
REQ-030: structured output everywhere, and a failure is a routed stage failure.

The requirement's real content is the second half. Any system can validate a
Pydantic model on the happy path; what REQ-030 is buying is that
`error_max_structured_output_retries` -- the SDK giving up after retrying to
produce schema-conforming JSON -- lands in `dead_letter` with the stage marked
failed and the RUN STILL RESUMABLE, rather than raising out of the orchestrator
and killing the scheduler.

That branch cannot be provoked from a live model on demand, which is exactly why
the message stream is injected here. Injecting it is the only way to test the
path at all; the alternative is not "a better test", it is no test.
"""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from agents.schemas import TracerReport, json_schema
from orchestrator.agent_stage import run_agent_stage
from orchestrator.state_machine import claim_stage, create_run, resume_run
from tests.agent_fakes import (
    SESSION_A,
    RecordingQuery,
    failure_stream,
    init_message,
    result_message,
    success_stream,
)

VALID_PAYLOAD = {
    "headline": "tracer completed two stages",
    "stages_observed": ["collect", "report"],
    "notes": "nothing to escalate",
}

PROMPT = "Summarise the tracer run."


@pytest.fixture()
def run_and_stage(clean_ops_tables):
    """A fresh run with two stages; returns (conn, run_id, [stage_ids])."""
    conn = clean_ops_tables
    run_id = create_run(conn, None, "tracer", ["collect", "report"])
    stage_ids = [
        r[0]
        for r in conn.execute(
            "SELECT id FROM pipeline_stages WHERE run_id = %s ORDER BY id", (run_id,)
        ).fetchall()
    ]
    return conn, run_id, stage_ids


def stage_row(conn, stage_id):
    return conn.execute(
        "SELECT status, output_json, error, retry_count FROM pipeline_stages "
        "WHERE id = %s",
        (stage_id,),
    ).fetchone()


def dead_letters(conn, stage_id):
    rows = conn.execute(
        "SELECT error_payload FROM dead_letter WHERE stage_id = %s ORDER BY id",
        (stage_id,),
    ).fetchall()
    return [json.loads(r[0]) if isinstance(r[0], str) else r[0] for r in rows]


# ---------------------------------------------------------------------------
# The schema itself
# ---------------------------------------------------------------------------


def test_schema_forbids_extra_fields():
    """
    `extra="forbid"` is the point of REQ-030, not a stylistic default. Silently
    dropping an unexpected key means a model that hallucinated an extra field
    passes validation and the orchestrator proceeds on output it never inspected.
    """
    TracerReport.model_validate(VALID_PAYLOAD)
    with pytest.raises(ValidationError):
        TracerReport.model_validate({**VALID_PAYLOAD, "surprise": "extra"})
    with pytest.raises(ValidationError):
        TracerReport.model_validate({})


def test_schema_is_draft_07_compatible():
    """
    REQ-030 names JSON Schema draft-07. Pydantic v2 emits 2020-12 by default
    (`$defs`, and a 2020-12 `$schema` dialect) -- v1 was the draft-07 one -- so
    `json_schema()` re-points refs at `definitions` and the result must contain
    no keyword that draft-07 does not have.
    """
    schema = json_schema(TracerReport)
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) >= {"headline", "stages_observed"}
    assert "$defs" not in json.dumps(schema)

    blob = json.dumps(schema)
    for post_draft07_keyword in (
        "prefixItems",
        "dependentRequired",
        "dependentSchemas",
        "unevaluatedProperties",
        "unevaluatedItems",
    ):
        assert post_draft07_keyword not in blob, post_draft07_keyword


# ---------------------------------------------------------------------------
# Success
# ---------------------------------------------------------------------------


async def test_success_returns_a_validated_object_and_completes_the_stage(
    run_and_stage,
):
    conn, run_id, stage_ids = run_and_stage
    stage_id = stage_ids[0]
    assert claim_stage(conn, stage_id)

    query_fn = RecordingQuery(success_stream(VALID_PAYLOAD))
    output = await run_agent_stage(
        conn, run_id, stage_id, PROMPT, TracerReport, query_fn=query_fn
    )

    assert isinstance(output, TracerReport)
    assert output.headline == VALID_PAYLOAD["headline"]

    status, output_json, error, retry_count = stage_row(conn, stage_id)
    assert status == "completed"
    assert error is None
    assert retry_count == 0
    persisted = json.loads(output_json) if isinstance(output_json, str) else output_json
    assert persisted["headline"] == VALID_PAYLOAD["headline"]

    assert dead_letters(conn, stage_id) == []


async def test_every_invocation_carries_the_schema_the_budget_and_dont_ask(
    run_and_stage,
):
    """REQ-030's first clause plus the REQ-009/REQ-010 halves that ride on it."""
    conn, run_id, stage_ids = run_and_stage
    stage_id = stage_ids[0]
    claim_stage(conn, stage_id)

    query_fn = RecordingQuery(success_stream(VALID_PAYLOAD))
    await run_agent_stage(
        conn, run_id, stage_id, PROMPT, TracerReport, query_fn=query_fn
    )

    (options,) = query_fn.options_seen
    assert options.output_format == {
        "type": "json_schema",
        "schema": json_schema(TracerReport),
    }
    assert options.permission_mode == "dontAsk"
    assert options.max_budget_usd is not None and options.max_budget_usd > 0
    assert "Write" not in options.allowed_tools
    assert "Edit" not in options.allowed_tools


async def test_budget_override_reaches_the_query(run_and_stage):
    conn, run_id, stage_ids = run_and_stage
    claim_stage(conn, stage_ids[0])
    query_fn = RecordingQuery(success_stream(VALID_PAYLOAD))
    await run_agent_stage(
        conn,
        run_id,
        stage_ids[0],
        PROMPT,
        TracerReport,
        query_fn=query_fn,
        max_budget_usd=0.75,
    )
    assert query_fn.options_seen[0].max_budget_usd == pytest.approx(0.75)


# ---------------------------------------------------------------------------
# Failure -- the requirement's actual content
# ---------------------------------------------------------------------------


async def test_retry_exhaustion_is_a_dead_lettered_stage_failure_not_a_crash(
    run_and_stage,
):
    """
    The headline REQ-030 assertion. `error_max_structured_output_retries` must
    produce a dead_letter row and a failed stage, and must NOT raise -- an
    exception here would take out the scheduler process along with every other
    asset's pipeline.
    """
    conn, run_id, stage_ids = run_and_stage
    stage_id = stage_ids[0]
    claim_stage(conn, stage_id)

    query_fn = RecordingQuery(failure_stream("error_max_structured_output_retries"))
    output = await run_agent_stage(
        conn, run_id, stage_id, PROMPT, TracerReport, query_fn=query_fn
    )

    assert output is None, "a failed stage must not return an output object"

    status, _output_json, error, retry_count = stage_row(conn, stage_id)
    assert status == "failed"
    assert retry_count == 1
    assert error and "error_max_structured_output_retries" in error

    payloads = dead_letters(conn, stage_id)
    assert len(payloads) == 1, payloads
    payload = payloads[0]
    assert payload["subtype"] == "error_max_structured_output_retries"
    assert payload["stage_id"] == stage_id
    assert payload["run_id"] == run_id
    assert "REQ-030" in json.dumps(payload)


async def test_the_run_is_still_resumable_after_a_structured_output_failure(
    run_and_stage,
):
    """
    "Routed to the dead-letter path, not a crash" is only half the requirement.
    The other half is that the pipeline survives: an operator who fixes the cause
    must be able to re-drive the run, and the stage that already succeeded must
    not be redone.
    """
    conn, run_id, stage_ids = run_and_stage
    first, second = stage_ids

    claim_stage(conn, first)
    await run_agent_stage(
        conn,
        run_id,
        first,
        PROMPT,
        TracerReport,
        query_fn=RecordingQuery(success_stream(VALID_PAYLOAD)),
    )
    assert stage_row(conn, first)[0] == "completed"

    claim_stage(conn, second)
    await run_agent_stage(
        conn,
        run_id,
        second,
        PROMPT,
        TracerReport,
        query_fn=RecordingQuery(
            failure_stream("error_max_structured_output_retries")
        ),
    )

    # resume_run must accept the run, not raise, and must not resurrect it.
    status = resume_run(conn, run_id)
    assert status == "failed"
    assert stage_row(conn, first)[0] == "completed", "a completed stage was redone"
    assert stage_row(conn, second)[0] == "failed"

    # And exactly one dead letter -- routing the failure twice would page the
    # operator twice for one fault.
    assert len(dead_letters(conn, second)) == 1


@pytest.mark.parametrize(
    "subtype",
    [
        "error_max_structured_output_retries",
        "error_max_turns",
        "error_during_execution",
        "error_max_budget",
    ],
)
async def test_every_non_success_subtype_is_routed(run_and_stage, subtype):
    conn, run_id, stage_ids = run_and_stage
    stage_id = stage_ids[0]
    claim_stage(conn, stage_id)

    output = await run_agent_stage(
        conn,
        run_id,
        stage_id,
        PROMPT,
        TracerReport,
        query_fn=RecordingQuery(failure_stream(subtype)),
    )
    assert output is None
    assert stage_row(conn, stage_id)[0] == "failed"
    assert dead_letters(conn, stage_id)[0]["subtype"] == subtype


@pytest.mark.parametrize("empty", [None, {}, "", []])
async def test_success_but_empty_structured_output_is_a_failure(run_and_stage, empty):
    """
    A `success` result with nothing in `structured_output` is the quiet failure
    mode: the run looks fine and the orchestrator proceeds on an empty object.
    Treated as a failure on purpose.
    """
    conn, run_id, stage_ids = run_and_stage
    stage_id = stage_ids[0]
    claim_stage(conn, stage_id)

    output = await run_agent_stage(
        conn,
        run_id,
        stage_id,
        PROMPT,
        TracerReport,
        query_fn=RecordingQuery(
            failure_stream("success", structured_output=empty, is_error=False)
        ),
    )
    assert output is None
    assert stage_row(conn, stage_id)[0] == "failed"
    assert dead_letters(conn, stage_id)[0]["reason"] == "empty_structured_output"


async def test_validation_failure_records_the_validation_error(run_and_stage):
    conn, run_id, stage_ids = run_and_stage
    stage_id = stage_ids[0]
    claim_stage(conn, stage_id)

    bad = {**VALID_PAYLOAD, "unexpected_field": "hallucinated"}
    output = await run_agent_stage(
        conn,
        run_id,
        stage_id,
        PROMPT,
        TracerReport,
        query_fn=RecordingQuery(
            failure_stream("success", structured_output=bad, is_error=False)
        ),
    )

    assert output is None
    assert stage_row(conn, stage_id)[0] == "failed"

    payload = dead_letters(conn, stage_id)[0]
    assert payload["reason"] == "schema_validation_failed"
    assert "unexpected_field" in json.dumps(payload["validation_errors"])
    assert payload["schema"] == "TracerReport"


async def test_a_stream_with_no_result_message_is_a_failure(run_and_stage):
    """
    A transport that dies before the ResultMessage leaves the stage in 'running'
    forever unless this is treated as a failure. Silence is not success.
    """
    conn, run_id, stage_ids = run_and_stage
    stage_id = stage_ids[0]
    claim_stage(conn, stage_id)

    output = await run_agent_stage(
        conn,
        run_id,
        stage_id,
        PROMPT,
        TracerReport,
        query_fn=RecordingQuery([init_message(SESSION_A)]),
    )
    assert output is None
    assert stage_row(conn, stage_id)[0] == "failed"
    assert dead_letters(conn, stage_id)[0]["reason"] == "no_result_message"


async def test_a_raising_transport_is_routed_not_propagated(run_and_stage):
    conn, run_id, stage_ids = run_and_stage
    stage_id = stage_ids[0]
    claim_stage(conn, stage_id)

    def exploding_query(*, prompt, options=None, **kwargs):
        async def _iter():
            yield init_message(SESSION_A)
            raise ConnectionResetError("transport died mid-stream")

        return _iter()

    output = await run_agent_stage(
        conn, run_id, stage_id, PROMPT, TracerReport, query_fn=exploding_query
    )
    assert output is None
    assert stage_row(conn, stage_id)[0] == "failed"
    payload = dead_letters(conn, stage_id)[0]
    assert payload["reason"] == "transport_error"
    assert "ConnectionResetError" in json.dumps(payload)


async def test_dead_letter_payload_never_contains_the_session_id(run_and_stage):
    """
    REQ-031 crosses REQ-030 here: the ResultMessage carries a `session_id`, so
    dumping the message wholesale into `error_payload` would persist a session id
    in a table that outlives the stage. The payload is built field by field for
    exactly this reason.
    """
    conn, run_id, stage_ids = run_and_stage
    stage_id = stage_ids[0]
    claim_stage(conn, stage_id)

    await run_agent_stage(
        conn,
        run_id,
        stage_id,
        PROMPT,
        TracerReport,
        query_fn=RecordingQuery(failure_stream("error_during_execution")),
    )
    blob = json.dumps(dead_letters(conn, stage_id))
    assert SESSION_A not in blob, blob


async def test_result_message_shape_is_the_real_sdk_type():
    """Guards against the fakes drifting away from the SDK they stand in for."""
    from claude_agent_sdk import ResultMessage

    message = result_message(structured_output=VALID_PAYLOAD)
    assert isinstance(message, ResultMessage)
    assert message.structured_output == VALID_PAYLOAD


def test_a_budget_refusal_becomes_a_failed_call_not_a_raw_sdk_error():
    """
    The SDK raises ResultError out of its ITERATOR, so it never reached the
    subtype branch that normalises every other unusable outcome.

    Measured 2026-09-10, in production. The first live per-post Art Director
    brief exceeded its ceiling. `run_structured_call`'s docstring had always
    said a budget refusal "surfaces as ResultError", and nothing converted it --
    so it flew past `strategy.cascade.bounded_specialist_call`'s
    `except StructuredCallFailed`, past the generation stage's per-item
    handler, and dead-lettered the whole stage with `category=ResultError`.
    With MAX_ITEMS_PER_TICK = 1 the item stayed claimable, so every later tick
    would have picked the same item and died identically: a permanently wedged
    queue caused by a fact about one item.

    Every caller already handles StructuredCallFailed. The conversion belongs
    at this seam and not in each of them -- the call sites that forgot would be
    exactly the ones never tested against a real budget refusal.
    """
    from claude_agent_sdk import ResultError

    from orchestrator.agent_stage import StructuredCallFailed, run_structured_call

    def refusing_query(*, prompt, options=None, **kwargs):
        async def _iter():
            raise ResultError("Reached maximum budget ($0.05)")
            yield  # pragma: no cover -- makes this an async generator

        return _iter()

    with pytest.raises(StructuredCallFailed) as refusal:
        run_structured_call(
            "direct one post",
            TracerReport,
            max_budget_usd=0.05,
            query_fn=refusing_query,
        )
    # The operator reading a dead letter needs the ceiling that refused it,
    # not just that something was refused.
    assert "0.05" in str(refusal.value)
    assert isinstance(refusal.value.__cause__, ResultError)


def test_a_hung_model_call_becomes_a_failed_call_not_an_infinite_wedge():
    """
    A single SDK query that never returns is treated as a FAILED call.

    Measured 2026-09-12: an SMM channel-strategy call hung indefinitely -- one
    query that never yielded a ResultMessage and never ended -- reserving its
    full budget, piling up orphaned subprocesses, and blocking the whole cascade
    (and the unattended monthly run) forever, while the other channel's
    identical call had just succeeded. `run_structured_call` now caps a single
    call with `timeout_s`; a hang raises `StructuredCallFailed`, which every
    caller already routes to a resumable dead letter instead of wedging.

    Driven with a tiny timeout and an async query that sleeps far past it, so
    the test proves the ceiling without waiting out the real 600s.
    """
    import asyncio

    from orchestrator.agent_stage import StructuredCallFailed, run_structured_call

    async def hanging_query(*, prompt, options):
        await asyncio.sleep(3600)  # never returns within the test
        yield  # pragma: no cover -- unreachable

    with pytest.raises(StructuredCallFailed, match="did not return within"):
        run_structured_call(
            PROMPT, TracerReport, query_fn=hanging_query, timeout_s=0.3
        )


def test_a_transient_hang_succeeds_on_a_fresh_retry():
    """
    The reason the timeout RETRIES rather than just failing (2026-09-12).

    The hang is transient -- the same SMM call that stalled on one cascade run
    succeeded on another -- and a cascade makes ~6 calls, so without a retry it
    reliably hits one hang and fails. A call that hangs once and then answers
    must come back as the answer, not as a failure.
    """
    import asyncio

    from orchestrator.agent_stage import run_structured_call

    calls = {"n": 0}

    async def flaky_query(*, prompt, options=None, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            await asyncio.sleep(3600)  # hang the first attempt only
            yield  # pragma: no cover -- unreachable
        else:
            for message in success_stream(VALID_PAYLOAD):
                yield message

    out = run_structured_call(
        PROMPT, TracerReport, query_fn=flaky_query, timeout_s=0.3
    )
    assert isinstance(out, TracerReport)
    assert calls["n"] == 2, "it should have hung once and then succeeded on retry"
