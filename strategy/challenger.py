"""
The draft -> challenger transition: the actuator the loop never had.

WHY THIS FILE EXISTS, STATED PLAINLY. `strategies.status` has carried the
value `'challenger'` since migration 002, `strategy/promotion.py` built the
evidence-gated door that judges challengers, and the learning stage's
`run_promotion` walks `status = 'challenger'` rows every month -- and NOTHING
IN PRODUCTION EVER WROTE ONE. `activate_strategy`'s docstring refused in as
many words ("what makes something a challenger is an experiment design nobody
has written"), `insert_strategy` defaults every row to `draft`, and a full-repo
grep found the only writers of the literal string in test fixtures. The
promotion gate was a door in a field: its one input had no producer, so the
entire monthly governance stage was structurally a no-op. This module is the
experiment design that docstring declined to invent, written down as ONE
function so the drift-guard discipline `tests/test_strategy_promotion.py`
applies to `status = 'active'` extends to `'challenger'` verbatim: the set of
places that can write it is exactly `designate_challenger`.

WHAT MAKES A DRAFT A CHALLENGER -- the design, not a heuristic
----------------------------------------------------------------
A monthly cascade produced a CHANNEL-level draft while an incumbent is ACTIVE
at that (asset, channel) level, and the draft carries a valid
`content_attributes` predicate (Phase 6.1's schema contract) that DIFFERS from
the incumbent's. Each clause is load-bearing:

  * channel level, because the predicate is a channel-level obligation
    (`ChannelStrategyOutput`) and the promotion gate's holdout filter selects
    channel-scoped evidence;
  * an active incumbent, because without one the draft is a BOOTSTRAP and
    belongs to `activate_strategy` -- the two doors partition the space and
    this module must not blur the boundary;
  * a predicate that differs, because a challenger claiming the incumbent's
    own attributes proposes no experiment: its held-out evidence would be
    evidence FOR the incumbent's combination, and promoting on it would swap
    documents without changing anything the calendar does.

WHAT THE PROMOTION EVIDENCE WILL AND WILL NOT MEAN, recorded at the point of
designation because this is where the claim is made: a challenger is not
active, so nothing is ever published UNDER it. What the promotion gate's
predicate selects is the REQ-012 exploration-slot posts carrying the
challenger's attribute combination, published while the incumbent ran. The
evidence is about the ATTRIBUTES, not about the strategy's execution -- the
honest reading of a later promotion is "these attributes performed", and the
`strategy.challenger_designated` event says so verbatim so no artefact
upstream of the gate can quietly claim more.

EVERY PRE-EXISTING DRAFT KEEPS ITS RECORDED DISPOSITION. This function is
called by the strategy stage for the CURRENT run's channel drafts only; a
draft that predates it -- `reason="active_exists"` in some old stage output,
or a `NOT_REVIEWED_REFUSAL` -- is never revisited or relabelled. Designation
is part of producing a strategy, not a sweep over history.
"""

from __future__ import annotations

import json
from typing import Any

from agents.hypotheses import validate_content_attributes
from db.client import log_event

__all__ = [
    "ChallengerRefused",
    "MAX_ACTIVE_CHALLENGERS_PER_CHANNEL",
    "designate_challenger",
]

#: How many un-adjudicated challengers one (asset, channel) may hold at once.
#:
#: AN ENGINEERING CONSTANT, NOT A GOVERNANCE NUMBER, and the distinction is
#: why it may be a literal here at all: it bounds bookkeeping, not evidence.
#: Every challenger is judged monthly by `run_promotion` against REQ-005/006
#: gates that do not read this number. What an unbounded set would cost is
#: OPERATOR LEGIBILITY and evidence dilution: a cascade that fires monthly and
#: designates every eligible draft would accumulate a challenger per month per
#: channel forever (nothing retires a refused challenger today), each one a
#: row an operator is asked to reason about, several claiming overlapping
#: attribute combinations whose exploration-slot evidence is the same thin
#: pool. Three is one quarter's worth of monthly proposals -- the design-cycle
#: length the calendar itself uses -- and by the time a fourth arrives, either
#: promotion has adjudicated one or the operator has a stall worth seeing,
#: which the `challenger_bound_reached` refusal makes visible by name.
MAX_ACTIVE_CHALLENGERS_PER_CHANNEL = 3


class ChallengerRefused(RuntimeError):
    """
    A draft was not designated a challenger. `.reason` is machine-readable.

    `ActivationRefused`'s shape, for `ActivationRefused`'s reason: every
    caller does the same thing with all of these -- records the reason and
    leaves the draft alone -- and only the operator reading the stage output
    needs to tell them apart.
    """

    def __init__(self, message: str, *, reason: str, strategy_id: int) -> None:
        super().__init__(message)
        self.reason = reason
        self.strategy_id = strategy_id


def _portfolio_evidence_refs(conn: Any, strategy_id: int) -> list[int]:
    """
    The root portfolio's `evidence_refs`, walked up `parent_version_id`.

    A cascade channel row is written with empty `evidence_refs` -- the
    citation obligation lives at the one level that is shown findings, the
    CMO's (WR-02) -- and `promote_challenger` refuses a challenger with none
    (`strategies_active_needs_evidence` would refuse the activation anyway).
    So the designation PROPAGATES the root's citations down to the row that
    is about to carry a governance status. That is the same propagation the
    old `_activate_reviewed_drafts` performed before CR-03 narrowed
    activation, and it is honest here for the same reason it was there: the
    channel strategy is a narrowing OF the portfolio document, so the
    research the portfolio rests on is the research it rests on.
    """
    current: int | None = strategy_id
    for _ in range(8):  # portfolio -> asset -> channel is depth 3; 8 is slack
        row = conn.execute(
            "SELECT parent_version_id, evidence_refs FROM strategies "
            " WHERE id = %s",
            (current,),
        ).fetchone()
        if row is None:
            return []
        parent_id, refs = row
        if parent_id is None:
            return [int(x) for x in (refs or [])]
        current = int(parent_id)
    return []


def designate_challenger(conn: Any, *, strategy_id: int) -> str:
    """
    Mark ONE channel draft as this level's challenger, or refuse by name.

    Returns `"designated"`, or `"already_challenger"` on a re-driven resume
    (idempotent for `activate_strategy`'s stated reason: a crash between two
    channels' designations leaves the first done, and the re-entered stage
    must finish the job rather than trip over its own earlier work). Raises
    `ChallengerRefused` for everything else.

    The checks, in order, cheapest-fact first:

      1. the row exists and is a `draft` at the `channel` level;
      2. an incumbent is ACTIVE at this (asset, level, channel) -- otherwise
         this is `activate_strategy`'s bootstrap, not an experiment;
      3. the draft carries a valid `content_attributes` predicate
         (`agents.hypotheses.validate_content_attributes`, the same contract
         the promotion gate's `_attribute_predicate` enforces on the way out);
      4. the predicate DIFFERS from the incumbent's (an incumbent with no
         predicate differs from any valid one, by definition);
      5. the root portfolio cited research (`evidence_refs` non-empty), which
         is propagated onto the row -- a challenger with none could never
         clear `promote_challenger`'s `no_evidence` gate and would sit in the
         monthly walk as a permanent refusal;
      6. the channel holds fewer than `MAX_ACTIVE_CHALLENGERS_PER_CHANNEL`
         un-adjudicated challengers.

    The write is a compare-and-swap (`AND status = 'draft'`) with its rowcount
    checked before the event -- UF-2's lesson, copied exactly: these
    connections are autocommit, nothing holds the row between the read and
    the write, and a lost race reported as success would put a designation
    that did not happen into the stage output forever.
    """
    row = conn.execute(
        "SELECT asset_id, channel_id, level, status, constraints_json "
        "  FROM strategies WHERE id = %s",
        (strategy_id,),
    ).fetchone()
    if row is None:
        raise ChallengerRefused(
            f"no strategies row with id {strategy_id}.",
            reason="no_such_strategy",
            strategy_id=strategy_id,
        )
    asset_id, channel_id, level, status, constraints = row

    if status == "challenger":
        return "already_challenger"
    if status != "draft":
        raise ChallengerRefused(
            f"strategy {strategy_id} has status {status!r}, not 'draft'. Only "
            f"a draft becomes a challenger; every other status already has a "
            f"disposition and keeps it.",
            reason="not_a_draft",
            strategy_id=strategy_id,
        )
    if level != "channel" or channel_id is None:
        raise ChallengerRefused(
            f"strategy {strategy_id} is a {level!r}-level row. The experiment "
            f"design is channel-scoped: the content-attribute predicate is a "
            f"channel-level obligation and the promotion gate's holdout is "
            f"channel-scoped evidence, so a portfolio or asset draft has no "
            f"challenger path.",
            reason="not_channel_level",
            strategy_id=strategy_id,
        )

    incumbent = conn.execute(
        "SELECT id, constraints_json FROM strategies "
        " WHERE asset_id = %s AND level = %s "
        "   AND channel_id IS NOT DISTINCT FROM %s "
        "   AND status = 'active' AND id <> %s "
        " ORDER BY id LIMIT 1",
        (asset_id, level, channel_id, strategy_id),
    ).fetchone()
    if incumbent is None:
        raise ChallengerRefused(
            f"nothing is active at the channel level for channel "
            f"{channel_id}, so strategy {strategy_id} is not a challenger to "
            f"anything -- it is a BOOTSTRAP candidate, and the bootstrap door "
            f"is strategy.cascade.activate_strategy. The two doors partition "
            f"the space; this one refuses rather than blurring the boundary.",
            reason="no_incumbent",
            strategy_id=strategy_id,
        )
    incumbent_id = int(incumbent[0])

    try:
        predicate = validate_content_attributes(constraints or {})
    except ValueError as exc:
        raise ChallengerRefused(
            f"strategy {strategy_id} carries no valid content_attributes "
            f"predicate: {exc} A challenger without one would be refused by "
            f"name at every monthly promotion run "
            f"(reason='no_attribute_predicate'), so it is refused HERE, at "
            f"designation, where the month that produced it can still see "
            f"the answer.",
            reason="no_attribute_predicate",
            strategy_id=strategy_id,
        ) from exc

    try:
        incumbent_predicate = validate_content_attributes(incumbent[1] or {})
    except ValueError:
        # A pre-Phase-6.1 incumbent that names no predicate. Any valid
        # predicate differs from "none claimed".
        incumbent_predicate = None
    if incumbent_predicate == predicate:
        raise ChallengerRefused(
            f"strategy {strategy_id}'s content_attributes predicate "
            f"{predicate!r} is identical to incumbent {incumbent_id}'s. A "
            f"challenger claiming the incumbent's own attribute combination "
            f"proposes no experiment: its held-out evidence would be evidence "
            f"for the combination already in force, and promoting on it "
            f"would swap documents while changing nothing the calendar does.",
            reason="same_attributes_as_incumbent",
            strategy_id=strategy_id,
        )

    evidence_refs = _portfolio_evidence_refs(conn, strategy_id)
    if not evidence_refs:
        raise ChallengerRefused(
            f"strategy {strategy_id}'s lineage cites no research "
            f"(evidence_refs empty at the root). promote_challenger refuses a "
            f"challenger with no evidence_refs, so designating this draft "
            f"would create a permanent monthly refusal rather than an "
            f"experiment. The draft stays draft and is reviewable.",
            reason="no_evidence",
            strategy_id=strategy_id,
        )

    standing = int(
        conn.execute(
            "SELECT count(*) FROM strategies "
            " WHERE asset_id = %s AND level = %s "
            "   AND channel_id IS NOT DISTINCT FROM %s "
            "   AND status = 'challenger'",
            (asset_id, level, channel_id),
        ).fetchone()[0]
    )
    if standing >= MAX_ACTIVE_CHALLENGERS_PER_CHANNEL:
        raise ChallengerRefused(
            f"channel {channel_id} already holds {standing} standing "
            f"challenger(s), at the bound of "
            f"{MAX_ACTIVE_CHALLENGERS_PER_CHANNEL}. A quarter's worth of "
            f"un-adjudicated proposals is a promotion stall an operator "
            f"should see, not a queue to grow silently -- see the constant's "
            f"comment.",
            reason="challenger_bound_reached",
            strategy_id=strategy_id,
        )

    cursor = conn.execute(
        "UPDATE strategies SET status = 'challenger', evidence_refs = %s "
        " WHERE id = %s AND status = 'draft'",
        (json.dumps(evidence_refs), strategy_id),
    )
    if cursor.rowcount != 1:
        raise ChallengerRefused(
            f"the designation of strategy {strategy_id} affected "
            f"{cursor.rowcount} rows, not 1. The row read as 'draft' a moment "
            f"ago and no longer matches -- something else changed it between "
            f"the read and the write, and reporting this as a designation "
            f"would put a status change that did not happen into the stage "
            f"output.",
            reason="lost_race",
            strategy_id=strategy_id,
        )
    log_event(
        conn,
        "strategy.challenger_designated",
        strategy_id=strategy_id,
        incumbent_id=incumbent_id,
        asset_id=int(asset_id),
        channel_id=int(channel_id),
        content_attributes=dict(sorted(predicate.items())),
        evidence_refs=len(evidence_refs),
        standing_challengers=standing + 1,
        # The honest scope of any later promotion, recorded where the claim is
        # made (ROADMAP Phase 6.1: "the evidence is about the ATTRIBUTES").
        evidence_meaning=(
            "a later promotion of this challenger is judged on "
            "exploration-slot posts carrying its attribute combination, "
            "published under the INCUMBENT -- evidence about the attributes, "
            "not about this strategy's execution"
        ),
    )
    return "designated"
