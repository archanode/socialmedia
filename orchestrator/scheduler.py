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

#: How often gate-passed work is offered to the operator.
#:
#: Ten minutes, shorter than generation's thirty, because this tick is cheap and
#: its latency is felt by a person. It makes no model call and no vendor call --
#: it reads a table and, at most, sends a Telegram message -- so the cost of
#: running it often is close to nothing, while the cost of running it rarely is
#: an approved post sitting unpublished for half an hour.
PUBLISH_INTERVAL_MINUTES = 10

# The health job (plan 01-06). Ten minutes is short enough that a stall is
# noticed within one reaper-recovery window of it becoming undeniable, and long
# enough that the checks' handful of aggregate queries are free.
HEALTH_INTERVAL_MINUTES = 10

# Daily backup, at an hour with nothing else scheduled. 03:30 local rather than
# on the hour: a snapshot that reads every table should not start in the same
# second as whatever else the machine does on the hour.
BACKUP_HOUR = 3
BACKUP_MINUTE = 30

# The generation trigger's interval, used only when an operator has enabled it
# in config/invariants.yaml. See the registration block below for why it is off
# by default and why thirty minutes rather than the tracer's fifteen.
GENERATION_INTERVAL_MINUTES = 30

# The metrics collector (plan 02-05, D-42). Its hour lives in
# `metrics/collector.py` next to the cadence constants it belongs with, and is
# imported rather than restated: two copies of a schedule disagree eventually,
# and the one that is wrong is always the one nobody is reading.

JOB_DEFAULTS = {
    "coalesce": True,
    # An hour of grace: a trigger missed during a reboot should still fire once
    # the machine is back, rather than being silently dropped as too late.
    "misfire_grace_time": 3600,
}


def build_scheduler(
    *,
    register_tracer: bool = True,
    register_publish: bool | None = None,
    register_reaper: bool = True,
    register_ops: bool = True,
    register_generation: bool | None = None,
    register_research: bool | None = None,
    register_strategy: bool | None = None,
    register_learning: bool | None = None,
    notifier=None,
) -> BlockingScheduler:
    """
    Construct the scheduler with this process's jobs registered.

    Kept separate from `start()` so tests can inspect the registered jobs
    without launching a blocking loop.

    `register_generation=None` reads `generation_trigger_enabled` from
    invariants.yaml, which ships FALSE. `register_research=None` reads
    `research_trigger_enabled`, which also ships FALSE. `register_strategy=None`
    reads `strategy_trigger_enabled`, which ships FALSE too. `register_learning
    =None` reads `learning_trigger_enabled`, FALSE as well -- four cadence flags
    now, every one of them off, and the four readers are deliberately the same
    shape so a fifth is written by pattern rather than by invention. An explicit
    True/False is for tests -- the operator's switch is the config file, not an argument,
    because a cadence that can be turned on from a keyword nobody greps for is
    a cadence that gets turned on by accident.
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

    if register_generation is None:
        from config import settings

        register_generation = settings.generation_trigger_enabled()

    if register_generation:
        from orchestrator.main import trigger_generation_pipeline

        # DISABLED BY DEFAULT, and the reason is T-03-22 rather than caution.
        # Stage 4 is the first stage that spends real money per tick, and the
        # calendar deciding what a post is about is Phase 5's. A generation
        # trigger firing every fifteen minutes with no calendar burns credits
        # on a cadence nobody chose -- the financial denial-of-service in this
        # phase's threat register. Turning it on is an operator edit to
        # `generation_trigger_enabled` in config/invariants.yaml, made once,
        # visibly, next to the spend cap it interacts with.
        #
        # The interval is long for the same reason the flag exists: a tick's
        # cheap job is polling in-flight renders, and its expensive job is
        # starting new ones. Thirty minutes comfortably outlasts a Kling render
        # while keeping a crashed submit's recovery inside the hour.
        #
        # No `kwargs` beyond the notifier: the registered callable's defaults
        # ARE the production wiring, the same rule `job:metrics` follows.
        scheduler.add_job(
            trigger_generation_pipeline,
            trigger="interval",
            minutes=GENERATION_INTERVAL_MINUTES,
            id="trigger:generation",
            replace_existing=True,
            kwargs={"notifier": notifier},
        )

    if register_publish is None:
        # Imported HERE, not relied on from an earlier block. Every flag block in
        # this function does its own local import, which makes `settings` a
        # local name for the whole body -- so referencing it before this line
        # raises UnboundLocalError rather than falling back to a module-level
        # import. Introduced and caught the same day, by a test that builds a
        # scheduler with no arguments; in production it would have stopped the
        # scheduler starting at all.
        from config import settings

        register_publish = settings.publish_trigger_enabled()

    if register_publish:
        from orchestrator.main import trigger_publish_pipeline

        # OFF BY DEFAULT like its siblings, but for a different reason, and the
        # difference is worth stating so nobody "fixes" it by leaving it on.
        # The others are off because they SPEND. This one is off because it
        # speaks to a human: it decides when the operator is asked to approve a
        # post, and a cadence nobody chose for that is a cadence that trains
        # somebody to tap Approve without reading.
        #
        # It cannot publish anything the operator has not approved -- both live
        # channels are `gated`, and the autonomy decision lives in
        # `channels.autonomy_level` -- so turning it on grants permission to
        # ASK, not to post.
        scheduler.add_job(
            trigger_publish_pipeline,
            trigger="interval",
            minutes=PUBLISH_INTERVAL_MINUTES,
            id="trigger:publish",
            replace_existing=True,
            kwargs={"notifier": notifier},
        )

    if register_research is None:
        from config import settings

        register_research = settings.research_trigger_enabled()

    if register_research:
        from orchestrator.main import trigger_research_pipeline
        from orchestrator.stages.research_stage import (
            RESEARCH_DAY_OF_WEEK,
            RESEARCH_HOUR,
            RESEARCH_MINUTE,
        )

        # DISABLED BY DEFAULT, T-04-24, and the T-03-22 precedent applied
        # deliberately rather than copied. Three reasons this one ships dark:
        #
        #  1. It SPENDS. Every tick tags competitor posts through Haiku and may
        #     pay for a selector heal. A weekly cadence nobody chose is a
        #     recurring bill nobody chose.
        #  2. It TOUCHES THIRD PARTIES on a schedule -- an undocumented Creative
        #     Center endpoint, a metered YouTube quota and (once a proxy exists)
        #     a residential browser session. Starting that traffic is an
        #     operator decision, not a deployment side effect.
        #  3. It PAGES. The digest is a Telegram message on a fixed weekday, and
        #     nothing upstream has asked for one yet: the calendar that would act
        #     on it is Phase 5's.
        #
        # Turning it on is an edit to `research_trigger_enabled` in
        # config/invariants.yaml, made once, visibly, next to the spend cap it
        # interacts with. Absent reads as OFF -- the fail-closed direction for a
        # cadence flag.
        #
        # Cron, not interval, for `job:backup`'s reason: an interval counts from
        # process start, so a service restarting every few hours during a bad
        # patch would never reach a 7-day interval and would silently never run.
        # The day and hour live in `research_stage.py` next to the stage they
        # belong to and are imported rather than restated -- two copies of a
        # schedule disagree eventually, and the wrong one is always the one
        # nobody is reading.
        #
        # No `kwargs` beyond the notifier: the registered callable's defaults ARE
        # the production wiring, the same rule `job:metrics` follows.
        scheduler.add_job(
            trigger_research_pipeline,
            trigger="cron",
            day_of_week=RESEARCH_DAY_OF_WEEK,
            hour=RESEARCH_HOUR,
            minute=RESEARCH_MINUTE,
            id="trigger:research",
            replace_existing=True,
            kwargs={"notifier": notifier},
        )

    if register_strategy is None:
        from config import settings

        register_strategy = settings.strategy_trigger_enabled()

    if register_strategy:
        from orchestrator.main import trigger_strategy_pipeline
        from orchestrator.stages.strategy_stage import (
            STRATEGY_DAY_OF_MONTH,
            STRATEGY_HOUR,
            STRATEGY_MINUTE,
        )

        # DISABLED BY DEFAULT, T-05-17. The T-03-22/T-04-24 precedent applied a
        # third time, and deliberately rather than by copy-paste: what makes
        # this one worth its own paragraph is that the other two spend money or
        # touch third parties, while this one WRITES GOVERNANCE. A cascade run
        # sets the constraints every level below it is bound by and promotes
        # them to `active` when the critique passes. An unattended job that
        # changes what the system is allowed to do is a different class of
        # thing from one that collects data.
        #
        # It also spends: seventeen model calls for a two-channel asset
        # (`strategy.cascade.expected_model_calls`), monthly, per asset. And
        # nothing downstream consumes a calendar yet -- `generation_trigger
        # _enabled` is false too -- so a tick today pays for a plan nobody
        # executes.
        #
        # Cron, not interval, for `job:backup`'s reason: an interval counts from
        # process start, so a service restarting every few hours during a bad
        # patch would never reach a 30-day interval and would silently never
        # run. The day and hour live in `strategy_stage.py` next to the stage
        # they belong to and are imported rather than restated.
        #
        # An EMERGENCY re-run bypasses this flag by design -- it is
        # operator-initiated, so the cadence question does not arise. See
        # `orchestrator.main.trigger_emergency_strategy_rerun`.
        scheduler.add_job(
            trigger_strategy_pipeline,
            trigger="cron",
            day=STRATEGY_DAY_OF_MONTH,
            hour=STRATEGY_HOUR,
            minute=STRATEGY_MINUTE,
            id="trigger:strategy",
            replace_existing=True,
            kwargs={"notifier": notifier},
        )

    if register_learning is None:
        from config import settings

        register_learning = settings.learning_trigger_enabled()

    if register_learning:
        from orchestrator.main import trigger_learning_pipeline
        from orchestrator.stages.learning_stage import (
            LEARNING_DAY_OF_MONTH,
            LEARNING_HOUR,
            LEARNING_MINUTE,
        )

        # DISABLED BY DEFAULT, T-06-21. The fourth application of T-03-22's
        # precedent, and the reason it is not a copy of the third is the
        # DIRECTION the governance write comes from.
        #
        # `trigger:strategy` writes governance out of the operator's own
        # configuration: a cascade turns invariants, brand voice and research
        # into constraints. This job writes governance out of PLATFORM NUMBERS.
        # Flipping this flag is the moment external, unauthenticated, gameable
        # data acquires the ability to change what the system is allowed to do
        # -- the trust boundary this phase's register is built around, and the
        # reason `tests/test_learning_noise_negative.py` exists as a standing
        # regression rather than as a one-time proof.
        #
        # It also freezes: `learning_stepcheck` writes `strategy_freezes` rows
        # that block promotions for months, so a tick on a bad detection setting
        # can stop the learning loop in a way that looks, from outside, exactly
        # like a system with nothing to promote.
        #
        # There is no spend argument here and that is worth saying plainly,
        # because it is the argument the other three lead with: this pipeline
        # makes NO model call and costs nothing to run. The case for shipping it
        # dark rests entirely on what it is allowed to write.
        #
        # Cron, not interval, for `job:backup`'s reason: an interval counts from
        # process start, so a service restarting every few hours during a bad
        # patch would never reach a 30-day interval and would silently never
        # run. The day and hour live in `learning_stage.py` next to the stages
        # they belong to and are imported rather than restated. The DAY differs
        # from `STRATEGY_DAY_OF_MONTH` on purpose -- see that constant's comment
        # for why two governance writers must not share a window.
        #
        # No `kwargs` beyond the notifier: the registered callable's defaults ARE
        # the production wiring, the same rule `job:metrics` follows.
        scheduler.add_job(
            trigger_learning_pipeline,
            trigger="cron",
            day=LEARNING_DAY_OF_MONTH,
            hour=LEARNING_HOUR,
            minute=LEARNING_MINUTE,
            id="trigger:learning",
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

    if register_ops:
        from metrics.collector import METRICS_HOUR, METRICS_MINUTE, metrics_job
        from ops.backup import backup_job
        from ops.health import health_job

        # Daily, on a cron trigger rather than interval(hours=24): an interval
        # counts from process start, so a service that restarts every few hours
        # -- exactly what NSSM's AppExit Restart produces during a bad patch --
        # would never reach 24 hours and would never take a backup, silently.
        scheduler.add_job(
            backup_job,
            trigger="cron",
            hour=BACKUP_HOUR,
            minute=BACKUP_MINUTE,
            id="job:backup",
            replace_existing=True,
        )

        # The watchdog for everything that fails QUIETLY: a stalled run the
        # reaper did not recover, a tripped spend breaker, an event stream that
        # stopped advancing, an unresolved dead letter, a write-ahead marker
        # that never cleared. Without it, the only failures that reach the
        # operator are the ones loud enough to raise an exception.
        scheduler.add_job(
            health_job,
            trigger="interval",
            minutes=HEALTH_INTERVAL_MINUTES,
            id="job:health",
            replace_existing=True,
        )

        # REQ-016's warehouse, kept current. Cron for the backup job's reason
        # and one more of its own: Instagram deletes Insights after 90 days
        # [V], so a job that never fires is not a delayed reading, it is a
        # permanently lost one. `metrics_job` collects and THEN checks whether
        # rows actually appeared (D-43/CR-01) -- the run that could have filled
        # a hole is the run best placed to notice it did not.
        #
        # No `kwargs`: the registered callable's defaults ARE the production
        # wiring (`production_client_factory`, `db.client.get_conn`,
        # `notify.build_notifier`). Passing them here would put the real path in
        # this file and leave the module's own default free to rot untested.
        scheduler.add_job(
            metrics_job,
            trigger="cron",
            hour=METRICS_HOUR,
            minute=METRICS_MINUTE,
            id="job:metrics",
            replace_existing=True,
        )

    return scheduler
