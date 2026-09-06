"""
Stage 2: the strategy cascade, as four resumable sub-stages.

    strategy_cascade -> strategy_critique -> strategy_tactics -> strategy_calendar

All four names were registered from day one, before any of the bodies was more
than a tracer, and that sequencing paid: `pipeline_runs`/`pipeline_stages` rows
are created from `PIPELINES[pipeline_type]` at `create_run` time, so adding a
stage name later would have left every in-flight run with a stage list that no
longer matched the pipeline. 05-04 widened all four BODIES without
re-registering anything and without stranding a run.

The shape the bodies now have
-------------------------------
`strategy_cascade`  one CMO session, ONE asset level, one channel level per
                    active channel.
`strategy_critique` five specialists, each shown only its own domain slice,
                    then activation of whatever the round approved.
`strategy_tactics`  one tactic per specialist domain, per channel.
`strategy_calendar` one week per channel, idempotent per channel-week so a
                    killed run resumes without duplicating what it finished.

The per-run model-call count is a FORMULA, not a total:
`strategy.cascade.expected_model_calls(channels)`. It is asserted against a
recording fake, because "cost scales with post volume x 15" is what happens
when the number of calls becomes something a model decides.

Why the names are prefixed
----------------------------
`STAGE_REGISTRY` is one flat namespace across every pipeline, which
`research_stage.py` warns about in its own constants. `cascade` and `calendar`
are exactly the kind of generic names two pipelines would both want.

Why each body re-derives everything from the database
-------------------------------------------------------
Nothing is passed between stages in memory, because nothing survives the process
boundary -- that is REQ-014's whole contract. Each body reads the run's asset,
finds the strategy rows its predecessor committed, and works from those. A
reboot between `strategy_tactics` and `strategy_calendar` resumes at the
calendar with the tactic already on disk, which is the only reason a stage
boundary is worth having.

Injection seams, and the absence of them
------------------------------------------
`resume_run` calls a body as `body(run_id=..., stage_id=..., conn=conn)` and
passes nothing else, so the model-call seams below are ORDINARY MODULE-LEVEL
NAMES (`run_cmo_cascade`, `cascade_asset_strategy`, ...) resolved at call time.
A test that drives `resume_run` with fakes monkeypatches those names on this
module; production never touches them. There is deliberately no mutable
`QUERY_FN` global -- a test seam that production code reads is a test seam
production can accidentally depend on.
"""

from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
from typing import Any

from agents.roster import tactic_roles
from config import settings
from db.client import log_event
from orchestrator.state_machine import PIPELINES, STAGE_REGISTRY
from strategy import StrategyRow
from strategy.allocator import build_week_calendar
from strategy.cascade import (
    ActivationRefused,
    activate_strategy,
    cascade_asset_level,
    cascade_channel_level,
    cascade_tactics,
    plan_from_constraints,
)
from strategy.critique import critique_draft
from strategy.cmo import run_cmo_cascade

__all__ = [
    "CALENDAR_TACTIC_ROLE",
    "PIPELINE_TYPE",
    "STAGE_CALENDAR",
    "STAGE_CASCADE",
    "STAGE_CRITIQUE",
    "STAGE_NAMES",
    "STAGE_TACTICS",
    "STRATEGY_DAY_OF_MONTH",
    "STRATEGY_HOUR",
    "STRATEGY_MINUTE",
    "active_channels",
    "resolve_exploration_floor",
    "run_calendar",
    "run_cascade",
    "run_critique",
    "run_tactics",
]

PIPELINE_TYPE = "strategy"

STAGE_CASCADE = "strategy_cascade"
STAGE_CRITIQUE = "strategy_critique"
STAGE_TACTICS = "strategy_tactics"
STAGE_CALENDAR = "strategy_calendar"

STAGE_NAMES = [STAGE_CASCADE, STAGE_CRITIQUE, STAGE_TACTICS, STAGE_CALENDAR]


@dataclasses.dataclass(frozen=True)
class ChannelRef:
    id: int
    platform: str


class StrategyStageInputMissing(LookupError):
    """
    A stage was reached without the row its predecessor was supposed to write.

    A distinct type because the two ways to get here need opposite responses: a
    genuine gap in the cascade (the predecessor failed and something drove past
    it) versus a run pointed at an asset that has no channel yet, which is a
    setup problem an operator fixes in the database.
    """


def resolve_exploration_floor() -> float:
    """
    REQ-012's floor, from the invariants file. Fail-closed.

    A named function rather than an inline call so the production path is
    greppable and so a test can substitute a floor explicitly and say that it
    did. `exploration_floor` is null in `config/invariants.yaml` today, so this
    RAISES `InvariantNotSet` on the production path -- deliberately, and by the
    same rule as `competitor_median_min_n`. No calendar has ever been built from
    the invariant, and none will be until the operator writes a number.
    """
    return settings.get_exploration_floor()


def _require_asset_id(conn: Any, run_id: int) -> int:
    row = conn.execute(
        "SELECT asset_id FROM pipeline_runs WHERE id = %s", (run_id,)
    ).fetchone()
    if row is None or row[0] is None:
        raise StrategyStageInputMissing(
            f"run {run_id} has no asset_id. A strategy cascade is per asset, "
            f"and REQ-009 meters spend per asset -- there is nothing to bill "
            f"a portfolio-wide strategy run to."
        )
    return int(row[0])


def active_channels(conn: Any, asset_id: int) -> list[ChannelRef]:
    """
    Every ACTIVE channel of this asset, in a stable id order.

    Refuses on zero: an asset with no channel has nothing for the cascade's
    channel level to narrow to, and a run that "succeeded" with no channel
    strategy would produce a portfolio and an asset row nobody can act on.

    No upper bound, and the ORDER is the point. The tracer refused on more than
    one channel deliberately (silently picking the first would have given the
    others a strategy nobody wrote); this fans out, so every channel gets its
    own SMM call, its own tactics and its own week. The ordering is by id so a
    resumed run walks the channels in the same sequence the killed one did.
    """
    rows = conn.execute(
        "SELECT id, platform FROM channels "
        "WHERE asset_id = %s AND status = 'active' ORDER BY id",
        (asset_id,),
    ).fetchall()
    if not rows:
        raise StrategyStageInputMissing(
            f"asset {asset_id} has no active channel. The cascade's channel "
            f"level has nothing to narrow to."
        )
    return [ChannelRef(id=int(r[0]), platform=str(r[1])) for r in rows]


def _latest_strategy(
    conn: Any, *, asset_id: int, level: str, channel_id: int | None = None
) -> StrategyRow:
    """
    The newest strategy row at one level, optionally for one channel.

    `channel_id` is a genuine three-way parameter and the SQL says so:
    `IS NOT DISTINCT FROM` when a channel is named (so a NULL-channel row is
    matched by passing None), and no channel predicate at all when it is not.
    Once an asset has several channels, "the latest channel strategy" is not a
    question with one answer, and a caller that forgot to say which channel
    would silently get whichever was written last.
    """
    where = "asset_id = %s AND level = %s"
    params: list[Any] = [asset_id, level]
    if channel_id is not None:
        where += " AND channel_id IS NOT DISTINCT FROM %s"
        params.append(channel_id)
    row = conn.execute(
        "SELECT id, asset_id, channel_id, level, version, status, "
        "       constraints_json, hypotheses_json, created_by_agent, "
        "       parent_version_id "
        "  FROM strategies "
        f" WHERE {where} "
        " ORDER BY version DESC, id DESC LIMIT 1",
        tuple(params),
    ).fetchone()
    if row is None:
        raise StrategyStageInputMissing(
            f"asset {asset_id} has no {level!r} strategy row"
            + (f" for channel {channel_id}" if channel_id is not None else "")
            + ". The stage that writes it either did not run or did not "
            "succeed, and driving past that would build on a level that does "
            "not exist."
        )
    return StrategyRow(
        id=int(row[0]),
        asset_id=int(row[1]),
        channel_id=None if row[2] is None else int(row[2]),
        level=str(row[3]),
        version=int(row[4]),
        status=str(row[5]),
        constraints=row[6] or {},
        hypotheses=row[7] or [],
        created_by_agent=str(row[8]),
        parent_version_id=None if row[9] is None else int(row[9]),
    )


# ---------------------------------------------------------------------------
# Stage bodies
# ---------------------------------------------------------------------------


def run_cascade(run_id: int, stage_id: int, conn: Any) -> dict[str, Any]:
    """
    CMO session, ONE asset level, then one channel level per active channel.

    The CMO runs once and the asset level runs once, however many channels the
    asset has. Only the channel level fans out -- which is what "top-down
    constraint propagation" means: one portfolio decision, narrowed once per
    asset, narrowed again per channel.
    """
    asset_id = _require_asset_id(conn, run_id)
    channels = active_channels(conn, asset_id)

    context = {"run_id": run_id, "stage_id": stage_id}

    # `asyncio.run` rather than a shared loop, matching `run_agent_stage_sync`'s
    # reasoning: one stage is one session is one loop, so there is no long-lived
    # loop for a session to survive in (REQ-031).
    portfolio = asyncio.run(
        run_cmo_cascade(conn, run_id, stage_id, asset_id)
    )
    asset_row = cascade_asset_level(
        conn, portfolio=portfolio, asset_id=asset_id, context=context
    )

    channel_rows: dict[int, int] = {}
    for channel in channels:
        row = cascade_channel_level(
            conn,
            asset_row=asset_row,
            asset_id=asset_id,
            channel_id=channel.id,
            channel_platform=channel.platform,
            context=context,
        )
        channel_rows[channel.id] = row.id

    log_event(
        conn,
        "strategy.cascade_levels_written",
        run_id=run_id,
        stage_id=stage_id,
        asset_id=asset_id,
        portfolio_id=portfolio.id,
        asset_strategy_id=asset_row.id,
        channels=len(channel_rows),
    )
    return {
        "asset_id": asset_id,
        "channel_ids": [c.id for c in channels],
        "portfolio_strategy_id": portfolio.id,
        "asset_strategy_id": asset_row.id,
        # Keyed by channel id as a STRING: this dict is round-tripped through
        # `output_json`, and JSON object keys are strings, so writing ints here
        # would give a reader a different type than a reader of the stored row.
        "channel_strategy_ids": {str(k): v for k, v in channel_rows.items()},
    }


def run_critique(run_id: int, stage_id: int, conn: Any) -> dict[str, Any]:
    """
    Five specialists review the portfolio draft, each seeing only its own slice.

    A blocked critique is NOT a stage failure. The drafts are reviewable, the
    tactics and calendar still run, and an operator reads the conflicts out of
    this stage's `output_json`. Dead-lettering here would take a legitimate
    cycle outcome and file it as a bug.

    `enforced` is now TRUE, and it means one specific thing: a passing round
    promotes the run's drafts to `active` where nothing is active yet, and a
    blocked one leaves every level `draft`. It does NOT mean the critique can
    change a strategy that is already in force -- see `activate_strategy` for
    where REQ-005's boundary falls and why this cascade stops at it.
    """
    asset_id = _require_asset_id(conn, run_id)
    portfolio = _latest_strategy(conn, asset_id=asset_id, level="portfolio")
    outcome = critique_draft(
        conn,
        strategy=portfolio,
        asset_id=asset_id,
        context={"run_id": run_id, "stage_id": stage_id},
    )
    return {
        "asset_id": asset_id,
        "strategy_id": portfolio.id,
        "enforced": True,
        **outcome.as_output(),
        **_activate_reviewed_drafts(
            conn, asset_id=asset_id, portfolio=portfolio, approved=outcome.approved
        ),
    }


def _activate_reviewed_drafts(
    conn: Any, *, asset_id: int, portfolio: StrategyRow, approved: bool
) -> dict[str, Any]:
    """
    Promote this run's drafts, or record why each one was not promoted.

    The EVIDENCE is the portfolio row's `evidence_refs` -- the
    `research_findings` ids the CMO actually read, written by `run_cmo_cascade`
    at insert time. It is propagated down to the asset and channel rows rather
    than recomputed, because those levels read no findings of their own: what
    they are evidenced BY is the portfolio decision they narrow, which is
    evidenced by those findings. Re-deriving a different set per level would put
    ids in a row that the agent writing it never saw.

    A refusal at one level does not stop the others. They are separate rows with
    separate incumbents -- a channel that already has an active strategy must
    not prevent a channel that has none from getting its first.
    """
    if not approved:
        return {
            "activated": {},
            "activation_refusals": {
                "*": "critique blocked; every level stays draft and reviewable"
            },
        }

    evidence_refs = _evidence_refs(conn, portfolio.id)
    targets: list[StrategyRow] = [portfolio]
    for level, channel_id in [("asset", None)] + [
        ("channel", c.id) for c in active_channels(conn, asset_id)
    ]:
        try:
            targets.append(
                _latest_strategy(
                    conn, asset_id=asset_id, level=level, channel_id=channel_id
                )
            )
        except StrategyStageInputMissing:
            # A level the cascade never wrote is not a level to activate. The
            # cascade stage would have failed first; this keeps the critique
            # stage from turning that into a second, more confusing failure.
            continue

    activated: dict[str, str] = {}
    refusals: dict[str, str] = {}
    for row in targets:
        try:
            activated[str(row.id)] = activate_strategy(
                conn, strategy_id=row.id, evidence_refs=evidence_refs
            )
        except ActivationRefused as exc:
            refusals[str(row.id)] = f"{exc.reason}: {exc}"
    return {"activated": activated, "activation_refusals": refusals}


def _evidence_refs(conn: Any, strategy_id: int) -> list[int]:
    row = conn.execute(
        "SELECT evidence_refs FROM strategies WHERE id = %s", (strategy_id,)
    ).fetchone()
    return [int(x) for x in (row[0] or [])] if row else []


def run_tactics(run_id: int, stage_id: int, conn: Any) -> dict[str, Any]:
    """
    One tactic per specialist domain, per channel.

    The domains are DERIVED from the roster (`tactic_roles()`): every agent
    whose output schema is a `TacticOutput`. Growth & Analytics is absent
    because its schema is a `CritiqueVerdict` -- it grades work rather than
    proposing it, which is REQ-007's boundary showing up as a type.
    """
    asset_id = _require_asset_id(conn, run_id)
    channels = active_channels(conn, asset_id)
    context = {"run_id": run_id, "stage_id": stage_id}

    per_channel: dict[str, dict[str, int]] = {}
    for channel in channels:
        channel_strategy = _latest_strategy(
            conn, asset_id=asset_id, level="channel", channel_id=channel.id
        )
        written: dict[str, int] = {}
        for role in tactic_roles():
            written[role] = cascade_tactics(
                conn,
                channel=channel_strategy,
                asset_id=asset_id,
                agent_role=role,
                context=context,
            )
        per_channel[str(channel.id)] = written

    return {
        "asset_id": asset_id,
        "domains": list(tactic_roles()),
        "tactic_ids_by_channel": per_channel,
    }


#: Which specialist's tactic a calendar item is filed against.
#:
#: `content_items.tactic_id` holds exactly ONE tactic, and a channel now has
#: four -- one per specialist domain. Picking "the latest" would be an
#: arbitrary choice recorded as a fact: whichever specialist happened to be
#: called last would own every post that week, and nothing in the row would say
#: the choice was arbitrary.
#:
#: The copywriter's tactic is the one non-arbitrary answer available under a
#: single-column link. Every content item this system produces has COPY --
#: `generation/copy.py` runs for every variant and REQ-025 composites its text
#: -- while a still image has no video tactic and a video has no still-image
#: one. It is the only domain that applies to 100% of slots.
#:
#: What a later reader must NOT conclude: that this item's tactic is the only
#: tactic that shaped it. Phase 6 grading a post against its `tactic_id` is
#: grading it against its copy direction alone. If per-domain attribution is
#: needed, the honest fix is a link table, not a re-reading of this column.
CALENDAR_TACTIC_ROLE = "copywriter"

#: The monthly cadence, living beside the stage rather than beside the
#: scheduler. Two copies of a schedule disagree eventually and the wrong one is
#: always the one nobody reads (`research_stage.py`'s rule, applied again).
#:
#: Day 1 because a monthly strategy is for the month it opens, and 04:45 for
#: `job:backup`'s reason turned around: it is far from 03:30 so a cascade does
#: not start while a snapshot is reading every table.
STRATEGY_DAY_OF_MONTH = "1"
STRATEGY_HOUR = 4
STRATEGY_MINUTE = 45


def _calendar_tactic_id(conn: Any, channel_strategy_id: int) -> int:
    """The channel's copywriter tactic. Refuses rather than substituting one."""
    row = conn.execute(
        "SELECT id FROM tactics "
        " WHERE strategy_id = %s AND owner_agent = %s "
        " ORDER BY id DESC LIMIT 1",
        (channel_strategy_id, CALENDAR_TACTIC_ROLE),
    ).fetchone()
    if row is None:
        raise StrategyStageInputMissing(
            f"channel strategy {channel_strategy_id} has no "
            f"{CALENDAR_TACTIC_ROLE!r} tactic. The calendar hangs every content "
            f"item off one, and falling back to another domain's tactic would "
            f"file every post that week against a specialist who never wrote a "
            f"line of it."
        )
    return int(row[0])


def _week_already_planned(
    conn: Any, *, channel_id: int, week_start: dt.datetime, slots: int
) -> int:
    """
    How many items this CHANNEL already has for this week. Resume idempotency.

    Keyed on the channel, not on the tactic, and the difference is not cosmetic.
    `content_items` has no channel column -- an item reaches a channel through
    its tactic's strategy -- so the tactic id is the obvious key and it is the
    WRONG one: a second run in the same week writes a new channel strategy and
    a new set of tactics, so a tactic-keyed check would find nothing and plan a
    second week on top of the first. Twenty posts for a week somebody sized at
    ten, silently. An emergency re-run days after a monthly cascade is exactly
    that scenario, and it is a supported operation.

    Whole-week granularity rather than per-slot, and that is a fact about
    `build_week_calendar` rather than a shortcut: it writes the entire week
    inside ONE transaction, so a killed process leaves either the whole week or
    none of it. The state a crash CAN leave is "some channels done, others not"
    -- this stage's loop is not transactional across channels -- and that is
    exactly what this check makes safe to re-drive.

    A PARTIAL count is therefore a state nothing in this system can produce, and
    it is REFUSED rather than topped up. Adding the missing slots would paper
    over whatever did produce it, and a half-designed week is worse than no week
    for REQ-021's reason: the missing half is indistinguishable from a week that
    was simply smaller.
    """
    count = conn.execute(
        "SELECT count(*) FROM content_items ci "
        "  JOIN tactics t ON t.id = ci.tactic_id "
        "  JOIN strategies s ON s.id = t.strategy_id "
        " WHERE s.channel_id = %s "
        "   AND ci.planned_for >= %s AND ci.planned_for < %s",
        (channel_id, week_start, week_start + dt.timedelta(days=7)),
    ).fetchone()[0]
    if 0 < int(count) < slots:
        raise StrategyStageInputMissing(
            f"channel {channel_id} already has {count} of {slots} planned items "
            f"for the week of {week_start.date()}. `build_week_calendar` writes "
            f"a week in one transaction, so a partial week cannot come from a "
            f"crash -- something else wrote these. Refusing to top them up: the "
            f"result would be a week whose design nobody chose."
        )
    return int(count)


def run_calendar(run_id: int, stage_id: int, conn: Any) -> dict[str, Any]:
    """
    One week per active channel, sized by that channel's own strategy.

    The floor comes from the invariants file and nowhere else. There is no
    parameter for it on this body, because `resume_run` could not pass one and
    because a floor a caller can supply on the production path is not a
    governance number. It is resolved ONCE, before the loop, so a run cannot
    build channel A's week under one floor and channel B's under another.

    Resumable per channel: a week that already exists is reused, not rebuilt.
    """
    asset_id = _require_asset_id(conn, run_id)
    channels = active_channels(conn, asset_id)
    floor = resolve_exploration_floor()
    week_start = _next_week_start()

    per_channel: dict[str, dict[str, Any]] = {}
    written = 0
    reused = 0

    for channel in channels:
        channel_strategy = _latest_strategy(
            conn, asset_id=asset_id, level="channel", channel_id=channel.id
        )
        plan = plan_from_constraints(channel_strategy)
        tactic_id = _calendar_tactic_id(conn, channel_strategy.id)

        existing = _week_already_planned(
            conn,
            channel_id=channel.id,
            week_start=week_start,
            slots=plan.posts_per_week,
        )
        if existing:
            reused += 1
            log_event(
                conn,
                "strategy.calendar_week_already_planned",
                run_id=run_id,
                stage_id=stage_id,
                asset_id=asset_id,
                channel_id=channel.id,
                tactic_id=tactic_id,
                items=existing,
                week_start=week_start.isoformat(),
            )
            per_channel[str(channel.id)] = {
                "tactic_id": tactic_id,
                "slots": plan.posts_per_week,
                "items": existing,
                "reused": True,
            }
            continue

        calendar = build_week_calendar(
            conn,
            asset_id=asset_id,
            channel_id=channel.id,
            tactic_id=tactic_id,
            week_start=week_start,
            slots=plan.posts_per_week,
            vocabulary=plan.vocabulary,
            floor=floor,
        )
        written += 1
        per_channel[str(channel.id)] = {
            "tactic_id": tactic_id,
            "slots": calendar.slots,
            "exploration_slots": calendar.exploration_slots,
            "exploration_share": calendar.exploration_share,
            "floor": calendar.floor,
            "design_week_index": calendar.week_index,
            "content_item_ids": list(calendar.content_item_ids),
            "reused": False,
        }

    log_event(
        conn,
        "strategy.calendar_stage_complete",
        run_id=run_id,
        stage_id=stage_id,
        asset_id=asset_id,
        channels=len(channels),
        weeks_written=written,
        weeks_reused=reused,
        week_start=week_start.isoformat(),
    )
    return {
        "asset_id": asset_id,
        "channel_ids": [c.id for c in channels],
        "week_start": week_start.isoformat(),
        "floor": floor,
        "weeks_written": written,
        "weeks_reused": reused,
        "by_channel": per_channel,
    }


def _next_week_start(now: dt.datetime | None = None) -> dt.datetime:
    """Midnight UTC on the next Monday. The calendar plans forward, never over."""
    now = now or dt.datetime.now(dt.timezone.utc)
    days_ahead = 7 - now.weekday()
    start = (now + dt.timedelta(days=days_ahead)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return start


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

PIPELINES[PIPELINE_TYPE] = list(STAGE_NAMES)
STAGE_REGISTRY[STAGE_CASCADE] = run_cascade
STAGE_REGISTRY[STAGE_CRITIQUE] = run_critique
STAGE_REGISTRY[STAGE_TACTICS] = run_tactics
STAGE_REGISTRY[STAGE_CALENDAR] = run_calendar
