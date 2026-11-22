"""
Per-job misfire grace, and the startup catch-up for restart-swallowed crons.

The two halves of one review finding (2026-09-11): the scheduler-wide
`misfire_grace_time=3600` silently DROPPED a weekly or monthly cron whose
fire time slid past during a >1h suspend, and a fire time missed across a
RESTART never existed for APScheduler at all (MemoryJobStore, jobs
re-registered fresh at startup). Cron jobs now carry a day-plus grace, and
`startup_catchup_job` asks the DATABASE whether each enabled cron pipeline
has run since its most recent scheduled fire time.
"""

from __future__ import annotations

import datetime as dt

import pytest

from orchestrator.scheduler import (
    CRON_MISFIRE_GRACE_SECONDS,
    JOB_DEFAULTS,
    _previous_monthly_fire,
    _previous_weekly_fire,
    build_scheduler,
    startup_catchup_job,
)


# ---------------------------------------------------------------------------
# Per-job grace
# ---------------------------------------------------------------------------


def test_cron_jobs_carry_the_long_grace_and_interval_jobs_the_default():
    scheduler = build_scheduler(
        register_generation=True,
        register_publish=True,
        register_research=True,
        register_strategy=True,
        register_learning=True,
    )
    try:
        jobs = {job.id: job for job in scheduler.get_jobs()}
    finally:
        scheduler.remove_all_jobs()

    cron_ids = {
        "trigger:research",
        "trigger:strategy",
        "trigger:learning",
        "job:backup",
        "job:metrics",
        "job:restore_verify",
        "job:retention",
    }
    for job_id in cron_ids:
        assert jobs[job_id].misfire_grace_time == CRON_MISFIRE_GRACE_SECONDS, job_id
    # And the grace really is a day-plus: a monthly fire missed during a
    # long suspend must survive until the machine wakes the next day.
    assert CRON_MISFIRE_GRACE_SECONDS > 24 * 3600

    # Interval jobs keep the one-hour default -- they re-fire minutes later
    # anyway, and a dropped misfire costs one period, not a cadence.
    #
    # ASSERTED AS THE CHAIN, not as an attribute, and the difference is a fact
    # about APScheduler rather than about this scheduler. `BaseScheduler.
    # add_job` sets `misfire_grace_time` on a Job only when the CALLER passes
    # one; the `job_defaults` are filled in by `_real_add_job`, which runs when
    # the scheduler STARTS. Before then a default-carrying job has no such
    # attribute at all -- `Job` uses `__slots__`, so reading it raises
    # AttributeError rather than returning None.
    #
    # This test cannot start the scheduler to get past that: `build_scheduler`
    # returns a BlockingScheduler, whose `start()` runs the main loop and does
    # not return. So what is checked is the two links that produce the outcome
    # -- the interval jobs override NOTHING, and the defaults they will inherit
    # carry the hour.
    #
    # Worth recording that the assertion this replaces had NEVER passed. It was
    # written in 7127e29 alongside JOB_DEFAULTS itself, expecting the default to
    # be readable at build time, and went unnoticed because every other test in
    # the module is green.
    for job_id in ("trigger:tracer", "job:reaper", "job:health",
                   "trigger:generation", "trigger:publish"):
        assert not hasattr(jobs[job_id], "misfire_grace_time"), (
            f"{job_id} now sets its own misfire_grace_time, so it no longer "
            f"inherits JOB_DEFAULTS and this test is not describing it"
        )
    assert JOB_DEFAULTS["misfire_grace_time"] == 3600
    assert scheduler._job_defaults["misfire_grace_time"] == 3600, (
        "the scheduler was not built with JOB_DEFAULTS, so nothing would "
        "supply the interval grace at startup"
    )


# ---------------------------------------------------------------------------
# Previous-fire-time arithmetic
# ---------------------------------------------------------------------------


def test_previous_weekly_fire_before_and_after_the_slot():
    # A Friday. The most recent Monday 07:00 is four days back.
    now = dt.datetime(2026, 9, 11, 12, 0).astimezone()
    fire = _previous_weekly_fire(now, "mon", 7, 0)
    assert (fire.weekday(), fire.hour, fire.minute) == (0, 7, 0)
    assert (now - fire).days == 4

    # A Monday BEFORE 07:00: the slot has not happened yet this week, so the
    # previous fire is LAST Monday.
    early_monday = dt.datetime(2026, 9, 7, 6, 0).astimezone()
    fire = _previous_weekly_fire(early_monday, "mon", 7, 0)
    assert fire.weekday() == 0
    assert (early_monday - fire).days == 6  # 6 days 23 hours


def test_previous_monthly_fire_handles_month_boundaries():
    now = dt.datetime(2026, 9, 11, 12, 0).astimezone()
    fire = _previous_monthly_fire(now, 1, 4, 45)
    assert (fire.month, fire.day, fire.hour, fire.minute) == (9, 1, 4, 45)

    # Before the slot in the current month: previous month's fire. March 2nd
    # against day 8 crosses into February, whose length must not matter.
    early = dt.datetime(2026, 3, 2, 0, 0).astimezone()
    fire = _previous_monthly_fire(early, 8, 5, 15)
    assert (fire.year, fire.month, fire.day) == (2026, 2, 8)


# ---------------------------------------------------------------------------
# The catch-up itself
# ---------------------------------------------------------------------------


@pytest.fixture()
def _research_enabled(monkeypatch):
    """Enable exactly the research cadence, whatever invariants.yaml says."""
    from config import settings

    monkeypatch.setattr(settings, "research_trigger_enabled", lambda: True)
    monkeypatch.setattr(settings, "strategy_trigger_enabled", lambda: False)
    monkeypatch.setattr(settings, "learning_trigger_enabled", lambda: False)


@pytest.mark.slow
def test_a_missed_cadence_is_fired_once(clean_ops_tables, monkeypatch,
                                         _research_enabled):
    conn = clean_ops_tables
    # A research run from WELL before the most recent Monday 07:00 slot.
    conn.execute(
        "INSERT INTO pipeline_runs (asset_id, pipeline_type, status, started_at) "
        "VALUES (NULL, 'research', 'completed', now() - make_interval(days => 30))"
    )
    fired = []
    import orchestrator.main as orchestrator_main

    monkeypatch.setattr(
        orchestrator_main,
        "trigger_research_pipeline",
        lambda notifier=None: fired.append("research") or {},
    )

    results = startup_catchup_job()

    assert results["research"] == "fired"
    assert fired == ["research"]
    marker = conn.execute(
        "SELECT count(*) FROM events WHERE category = 'scheduler.catchup_fired'"
    ).fetchone()[0]
    assert marker == 1


@pytest.mark.slow
def test_a_cadence_that_already_ran_this_period_is_left_alone(
    clean_ops_tables, monkeypatch, _research_enabled
):
    conn = clean_ops_tables
    conn.execute(
        "INSERT INTO pipeline_runs (asset_id, pipeline_type, status, started_at) "
        "VALUES (NULL, 'research', 'completed', now())"
    )
    import orchestrator.main as orchestrator_main

    monkeypatch.setattr(
        orchestrator_main,
        "trigger_research_pipeline",
        lambda notifier=None: pytest.fail("must not fire a current cadence"),
    )

    results = startup_catchup_job()

    assert results["research"] == "current"


@pytest.mark.slow
def test_a_never_run_pipeline_is_not_fired_retroactively(
    clean_ops_tables, monkeypatch, _research_enabled
):
    """
    A freshly enabled cadence starts at its NEXT scheduled time. Firing a
    paid pipeline the moment the service restarts after a flag flip is a
    spend nobody scheduled.
    """
    import orchestrator.main as orchestrator_main

    monkeypatch.setattr(
        orchestrator_main,
        "trigger_research_pipeline",
        lambda notifier=None: pytest.fail("must not fire with no history"),
    )

    results = startup_catchup_job()

    assert results["research"] == "no_history"


@pytest.mark.slow
def test_a_deliberate_skip_counts_as_trigger_evidence(
    clean_ops_tables, monkeypatch, _research_enabled
):
    """
    A trigger that ran and declined (preflight, backoff) is not a dead
    cadence, and re-firing it would only make it decline again.
    """
    conn = clean_ops_tables
    from db.client import log_event

    log_event(conn, "research.tick_skipped_preflight", problems=[])
    import orchestrator.main as orchestrator_main

    monkeypatch.setattr(
        orchestrator_main,
        "trigger_research_pipeline",
        lambda notifier=None: pytest.fail("a skip is evidence, not silence"),
    )

    results = startup_catchup_job()

    assert results["research"] == "current"


def test_disabled_pipelines_are_not_consulted(monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, "research_trigger_enabled", lambda: False)
    monkeypatch.setattr(settings, "strategy_trigger_enabled", lambda: False)
    monkeypatch.setattr(settings, "learning_trigger_enabled", lambda: False)

    results = startup_catchup_job()

    assert results == {
        "research": "disabled",
        "strategy": "disabled",
        "learning": "disabled",
        "weekly_calendar": "disabled",
    }


# ---------------------------------------------------------------------------
# 2026-11-21: the catch-up is periodic and covers the weekly calendar
# ---------------------------------------------------------------------------


def test_the_catchup_also_runs_periodically():
    """
    The desktop sleeps with the process alive; a frozen process wakes past
    the grace with no restart, so a startup-only catch-up never runs.
    """
    from orchestrator.scheduler import CATCHUP_INTERVAL_MINUTES

    scheduler = build_scheduler(
        register_generation=False,
        register_publish=False,
        register_research=False,
        register_strategy=False,
        register_learning=False,
    )
    try:
        jobs = {job.id: job for job in scheduler.get_jobs()}
    finally:
        scheduler.remove_all_jobs()
    periodic = jobs["job:catchup_periodic"]
    assert periodic.func is startup_catchup_job
    assert periodic.trigger.interval == dt.timedelta(minutes=CATCHUP_INTERVAL_MINUTES)
    assert "job:catchup" in jobs  # the startup one-shot is kept


@pytest.fixture()
def _only_strategy_enabled(monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, "research_trigger_enabled", lambda: False)
    monkeypatch.setattr(settings, "strategy_trigger_enabled", lambda: True)
    monkeypatch.setattr(settings, "learning_trigger_enabled", lambda: False)


@pytest.mark.slow
def test_a_missed_weekly_calendar_tick_is_caught_up_once(
    clean_ops_tables, monkeypatch, _only_strategy_enabled
):
    """
    The 2026-11-12 miss: the last tick completed weeks ago, so the most
    recent Thursday slot has no evidence. Fired once; the next hourly sweep
    finds the catch-up's own marker and leaves it alone.
    """
    conn = clean_ops_tables
    conn.execute(
        "INSERT INTO events (ts, category, detail) VALUES "
        "(now() - make_interval(days => 30), "
        "'strategy.weekly_calendar_tick_complete', '{}'::jsonb)"
    )
    fired = []
    import orchestrator.main as orchestrator_main

    monkeypatch.setattr(
        orchestrator_main,
        "trigger_weekly_calendar_tick",
        lambda notifier=None: fired.append("tick") or {},
    )
    monkeypatch.setattr(
        orchestrator_main,
        "trigger_strategy_pipeline",
        lambda notifier=None: pytest.fail("strategy has no history here"),
    )

    first = startup_catchup_job()
    second = startup_catchup_job()

    assert first["weekly_calendar"] == "fired"
    assert first["strategy"] == "no_history"
    assert second["weekly_calendar"] == "current"
    assert fired == ["tick"]


@pytest.mark.slow
def test_a_failing_catchup_is_not_refired_every_hour(
    clean_ops_tables, monkeypatch, _research_enabled
):
    """
    A trigger that raises before leaving a run row must not be re-fired by
    every periodic sweep until its next slot -- one catch-up per missed slot.
    """
    conn = clean_ops_tables
    conn.execute(
        "INSERT INTO pipeline_runs (asset_id, pipeline_type, status, started_at) "
        "VALUES (NULL, 'research', 'completed', now() - make_interval(days => 30))"
    )
    calls = []
    import orchestrator.main as orchestrator_main

    def _boom(notifier=None):
        calls.append(1)
        raise RuntimeError("trigger died before opening a run")

    monkeypatch.setattr(orchestrator_main, "trigger_research_pipeline", _boom)

    first = startup_catchup_job()
    second = startup_catchup_job()

    assert first["research"] == "fired_and_failed"
    assert second["research"] == "current"
    assert calls == [1]
