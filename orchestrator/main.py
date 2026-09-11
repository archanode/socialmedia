"""
Orchestrator entrypoint.

    python -m orchestrator.main --run-once   # drive the tracer run, then exit
    python -m orchestrator.main              # start the blocking scheduler

`--run-once` is doing double duty on purpose. It is the tracer proof (one
process, one pipeline, exit 0 with every transition committed) and it is the
child process the crash-resume test kills and relaunches. Those being the same
code path is what makes the crash test a test of the real thing.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# REQ-009: subagent fan-out caps, set as the FIRST action of the process.
#
# These are process environment variables read by the Claude Code CLI, not SDK
# options, so they must be in the environment before anything SDK-adjacent is
# imported or spawned. Setting them here rather than relying on Claude Code's
# own (already reasonable) defaults means the ceiling is a property of this
# program, verifiable with a plain os.environ assertion, instead of a property
# of whichever CLI version happens to be installed or of an NSSM service
# configuration being correct.
#
# setdefault, not assignment: an operator who deliberately exports a lower value
# should not be silently overridden. Raising it requires editing config, which
# is the point.
# ---------------------------------------------------------------------------
import os

from config import settings

os.environ.setdefault(
    "CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH", str(settings.SUBAGENT_SPAWN_DEPTH)
)
os.environ.setdefault(
    "CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS", str(settings.MAX_CONCURRENT_SUBAGENTS)
)

import argparse  # noqa: E402
import dataclasses  # noqa: E402
import logging  # noqa: E402
import sys  # noqa: E402

from db.client import close_pool, get_conn, log_event  # noqa: E402
from notify import build_notifier  # noqa: E402
from ops.publish_tick import run_publish_tick  # noqa: E402
from ops.preflight import (  # noqa: E402
    check_model_call_dependencies,
    describe,
)
from orchestrator import stages  # noqa: E402,F401  (registers STAGE_REGISTRY)
from orchestrator.state_machine import (  # noqa: E402
    PIPELINES,
    create_or_resume_run,
    page_operator,
    resume_run,
)

logger = logging.getLogger(__name__)

TRACER_PIPELINE_TYPE = "tracer"


def record_build_identity(conn) -> str | None:
    """
    Write which build THIS process is running. Returns the SHA, or None.

    D-56 split the dashboard into a second Windows service, and its
    non-obvious consequence is that "what version is running" stops having one
    answer. The health panel must report the ORCHESTRATOR's build; on
    2026-09-08 it ran an 80-minute-old build while everything looked green.
    `ops/health._build_identity` is what notices, and this is the only place
    the fact it needs can be produced -- the SHA is read HERE, inside the
    process being described, at the moment it starts.

    Never raises into startup. A missing build marker degrades one health check
    to silence; an exception here would stop the scheduler from starting at
    all, which trades a reporting gap for the outage it was meant to report.
    """
    from ops.health import ORCHESTRATOR_STARTED_CATEGORY, _current_git_sha

    try:
        git_sha = _current_git_sha()
        log_event(
            conn,
            ORCHESTRATOR_STARTED_CATEGORY,
            git_sha=git_sha,
            pid=os.getpid(),
        )
        return git_sha
    except Exception:  # noqa: BLE001 - never break startup over a marker
        logger.exception("could not record the build identity")
        return None

# The tracer has no real asset. NULL rather than a sentinel integer like 0:
# migration 002 (plan 01-03) adds `pipeline_runs.asset_id REFERENCES assets(id)`,
# and a literal 0 would fail that constraint the moment it lands, whereas NULL
# satisfies a foreign key by definition. `find_active_run` compares with
# IS NOT DISTINCT FROM so NULL still matches itself.
TRACER_ASSET_ID = None


def trigger_tracer_pipeline(notifier=None) -> str:
    """
    Create-or-resume the tracer run and drive it. Returns the final run status.

    THE COMPOSITION ROOT. This is where the live NotificationPort is chosen and
    injected; the state machine below it only ever sees the port (D-10). Built
    here rather than imported as a module-level singleton so that an operator
    rotating the Telegram token gets picked up on the next trigger without a
    service restart -- `TelegramNotifier` reads its secrets per call.

    Create-OR-resume, never create-only: a run left `interrupted` by the reaper
    is active and still owed work. Creating a fresh run instead would abandon it
    while looking like success, and skipping it entirely would look like success
    too. Both failure modes are silent, which is why this path is a single
    function every launch goes through rather than a check each caller does.
    """
    notifier = notifier if notifier is not None else build_notifier()
    with get_conn() as conn:
        run_id = create_or_resume_run(
            conn, TRACER_ASSET_ID, TRACER_PIPELINE_TYPE, PIPELINES[TRACER_PIPELINE_TYPE]
        )
        status = resume_run(conn, run_id, notifier=notifier)
    logger.info("tracer run %s finished with status %s", run_id, status)
    print(f"run {run_id}: {status}")
    return status


GENERATION_PIPELINE_TYPE = "generation"


def trigger_generation_pipeline(notifier=None) -> dict[str, str]:
    """
    Create-or-resume one generation run per ACTIVE asset and drive each.

    Returns `{asset_slug: run_status}`. One run per asset rather than one for
    the portfolio, because everything this pipeline touches is per-asset: the
    ledger attribution, the compliance record, the brand kit, the spend cap.

    Assets are driven in sequence and a failure in one does NOT stop the next.
    D-40's rule for channels applies here for the same reason -- these are
    independent acts, not one distributed transaction, and one asset's missing
    brand kit must not stop another asset's post from being made.

    Registered by the scheduler ONLY when `generation_trigger_enabled` is true
    in config/invariants.yaml, which ships false. See
    `orchestrator/scheduler.py` for why (T-03-22).
    """
    notifier = notifier if notifier is not None else build_notifier()
    statuses: dict[str, str] = {}
    with get_conn() as conn:
        # PREFLIGHT (2026-09-11). Do not open a run that cannot finish.
        #
        # `claude.exe` was absent from LocalSystem's PATH, and every tick for
        # hours did the same thing thirty minutes apart: create a run, claim a
        # stage, make the first model call, fail, page. Six runs and six
        # identical pages for a condition known before the first one started
        # and incapable of resolving on its own.
        #
        # Skipping here rather than failing inside the stage is the difference
        # between "no tick happened, and here is why" and six `failed` rows
        # that read as evidence about content generation. The page still
        # happens -- `page_operator` dedupes it to one -- so this is quieter,
        # not silent.
        problems = check_model_call_dependencies()
        if problems:
            logger.error("generation tick skipped: %s", describe(problems))
            log_event(
                conn,
                "generation.tick_skipped_preflight",
                problems=[dataclasses.asdict(problem) for problem in problems],
            )
            conn.commit()
            page_operator(
                notifier,
                conn,
                "Generation ticks are being skipped",
                describe(problems),
                category="preflight",
                dedupe_key=f"preflight:{problems[0].name}",
            )
            return {"preflight": f"skipped: {problems[0].name}"}

        assets = conn.execute(
            "SELECT id, slug FROM assets WHERE status = 'active' ORDER BY id"
        ).fetchall()
        for asset_id, slug in assets:
            run_id = create_or_resume_run(
                conn,
                asset_id,
                GENERATION_PIPELINE_TYPE,
                PIPELINES[GENERATION_PIPELINE_TYPE],
            )
            try:
                statuses[slug] = resume_run(conn, run_id, notifier=notifier)
            except Exception as exc:
                # Recorded and moved past. The state machine has already
                # dead-lettered anything worth dead-lettering; what must not
                # happen is one asset's refusal silently cancelling the rest of
                # the portfolio's tick.
                logger.exception("generation run %s failed for %s", run_id, slug)
                statuses[slug] = f"error: {type(exc).__name__}: {exc}"
    logger.info("generation tick: %s", statuses)
    return statuses


PUBLISH_PIPELINE_TYPE = "publish"


def trigger_publish_pipeline(notifier=None) -> dict[str, str]:
    """
    Offer every gate-passed item to the operator, and post what they approve.

    THE HALF THAT WAS MISSING. Five triggers were registered and none of them
    published; `submit_variant` was reachable only from a hand-run CLI
    subcommand, so an item that passed every gate sat at `generated` forever and
    every post this system made went out because a person typed a command.

    It does NOT run inside the pipeline state machine, unlike its four siblings,
    and that is deliberate rather than an omission. `pipeline_runs` exists to
    make a multi-stage sequence resumable after a crash; this is one call per
    item with its own durable record already -- a pending `approvals` row -- and
    wrapping it in a run would add a second, weaker notion of "where did this
    get to" beside the one REQ-001 already relies on.

    Assets in sequence, failures recorded and stepped past, for
    `trigger_generation_pipeline`'s reason: these are independent acts, and one
    asset's refused payload must not stop another asset's post being offered.
    """
    notifier = notifier if notifier is not None else build_notifier()
    statuses: dict[str, str] = {}
    with get_conn() as conn:
        assets = conn.execute(
            "SELECT id, slug FROM assets WHERE status = 'active' ORDER BY id"
        ).fetchall()
        for asset_id, slug in assets:
            try:
                summary = run_publish_tick(conn, asset_id, notifier=notifier)
                conn.commit()
                statuses[slug] = (
                    f"asked={len(summary['asked'])} "
                    f"published={len(summary['published'])} "
                    f"unanswered={len(summary.get('unanswered', []))}"
                )
            except Exception as exc:
                logger.exception("publish tick failed for %s", slug)
                statuses[slug] = f"error: {type(exc).__name__}: {exc}"
    logger.info("publish tick: %s", statuses)
    return statuses


RESEARCH_PIPELINE_TYPE = "research"


def trigger_research_pipeline(notifier=None) -> dict[str, str]:
    """
    Create-or-resume one research run per ACTIVE asset and drive each.

    Returns `{asset_slug: run_status}`. Per-asset for
    `trigger_generation_pipeline`'s reasons and one more of its own: the digest
    this pipeline delivers is an asset's competitors, an asset's trends and an
    asset's own performance, and a portfolio-wide digest would be four sections
    nobody owns.

    RESUME BEFORE CREATE, and it is `create_or_resume_run` that guarantees it
    rather than a check written here. A weekly cadence makes the failure mode
    concrete: a run interrupted by a Windows Update reboot on Monday is still
    owed its scrape, its scoring and its digest, and a trigger that created a
    fresh run instead would abandon that work while looking like success --
    then do it again next Monday, forever, with abandoned runs piling up in
    'interrupted'. Skipping it entirely looks like success too. Both failure
    modes are silent, which is why every launch path goes through one function.

    Assets are driven in sequence and a failure in one does NOT stop the next
    (D-40): one asset's unset scoring floor must not cost another asset its
    digest.

    Registered by the scheduler ONLY when `research_trigger_enabled` is true in
    config/invariants.yaml, which ships false. See `orchestrator/scheduler.py`
    for why (T-04-24).
    """
    notifier = notifier if notifier is not None else build_notifier()
    statuses: dict[str, str] = {}
    with get_conn() as conn:
        assets = conn.execute(
            "SELECT id, slug FROM assets WHERE status = 'active' ORDER BY id"
        ).fetchall()
        for asset_id, slug in assets:
            run_id = create_or_resume_run(
                conn,
                asset_id,
                RESEARCH_PIPELINE_TYPE,
                PIPELINES[RESEARCH_PIPELINE_TYPE],
            )
            try:
                statuses[slug] = resume_run(conn, run_id, notifier=notifier)
            except Exception as exc:
                # Recorded and moved past, for `trigger_generation_pipeline`'s
                # reason: the state machine has already dead-lettered anything
                # worth dead-lettering, and one asset's refusal must not
                # silently cancel the rest of the portfolio's tick.
                logger.exception("research run %s failed for %s", run_id, slug)
                statuses[slug] = f"error: {type(exc).__name__}: {exc}"
    logger.info("research tick: %s", statuses)
    return statuses


STRATEGY_PIPELINE_TYPE = "strategy"


def trigger_strategy_pipeline(notifier=None) -> dict[str, str]:
    """
    Create-or-resume one strategy run per ACTIVE asset and drive each.

    Registered by the scheduler ONLY when `strategy_trigger_enabled` is true in
    config/invariants.yaml, which ships false. See `orchestrator/scheduler.py`
    for why (T-05-17): this is the one recurring job that writes GOVERNANCE, not
    just data.

    Resume before create, per asset, for `trigger_research_pipeline`'s reason
    and one sharper version of it. A monthly cadence makes the failure mode
    unmissable: a run interrupted by a Windows Update reboot is owed its
    critique, its tactics and its calendar, and a trigger that created a fresh
    run instead would re-invoke the CMO -- a second portfolio strategy for the
    same month, at a second month's cost, with the first abandoned in
    'interrupted' and its drafts never reviewed. Then again next month, forever.

    Assets are driven in sequence and one asset's failure does not stop the
    next (D-40).
    """
    notifier = notifier if notifier is not None else build_notifier()
    statuses: dict[str, str] = {}
    with get_conn() as conn:
        assets = conn.execute(
            "SELECT id, slug FROM assets WHERE status = 'active' ORDER BY id"
        ).fetchall()
        for asset_id, slug in assets:
            run_id = create_or_resume_run(
                conn,
                asset_id,
                STRATEGY_PIPELINE_TYPE,
                PIPELINES[STRATEGY_PIPELINE_TYPE],
            )
            try:
                statuses[slug] = resume_run(conn, run_id, notifier=notifier)
            except Exception as exc:
                logger.exception("strategy run %s failed for %s", run_id, slug)
                statuses[slug] = f"error: {type(exc).__name__}: {exc}"
    logger.info("strategy tick: %s", statuses)
    return statuses


LEARNING_PIPELINE_TYPE = "learning"


def trigger_learning_pipeline(notifier=None) -> dict[str, str]:
    """
    Create-or-resume one learning run per ACTIVE asset and drive each.

    Registered by the scheduler ONLY when `learning_trigger_enabled` is true in
    config/invariants.yaml, which ships false. See `orchestrator/scheduler.py`
    for why (T-06-21): this is the SECOND recurring job that writes governance,
    and it is the one whose input comes from outside -- a cascade run turns the
    operator's own configuration into strategy, while this one turns PLATFORM
    NUMBERS into a strategy change. Flipping the flag is what makes the whole of
    this phase's threat register live.

    Resume before create, per asset, for `trigger_strategy_pipeline`'s reason
    with the cadence one tier sharper. A monthly run that was interrupted after
    its scoring stage has already written `post_scores` rows, and
    `write_post_score` refuses a second score for the same publication
    (`AlreadyScored`). A trigger that created a fresh run rather than resuming
    would therefore not merely duplicate work -- it would fail, monthly, on rows
    the previous run had correctly written.

    Assets are driven in sequence and one asset's failure does not stop the
    next (D-40).
    """
    notifier = notifier if notifier is not None else build_notifier()
    statuses: dict[str, str] = {}
    with get_conn() as conn:
        assets = conn.execute(
            "SELECT id, slug FROM assets WHERE status = 'active' ORDER BY id"
        ).fetchall()
        for asset_id, slug in assets:
            run_id = create_or_resume_run(
                conn,
                asset_id,
                LEARNING_PIPELINE_TYPE,
                PIPELINES[LEARNING_PIPELINE_TYPE],
            )
            try:
                statuses[slug] = resume_run(conn, run_id, notifier=notifier)
            except Exception as exc:
                logger.exception("learning run %s failed for %s", run_id, slug)
                statuses[slug] = f"error: {type(exc).__name__}: {exc}"
    logger.info("learning tick: %s", statuses)
    return statuses


def trigger_emergency_strategy_rerun(asset_id: int, notifier=None) -> str:
    """
    Run the cascade for ONE asset now, regardless of the cadence flag.

    Brief §B2 Stage 2 is "monthly, cascading; emergency re-run on a detected
    step-change". This is the re-run half, and it deliberately does NOT consult
    `strategy_trigger_enabled`: that flag governs whether an unattended cadence
    exists, and a re-run somebody asked for is by definition attended. Gating it
    would mean an operator responding to a step-change had to first turn on a
    recurring monthly job they may not want.

    DETECTION is not here and is not in this phase. Deciding that a step-change
    happened requires measured, matured outcomes against an evidence threshold
    -- REQ-004 and REQ-005 -- which is Phase 6's learning loop. What exists
    today is the entry point a human (or Phase 6, later) calls; nothing in this
    repository calls it automatically, and a test asserts that.

    Create-or-resume, not create: an emergency re-run while a run is already
    in flight for that asset must finish the in-flight one, not start a rival
    cascade writing a second portfolio strategy for the same month.
    """
    notifier = notifier if notifier is not None else build_notifier()
    with get_conn() as conn:
        run_id = create_or_resume_run(
            conn,
            asset_id,
            STRATEGY_PIPELINE_TYPE,
            PIPELINES[STRATEGY_PIPELINE_TYPE],
        )
        log_event(
            conn,
            "strategy.emergency_rerun_requested",
            run_id=run_id,
            asset_id=asset_id,
            reason="operator-initiated; the cadence flag does not gate this path",
        )
        status = resume_run(conn, run_id, notifier=notifier)
    logger.info("emergency strategy re-run for asset %s: %s", asset_id, status)
    return status


def _run_once(notifier=None) -> int:
    status = trigger_tracer_pipeline(notifier)
    # Only a completed run is a success. A run that ended 'failed' has a
    # dead_letter row waiting for a human and must not exit 0 -- an exit code
    # that lies is how a broken scheduled job goes unnoticed for a week.
    return 0 if status == "completed" else 1


def _serve(notifier=None) -> int:
    from orchestrator.scheduler import build_scheduler

    scheduler = build_scheduler(notifier=notifier)
    logger.info(
        "starting scheduler with jobs: %s", [j.id for j in scheduler.get_jobs()]
    )
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("scheduler stopped")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="orchestrator.main")
    parser.add_argument(
        "--run-once",
        action="store_true",
        help="drive the tracer pipeline to completion and exit",
    )
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    # Built HERE, before any work, so a missing Telegram secret stops startup
    # instead of surfacing as the page that never arrived on the one night it
    # was needed. `build_notifier` fails closed; see notify/__init__.py.
    notifier = build_notifier()
    logger.info("notifier: %s", type(notifier).__name__)

    # Immediately after the notifier, before any work: the marker that lets the
    # health check tell a running orchestrator from a running orchestrator on
    # last week's code (D-56).
    try:
        with get_conn() as conn:
            logger.info("build: %s", record_build_identity(conn))
    except Exception:
        logger.exception("could not record the build identity at startup")

    try:
        return _run_once(notifier) if args.run_once else _serve(notifier)
    finally:
        close_pool()


if __name__ == "__main__":
    sys.exit(main())
