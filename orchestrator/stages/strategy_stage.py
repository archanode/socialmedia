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
from learning.playbook import playbook_prompt_region
from learning.posteriors import exploit_tilt_shares, make_confidence_bandit
from orchestrator.state_machine import PIPELINES, STAGE_REGISTRY
from strategy import StrategyRow
from strategy.allocator import AUDIENCE_TZ, build_week_calendar
from strategy.cascade import (
    STATUS_ROLLED_BACK,
    ActivationRefused,
    activate_strategy,
    cascade_asset_level,
    cascade_channel_level,
    cascade_tactics,
    plan_from_constraints,
)
from strategy.challenger import ChallengerRefused, designate_challenger
from strategy.critique import critique_draft, unclaimed_constraint_keys
from strategy.directives import growth_directives_for
from strategy.frequency import resolve_effective_frequency
from strategy.cmo import run_cmo_cascade

__all__ = [
    "CALENDAR_TACTIC_ROLE",
    "NOT_REVIEWED_REFUSAL",
    "PIPELINE_TYPE",
    "STAGE_CALENDAR",
    "STAGE_CASCADE",
    "STAGE_CRITIQUE",
    "STAGE_NAMES",
    "STAGE_TACTICS",
    "STRATEGY_DAY_OF_MONTH",
    "STRATEGY_HOUR",
    "STRATEGY_MINUTE",
    "WEEKLY_CALENDAR_DAY_OF_WEEK",
    "WEEKLY_CALENDAR_HOUR",
    "WEEKLY_CALENDAR_MINUTE",
    "active_channels",
    "resolve_exploration_floor",
    "run_calendar",
    "run_cascade",
    "run_critique",
    "run_tactics",
    "run_weekly_calendar_tick",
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


# There is deliberately NO "newest strategy row at this level" reader in this
# module (UF-5). One existed -- `_latest_strategy` -- and every read site that
# used it was reading somebody else's document after an emergency re-run.
#
# It is deleted rather than left private-and-unused, and the difference matters
# here: a helper that answers "the newest row at this level" is exactly what a
# future reader reaches for when they need a strategy and have a run_id in
# hand, and its docstring would not stop them. `_strategy_of_this_run` below is
# the only reader, so the question this module can ask is the only question it
# should be asking.


# The columns every `strategies` read in this module selects. There are
# exactly THREE such reads -- `_strategy_written_by_this_run` (the CR-02
# resume key), `_active_strategy` (the governance read: which strategy is IN
# FORCE at a level), and `_newest_channel_strategy` (the weekly tick's
# bootstrap fallback) -- every one a PLAIN STRING LITERAL selecting the same
# column list, never composed.
#
# That is not a style preference. `tests/test_playbook_writer.py`'s rule D
# refuses to let a module that touches the governed learning tier contain SQL
# the scan cannot read, on the fail-closed argument that "unscannable" has to
# land in the same branch as "violating". This module reaches `learning` for the
# confidence bandit, so it is in that territory now, and an f-string here would
# make one query permanently invisible to the scan that has to certify the rest.
# A fourth `strategies` read added later belongs beside these three, as a
# fourth literal, not as a second query sharing an interpolated constant.


def _strategy_row(row: Any) -> StrategyRow:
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
        run_id=None if row[10] is None else int(row[10]),
    )


def _strategy_written_by_this_run(
    conn: Any, run_id: int, *, level: str, channel_id: int | None = None
) -> StrategyRow | None:
    """
    The row THIS RUN wrote at one level, or `None`. The CR-02 resume key.

    Not `_latest_strategy`, and the distinction is the whole fix. "Newest" is
    not "mine": `trigger_emergency_strategy_rerun` is a supported operation, so
    days after a monthly cascade there are rows at every level that belong to
    somebody else's run. A latest-keyed resume check would let the emergency
    run's cascade stage conclude its work was already done and write nothing --
    a run that reports success having produced no strategy. Keyed on `run_id`
    (migration 010), the question asked is identity, and the answer to it is
    the only one that makes re-entering an interrupted stage safe.

    `IS NOT DISTINCT FROM` on `channel_id` so `None` matches the NULL that
    portfolio and asset rows carry, rather than matching nothing -- the same
    trap `next_version` documents.

    Returns `None` rather than raising, because "this run has not written it
    yet" is the NORMAL case: it is what every first pass through the stage
    sees, at every level.
    """
    row = conn.execute(
        "SELECT id, asset_id, channel_id, level, version, status, "
        "       constraints_json, hypotheses_json, created_by_agent, "
        "       parent_version_id, run_id "
        "  FROM strategies "
        " WHERE run_id = %s AND level = %s "
        "   AND channel_id IS NOT DISTINCT FROM %s "
        " ORDER BY id LIMIT 1",
        (run_id, level, channel_id),
    ).fetchone()
    return None if row is None else _strategy_row(row)


def _active_strategy(
    conn: Any, *, asset_id: int, level: str, channel_id: int | None = None
) -> StrategyRow | None:
    """
    The strategy IN FORCE at one (asset, level, channel), or `None`.

    THE READ THAT MAKES PROMOTION MEAN SOMETHING. Until this existed, the
    tactics and calendar stages read the channel strategy of the current run
    with no status predicate -- so every month's fresh draft governed content
    whether or not anything ever activated it, and the whole promotion
    machinery (`activate_strategy`, `promote_challenger`, the evidence gates)
    was adjudicating a label nothing downstream consumed. The calendar now
    prefers THIS row when one exists, falling back to the run's own draft only
    at bootstrap (nothing active yet), so promoting a challenger to `active`
    actually changes what gets planned -- which is the entire point of
    promoting it.

    NOT the UF-5 defect coming back, and the distinction is the predicate:
    UF-5's `_latest_strategy` answered "the newest row", which after an
    emergency re-run is whoever wrote last. `status = 'active'` answers "the
    row governance put in force", which is exactly one row per level under
    `_swap`/`activate_strategy`'s CAS discipline -- whoever wrote it and
    whenever. `ORDER BY id LIMIT 1` is the belt for the WR-10 gap (no partial
    unique index on one-active-per-level yet), matching `_incumbent`'s shape
    in `strategy/promotion.py`.
    """
    row = conn.execute(
        "SELECT id, asset_id, channel_id, level, version, status, "
        "       constraints_json, hypotheses_json, created_by_agent, "
        "       parent_version_id, run_id "
        "  FROM strategies "
        " WHERE asset_id = %s AND level = %s "
        "   AND channel_id IS NOT DISTINCT FROM %s "
        "   AND status = 'active' "
        " ORDER BY id LIMIT 1",
        (asset_id, level, channel_id),
    ).fetchone()
    return None if row is None else _strategy_row(row)


def _newest_channel_strategy(
    conn: Any, *, asset_id: int, channel_id: int
) -> StrategyRow | None:
    """
    The newest channel-level row that was not RETIRED. The tick's fallback ONLY.

    This is, deliberately and visibly, the "newest" read UF-5 deleted -- so
    the burden of proof is on this docstring. UF-5's defect was a RUN reading
    somebody else's document and stamping it into its own artefacts as its own
    work; the run-scoped readers above are the fix and remain the only readers
    a stage body with a `run_id` may use. The weekly calendar tick has NO run
    identity: it fires between monthly cascades precisely to plan weeks the
    monthly run never reached, and its question is "what governs this channel
    this week?". The answer is the ACTIVE row when one exists
    (`_active_strategy`, tried first), and at bootstrap -- before anything has
    ever been activated -- the only strategy in existence is the newest
    cascade draft, which is exactly the document `run_calendar` itself planned
    from the day it was written. A tick that refused at bootstrap would keep
    the calendar dark for the whole pre-activation era, which is the outage
    this function exists to end.

    `rolled_back` IS EXCLUDED (2026-09-15), for the reason
    `strategy.cascade._incumbent_channel_vocabulary` excludes it: REQ-023's
    retirement means "this must never take effect", and a whole week of posts
    planned from a retired strategy is the most literal way for it to take
    effect. Retiring word-match's contaminated strategies and leaving this
    reader on "any status" would have had the weekly tick plan a week of gin
    rummy posts for a word game days after the strategy saying so was pulled.
    """
    row = conn.execute(
        "SELECT id, asset_id, channel_id, level, version, status, "
        "       constraints_json, hypotheses_json, created_by_agent, "
        "       parent_version_id, run_id "
        "  FROM strategies "
        " WHERE asset_id = %s AND level = 'channel' AND channel_id = %s "
        "   AND status <> %s "
        " ORDER BY id DESC LIMIT 1",
        (asset_id, channel_id, STATUS_ROLLED_BACK),
    ).fetchone()
    return None if row is None else _strategy_row(row)


def _strategy_of_this_run(
    conn: Any, run_id: int, *, level: str, channel_id: int | None = None
) -> StrategyRow:
    """
    The row THIS RUN wrote at one level. Raises when it did not write one.

    The strict sibling of `_strategy_written_by_this_run`, for the READ side.
    That function answers "have I written this yet?", where `None` is the
    normal first-pass answer. This one answers "give me the row I wrote", where
    `None` means the predecessor stage of this run did not produce it and
    driving past it would work on somebody else's document.

    Why the read sites need this and not `_latest_strategy` (UF-5)
    ---------------------------------------------------------------
    CR-02 gave `run_cascade` and `run_tactics` a run-keyed RESUME check, and
    the reason it gave -- "newest is not mine" -- applies just as exactly to
    every READ of a strategy in this module. Three of them kept reading the
    newest row: `run_critique`, `run_tactics` and `run_calendar`, plus
    `_levels_of_this_run`, whose NAME asserts a run scoping it did not have.

    The scenario is supported, not hypothetical.
    `trigger_emergency_strategy_rerun` is a documented operator action, so an
    interrupted monthly run and a later emergency run can both exist for one
    asset. A monthly run resuming at `strategy_critique` days later would read
    the EMERGENCY run's portfolio -- newest, not its own -- critique it,
    activate it, and stamp the outcome into its own stage output under its own
    `strategy_id`. Every artefact would name the monthly run; the document
    reviewed and promoted would belong to the other one.

    Raising rather than falling back to newest: a fallback is how "newest is
    not mine" gets reintroduced by somebody being helpful. A run whose cascade
    stage did not write a level has a broken predecessor, and that is a
    different and louder thing than a missing row.
    """
    row = _strategy_written_by_this_run(
        conn, run_id, level=level, channel_id=channel_id
    )
    if row is None:
        raise StrategyStageInputMissing(
            f"run {run_id} wrote no {level!r} strategy row"
            + (f" for channel {channel_id}" if channel_id is not None else "")
            + ". Its cascade stage either did not run or did not succeed. "
            "Reading the newest row instead would work on a document this run "
            "did not produce -- days after a monthly cascade, that is whatever "
            "the last emergency re-run left behind."
        )
    return row


def _tactic_written_by_this_run(
    conn: Any, run_id: int, *, strategy_id: int, owner_agent: str
) -> int | None:
    """
    The id of the tactic THIS RUN already wrote for one (channel, domain).

    Same key shape and same reason as `_strategy_written_by_this_run`. Keyed on
    the owning domain as well as the strategy because `run_tactics` writes one
    tactic PER SPECIALIST per channel, and a crash can land between two of
    them.
    """
    row = conn.execute(
        "SELECT id FROM tactics "
        " WHERE run_id = %s AND strategy_id = %s AND owner_agent = %s "
        " ORDER BY id LIMIT 1",
        (run_id, strategy_id, owner_agent),
    ).fetchone()
    return None if row is None else int(row[0])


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

    RESUME-BEFORE-CREATE at every level (CR-02)
    ---------------------------------------------
    `resume_run` claims any stage in `CLAIMABLE_STATUSES = ("pending",
    "interrupted")`, so a reboot mid-cascade leaves this stage `running`, the
    reaper marks it `interrupted`, and the next tick calls this body again from
    line one. Without a check, that resume buys a SECOND CMO session, a second
    portfolio row at version 2, a second asset row, channel rows chained to the
    wrong parent, and up to twelve re-paid model calls -- none of which
    `expected_model_calls` can see, because it is a per-EXECUTION formula and
    says nothing about a re-executed stage.

    So every level asks `_strategy_written_by_this_run` first. Keyed on the RUN
    rather than on "latest", for the reason that helper's docstring gives.
    `run_calendar` has had this shape since 05-04; this is the same shape, not
    a second one.

    What it does NOT protect: a crash between the model answering and
    `insert_strategy` committing. That is the FINE granularity the state
    machine's own docstring separates out, and it needs a write-ahead marker,
    not a read-back. The exposure is one call, not twelve, and it is recorded
    here rather than implied.
    """
    asset_id = _require_asset_id(conn, run_id)
    channels = active_channels(conn, asset_id)

    context = {"run_id": run_id, "stage_id": stage_id}
    resumed: list[str] = []

    # THE LOOP CLOSES HERE: the playbook -- posteriors with their intervals,
    # counts and honest status labels -- is rendered ONCE per run and handed
    # to the CMO and to every channel-level SMM call as a delimited data
    # region. Rendered at this tier because `strategy/` imports nothing from
    # `learning/` (the seam rule), and ONCE so every level of one cascade
    # reasons against the same read of the table -- the same
    # one-read-per-run argument the calendar's bandit makes.
    playbook_context = playbook_prompt_region(conn, asset_id=asset_id)

    portfolio = _strategy_written_by_this_run(conn, run_id, level="portfolio")
    if portfolio is None:
        # `asyncio.run` rather than a shared loop, matching
        # `run_agent_stage_sync`'s reasoning: one stage is one session is one
        # loop, so there is no long-lived loop for a session to survive in
        # (REQ-031).
        portfolio = asyncio.run(
            run_cmo_cascade(
                conn,
                run_id,
                stage_id,
                asset_id,
                playbook_context=playbook_context,
            )
        )
    else:
        resumed.append("portfolio")

    asset_row = _strategy_written_by_this_run(conn, run_id, level="asset")
    if asset_row is None:
        asset_row = cascade_asset_level(
            conn,
            portfolio=portfolio,
            asset_id=asset_id,
            run_id=run_id,
            context=context,
        )
    else:
        resumed.append("asset")

    channel_rows: dict[int, int] = {}
    for channel in channels:
        row = _strategy_written_by_this_run(
            conn, run_id, level="channel", channel_id=channel.id
        )
        if row is None:
            row = cascade_channel_level(
                conn,
                asset_row=asset_row,
                asset_id=asset_id,
                channel_id=channel.id,
                channel_platform=channel.platform,
                run_id=run_id,
                context=context,
                playbook_context=playbook_context,
            )
        else:
            resumed.append(f"channel:{channel.id}")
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
        resumed_levels=resumed,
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
        # Empty on a clean first pass. Non-empty means this stage was re-entered
        # and says exactly which levels it declined to pay for a second time.
        "resumed_levels": resumed,
    }


def run_critique(run_id: int, stage_id: int, conn: Any) -> dict[str, Any]:
    """
    Five specialists review the portfolio draft, each seeing only its own slice.

    A blocked critique is NOT a stage failure. The drafts are reviewable, the
    tactics and calendar still run, and an operator reads the conflicts out of
    this stage's `output_json`. Dead-lettering here would take a legitimate
    cycle outcome and file it as a bug.

    `enforced` is now FALSE: the critique is ADVISORY (operator directive,
    2026-09-12). The round still runs and records every critic's conflicts, but
    they no longer BLOCK -- the portfolio draft activates whether or not the
    round approved it, and the conflicts travel in this stage's output as advice
    for a human. The prior unanimous-critic bar blocked every cascade from
    activating any strategy, so the pipeline produced nothing. Activation still
    does NOT touch a strategy already in force -- see `activate_strategy` for
    where REQ-005's boundary falls and why this cascade stops at it.

    What this stage does NOT review, said out loud (CR-03)
    -------------------------------------------------------
    The round is per RUN, not per level: five critics, one document, the
    portfolio draft. The asset and channel rows are NOT restatements of it --
    `_SMM_CHARTER` embeds `_DOMAIN_KEYS_CHARTER`, so the SMM is explicitly
    instructed to emit `copy`, `visual`, `video`, `kpi`, `measurement` and
    `community` objects of its own at each level below. Those constraints reach
    all four tactic specialists wholesale through `cascade_tactics`.

    So activation is restricted to the row that was actually critiqued. See
    `_activate_the_critiqued_draft` for why that direction was chosen over
    running the round per level.
    """
    asset_id = _require_asset_id(conn, run_id)
    portfolio = _strategy_of_this_run(conn, run_id, level="portfolio")
    outcome = critique_draft(
        conn,
        strategy=portfolio,
        asset_id=asset_id,
        context={"run_id": run_id, "stage_id": stage_id},
    )
    return {
        "asset_id": asset_id,
        "strategy_id": portfolio.id,
        "enforced": False,  # advisory critique (2026-09-12): records conflicts, never blocks
        **outcome.as_output(),
        **_report_unclaimed_keys_at_every_level(
            conn, run_id=run_id, stage_id=stage_id, asset_id=asset_id
        ),
        **_activate_the_critiqued_draft(
            conn,
            run_id=run_id,
            stage_id=stage_id,
            asset_id=asset_id,
            portfolio=portfolio,
            approved=outcome.approved,
        ),
        **_designate_channel_challengers(
            conn,
            run_id=run_id,
            stage_id=stage_id,
            asset_id=asset_id,
            approved=outcome.approved,
        ),
    }


#: What `activation_refusals` says about a level no critic ever saw.
#:
#: A machine-readable prefix like `activate_strategy`'s own `.reason` strings,
#: so an operator (and Phase 6) can tell "the round objected" from "the round
#: never covered this" without parsing prose.
NOT_REVIEWED_REFUSAL = (
    "not_reviewed: the critique round reviews the PORTFOLIO draft only. This "
    "level's constraints were written by the SMM and shown to no specialist, "
    "so nothing has approved them and this cascade does not promote them. The "
    "draft stays draft and is reviewable. Making them promotable means running "
    "the critique round per level -- (1 + channels) additional rounds of "
    "len(critic_roles()) bounded calls each. The two full cascades measured in "
    ".planning/phases/05-agent-team-and-strategy-cascade/05-05-SUMMARY.md put "
    "ONE five-critic round at $0.4223 and $0.5537, inside 12-call cascades "
    "totalling $1.3047 and $1.6285 (n=2 runs, one channel). Extrapolating "
    "those to a per-level round is arithmetic on n=2, not a measurement of the "
    "per-level round, which has never been run. Recurring spend of that size "
    "is an operator's decision; 05-REVIEW CR-03 records it as the open option."
)


def _levels_of_this_run(
    conn: Any, *, run_id: int, asset_id: int, portfolio: StrategyRow
) -> list[StrategyRow]:
    """
    Portfolio, asset and every channel row, in cascade order. Missing ones skipped.

    A level the cascade never wrote is not a level to report on: the cascade
    stage would have failed first, and raising here would turn that into a
    second, more confusing failure inside the critique stage.

    OF THIS RUN -- which the name has always asserted and the body did not do
    (UF-5). It was built entirely from `_latest_strategy`, so after an
    emergency re-run it returned the newest row at each level regardless of who
    wrote it. Its two callers use that list to decide which levels are reported
    as unreviewed and which get a `NOT_REVIEWED_REFUSAL` recorded against their
    id, so naming another run's rows in this run's output is the quiet half of
    the same defect.

    `channel_id` still comes from `active_channels`, which is channel
    CONFIGURATION rather than strategy: which channels to look for is a
    property of the asset, and only the row found for each is run-scoped.
    """
    rows: list[StrategyRow] = [portfolio]
    for level, channel_id in [("asset", None)] + [
        ("channel", c.id) for c in active_channels(conn, asset_id)
    ]:
        row = _strategy_written_by_this_run(
            conn, run_id, level=level, channel_id=channel_id
        )
        if row is not None:
            rows.append(row)
    return rows


def _level_key(row: StrategyRow) -> str:
    """A stable, JSON-safe name for one level. `channel` needs its id."""
    return row.level if row.channel_id is None else f"{row.level}:{row.channel_id}"


def _report_unclaimed_keys_at_every_level(
    conn: Any, *, run_id: int, stage_id: int, asset_id: int
) -> dict[str, Any]:
    """
    Run `unclaimed_constraint_keys` over every level, not just the portfolio.

    The second half of CR-03. `critique_draft` computes the unclaimed set on
    the document it reviews, which is the portfolio -- so an SMM that invents
    `ops_override` at the CHANNEL level was reported by nothing, while
    `cascade_tactics` handed that same key to all four specialists. The
    critique's fail-closed slicer was defeated by the level it does not run on.

    This REPORTS; it does not gate. Gating a level's constraints on a scan that
    no critic backs would be inventing a policy here, which is the mistake
    `activate_strategy` refuses to make about `challenger`. What it removes is
    the invisibility: an invented key at any level now appears in this stage's
    `output_json` and in an event, next to the level that wrote it.
    """
    portfolio = _strategy_written_by_this_run(conn, run_id, level="portfolio")
    if portfolio is None:  # pragma: no cover -- caller read it first
        return {"unclaimed_constraint_keys_by_level": {}}

    by_level = {
        _level_key(row): list(unclaimed_constraint_keys(row.constraints))
        for row in _levels_of_this_run(
            conn, run_id=run_id, asset_id=asset_id, portfolio=portfolio
        )
    }
    offenders = {k: v for k, v in by_level.items() if v}
    if offenders:
        log_event(
            conn,
            "strategy.critique_unclaimed_constraints_by_level",
            run_id=run_id,
            stage_id=stage_id,
            asset_id=asset_id,
            by_level=offenders,
        )
    return {"unclaimed_constraint_keys_by_level": by_level}


def _activate_the_critiqued_draft(
    conn: Any,
    *,
    run_id: int,
    stage_id: int,
    asset_id: int,
    portfolio: StrategyRow,
    approved: bool,
) -> dict[str, Any]:
    """
    Promote the ONE draft the round reviewed. Record every other level as unreviewed.

    CR-03, and the direction of the fix is deliberate
    ---------------------------------------------------
    The predecessor was called `_activate_reviewed_drafts` and the name was the
    finding: it promoted the portfolio row AND the asset row AND every channel
    row on the strength of a review that only ever saw the portfolio. Three of
    the four-plus rows it activated were never reviewed, and
    `unclaimed_constraint_keys` never ran on them either -- so an SMM-invented
    `ops_override` at the channel level became a binding `active` constraint,
    broadcast to all four specialists, reported by nothing.

    Two remedies close that gap and they are not equivalent:

      (a) run the critique round PER LEVEL. The honest reading of "five
          specialists review the draft", and it costs `(1 + channels)`
          additional rounds of `len(critic_roles())` bounded calls each. What
          IS measured, in 05-05-SUMMARY.md and nowhere in this file: one
          five-critic round cost $0.4223 and $0.5537 across two runs, inside
          12-call cascades totalling $1.3047 and $1.6285. n=2, one channel.
          Anything said about the per-level round's cost is arithmetic on
          those two numbers, not a measurement -- the per-level round has
          never been run. Recurring spend of that size is an operator's
          decision, not a fix pass's, and it also has to land in
          `expected_model_calls` on the same commit.

      (b) restrict activation to what was reviewed. Costs nothing per run,
          refuses rather than proceeding on the unverified, and is the same
          fail-closed direction this codebase takes everywhere else --
          `slice_constraints_for` hands over LESS rather than more,
          `plan_from_constraints` refuses rather than inventing a vocabulary,
          `activate_strategy` refuses rather than writing `challenger`.

    (b) is what this does. (a) remains available and is recorded in
    `NOT_REVIEWED_REFUSAL` with its measured cost, so choosing it later is a
    decision somebody makes rather than a gap somebody finds.

    Nothing downstream REQUIRES an asset or channel row to be `active` -- the
    calendar falls back to the run's own draft at bootstrap -- but the status
    is no longer a label nothing reads: `run_calendar` and the weekly tick
    PREFER the active channel strategy when one exists (`_active_strategy`),
    which is what makes a later promotion change what actually gets planned.
    So the narrowing changes what the row claims AND, once promotion has ever
    activated a channel strategy, which document sizes the weeks.

    The EVIDENCE is the portfolio row's own `evidence_refs` -- the
    `research_findings` ids the CMO cited, written by `run_cmo_cascade`. It is
    no longer propagated anywhere, because nothing below is promoted.
    """
    others = [
        row
        for row in _levels_of_this_run(
            conn, run_id=run_id, asset_id=asset_id, portfolio=portfolio
        )
        if row.id != portfolio.id
    ]
    unreviewed = {str(row.id): _level_key(row) for row in others}

    # CRITIQUE IS ADVISORY (operator directive, 2026-09-12). The critics still
    # run and their conflicts are recorded as advice (this stage's output_json
    # carries `outcome.as_output()`), but they no longer BLOCK: the portfolio
    # draft activates whether or not the round approved it. The prior
    # unanimous-critic bar blocked every cascade from activating any strategy,
    # so the pipeline produced nothing -- the advice now travels with the record
    # for a human to act on, rather than gating the machine. `approved` is kept
    # only to log, for the audit trail, that activation proceeded over dissent.
    if not approved:
        log_event(
            conn,
            "strategy.activated_over_critique_advice",
            run_id=run_id,
            stage_id=stage_id,
            asset_id=asset_id,
            strategy_id=portfolio.id,
            note="critics dissented; activation proceeds (critique is advisory)",
        )

    activated: dict[str, str] = {}
    refusals = {str(row.id): NOT_REVIEWED_REFUSAL for row in others}
    try:
        activated[str(portfolio.id)] = activate_strategy(
            conn,
            strategy_id=portfolio.id,
            evidence_refs=_evidence_refs(conn, portfolio.id),
        )
    except ActivationRefused as exc:
        refusals[str(portfolio.id)] = f"{exc.reason}: {exc}"

    if others:
        log_event(
            conn,
            "strategy.levels_not_promoted_unreviewed",
            run_id=run_id,
            stage_id=stage_id,
            asset_id=asset_id,
            levels=sorted(unreviewed.values()),
            reviewed_level="portfolio",
        )
    return {
        "activated": activated,
        "activation_refusals": refusals,
        "unreviewed_levels": unreviewed,
    }


def _designate_channel_challengers(
    conn: Any,
    *,
    run_id: int,
    stage_id: int,
    asset_id: int,
    approved: bool,
) -> dict[str, Any]:
    """
    Offer THIS RUN's channel drafts to the challenger door. Record everything.

    THE MISSING ACTUATOR, wired. `strategy/promotion.py` judges challengers
    monthly and nothing in production ever created one -- every cascade's
    channel draft stayed `draft` forever, so the promotion stage walked an
    empty set for as long as the system could have run. Each channel draft
    this run produced is now offered to `strategy.challenger.
    designate_challenger`, which designates it exactly when there is an ACTIVE
    incumbent to challenge, a valid content-attribute predicate that differs
    from the incumbent's, cited research to carry, and room under the standing
    bound -- and refuses by name otherwise. At bootstrap (no incumbent) every
    draft is refused with `no_incumbent`, which is correct: the first strategy
    at a level is `activate_strategy`'s door.

    ONLY WHEN THE ROUND APPROVED. A blocked critique means this month's
    cascade is under a specialist's objection; the channel drafts are
    narrowings of the very document that was blocked, and entering one into
    governance while its parent is refused would put the objected-to month
    into the promotion pipeline through a side door. They stay draft,
    reviewable, exactly like everything else in a blocked month.

    Refusals here are OUTCOMES, not failures -- `ActivationRefused`'s
    handling, applied to the sibling door. Pre-existing drafts from earlier
    runs are never touched: this walks `_strategy_written_by_this_run` only,
    so every older draft keeps whatever disposition its own run recorded.
    """
    # CRITIQUE IS ADVISORY (operator directive, 2026-09-12): a dissenting round
    # no longer blocks challenger designation either. `designate_challenger`'s
    # own rules still gate it -- at bootstrap there is no incumbent so every
    # draft is refused `no_incumbent`, which is correct -- but a critic's
    # objection is advice, not a door lock.
    designated: dict[str, str] = {}
    refusals: dict[str, str] = {}
    for channel in active_channels(conn, asset_id):
        row = _strategy_written_by_this_run(
            conn, run_id, level="channel", channel_id=channel.id
        )
        if row is None:
            continue
        try:
            designated[str(row.id)] = designate_challenger(
                conn, strategy_id=row.id
            )
        except ChallengerRefused as exc:
            refusals[str(row.id)] = f"{exc.reason}: {exc}"

    if designated:
        log_event(
            conn,
            "strategy.challengers_designated",
            run_id=run_id,
            stage_id=stage_id,
            asset_id=asset_id,
            designated={int(k): v for k, v in designated.items()},
        )
    return {"challengers": designated, "challenger_refusals": refusals}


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

    Resumable per (channel, domain), the same shape `run_cascade` now has and
    for the same reason (CR-02): re-entering this body after an interrupt used
    to write `channels x len(tactic_roles())` tactics a second time and pay for
    every one of them. The key is `(run_id, strategy_id, owner_agent)`, which
    is exactly the tuple this loop iterates over.
    """
    asset_id = _require_asset_id(conn, run_id)
    channels = active_channels(conn, asset_id)
    context = {"run_id": run_id, "stage_id": stage_id}

    per_channel: dict[str, dict[str, int]] = {}
    resumed: list[str] = []
    for channel in channels:
        channel_strategy = _strategy_of_this_run(
            conn, run_id, level="channel", channel_id=channel.id
        )
        written: dict[str, int] = {}
        for role in tactic_roles():
            existing = _tactic_written_by_this_run(
                conn, run_id, strategy_id=channel_strategy.id, owner_agent=role
            )
            if existing is not None:
                written[role] = existing
                resumed.append(f"{channel.id}:{role}")
                continue
            written[role] = cascade_tactics(
                conn,
                channel=channel_strategy,
                asset_id=asset_id,
                agent_role=role,
                run_id=run_id,
                context=context,
            )
        per_channel[str(channel.id)] = written

    return {
        "asset_id": asset_id,
        "domains": list(tactic_roles()),
        "tactic_ids_by_channel": per_channel,
        "resumed_tactics": resumed,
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


#: The event `build_week_calendar` writes at the end of a week's transaction.
#: It is the ONLY record of how many slots that week was DESIGNED for, which is
#: what `_recorded_slot_count` reads and `_week_already_planned` compares
#: against. Named here rather than spelled inline so the reader and the writer
#: have one string between them.
CALENDAR_BUILT_EVENT = "strategy.calendar_built"

#: Written per channel when the confidence bandit could not RANK that week.
#:
#: "Could not rank" is deliberately about DISCRIMINATION, not about whether
#: the callable answered: a week where every combination scored the same is
#: design order, whatever the callable was called. Today every week declines,
#: because `posteriors` is empty. The event exists so the day that changes is
#: visible in `events` rather than inferred from a calendar that looked the
#: same either way (T-06-13).
CALENDAR_BANDIT_DECLINED_EVENT = "strategy.calendar_bandit_declined"


def _recorded_slot_count(
    conn: Any, *, channel_id: int, week_start: dt.datetime
) -> int | None:
    """
    How many slots this channel-week was DESIGNED for, or `None` if unrecorded.

    Read from the `strategy.calendar_built` event `build_week_calendar` writes
    inside the same transaction as the week's rows, so the figure and the rows
    it describes are committed together or not at all. That co-commitment is
    the whole reason this is a usable record rather than a log line: there is
    no state in which the items exist and the count that sized them does not.

    `None` means no such event, which is a real and DIFFERENT fact from "the
    count disagrees" -- see `_week_already_planned`, which refuses on it.
    """
    row = conn.execute(
        "SELECT (detail->>'slots')::int FROM events "
        " WHERE category = %s "
        "   AND (detail->>'channel_id')::bigint = %s "
        "   AND detail->>'week_start' = %s "
        " ORDER BY id DESC LIMIT 1",
        (CALENDAR_BUILT_EVENT, channel_id, week_start.isoformat()),
    ).fetchone()
    return None if row is None or row[0] is None else int(row[0])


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

    A TORN week is refused rather than topped up. Adding the missing slots would
    paper over whatever did produce it, and a half-designed week is worse than
    no week for REQ-021's reason: the missing half is indistinguishable from a
    week that was simply smaller.

    ITEMS OF A RETIRED STRATEGY DO NOT OCCUPY THE WEEK (2026-09-15), and this
    is the third place REQ-023's `rolled_back` had to be honoured before the
    retirement meant anything. Word-match's contaminated strategies were
    retired and the cascade re-run clean -- and the calendar stage then
    reported `weeks_reused: 2, weeks_written: 0`, because six items built from
    the RETIRED strategies still filled the week. The corrected strategies got
    no calendar at all: a channel with nothing to publish, produced by the
    guard that exists to stop a channel publishing twice.

    This does NOT weaken the guard. What it protects against is planning a
    second week ON TOP of a live one and doubling the volume somebody sized.
    Items whose strategy a human explicitly retired are not live by definition,
    and none of them can ever publish -- `activate_strategy` refuses a
    retired row, so nothing downstream of them will run again. An ordinary
    failed or cancelled item still counts, because its strategy still stands;
    the discriminator is the deliberate human act of retirement, not the item's
    own fate.

    A REGENERATION FILLS ITS PARENT'S SLOT, IT DOES NOT ADD ONE (2026-10-23).
    `ops.regenerate.regenerate_item` clones a terminal item into the same slot
    and records the pair in `content_regenerations`; the parent still counts
    (its fate does not matter, above), so counting the child too made every
    regenerated week look padded. Measured: the operator remade two GRS videos
    for the week of 2026-10-26 and the next emergency re-run refused the week
    as "16 planned items ... designed with 14". A clone is the same designed
    slot, so it is not counted; a row added any other way still is.

    What "torn" is measured against, and why it is not `slots` (WR-01)
    -------------------------------------------------------------------
    The first version of this refused on `0 < count < slots`, and that argument
    holds `slots` constant. It is not: `slots` is `plan.posts_per_week`, read
    off the strategy the CURRENT run's SMM call just produced. An operator
    firing `trigger_emergency_strategy_rerun` mid-week gets a fresh SMM answer,
    and if it says 14 where the monthly cascade said 10, `0 < 10 < 14` raised
    `StrategyStageInputMissing` -- the whole emergency re-run dead-lettered at
    4am with a message accusing "something else" of writing rows this system
    wrote itself. The reverse was worse and silent: a new `posts_per_week` of 6
    made `0 < 10 < 6` False, so a ten-item week was reported `reused` with
    `"slots": 6` sitting next to `"items": 10`.

    So the comparison is against what was PLANNED, not against what is now
    wanted, and the three outcomes are kept apart:

      * `planned is None` with items present -- nobody recorded designing this
        week and yet it has rows. That is the "something else wrote these" case
        the original message described, and it is now the only case that
        message is used for.
      * `planned != count` -- the design is on record and the rows do not match
        it. A genuinely torn week. Refused.
      * `planned == count` -- the week is intact. Reused, even when the current
        strategy wants a different size; a changed `posts_per_week` is a
        strategy decision for the NEXT week to act on, not a reason to fail
        this one or to quietly re-label its size.
    """
    # The week in the AUDIENCE's days, the frame `slot_planned_for` writes in:
    # day N at a local hour. Measured 2026-10-23: US DST ends Sunday Nov 1, so
    # a Sunday 19:00 ET slot is 00:00 UTC MONDAY -- outside a UTC window, so
    # every rerun of that week counted one short and refused it as torn (and
    # a 21:00 'night' slot spills every Sunday of the year).
    local_start = dt.datetime.combine(
        week_start.astimezone(dt.timezone.utc).date(), dt.time(), AUDIENCE_TZ
    )
    window = (
        local_start,
        dt.datetime.combine(local_start.date() + dt.timedelta(days=7), dt.time(), AUDIENCE_TZ),
    )
    count = int(
        conn.execute(
            "SELECT count(*) FROM content_items ci "
            "  JOIN tactics t ON t.id = ci.tactic_id "
            "  JOIN strategies s ON s.id = t.strategy_id "
            " WHERE s.channel_id = %s "
            "   AND s.status <> %s "
            "   AND ci.planned_for >= %s AND ci.planned_for < %s"
            "   AND NOT EXISTS (SELECT 1 FROM content_regenerations r "
            "                    WHERE r.child_item_id = ci.id)",
            (
                channel_id,
                STATUS_ROLLED_BACK,
                *window,
            ),
        ).fetchone()[0]
    )
    if count == 0:
        return 0

    planned = _recorded_slot_count(conn, channel_id=channel_id, week_start=week_start)
    if planned is None:
        raise StrategyStageInputMissing(
            f"channel {channel_id} already has {count} planned items for the "
            f"week of {week_start.date()}, and no "
            f"{CALENDAR_BUILT_EVENT!r} event records this system designing "
            f"that week. `build_week_calendar` writes the week and that event "
            f"in one transaction, so items without it did not come from here "
            f"-- something else wrote them. Refusing to build on top: the "
            f"result would be a week whose design nobody chose."
        )
    if count != planned:
        raise StrategyStageInputMissing(
            f"channel {channel_id} has {count} planned items for the week of "
            f"{week_start.date()}, but the week was designed with {planned}. "
            f"`build_week_calendar` writes a week in one transaction, so a "
            f"partial or padded week cannot come from a crash -- items have "
            f"been added or removed since. Refusing to top them up: the result "
            f"would be a week whose design nobody chose."
        )
    return count


#: How a blueprint's format words map onto the platform catalogue's names.
#:
#: The operator's `weekly_blueprint` says `reel` / `image` / `video`; the
#: format ATTRIBUTE values the SMM declares come from
#: `agents.hypotheses.PLATFORM_FORMATS` (`reel`, `single_image`,
#: `native_video`, ...). This mapping is the bridge, and an unmapped or
#: unmatched word degrades to design order -- a PRIOR that cannot bind, per
#: `strategy.allocator._permute_exploits_toward_format_priors`'s contract.
_BLUEPRINT_FORMAT_NAMES: dict[str, str] = {
    "reel": "reel",
    "image": "single_image",
    "video": "native_video",
}


def _blueprint_format_priors(
    directives: dict[str, Any] | None, *, slots: int
) -> list[str] | None:
    """
    Per-slot preferred formats from the operator's weekly blueprint, or None.

    The blueprint is an ORDERED list (the operator wrote it by weekday, and
    the allocator spreads slots across the week in order), so slot i prefers
    entry i's format, cycling if the week is longer than the blueprint. The
    DAY half of the blueprint's shape is honoured by this ordering
    approximation and no further: the allocator's slot times are a mechanical
    even spread, and bending them per-platform would put an operator PDF in
    charge of a scheduling mechanism REQ-021's time_block attribute is
    supposed to measure. These are PRIORS for exploit slots -- exploration
    slots keep exploring, and the REQ-012 band arithmetic is untouched
    (5/week at floor 0.15 -> ceil(0.75) = 1 slot = 20%, inside the band).
    """
    if not directives:
        return None
    blueprint = directives.get("weekly_blueprint")
    if not isinstance(blueprint, list) or not blueprint:
        return None
    formats: list[str] = []
    for entry in blueprint:
        word = str((entry or {}).get("format", "")) if isinstance(entry, dict) else ""
        formats.append(_BLUEPRINT_FORMAT_NAMES.get(word, word))
    return [formats[i % len(formats)] for i in range(slots)]


CALENDAR_TILT_EVENT = "strategy.calendar_tilt"


def _exploit_tilt_for(
    conn: Any, *, asset_id: int, vocabulary: Any
) -> tuple[dict[str, dict[str, float]] | None, dict[str, Any]]:
    """
    Target exploit-slot shares for one channel's week, and the record of why.

    Operator 2026-11-22: tilt the weekly mix toward what's working. Off, or a
    malformed block, or a read failure -> None and the balanced week; the
    reason is recorded either way, so a tilt that never fires is visible.
    """
    try:
        policy = settings.get_exploit_tilt()
    except settings.ExploitTiltInvalid as exc:
        return None, {"outcome": "invalid", "reason": str(exc)}
    if policy is None:
        return None, {"outcome": "disabled"}
    try:
        from learning.genres import genres_by_asset_id

        levels = {c: tuple(getattr(vocabulary, c)) for c in policy.columns}
        shares = exploit_tilt_shares(
            conn,
            asset_id=asset_id,
            levels_by_column=levels,
            genres=genres_by_asset_id(conn),
            strength=policy.strength,
            max_level_share=policy.max_level_share,
            min_share_of_even=policy.min_share_of_even,
        )
    except Exception as exc:  # noqa: BLE001 -- a week is worth more than a tilt
        return None, {"outcome": "read_failed", "reason": f"{type(exc).__name__}: {exc}"}
    targets = {
        column: {lv.level: lv.share for lv in rows}
        for column, rows in shares.items()
        if any(lv.p_best is not None for lv in rows)
    }
    record = {
        "outcome": "tilted" if targets else "no_level_cleared_evidence",
        "columns": {
            column: [
                {"level": lv.level, "n_obs": lv.n_obs, "mean": lv.mean,
                 "ci": [lv.ci_low, lv.ci_high], "threshold_met": lv.threshold_met,
                 "p_best": lv.p_best, "share": lv.share}
                for lv in rows
            ]
            for column, rows in shares.items()
        },
        "policy": {"strength": policy.strength, "max_level_share": policy.max_level_share,
                   "min_share_of_even": policy.min_share_of_even},
    }
    return (targets or None), record


def _plan_channel_week(
    conn: Any,
    *,
    asset_id: int,
    channel: ChannelRef,
    channel_strategy: StrategyRow,
    week_start: dt.datetime,
    floor: float,
    bandit: Any,
    run_id: int | None = None,
    stage_id: int | None = None,
) -> tuple[dict[str, Any], bool]:
    """
    Plan (or reuse) ONE channel's week. Returns (record, was_written).

    THE ONE PLANNING BODY, extracted from `run_calendar` so the weekly tick
    reuses the machinery instead of duplicating it -- every rule below fires
    identically on both paths, which is the only way "the tick plans exactly
    what the monthly stage would have" stays true by construction rather than
    by two loops agreeing:

      * the frequency-override seam (D-64/D-63.2), resolved once per channel;
      * `_week_already_planned`'s idempotency and torn-week refusals (WR-01);
      * REQ-012's quota, fixed inside `build_week_calendar` before anything
        consults confidence;
      * the bandit-declined event (T-06-13's visibility);
      * operator blueprint priors for EXPLOIT slots (a permutation of the
        week's own multiset -- see `strategy.allocator`).

    `run_id`/`stage_id` are None on the tick path -- it has no run identity --
    and travel into every event either way, so the trail says which path
    planned a week.
    """
    plan = plan_from_constraints(channel_strategy)

    # THE OVERRIDE SEAM (Plan 09-06, criterion 5). Resolved ONCE per
    # channel, here, immediately after the strategy's own answer and before
    # anything reads a weekly volume -- so there is exactly one resolution
    # path rather than two sources of truth that can silently disagree.
    #
    # D-63.2: the strategy's OWN number is never overwritten. Both travel in
    # the record below, because an operator looking at a week sized 3 needs to
    # know whether the strategy asked for 3 or asked for 7 and was overridden.
    override = resolve_effective_frequency(conn, channel_id=channel.id)
    effective_posts_per_week = (
        override.posts_per_week if override else plan.posts_per_week
    )
    if override is not None:
        log_event(
            conn,
            "strategy.frequency_override_applied",
            run_id=run_id,
            stage_id=stage_id,
            asset_id=asset_id,
            channel_id=channel.id,
            override_id=override.id,
            cascade_posts_per_week=plan.posts_per_week,
            effective_posts_per_week=effective_posts_per_week,
            author=override.author,
            reason=override.reason,
        )

    tactic_id = _calendar_tactic_id(conn, channel_strategy.id)

    existing = _week_already_planned(
        conn,
        channel_id=channel.id,
        week_start=week_start,
        slots=effective_posts_per_week,
    )
    if existing:
        # `slots` is what the week was DESIGNED with; `posts_per_week` is
        # what the governing strategy now asks for. They are the same number
        # on an ordinary resume and different after an emergency re-run
        # whose SMM answered differently, and reporting one figure under
        # both names is how "items: 10, slots: 6" got written (WR-01).
        designed = _recorded_slot_count(
            conn, channel_id=channel.id, week_start=week_start
        )
        record = {
            "tactic_id": tactic_id,
            "slots": designed,
            "items": existing,
            "reused": True,
            "posts_per_week_now": effective_posts_per_week,
            "posts_per_week_changed": designed != effective_posts_per_week,
            "cascade_posts_per_week": plan.posts_per_week,
            "override_id": None if override is None else override.id,
            "strategy_id": channel_strategy.id,
            "strategy_status": channel_strategy.status,
        }
        log_event(
            conn,
            "strategy.calendar_week_already_planned",
            run_id=run_id,
            stage_id=stage_id,
            asset_id=asset_id,
            channel_id=channel.id,
            tactic_id=tactic_id,
            items=existing,
            designed_slots=designed,
            posts_per_week_now=effective_posts_per_week,
            week_start=week_start.isoformat(),
        )
        if designed != effective_posts_per_week:
            # Its own event, because it is its own operator-visible fact:
            # the week on disk is intact and is NOT the size the strategy
            # in force now describes. Nothing is rebuilt -- REQ-021's
            # attribute design belongs to the week it was drawn for.
            log_event(
                conn,
                "strategy.calendar_week_size_changed",
                run_id=run_id,
                stage_id=stage_id,
                asset_id=asset_id,
                channel_id=channel.id,
                designed_slots=designed,
                posts_per_week_now=effective_posts_per_week,
                week_start=week_start.isoformat(),
            )
        return record, False

    priors = _blueprint_format_priors(
        growth_directives_for(conn, asset_id=asset_id, platform=channel.platform),
        slots=effective_posts_per_week,
    )

    tilt, tilt_record = _exploit_tilt_for(
        conn, asset_id=asset_id, vocabulary=plan.vocabulary
    )
    bandit.start_week()
    calendar = build_week_calendar(
        conn,
        asset_id=asset_id,
        channel_id=channel.id,
        tactic_id=tactic_id,
        week_start=week_start,
        slots=effective_posts_per_week,
        vocabulary=plan.vocabulary,
        floor=floor,
        bandit=bandit,
        exploit_format_priors=priors,
        exploit_tilt=tilt,
    )
    log_event(
        conn,
        CALENDAR_TILT_EVENT,
        run_id=run_id,
        stage_id=stage_id,
        asset_id=asset_id,
        channel_id=channel.id,
        week_start=week_start.isoformat(),
        **tilt_record,
    )
    # What the bandit ACTUALLY did, per channel. The allocator degrades to
    # design order in silence when a bandit declines (IN-05, Phase 5's
    # recorded decision, and correct there -- a week is worth more than a
    # ranking). The silence is the problem: a bandit that contributed nothing
    # every week for a month looks exactly like one that worked. Compensated
    # HERE, at the caller tier, without touching the seam.
    bandit_record = bandit.as_output()
    record = {
        "tactic_id": tactic_id,
        "slots": calendar.slots,
        "exploration_slots": calendar.exploration_slots,
        "exploration_share": calendar.exploration_share,
        "floor": calendar.floor,
        "design_week_index": calendar.week_index,
        "content_item_ids": list(calendar.content_item_ids),
        "reused": False,
        "bandit": bandit_record,
        "cascade_posts_per_week": plan.posts_per_week,
        "override_id": None if override is None else override.id,
        "strategy_id": channel_strategy.id,
        "strategy_status": channel_strategy.status,
        "blueprint_priors_applied": priors is not None,
        "exploit_tilt": tilt_record.get("outcome"),
    }
    if bandit_record["outcome"] != "ranked":
        # Its own event: this week's exploration placement is design order,
        # and the learning loop had nothing to say about it (T-06-13).
        log_event(
            conn,
            CALENDAR_BANDIT_DECLINED_EVENT,
            run_id=run_id,
            stage_id=stage_id,
            asset_id=asset_id,
            channel_id=channel.id,
            week_start=week_start.isoformat(),
            **bandit_record,
        )
    return record, True


def run_calendar(run_id: int, stage_id: int, conn: Any) -> dict[str, Any]:
    """
    One week per active channel, sized by the strategy IN FORCE.

    The floor comes from the invariants file and nowhere else. There is no
    parameter for it on this body, because `resume_run` could not pass one and
    because a floor a caller can supply on the production path is not a
    governance number. It is resolved ONCE, before the loop, so a run cannot
    build channel A's week under one floor and channel B's under another.

    Resumable per channel: a week that already exists is reused, not rebuilt.

    WHICH STRATEGY SIZES THE WEEK -- the fix that makes promotion real. This
    body used to read the current run's channel draft unconditionally, so
    every month's fresh, unactivated draft governed content and the entire
    activate/promote machinery gated a label nothing consumed. Now the ACTIVE
    channel strategy governs when one exists (`_active_strategy`), and the
    run's own draft is the BOOTSTRAP fallback -- before anything was ever
    activated, the newest draft is the only strategy there is, which is what
    this stage always planned from. The per-channel record carries
    `strategy_id` and `strategy_status` so an operator can see which document
    sized each week.

    The bandit is Phase 6's confidence signal (`learning.posteriors`), on
    THIS BRAND's beliefs (`scope='asset'`, its own posts' n_obs -- never the
    portfolio's, which is how gin rummy's evidence used to rank a chess
    calendar). A brand with no posts yet scores every combination 0, so its
    weeks read `declined`: design order, said out loud. Built
    ONCE per run for the same reason the floor is resolved once: two channels
    planned seconds apart must be ranked against the same read of `posteriors`,
    not against whatever the table said between them. It is built AFTER the
    floor, and that order is load-bearing -- `resolve_exploration_floor()` stays
    the first thing this function does so the stage cannot begin at all while
    the invariant is null, and `tests/test_strategy_cycle.py` asserts it by AST.

    What the bandit may do is bounded by `strategy/allocator.py`, not by
    politeness: `build_week_calendar` fixes the exploration COUNT before
    `assign_attribute_combinations` is called, and the callable is only ever
    evaluated inside that function. It permutes WHICH combinations explore. It
    cannot reach the floor, the count, or the slot indices (REQ-012).
    """
    asset_id = _require_asset_id(conn, run_id)
    channels = active_channels(conn, asset_id)
    floor = resolve_exploration_floor()
    week_start = _next_week_start()
    bandit = make_confidence_bandit(conn, scope="asset", asset_id=asset_id)

    per_channel: dict[str, dict[str, Any]] = {}
    written = 0
    reused = 0

    for channel in channels:
        # ACTIVE first; the run's own draft only at bootstrap. The draft read
        # still goes through `_strategy_of_this_run`, which RAISES when this
        # run's cascade wrote nothing -- a run with a broken predecessor must
        # not fall back to planning from history (UF-5's rule stands).
        channel_strategy = _active_strategy(
            conn, asset_id=asset_id, level="channel", channel_id=channel.id
        )
        if channel_strategy is None:
            channel_strategy = _strategy_of_this_run(
                conn, run_id, level="channel", channel_id=channel.id
            )
        record, was_written = _plan_channel_week(
            conn,
            asset_id=asset_id,
            channel=channel,
            channel_strategy=channel_strategy,
            week_start=week_start,
            floor=floor,
            bandit=bandit,
            run_id=run_id,
            stage_id=stage_id,
        )
        per_channel[str(channel.id)] = record
        if was_written:
            written += 1
        else:
            reused += 1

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


#: The WEEKLY calendar cadence, living beside the tick for the same reason the
#: monthly numbers live beside the stage (`research_stage.py`'s rule: two
#: copies of a schedule disagree eventually, and the wrong one is always the
#: one nobody reads).
#:
#: Thursday, because the tick plans the COMING week (next Monday): far enough
#: ahead that generation and the approval flow have the weekend's runway, and
#: after the monthly cascade day (the 1st) has settled whenever the two
#: coincide. 04:45 for `STRATEGY_HOUR`'s reason -- clear of the 03:30 backup
#: window.
WEEKLY_CALENDAR_DAY_OF_WEEK = "thu"
WEEKLY_CALENDAR_HOUR = 4
WEEKLY_CALENDAR_MINUTE = 45


# TODO(main-session wiring, named precisely): the scheduler registration for
# this tick lives OUTSIDE this agent's file ownership and must be added as:
#   * `orchestrator/main.py`: a `trigger_weekly_calendar_tick(notifier=None)`
#     entry point that opens a connection and calls
#     `orchestrator.stages.strategy_stage.run_weekly_calendar_tick(conn)`,
#     following `trigger_strategy_pipeline`'s error-handling shape;
#   * `orchestrator/scheduler.py::register_jobs`: gated on
#     `settings.strategy_trigger_enabled()` (the tick executes the strategy in
#     force, so it rides the same operator switch as the cascade -- no new
#     invariants key), registering
#         scheduler.add_job(
#             trigger_weekly_calendar_tick,
#             trigger="cron",
#             day_of_week=WEEKLY_CALENDAR_DAY_OF_WEEK,
#             hour=WEEKLY_CALENDAR_HOUR,
#             minute=WEEKLY_CALENDAR_MINUTE,
#             id="trigger:weekly_calendar",
#             replace_existing=True,
#             misfire_grace_time=CRON_MISFIRE_GRACE_SECONDS,
#             kwargs={"notifier": notifier},
#         )
#     with the three constants imported from this module, never restated.
def run_weekly_calendar_tick(
    conn: Any, *, now: dt.datetime | None = None
) -> dict[str, Any]:
    """
    Plan the COMING week for every active channel, from the strategy in force.

    THE THROUGHPUT FIX. The strategy pipeline fires MONTHLY and `run_calendar`
    plans exactly ONE week (next Monday), so weeks two through four of every
    month had no `content_items` at all: the calendar went dark ~75% of the
    time, which quartered both output and the observation rate REQ-005's
    evidence thresholds need -- a learning loop starved by its own scheduler.
    This tick runs WEEKLY (registration: see the TODO above) and plans next
    Monday's week from the GOVERNING channel strategy: the ACTIVE one when
    promotion has put one in force, else the newest cascade draft (bootstrap
    -- `_newest_channel_strategy`'s docstring carries the UF-5 argument).

    EVERYTHING IS `_plan_channel_week`'s machinery, shared with the monthly
    stage: the same idempotency (`_week_already_planned` -- a week the monthly
    run already planned is REUSED, never doubled, and re-running the tick in
    the same week is a no-op), the same frequency-override seam, the same
    REQ-012 quota fixed before any confidence is consulted, the same operator
    blueprint priors. The floor is resolved ONCE, first, so the tick cannot
    start while `exploration_floor` is null -- identical to the stage body.

    PER-CHANNEL FAILURES ARE RECORDED, NOT FATAL, unlike the monthly stage --
    and the asymmetry is deliberate: the monthly body runs inside a pipeline
    whose dead-letter path an operator watches, while this tick covers many
    assets in one pass, and one channel's malformed vocabulary must not keep
    every other channel dark for a week. Each skip lands in the output and in
    a `strategy.weekly_calendar_channel_skipped` event, by name.

    `now` exists for tests to pin the week; production passes nothing.
    """
    floor = resolve_exploration_floor()
    week_start = _next_week_start(now)

    output: dict[str, Any] = {
        "week_start": week_start.isoformat(),
        "floor": floor,
        "weeks_written": 0,
        "weeks_reused": 0,
        "by_channel": {},
        "skipped_channels": [],
    }

    assets = conn.execute(
        "SELECT id FROM assets WHERE status = 'active' ORDER BY id"
    ).fetchall()
    for (asset_id,) in assets:
        asset_id = int(asset_id)
        try:
            channels = active_channels(conn, asset_id)
        except StrategyStageInputMissing:
            # An asset with no active channel has no calendar to plan; not a
            # skip worth an event -- it is the ordinary state of a
            # part-configured asset.
            continue
        # ONE bandit per brand per tick: each brand's weeks rank on its own
        # beliefs, and every channel of that brand against the same read.
        bandit = make_confidence_bandit(conn, scope="asset", asset_id=asset_id)
        for channel in channels:
            channel_strategy = _active_strategy(
                conn, asset_id=asset_id, level="channel", channel_id=channel.id
            )
            if channel_strategy is None:
                channel_strategy = _newest_channel_strategy(
                    conn, asset_id=asset_id, channel_id=channel.id
                )
            if channel_strategy is None:
                output["skipped_channels"].append(
                    {
                        "asset_id": asset_id,
                        "channel_id": channel.id,
                        "reason": "no_channel_strategy",
                    }
                )
                continue
            try:
                record, was_written = _plan_channel_week(
                    conn,
                    asset_id=asset_id,
                    channel=channel,
                    channel_strategy=channel_strategy,
                    week_start=week_start,
                    floor=floor,
                    bandit=bandit,
                )
            except Exception as exc:  # noqa: BLE001 -- recorded, per docstring
                output["skipped_channels"].append(
                    {
                        "asset_id": asset_id,
                        "channel_id": channel.id,
                        "reason": type(exc).__name__,
                        "detail": str(exc),
                    }
                )
                log_event(
                    conn,
                    "strategy.weekly_calendar_channel_skipped",
                    asset_id=asset_id,
                    channel_id=channel.id,
                    week_start=week_start.isoformat(),
                    reason=type(exc).__name__,
                    detail=str(exc)[:500],
                )
                continue
            output["by_channel"][str(channel.id)] = {
                "asset_id": asset_id,
                **record,
            }
            if was_written:
                output["weeks_written"] += 1
            else:
                output["weeks_reused"] += 1

    # Operator cross-promotion slots (2026-10-21), outside the calendar on
    # purpose -- `strategy.cross_promo` says why. A failure here is recorded
    # and never costs any asset its planned week.
    try:
        from strategy import cross_promo

        with conn.transaction():  # a savepoint: a DB error here leaves `conn` usable
            output["cross_promos"] = [
                r.get("content_item_id") for r in cross_promo.plan_week(conn, week_start, now=now)
            ]
    except Exception as exc:  # noqa: BLE001 -- recorded, per the comment above
        output["cross_promos_error"] = f"{type(exc).__name__}: {exc}"
        log_event(
            conn,
            "strategy.cross_promo_skipped",
            week_start=week_start.isoformat(),
            reason=type(exc).__name__,
            detail=str(exc)[:500],
        )

    log_event(
        conn,
        "strategy.weekly_calendar_tick_complete",
        week_start=week_start.isoformat(),
        weeks_written=output["weeks_written"],
        weeks_reused=output["weeks_reused"],
        channels_skipped=len(output["skipped_channels"]),
    )
    return output


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

PIPELINES[PIPELINE_TYPE] = list(STAGE_NAMES)
STAGE_REGISTRY[STAGE_CASCADE] = run_cascade
STAGE_REGISTRY[STAGE_CRITIQUE] = run_critique
STAGE_REGISTRY[STAGE_TACTICS] = run_tactics
STAGE_REGISTRY[STAGE_CALENDAR] = run_calendar
