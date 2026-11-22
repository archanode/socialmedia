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

import datetime as dt
import logging

from apscheduler.schedulers.blocking import BlockingScheduler

logger = logging.getLogger(__name__)

#: APScheduler's day_of_week vocabulary, mapped to Python's weekday() numbers.
#: Spelled here because the catch-up below has to compute "the most recent
#: Monday 07:00" with datetime arithmetic, and it must agree with the cron
#: registration about what "mon" means.
_WEEKDAY_NUMBERS = {
    "mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6,
}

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

# Own-post comment ingestion (2026-09-11). Twelve minutes is inside the 10-15
# band community/ingest.py designed its cadence around: fast enough that a
# first-hour reply (the guide's engagement lever) lands well within the window,
# cheap enough that an idle tick is two SELECTs and no network. The value is
# responsiveness, never correctness -- `poll_own_post_comments` decides who is
# due, so a different interval changes only how promptly, never whether.
COMMUNITY_INGEST_INTERVAL_MINUTES = 12

#: How often the maintainer sweep runs.
#:
#: WAS HOURLY, on the argument that it only declined items and re-read
#: rate-limited findings. CHANGED 2026-10-02 when the operator made it act on
#: every alert ("when ever a messege is delivered to telegram you analyze it
#: and act"): it now closes routine dead letters, and the failure backoff
#: pauses an asset for six hours after THREE of them -- an hourly sweep let
#: that happen to both games on 2026-10-01. Fifteen minutes stays behind the
#: ten-minute health job it reads; diagnoses are rate-limited separately
#: (`maintenance.autofix.MAX_DIAGNOSES_PER_DAY`), so a faster sweep does not
#: mean more model calls.
MAINTAINER_INTERVAL_MINUTES = 15

# Daily backup, at an hour with nothing else scheduled. 03:30 local rather than
# on the hour: a snapshot that reads every table should not start in the same
# second as whatever else the machine does on the hour.
BACKUP_HOUR = 3
BACKUP_MINUTE = 30

# The generation trigger's interval, used only when an operator has enabled it
# in config/invariants.yaml. See the registration block below for why it is off
# by default and why thirty minutes.
GENERATION_INTERVAL_MINUTES = 30

# The metrics collector (plan 02-05, D-42). Its hour lives in
# `metrics/collector.py` next to the cadence constants it belongs with, and is
# imported rather than restated: two copies of a schedule disagree eventually,
# and the one that is wrong is always the one nobody is reading.

# The weekly restore-and-verify (D-60). Sunday, ninety minutes after that
# morning's 03:30 backup finishes writing, so the snapshot it proves is hours
# old rather than a week old. Weekly, not daily: a verification is a full
# rebuild of every table into the scratch schema, and its value is catching a
# BROKEN backup pipeline, which one check a week does as well as seven.
RESTORE_VERIFY_DAY_OF_WEEK = "sun"
RESTORE_VERIFY_HOUR = 5
RESTORE_VERIFY_MINUTE = 0

# The monthly retention sweep (ops/backup.retention_sweep_job). Day 15, in the
# empty half of the month: STRATEGY_DAY_OF_MONTH is the 1st and
# LEARNING_DAY_OF_WEEK Sunday, and a sweep that DELETEs from `events` and
# `pipeline_runs` must not share a window with the two governance writers that
# read them. 02:10 sits before the 03:30 backup on purpose -- the last backup
# taken before a sweep still holds everything the sweep is about to delete,
# and the first backup after it is the smaller one.
RETENTION_SWEEP_DAY_OF_MONTH = "15"
RETENTION_SWEEP_HOUR = 2
RETENTION_SWEEP_MINUTE = 10

JOB_DEFAULTS = {
    "coalesce": True,
    # An hour of grace: a trigger missed during a reboot should still fire once
    # the machine is back, rather than being silently dropped as too late. This
    # default fits the INTERVAL jobs, which fire again minutes later anyway --
    # for them a dropped misfire costs one period, not a cadence.
    "misfire_grace_time": 3600,
}

# The CRON jobs get their own, much longer grace, because for them the default
# is a silent cadence loss: a weekly or monthly cron whose one fire time slid
# past during a >1h suspend (a laptop lid, a long Windows Update window with
# the process alive) would be dropped as "too late" and not try again until
# NEXT week or NEXT month. A day-plus of grace means a fire time missed while
# the process was suspended still runs once it wakes; `coalesce=True` already
# guarantees a long outage collapses to ONE fire, not a burst. This only helps
# a process that stayed alive -- jobs are re-registered fresh at every startup
# (MemoryJobStore, by design), so a fire time missed across a RESTART is
# invisible to APScheduler entirely. That case is the startup catch-up job's,
# below.
CRON_MISFIRE_GRACE_SECONDS = 26 * 3600

#: How often the missed-slot catch-up re-runs after startup (2026-11-21): the
#: desktop sleeps, and a frozen process wakes past the grace with no restart.
CATCHUP_INTERVAL_MINUTES = 60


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
    register_maintainer: bool | None = None,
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
    =None` reads `learning_trigger_enabled`, FALSE as well. `register_maintainer
    =None` reads `maintainer_trigger_enabled` -- the fifth, written by that
    pattern as this docstring predicted, and FALSE too. Five cadence flags now,
    every one of them off, and the five readers are deliberately the same
    shape so a sixth is written by pattern rather than by invention. An explicit
    True/False is for tests -- the operator's switch is the config file, not an argument,
    because a cadence that can be turned on from a keyword nobody greps for is
    a cadence that gets turned on by accident.
    """
    scheduler = BlockingScheduler(job_defaults=JOB_DEFAULTS)

    if register_tracer:
        from orchestrator.main import trigger_tracer_pipeline

        # HOURLY, demoted from every 15 minutes (2026-09-11). The tracer is a
        # liveness canary, and nothing consumes its cadence at 15-minute
        # granularity: the health job's silent-stream check fires at 24 HOURS
        # of quiet, the reaper judges by heartbeats rather than tracer runs,
        # and the dashboard reads the latest run, not a rate (verified by grep
        # before changing -- the only "15" anywhere near it was this line and
        # a comment in ops/health.py, updated with it). What the old cadence
        # DID do is write ~96 runs and several hundred events a day into
        # tables that are never swept faster than the canary fills them.
        # Hourly keeps the canary -- 24 fresh liveness proofs a day, and a
        # dead scheduler still goes loud within the same 24h detection window
        # -- at a quarter of the writes.
        scheduler.add_job(
            trigger_tracer_pipeline,
            trigger="interval",
            minutes=60,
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
            # Cron: a missed fire is a lost cadence, not a lost interval.
            misfire_grace_time=CRON_MISFIRE_GRACE_SECONDS,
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
            # Cron: a missed fire is a lost cadence, not a lost interval.
            misfire_grace_time=CRON_MISFIRE_GRACE_SECONDS,
            kwargs={"notifier": notifier},
        )

        # The WEEKLY calendar tick rides the SAME operator switch as the
        # cascade (2026-09-11 loop-closure wiring). The monthly cascade plans
        # only its first week; without this, weeks 2-4 of every month had no
        # content_items and the calendar went dark ~75% of the time, which
        # quartered the observation rate REQ-005 depends on. It executes the
        # strategy the cascade already put in force -- it writes no governance
        # and makes no model call -- so it needs no flag of its own and gates
        # on strategy_trigger_enabled: no calendar to plan weekly until a
        # cascade has run at least once. Constants live next to the tick.
        from orchestrator.main import trigger_weekly_calendar_tick
        from orchestrator.stages.strategy_stage import (
            WEEKLY_CALENDAR_DAY_OF_WEEK,
            WEEKLY_CALENDAR_HOUR,
            WEEKLY_CALENDAR_MINUTE,
        )

        scheduler.add_job(
            trigger_weekly_calendar_tick,
            trigger="cron",
            day_of_week=WEEKLY_CALENDAR_DAY_OF_WEEK,
            hour=WEEKLY_CALENDAR_HOUR,
            minute=WEEKLY_CALENDAR_MINUTE,
            id="trigger:weekly_calendar",
            replace_existing=True,
            misfire_grace_time=CRON_MISFIRE_GRACE_SECONDS,
            kwargs={"notifier": notifier},
        )

    if register_learning is None:
        from config import settings

        register_learning = settings.learning_trigger_enabled()

    if register_learning:
        from orchestrator.main import trigger_learning_pipeline
        from orchestrator.stages.learning_stage import (
            LEARNING_DAY_OF_WEEK,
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
            # `day_of_week=`, not `day=`. WEEKLY since 2026-09-18; passing the
            # weekday to `day=` would be read as a day-of-MONTH and silently
            # never fire on a string APScheduler cannot parse as one.
            day_of_week=LEARNING_DAY_OF_WEEK,
            hour=LEARNING_HOUR,
            minute=LEARNING_MINUTE,
            id="trigger:learning",
            replace_existing=True,
            # Cron: a missed fire is a lost cadence, not a lost interval.
            misfire_grace_time=CRON_MISFIRE_GRACE_SECONDS,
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
            # Cron: a missed fire is a lost cadence, not a lost interval.
            misfire_grace_time=CRON_MISFIRE_GRACE_SECONDS,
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
            # Cron: a missed fire is a lost cadence, not a lost interval.
            misfire_grace_time=CRON_MISFIRE_GRACE_SECONDS,
        )

        # The weekly proof that the daily backups are RESTORABLE (D-60). A
        # snapshot nobody has rebuilt is an unverified belief about one, and
        # `verify_restore` is the only thing that turns `restore_verified:
        # false` into a checked claim. Scheduled here rather than left as a
        # hand-run command because "the operator runs it sometimes" converges
        # on never -- the exact gap the 2026-09-11 review named.
        from ops.backup import restore_verify_job

        scheduler.add_job(
            restore_verify_job,
            trigger="cron",
            day_of_week=RESTORE_VERIFY_DAY_OF_WEEK,
            hour=RESTORE_VERIFY_HOUR,
            minute=RESTORE_VERIFY_MINUTE,
            id="job:restore_verify",
            replace_existing=True,
            misfire_grace_time=CRON_MISFIRE_GRACE_SECONDS,
        )

        # The monthly retention sweep. Unbounded growth is a slow outage:
        # events, tracer runs and swept-past media files accumulate forever on
        # a machine and a database that do not. What it keeps and why is
        # narrated where the deletes live (`ops/backup.retention_sweep_job`).
        from ops.backup import retention_sweep_job

        scheduler.add_job(
            retention_sweep_job,
            trigger="cron",
            day=RETENTION_SWEEP_DAY_OF_MONTH,
            hour=RETENTION_SWEEP_HOUR,
            minute=RETENTION_SWEEP_MINUTE,
            id="job:retention",
            replace_existing=True,
            misfire_grace_time=CRON_MISFIRE_GRACE_SECONDS,
        )

        # The startup catch-up, covering the case the per-job grace above
        # structurally cannot: jobs are re-registered fresh at every startup
        # (MemoryJobStore), so a cron fire time that passed while the process
        # was DOWN -- a reboot spanning Monday 07:00, a service stopped over
        # the 1st -- never existed as far as APScheduler is concerned, and the
        # pipeline silently waits a whole extra cadence. This one-shot job
        # runs shortly after start, asks the DATABASE (not the scheduler)
        # whether each enabled cron pipeline has run since its most recent
        # scheduled fire time, and fires the missed ones. A `date` job rather
        # than a synchronous call before `start()`, so a multi-hour catch-up
        # run does not delay every other job's registration-to-first-fire.
        scheduler.add_job(
            startup_catchup_job,
            trigger="date",
            id="job:catchup",
            replace_existing=True,
            kwargs={"notifier": notifier},
            # A generous grace of its own: this fires once, at startup, and
            # startup is exactly when the machine is busiest.
            misfire_grace_time=CRON_MISFIRE_GRACE_SECONDS,
        )

        # ...and the same sweep HOURLY (2026-11-21), because a restart is not
        # the only way a slot disappears. This desktop SLEEPS: the process
        # stays alive, frozen, and wakes with a fire time more than the 26h
        # grace in the past -- APScheduler drops it, and no startup ever
        # happens to catch it. Measured: asleep 2026-11-11 17:55 -> 11-13
        # 15:45, the Thursday weekly-calendar tick was dropped, and every
        # channel went dark for the week of 11-16. Bounded: a pipeline is
        # caught up at most ONCE per missed slot (`_last_trigger_evidence`
        # counts prior `scheduler.catchup_fired` events), so a failing
        # trigger is never re-fired hourly.
        scheduler.add_job(
            startup_catchup_job,
            trigger="interval",
            minutes=CATCHUP_INTERVAL_MINUTES,
            id="job:catchup_periodic",
            replace_existing=True,
            kwargs={"notifier": notifier},
        )

        # Own-post comment ingestion (2026-09-11 wiring). An operational poll
        # like metrics, so it lives in the ops group and rides no governance
        # flag: it writes no strategy and, per REQ-003, only ever reads and
        # replies to comments on OUR OWN publications. The reply cadence itself
        # (who is due) lives in the function, not the interval -- the guide's
        # "reply fast in the first hour" is a property of the behaviour. Runs
        # loud-and-empty today: the live comment and reply transports are
        # NoLive* placeholders, so every tick records
        # `community.comments_source_unavailable` rather than a silent zero,
        # until the Zernio inbox / Graph comments edge is wired (go-live TODO
        # in community/ports.py). No `kwargs` beyond the notifier.
        from orchestrator.main import trigger_community_ingest

        scheduler.add_job(
            trigger_community_ingest,
            trigger="interval",
            minutes=COMMUNITY_INGEST_INTERVAL_MINUTES,
            id="job:community_ingest",
            replace_existing=True,
            kwargs={"notifier": notifier},
        )

    if register_maintainer is None:
        from config import settings

        register_maintainer = settings.maintainer_trigger_enabled()

    if register_maintainer:
        from orchestrator.main import trigger_maintainer_sweep

        # DISABLED BY DEFAULT, the fifth application of T-03-22's precedent --
        # and the argument is different from the other four, so it is stated
        # rather than inherited.
        #
        # There is NO SPEND ARGUMENT here: the sweep makes no model call. It
        # reads `ops.health`'s checks, declines the items whose defect was
        # MEASURED -- a pixel count above a calibrated chroma threshold, or a
        # decoder refusing the file -- and reports everything else. It cannot
        # publish, spend, restart anything or write a file.
        #
        # What it CAN do is act on a sensor. `ops.health`'s two output checks
        # were hours old when this was written and had already produced, in one
        # afternoon, one real finding, one false positive of their own and one
        # gap that needed patching. An unattended actor on top of a sensor
        # nobody has watched for a week acts confidently on noise, and the
        # whole premise of this package is that confident action is the part
        # that fails. The flag comes off when the findings have a known shape.
        #
        # EVERY 15 MINUTES since 2026-10-02 -- see MAINTAINER_INTERVAL_MINUTES.
        # (The "makes no model call / cannot restart" note above describes the
        # sweep before `maintenance.autofix`; with `maintainer_autofix_enabled`
        # it can do both, inside the limits that module states.)
        scheduler.add_job(
            trigger_maintainer_sweep,
            trigger="interval",
            minutes=MAINTAINER_INTERVAL_MINUTES,
            id="job:maintainer",
            replace_existing=True,
            kwargs={"notifier": notifier},
        )

    return scheduler


# ---------------------------------------------------------------------------
# Startup catch-up: the cadence fires a restart swallowed.
# ---------------------------------------------------------------------------


def _previous_weekly_fire(
    now: dt.datetime, day_of_week: str, hour: int, minute: int
) -> dt.datetime:
    """The most recent scheduled (weekday, hour, minute) at or before `now`."""
    days_back = (now.weekday() - _WEEKDAY_NUMBERS[day_of_week]) % 7
    candidate = (now - dt.timedelta(days=days_back)).replace(
        hour=hour, minute=minute, second=0, microsecond=0
    )
    if candidate > now:
        candidate -= dt.timedelta(days=7)
    return candidate


def _previous_monthly_fire(
    now: dt.datetime, day: int, hour: int, minute: int
) -> dt.datetime:
    """
    The most recent scheduled (day-of-month, hour, minute) at or before `now`.

    Correct for any `day` <= 28, which covers both registered monthly crons
    (the 1st and the 8th). Deliberately NOT generalised to day 29-31 -- the
    month-length arithmetic that needs is the kind that is wrong exactly once
    a year, and no cron here asks for it.
    """
    candidate = now.replace(day=day, hour=hour, minute=minute, second=0, microsecond=0)
    if candidate > now:
        last_of_previous = now.replace(day=1) - dt.timedelta(days=1)
        candidate = last_of_previous.replace(
            day=day, hour=hour, minute=minute, second=0, microsecond=0
        )
    return candidate


def _last_trigger_evidence(conn, pipeline_type: str) -> dt.datetime | None:
    """
    When did this pipeline's trigger last demonstrably fire?

    Two sources, because a trigger that fired can leave either: a run row
    (the ordinary case), or a `*.tick_skipped_preflight` / `*.tick_skipped_
    backoff` event (the trigger ran and deliberately declined to open a run).
    Counting only runs would make the catch-up re-fire a trigger that is
    correctly skipping -- harmless, since it would skip again, but a lie in
    the `scheduler.catchup_fired` forensics.

    Two more, since the catch-up became PERIODIC (2026-11-21):
      * a previous `scheduler.catchup_fired` for this pipeline. The catch-up
        now runs every hour, and a trigger that fails before leaving a run
        row would otherwise be re-fired every hour until the next slot --
        a strategy cascade is seventeen paid calls. One catch-up per missed
        slot, success or not; the trigger's own page covers the failure.
      * `strategy.weekly_calendar_tick_complete`, the only trace the weekly
        calendar tick leaves (it opens no run row).
    """
    row = conn.execute(
        """
        SELECT GREATEST(
            (SELECT max(started_at) FROM pipeline_runs WHERE pipeline_type = %s),
            (SELECT max(ts) FROM events WHERE category = ANY(%s)),
            (SELECT max(ts) FROM events
              WHERE category = 'scheduler.catchup_fired'
                AND detail->>'pipeline_type' = %s)
        )
        """,
        (
            pipeline_type,
            [
                f"{pipeline_type}.tick_skipped_preflight",
                f"{pipeline_type}.tick_skipped_backoff",
                f"strategy.{pipeline_type}_tick_complete",
            ],
            pipeline_type,
        ),
    ).fetchone()
    return row[0] if row else None


def startup_catchup_job(notifier=None) -> dict[str, str]:
    """
    Fire any enabled cron pipeline whose current cadence period has no run.

    WHY APSCHEDULER CANNOT DO THIS ITSELF: jobs live in a MemoryJobStore and
    are re-registered fresh at every startup (a deliberate D-20 choice --
    durability lives in the database, not the scheduler). A monthly fire time
    that passed while the service was down therefore never existed for the
    scheduler at all; `misfire_grace_time`, however long, only covers fires
    missed while the PROCESS stayed alive. The database, though, remembers
    every run that ever started -- so this job asks it, per enabled cron
    pipeline: "has your trigger fired since its most recent scheduled time?"
    and fires the missed ones once. `create_or_resume_run`'s idempotent-launch
    guard makes a rare double-fire (catch-up racing the real cron minutes
    later) converge on one run.

    Only the CRON pipelines are here. The interval jobs re-fire within minutes
    of startup on their own, and backup/metrics/restore-verify have their own
    watchers (the health job's backup-recency check, the collector's own gap
    detector) whose findings say more than a blind re-fire would.

    Never raises into APScheduler, per the shape every job entrypoint in this
    codebase keeps: a catch-up that kills its own job converts one missed
    cadence into a permanently unwatched one.
    """
    from config import settings
    from db.client import get_conn, log_event

    results: dict[str, str] = {}
    try:
        from orchestrator.main import (
            trigger_learning_pipeline,
            trigger_research_pipeline,
            trigger_strategy_pipeline,
            trigger_weekly_calendar_tick,
        )
        from orchestrator.stages.learning_stage import (
            LEARNING_DAY_OF_WEEK,
            LEARNING_HOUR,
            LEARNING_MINUTE,
        )
        from orchestrator.stages.research_stage import (
            RESEARCH_DAY_OF_WEEK,
            RESEARCH_HOUR,
            RESEARCH_MINUTE,
        )
        from orchestrator.stages.strategy_stage import (
            STRATEGY_DAY_OF_MONTH,
            STRATEGY_HOUR,
            STRATEGY_MINUTE,
            WEEKLY_CALENDAR_DAY_OF_WEEK,
            WEEKLY_CALENDAR_HOUR,
            WEEKLY_CALENDAR_MINUTE,
        )

        # Local, tz-aware "now": the cron registrations run in local time, so
        # the previous-fire arithmetic must too, and the comparison against
        # timestamptz rows needs an aware value.
        now = dt.datetime.now().astimezone()

        roster = (
            (
                "research",
                settings.research_trigger_enabled,
                trigger_research_pipeline,
                _previous_weekly_fire(
                    now, RESEARCH_DAY_OF_WEEK, RESEARCH_HOUR, RESEARCH_MINUTE
                ),
            ),
            (
                "strategy",
                settings.strategy_trigger_enabled,
                trigger_strategy_pipeline,
                _previous_monthly_fire(
                    now, int(STRATEGY_DAY_OF_MONTH), STRATEGY_HOUR, STRATEGY_MINUTE
                ),
            ),
            (
                "learning",
                settings.learning_trigger_enabled,
                trigger_learning_pipeline,
                # WEEKLY since 2026-09-18, so the catch-up anchor is the
                # weekly helper. `int(LEARNING_DAY_OF_WEEK)` would raise on
                # "sun" -- and this path runs at STARTUP, so the exception
                # would take the whole missed-fire sweep down with it, on every
                # boot, for every pipeline in the roster.
                _previous_weekly_fire(
                    now, LEARNING_DAY_OF_WEEK, LEARNING_HOUR, LEARNING_MINUTE
                ),
            ),
            (
                # The weekly CALENDAR tick (2026-11-21). Not a pipeline -- it
                # opens no run row -- but the one cron whose miss costs a whole
                # week of posts: the machine slept from Wed 17:55 to Fri 15:45
                # over 2026-11-12, past the 26h grace, the tick never fired and
                # every channel published NOTHING from 2026-11-17 to 11-22. It
                # rides the strategy flag, exactly as its registration does.
                "weekly_calendar",
                settings.strategy_trigger_enabled,
                trigger_weekly_calendar_tick,
                _previous_weekly_fire(
                    now,
                    WEEKLY_CALENDAR_DAY_OF_WEEK,
                    WEEKLY_CALENDAR_HOUR,
                    WEEKLY_CALENDAR_MINUTE,
                ),
            ),
        )

        for pipeline_type, enabled, trigger_fn, previous_fire in roster:
            if not enabled():
                results[pipeline_type] = "disabled"
                continue
            with get_conn() as conn:
                last = _last_trigger_evidence(conn, pipeline_type)
                if last is None:
                    # Never fired at all. A freshly enabled cadence starts at
                    # its NEXT scheduled time, not retroactively -- firing a
                    # seventeen-model-call cascade the moment the service
                    # restarts after an operator flips a flag mid-month is a
                    # spend nobody scheduled. Only a pipeline with a history
                    # that missed its slot is caught up.
                    results[pipeline_type] = "no_history"
                    continue
                if last >= previous_fire:
                    results[pipeline_type] = "current"
                    continue
                log_event(
                    conn,
                    "scheduler.catchup_fired",
                    pipeline_type=pipeline_type,
                    previous_fire=previous_fire.isoformat(),
                    last_evidence=None if last is None else str(last),
                )
            logger.warning(
                "%s missed its %s fire (last evidence: %s); firing it now",
                pipeline_type,
                previous_fire,
                last,
            )
            try:
                trigger_fn(notifier=notifier)
                results[pipeline_type] = "fired"
            except Exception:
                # The trigger's own failure paths (dead letters, pages) have
                # already done their work; the catch-up only reports.
                logger.exception("catch-up fire of %s failed", pipeline_type)
                results[pipeline_type] = "fired_and_failed"
    except Exception:
        logger.exception("startup catch-up could not run")
    logger.info("startup catch-up: %s", results)
    return results
