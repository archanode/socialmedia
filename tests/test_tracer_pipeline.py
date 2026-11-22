"""
The tracer proof: one pipeline, one path, end to end (ROADMAP criterion 1).

This is deliberately NOT a set of per-layer unit tests. Its whole value is that
it exercises the real chain -- a real child process, the real entrypoint, the
real state machine, the real Supabase database -- and asserts against committed
rows. Mocking any link would remove the only thing this test knows that a unit
test does not.
"""

from __future__ import annotations

import subprocess
import sys

import pytest

from tests.conftest import REPO_ROOT, VENV_PYTHON


def _run_once(child_env, timeout=120):
    """Launch `python -m orchestrator.main --run-once` as a real child process."""
    interpreter = str(VENV_PYTHON) if VENV_PYTHON.exists() else sys.executable
    return subprocess.run(
        [interpreter, "-m", "orchestrator.main", "--run-once"],
        cwd=str(REPO_ROOT),
        env=child_env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


@pytest.mark.slow
def test_tracer_pipeline_runs_end_to_end(clean_ops_tables, child_env):
    conn = clean_ops_tables

    result = _run_once(child_env)
    assert result.returncode == 0, (
        f"--run-once exited {result.returncode}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )

    # --- exactly one tracer run, completed ---------------------------------
    runs = conn.execute(
        "SELECT id, status, started_at, completed_at FROM pipeline_runs "
        "WHERE pipeline_type = 'tracer'"
    ).fetchall()
    assert len(runs) == 1, f"expected exactly one tracer run, got {runs}"
    run_id, status, started_at, completed_at = runs[0]
    assert status == "completed"
    assert started_at is not None
    assert completed_at is not None

    # --- both stages completed exactly once, in order ----------------------
    stages = conn.execute(
        "SELECT stage_name, status, started_at, completed_at, output_json "
        "FROM pipeline_stages WHERE run_id = %s ORDER BY id",
        (run_id,),
    ).fetchall()
    assert [s[0] for s in stages] == ["collect", "report"]
    for stage_name, stage_status, s_started, s_completed, output in stages:
        assert stage_status == "completed", f"{stage_name} is {stage_status}"
        assert s_started is not None, f"{stage_name} has no started_at"
        assert s_completed is not None, f"{stage_name} has no completed_at"
        assert output, f"{stage_name} persisted no output_json"

    # --- every transition is in the forensic log ---------------------------
    categories = [
        r[0]
        for r in conn.execute("SELECT category FROM events ORDER BY id").fetchall()
    ]
    assert categories.count("tracer.collected") == 1, categories
    assert categories.count("tracer.reported") == 1, categories
    assert categories.count("stage.completed") == 2, categories
    assert "run.created" in categories


@pytest.mark.slow
def test_second_run_once_does_not_duplicate_an_active_run(clean_ops_tables, child_env):
    """
    The idempotent-launch guard (D-20).

    Running the entrypoint twice back to back must not leave two runs behind.
    The first completes; the second finds no ACTIVE run (a completed one is not
    active) and starts a fresh one -- which is correct, and distinct from the
    thing that would be a bug: a second run created while the first is still
    in flight. That case is covered by create_run raising ActiveRunExists, and
    by the crash-resume test, where the first run is genuinely still active.
    """
    conn = clean_ops_tables

    first = _run_once(child_env)
    assert first.returncode == 0, first.stderr
    second = _run_once(child_env)
    assert second.returncode == 0, second.stderr

    statuses = [
        r[0]
        for r in conn.execute(
            "SELECT status FROM pipeline_runs WHERE pipeline_type = 'tracer' "
            "ORDER BY id"
        ).fetchall()
    ]
    assert statuses == ["completed", "completed"], statuses


def test_active_run_is_not_duplicated(clean_ops_tables):
    """
    Directly: while a run is active, create_run refuses rather than duplicating.

    This is the guard the scheduler leans on, tested at the level it actually
    lives at rather than through the process boundary.
    """
    from orchestrator.state_machine import ActiveRunExists, create_run

    conn = clean_ops_tables
    run_id = create_run(conn, None, "tracer", ["collect", "report"])

    with pytest.raises(ActiveRunExists) as excinfo:
        create_run(conn, None, "tracer", ["collect", "report"])
    assert excinfo.value.run_id == run_id

    count = conn.execute(
        "SELECT count(*) FROM pipeline_runs WHERE pipeline_type = 'tracer'"
    ).fetchone()[0]
    assert count == 1


def test_process_env_caps_are_set_by_the_entrypoint(child_env):
    """
    REQ-009: the subagent caps are explicit at process start.

    Asserted by reading them back out of a real child process's environment,
    not by inspecting the source -- the requirement is about the running
    process, and source inspection would pass even if the lines never executed.
    """
    interpreter = str(VENV_PYTHON) if VENV_PYTHON.exists() else sys.executable
    result = subprocess.run(
        [
            interpreter,
            "-c",
            "import orchestrator.main, os;"
            "print(os.environ['CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH'],"
            "os.environ['CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS'])",
        ],
        cwd=str(REPO_ROOT),
        env=child_env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    depth, concurrent = result.stdout.split()
    assert int(depth) >= 1
    assert int(concurrent) >= 1


def test_scheduler_registers_the_tracer_trigger_and_the_reaper():
    """
    Both jobs exist with explicit, stable ids.

    The reaper job is not optional garnish: without it a hard-killed stage stays
    committed as 'running' forever, is never claimable again, and the run wedges
    silently. A scheduler that starts without it looks perfectly healthy.
    """
    from orchestrator.scheduler import build_scheduler

    # The flag-driven triggers are pinned OFF here, deliberately. This test
    # asserts the STATIC roster with exact equality, and reading the flags
    # from the real invariants.yaml made it measure the operator's current
    # cadence configuration instead: the moment `publish_trigger_enabled`
    # and `generation_trigger_enabled` were flipped on (2026-09, by design),
    # this test went red on an intended state. The flag-driven registrations
    # have their own tests; this one owns the jobs that are always there.
    scheduler = build_scheduler(
        register_publish=False,
        register_generation=False,
        register_research=False,
        register_strategy=False,
        register_learning=False,
        # `register_maintainer` too, since 2026-09-26. It is flag-driven like
        # the five above -- `build_scheduler` reads
        # `maintainer_trigger_enabled` when it is None -- so leaving it unpinned
        # made this test measure the operator's current configuration again,
        # which is the exact drift the note above describes. It went red the
        # hour the maintainer was switched on.
        register_maintainer=False,
    )
    try:
        job_ids = {job.id for job in scheduler.get_jobs()}
    finally:
        scheduler.remove_all_jobs()

    # Exact equality, not a subset. A job that appears without anybody meaning
    # it to is as much a problem as one that goes missing -- a duplicate trigger
    # or a stray leftover id would both launch work nobody scheduled.
    # `job:backup` and `job:health` were added by plan 01-06; `job:metrics` by
    # plan 02-05 (REQ-016's daily collector, D-42). This assertion failing on a
    # deliberate addition is the check working: a new scheduled job is a new
    # thing running unattended on this machine every day, and it should have to
    # be written down here before it does.
    # `job:restore_verify` (weekly D-60 restore proof), `job:retention` (the
    # monthly growth sweep) and `job:catchup` (the one-shot missed-cadence
    # check at startup) were added 2026-09-11 -- written down here, as this
    # assertion demands, before they run unattended.
    # `job:community_ingest` (own-post comment polling, REQ-003-clean) was added
    # the same day: it lives in the ops group, so it is on whenever register_ops
    # is -- written down here before it runs unattended. (`trigger:weekly_calendar`
    # is NOT here: it gates on register_strategy, which is False in this build.)
    assert job_ids == {
        "trigger:tracer",
        "job:reaper",
        "job:backup",
        "job:health",
        "job:metrics",
        "job:restore_verify",
        "job:retention",
        "job:catchup",
        # The same sweep hourly (2026-11-21): a sleeping desktop's frozen
        # process wakes past the grace with no restart to trigger the one-shot.
        "job:catchup_periodic",
        "job:community_ingest",
    }, job_ids


def test_the_maintainer_trigger_registers_only_when_it_is_switched_on():
    """
    The flag-driven half, which had no test at all until 2026-09-26.

    The maintainer was enabled that day and nothing asserted that it registers,
    that it registers ONCE, or that it stays away when the flag is false. An
    unattended job with no test is what `test_scheduler_registers_the_tracer_
    trigger_and_the_reaper` exists to make impossible, and the maintainer
    slipped past it by being flag-driven.

    HOURLY, not every ten minutes like the health job it reads: the sweep is
    free but the findings it acts on are not urgent enough to warrant the
    duplication, and a declining agent that runs six times an hour is six times
    the chance of acting on a transient.
    """
    from orchestrator.scheduler import MAINTAINER_INTERVAL_MINUTES, build_scheduler

    off = build_scheduler(register_maintainer=False)
    try:
        assert "job:maintainer" not in {job.id for job in off.get_jobs()}
    finally:
        off.remove_all_jobs()

    on = build_scheduler(register_maintainer=True)
    try:
        jobs = [job for job in on.get_jobs() if job.id == "job:maintainer"]
        assert len(jobs) == 1, "the maintainer registered more than once"
        # 15 minutes since 2026-10-02: the sweep now closes routine dead
        # letters before three of them pause an asset for six hours.
        assert MAINTAINER_INTERVAL_MINUTES == 15
    finally:
        on.remove_all_jobs()
