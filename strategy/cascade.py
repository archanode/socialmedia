"""
Top-down constraint propagation: portfolio -> asset -> channel -> tactic.

Every call in this module is ONE BOUNDED FUNCTION CALL -- prompt in, schema-
validated object out, no tool loop, no turn budget to overrun. That is
CLAUDE.md's cost rule applied literally: these run per asset, per channel and
per specialist, which is often enough that open-ended deliberation would make
cost scale with the cascade's breadth rather than with its depth.

What propagates is the CONSTRAINTS OBJECT, never the narrative
----------------------------------------------------------------
Each level receives its parent's `constraints_json` -- the binding, typed half
-- and is told to narrow it. The parent's `narrative` is deliberately not in the
child's prompt. Passing prose downward is how a cascade turns into a game of
telephone in which each level restates the last one's vibes and nothing is
actually constrained by anything.

Why a failed level RAISES
---------------------------
`CascadeFailed` wraps every non-success. A cascade that logged the failure and
carried on would chain a child row to a parent that does not exist -- an
orphaned lineage that reads as a complete strategy tree to everything that walks
`parent_version_id`, because the walk terminates at the row that IS there. The
failure has to stop the level, and `resume_run` turns it into one dead letter
and one page.

The channel level carries the calendar's inputs, and that is deliberate
------------------------------------------------------------------------
`plan_from_constraints` requires the channel strategy to have produced a
`vocabulary` (the closed attribute value sets) and a `posts_per_week`. Those are
STRATEGY decisions -- which hooks and formats this channel is allowed to use,
and how much it posts -- and the calendar allocator refuses to invent either.
REQ-021's attribute-level analysis is only valid if the vocabulary was chosen
before the outcomes were seen, so it has to come from here rather than from a
default in the allocator.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any, Callable

from agents.hypotheses import ChannelVocabulary, CritiqueVerdict, StrategyOutput, TacticOutput
from agents.roster import GROWTH_AGENT_ROLE, spec_for
from db.client import log_event
from orchestrator.agent_stage import StructuredCallFailed, run_structured_call
from strategy import (
    StrategyRow,
    cost_sink_for,
    insert_strategy,
    reserve_model_call,
    settle_reservation,
)

__all__ = [
    "CRITIQUE_MAX_BUDGET_USD",
    "CascadeFailed",
    "ChannelPlan",
    "SMM_AGENT_ROLE",
    "SPECIALIST_MAX_BUDGET_USD",
    "SMM_MAX_BUDGET_USD",
    "bounded_specialist_call",
    "cascade_asset_strategy",
    "cascade_tactics",
    "critique_strategy",
    "plan_from_constraints",
]

SMM_AGENT_ROLE = "smm"
TRACER_SPECIALIST_ROLE = "copywriter"

#: Per-call CEILINGS handed to the SDK and written to the ledger before the
#: call. These are bounds, not price estimates, and nothing may read them as
#: one -- they are what the SDK refuses past.
#:
#: They were first set at 0.50/0.40/0.30 by guesswork and the critique ceiling
#: was WRONG: the first live cascade (2026-09-05) refused the Growth call at
#: $0.30. Two live runs, measured from `cost_ledger` after reconciliation:
#:
#:                                          run 1      run 2
#:     cmo (run_agent_stage, Sonnet)       $0.2878    $0.1017
#:     smm asset (run_structured_call)     $0.2697    $0.2012
#:     smm channel (run_structured_call)   $0.2164    $0.1628
#:     growth critique                     REFUSED    $0.1488
#:     copywriter tactic                   not run    $0.2242
#:     whole cascade                          --      $0.8387
#:
#: Two things follow, and the second is the one that set these numbers.
#:
#: A single bounded Sonnet call through this SDK costs on the order of $0.10 to
#: $0.29 -- far above what the prompt sizes suggest. WHY is NOT measured. Fixed
#: Claude Code harness overhead (system prompt, tool definitions, project
#: context) dwarfing our own prompt is the plausible explanation and a
#: plausible explanation is not a finding. What IS measured is the total, and
#: it is the number 05-04 has to plan against before fanning the cascade out
#: across specialists and channels.
#:
#: And the SAME call varied nearly 3x between two runs minutes apart. A ceiling
#: fitted tightly to one day's observations would refuse a normal call on the
#: next, which is exactly how the $0.30 critique ceiling failed. So these sit
#: roughly 2x above the highest figure observed. They are refusal thresholds,
#: not forecasts, and REQ-009's rolling-sum breaker -- not this constant -- is
#: what bounds total spend.
SMM_MAX_BUDGET_USD = 0.60
SPECIALIST_MAX_BUDGET_USD = 0.60
CRITIQUE_MAX_BUDGET_USD = 0.60

#: A channel may not be asked to post more than this per week. A sanity bound on
#: a number a model produces, not a strategy opinion: three a day is already
#: past anything this system is built to generate, and an unbounded value would
#: size the calendar loop from model output.
MAX_POSTS_PER_WEEK = 21


class CascadeFailed(RuntimeError):
    """
    One cascade level produced no usable output. Never a pass.

    `.level` names which one, because an operator reading the dead letter needs
    to know whether the portfolio row exists and only its children are missing,
    or whether nothing was written at all.
    """

    def __init__(self, message: str, *, level: str) -> None:
        super().__init__(message)
        self.level = level


class ChannelPlan:
    """The calendar inputs a channel strategy is required to have produced."""

    __slots__ = ("vocabulary", "posts_per_week")

    def __init__(self, vocabulary: ChannelVocabulary, posts_per_week: int) -> None:
        self.vocabulary = vocabulary
        self.posts_per_week = posts_per_week


def _default_call(prompt: str, schema: type, **kwargs: Any) -> Any:
    return run_structured_call(prompt, schema, **kwargs)


def bounded_specialist_call(
    conn: Any,
    *,
    asset_id: int,
    agent_role: str,
    level: str,
    ref_id: str,
    prompt: str,
    max_budget_usd: float,
    call_fn: Callable[..., Any] | None,
    context: dict[str, Any],
    schema: type | None = None,
    system_prompt: str | None = None,
) -> Any:
    """
    One ledgered, schema-caged specialist call.

    Order is the point and it is asserted by a test: cap check, ledger
    reservation, THEN the model call. A reservation written afterwards
    disappears on exactly the path where the money was still spent.

    `schema` and `system_prompt` default to the roster entry's and are
    overridable for ONE caller: `strategy/critique.py`, where the same
    specialist is asked a different question. A copywriter reviewing a draft
    returns a `CritiqueVerdict`, not the `TacticOutput` its roster charter
    instructs; reusing the charter there would tell the model to produce an
    object the schema refuses. The MODEL is still read from the roster in both
    cases, so CLAUDE.md's model table keeps its single point of contact.

    Package-public rather than private, because `critique.py` is a sibling that
    must spend money through this exact shape. A second copy of the
    reservation-then-reconcile order is the defect 04-VERIFICATION measured
    (a call site that re-derived it ledgered 20x too little).
    """
    spec = spec_for(agent_role)
    call = call_fn or _default_call

    reservation = reserve_model_call(
        conn,
        asset_id=asset_id,
        agent_role=agent_role,
        ref_id=ref_id,
        reserved_usd=Decimal(str(max_budget_usd)),
    )
    try:
        return call(
            prompt,
            spec.output_schema if schema is None else schema,
            system_prompt=(
                spec.system_prompt if system_prompt is None else system_prompt
            ),
            model=spec.model,
            max_budget_usd=max_budget_usd,
            on_cost=cost_sink_for(conn, reservation),
        )
    except StructuredCallFailed as exc:
        raise CascadeFailed(
            f"the {agent_role} call for the {level} level produced no usable "
            f"output: {exc}. The cascade stops here rather than chaining a "
            f"child row to a parent that was never written.",
            level=level,
        ) from exc
    finally:
        settle_reservation(conn, reservation, **context)


def _constraints_block(title: str, constraints: dict[str, Any]) -> list[str]:
    return [
        "",
        f"## {title}",
        "These are BINDING. Narrow them; never widen or contradict them.",
        json.dumps(constraints, indent=2, sort_keys=True, default=str),
    ]


def cascade_asset_strategy(
    conn: Any,
    *,
    portfolio: StrategyRow,
    asset_id: int,
    channel_id: int,
    channel_platform: str,
    call_fn: Callable[..., Any] | None = None,
    context: dict[str, Any] | None = None,
) -> tuple[StrategyRow, StrategyRow]:
    """
    Two bounded SMM calls: portfolio -> asset, then asset -> channel.

    Two calls rather than one, and the plan sketched one. A single call cannot
    honestly produce both rows: the channel row would either duplicate the asset
    row's constraints under a different `level` -- a fabricated row that a later
    reader would take for a channel decision somebody made -- or be a slice
    invented by this function, which is the same fabrication one layer down. A
    cascade whose levels are copies of each other is not propagating anything.
    """
    context = context or {}

    asset_output = bounded_specialist_call(
        conn,
        asset_id=asset_id,
        agent_role=SMM_AGENT_ROLE,
        level="asset",
        ref_id=f"strategy:smm:asset:{portfolio.id}",
        prompt="\n".join(
            [
                "Narrow the portfolio strategy to this one brand asset.",
                *_constraints_block(
                    "Portfolio constraints (from the CMO)", portfolio.constraints
                ),
            ]
        ),
        max_budget_usd=SMM_MAX_BUDGET_USD,
        call_fn=call_fn,
        context=context,
    )
    _require(asset_output, StrategyOutput, "asset")
    asset_row = insert_strategy(
        conn,
        asset_id=asset_id,
        channel_id=None,
        level="asset",
        output=asset_output,
        created_by_agent=SMM_AGENT_ROLE,
        parent_version_id=portfolio.id,
        evidence_refs=[],
    )

    channel_output = bounded_specialist_call(
        conn,
        asset_id=asset_id,
        agent_role=SMM_AGENT_ROLE,
        level="channel",
        ref_id=f"strategy:smm:channel:{asset_row.id}",
        prompt="\n".join(
            [
                f"Narrow the asset strategy to the {channel_platform} channel.",
                "",
                "## Two constraints keys are REQUIRED and are read mechanically",
                "`posts_per_week`: an integer from 1 to "
                f"{MAX_POSTS_PER_WEEK}. The calendar is sized from this.",
                "`vocabulary`: an object with exactly these six keys -- "
                "hook_type, format, topic_cluster, cta_type, length_bucket, "
                "time_block -- each a non-empty list of short lowercase "
                "identifiers. These are the ONLY attribute values this "
                "channel's posts may use for the period. Choose them now, "
                "before any outcome is known: an attribute vocabulary chosen "
                "after the fact cannot support attribute-level analysis.",
                *_constraints_block(
                    "Asset constraints (binding)", asset_row.constraints
                ),
            ]
        ),
        max_budget_usd=SMM_MAX_BUDGET_USD,
        call_fn=call_fn,
        context=context,
    )
    _require(channel_output, StrategyOutput, "channel")
    channel_row = insert_strategy(
        conn,
        asset_id=asset_id,
        channel_id=channel_id,
        level="channel",
        output=channel_output,
        created_by_agent=SMM_AGENT_ROLE,
        parent_version_id=asset_row.id,
        evidence_refs=[],
    )

    log_event(
        conn,
        "strategy.cascade_levels_written",
        asset_id=asset_id,
        channel_id=channel_id,
        portfolio_id=portfolio.id,
        asset_strategy_id=asset_row.id,
        channel_strategy_id=channel_row.id,
    )
    return asset_row, channel_row


def cascade_tactics(
    conn: Any,
    *,
    channel: StrategyRow,
    asset_id: int,
    agent_role: str = TRACER_SPECIALIST_ROLE,
    call_fn: Callable[..., Any] | None = None,
    context: dict[str, Any] | None = None,
) -> int:
    """
    One bounded specialist call producing one `tactics` row. Returns its id.

    The tracer drives exactly one specialist (the Copywriter). 05-04 widens this
    to the domain specialists in parallel; the signature already takes the role,
    so that is a caller change rather than a rewrite.
    """
    context = context or {}
    output = bounded_specialist_call(
        conn,
        asset_id=asset_id,
        agent_role=agent_role,
        level="tactic",
        ref_id=f"strategy:{agent_role}:tactic:{channel.id}",
        prompt="\n".join(
            [
                "Return ONE tactic for this channel.",
                *_constraints_block(
                    "Channel constraints (binding)", channel.constraints
                ),
            ]
        ),
        max_budget_usd=SPECIALIST_MAX_BUDGET_USD,
        call_fn=call_fn,
        context=context,
    )
    _require(output, TacticOutput, "tactic")

    if output.owner_agent != agent_role:
        # The model was asked for a tactic AS this specialist. A tactic that
        # attributes itself to a different role would be filed against the
        # wrong agent's scorecard in Phase 6, which is a REQ-007 problem, not a
        # cosmetic one.
        raise CascadeFailed(
            f"the {agent_role} returned a tactic owned by "
            f"{output.owner_agent!r}. A specialist does not get to reassign "
            f"its own work.",
            level="tactic",
        )

    tactic_id = conn.execute(
        "INSERT INTO tactics "
        "(strategy_id, owner_agent, description, target_kpi, mechanism, "
        " eval_window_days, status) "
        "VALUES (%s, %s, %s, %s, %s, %s, 'draft') RETURNING id",
        (
            channel.id,
            output.owner_agent,
            output.description,
            output.target_kpi,
            output.mechanism,
            output.eval_window_days,
        ),
    ).fetchone()[0]

    log_event(
        conn,
        "strategy.tactic_written",
        tactic_id=int(tactic_id),
        strategy_id=channel.id,
        owner_agent=output.owner_agent,
        target_kpi=output.target_kpi,
        eval_window_days=output.eval_window_days,
    )
    return int(tactic_id)


def critique_strategy(
    conn: Any,
    *,
    strategy: StrategyRow,
    asset_id: int,
    call_fn: Callable[..., Any] | None = None,
    context: dict[str, Any] | None = None,
) -> CritiqueVerdict:
    """
    One rubric-bound verdict from Growth & Analytics. Thin, but real.

    Growth reviews someone else's strategy against what the measurements can
    support. It is not grading itself -- REQ-007's boundary -- and the verdict
    is recorded rather than acted on: the tracer proves the seam exists and
    05-04 gives it the breadth (one specialist per domain) and the consequence
    (a conflicting verdict blocking promotion to `active`).
    """
    context = context or {}
    verdict = bounded_specialist_call(
        conn,
        asset_id=asset_id,
        agent_role=GROWTH_AGENT_ROLE,
        level="critique",
        ref_id=f"strategy:growth:critique:{strategy.id}",
        prompt="\n".join(
            [
                "Review this draft strategy against what the measurements can "
                "actually support. Answer only about measurement: whether the "
                "hypotheses name KPIs this system records, and whether their "
                "evaluation windows are long enough to read.",
                "",
                "## Hypotheses",
                json.dumps(
                    strategy.hypotheses, indent=2, sort_keys=True, default=str
                ),
            ]
        ),
        max_budget_usd=CRITIQUE_MAX_BUDGET_USD,
        call_fn=call_fn,
        context=context,
    )
    _require(verdict, CritiqueVerdict, "critique")

    if verdict.agent_role != GROWTH_AGENT_ROLE:
        raise CascadeFailed(
            f"the critique came back attributed to {verdict.agent_role!r}, not "
            f"to {GROWTH_AGENT_ROLE!r}. REQ-007 turns on who graded what.",
            level="critique",
        )
    log_event(
        conn,
        "strategy.critique_recorded",
        strategy_id=strategy.id,
        agent_role=verdict.agent_role,
        approves=verdict.approves,
        conflicts=len(verdict.conflicts),
    )
    return verdict


def plan_from_constraints(channel: StrategyRow) -> ChannelPlan:
    """
    Read the calendar's inputs off the channel strategy. Refuses to guess.

    Both keys are REQUIRED. A missing `vocabulary` is not "use the defaults" --
    there are no defaults, deliberately, because a vocabulary invented by the
    allocator would make the attribute-level analysis in Brief §A5 read
    variation that nobody designed. A missing `posts_per_week` is not "one a
    day" for the same reason.
    """
    constraints = channel.constraints or {}

    raw_posts = constraints.get("posts_per_week")
    if not isinstance(raw_posts, int) or isinstance(raw_posts, bool):
        raise CascadeFailed(
            f"the channel strategy (id {channel.id}) has no integer "
            f"`posts_per_week` in its constraints (got {raw_posts!r}). The "
            f"calendar is sized from that number and this function will not "
            f"invent one.",
            level="channel",
        )
    if not 1 <= raw_posts <= MAX_POSTS_PER_WEEK:
        raise CascadeFailed(
            f"the channel strategy (id {channel.id}) asks for {raw_posts} posts "
            f"a week, outside 1..{MAX_POSTS_PER_WEEK}.",
            level="channel",
        )

    raw_vocabulary = constraints.get("vocabulary")
    if not isinstance(raw_vocabulary, dict):
        raise CascadeFailed(
            f"the channel strategy (id {channel.id}) carries no `vocabulary` "
            f"object. The allocator draws every attribute value from it and "
            f"has nothing to fall back on -- by design.",
            level="channel",
        )
    try:
        vocabulary = ChannelVocabulary.model_validate(raw_vocabulary)
    except Exception as exc:  # pydantic ValidationError
        raise CascadeFailed(
            f"the channel strategy (id {channel.id}) carries a `vocabulary` "
            f"that is not a valid ChannelVocabulary: {exc}",
            level="channel",
        ) from exc

    return ChannelPlan(vocabulary=vocabulary, posts_per_week=raw_posts)


def _require(output: Any, schema: type, level: str) -> None:
    """
    Belt and braces on the type the bounded call promised.

    `run_structured_call` cannot return anything else -- it calls
    `schema.model_validate` and raises otherwise. This exists because
    `call_fn` is injectable, and an injected double that returned a dict would
    otherwise reach an INSERT that assumes attribute access.
    """
    if not isinstance(output, schema):
        raise CascadeFailed(
            f"the {level} level returned {type(output).__name__}, not "
            f"{schema.__name__}. An injected call must honour the same "
            f"contract the real one does.",
            level=level,
        )
