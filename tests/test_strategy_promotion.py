"""
REQ-023: promote, demote, roll back, count -- and assert the ROUTE, not the values.

EVERY ROW HERE IS CONSTRUCTED, AND SO IS EVERY PIECE OF EVIDENCE
------------------------------------------------------------------
Production holds zero `post_scores` rows, zero `posteriors` rows and zero
`metrics_timeseries` rows (re-verified 2026-09-07), and both live runs of Phase
5's cascade were correctly blocked by the critique -- so **no strategy has ever
been promoted by this system**. Every `strategies` row below was written by
`constructed_lineage`, and every evidence verdict comes from
`constructed_evidence`, which invents a Beta posterior from a set of publication
ids the test chose. Nothing here is a measurement.

Criterion 1's full sentence -- a REAL strategy change driven by MEASURED KPI
data -- is therefore NOT closed by this file and is not claimed to be. What is
closed is the mechanism: the gate order, the disjointness refusal, the symmetry,
the CAS discipline, and rollback's route.

THE LESSON THIS FILE IS BUILT AROUND
--------------------------------------
06-03 shipped a REQ-012 proof asserting that a quota's count, its committed item
count and its slot INDICES were byte-identical with and without a maximally
confident bandit, at five slot counts, permuted both ways. A mutation that
consulted the bandit BEFORE fixing the quota left all five green, because "the
numeric result of a reordering is the same numbers".

Rollback is the same shape and worse. A rollback that restored the right VALUES
by re-deriving them rather than by flipping two statuses produces a database
indistinguishable from a correct one, and every count-based assertion stays
green. So `test_rollback_is_two_status_flips_and_an_event_and_nothing_else`
records the STATEMENTS -- what ran, against what, in what order -- and the
value assertions sit beside it rather than instead of it.
"""

from __future__ import annotations

import ast
import dataclasses
import datetime as dt
import json
import pathlib
from typing import Any

import pytest

from config import settings

from config.settings import EvidencePrecisionNotSet, PlaybookRuleThresholdNotSet
from db.client import log_event
from learning.evidence import own_evidence
from learning.posteriors import PosteriorRecord
from learning.step_change import record_freeze
from strategy.promotion import (
    EVENT_DEMOTED,
    EVENT_PROMOTED,
    EVENT_ROLLED_BACK,
    PromotionRefused,
    RollbackRateUnmeasurable,
    demote_strategy,
    promote_challenger,
    rollback_rate,
    rollback_strategy,
)
from tests.test_step_change import (
    METRIC,
    SERIES_NOW,
    StatementRecorder,
    TEST_FREEZE_CYCLES,
    TEST_SENSITIVITY,
    broken_channel,
    detect_step_changes,
    verdict_for,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]

#: TEST-SCOPED precision target: `(credible_level, target_halfwidth)`.
#: `evidence_thresholds` is `{}` on disk and `get_evidence_precision` refuses, so
#: every verdict in this file is computed under a number the TEST supplied. A
#: test that inherited the production value would be proving the configuration
#: rather than the rule -- the convention Phase 5 set and 06-02 kept.
TEST_PRECISION = (0.90, 0.15)

#: TEST-SCOPED support bar, the second of promotion's two numbers.
#: `playbook_rule_threshold` is null on disk and refuses; REQ-006's "~80%" is a
#: TARGET and writing 0.80 into production code would turn an approximation into
#: a boundary later work cites as exact. This is a test's number, not a
#: recommendation.
TEST_SUPPORT_THRESHOLD = 0.80

#: The KPI the constructed verdicts are about. A string, not a measurement.
TEST_KPI = "percentile_rank"

#: Publication ids the constructed evidence treats as SUCCESSES and FAILURES.
#: Plain integers -- no `publications` row is needed, because the evidence SEAM
#: is what turns ids into a belief and this file supplies that seam.
SUCCESS_IDS = frozenset(range(1000, 1100))
FAILURE_IDS = frozenset(range(2000, 2100))


# ---------------------------------------------------------------------------
# Construction helpers
# ---------------------------------------------------------------------------


def constructed_evidence(ids: tuple[int, ...]):
    """
    Turn a set of publication ids into OWN evidence. CONSTRUCTED, deliberately.

    Every id in `SUCCESS_IDS` is one success and every id in `FAILURE_IDS` is one
    failure, so the ARITHMETIC depends on WHICH ids arrive. That is what makes
    "the held-out set decides" checkable rather than merely assertable: a
    mutation that validated on the UNION of the two sets would be handed a
    different multiset, would get a different interval and a different posterior,
    and the test that says so goes red.

    Built through `own_evidence()`, the one place the prior is subtracted, so
    what reaches the gate is `OwnEvidence` and not a blended posterior -- the
    construction token in `learning/evidence.py` makes any other route a
    `TypeError` rather than a plausible wrong number.
    """
    successes = sum(1 for value in ids if value in SUCCESS_IDS)
    failures = sum(1 for value in ids if value in FAILURE_IDS)
    unknown = len(ids) - successes - failures
    assert unknown == 0, f"constructed_evidence got unclassified ids: {ids}"
    return own_evidence(
        PosteriorRecord(
            id=0,
            scope="channel",
            attribute="hook_type",
            value="direct_question",
            alpha=1.0 + successes,
            beta=1.0 + failures,
            n_obs=successes + failures,
            prior_source="uninformative",
            prior_alpha=1.0,
            prior_beta=1.0,
        )
    )


class RecordingEvidence:
    """
    `constructed_evidence` with a memory of exactly which ids it was handed.

    The route assertion for REQ-023's held-out clause. "Validation used the
    held-out set" is a claim about an ARGUMENT, and no assertion about the
    resulting verdict can see it -- two different sets can produce the same
    answer, which is precisely the trap 06-03's survivor sprang.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[int, ...]] = []

    def __call__(self, ids: tuple[int, ...]):
        self.calls.append(tuple(ids))
        return constructed_evidence(ids)


# The four constructed sets, with the numbers they produce under TEST_PRECISION
# and TEST_SUPPORT_THRESHOLD measured rather than asserted from memory:
#
#   strong_holdout   60 successes   mean 0.9839  half-width 0.0235  ADOPT
#   failing_holdout  60 failures    mean 0.0161  half-width 0.0235  WITHDRAW
#   thin_holdout      6S + 6F       mean 0.5000  half-width 0.2130  INSUFFICIENT
#   union of thin + union_motivation (30S + 6F)
#                                   mean 0.8158  half-width 0.1014  ADOPT
#
# The last line is the whole point of `union_motivation`: it exists so that a
# gate validating on the UNION of motivating and held-out data would CLEAR where
# the held-out set alone refuses. Without it, mutation (d) would be invisible.


def strong_holdout() -> tuple[int, ...]:
    """60 consistent successes: sufficient AND above the support bar."""
    return tuple(range(1000, 1060))


def failing_holdout() -> tuple[int, ...]:
    """60 consistent failures: equally sufficient, and BELOW the support bar."""
    return tuple(range(2000, 2060))


def thin_holdout() -> tuple[int, ...]:
    """6 successes and 6 failures: too wide an interval to act on at all."""
    return tuple(range(1060, 1066)) + tuple(range(2060, 2066))


def union_motivation() -> tuple[int, ...]:
    """24 successes, disjoint from `thin_holdout`. See the table above."""
    return tuple(range(1066, 1090))


def default_motivation() -> tuple[int, ...]:
    """A motivating set disjoint from every holdout above."""
    return tuple(range(1090, 1100)) + tuple(range(2090, 2100))


def constructed_asset(conn: Any, *, slug: str = "constructed-promotion") -> int:
    return int(
        conn.execute(
            "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) "
            "ON CONFLICT (slug) DO UPDATE SET name = EXCLUDED.name RETURNING id",
            (slug, "Constructed Promotion Asset", "active"),
        ).fetchone()[0]
    )


def constructed_channel(conn: Any, asset_id: int, *, handle: str = "@promo") -> int:
    return int(
        conn.execute(
            "INSERT INTO channels (asset_id, platform, handle, status) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (asset_id, "tiktok", handle, "active"),
        ).fetchone()[0]
    )


def constructed_strategy(
    conn: Any,
    *,
    asset_id: int,
    channel_id: int | None,
    version: int,
    status: str,
    parent_version_id: int | None = None,
    evidence_refs: list[int] | None = None,
    level: str = "channel",
) -> int:
    """
    One `strategies` row, written directly. CONSTRUCTED, not cascade output.

    Direct SQL rather than `insert_strategy` on purpose: this file is about the
    STATUS MACHINE, and routing through the cascade's writer would drag in a
    validated `StrategyOutput` and a version counter that have nothing to do
    with what is being asserted, while making the starting state harder to read.
    """
    refs = [1] if evidence_refs is None else evidence_refs
    return int(
        conn.execute(
            "INSERT INTO strategies "
            "(asset_id, channel_id, level, version, parent_version_id, "
            " constraints_json, hypotheses_json, status, created_by_agent, "
            " evidence_refs) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (
                asset_id,
                channel_id,
                level,
                version,
                parent_version_id,
                json.dumps({"posts_per_week": 5}),
                json.dumps([]),
                status,
                "constructed",
                json.dumps(refs),
            ),
        ).fetchone()[0]
    )


class Lineage:
    """An incumbent and a challenger against it, on one constructed channel."""

    def __init__(self, conn: Any, *, slug: str, handle: str) -> None:
        self.asset_id = constructed_asset(conn, slug=slug)
        self.channel_id = constructed_channel(conn, self.asset_id, handle=handle)
        self.incumbent_id = constructed_strategy(
            conn,
            asset_id=self.asset_id,
            channel_id=self.channel_id,
            version=1,
            status="active",
        )
        self.challenger_id = constructed_strategy(
            conn,
            asset_id=self.asset_id,
            channel_id=self.channel_id,
            version=2,
            status="challenger",
        )


def constructed_lineage(
    conn: Any, *, slug: str = "constructed-promotion", handle: str = "@promo"
) -> Lineage:
    return Lineage(conn, slug=slug, handle=handle)


def status_of(conn: Any, strategy_id: int) -> str:
    return str(
        conn.execute(
            "SELECT status FROM strategies WHERE id = %s", (strategy_id,)
        ).fetchone()[0]
    )


def parent_of(conn: Any, strategy_id: int) -> int | None:
    row = conn.execute(
        "SELECT parent_version_id FROM strategies WHERE id = %s", (strategy_id,)
    ).fetchone()[0]
    return None if row is None else int(row)


def event_count(conn: Any, category: str) -> int:
    return int(
        conn.execute(
            "SELECT count(*) FROM events WHERE category = %s", (category,)
        ).fetchone()[0]
    )


def belief_counts(conn: Any) -> dict[str, int]:
    """
    Row counts for every table a rollback must not touch.

    `SELECT count(*)` deliberately: `tests/test_playbook_writer.py`'s rule R
    exempts counts and ids by design, and its own limit test pins that exemption
    so this file does not have to route around a scan to count a table.
    """
    return {
        table: int(
            conn.execute("SELECT count(*) FROM " + table).fetchone()[0]  # noqa: S608
        )
        for table in ("posteriors", "playbook", "post_scores", "metrics_timeseries")
    }


def promote(
    conn: Any,
    lineage: Lineage,
    *,
    evidence_for=constructed_evidence,
    holdout=None,
    motivating=None,
    now: dt.datetime | None = None,
) -> int:
    """One promotion under the test-scoped numbers. Both supplied EXPLICITLY."""
    return promote_challenger(
        conn,
        challenger_id=lineage.challenger_id,
        motivating_publication_ids=(
            default_motivation() if motivating is None else motivating
        ),
        holdout_publication_ids=strong_holdout() if holdout is None else holdout,
        evidence_for=evidence_for,
        kpi=TEST_KPI,
        precision=TEST_PRECISION,
        support_threshold=TEST_SUPPORT_THRESHOLD,
        now=now,
    )


def demote(
    conn: Any,
    strategy_id: int,
    *,
    evidence_for=constructed_evidence,
    holdout=None,
    motivating=None,
    now: dt.datetime | None = None,
) -> int:
    """
    One demotion under the SAME two test-scoped numbers promotion used.

    Same `TEST_PRECISION`, same `TEST_SUPPORT_THRESHOLD`, passed from the same
    module constants -- so if the two directions ever stopped agreeing it would
    be because the CODE disagreed, not because the tests fed them different
    bars.
    """
    return demote_strategy(
        conn,
        strategy_id=strategy_id,
        motivating_publication_ids=(
            default_motivation() if motivating is None else motivating
        ),
        holdout_publication_ids=failing_holdout() if holdout is None else holdout,
        evidence_for=evidence_for,
        kpi=TEST_KPI,
        precision=TEST_PRECISION,
        support_threshold=TEST_SUPPORT_THRESHOLD,
        now=now,
    )


def make_active_with_superseded_parent(conn: Any, lineage: Lineage) -> None:
    """Put a lineage into the post-promotion shape without running promotion."""
    conn.execute(
        "UPDATE strategies SET parent_version_id = %s WHERE id = %s",
        (lineage.incumbent_id, lineage.challenger_id),
    )
    conn.execute(
        "UPDATE strategies SET status = 'superseded' WHERE id = %s",
        (lineage.incumbent_id,),
    )
    conn.execute(
        "UPDATE strategies SET status = 'active' WHERE id = %s",
        (lineage.challenger_id,),
    )


def freeze_the_channel(conn: Any, channel_id: int, *, slug: str) -> int:
    """
    Put a real, unexpired freeze on one channel.

    Written through `record_freeze` from a real `detect_step_changes` verdict
    rather than by INSERTing a row: the wiring being proven is promotion against
    the FREEZE MODULE, and a hand-written row would prove promotion against a
    row shape instead.

    `channel_ids` is passed explicitly to the detector because the lineage's own
    channel has no metrics series at all, and a whole-database scan would refuse
    it as unmeasurable -- correctly, and for reasons that have nothing to do
    with what is being tested here.
    """
    _, broken_id = broken_channel(conn, slug=slug)
    verdict = verdict_for(
        detect_step_changes(
            conn,
            metric_name=METRIC,
            channel_ids=[broken_id],
            sensitivity=TEST_SENSITIVITY,
            now=SERIES_NOW,
        ),
        broken_id,
    )
    return record_freeze(
        conn,
        verdict=dataclasses.replace(verdict, channel_id=channel_id),
        freeze_cycles=TEST_FREEZE_CYCLES,
        now=SERIES_NOW,
    )


# ---------------------------------------------------------------------------
# 1. Promotion: the change door
# ---------------------------------------------------------------------------


def test_a_cleared_challenger_replaces_the_incumbent_and_chains_to_it(
    clean_b5_tables,
):
    """
    The happy path, read back from the DATABASE rather than from a return value.

    Four things at once, and each has been a separate bug in some system: the
    incumbent is superseded, the challenger is active, the challenger's
    `parent_version_id` points at the row it replaced (REQ-027's walkable chain,
    and what `rollback_strategy` later walks), and a `strategy.promoted` event
    exists.
    """
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)

    superseded = promote(conn, lineage)

    assert superseded == lineage.incumbent_id
    assert status_of(conn, lineage.incumbent_id) == "superseded"
    assert status_of(conn, lineage.challenger_id) == "active"
    assert parent_of(conn, lineage.challenger_id) == lineage.incumbent_id
    assert event_count(conn, EVENT_PROMOTED) == 1


def test_promotion_refuses_when_the_holdout_overlaps_the_motivating_set(
    clean_b5_tables,
):
    """
    REQ-023's held-out clause, refused BY NAME on a SINGLE shared id.

    One id, not a majority. And the refusal lands before any evidence math runs,
    which the recorder proves: the seam is never called at all. Deduplicating
    the overlap and continuing would let a caller that passed the same set twice
    validate a change on its own motivation and get an answer that looks fine.
    """
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)
    recorder = RecordingEvidence()
    shared = strong_holdout()[0]

    with pytest.raises(PromotionRefused) as caught:
        promote(
            conn,
            lineage,
            evidence_for=recorder,
            holdout=strong_holdout(),
            motivating=default_motivation() + (shared,),
        )

    assert caught.value.reason == "overlapping_validation_set"
    assert str(shared) in str(caught.value)
    assert recorder.calls == [], (
        "the evidence seam was consulted despite an overlapping validation set; "
        "the disjointness refusal must land before any evidence math runs"
    )
    assert status_of(conn, lineage.incumbent_id) == "active"
    assert status_of(conn, lineage.challenger_id) == "challenger"


def test_promotion_refuses_an_empty_holdout(clean_b5_tables):
    """An empty holdout is not a lenient validation. It is no validation."""
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)
    with pytest.raises(PromotionRefused) as caught:
        promote(conn, lineage, holdout=())
    assert caught.value.reason == "no_holdout"


def test_promotion_refuses_under_evidenced_and_names_the_gap(clean_b5_tables):
    """
    REQ-005 at the promotion gate. Refuses, and the refusal is auditable.

    The message carries the observed half-width, the target and `n_obs` rather
    than the word "insufficient" -- `EvidenceInsufficient`'s own reasoning, which
    this refusal inherits: a refusal nobody can audit afterwards is a refusal
    that gets relaxed by whoever next finds it inconvenient.
    """
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)

    with pytest.raises(PromotionRefused) as caught:
        promote(conn, lineage, holdout=thin_holdout())

    assert caught.value.reason == "insufficient_evidence"
    message = str(caught.value)
    assert "half-width" in message
    assert "0.2130" in message, message
    assert "0.1500" in message, message
    assert status_of(conn, lineage.challenger_id) == "challenger"
    assert status_of(conn, lineage.incumbent_id) == "active"


def test_sufficient_evidence_AGAINST_the_change_refuses_the_promotion(
    clean_b5_tables,
):
    """
    Sufficiency is not support, and a width rule cannot tell the difference.

    60 held-out posts that consistently FAILED produce a credible interval every
    bit as narrow as 60 that consistently succeeded -- half-width 0.0235 either
    way, measured. A gate reading only `evidence_verdict` would call that
    "enough evidence" and adopt a change our own held-out data had just refuted.
    THIS IS WHAT THE FIRST DRAFT OF `strategy/promotion.py` DID, and it is why
    `get_playbook_rule_threshold` is the gate's second number rather than a
    later plan's problem.
    """
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)

    with pytest.raises(PromotionRefused) as caught:
        promote(conn, lineage, holdout=failing_holdout())

    assert caught.value.reason == "unsupported"
    assert "0.0161" in str(caught.value), str(caught.value)
    assert status_of(conn, lineage.challenger_id) == "challenger"
    assert status_of(conn, lineage.incumbent_id) == "active"


def test_the_HELD_OUT_set_is_what_the_gate_is_handed(clean_b5_tables):
    """
    The ROUTE, recorded. Called exactly once, with the held-out ids and nothing else.

    A verdict-shaped assertion cannot see this. Two different sets can produce
    the same verdict, and a promotion validated on the union of motivating and
    held-out data would return an identical row state on a lucky day. Only the
    argument says which set decided.
    """
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)
    recorder = RecordingEvidence()
    holdout = strong_holdout()
    motivating = default_motivation()

    promote(
        conn, lineage, evidence_for=recorder, holdout=holdout, motivating=motivating
    )

    assert recorder.calls == [holdout], (
        f"the evidence gate was handed {recorder.calls}, not exactly the "
        f"held-out set once. REQ-023: validated on held-out data, never on the "
        f"posts that motivated the proposal"
    )
    assert set(recorder.calls[0]).isdisjoint(motivating)


def test_the_held_out_set_DECIDES_and_the_union_would_have_decided_otherwise(
    clean_b5_tables,
):
    """
    The behavioural half of the route, built so a UNION gives the opposite answer.

    Held-out alone is 6 successes and 6 failures -- half-width 0.2130, too wide
    to act on, so the promotion refuses. The motivating set is 24 consistent
    successes, and their union is 30 successes against 6 failures: half-width
    0.1014, posterior 0.8158, which CLEARS both bars. Every number here was
    measured, not estimated.

    So a gate validating on the union promotes and a gate validating on the
    held-out set refuses, on identical inputs. That is mutation (d) made
    visible; without `union_motivation` sized deliberately for it, validating on
    the union would have looked exactly like validating on the holdout.

    The second half runs the sets the other way round, so this is not a test
    that everything refuses.
    """
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)

    with pytest.raises(PromotionRefused) as caught:
        promote(
            conn, lineage, holdout=thin_holdout(), motivating=union_motivation()
        )
    assert caught.value.reason == "insufficient_evidence"
    assert status_of(conn, lineage.challenger_id) == "challenger"

    other = constructed_lineage(
        conn, slug="constructed-promotion-b", handle="@promo_b"
    )
    assert (
        promote(conn, other, holdout=strong_holdout(), motivating=default_motivation())
        == other.incumbent_id
    )
    assert status_of(conn, other.challenger_id) == "active"


def test_promotion_refuses_when_nothing_is_active_and_names_the_other_door(
    clean_b5_tables,
):
    """
    The two doors partition the space. Neither is a weaker copy of the other.

    With no incumbent this is a BOOTSTRAP, and `activate_strategy` owns it --
    REQ-005's boundary, stated in that function's own docstring. Promotion says
    so in the refusal rather than quietly doing the bootstrap's job on a
    different gate.
    """
    conn = clean_b5_tables
    asset_id = constructed_asset(conn)
    channel_id = constructed_channel(conn, asset_id)
    challenger_id = constructed_strategy(
        conn,
        asset_id=asset_id,
        channel_id=channel_id,
        version=1,
        status="challenger",
    )
    with pytest.raises(PromotionRefused) as caught:
        promote_challenger(
            conn,
            challenger_id=challenger_id,
            motivating_publication_ids=default_motivation(),
            holdout_publication_ids=strong_holdout(),
            evidence_for=constructed_evidence,
            kpi=TEST_KPI,
            precision=TEST_PRECISION,
            support_threshold=TEST_SUPPORT_THRESHOLD,
        )
    assert caught.value.reason == "no_incumbent"
    assert "activate_strategy" in str(caught.value)


def test_promotion_refuses_a_challenger_with_no_evidence_refs(clean_b5_tables):
    """
    `strategies_active_needs_evidence` as a NAMED refusal, not a raw constraint.

    `activate_strategy`'s stated reason, inherited: the CHECK would catch it
    anyway, but it would surface as a Postgres error inside a stage transaction,
    and an operator reading a dead letter needs "this challenger cites no
    research" rather than a constraint name.
    """
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)
    conn.execute(
        "UPDATE strategies SET evidence_refs = %s WHERE id = %s",
        (json.dumps([]), lineage.challenger_id),
    )
    with pytest.raises(PromotionRefused) as caught:
        promote(conn, lineage)
    assert caught.value.reason == "no_evidence"


def test_promotion_refuses_a_row_that_is_not_a_challenger(clean_b5_tables):
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)
    with pytest.raises(PromotionRefused) as caught:
        promote_challenger(
            conn,
            challenger_id=lineage.incumbent_id,
            motivating_publication_ids=default_motivation(),
            holdout_publication_ids=strong_holdout(),
            evidence_for=constructed_evidence,
            kpi=TEST_KPI,
            precision=TEST_PRECISION,
            support_threshold=TEST_SUPPORT_THRESHOLD,
        )
    assert caught.value.reason == "not_challenger"


def test_several_challengers_survive_one_of_them_being_promoted(clean_b5_tables):
    """
    REQ-023's multiple-candidates property, at the status level.

    The requirement's words: "multiple candidates stay alive rather than one
    evolving state (the GEPA Pareto-frontier property that prevents collapse
    into a single brittle overfit prompt)". So promoting one challenger must not
    delete, supersede or otherwise disturb its rivals -- they remain challengers
    against the NEW incumbent, which is what keeps a frontier rather than a
    lineage.
    """
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)
    rivals = [
        constructed_strategy(
            conn,
            asset_id=lineage.asset_id,
            channel_id=lineage.channel_id,
            version=version,
            status="challenger",
        )
        for version in (3, 4)
    ]

    promote(conn, lineage)

    assert status_of(conn, lineage.challenger_id) == "active"
    for rival in rivals:
        assert status_of(conn, rival) == "challenger", (
            f"rival challenger {rival} was disturbed by an unrelated promotion; "
            f"REQ-023 keeps multiple candidates alive"
        )
        assert parent_of(conn, rival) is None


# ---------------------------------------------------------------------------
# 2. The symmetry is an IMPORT, not two numbers agreeing
# ---------------------------------------------------------------------------


def test_promotion_and_demotion_both_route_through_the_one_threshold_symbol(
    clean_b5_tables, monkeypatch,
):
    """
    The structural assertion. Patch the SYMBOL; both functions must go through it.

    Mutation (b) gives demotion its own inline threshold, equal in VALUE to
    promotion's. Behaviour is then identical and every behavioural test stays
    green -- which is the entire point of asserting the import instead. Here the
    patched symbol raises a sentinel, so a demotion that stopped calling it
    would not raise and this goes red.
    """
    conn = clean_b5_tables

    class Sentinel(Exception):
        pass

    calls: list[str] = []

    def refusing_verdict(evidence, *, kpi, precision=None):
        calls.append(kpi)
        raise Sentinel("the one threshold symbol was consulted")

    import strategy.promotion as promotion_module

    monkeypatch.setattr(promotion_module, "evidence_verdict", refusing_verdict)

    promoting = constructed_lineage(conn, slug="constructed-sym-a", handle="@sym_a")
    with pytest.raises(Sentinel):
        promote(conn, promoting)

    demoting = constructed_lineage(conn, slug="constructed-sym-b", handle="@sym_b")
    make_active_with_superseded_parent(conn, demoting)
    with pytest.raises(Sentinel):
        demote(conn, demoting.challenger_id)

    assert calls == [TEST_KPI, TEST_KPI], (
        f"the one threshold symbol was consulted {len(calls)} time(s) across a "
        f"promotion and a demotion; REQ-023's symmetry requires both"
    )


def test_the_module_imports_exactly_one_threshold_symbol_and_both_paths_reach_it():
    """
    The same claim by AST, so it holds even if a future test stops patching.

    Two assertions the runtime one cannot make: that the symbol is imported FROM
    `learning.evidence` (not redefined locally with the same name), and that
    `strategy/promotion.py` reaches it through exactly ONE call site -- so
    "promotion and demotion consult the same rule" is a property of the file
    rather than of two call sites that agree today.
    """
    source = (REPO_ROOT / "strategy" / "promotion.py").read_text(encoding="utf-8")
    tree = ast.parse(source)

    imported_from = [
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and any(alias.name == "evidence_verdict" for alias in node.names)
    ]
    assert imported_from == ["learning.evidence"], imported_from

    call_sites = [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and getattr(node.func, "id", getattr(node.func, "attr", ""))
        == "evidence_verdict"
    ]
    assert len(call_sites) == 1, (
        f"evidence_verdict is called at {call_sites}; REQ-023's symmetry is "
        f"verifiable only when there is ONE thing to point at, and a second "
        f"call site is where a kinder copy of the rule starts"
    )

    support_sites = [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and getattr(node.func, "id", getattr(node.func, "attr", ""))
        == "get_playbook_rule_threshold"
    ]
    assert len(support_sites) == 1, (
        f"the support bar is resolved at {support_sites}; promotion's SECOND "
        f"number needs the same one-place treatment as its first"
    )

    reaching = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef)
        and any(
            getattr(inner.func, "id", getattr(inner.func, "attr", ""))
            == "_cleared_verdict"
            for inner in ast.walk(node)
            if isinstance(inner, ast.Call)
        )
    }
    assert reaching == {"promote_challenger", "demote_strategy"}, reaching


def test_evidence_that_clears_a_promotion_also_clears_a_demotion(clean_b5_tables):
    """
    The behavioural half of the symmetry: the same bar, both directions.

    The two held-out sets are deliberately the SAME SIZE and equally unanimous --
    60 observations each -- so their sufficiency half-widths are IDENTICAL
    (0.0235, measured) and the only thing that differs is which side of the
    support bar the posterior falls on. That is REQ-023's "demoted on the same
    evidence threshold that promoted it" as an experiment rather than a claim.

    Not a substitute for the structural test above -- two inline thresholds with
    the same value would satisfy this, and REQ-023's whole concern is the day
    they drift apart -- but a structural test alone would pass over a symbol that
    both call and neither respects.
    """
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)
    promote(conn, lineage)
    assert status_of(conn, lineage.challenger_id) == "active"

    reinstated = demote(conn, lineage.challenger_id)

    assert reinstated == lineage.incumbent_id
    assert status_of(conn, lineage.challenger_id) == "superseded"
    assert status_of(conn, lineage.incumbent_id) == "active"
    assert event_count(conn, EVENT_DEMOTED) == 1


def test_demotion_refuses_under_evidenced_on_the_same_bar(clean_b5_tables):
    """
    A thin holdout does not demote either. A single bad month is not a verdict.

    REQ-005's "a single bad post never triggers a rewrite", pointed at the undo
    direction -- which is the direction it is easiest to forget, because
    withdrawing a change feels like the cautious option and is not.
    """
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)
    promote(conn, lineage)
    with pytest.raises(PromotionRefused) as caught:
        demote(conn, lineage.challenger_id, holdout=thin_holdout())
    assert caught.value.reason == "insufficient_evidence"
    assert status_of(conn, lineage.challenger_id) == "active"


def test_demotion_refuses_a_strategy_its_own_evidence_still_supports(
    clean_b5_tables,
):
    """
    The mirror of the unsupported-promotion test, and the other half of symmetry.

    Withdrawing a strategy whose held-out posterior is still above the bar is
    not caution, it is churn -- and a demotion path that allowed it would let
    anything be withdrawn on sufficient evidence of anything, which is the
    asymmetry REQ-023 forbids pointing the other way.
    """
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)
    promote(conn, lineage)
    with pytest.raises(PromotionRefused) as caught:
        demote(
            conn,
            lineage.challenger_id,
            holdout=strong_holdout(),
            motivating=failing_holdout(),
        )
    assert caught.value.reason == "still_supported"
    assert status_of(conn, lineage.challenger_id) == "active"


def test_demotion_refuses_when_it_would_leave_the_level_ungoverned(
    clean_b5_tables,
):
    """
    Withdrawing the only strategy is a bigger change than the one being withdrawn.

    An active row with no reinstatable parent has nothing to hand control back
    to, and a level with no active strategy is not a safe resting state.
    """
    conn = clean_b5_tables
    asset_id = constructed_asset(conn)
    channel_id = constructed_channel(conn, asset_id)
    only = constructed_strategy(
        conn, asset_id=asset_id, channel_id=channel_id, version=1, status="active"
    )
    with pytest.raises(PromotionRefused) as caught:
        demote(conn, only)
    assert caught.value.reason == "no_parent"
    assert status_of(conn, only) == "active"


def _unset(monkeypatch, key, value=None):
    """
    Put ONE governance key back in its unset state for this test.

    Injected rather than read off disk, since 2026-09-19: the operator ratified
    the whole governance layer that day and every test reaching a refusal by
    finding a null file went red at once. The fail-closed behaviour has not
    changed and has not stopped mattering -- a number can be cleared, and a
    fresh deployment starts with none of them set.

    Patching the parsed cache is enough on these paths: none of them launches a
    pipeline stage, and a stage launch is what re-reads the file (via
    `get_spend_cap(refresh=True)`) and would discard the patch.
    """
    settings.load_invariants(refresh=True)
    patched = dict(settings.load_invariants())
    patched[key] = value
    monkeypatch.setattr(settings, "_cache", patched)


def test_both_directions_refuse_while_the_support_bar_is_unset(
    clean_b5_tables, monkeypatch
):
    """
    The PRODUCTION path with no support bar configured.

    Called with no explicit bar, which is what a production caller would do.
    REQ-006's "~80%" is a target and an unset bar is not a bar of zero -- which
    would make every sufficiently-evidenced proposal supported, in both
    directions at once.

    The null is injected; the operator set `playbook_rule_threshold` to 0.8 on
    2026-09-19.
    """
    conn = clean_b5_tables
    _unset(monkeypatch, "playbook_rule_threshold")
    lineage = constructed_lineage(conn)
    with pytest.raises(PlaybookRuleThresholdNotSet):
        promote_challenger(
            conn,
            challenger_id=lineage.challenger_id,
            motivating_publication_ids=default_motivation(),
            holdout_publication_ids=strong_holdout(),
            evidence_for=constructed_evidence,
            kpi=TEST_KPI,
            precision=TEST_PRECISION,
        )
    assert status_of(conn, lineage.challenger_id) == "challenger"

    make_active_with_superseded_parent(conn, lineage)
    with pytest.raises(PlaybookRuleThresholdNotSet):
        demote_strategy(
            conn,
            strategy_id=lineage.challenger_id,
            motivating_publication_ids=default_motivation(),
            holdout_publication_ids=failing_holdout(),
            evidence_for=constructed_evidence,
            kpi=TEST_KPI,
            precision=TEST_PRECISION,
        )


def test_both_directions_refuse_while_the_precision_target_is_unset(
    clean_b5_tables, monkeypatch
):
    """
    The other production refusal: no precision target for this KPI.

    Two governance numbers stand between this module and a live promotion and
    both are the operator's -- neither is a defect and neither has a default.
    They were both unset until 2026-09-19, so the empty map is injected now.

    Still the live case rather than a museum piece: a KPI added to the
    vocabulary tomorrow has no entry until somebody writes one, and this is what
    happens then.
    """
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)
    _unset(monkeypatch, "evidence_thresholds", {})
    with pytest.raises(EvidencePrecisionNotSet):
        promote_challenger(
            conn,
            challenger_id=lineage.challenger_id,
            motivating_publication_ids=default_motivation(),
            holdout_publication_ids=strong_holdout(),
            evidence_for=constructed_evidence,
            kpi=TEST_KPI,
            support_threshold=TEST_SUPPORT_THRESHOLD,
        )
    assert status_of(conn, lineage.challenger_id) == "challenger"


# ---------------------------------------------------------------------------
# 3. Rollback: the ROUTE, not just the values
# ---------------------------------------------------------------------------


def test_rollback_restores_the_prior_version_and_writes_the_unused_status(
    clean_b5_tables,
):
    """
    Criterion 3's values. `'rolled_back'` finally has a writer.

    The status has existed in migration 002's CHECK since the schema was written
    and nothing has ever written it -- `activate_strategy` says so in its own
    refusal ("REQ-023's reinstatement path, which does not exist"). This is the
    assertion that changes that sentence.
    """
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)
    promote(conn, lineage)

    restored = rollback_strategy(conn, strategy_id=lineage.challenger_id)

    assert restored == lineage.incumbent_id
    assert status_of(conn, lineage.challenger_id) == "rolled_back"
    assert status_of(conn, lineage.incumbent_id) == "active"
    assert event_count(conn, EVENT_ROLLED_BACK) == 1


def test_rollback_is_two_status_flips_and_an_event_and_nothing_else(
    clean_b5_tables,
):
    """
    THE ROUTE. Criterion 3's actual claim: "a data operation, not a re-derivation".

    06-03's survivor is why this is a STATEMENT assertion and not a count
    assertion. A rollback that re-derived the prior strategy could land on
    exactly the same rows, and every count in this repository would agree with
    it. The route is the only thing that distinguishes restoring a version from
    recomputing one that happens to match.

    Four claims, in order of what each rules out:

      1. no statement mentions `posteriors`, `playbook`, `post_scores` or
         `metrics_timeseries` -- nothing was read, so nothing was re-derived;
      2. exactly TWO UPDATEs, both against `strategies`, both carrying a CAS
         predicate -- not three, not a DELETE-and-reinsert;
      3. exactly ONE event insert, and it comes AFTER both UPDATEs -- UF-2's
         lesson, that a forensic record written before its rowcount is checked
         asserts something the database may not agree with;
      4. the belief tables hold identical row counts before and after.
    """
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)
    promote(conn, lineage)

    before = belief_counts(conn)
    recorder = StatementRecorder(conn)
    rollback_strategy(recorder, strategy_id=lineage.challenger_id)
    after = belief_counts(conn)

    assert before == after, f"rollback moved belief state: {before} -> {after}"

    forbidden = recorder.mentioning(
        "posteriors", "playbook", "post_scores", "metrics_timeseries"
    )
    assert forbidden == [], (
        f"rollback touched a table it must not compute from: {forbidden}. "
        f"REQ-023 criterion 3: rollback is a data operation, not a "
        f"re-derivation"
    )

    updates = [s for s in recorder.statements if s.upper().startswith("UPDATE")]
    assert len(updates) == 2, updates
    for statement in updates:
        assert "strategies" in statement, statement
        assert "AND status = %s" in statement, (
            f"an UPDATE without a compare-and-swap predicate: {statement!r}. "
            f"UF-2 is what a discarded rowcount costs"
        )

    inserts = [
        index
        for index, statement in enumerate(recorder.statements)
        if statement.upper().startswith("INSERT INTO EVENTS")
    ]
    assert len(inserts) == 1, recorder.statements
    last_update = max(
        index
        for index, statement in enumerate(recorder.statements)
        if statement.upper().startswith("UPDATE")
    )
    assert inserts[0] > last_update, (
        "the rollback event was written before the last status swap was "
        "confirmed; a trail asserting something the database has not agreed to "
        "is worse than no trail"
    )


def test_rollback_computes_nothing_because_there_is_nothing_to_compute_with():
    """
    The prohibition made structural: no statistics reach this module at all.

    `strategy/promotion.py` imports neither `statistics` nor `math`, and
    `rollback_strategy`'s body calls nothing outside a fixed set of helpers. A
    future edit that wanted to "just recheck the KPI while we are here" has to
    add an import first, and this goes red on the import rather than on the
    behaviour -- which is earlier, and in a place a reviewer is looking.
    """
    source = (REPO_ROOT / "strategy" / "promotion.py").read_text(encoding="utf-8")
    tree = ast.parse(source)

    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        if isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    assert "statistics" not in imported, imported
    assert "math" not in imported, imported

    body = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "rollback_strategy"
    )
    called = {
        getattr(node.func, "id", getattr(node.func, "attr", ""))
        for node in ast.walk(body)
        if isinstance(node, ast.Call)
    }
    assert called <= {
        "_read",
        "_require_status",
        "_reinstatable_parent",
        "_swap",
        "log_event",
        "transaction",
    }, called


class LosesTheRace:
    """
    A connection that lets somebody else change the row between read and write.

    The window is real and it is not narrow. These connections are AUTOCOMMIT,
    the SELECT that read the status does not hold the row, and a concurrent
    stage, an operator's psql session or a re-driven resume can flip it in
    between. Rather than reason about that, this proxy CAUSES it: the first time
    it sees a status write it runs a competing one first, so the compare-and-swap
    predicate no longer matches and the real statement affects zero rows.

    That is the only way to reach the branch. Two pytest runs against one
    Postgres deadlock on the fixture TRUNCATE, so a genuinely concurrent test is
    not available here -- and the thing being proven is what the code does with
    a rowcount of zero, which this produces exactly.
    """

    def __init__(self, conn: Any) -> None:
        self._conn = conn
        self.sabotaged = False

    def execute(self, sql: str, params: Any = None):
        if not self.sabotaged and sql.upper().startswith("UPDATE STRATEGIES SET STATUS"):
            self.sabotaged = True
            self._conn.execute(
                "UPDATE strategies SET status = 'draft' "
                " WHERE status IN ('active', 'challenger', 'superseded')"
            )
        if params is None:
            return self._conn.execute(sql)
        return self._conn.execute(sql, params)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


def test_a_LOST_RACE_is_refused_and_leaves_no_event_behind(clean_b5_tables):
    """
    THE SURVIVOR THIS FILE MISSED. Threat T-06-19, and it was unproven.

    Mutation (g) -- discard `_swap`'s rowcount, which is UF-2 verbatim in a new
    writer -- left ALL 59 tests in this plan GREEN. The route test asserts the
    CAS PREDICATE is present in the SQL (`AND status = %s`), which it still was;
    nothing asserted the ROWCOUNT was consulted. A predicate whose result is
    discarded is decoration, and the two are indistinguishable by reading the
    statement.

    Recorded rather than reshaped: this is a NEW test, and the existing route
    assertion was left exactly as it was. Reworking that one to also cover the
    rowcount would have hidden the fact that it could not.

    The second assertion is the half UF-2 was actually about. A refused
    transition that had already written its event leaves the forensic trail
    asserting a promotion the database never made, into `pipeline_stages.
    output_json`, where it reads as success forever. So: no event, ever.
    """
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)

    with pytest.raises(PromotionRefused) as caught:
        promote(LosesTheRace(conn), lineage)

    assert caught.value.reason == "lost_race", caught.value.reason
    assert event_count(conn, EVENT_PROMOTED) == 0, (
        "a promotion that affected zero rows still wrote its event; the "
        "forensic record now asserts a change the database never made"
    )
    assert status_of(conn, lineage.incumbent_id) == "active"
    assert status_of(conn, lineage.challenger_id) == "challenger"


def test_a_LOST_RACE_during_a_rollback_is_refused_the_same_way(clean_b5_tables):
    """
    The same branch, reached from the other direction.

    `rollback_strategy` shares `_swap`, so one test would technically cover the
    code -- but rollback is the path REQ-023 calls a pure data operation, and a
    rollback that reported success while restoring nothing would leave an
    operator believing a bad strategy had been withdrawn when it is still live.
    That is worth its own assertion rather than an inference.
    """
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)
    promote(conn, lineage)

    with pytest.raises(PromotionRefused) as caught:
        rollback_strategy(LosesTheRace(conn), strategy_id=lineage.challenger_id)

    assert caught.value.reason == "lost_race", caught.value.reason
    assert event_count(conn, EVENT_ROLLED_BACK) == 0
    assert status_of(conn, lineage.challenger_id) == "active"


def test_rollback_refuses_a_row_with_no_walkable_parent(clean_b5_tables):
    """A restore with nothing to restore to is not a restore."""
    conn = clean_b5_tables
    asset_id = constructed_asset(conn)
    channel_id = constructed_channel(conn, asset_id)
    orphan = constructed_strategy(
        conn, asset_id=asset_id, channel_id=channel_id, version=1, status="active"
    )
    with pytest.raises(PromotionRefused) as caught:
        rollback_strategy(conn, strategy_id=orphan)
    assert caught.value.reason == "no_parent"
    assert status_of(conn, orphan) == "active"


def test_rollback_refuses_when_the_parent_is_not_superseded(clean_b5_tables):
    """
    One hop, and only to the row this one actually replaced.

    Walking PAST a parent that is not reinstatable to find an older one that is
    would reinstate a strategy that had already been withdrawn for its own
    reasons -- a restore to a version nobody chose.
    """
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)
    promote(conn, lineage)
    conn.execute(
        "UPDATE strategies SET status = 'rolled_back' WHERE id = %s",
        (lineage.incumbent_id,),
    )
    with pytest.raises(PromotionRefused) as caught:
        rollback_strategy(conn, strategy_id=lineage.challenger_id)
    assert caught.value.reason == "parent_not_superseded"


# ---------------------------------------------------------------------------
# 4. Rollback frequency as a health metric
# ---------------------------------------------------------------------------


def test_rollback_rate_reads_rollbacks_over_promotions(clean_b5_tables):
    """
    REQ-023's last clause, and it is read in the counter-intuitive direction.

    "Rollback frequency is logged as a health metric of the proposal process --
    near-zero means the bar is too high to ever learn." So the figure exists to
    be looked at when it is LOW, and the counts travel with it because 1/2 and
    100/200 are not the same statement about a proposal process.
    """
    conn = clean_b5_tables
    first = constructed_lineage(conn, slug="constructed-rate-a", handle="@rate_a")
    second = constructed_lineage(conn, slug="constructed-rate-b", handle="@rate_b")
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)

    promote(conn, first)
    promote(conn, second)
    rollback_strategy(conn, strategy_id=second.challenger_id)

    measured = rollback_rate(conn, since=since)
    assert measured.promotions == 2
    assert measured.rollbacks == 1
    assert measured.demotions == 0
    assert measured.rate == 0.5
    assert measured.window_start == since


def test_rollback_rate_refuses_when_nothing_was_ever_promoted(clean_b5_tables):
    """
    A confident 0.0 is the worst answer available here.

    "We have never promoted anything" and "we promote constantly and never have
    to undo it" would be the same float, and the requirement asks the operator
    to react to a low number. `PoolingUnmeasurable`'s precedent: a degenerate
    input gets a typed refusal, never a number.

    A rollback event is written first, so the refusal is not merely "the table
    is empty" -- it is specifically the missing DENOMINATOR.
    """
    conn = clean_b5_tables
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)
    log_event(conn, EVENT_ROLLED_BACK, strategy_id=0)
    with pytest.raises(RollbackRateUnmeasurable) as caught:
        rollback_rate(conn, since=since)
    assert "denominator" in str(caught.value)


def test_rollback_rate_respects_its_window(clean_b5_tables):
    """A window that included everything would not be a window."""
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)
    promote(conn, lineage)
    future = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)
    with pytest.raises(RollbackRateUnmeasurable):
        rollback_rate(conn, since=future, until=future + dt.timedelta(hours=1))


def test_the_default_window_closes_on_the_database_clock(
    clean_b5_tables, monkeypatch
):
    """
    THE DEFAULT UPPER BOUND MUST NOT COME FROM THIS PROCESS'S CLOCK.

    `events.ts` is `DEFAULT now()`, stamped by the server. A default `until`
    read from the client's wall clock compares two clocks, and any offset
    between them truncates the window by that offset -- silently, and from the
    NEWEST end, so the rows most likely to matter are the ones dropped while
    older rows stay put and keep the answer looking plausible.

    That is not hypothetical. With the operator's machine 0.39s behind the
    Supabase server, `test_rollback_rate_reads_rollbacks_over_promotions`
    reported `promotions=2, rollbacks=0`: the rollback row present, correctly
    categorised, its `ts` 0.06s above a client-stamped bound. REQ-023 is read in
    the direction where a LOW rollback figure is the alarming one, so a defect
    that can only ever remove rollbacks from the numerator biases the metric
    toward the exact misreading the requirement warns about.

    THIS TEST EXISTS BECAUSE THE FAILURE IT GUARDS IS AMBIENT. The test above
    only goes red while the machine's clock happens to be drifting; it was green
    on 2026-09-07 and red on 2026-09-08 with no code change in between, so it
    cannot be relied on to catch a regression here. This one STOPS the client
    clock outright -- after every write, so setup is untouched -- and so fails
    deterministically on any machine if the bound ever returns to being read
    from this process. Under the fix `rollback_rate` does not consult `dt` at
    all, which is what makes stopping it a clean discriminator.
    """
    conn = clean_b5_tables
    lineage = constructed_lineage(
        conn, slug="constructed-rate-clock", handle="@rate_clock"
    )
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)
    promote(conn, lineage)
    rollback_strategy(conn, strategy_id=lineage.challenger_id)

    latest_event_ts = conn.execute("SELECT max(ts) FROM events").fetchone()[0]

    class _StoppedClock:
        """Stands in for `datetime.datetime`, reporting a client clock 25 years slow."""

        @staticmethod
        def now(tz: Any = None) -> dt.datetime:
            return dt.datetime(2000, 1, 1, tzinfo=dt.timezone.utc)

    class _StubDatetimeModule:
        datetime = _StoppedClock
        timezone = dt.timezone
        timedelta = dt.timedelta

    monkeypatch.setattr("strategy.promotion.dt", _StubDatetimeModule)

    measured = rollback_rate(conn, since=since)

    assert measured.promotions == 1
    assert measured.rollbacks == 1
    assert measured.window_end > latest_event_ts, (
        "the default window closed BELOW the newest event it was meant to "
        "count, so the bound was not taken from the same clock as events.ts"
    )


# ---------------------------------------------------------------------------
# 5. The freeze wiring: REQ-024 blocks REQ-023
# ---------------------------------------------------------------------------


def test_an_unexpired_freeze_blocks_a_promotion_that_would_otherwise_clear(
    clean_b5_tables,
):
    """
    THE WIRING TEST. Mutation (a) deletes the `active_freeze` consultation.

    Everything else about this promotion is valid -- disjoint sets, cleared
    evidence, an incumbent to replace -- so every promotion unit test stays green
    under that mutation and only this one goes red. That is 06-02's lesson: the
    wiring is what needs proving, and it has to be proven where deleting it is
    the ONLY thing that breaks.

    Asserted twice over: the refusal names the freeze, and the SAME promotion
    succeeds once the window has expired -- so this is not a test that promotion
    is simply broken.
    """
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)
    freeze_the_channel(
        conn, lineage.channel_id, slug="constructed-freeze-source"
    )

    with pytest.raises(PromotionRefused) as caught:
        promote(conn, lineage, now=SERIES_NOW)
    assert caught.value.reason == "channel_frozen"
    assert "REQ-024" in str(caught.value)
    assert status_of(conn, lineage.incumbent_id) == "active"
    assert status_of(conn, lineage.challenger_id) == "challenger"

    after_expiry = SERIES_NOW + dt.timedelta(days=31 * (TEST_FREEZE_CYCLES + 1))
    assert promote(conn, lineage, now=after_expiry) == lineage.incumbent_id


def test_a_demotion_is_frozen_by_the_same_consultation(clean_b5_tables):
    """Both directions consult the freeze. An asymmetric freeze is a leak."""
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)
    promote(conn, lineage)
    freeze_the_channel(
        conn, lineage.channel_id, slug="constructed-freeze-demote"
    )
    with pytest.raises(PromotionRefused) as caught:
        demote(conn, lineage.challenger_id, now=SERIES_NOW)
    assert caught.value.reason == "channel_frozen"


def test_the_freeze_is_consulted_before_any_evidence_is_computed(clean_b5_tables):
    """
    Order, recorded. Under a freeze the evidence seam is never called at all.

    Not cosmetic. Under a platform step-change the channel's numbers are a fact
    about the platform, so computing a verdict over them -- even one that is then
    discarded -- is doing the attribution the freeze exists to prevent, and it
    would put a platform-derived number into the refusal's forensic record where
    a later reader could take it for a content result.
    """
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)
    freeze_the_channel(conn, lineage.channel_id, slug="constructed-freeze-order")
    recorder = RecordingEvidence()

    with pytest.raises(PromotionRefused):
        promote(conn, lineage, evidence_for=recorder, now=SERIES_NOW)

    assert recorder.calls == [], (
        "the evidence gate was consulted while the channel was frozen; REQ-024 "
        "means no attribution is made from these numbers at all"
    )


def test_rollback_is_NOT_gated_by_a_freeze(clean_b5_tables):
    """
    A freeze must not trap the system inside a change it already regrets.

    REQ-024 stops NEW attributions being made from a shifted platform.
    Withdrawing to a known prior version makes no attribution at all, and it is
    the safe direction under exactly the uncertainty a freeze describes. Written
    as a test because the opposite reading -- "frozen means nothing moves" -- is
    the one a later reader will reach for, and it would leave a bad promotion
    locked in for the whole window.
    """
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)
    promote(conn, lineage)
    freeze_the_channel(
        conn, lineage.channel_id, slug="constructed-freeze-rollback"
    )

    with pytest.raises(PromotionRefused) as caught:
        demote(conn, lineage.challenger_id, now=SERIES_NOW)
    assert caught.value.reason == "channel_frozen"

    assert (
        rollback_strategy(conn, strategy_id=lineage.challenger_id)
        == lineage.incumbent_id
    )
    assert status_of(conn, lineage.challenger_id) == "rolled_back"


def test_a_freeze_on_a_sibling_channel_does_not_block_this_one(clean_b5_tables):
    """
    Per channel. A freeze is a fact about one channel's series, not a mood.

    The complement of the blocking test, and the reason it is here: a
    `_frozen_channels` that resolved to "any freeze anywhere" would satisfy
    every blocking assertion in this file and would stop the whole portfolio
    learning the first time one channel wobbled.
    """
    conn = clean_b5_tables
    lineage = constructed_lineage(conn)
    sibling = constructed_channel(conn, lineage.asset_id, handle="@promo_sibling")
    freeze_the_channel(conn, sibling, slug="constructed-sibling-freeze")

    assert promote(conn, lineage, now=SERIES_NOW) == lineage.incumbent_id


def test_an_asset_level_strategy_is_blocked_by_a_freeze_on_any_of_its_channels(
    clean_b5_tables,
):
    """
    The fail-closed resolution of "which channels does this strategy speak for".

    A portfolio- or asset-level strategy carries `channel_id IS NULL` and governs
    every channel beneath it, so a change to it CHANGES WHAT THE FROZEN CHANNEL
    DOES. Treating a NULL channel as unfreezable would have been the fail-open
    direction and would have left REQ-024's freeze bypassable by editing the
    strategy one level up.
    """
    conn = clean_b5_tables
    asset_id = constructed_asset(conn, slug="constructed-asset-level")
    channel_id = constructed_channel(conn, asset_id, handle="@asset_level")
    incumbent = constructed_strategy(
        conn,
        asset_id=asset_id,
        channel_id=None,
        level="asset",
        version=1,
        status="active",
    )
    challenger = constructed_strategy(
        conn,
        asset_id=asset_id,
        channel_id=None,
        level="asset",
        version=2,
        status="challenger",
    )
    freeze_the_channel(conn, channel_id, slug="constructed-asset-level-freeze")

    with pytest.raises(PromotionRefused) as caught:
        promote_challenger(
            conn,
            challenger_id=challenger,
            motivating_publication_ids=default_motivation(),
            holdout_publication_ids=strong_holdout(),
            evidence_for=constructed_evidence,
            kpi=TEST_KPI,
            precision=TEST_PRECISION,
            support_threshold=TEST_SUPPORT_THRESHOLD,
            now=SERIES_NOW,
        )
    assert caught.value.reason == "channel_frozen"
    assert status_of(conn, incumbent) == "active"


# ---------------------------------------------------------------------------
# 6. The doors, counted
# ---------------------------------------------------------------------------


def test_exactly_three_named_functions_can_write_strategies_status():
    """
    The single-writer control, REARMED after this plan found it EVADABLE.

    `tests/test_strategy_stage_full.py` carried
    `test_activation_is_the_only_path_to_active_in_the_strategy_package`: a
    regex for `status = 'active'` on a line containing SET, asserting exactly
    one hit, in `cascade.py`.

    **That scan cannot see a parameterised write.** `strategy/promotion.py`
    moves the status through `%s`, so it would have sailed past the old test
    while adding three new routes into `active` -- and the control would have
    gone on reporting one door for as long as anybody cared to look. Found while
    writing this plan and fixed at the SCAN, not by writing four literal UPDATE
    strings to make the old regex fire, which would have been building a module
    around a test's blind spot.

    The claim now: every statement in `strategy/` that sets `strategies.status`
    lives in one of the named functions below, whether the value is a literal or
    a placeholder.

      * `cascade.activate_strategy` -- the BOOTSTRAP door, draft -> active,
        refuses an incumbent by design;
      * `promotion._swap` -- the compare-and-swap every REQ-023 transition goes
        through, which is why promotion, demotion AND rollback add one site
        between them rather than four;
      * `challenger.designate_challenger` -- the draft -> challenger door,
        added 2026-09-11 as the deliberate third writer. This is the change
        `activate_strategy`'s own docstring reserved ("what makes something a
        challenger is an experiment design nobody has written") finally
        arriving with its design written down -- recorded HERE, in the guard,
        rather than made quietly, exactly as the second door was when 06-04
        added `_swap`. `test_exactly_one_function_can_write_status_challenger`
        below pins the challenger literal to that one function.
    """
    allowed = {
        ("cascade.py", "activate_strategy"),
        ("promotion.py", "_swap"),
        ("challenger.py", "designate_challenger"),
    }
    found: set[tuple[str, str]] = set()
    for path in sorted((REPO_ROOT / "strategy").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for function in ast.walk(tree):
            if not isinstance(function, ast.FunctionDef):
                continue
            for node in ast.walk(function):
                if not isinstance(node, ast.Constant) or not isinstance(
                    node.value, str
                ):
                    continue
                text = " ".join(node.value.split()).upper()
                if "UPDATE STRATEGIES SET STATUS" in text:
                    found.add((path.name, function.name))
    assert found == allowed, (
        f"the set of functions in strategy/ that write strategies.status is "
        f"{sorted(found)}, expected {sorted(allowed)}. A new writer of this "
        f"column is a new door into REQ-005's boundary and needs an argument, "
        f"not a passing test"
    )


def test_exactly_one_function_can_write_status_challenger():
    """
    The challenger-specific half of the door guard, same drift discipline.

    The generic scan above says WHERE status writes live; this one says which
    of them may write the VALUE `'challenger'`: the literal appears in a
    status-SET position in exactly one function in `strategy/`,
    `challenger.designate_challenger`. `activate_strategy` refused to be this
    writer in as many words, `_swap` moves challengers OUT of that status
    (challenger -> active), and a second designation path would be a second
    experiment-design policy that agrees with the first today.

    The scan mirrors the generic one -- string constants inside functions,
    normalised -- so the parameterised-write blind spot that motivated the
    rewrite stays covered: a function writing the value through `%s` with
    `('challenger', ...)` in its params is caught by the generic scan and
    must then be in ITS allowed set, which names exactly the three doors.
    """
    allowed = {("challenger.py", "designate_challenger")}
    found: set[tuple[str, str]] = set()
    for path in sorted((REPO_ROOT / "strategy").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for function in ast.walk(tree):
            if not isinstance(function, ast.FunctionDef):
                continue
            for node in ast.walk(function):
                if not isinstance(node, ast.Constant) or not isinstance(
                    node.value, str
                ):
                    continue
                text = " ".join(node.value.split()).upper()
                if "SET STATUS = 'CHALLENGER'" in text:
                    found.add((path.name, function.name))
    assert found == allowed, (
        f"the set of functions in strategy/ that write "
        f"status='challenger' is {sorted(found)}, expected {sorted(allowed)}. "
        f"What makes something a challenger is ONE experiment design, and a "
        f"second writer is a second design that agrees with the first today."
    )


def test_that_door_scan_would_catch_the_write_the_old_one_could_not(tmp_path):
    """
    Non-vacuity, aimed at the exact blind spot that motivated the rewrite.

    Narrowing a check to where it cannot fire is how a guard becomes decoration,
    and the failure this replaces was subtler than that: the old scan DID fire,
    correctly, on the only shape it could see. So the planted module writes the
    status through a PLACEHOLDER -- the shape that used to be invisible.
    """
    planted = tmp_path / "sneaky.py"
    planted.write_text(
        "def back_door(conn, sid):\n"
        "    conn.execute(\n"
        '        "UPDATE strategies SET status = %s WHERE id = %s",\n'
        '        ("active", sid),\n'
        "    )\n",
        encoding="utf-8",
    )
    tree = ast.parse(planted.read_text(encoding="utf-8"))
    found = []
    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef):
            continue
        for node in ast.walk(function):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if "UPDATE STRATEGIES SET STATUS" in " ".join(
                    node.value.split()
                ).upper():
                    found.append(function.name)
    assert found == ["back_door"], found


def test_the_status_vocabulary_this_module_writes_matches_the_live_constraint(
    db_conn,
):
    """
    Three-way agreement: the module's constants, migration 002, the live CHECK.

    06-01's precedent, and the reason is not paranoia. `db.migrate.apply_pending`
    applies only unapplied files and the suite's database persists between
    sessions, so once a migration has run its FILE could be edited to say
    anything and every assertion about the database would still pass. Only a
    comparison against the LIVE constraint catches that.
    """
    import re

    from strategy.promotion import (
        STATUS_ACTIVE,
        STATUS_CHALLENGER,
        STATUS_ROLLED_BACK,
        STATUS_SUPERSEDED,
    )

    definitions = [
        row[0]
        for row in db_conn.execute(
            "SELECT pg_get_constraintdef(c.oid) "
            "  FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid "
            " WHERE t.relname = 'strategies' AND c.contype = 'c'"
        ).fetchall()
    ]
    status_checks = [text for text in definitions if "status" in text.lower()]
    assert status_checks, definitions
    live: set[str] = set()
    for text in status_checks:
        live |= set(re.findall(r"'([^']*)'", text))
    assert {
        STATUS_CHALLENGER,
        STATUS_ACTIVE,
        STATUS_SUPERSEDED,
        STATUS_ROLLED_BACK,
    } <= live, (status_checks, live)


def test_promotion_never_reaches_the_bootstrap_door():
    """
    Promotion does not call `activate_strategy`, and that is the design.

    `activate_strategy` refuses an incumbent by design and refuses a non-draft
    by design -- and a promotion has both. Reusing it would mean weakening one
    refusal or the other, which `06-04-PLAN.md`'s key_links forbids in as many
    words: "promotion NEVER weakens activate_strategy's active-exists refusal,
    it is the separate door with the evidence lock".
    """
    source = (REPO_ROOT / "strategy" / "promotion.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    reached = [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and getattr(node.func, "id", getattr(node.func, "attr", ""))
        == "activate_strategy"
    ]
    assert reached == [], reached


