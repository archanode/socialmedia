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
from learning.posteriors import make_confidence_bandit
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
from strategy.critique import critique_draft, unclaimed_constraint_keys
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


# The columns every `strategies` read in this module selects. There is exactly
# ONE such read (`_strategy_written_by_this_run` below), so the shape guarantee
# `_strategy_row` needs comes from that fact rather than from a shared constant
# -- and the query is spelled as a PLAIN STRING LITERAL rather than composed
# from one.
#
# That is not a style preference. `tests/test_playbook_writer.py`'s rule D
# refuses to let a module that touches the governed learning tier contain SQL
# the scan cannot read, on the fail-closed argument that "unscannable" has to
# land in the same branch as "violating". This module reaches `learning` for the
# confidence bandit, so it is in that territory now, and an f-string here would
# make one query permanently invisible to the scan that has to certify the rest.
# A second `strategies` read added later belongs in one function with this one,
# not in a second query sharing an interpolated constant.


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

    portfolio = _strategy_written_by_this_run(conn, run_id, level="portfolio")
    if portfolio is None:
        # `asyncio.run` rather than a shared loop, matching
        # `run_agent_stage_sync`'s reasoning: one stage is one session is one
        # loop, so there is no long-lived loop for a session to survive in
        # (REQ-031).
        portfolio = asyncio.run(run_cmo_cascade(conn, run_id, stage_id, asset_id))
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

    `enforced` is now TRUE, and it means one specific thing: a passing round
    promotes the PORTFOLIO draft to `active` where nothing is active yet, and a
    blocked one leaves it `draft`. It does NOT mean the critique can change a
    strategy that is already in force -- see `activate_strategy` for where
    REQ-005's boundary falls and why this cascade stops at it.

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
        "enforced": True,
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

    Nothing downstream requires an asset or channel row to be `active`: the
    tactics and calendar stages read the channel strategy by level and channel
    with no status predicate, and no other module in the tree reads
    `strategies.status = 'active'` at all. So the narrowing changes what the
    row CLAIMS, not what the pipeline can do.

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

    if not approved:
        refusals = {
            "*": "critique blocked; every level stays draft and reviewable"
        }
        return {
            "activated": {},
            "activation_refusals": refusals,
            "unreviewed_levels": unreviewed,
        }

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
    count = int(
        conn.execute(
            "SELECT count(*) FROM content_items ci "
            "  JOIN tactics t ON t.id = ci.tactic_id "
            "  JOIN strategies s ON s.id = t.strategy_id "
            " WHERE s.channel_id = %s "
            "   AND ci.planned_for >= %s AND ci.planned_for < %s",
            (channel_id, week_start, week_start + dt.timedelta(days=7)),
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


def run_calendar(run_id: int, stage_id: int, conn: Any) -> dict[str, Any]:
    """
    One week per active channel, sized by that channel's own strategy.

    The floor comes from the invariants file and nowhere else. There is no
    parameter for it on this body, because `resume_run` could not pass one and
    because a floor a caller can supply on the production path is not a
    governance number. It is resolved ONCE, before the loop, so a run cannot
    build channel A's week under one floor and channel B's under another.

    Resumable per channel: a week that already exists is reused, not rebuilt.

    The bandit is Phase 6's confidence signal (`learning.posteriors`), built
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
    bandit = make_confidence_bandit(conn)

    per_channel: dict[str, dict[str, Any]] = {}
    written = 0
    reused = 0

    for channel in channels:
        channel_strategy = _strategy_of_this_run(
            conn, run_id, level="channel", channel_id=channel.id
        )
        plan = plan_from_constraints(channel_strategy)

        # THE OVERRIDE SEAM (Plan 09-06, criterion 5). Resolved ONCE per
        # channel, here, immediately after the cascade's own answer and before
        # anything reads a weekly volume -- so there is exactly one resolution
        # path rather than two sources of truth that can silently disagree.
        #
        # `resolve_effective_frequency` returns None when no operator has
        # overridden this channel, and the cascade's value stands. It has no
        # opinion about that value and never reads it; the fallback lives here,
        # visibly, rather than inside the resolver.
        #
        # D-63.2: the cascade's OWN number is never overwritten. Both travel in
        # the per-channel output below, because an operator looking at a week
        # sized 3 needs to know whether the strategy asked for 3 or asked for 7
        # and was overridden -- and a single `posts_per_week` key cannot say.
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
            reused += 1
            # `slots` is what the week was DESIGNED with; `posts_per_week` is
            # what this run's strategy now asks for. They are the same number
            # on an ordinary resume and different after an emergency re-run
            # whose SMM answered differently, and reporting one figure under
            # both names is how "items: 10, slots: 6" got written (WR-01).
            designed = _recorded_slot_count(
                conn, channel_id=channel.id, week_start=week_start
            )
            per_channel[str(channel.id)] = {
                "tactic_id": tactic_id,
                "slots": designed,
                "items": existing,
                "reused": True,
                "posts_per_week_now": effective_posts_per_week,
                "posts_per_week_changed": designed != effective_posts_per_week,
                # D-63.2. The cascade's own answer, never overwritten, so a week
                # whose size disagrees with the strategy can be read as "the
                # operator overrode it" rather than as a defect.
                "cascade_posts_per_week": plan.posts_per_week,
                "override_id": None if override is None else override.id,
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
            continue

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
        )
        written += 1
        # What the bandit ACTUALLY did, per channel. `strategy/allocator.py:341`
        # degrades to design order in silence when a bandit declines (IN-05,
        # Phase 5's recorded decision, and correct there -- a week is worth more
        # than a ranking). The silence is the problem: a bandit that contributed
        # nothing every week for a month looks exactly like one that worked.
        # Compensated HERE, at the caller tier, without touching the seam.
        bandit_record = bandit.as_output()
        per_channel[str(channel.id)] = {
            "tactic_id": tactic_id,
            "slots": calendar.slots,
            "exploration_slots": calendar.exploration_slots,
            "exploration_share": calendar.exploration_share,
            "floor": calendar.floor,
            "design_week_index": calendar.week_index,
            "content_item_ids": list(calendar.content_item_ids),
            "reused": False,
            "bandit": bandit_record,
            # D-63.2: both numbers, always. `slots` is what was built;
            # `cascade_posts_per_week` is what the strategy asked for. They
            # differ exactly when an operator has overridden the channel, and a
            # single key could not tell that from a bug.
            "cascade_posts_per_week": plan.posts_per_week,
            "override_id": None if override is None else override.id,
        }
        if bandit_record["outcome"] != "ranked":
            # Its own event, because it is its own operator-visible fact: this
            # week's exploration placement is design order, and the learning
            # loop had nothing to say about it. Today that is EVERY week --
            # `posteriors` is empty -- and the event is how that stops being
            # invisible the moment it should have stopped being true.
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
