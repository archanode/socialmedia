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
from maintenance.sweep import run_maintainer_sweep  # noqa: E402
from ops.publish_tick import run_publish_tick  # noqa: E402
from ops.preflight import (  # noqa: E402
    check_model_call_dependencies,
    describe,
)
from orchestrator import stages  # noqa: E402,F401  (registers STAGE_REGISTRY)
from db.spend_guard import SpendCapExceeded  # noqa: E402
from orchestrator.state_machine import (  # noqa: E402
    PIPELINES,
    StageClaimFailed,
    create_or_resume_run,
    find_active_run,
    page_operator,
    resume_run,
)

logger = logging.getLogger(__name__)

TRACER_PIPELINE_TYPE = "tracer"

# ---------------------------------------------------------------------------
# Failure backoff: a pipeline that keeps dying must not keep spending.
#
# WHY THIS EXISTS. `ACTIVE_RUN_STATUSES` deliberately excludes 'failed' -- a
# failed run has a dead_letter row waiting for a human, and resuming it would
# bury that. The unintended consequence: every scheduled tick after a failure
# found no ACTIVE run, created a FRESH one, and re-ran the same doomed stage
# with fresh spend -- every thirty minutes, indefinitely, for a fault that was
# not going to fix itself. `retry_count` was written on every failure and read
# by nothing. This gate is the reader.
#
# THE RULE: while at least FAILURE_BACKOFF_THRESHOLD unresolved dead letters
# FROM STAGES THAT FAILED exist for the same (asset, pipeline) inside
# FAILURE_BACKOFF_WINDOW_HOURS, no FRESH run is created for it. A dead letter
# a stage recorded about ONE handled item before completing is not evidence of
# a doomed stage and does not count -- see `_recent_unresolved_failures`, which
# is where that cost six hours of an asset's output.
# Resuming an active (interrupted) run is still
# allowed -- that is owed work, not a retry. The gate reopens two ways, both
# deliberate: the operator resolves the dead letters (sets resolved_at), or
# the window rolls past the failures with no new ones.
#
# THE NUMBERS ARE ENGINEERING CONSTANTS, not governance. They tune how much
# evidence of a persistent fault is required before the scheduler stops
# feeding it money, the same class of knob as a retry count on an HTTP call.
# Three failures at generation's 30-minute cadence is ninety minutes of the
# same crash -- past any transient. Six hours matches PAGE_COOLDOWN, so the
# one page this gate sends and the gate itself reopen on the same clock: a
# still-broken pipeline re-announces itself when it starts spending again.
FAILURE_BACKOFF_THRESHOLD = 3
FAILURE_BACKOFF_WINDOW_HOURS = 6


def _recent_unresolved_failures(
    conn, asset_id: int | None, pipeline_type: str
) -> tuple[int, str | None]:
    """
    (count, newest surfaced_at) of unresolved dead letters in the window.

    ONLY DEAD LETTERS FROM A STAGE THAT ACTUALLY FAILED, and the predicate is
    the whole correctness of this gate. `dead_letter` is not a failed-stage
    log: the generation stage writes one per HANDLED PER-ITEM outcome too --
    `generation.gates_refused_the_variant` when a gate refusal has no
    stochastic attempt left, and `_park_unresumable_variant` for a variant a
    human must reconcile -- against the stage it is standing in, which then
    `continue`s and COMPLETES. Three refused renders in six hours is a normal
    afternoon for a stochastic image model, and counting them here benched an
    asset's entire generation pipeline for six hours with items queued, every
    tick skipping, while the page claimed the pipeline was failing repeatedly.
    Nothing had failed.

    `fail_stage` is what makes the distinction a fact in the database rather
    than a guess: it sets `pipeline_stages.status = 'failed'` in the SAME
    transaction as the dead-letter insert, so a real crash is still counted.

    The gate's own argument above is what narrows it -- it exists because a
    FAILED run is not resumable, so the next tick built a fresh one and re-ran
    the same doomed stage with fresh spend. A per-item dead letter is not that
    shape: those paths exclude their item STRUCTURALLY (a terminal
    `content_items.status`, job rows moved out of `pending_variants`' reach),
    so the next tick advances to the next item instead of re-running this one.
    """
    row = conn.execute(
        """
        SELECT count(*), max(dl.surfaced_at)
          FROM dead_letter dl
          JOIN pipeline_stages ps ON ps.id = dl.stage_id
          JOIN pipeline_runs pr ON pr.id = ps.run_id
         WHERE dl.resolved_at IS NULL
           AND ps.status = 'failed'
           AND pr.asset_id IS NOT DISTINCT FROM %s
           AND pr.pipeline_type = %s
           AND dl.surfaced_at > now() - make_interval(hours => %s)
        """,
        (asset_id, pipeline_type, FAILURE_BACKOFF_WINDOW_HOURS),
    ).fetchone()
    return int(row[0]), (str(row[1]) if row[1] is not None else None)


def _create_or_resume_with_backoff(
    conn, notifier, asset_id: int | None, slug: str, pipeline_type: str
) -> int | None:
    """
    The trigger-path launch gate. Returns a run id, or None when refused.

    Ordering is the point: an ACTIVE run (interrupted by a crash, say) is
    resumed unconditionally -- the backoff gates only the creation of FRESH
    runs, because a resume finishes work already paid for while a fresh run
    starts paying again. Mirrors the preflight-skip pattern: one event on the
    forensic log per refused tick, one page deduped to the 6-hour cooldown.
    """
    existing = find_active_run(conn, asset_id, pipeline_type)
    if existing is not None:
        return existing

    failures, newest = _recent_unresolved_failures(conn, asset_id, pipeline_type)
    if failures < FAILURE_BACKOFF_THRESHOLD:
        return create_or_resume_run(
            conn, asset_id, pipeline_type, PIPELINES[pipeline_type]
        )

    logger.error(
        "%s tick for %s skipped: %d unresolved dead letters in the last %dh",
        pipeline_type,
        slug,
        failures,
        FAILURE_BACKOFF_WINDOW_HOURS,
    )
    log_event(
        conn,
        f"{pipeline_type}.tick_skipped_backoff",
        asset_id=asset_id,
        asset_slug=slug,
        unresolved_failures=failures,
        newest_failure_at=newest,
        window_hours=FAILURE_BACKOFF_WINDOW_HOURS,
        threshold=FAILURE_BACKOFF_THRESHOLD,
    )
    page_operator(
        notifier,
        conn,
        f"The {pipeline_type} pipeline for {slug} is failing repeatedly; "
        f"ticks are paused",
        (
            f"{failures} unresolved dead letters for ({slug}, {pipeline_type}) "
            f"in the last {FAILURE_BACKOFF_WINDOW_HOURS}h (newest {newest}). "
            f"No fresh run will be created while they stand, so the fault "
            f"stops burning a fresh model-call budget every tick.\n\n"
            f"To resume: fix the cause, then resolve the dead letters "
            f"(UPDATE dead_letter SET resolved_at = now() WHERE resolved_at "
            f"IS NULL). Ticks also resume on their own once the failures age "
            f"past the window -- and fail again if the cause is still there."
        ),
        category="failure_backoff",
        dedupe_key=f"backoff:{pipeline_type}:{slug}",
    )
    return None


def _preflight_or_skip(conn, notifier, pipeline_type: str) -> str | None:
    """
    The model-call preflight, hoisted so every model-calling trigger shares it.

    Returns None when the tick may proceed, or a status string when it was
    skipped. Born in the generation trigger (2026-09-11, `claude.exe` absent
    from LocalSystem's PATH: six runs, six identical pages, six `failed` rows
    for a condition known before the first run opened); research and strategy
    make the same model calls and had the same hole. The learning trigger
    deliberately does NOT call this -- that pipeline makes no model call
    (T-06-21 states it plainly), so gating it on the CLI would skip working
    non-model work over an irrelevant dependency, which is exactly what
    `ops/preflight.py`'s own doctrine forbids.
    """
    problems = check_model_call_dependencies()
    if not problems:
        return None
    logger.error("%s tick skipped: %s", pipeline_type, describe(problems))
    log_event(
        conn,
        f"{pipeline_type}.tick_skipped_preflight",
        problems=[dataclasses.asdict(problem) for problem in problems],
    )
    conn.commit()
    page_operator(
        notifier,
        conn,
        f"{pipeline_type.capitalize()} ticks are being skipped",
        describe(problems),
        category="preflight",
        dedupe_key=f"preflight:{problems[0].name}",
    )
    return f"skipped: {problems[0].name}"


def _drive_run_for_trigger(
    conn, notifier, run_id: int, slug: str, pipeline_type: str
) -> str:
    """
    resume_run, with the per-asset failure policy every trigger shares.

    One asset's failure must not cancel the rest of the portfolio's tick
    (D-40), so nothing propagates. Three outcomes, three treatments:

      * `SpendCapExceeded` -- resume_run has already paged it, with the
        refusal's own reason and dedupe key. Recording it again here would be
        a second page for one refusal, so it is status-only.
      * `StageClaimFailed` -- the stage is 'running' wreckage the reaper will
        adjudicate within minutes; paging on a state that self-resolves on the
        next sweep trains the operator to ignore the pager. Status-only.
      * anything else -- the failure escaped the run entirely, which usually
        means the connection under it died and the stage-level failure path
        died with it. That used to reach nothing but a log file; now it pages,
        on a fresh connection, because the loop's own one is the prime suspect.
    """
    try:
        return resume_run(conn, run_id, notifier=notifier)
    except SpendCapExceeded as exc:
        logger.warning("%s run %s refused for %s: %s", pipeline_type, run_id, slug, exc)
        return f"refused: {exc.reason}"
    except StageClaimFailed as exc:
        logger.warning("%s run %s not claimable for %s: %s", pipeline_type, run_id, slug, exc)
        return "blocked: awaiting_reaper"
    except Exception as exc:
        logger.exception("%s run %s failed for %s", pipeline_type, run_id, slug)
        _page_trigger_failure(notifier, slug, pipeline_type, run_id, exc)
        return f"error: {type(exc).__name__}: {exc}"


def _page_trigger_failure(
    notifier, slug: str, pipeline_type: str, run_id: int | None, exc: Exception
) -> None:
    """
    Page about a per-asset trigger failure, on a FRESH connection.

    The loop's own connection is the most likely casualty when this fires (a
    dead pooled connection kills the run AND the failure handler with it), so
    the page's dedupe bookkeeping gets a fresh one. If even that fails, page
    with no bookkeeping -- `page_operator` itself never raises, but building a
    connection can, and a logger-only failure here was exactly the silence
    this helper replaces.
    """
    title = f"{pipeline_type.capitalize()} trigger failed for {slug}"
    body = (
        f"run {run_id}: {type(exc).__name__}: {exc}\n\n"
        f"The stage-level failure (if one was reached) is dead-lettered; this "
        f"page exists because the failure escaped the run entirely, which "
        f"usually means the connection under it died."
    )
    meta = {
        "category": type(exc).__name__,
        "dedupe_key": f"trigger:{pipeline_type}:{slug}",
    }
    try:
        with get_conn() as fresh:
            page_operator(notifier, fresh, title, body, **meta)
    except Exception:
        logger.exception("could not page about the trigger failure on a fresh conn")
        try:
            notifier.page(title, body, category=meta["category"])
        except Exception:
            logger.exception("could not page about the trigger failure at all")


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
    from ops.health import (
        ORCHESTRATOR_STARTED_CATEGORY,
        _current_git_sha,
        last_git_failure,
    )

    try:
        git_sha = _current_git_sha()
        # THE REASON TRAVELS WITH THE ABSENCE. Every `orchestrator.started`
        # event from 2026-09-14 to 2026-09-17 carried `git_sha: null` and
        # nothing else, so `check_build_identity` -- which returns [] on a null
        # sha -- was inert for its whole life and no record anywhere said why.
        # A null with a reason beside it is a null somebody can act on.
        detail = {"git_sha": git_sha, "pid": os.getpid()}
        if git_sha is None:
            detail["git_sha_unavailable"] = last_git_failure() or "unknown"
        log_event(conn, ORCHESTRATOR_STARTED_CATEGORY, **detail)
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
        # Skipping here rather than failing inside the stage is the difference
        # between "no tick happened, and here is why" and a pile of `failed`
        # rows that read as evidence about content generation. The full story
        # lives on `_preflight_or_skip`, which research and strategy share.
        skipped = _preflight_or_skip(conn, notifier, GENERATION_PIPELINE_TYPE)
        if skipped is not None:
            return {"preflight": skipped}

        assets = conn.execute(
            "SELECT id, slug FROM assets WHERE status = 'active' ORDER BY id"
        ).fetchall()
        for asset_id, slug in assets:
            # Backoff BEFORE a fresh run exists: a pipeline that has been
            # dying repeatedly does not get a new run (and a new spend) every
            # thirty minutes. See the constants at the top of this module.
            run_id = _create_or_resume_with_backoff(
                conn, notifier, asset_id, slug, GENERATION_PIPELINE_TYPE
            )
            if run_id is None:
                statuses[slug] = "skipped: failure_backoff"
                continue
            statuses[slug] = _drive_run_for_trigger(
                conn, notifier, run_id, slug, GENERATION_PIPELINE_TYPE
            )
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
        # The same preflight the generation trigger runs, for the same 2026-09-11
        # reason: research tags through Haiku, so a missing CLI dooms the run
        # before it opens, and opening it anyway files the failure as evidence
        # about research.
        skipped = _preflight_or_skip(conn, notifier, RESEARCH_PIPELINE_TYPE)
        if skipped is not None:
            return {"preflight": skipped}

        assets = conn.execute(
            "SELECT id, slug FROM assets WHERE status = 'active' ORDER BY id"
        ).fetchall()
        for asset_id, slug in assets:
            run_id = _create_or_resume_with_backoff(
                conn, notifier, asset_id, slug, RESEARCH_PIPELINE_TYPE
            )
            if run_id is None:
                statuses[slug] = "skipped: failure_backoff"
                continue
            statuses[slug] = _drive_run_for_trigger(
                conn, notifier, run_id, slug, RESEARCH_PIPELINE_TYPE
            )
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
        # Preflighted like generation and research: a cascade is seventeen
        # model calls, every one of which needs the CLI that was missing on
        # 2026-09-11. A monthly cadence makes the alternative WORSE, not
        # better -- a wasted monthly tick is a month of no strategy.
        skipped = _preflight_or_skip(conn, notifier, STRATEGY_PIPELINE_TYPE)
        if skipped is not None:
            return {"preflight": skipped}

        assets = conn.execute(
            "SELECT id, slug FROM assets WHERE status = 'active' ORDER BY id"
        ).fetchall()
        for asset_id, slug in assets:
            run_id = _create_or_resume_with_backoff(
                conn, notifier, asset_id, slug, STRATEGY_PIPELINE_TYPE
            )
            if run_id is None:
                statuses[slug] = "skipped: failure_backoff"
                continue
            statuses[slug] = _drive_run_for_trigger(
                conn, notifier, run_id, slug, STRATEGY_PIPELINE_TYPE
            )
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
        # NO model-call preflight here, on purpose. This pipeline makes no
        # model call (T-06-21 says so plainly, and leans on it), so gating it
        # on the CLI would skip working non-model work over an irrelevant
        # dependency -- exactly what ops/preflight.py's own doctrine forbids.
        # The failure BACKOFF still applies: a learning stage that keeps
        # dead-lettering re-runs monthly at worst, but a manual or emergency
        # re-drive loop is bounded by the same gate as everything else.
        assets = conn.execute(
            "SELECT id, slug FROM assets WHERE status = 'active' ORDER BY id"
        ).fetchall()
        for asset_id, slug in assets:
            run_id = _create_or_resume_with_backoff(
                conn, notifier, asset_id, slug, LEARNING_PIPELINE_TYPE
            )
            if run_id is None:
                statuses[slug] = "skipped: failure_backoff"
                continue
            statuses[slug] = _drive_run_for_trigger(
                conn, notifier, run_id, slug, LEARNING_PIPELINE_TYPE
            )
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


def trigger_weekly_calendar_tick(notifier=None) -> dict:
    """
    Plan the COMING week for every active channel, from the strategy in force.

    The wiring the loop-closure work (2026-09-11) named as a main-session TODO
    in `orchestrator/stages/strategy_stage.py`. This is NOT a create-or-resume
    pipeline run: it is a single idempotent planning call
    (`run_weekly_calendar_tick`, idempotent per-channel-week via
    `_week_already_planned`), so it needs no run row and no preflight -- it
    makes no model call, it reads the strategy already in force and writes
    `content_items`. Registered only when `strategy_trigger_enabled` is true:
    the tick executes the strategy the cascade produced, so it rides the same
    operator switch rather than inventing a second one.

    THE THROUGHPUT FIX it delivers: the monthly cascade's `run_calendar` plans
    exactly one week, so weeks two through four of every month had no
    `content_items` at all -- the calendar went dark ~75% of the time, which
    quartered both output and the observation rate REQ-005's evidence threshold
    depends on. A weekly tick keeps the coming week planned from the current
    strategy while the monthly cascade keeps OWNING the strategy.
    """
    from orchestrator.stages.strategy_stage import run_weekly_calendar_tick

    notifier = notifier if notifier is not None else build_notifier()
    with get_conn() as conn:
        try:
            result = run_weekly_calendar_tick(conn)
        except Exception as exc:
            # One tick's failure is a missed week of planning, recovered by the
            # next weekly tick -- it must not take the scheduler thread down.
            # Page and log, same posture as the per-asset trigger except blocks.
            logger.exception("weekly calendar tick failed")
            _page_trigger_failure(
                notifier, "all-assets", "weekly_calendar", None, exc
            )
            return {"error": "tick_failed"}
    logger.info("weekly calendar tick: %s", result)
    return result


def trigger_community_ingest(notifier=None):
    """
    Poll our own recent publications for new comments and reply where fit.

    The wiring the research/community work (2026-09-11) named as a TODO in
    `community/ingest.py`. Until 2026-10-30 the ports were the fail-closed
    placeholders, so every tick recorded `community.comments_source_unavailable`
    (829 times in the week before it was wired); now both halves go through
    `community.zernio_comments.ZernioOwnPostComments`.
    The reply cadence itself lives in `poll_own_post_comments` (a property of
    the behaviour, per its docstring), not in the trigger interval.

    REQ-003 holds structurally: the port only ever lists comments on OUR
    publications, and a reply that fails its own-post verification is refused
    and never retried.
    """
    from community.ingest import poll_own_post_comments
    from community.zernio_comments import ZernioOwnPostComments

    notifier = notifier if notifier is not None else build_notifier()
    with get_conn() as conn:
        try:
            # Live since 2026-10-30: Zernio's inbox comments endpoints, one
            # adapter for both halves. Sending is still gated by
            # `comment_replies` in config/invariants.yaml (kill switch + mode).
            transport = ZernioOwnPostComments(conn)
            result = poll_own_post_comments(
                conn,
                comments_port=transport,
                reply_port=transport,
            )
        except Exception as exc:
            logger.exception("community ingest tick failed")
            _page_trigger_failure(
                notifier, "all-assets", "community_ingest", None, exc
            )
            return {"error": "tick_failed"}
        # The link's first comment, checked once per post and posted again
        # if it never landed (`community.first_comment_check`, 2026-10-30).
        try:
            from community.first_comment_check import ensure_first_comments

            result = {"replies": result, "first_comments": ensure_first_comments(conn, transport)}
        except Exception:
            logger.exception("first comment check failed")
    logger.info("community ingest tick: %s", result)
    return result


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


def trigger_maintainer_sweep(notifier=None) -> str:
    """
    One maintainer tick: look, act on what was MEASURED, report the rest.

    Not a `pipeline_runs` type, and the omission is the same judgement
    `trigger_publish_pipeline` made for itself: the state machine exists to
    make a multi-stage sequence resumable after a crash, and this is one pass
    over a list of findings with no stage to resume. A crashed sweep is simply
    re-run an hour later against the same findings, because the findings are
    derived from the database rather than accumulated in it.

    ONE TRANSACTION. The decline and the event recording it commit together --
    an item declined with nothing saying who decided it, or why, is exactly
    what `decline_item`'s required author and reason exist to prevent. The
    notification is sent by the sweep AFTER that, so the failure direction is
    "committed but unannounced" rather than "announced but not committed".
    """
    notifier = notifier if notifier is not None else build_notifier()
    try:
        with get_conn() as conn:
            result = run_maintainer_sweep(conn, notifier=notifier)
            conn.commit()
    except Exception as exc:  # noqa: BLE001 - a sweep must not kill the process
        # PER TICK, like every other trigger here. The maintainer is the thing
        # that notices problems; a maintainer that takes the scheduler down
        # when IT has a problem is worse than no maintainer.
        logger.exception("maintainer sweep failed")
        return f"error: {type(exc).__name__}: {exc}"
    logger.info("maintainer sweep: %s", result)
    return str(result)
