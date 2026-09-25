"""
REQ-014 / ROADMAP criterion 2: kill the process mid-stage, restart it, and show
the run complete without repeating a completed stage or skipping the
interrupted one.

The kill is real. `proc.kill()` on Windows is `TerminateProcess` -- no cleanup
handlers, no atexit, no chance for the child to tidy up its own database rows.
That is not an artificially harsh choice: `nssm stop` frequently degenerates into
exactly the same hard kill because `GenerateConsoleCtrlEvent` often cannot reach
a service-wrapped process, so this IS the realistic production case. A test that
mocks the restart would prove nothing about it.

These tests hit the real Supabase database and cannot avoid it. The premise
being tested is that state survives process death, which requires the state to
be genuinely COMMITTED -- a child process cannot observe rows inside the test
process's uncommitted transaction, so the usual rollback-isolation trick would
leave nothing to resume from.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time

import pytest

from db.client import log_event

# Imported for its side effect: it populates STAGE_REGISTRY with the tracer
# stage bodies. Without it, an in-process resume_run finds no body for 'collect'
# and dead-letters the run on its first stage -- which is correct behaviour, but
# not the behaviour these tests are about. The subprocess tests get this for
# free because orchestrator.main imports it.
from orchestrator import stages as _stages  # noqa: F401
from orchestrator.reaper import reap_stale_runs
from orchestrator.state_machine import (
    STAGE_REGISTRY,
    create_run,
    find_active_run,
    load_stages,
    resume_run,
)
from tests.conftest import REPO_ROOT, VENV_PYTHON

MARKER_POLL_TIMEOUT_SECONDS = 120


def _interpreter() -> str:
    return str(VENV_PYTHON) if VENV_PYTHON.exists() else sys.executable


def _stage_map(conn, run_id) -> dict[str, dict]:
    return {s["stage_name"]: s for s in load_stages(conn, run_id)}


def _event_count(conn, category) -> int:
    return conn.execute(
        "SELECT count(*) FROM events WHERE category = %s", (category,)
    ).fetchone()[0]


# ---------------------------------------------------------------------------
# Test 1 -- the REQ-014 contract
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_hard_kill_mid_stage_then_resume(clean_ops_tables, child_env, tmp_path):
    conn = clean_ops_tables
    marker = tmp_path / "paused.marker"

    env = {
        **child_env,
        "PIPELINE_TEST_PAUSE_AT_STAGE": "report",
        "PIPELINE_TEST_PAUSE_MARKER": str(marker),
    }

    proc = subprocess.Popen(
        [_interpreter(), "-m", "orchestrator.main", "--run-once"],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )

    # Poll for the marker, never a fixed sleep. A fixed sleep is how this kind
    # of test silently starts killing the child before or after the intended
    # point and asserting on whatever it finds.
    deadline = time.monotonic() + MARKER_POLL_TIMEOUT_SECONDS
    try:
        while not marker.exists():
            if proc.poll() is not None:
                out = proc.stdout.read() if proc.stdout else ""
                pytest.fail(
                    f"child exited (rc={proc.returncode}) before reaching the "
                    f"pause point:\n{out}"
                )
            if time.monotonic() > deadline:
                pytest.fail("child never reached the pause point")
            time.sleep(0.1)

        # TerminateProcess. No graceful shutdown, no chance to write a status.
        proc.kill()
        proc.wait(timeout=10)
    finally:
        if proc.poll() is None:  # pragma: no cover - safety net
            proc.kill()
            proc.wait(timeout=10)

    assert proc.returncode is not None, "child did not actually die"

    # --- state immediately after the kill ----------------------------------
    runs = conn.execute(
        "SELECT id, status FROM pipeline_runs WHERE pipeline_type = 'tracer'"
    ).fetchall()
    assert len(runs) == 1, f"expected one run, got {runs}"
    run_id = runs[0][0]

    stages = _stage_map(conn, run_id)
    assert stages["collect"]["status"] == "completed"

    # EXACTLY 'running' -- not 'running' or 'interrupted'.
    #
    # This assertion is what proves the kill was hard. A process given any
    # chance to clean up would have written 'interrupted' itself; accepting
    # that value here would let a soft kill pass while claiming to have tested
    # a hard one, which is the failure mode this whole test exists to rule out.
    assert stages["report"]["status"] == "running", (
        f"report is {stages['report']['status']!r}, expected exactly 'running'. "
        f"If it is 'interrupted', the child got a chance to clean up and the "
        f"kill was not hard."
    )

    # The interrupted stage's work never happened.
    assert _event_count(conn, "tracer.reported") == 0

    # --- the reaper adjudicates --------------------------------------------
    #
    # stale_after_minutes=0 is REQUIRED here and is not incidental. The default
    # of 5 matches ZERO rows in this test: the killed stage's heartbeat_at is
    # only seconds old. The reaper would silently no-op, the row would stay
    # 'running', and claim_stage's CAS predicate (status IN
    # ('pending','interrupted')) would then match nothing on relaunch --
    # deadlocking the very resume this test exists to prove, deterministically,
    # on every single run. Passing 0 makes the predicate `heartbeat_at < now()`,
    # which the killed row satisfies.
    #
    # It is TEST-ONLY. In production it would also flip a legitimately-running
    # concurrent stage, which is harmless in an isolated test database and wrong
    # on a live system -- the scheduled reaper keeps the 5-minute default.
    reaped = reap_stale_runs(conn, stale_after_minutes=0)
    assert [r["stage_name"] for r in reaped] == ["report"], reaped

    stages = _stage_map(conn, run_id)
    assert stages["report"]["status"] == "interrupted"

    run_status = conn.execute(
        "SELECT status FROM pipeline_runs WHERE id = %s", (run_id,)
    ).fetchone()[0]
    assert run_status == "interrupted", (
        "the reaper must flip the owning run once all its stages are "
        "terminal-or-interrupted, or the relaunch will not recognise it as "
        "active-and-resumable"
    )

    # --- relaunch, no pause seam -------------------------------------------
    resumed = subprocess.run(
        [_interpreter(), "-m", "orchestrator.main", "--run-once"],
        cwd=str(REPO_ROOT),
        env=child_env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert resumed.returncode == 0, (
        f"resume exited {resumed.returncode}\n"
        f"stdout:\n{resumed.stdout}\nstderr:\n{resumed.stderr}"
    )

    # --- the actual contract ------------------------------------------------
    total_runs = conn.execute("SELECT count(*) FROM pipeline_runs").fetchone()[0]
    assert total_runs == 1, (
        "the relaunch must RESUME the interrupted run, not start a second one"
    )

    final = conn.execute(
        "SELECT id, status FROM pipeline_runs WHERE pipeline_type = 'tracer'"
    ).fetchone()
    assert final[0] == run_id, "resumed a different run_id"
    assert final[1] == "completed"

    stages = _stage_map(conn, run_id)
    assert stages["collect"]["status"] == "completed"
    assert stages["report"]["status"] == "completed", "the interrupted stage was skipped"

    # NOT REPEATED: collect ran exactly once across a kill and a full restart.
    # The event count is the evidence -- a re-executed stage body would have
    # written a second row.
    assert _event_count(conn, "tracer.collected") == 1, (
        "the already-completed 'collect' stage was re-executed on resume"
    )
    # NOT SKIPPED: the interrupted stage's body actually ran on resume.
    assert _event_count(conn, "tracer.reported") == 1


# ---------------------------------------------------------------------------
# Test 2 -- the reaper itself (pure DB, fast)
# ---------------------------------------------------------------------------


def test_reaper_marks_only_stale_running_stages(clean_ops_tables):
    conn = clean_ops_tables
    run_id = create_run(conn, None, "tracer", ["collect", "report"])
    stages = load_stages(conn, run_id)
    stale_id, fresh_id = stages[0]["id"], stages[1]["id"]

    conn.execute(
        """
        UPDATE pipeline_stages
           SET status = 'running', started_at = now(),
               heartbeat_at = now() - interval '10 minutes'
         WHERE id = %s
        """,
        (stale_id,),
    )
    conn.execute(
        """
        UPDATE pipeline_stages
           SET status = 'running', started_at = now(), heartbeat_at = now()
         WHERE id = %s
        """,
        (fresh_id,),
    )

    reaped = reap_stale_runs(conn, stale_after_minutes=5)

    assert [r["id"] for r in reaped] == [stale_id], reaped

    by_id = {s["id"]: s["status"] for s in load_stages(conn, run_id)}
    assert by_id[stale_id] == "interrupted"
    assert by_id[fresh_id] == "running", "a live stage was reaped out from under itself"

    rows = conn.execute(
        "SELECT detail FROM events WHERE category = 'reaper.marked_interrupted'"
    ).fetchall()
    assert len(rows) == 1, "one event per reaped row"
    detail = rows[0][0]
    if isinstance(detail, str):
        detail = json.loads(detail)
    assert detail["stage_id"] == stale_id
    assert detail["stage_name"] == "collect"


def test_reaper_is_a_noop_when_nothing_is_stale(clean_ops_tables):
    conn = clean_ops_tables
    run_id = create_run(conn, None, "tracer", ["collect"])
    conn.execute(
        "UPDATE pipeline_stages SET status='running', heartbeat_at=now() "
        "WHERE run_id=%s",
        (run_id,),
    )
    assert reap_stale_runs(conn, stale_after_minutes=5) == []
    assert _event_count(conn, "reaper.marked_interrupted") == 0


# ---------------------------------------------------------------------------
# Test 3 -- the failure path (ROADMAP criterion 3, data half)
# ---------------------------------------------------------------------------


def _exploding_stage(run_id, stage_id, conn):
    log_event(conn, "tracer.boom_attempted", run_id=run_id, stage_id=stage_id)
    raise RuntimeError("stage body exploded on purpose")


@pytest.mark.slow
def test_failed_stage_dead_letters_and_leaves_run_resumable(clean_ops_tables):
    conn = clean_ops_tables
    STAGE_REGISTRY["boom"] = _exploding_stage
    try:
        run_id = create_run(conn, None, "tracer", ["collect", "boom"])
        status = resume_run(conn, run_id)
        assert status == "failed"

        stages = _stage_map(conn, run_id)
        # The sibling that succeeded is untouched by its neighbour's failure.
        assert stages["collect"]["status"] == "completed"
        assert stages["boom"]["status"] == "failed"

        dead = conn.execute(
            """
            SELECT dl.error_payload, dl.resolved_at
              FROM dead_letter dl
              JOIN pipeline_stages ps ON ps.id = dl.stage_id
             WHERE ps.run_id = %s
            """,
            (run_id,),
        ).fetchall()
        assert len(dead) == 1, "the failure must land exactly one dead_letter row"
        payload, resolved_at = dead[0]
        if isinstance(payload, str):
            payload = json.loads(payload)
        assert "exploded on purpose" in payload["error"]
        assert payload["stage"] == "boom"
        assert resolved_at is None, "a fresh dead letter is unresolved"

        # Resumable: re-driving is accepted rather than rejected, and it does
        # not re-run the stage that already succeeded.
        again = resume_run(conn, run_id)
        assert again == "failed"
        assert _event_count(conn, "tracer.collected") == 1, (
            "re-driving a failed run re-executed an already-completed stage"
        )
    finally:
        STAGE_REGISTRY.pop("boom", None)


def test_a_failure_BEFORE_the_last_stage_still_reports_failed(clean_ops_tables):
    """
    The same failure, one position earlier -- which is a different bug entirely.

    `resume_run` deliberately BREAKS at a failed stage rather than driving past
    it, so every stage behind the failure stays 'pending'. If run status is
    derived by checking 'pending' before 'failed', the run then reports itself
    'running' forever and three things follow, none of them visible:

      1. `find_active_run` matches on ('running', 'interrupted'), so
         `create_or_resume_run` keeps handing back this same wedged run. A fresh
         run for the asset/pipeline can never be created again.
      2. Every scheduled trigger re-enters `resume_run`, re-hits the failed
         stage, and breaks. A no-progress loop, on the schedule, indefinitely.
      3. `sync_run_status` stamps `heartbeat_at = now()` on every call including
         that no-op -- so `ops.health._stalled_runs`, which pages only when a
         'running' run's heartbeat goes STALE, can never fire. The act of
         failing to make progress is what keeps the run looking alive.

    The sibling test above puts the failing stage LAST, so no 'pending' stage
    ever coexists with the 'failed' one and the precedence is never exercised.
    That is why this test puts it FIRST. The assertion that matters is not that
    the status string is prettier -- it is assertion 2 below, that the pipeline
    can still be scheduled afterwards.
    """
    conn = clean_ops_tables
    STAGE_REGISTRY["boom"] = _exploding_stage
    try:
        run_id = create_run(conn, None, "tracer", ["boom", "collect"])
        status = resume_run(conn, run_id)

        stages = _stage_map(conn, run_id)
        assert stages["boom"]["status"] == "failed"
        assert stages["collect"]["status"] == "pending", (
            "resume_run must NOT drive past a failed stage -- 'collect' running "
            "here would mean a later step executed on the strength of an earlier "
            "one that never happened"
        )

        # 1. The run is dead-lettered and must say so, even though work is queued
        #    behind the failure that will never now run.
        assert status == "failed", (
            "a run halted at a dead-lettered stage reported itself as still "
            "running -- the stages behind the failure are unreachable, so "
            "'pending' work is not evidence of progress"
        )

        # 2. The consequence that actually hurts: a wedged run that still looks
        #    active blocks every future run for this asset/pipeline forever.
        assert find_active_run(conn, None, "tracer") is None, (
            "the dead-lettered run is still considered ACTIVE, so "
            "create_or_resume_run will keep returning it and this pipeline can "
            "never start a new run again"
        )

        # 3. And it stays that way across re-drives -- the scheduled trigger
        #    case, which is how this would actually be encountered.
        again = resume_run(conn, run_id)
        assert again == "failed"
        assert find_active_run(conn, None, "tracer") is None
        assert _event_count(conn, "tracer.collected") == 0, (
            "'collect' sits behind the failure and must never have executed"
        )
    finally:
        STAGE_REGISTRY.pop("boom", None)


# ---------------------------------------------------------------------------
# The orphan run: 'running', with nothing running in it
# ---------------------------------------------------------------------------


def test_a_run_whose_stage_was_never_claimed_is_reaped(clean_ops_tables):
    """
    THE PRODUCTION GAP, 2026-09-25.

    `reap_stale_runs` keyed entirely on stages already in 'running' state. A run
    whose process died BEFORE it claimed a stage leaves that stage 'pending'
    with a NULL heartbeat, which matches that predicate zero times -- so the run
    row stayed 'running' forever and `create_run` refused every later run for
    the asset with `ActiveRunExists`. Word Match generation was wedged exactly
    that way and it took hand-written SQL to clear.

    The schema had anticipated it: `pipeline_runs.heartbeat_at` says "The
    reaper's input. A run whose heartbeat stops advancing is a run whose process
    died", and nothing read it.
    """
    conn = clean_ops_tables
    run_id = create_run(conn, None, "tracer", ["collect"])
    # The stage is left exactly as `create_run` made it: pending, no heartbeat.
    conn.execute(
        "UPDATE pipeline_runs SET heartbeat_at = now() - interval '30 minutes' "
        "WHERE id = %s",
        (run_id,),
    )

    reaped = reap_stale_runs(conn, stale_after_minutes=5)

    assert [r["run_id"] for r in reaped] == [run_id], reaped
    assert all(r["orphan_run"] for r in reaped)

    status = conn.execute(
        "SELECT status FROM pipeline_runs WHERE id = %s", (run_id,)
    ).fetchone()[0]
    assert status != "running", "the run still blocks create_run"

    # RESUMABLE, not dead: `claim_stage`'s CAS matches 'pending' and
    # 'interrupted', so the work is still there to be done.
    assert load_stages(conn, run_id)[0]["status"] == "interrupted"


def test_a_live_run_is_not_reaped_just_because_its_run_row_looks_stale(
    clean_ops_tables,
):
    """
    The `NOT EXISTS` is the safety, not the timestamp.

    A stage doing long work refreshes its OWN row; if the run row lags for any
    reason, reaping the run would re-enter a stage that is still executing --
    which is the exact hazard this module's docstring warns about.
    """
    conn = clean_ops_tables
    run_id = create_run(conn, None, "tracer", ["collect"])
    conn.execute(
        "UPDATE pipeline_stages SET status='running', heartbeat_at=now() "
        "WHERE run_id=%s",
        (run_id,),
    )
    conn.execute(
        "UPDATE pipeline_runs SET heartbeat_at = now() - interval '30 minutes' "
        "WHERE id = %s",
        (run_id,),
    )

    assert reap_stale_runs(conn, stale_after_minutes=5) == []
    assert conn.execute(
        "SELECT status FROM pipeline_runs WHERE id = %s", (run_id,)
    ).fetchone()[0] == "running"


def test_a_freshly_created_run_is_left_alone(clean_ops_tables):
    """
    A run is created and its stage claimed moments later. The window between
    the two must not be a reapable state, or the reaper races every launch.
    """
    conn = clean_ops_tables
    run_id = create_run(conn, None, "tracer", ["collect"])
    assert reap_stale_runs(conn, stale_after_minutes=5) == []
    assert conn.execute(
        "SELECT status FROM pipeline_runs WHERE id = %s", (run_id,)
    ).fetchone()[0] == "running"
