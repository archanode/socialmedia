"""
REQ-031: one SDK session per pipeline stage; no session id outlives its stage.

The failure this prevents is not obvious from the requirement's wording, so it
is worth stating plainly. If a session id is persisted -- on `pipeline_runs`, in
an event row, in a module-level cache -- then somebody eventually resumes it,
because it is right there and resuming is cheaper than re-establishing context.
That turns an ever-growing conversation into application state, which is the one
thing REQ-031 says the database is for. A week-old session then gets resumed with
a week-old system prompt, a week-old view of the invariants, and a transcript
nobody has read.

So the test is a DB-content check, not a code-reading exercise: after driving two
stages, no column in any ops table may contain a session-id-shaped value. That
holds regardless of how the code is written, which is the property a tripwire
needs.
"""

from __future__ import annotations

import json
import re

import pytest

from agents.schemas import TracerReport
from orchestrator import agent_stage
from orchestrator.agent_stage import run_agent_stage, session_fingerprint
from orchestrator.state_machine import claim_stage, create_run
from tests.agent_fakes import SESSION_A, SESSION_B, RecordingQuery, success_stream

# A session id is a UUID. Anything of this shape sitting in an ops table is the
# thing this file exists to catch.
UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)

SCANNED_TABLES = ("pipeline_runs", "pipeline_stages", "dead_letter", "events")

PAYLOAD_A = {
    "headline": "collect finished",
    "stages_observed": ["collect"],
    "notes": None,
}
PAYLOAD_B = {
    "headline": "report finished",
    "stages_observed": ["collect", "report"],
    "notes": None,
}


def dump_ops_tables(conn) -> dict[str, str]:
    """
    Every row of every ops table, as text.

    `to_jsonb(t)` renders the whole row including columns this test does not
    know about -- which is the point. A future migration adding a `session_id`
    column would be caught here without anyone remembering to update the test.
    """
    dumped = {}
    for table in SCANNED_TABLES:
        rows = conn.execute(
            f"SELECT coalesce(jsonb_agg(to_jsonb(t)), '[]'::jsonb)::text "  # noqa: S608
            f"FROM {table} t"
        ).fetchone()[0]
        dumped[table] = rows if isinstance(rows, str) else json.dumps(rows)
    return dumped


@pytest.fixture()
def two_stage_run(clean_ops_tables):
    conn = clean_ops_tables
    run_id = create_run(conn, None, "tracer", ["collect", "report"])
    stage_ids = [
        r[0]
        for r in conn.execute(
            "SELECT id FROM pipeline_stages WHERE run_id = %s ORDER BY id", (run_id,)
        ).fetchall()
    ]
    return conn, run_id, stage_ids


async def drive_two_stages(conn, run_id, stage_ids) -> RecordingQuery:
    query_fn = RecordingQuery(
        success_stream(PAYLOAD_A, session_id=SESSION_A),
        success_stream(PAYLOAD_B, session_id=SESSION_B),
    )
    for stage_id, prompt in zip(stage_ids, ("collect it", "report it")):
        assert claim_stage(conn, stage_id)
        out = await run_agent_stage(
            conn, run_id, stage_id, prompt, TracerReport, query_fn=query_fn
        )
        assert out is not None
    return query_fn


# ---------------------------------------------------------------------------
# No session id survives the stage
# ---------------------------------------------------------------------------


async def test_no_session_id_is_persisted_anywhere_in_the_ops_tables(two_stage_run):
    conn, run_id, stage_ids = two_stage_run
    await drive_two_stages(conn, run_id, stage_ids)

    dumped = dump_ops_tables(conn)

    for table, blob in dumped.items():
        assert SESSION_A not in blob, f"{table} persisted session {SESSION_A}"
        assert SESSION_B not in blob, f"{table} persisted session {SESSION_B}"
        found = UUID_RE.findall(blob)
        assert not found, f"{table} contains session-id-shaped value(s): {found}"

    # The scan is only meaningful if there was something to find: prove the run
    # actually wrote rows, otherwise this test passes on an empty database.
    assert '"stage.completed"' in dumped["events"]
    assert dumped["pipeline_stages"] != "[]"


async def test_the_scan_would_catch_a_leak(two_stage_run):
    """
    Negative control. Without this, the assertion above could pass because the
    regex never matches anything, and nobody would know.
    """
    conn, run_id, stage_ids = two_stage_run
    from db.client import log_event

    log_event(conn, "test.leak", session_id=SESSION_A)
    blob = dump_ops_tables(conn)["events"]
    assert SESSION_A in blob
    assert UUID_RE.findall(blob), "the UUID scan cannot detect a real leak"


async def test_run_agent_stage_does_not_return_the_session_id(two_stage_run):
    conn, run_id, stage_ids = two_stage_run
    claim_stage(conn, stage_ids[0])
    output = await run_agent_stage(
        conn,
        run_id,
        stage_ids[0],
        "go",
        TracerReport,
        query_fn=RecordingQuery(success_stream(PAYLOAD_A, session_id=SESSION_A)),
    )
    assert isinstance(output, TracerReport)
    serialised = output.model_dump_json()
    assert SESSION_A not in serialised
    assert not hasattr(output, "session_id")


async def test_no_module_level_session_state_survives_the_call(two_stage_run):
    conn, run_id, stage_ids = two_stage_run
    await drive_two_stages(conn, run_id, stage_ids)

    for name in dir(agent_stage):
        if name.startswith("__"):
            continue
        value = getattr(agent_stage, name)
        if isinstance(value, str):
            assert value not in (SESSION_A, SESSION_B)
            assert not UUID_RE.search(value), f"agent_stage.{name} holds a session id"
        elif isinstance(value, (list, set, dict, tuple)):
            blob = json.dumps(value, default=str)
            assert SESSION_A not in blob and SESSION_B not in blob, name


async def test_the_forensic_log_records_a_fingerprint_not_a_session_id(two_stage_run):
    """
    The forensic trail still needs to correlate "these two events came from the
    same agent session" (the repudiation control). A truncated SHA-256 does that
    and is structurally useless for resuming -- you cannot hand a fingerprint to
    `resume`. That is the whole trade: correlation without a resumable handle.
    """
    conn, run_id, stage_ids = two_stage_run
    await drive_two_stages(conn, run_id, stage_ids)

    rows = conn.execute(
        "SELECT detail FROM events WHERE category = %s ORDER BY id",
        ("agent.session.started",),
    ).fetchall()
    assert len(rows) == 2, "one session-start event per stage"

    details = [json.loads(r[0]) if isinstance(r[0], str) else r[0] for r in rows]
    fingerprints = [d["session_fingerprint"] for d in details]

    assert fingerprints == [session_fingerprint(SESSION_A), session_fingerprint(SESSION_B)]
    assert fingerprints[0] != fingerprints[1], "two stages must be two sessions"
    for fp in fingerprints:
        assert not UUID_RE.match(fp)
        assert len(fp) < 32

    # Irreversible: the fingerprint cannot be turned back into a resumable id.
    assert SESSION_A not in json.dumps(details)


def test_fingerprint_is_stable_and_not_the_input():
    assert session_fingerprint(SESSION_A) == session_fingerprint(SESSION_A)
    assert session_fingerprint(SESSION_A) != session_fingerprint(SESSION_B)
    assert SESSION_A not in session_fingerprint(SESSION_A)


# ---------------------------------------------------------------------------
# Each stage gets a FRESH session
# ---------------------------------------------------------------------------


async def test_each_stage_builds_fresh_options_with_no_continuity(two_stage_run):
    conn, run_id, stage_ids = two_stage_run
    query_fn = await drive_two_stages(conn, run_id, stage_ids)

    assert len(query_fn.calls) == 2, "one SDK query per stage"

    first, second = query_fn.options_seen
    assert first is not second, "the second stage reused the first stage's options"

    for options in (first, second):
        assert options.resume is None, "a stage must never resume a prior session"
        assert options.continue_conversation is False
        assert options.fork_session is False
        assert options.session_id is None
        assert options.permission_mode == "dontAsk"


async def test_a_second_run_shares_nothing_with_the_first(clean_ops_tables):
    """
    The literal wording of REQ-031: `resume` never crosses a pipeline-RUN
    boundary. Two runs back to back, and the second must carry no trace of the
    first.
    """
    conn = clean_ops_tables

    run_one = create_run(conn, None, "tracer", ["collect"])
    stage_one = conn.execute(
        "SELECT id FROM pipeline_stages WHERE run_id = %s", (run_one,)
    ).fetchone()[0]
    claim_stage(conn, stage_one)
    q1 = RecordingQuery(success_stream(PAYLOAD_A, session_id=SESSION_A))
    await run_agent_stage(conn, run_one, stage_one, "go", TracerReport, query_fn=q1)
    conn.execute(
        "UPDATE pipeline_runs SET status = 'completed' WHERE id = %s", (run_one,)
    )

    run_two = create_run(conn, None, "tracer", ["collect"])
    stage_two = conn.execute(
        "SELECT id FROM pipeline_stages WHERE run_id = %s", (run_two,)
    ).fetchone()[0]
    claim_stage(conn, stage_two)
    q2 = RecordingQuery(success_stream(PAYLOAD_B, session_id=SESSION_B))
    await run_agent_stage(conn, run_two, stage_two, "go", TracerReport, query_fn=q2)

    assert q2.options_seen[0].resume is None
    assert q2.options_seen[0].continue_conversation is False

    blob = "".join(dump_ops_tables(conn).values())
    assert SESSION_A not in blob and SESSION_B not in blob
    assert not UUID_RE.findall(blob)
