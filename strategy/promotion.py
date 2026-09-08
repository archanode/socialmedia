"""
REQ-023: the evidence-gated door. Promote, demote, roll back, and count.

`strategies.status` has carried an unused `'rolled_back'` since migration 002
and `strategy/cascade.py`'s `activate_strategy` has refused, in as many words,
to be the function that writes it:

    a superseded or rolled-back row returning to active is REQ-023's
    reinstatement path, which does not exist.

This module is that path. It is the writer both of those sentences were waiting
for, and everything below is about making sure it is the RIGHT writer rather
than merely a second one.

TWO DOORS, AND WHY THIS IS NOT A DUPLICATE OF `activate_strategy`
------------------------------------------------------------------
`activate_strategy` is the BOOTSTRAP door: `draft -> active`, only when NOTHING
is active at that level. It refuses an incumbent by design, and REQ-005's
boundary is why -- activating a first strategy is not a strategy CHANGE, because
there is nothing for it to be a change from.

`promote_challenger` is the CHANGE door: `challenger -> active`, only when
something IS active, and only against measured evidence on a held-out set. It
refuses when there is NO incumbent, and names `activate_strategy` in the
refusal, so the two doors partition the space rather than overlapping it. There
is no input for which both are correct.

**Nothing here weakens `activate_strategy`.** `strategy/cascade.py` is not
modified by this plan, its `active_exists` refusal is untouched, and
`tests/test_strategy_promotion.py` asserts that the set of places in `strategy/`
that can write `status = 'active'` is exactly the three named functions -- the
bootstrap, the promotion, and the reinstatement -- so a fourth is a deliberate
edit with a red test in front of it. That test replaced an earlier one asserting
there was exactly ONE such place; the change is recorded in
`.planning/phases/06-learning-loop/06-04-SUMMARY.md` rather than made quietly,
because "the guarantee got weaker" and "the phase that was always going to add
the second door arrived" look identical in a diff.

WHY THE CAS DISCIPLINE IS COPIED AND NOT IMPORTED
---------------------------------------------------
Every UPDATE below carries a compare-and-swap predicate on `status` and CHECKS
ITS ROWCOUNT BEFORE writing any event. That discipline is `activate_strategy`'s,
arrived at the hard way: UF-2 was a discarded rowcount that reported a lost race
as a successful activation, into `pipeline_stages.output_json`, where it reads
as success forever. These connections are autocommit and the reads here do not
hold the rows, so the window is real.

The two-statement writes are wrapped in `with conn.transaction():` -- which
`activate_strategy` does not need, because it has one statement. A promotion
that superseded the incumbent and then failed to activate the challenger would
leave the level with NO active strategy, which is worse than either outcome it
was choosing between.

THE HELD-OUT RULE IS A REFUSAL, NOT A DEDUPLICATION
-----------------------------------------------------
REQ-023: "proposals are validated on held-out data, never on the same posts that
motivated them". A single shared publication id between the motivating and
held-out sets and this module refuses BY NAME, before any evidence arithmetic
runs. It does not quietly subtract the overlap and carry on: silently repairing
a caller's mistake means the next caller never learns they made one, and the
version of that caller which passes the same set twice would then be validating
on its own motivation and getting an answer that looks fine.

Which set the verdict is computed over is not a comment here either. The gate
takes an `evidence_for` callable and is handed the HELD-OUT ids and nothing
else, so `tests/test_strategy_promotion.py` can record the argument and assert
it -- and can construct motivating and held-out sets with OPPOSITE effects and
watch the held-out one decide.

TWO NUMBERS, NOT ONE, AND THE SECOND ONE IS WHY DEMOTION IS THE MIRROR IMAGE
------------------------------------------------------------------------------
`evidence_verdict` answers ONE question: is there enough of our own evidence to
act at all? It is a credible-interval WIDTH rule, so it is blind to direction --
sixty held-out posts that consistently FAILED produce an interval every bit as
narrow as sixty that consistently succeeded, and a gate reading only that would
promote a change our own held-out data had just refuted. That was not a
hypothetical; it is what the first draft of this module did, and
`tests/test_strategy_promotion.py` now pins the case directly.

`config.settings.get_playbook_rule_threshold` is the other half, and its own
docstring says so in as many words: "NOT the whole promotion gate. REQ-005
additionally requires enough of our OWN evidence, which is a separate check
against a separate number. This one answers 'is the belief strong', never 'is
there enough evidence to act on it'." REQ-006's ~80% line, fail-closed, null on
disk today.

So both directions consult BOTH numbers, and the second is where the symmetry
becomes literal:

    promote  requires  sufficient  AND  posterior_prob >= support bar
    demote   requires  sufficient  AND  posterior_prob <  support bar

The SAME bar, opposite sides. That is REQ-023's "demoted on the same evidence
threshold that promoted it" read exactly: a strategy is withdrawn when its own
held-out evidence says it stopped being a rule in force, judged against the line
that let it in. A demotion gate with its own kinder bar is how a system stops
demoting what it happily promotes.

Note what demotion does NOT do: it does not demote on thin evidence. A single
bad month cannot withdraw a strategy, because the sufficiency half has to clear
first -- REQ-005's "a single bad post never triggers a rewrite", applied to the
undo direction as well as the do direction.

THE SYMMETRY IS AN IMPORT
---------------------------
`promote_challenger` and `demote_strategy` both call `evidence_verdict`, the one
symbol `learning/evidence.py` exists to be. REQ-023's reason is stated in the
requirement: "a challenger strategy is demoted on the same evidence threshold
that promoted it -- asymmetry biases the system toward accumulating bad
changes". A second, kinder copy of the rule on the demotion side is how a system
stops demoting what it happily promotes, and the two would agree on the day they
were written and drift afterwards.

So it is asserted STRUCTURALLY, not by two numbers happening to match: the tests
patch this module's `evidence_verdict` binding and require BOTH functions to go
through it, and an AST check requires both function bodies to contain a call to
that name. A demotion with its own inline threshold -- even one equal in value --
turns both red.

ROLLBACK IS A DATA OPERATION. THAT IS THE WHOLE CONTRACT
----------------------------------------------------------
REQ-023's third clause: "`strategies` is fully versioned with a parent chain and
evidence references, so rollback is a data operation, not a re-derivation".

`rollback_strategy` walks `parent_version_id`, flips two statuses and writes one
event. It computes NOTHING. It does not consult the evidence gate, does not
touch `posteriors` or `playbook`, and this module imports neither `statistics`
nor `math` so there is nothing in scope for it to compute WITH.

A rollback that re-derived the state it was restoring would be a strategy
CHANGE wearing the word "restore": the numbers might land in the same place, and
the route would be wrong, and no count of rows could tell the two apart
afterwards. So the tests assert the ROUTE -- the statements actually executed,
in order -- as well as the values, and they count `posteriors` and `playbook`
before and after to prove no belief moved.

ROLLBACK FREQUENCY IS A HEALTH METRIC, AND NEAR-ZERO IS THE BAD READING
------------------------------------------------------------------------
The requirement's last sentence is easy to skim past and it inverts the obvious
intuition: "rollback frequency is logged as a health metric of the proposal
process -- **near-zero means the bar is too high to ever learn**". A system that
never rolls back is not a careful system, it is a system that never proposes
anything.

`rollback_rate` reads `events`, which is where promotions and rollbacks are
recorded. That is a deliberate exception to D-43/CR-01's "the detector never
reads its own bookkeeping", and the distinction is that this is a REPORTING
figure and not a gate: no control flow in this repository branches on it. It
reads `events` because `strategies` cannot answer the question -- a row promoted,
rolled back and promoted again shows one status, and the denominator (how many
promotions were attempted) has no column anywhere.

Zero promotions in the window raises `RollbackRateUnmeasurable` rather than
returning `0.0`. A confident zero is exactly the reading the requirement warns
about, and "we have never promoted anything" must not be reportable in the same
shape as "we promote constantly and never have to undo it".

CONSTRUCTED DATA
------------------
Nothing in this module has ever run against a measured KPI. Production holds
zero `post_scores` rows, zero `posteriors` rows and zero `metrics_timeseries`
rows (re-verified 2026-09-07), and both live runs of Phase 5's cascade were
correctly blocked by the critique, so no strategy has ever been promoted here at
all. Every proof is against constructed `strategies` rows and a constructed
evidence callable. Criterion 1's full sentence -- a REAL strategy change from
MEASURED KPI data -- is deferred to live cycles and is named as deferred in the
plan's SUMMARY.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from typing import Any, Callable

from config.settings import PlaybookRuleThresholdNotSet, get_playbook_rule_threshold
from db.client import log_event
from learning.evidence import EvidenceVerdict, OwnEvidence, evidence_verdict
from learning.step_change import active_freeze

__all__ = [
    "EVENT_DEMOTED",
    "EVENT_PROMOTED",
    "EVENT_ROLLED_BACK",
    "PlaybookRuleThresholdNotSet",
    "PromotionRefused",
    "RollbackRate",
    "RollbackRateUnmeasurable",
    "demote_strategy",
    "promote_challenger",
    "rollback_rate",
    "rollback_strategy",
]

#: The three forensic categories this module writes. Named constants because
#: `rollback_rate` reads them back and a typo'd category would report a rate of
#: zero rollbacks -- which the requirement itself says is the reading most
#: likely to be believed and most likely to be wrong.
EVENT_PROMOTED = "strategy.promoted"
EVENT_DEMOTED = "strategy.demoted"
EVENT_ROLLED_BACK = "strategy.rolled_back"

#: The `strategies.status` values this module reads and writes. Restated from
#: migration 002's CHECK rather than imported from anywhere, so a test can
#: compare the module's vocabulary against the live constraint instead of
#: watching them agree because they are the same object.
STATUS_CHALLENGER = "challenger"
STATUS_ACTIVE = "active"
STATUS_SUPERSEDED = "superseded"
STATUS_ROLLED_BACK = "rolled_back"

#: Builds the OWN-EVIDENCE for a set of publication ids. The seam, and the
#: reason held-out validation is checkable rather than merely intended: the gate
#: is handed one set of ids, a test can record which, and `OwnEvidence` can only
#: be constructed by `learning.evidence.own_evidence` -- so whatever arrives has
#: had the prior subtracted off by the one function that audits the subtraction.
EvidenceFor = Callable[[tuple[int, ...]], OwnEvidence]


class PromotionRefused(Exception):
    """
    A promotion, demotion or rollback did not happen, and this says why.

    Separate from `cascade.ActivationRefused` deliberately. A bootstrap refusal
    and a change refusal are different facts about the world -- "there is
    already an active strategy here" is the reason activation stops and the
    precondition promotion requires -- and collapsing them into one type would
    make an operator's dead letter ambiguous about which door was tried.

    `reason` is a short machine-readable token, following `ActivationRefused`'s
    vocabulary convention, so a caller can branch without parsing prose.
    """

    def __init__(self, message: str, *, reason: str, strategy_id: int) -> None:
        super().__init__(message)
        self.reason = reason
        self.strategy_id = strategy_id


class RollbackRateUnmeasurable(Exception):
    """
    No promotions in the window, so there is no rate. `PoolingUnmeasurable`'s shape.

    Not `0.0`. REQ-023's health metric is read in the direction where a low
    number is the alarming one, and "we never promote" and "we promote and never
    have to undo it" would be the same float.
    """


@dataclasses.dataclass(frozen=True)
class RollbackRate:
    """
    REQ-023's health metric, with its inputs attached.

    Frozen, and with neither `__bool__` nor `__len__` -- the prohibition
    `PosteriorRecord`, `PlaybookEntry` and `EvidenceVerdict` all carry. The
    counts travel with the rate because a rate of 0.5 over two promotions and a
    rate of 0.5 over two hundred are not the same statement about the proposal
    process, and a caller that saw only the float could not tell them apart.
    """

    promotions: int
    rollbacks: int
    demotions: int
    rate: float
    window_start: dt.datetime
    window_end: dt.datetime


@dataclasses.dataclass(frozen=True)
class _StrategyRef:
    """The columns this module needs off a `strategies` row. Nothing else."""

    id: int
    asset_id: int
    channel_id: int | None
    level: str
    version: int
    status: str
    parent_version_id: int | None
    evidence_ref_count: int


def _read(conn: Any, strategy_id: int) -> _StrategyRef:
    row = conn.execute(
        "SELECT id, asset_id, channel_id, level, version, status, "
        "       parent_version_id, jsonb_array_length(evidence_refs) "
        "  FROM strategies WHERE id = %s",
        (strategy_id,),
    ).fetchone()
    if row is None:
        raise PromotionRefused(
            f"no strategies row with id {strategy_id}.",
            reason="no_such_strategy",
            strategy_id=strategy_id,
        )
    return _StrategyRef(
        id=int(row[0]),
        asset_id=int(row[1]),
        channel_id=None if row[2] is None else int(row[2]),
        level=str(row[3]),
        version=int(row[4]),
        status=str(row[5]),
        parent_version_id=None if row[6] is None else int(row[6]),
        evidence_ref_count=int(row[7]),
    )


def _require_status(ref: _StrategyRef, expected: str) -> None:
    if ref.status != expected:
        raise PromotionRefused(
            f"strategy {ref.id} has status {ref.status!r}, not {expected!r}.",
            reason=f"not_{expected}",
            strategy_id=ref.id,
        )


def _require_disjoint(
    strategy_id: int,
    motivating: tuple[int, ...],
    holdout: tuple[int, ...],
) -> None:
    """
    REQ-023's held-out clause, enforced on publication ids and refused by name.

    Checked BEFORE anything reads the database or computes a verdict, because
    this is a fact about the caller's arguments and not about the world. A
    caller that got this wrong got it wrong before any of the rest mattered.
    """
    if not holdout:
        raise PromotionRefused(
            f"strategy {strategy_id} was proposed with an EMPTY held-out set. "
            f"REQ-023 requires validation on held-out data; an empty holdout is "
            f"not a lenient validation, it is no validation, and the evidence "
            f"gate would be judging a belief nothing observed.",
            reason="no_holdout",
            strategy_id=strategy_id,
        )
    overlap = sorted(set(motivating) & set(holdout))
    if overlap:
        raise PromotionRefused(
            f"strategy {strategy_id}'s held-out set shares publication(s) "
            f"{overlap} with the set that motivated the proposal. REQ-023: "
            f"'proposals are validated on held-out data, NEVER on the same "
            f"posts that motivated them'. Refusing rather than deduplicating: "
            f"silently subtracting the overlap would let a caller that passed "
            f"one set twice validate a change on its own motivation and get an "
            f"answer that looks fine.",
            reason="overlapping_validation_set",
            strategy_id=strategy_id,
        )


def _frozen_channels(conn: Any, ref: _StrategyRef, now: dt.datetime | None) -> list[Any]:
    """
    Every unexpired freeze that blocks a change to this strategy.

    A channel-level strategy is blocked by its OWN channel's freeze. A portfolio-
    or asset-level strategy carries `channel_id IS NULL` and governs every
    channel beneath it, so it is blocked by a freeze on ANY of them -- the
    fail-closed direction, and the honest one: a change at the asset level
    changes what the frozen channel does.

    This is the ONLY resolution of "which channels does this strategy speak
    for", and it is here rather than at the two call sites so promotion and
    demotion cannot answer it differently.
    """
    if ref.channel_id is not None:
        channel_ids = [ref.channel_id]
    else:
        channel_ids = [
            int(row[0])
            for row in conn.execute(
                "SELECT id FROM channels WHERE asset_id = %s ORDER BY id",
                (ref.asset_id,),
            ).fetchall()
        ]
    freezes = []
    for channel_id in channel_ids:
        freeze = active_freeze(conn, channel_id=channel_id, now=now)
        if freeze is not None:
            freezes.append(freeze)
    return freezes


def _require_not_frozen(
    conn: Any, ref: _StrategyRef, now: dt.datetime | None
) -> None:
    """
    REQ-024's freeze, consulted BEFORE any evidence is computed.

    Order matters and it is not cosmetic. Under a platform step-change the
    channel's numbers are a fact about the platform, so computing an evidence
    verdict over them at all -- even one this function then discards -- is doing
    the attribution the freeze exists to prevent, and it would put a
    platform-derived verdict into the refusal's forensic record where a later
    reader could mistake it for a content result.
    """
    freezes = _frozen_channels(conn, ref, now)
    if not freezes:
        return
    freeze = freezes[0]
    detected = freeze.detected_at.strftime("%Y-%m-%d")
    expires = freeze.expires_at.strftime("%Y-%m-%d")
    raise PromotionRefused(
        f"strategy {ref.id} ({ref.level} level) cannot change: channel "
        f"{freeze.channel_id} has been frozen since {detected} by a "
        f"{freeze.classification} step-change and stays frozen until "
        f"{expires} ({freeze.freeze_cycles} cycle(s)). REQ-024: strategy "
        f"updates freeze rather than attributing a platform shift to a "
        f"content decision.",
        reason="channel_frozen",
        strategy_id=ref.id,
    )


def _cleared_verdict(
    strategy_id: int,
    *,
    evidence_for: EvidenceFor,
    holdout: tuple[int, ...],
    kpi: str,
    precision: tuple[float, float] | None,
    support_threshold: float | None,
    adopting: bool,
) -> EvidenceVerdict:
    """
    THE threshold consultation. Both promotion and demotion arrive here.

    One function, called from both, calling `evidence_verdict` once. REQ-023's
    symmetry is then a property of this file's import list rather than of two
    call sites agreeing -- and a demotion given its own inline bar would have to
    stop calling this, which is visible in a diff and red in a test.

    The evidence is built from the HELD-OUT ids and nothing else. That is the
    single line REQ-023's second clause lives on.

    TWO gates, in this order, and the order is not arbitrary. SUFFICIENCY first
    (REQ-005): without enough of our own evidence there is no honest answer to
    the second question, and a refusal that named a weak posterior computed over
    four posts would point an operator at the wrong problem. Then SUPPORT
    (REQ-006's bar), with `adopting` choosing which side of it is required --
    the same number, opposite sides, which is what makes promotion and demotion
    mirror images rather than two policies.

    `support_threshold` is supplied explicitly by every test in this project.
    When it is not, it comes from `get_playbook_rule_threshold`, which RAISES
    today: `playbook_rule_threshold` is null, REQ-006's "~80%" is a target
    rather than a constant, and an unset bar is not a bar of zero.
    """
    verdict = evidence_verdict(
        evidence_for(holdout), kpi=kpi, precision=precision
    )
    if not verdict.threshold_met:
        raise PromotionRefused(
            f"strategy {strategy_id} has insufficient held-out evidence: "
            f"{verdict.attribute}={verdict.value!r} has {verdict.n_obs} own "
            f"observation(s) over {len(holdout)} held-out publication(s), and "
            f"its {verdict.credible_level:.0%} interval half-width is "
            f"{verdict.observed_halfwidth:.4f} against a target of "
            f"{verdict.target_halfwidth:.4f} for {verdict.kpi!r}. REQ-005: no "
            f"strategy change below the evidence threshold, in either "
            f"direction -- a single bad month does not withdraw a strategy any "
            f"more than a single good one adopts it.",
            reason="insufficient_evidence",
            strategy_id=strategy_id,
        )

    if support_threshold is None:
        support_threshold = get_playbook_rule_threshold()
    support_threshold = float(support_threshold)

    supported = verdict.posterior_prob >= support_threshold
    if adopting and not supported:
        raise PromotionRefused(
            f"strategy {strategy_id} has ENOUGH held-out evidence and the "
            f"evidence is against it: {verdict.attribute}="
            f"{verdict.value!r} sits at a posterior of "
            f"{verdict.posterior_prob:.4f}, below the {support_threshold:.4f} "
            f"bar at which a belief is a rule in force (REQ-006). The interval "
            f"is narrow enough to act on and what it says is 'do not adopt "
            f"this'. Sufficiency is not support: a width rule is blind to "
            f"direction, and promoting on width alone would adopt a change our "
            f"own held-out posts had just refuted.",
            reason="unsupported",
            strategy_id=strategy_id,
        )
    if not adopting and supported:
        raise PromotionRefused(
            f"strategy {strategy_id} is still supported by its held-out "
            f"evidence: {verdict.attribute}={verdict.value!r} sits at a "
            f"posterior of {verdict.posterior_prob:.4f}, at or above the "
            f"{support_threshold:.4f} bar that let it in. REQ-023's symmetry is "
            f"the SAME bar in both directions -- a strategy is withdrawn when "
            f"it stops being a rule in force, not when somebody would prefer a "
            f"different one.",
            reason="still_supported",
            strategy_id=strategy_id,
        )
    return verdict


def _swap(
    conn: Any,
    *,
    strategy_id: int,
    to_status: str,
    from_status: str,
    parent_version_id: int | None = None,
    set_parent: bool = False,
) -> None:
    """
    ONE compare-and-swap on `strategies.status`, with its rowcount checked.

    `activate_strategy`'s discipline, in a helper because this module does it
    four times and a copy that forgot the check is exactly the UF-2 defect
    again. The CAS predicate (`AND status = %s`) is what makes the rowcount
    meaningful: these connections are autocommit, the SELECT that read the
    status does not hold the row, and a concurrent stage, an operator's psql
    session or a re-driven resume can flip it in between.

    `!= 1` rather than `== 0` for `activate_strategy`'s stated reason: more than
    one row is impossible against a primary key, so this branch is about zero --
    but a predicate written as "exactly the row I meant" does not need the
    reader to know that.
    """
    if set_parent:
        cursor = conn.execute(
            "UPDATE strategies SET status = %s, parent_version_id = %s "
            " WHERE id = %s AND status = %s",
            (to_status, parent_version_id, strategy_id, from_status),
        )
    else:
        cursor = conn.execute(
            "UPDATE strategies SET status = %s WHERE id = %s AND status = %s",
            (to_status, strategy_id, from_status),
        )
    if cursor.rowcount != 1:
        raise PromotionRefused(
            f"moving strategy {strategy_id} from {from_status!r} to "
            f"{to_status!r} affected {cursor.rowcount} rows, not 1. The row "
            f"read as {from_status!r} a moment ago and no longer matches, so "
            f"something else changed it between the read and the write. "
            f"Reporting this as a completed transition would put a strategy "
            f"change that did not happen into the forensic record.",
            reason="lost_race",
            strategy_id=strategy_id,
        )


def _incumbent(conn: Any, ref: _StrategyRef) -> int | None:
    """
    The active strategy at this (asset, level, channel), if there is one.

    `IS NOT DISTINCT FROM` on `channel_id` for `next_version`'s reason: portfolio
    and asset rows carry NULL there, and `NULL = NULL` is NULL, so an equality
    predicate would match nothing and every portfolio promotion would believe it
    was a bootstrap.
    """
    row = conn.execute(
        "SELECT id FROM strategies "
        " WHERE asset_id = %s AND level = %s "
        "   AND channel_id IS NOT DISTINCT FROM %s "
        "   AND status = 'active' AND id <> %s "
        " ORDER BY id LIMIT 1",
        (ref.asset_id, ref.level, ref.channel_id, ref.id),
    ).fetchone()
    return None if row is None else int(row[0])


def promote_challenger(
    conn: Any,
    *,
    challenger_id: int,
    motivating_publication_ids: list[int] | tuple[int, ...],
    holdout_publication_ids: list[int] | tuple[int, ...],
    evidence_for: EvidenceFor,
    kpi: str,
    precision: tuple[float, float] | None = None,
    support_threshold: float | None = None,
    now: dt.datetime | None = None,
) -> int:
    """
    Replace the incumbent with an evidenced challenger. Returns the superseded id.

    The CHANGE door. Refuses when there is no incumbent and names
    `activate_strategy` in the refusal, so the two doors partition the space
    instead of overlapping it.

    Gate order, and each one is where it is for a reason:

      1. the challenger is a `challenger` -- a status check, not evidence;
      2. the held-out set is non-empty and DISJOINT from the motivating set --
         a fact about the arguments, checked before anything reads the world;
      3. the channel is not FROZEN -- REQ-024, before any evidence is computed
         over numbers a platform shift may have produced;
      4. the challenger carries evidence refs -- turning
         `strategies_active_needs_evidence` into a named refusal rather than a
         raw constraint error inside a stage transaction;
      5. an incumbent exists -- otherwise this is a bootstrap and the other door
         is the correct one;
      6. the held-out evidence clears REQ-005's sufficiency threshold AND
         sits at or above REQ-006's support bar -- both, because a width rule
         is blind to direction.

    Then, and only then, two compare-and-swapped UPDATEs inside one transaction:
    the incumbent to `superseded`, the challenger to `active` with its
    `parent_version_id` chained to the row it replaced. That chain is what
    `rollback_strategy` walks and what REQ-027 requires stay walkable.
    """
    motivating = tuple(int(value) for value in motivating_publication_ids)
    holdout = tuple(int(value) for value in holdout_publication_ids)

    ref = _read(conn, challenger_id)
    _require_status(ref, STATUS_CHALLENGER)
    _require_disjoint(ref.id, motivating, holdout)
    _require_not_frozen(conn, ref, now)

    if ref.evidence_ref_count < 1:
        raise PromotionRefused(
            f"challenger {ref.id} ({ref.level} level) has no evidence_refs. A "
            f"strategy activated on no research is a strategy nothing can be "
            f"held against, and `strategies_active_needs_evidence` refuses to "
            f"store one. The challenger stays a challenger and is reviewable.",
            reason="no_evidence",
            strategy_id=ref.id,
        )

    incumbent_id = _incumbent(conn, ref)
    if incumbent_id is None:
        raise PromotionRefused(
            f"refusing to promote challenger {ref.id}: nothing is active at the "
            f"{ref.level!r} level for this (asset, channel), so this is not a "
            f"strategy CHANGE and there is no incumbent to supersede. The "
            f"first strategy at a level is a BOOTSTRAP and belongs to "
            f"strategy.cascade.activate_strategy, which gates it on evidence "
            f"refs rather than on measured KPIs -- REQ-005's boundary, and the "
            f"reason these are two doors.",
            reason="no_incumbent",
            strategy_id=ref.id,
        )

    verdict = _cleared_verdict(
        ref.id,
        evidence_for=evidence_for,
        holdout=holdout,
        kpi=kpi,
        precision=precision,
        support_threshold=support_threshold,
        adopting=True,
    )

    with conn.transaction():
        _swap(
            conn,
            strategy_id=incumbent_id,
            to_status=STATUS_SUPERSEDED,
            from_status=STATUS_ACTIVE,
        )
        _swap(
            conn,
            strategy_id=ref.id,
            to_status=STATUS_ACTIVE,
            from_status=STATUS_CHALLENGER,
            parent_version_id=incumbent_id,
            set_parent=True,
        )
        log_event(
            conn,
            EVENT_PROMOTED,
            strategy_id=ref.id,
            superseded_id=incumbent_id,
            asset_id=ref.asset_id,
            channel_id=ref.channel_id,
            level=ref.level,
            version=ref.version,
            kpi=verdict.kpi,
            n_obs=verdict.n_obs,
            observed_halfwidth=verdict.observed_halfwidth,
            target_halfwidth=verdict.target_halfwidth,
            prior_source=verdict.prior_source,
            # The sets, on the record. `evidence_refs` keeps meaning research
            # findings -- two id spaces in one column would make the provenance
            # of a citation unanswerable -- so the publications that decided
            # this change live here, where they can still be audited.
            holdout_publication_ids=list(holdout),
            motivating_publication_ids=list(motivating),
        )
    return incumbent_id


def demote_strategy(
    conn: Any,
    *,
    strategy_id: int,
    motivating_publication_ids: list[int] | tuple[int, ...],
    holdout_publication_ids: list[int] | tuple[int, ...],
    evidence_for: EvidenceFor,
    kpi: str,
    precision: tuple[float, float] | None = None,
    support_threshold: float | None = None,
    now: dt.datetime | None = None,
) -> int:
    """
    Retire an active strategy on the SAME threshold that promotes one.

    The mirror image of `promote_challenger`, and deliberately so: REQ-023 says
    asymmetry "biases the system toward accumulating bad changes", which is the
    failure where every proposal is easy to adopt and hard to withdraw, so the
    strategy in force drifts steadily away from what the evidence supports.

    Both directions pass through `_cleared_verdict`, which calls
    `evidence_verdict` once. There is no second threshold in this file to be
    kinder.

    The active row goes to `superseded` and its PARENT returns to `active`.
    Requires a walkable, superseded parent and refuses without one: demoting the
    only strategy at a level would leave that level ungoverned, which is not a
    smaller change than the one being withdrawn -- it is a larger one.
    """
    motivating = tuple(int(value) for value in motivating_publication_ids)
    holdout = tuple(int(value) for value in holdout_publication_ids)

    ref = _read(conn, strategy_id)
    _require_status(ref, STATUS_ACTIVE)
    _require_disjoint(ref.id, motivating, holdout)
    _require_not_frozen(conn, ref, now)

    successor = _reinstatable_parent(conn, ref, verb="demote")

    verdict = _cleared_verdict(
        ref.id,
        evidence_for=evidence_for,
        holdout=holdout,
        kpi=kpi,
        precision=precision,
        support_threshold=support_threshold,
        adopting=False,
    )

    with conn.transaction():
        _swap(
            conn,
            strategy_id=ref.id,
            to_status=STATUS_SUPERSEDED,
            from_status=STATUS_ACTIVE,
        )
        _swap(
            conn,
            strategy_id=successor.id,
            to_status=STATUS_ACTIVE,
            from_status=STATUS_SUPERSEDED,
        )
        log_event(
            conn,
            EVENT_DEMOTED,
            strategy_id=ref.id,
            reinstated_id=successor.id,
            asset_id=ref.asset_id,
            channel_id=ref.channel_id,
            level=ref.level,
            version=ref.version,
            kpi=verdict.kpi,
            n_obs=verdict.n_obs,
            observed_halfwidth=verdict.observed_halfwidth,
            target_halfwidth=verdict.target_halfwidth,
            holdout_publication_ids=list(holdout),
            motivating_publication_ids=list(motivating),
        )
    return successor.id


def _reinstatable_parent(
    conn: Any, ref: _StrategyRef, *, verb: str
) -> _StrategyRef:
    """
    The superseded parent this row would hand control back to. Refuses by name.

    Walks `parent_version_id` exactly one hop. Not a recursive walk: the row
    this one replaced is the row it hands back to, and skipping past a parent
    that is not reinstatable to find an older one that is would reinstate a
    strategy that was already withdrawn for its own reasons.
    """
    if ref.parent_version_id is None:
        raise PromotionRefused(
            f"cannot {verb} strategy {ref.id}: it has no parent_version_id, so "
            f"there is no prior version to hand control back to. Restoring "
            f"nothing would leave the {ref.level!r} level with no active "
            f"strategy at all, which is a larger change than the one being "
            f"withdrawn.",
            reason="no_parent",
            strategy_id=ref.id,
        )
    parent = _read(conn, ref.parent_version_id)
    if parent.status != STATUS_SUPERSEDED:
        raise PromotionRefused(
            f"cannot {verb} strategy {ref.id}: its parent {parent.id} has "
            f"status {parent.status!r}, not {STATUS_SUPERSEDED!r}. Only the row "
            f"this one superseded can be handed control back, and a parent in "
            f"any other state was not that row.",
            reason="parent_not_superseded",
            strategy_id=ref.id,
        )
    if parent.evidence_ref_count < 1:
        raise PromotionRefused(
            f"cannot {verb} strategy {ref.id}: its parent {parent.id} carries "
            f"no evidence_refs, and `strategies_active_needs_evidence` refuses "
            f"an active row without them. A named refusal rather than a raw "
            f"constraint error inside a stage transaction.",
            reason="parent_has_no_evidence",
            strategy_id=ref.id,
        )
    return parent


def rollback_strategy(conn: Any, *, strategy_id: int) -> int:
    """
    Restore the prior version. TWO STATUS FLIPS AND AN EVENT. Returns its id.

    REQ-023 criterion 3, and the contract is stated as a prohibition because
    that is the form it can be checked in: **nothing in this function computes
    anything.** No evidence verdict, no posterior, no playbook read, no KPI, no
    arithmetic beyond a rowcount comparison. `strategy/promotion.py` imports
    neither `statistics` nor `math`, so there is nothing in scope to compute
    with even by accident.

    That is what "a data operation, not a re-derivation" means, and it is not a
    stylistic preference. A rollback that recomputed the state it was restoring
    would be a strategy CHANGE wearing the word "restore": it could land on the
    same values by a different route, and afterwards no count of rows could say
    which had happened. So `tests/test_strategy_promotion.py` asserts the ROUTE
    -- the statements actually executed, and their order -- alongside the values,
    and counts `posteriors` and `playbook` before and after to prove no belief
    moved while this ran.

    Deliberately UNGATED by evidence. Undoing a change is not itself a change
    requiring the threshold: requiring evidence to withdraw something would be
    the asymmetry REQ-023 forbids, pointed the other way, and it would mean a
    bad promotion could not be reversed until enough posts had been damaged by
    it to clear a bar.

    Also deliberately ungated by the FREEZE. A freeze stops the system making
    NEW attributions from a shifted platform; it must not trap the system inside
    a change it already regrets. Withdrawing to a known prior version is the
    safe direction under uncertainty, which is exactly what a freeze means.
    """
    ref = _read(conn, strategy_id)
    _require_status(ref, STATUS_ACTIVE)
    parent = _reinstatable_parent(conn, ref, verb="roll back")

    with conn.transaction():
        _swap(
            conn,
            strategy_id=ref.id,
            to_status=STATUS_ROLLED_BACK,
            from_status=STATUS_ACTIVE,
        )
        _swap(
            conn,
            strategy_id=parent.id,
            to_status=STATUS_ACTIVE,
            from_status=STATUS_SUPERSEDED,
        )
        log_event(
            conn,
            EVENT_ROLLED_BACK,
            strategy_id=ref.id,
            restored_id=parent.id,
            asset_id=ref.asset_id,
            channel_id=ref.channel_id,
            level=ref.level,
            version=ref.version,
            restored_version=parent.version,
        )
    return parent.id


def rollback_rate(
    conn: Any,
    *,
    since: dt.datetime,
    until: dt.datetime | None = None,
) -> RollbackRate:
    """
    REQ-023's health metric: rollbacks over promotions in a window.

    Read in the direction the requirement states, which inverts the obvious
    intuition -- "near-zero means the bar is too high to ever learn". A proposal
    process that never has to undo anything is not careful, it is idle.

    Raises `RollbackRateUnmeasurable` when the window holds no promotions. Zero
    promotions is not a rate of zero; it is the absence of a denominator, and
    `PoolingUnmeasurable`'s precedent says a degenerate input gets a typed
    refusal rather than a confident number.

    Reads `events`. That is a deliberate exception to D-43/CR-01 and the reason
    is the shape of the question rather than convenience: `strategies` cannot
    answer it. A row promoted, rolled back and promoted again carries one
    status, and how many promotions were ATTEMPTED has no column anywhere. The
    rule D-43 protects is about a DETECTOR trusting its own bookkeeping to
    decide something; nothing in this repository branches on this figure.
    """
    if until is None:
        # THE DEFAULT UPPER BOUND COMES FROM THE DATABASE, NOT FROM THIS
        # PROCESS. `events.ts` is `DEFAULT now()`, stamped by the server, so a
        # bound read from the client's wall clock compares two different
        # clocks. Any offset between them silently truncates the window by that
        # offset -- and it truncates the NEWEST rows, the ones a caller asking
        # "what has happened lately" most needs, while leaving older rows in
        # place so the result still looks plausible.
        #
        # Measured, not theorised: with the operator's machine 0.39s behind the
        # Supabase server, `test_rollback_rate_reads_rollbacks_over_promotions`
        # reported promotions=2, rollbacks=0 -- the rollback row present and
        # correct, its ts 0.06s ABOVE a client-stamped `until`. The counters had
        # been read on two clocks since this function was written; only the
        # drift was new, which is why no code change is anywhere near the
        # regression window.
        #
        # This is the invariant `_rollback_health` already documents and already
        # reports to the operator ("closes on the database clock, the same frame
        # events.ts is written in"). Its `since` is `pipeline_runs.started_at`,
        # also server-stamped, so taking `until` from here puts BOTH ends of the
        # window in one frame.
        #
        # `clock_timestamp()`, not `now()`: `now()` is transaction-START time,
        # so a caller who ever wrapped this read in `conn.transaction()` would
        # get a bound frozen at the top of their transaction and re-introduce
        # the same truncation by a different route.
        until = conn.execute("SELECT clock_timestamp()").fetchone()[0]
    rows = conn.execute(
        "SELECT category, count(*) FROM events "
        " WHERE category = ANY(%s) AND ts >= %s AND ts < %s "
        " GROUP BY category",
        ([EVENT_PROMOTED, EVENT_DEMOTED, EVENT_ROLLED_BACK], since, until),
    ).fetchall()
    counts = {str(category): int(count) for category, count in rows}

    promotions = counts.get(EVENT_PROMOTED, 0)
    rollbacks = counts.get(EVENT_ROLLED_BACK, 0)
    demotions = counts.get(EVENT_DEMOTED, 0)
    if promotions == 0:
        raise RollbackRateUnmeasurable(
            f"no {EVENT_PROMOTED} events between {since.isoformat()} and "
            f"{until.isoformat()}, so there is no rollback RATE -- there is no "
            f"denominator. {rollbacks} rollback(s) were recorded. Reporting "
            f"0.0 here would read as a healthy proposal process, which is the "
            f"exact misreading REQ-023's 'near-zero means the bar is too high "
            f"to ever learn' warns about."
        )
    return RollbackRate(
        promotions=promotions,
        rollbacks=rollbacks,
        demotions=demotions,
        rate=rollbacks / promotions,
        window_start=since,
        window_end=until,
    )
