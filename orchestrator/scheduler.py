"""
APScheduler wiring.

Two choices here are load-bearing and both follow from D-20's rule that
durability lives in `pipeline_runs`/`pipeline_stages`, not in the scheduler:

BlockingScheduler, not BackgroundScheduler
    BackgroundScheduler is for embedding a scheduler inside a process that is
    also doing other work. This process's entire job is triggering and driving
    stages, so blocking the main thread is exactly right -- and under NSSM it
    removes the need for a hand-rolled `while True: sleep()` keep-alive, which
    is one more thing that can be got wrong.

MemoryJobStore (the default), explicitly NOT SQLAlchemyJobStore
    Persisting APScheduler's own job definitions would put durability in a
    second place that can disagree with the first, and it reintroduces a
    documented pickling failure mode (`TypeError: can't pickle _thread._local
    objects`). Jobs are therefore registered fresh at every startup from static
    Python, with an explicit `id=` and `replace_existing=True` -- so a restart
    converges on the declared schedule instead of accumulating duplicates.

`coalesce=True` matters for the reboot case specifically: a scheduler that was
down through several trigger windows (a Windows Update reboot, say) collapses
the backlog into a single fire on restart rather than a burst. That is a second
layer of defense, not the primary one -- the real guard against a double-launched
pipeline is the idempotent-launch check inside `create_run`.
"""

from __future__ import annotations

import logging

from apscheduler.schedulers.blocking import BlockingScheduler

logger = logging.getLogger(__name__)

# How often the reaper looks for stale-heartbeat stages. Well below the 5-minute
# staleness threshold it applies, so a crash is noticed promptly rather than
# waiting out a full interval on top of the threshold.
REAPER_INTERVAL_MINUTES = 2

JOB_DEFAULTS = {
    "coalesce": True,
    # An hour of grace: a trigger missed during a reboot should still fire once
    # the machine is back, rather than being silently dropped as too late.
    "misfire_grace_time": 3600,
}


def build_scheduler(
    *,
    register_tracer: bool = True,
    register_reaper: bool = True,
    notifier=None,
) -> BlockingScheduler:
    """
    Construct the scheduler with this process's jobs registered.

    Kept separate from `start()` so tests can inspect the registered jobs
    without launching a blocking loop.
    """
    scheduler = BlockingScheduler(job_defaults=JOB_DEFAULTS)

    if register_tracer:
        from orchestrator.main import trigger_tracer_pipeline

        scheduler.add_job(
            trigger_tracer_pipeline,
            trigger="interval",
            minutes=15,
            id="trigger:tracer",
            replace_existing=True,
            kwargs={"notifier": notifier},
        )

    if register_reaper:
        from orchestrator.reaper import reap_job

        # The reaper keeps its production staleness default (5 minutes). It runs
        # more often than that threshold so a crash is noticed promptly rather
        # than waiting out a full interval on top of the threshold. Without this
        # job, a hard-killed stage stays committed as 'running' forever and is
        # never claimable again -- the run is wedged, silently.
        scheduler.add_job(
            reap_job,
            trigger="interval",
            minutes=REAPER_INTERVAL_MINUTES,
            id="job:reaper",
            replace_existing=True,
        )

    return scheduler
