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
import logging  # noqa: E402
import sys  # noqa: E402

from db.client import close_pool, get_conn  # noqa: E402
from notify import build_notifier  # noqa: E402
from orchestrator import stages  # noqa: E402,F401  (registers STAGE_REGISTRY)
from orchestrator.state_machine import (  # noqa: E402
    PIPELINES,
    create_or_resume_run,
    resume_run,
)

logger = logging.getLogger(__name__)

TRACER_PIPELINE_TYPE = "tracer"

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

    try:
        return _run_once(notifier) if args.run_once else _serve(notifier)
    finally:
        close_pool()


if __name__ == "__main__":
    sys.exit(main())
