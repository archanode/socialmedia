"""
Stage 2: the strategy cascade, as four resumable sub-stages.

    strategy_cascade -> strategy_critique -> strategy_tactics -> strategy_calendar

All four names are registered from day one, and PIPELINES['strategy'] lists all
four, even though the critique and calendar bodies are thin. That is deliberate
sequencing rather than over-building: `pipeline_runs`/`pipeline_stages` rows are
created from `PIPELINES[pipeline_type]` at `create_run` time, so adding a stage
name later would leave every in-flight run with a stage list that no longer
matches the pipeline. Registering the full shape now means 05-04 widens BODIES
without re-registering anything and without stranding a run.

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

from config import settings
from db.client import log_event
from orchestrator.state_machine import PIPELINES, STAGE_REGISTRY
from strategy import StrategyRow
from strategy.allocator import build_week_calendar
from strategy.cascade import (
    cascade_asset_strategy,
    cascade_tactics,
    plan_from_constraints,
)
from strategy.critique import critique_draft
from strategy.cmo import run_cmo_cascade

__all__ = [
    "PIPELINE_TYPE",
    "STAGE_CALENDAR",
    "STAGE_CASCADE",
    "STAGE_CRITIQUE",
    "STAGE_NAMES",
    "STAGE_TACTICS",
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


def _require_single_channel(conn: Any, asset_id: int) -> ChannelRef:
    """
    The asset's one channel. The tracer is single-channel and says so.

    Refuses on zero AND on more than one. Silently picking the first of several
    would make a multi-channel asset quietly get a strategy for whichever
    channel happened to be inserted first, which is worse than failing: the run
    would look complete. 05-04 fans out across every active channel.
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
    if len(rows) > 1:
        raise StrategyStageInputMissing(
            f"asset {asset_id} has {len(rows)} active channels. This tracer "
            f"cascade is single-channel by design; picking one would give the "
            f"others a strategy nobody wrote. 05-04 fans out."
        )
    return ChannelRef(id=int(rows[0][0]), platform=str(rows[0][1]))


def _latest_strategy(
    conn: Any, *, asset_id: int, level: str
) -> StrategyRow:
    row = conn.execute(
        "SELECT id, asset_id, channel_id, level, version, status, "
        "       constraints_json, hypotheses_json, created_by_agent, "
        "       parent_version_id "
        "  FROM strategies "
        " WHERE asset_id = %s AND level = %s "
        " ORDER BY version DESC, id DESC LIMIT 1",
        (asset_id, level),
    ).fetchone()
    if row is None:
        raise StrategyStageInputMissing(
            f"asset {asset_id} has no {level!r} strategy row. The stage that "
            f"writes it either did not run or did not succeed, and driving "
            f"past that would build on a level that does not exist."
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
    """CMO session, then the two SMM levels. Writes three `strategies` rows."""
    asset_id = _require_asset_id(conn, run_id)
    channel = _require_single_channel(conn, asset_id)

    context = {"run_id": run_id, "stage_id": stage_id}

    # `asyncio.run` rather than a shared loop, matching `run_agent_stage_sync`'s
    # reasoning: one stage is one session is one loop, so there is no long-lived
    # loop for a session to survive in (REQ-031).
    portfolio = asyncio.run(
        run_cmo_cascade(conn, run_id, stage_id, asset_id)
    )
    asset_row, channel_row = cascade_asset_strategy(
        conn,
        portfolio=portfolio,
        asset_id=asset_id,
        channel_id=channel.id,
        channel_platform=channel.platform,
        context=context,
    )
    return {
        "asset_id": asset_id,
        "channel_id": channel.id,
        "portfolio_strategy_id": portfolio.id,
        "asset_strategy_id": asset_row.id,
        "channel_strategy_id": channel_row.id,
    }


def run_critique(run_id: int, stage_id: int, conn: Any) -> dict[str, Any]:
    """
    Five specialists review the portfolio draft, each seeing only its own slice.

    A blocked critique is NOT a stage failure. The drafts are reviewable, the
    tactics and calendar still run, and an operator reads the conflicts out of
    this stage's `output_json`. Dead-lettering here would take a legitimate
    cycle outcome and file it as a bug.

    `enforced` is FALSE at this point in the plan and says so, exactly as the
    tracer's single verdict did: the round has breadth but not yet a
    consequence. Task 3 of this plan adds `activate_strategy` and flips it. A
    field that claimed enforcement before the activation path existed would be
    the "control that quietly does nothing" this key was added to prevent.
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
        "enforced": False,
        **outcome.as_output(),
    }


def run_tactics(run_id: int, stage_id: int, conn: Any) -> dict[str, Any]:
    """One Copywriter tactic against the channel strategy."""
    asset_id = _require_asset_id(conn, run_id)
    channel_strategy = _latest_strategy(conn, asset_id=asset_id, level="channel")
    tactic_id = cascade_tactics(
        conn,
        channel=channel_strategy,
        asset_id=asset_id,
        context={"run_id": run_id, "stage_id": stage_id},
    )
    return {
        "asset_id": asset_id,
        "channel_strategy_id": channel_strategy.id,
        "tactic_id": tactic_id,
    }


def run_calendar(run_id: int, stage_id: int, conn: Any) -> dict[str, Any]:
    """
    Size the week from the channel strategy and write it, attributes included.

    The floor comes from the invariants file and nowhere else. There is no
    parameter for it on this body, because `resume_run` could not pass one and
    because a floor a caller can supply on the production path is not a
    governance number.
    """
    asset_id = _require_asset_id(conn, run_id)
    channel = _require_single_channel(conn, asset_id)
    channel_strategy = _latest_strategy(conn, asset_id=asset_id, level="channel")
    plan = plan_from_constraints(channel_strategy)

    tactic_row = conn.execute(
        "SELECT id FROM tactics WHERE strategy_id = %s ORDER BY id DESC LIMIT 1",
        (channel_strategy.id,),
    ).fetchone()
    if tactic_row is None:
        raise StrategyStageInputMissing(
            f"channel strategy {channel_strategy.id} has no tactic. The "
            f"calendar hangs every content item off one, so building without "
            f"it would produce a week nothing is accountable for."
        )

    floor = resolve_exploration_floor()
    week_start = _next_week_start()

    calendar = build_week_calendar(
        conn,
        asset_id=asset_id,
        channel_id=channel.id,
        tactic_id=int(tactic_row[0]),
        week_start=week_start,
        slots=plan.posts_per_week,
        vocabulary=plan.vocabulary,
        floor=floor,
    )
    log_event(
        conn,
        "strategy.calendar_stage_complete",
        run_id=run_id,
        stage_id=stage_id,
        asset_id=asset_id,
        channel_id=channel.id,
        items=len(calendar.content_item_ids),
        exploration_items=len(calendar.exploration_item_ids),
    )
    return {
        "asset_id": asset_id,
        "channel_id": channel.id,
        "tactic_id": int(tactic_row[0]),
        "slots": calendar.slots,
        "exploration_slots": calendar.exploration_slots,
        "exploration_share": calendar.exploration_share,
        "floor": calendar.floor,
        "design_week_index": calendar.week_index,
        "content_item_ids": list(calendar.content_item_ids),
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
