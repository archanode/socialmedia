"""
REQ-021's correlation audit: the statistic, the refusals, and the ceiling nobody set.

What each group is for, in one sentence each
-----------------------------------------------
* Cramer's V is verifiable ARITHMETIC, so it is pinned against a value computed
  by hand in closed form -- not against whatever the implementation happens to
  return today.
* A table that cannot express an association REFUSES. Returning 0.0 would tell
  every downstream reader "these attributes are independent", which is the
  opposite of what a single-level attribute means.
* The audit returns per-pair EVIDENCE. A bare pass is unrepudiable in the wrong
  direction: nobody can later tell 0.02 across the board from 0.29 everywhere.
* The ceiling is the operator's and it is NULL, so the audit refuses. Every
  ceiling in this file is supplied explicitly and labelled as a test value.

The 0.3 that appears here
---------------------------
It is `[ASSUMED]` -- 05-RESEARCH's Assumption A1, a general-statistics
"moderate association" convention that no requirement, brief section or
measurement in this project supports. It is supplied as a test argument, the
way 05-01 supplied `exploration_floor`. Nothing writes it to invariants.yaml
and no production code path can obtain it.
"""

from __future__ import annotations

import ast
import datetime as dt
import math
import pathlib

import pytest

from agents.hypotheses import ChannelVocabulary, StrategyOutput, TacticOutput
from config import settings
from config.settings import InvariantNotSet
from strategy.allocator import (
    DESIGN_CYCLE_WEEKS,
    DESIGN_EPOCH,
    assign_attribute_combinations,
    build_week_calendar,
    design_cycle_window,
    design_week_index,
)
from strategy.correlation import (
    CATEGORICAL_COLUMNS,
    AssociationUnmeasurable,
    AttributeValueMissing,
    ContingencyTable,
    CorrelationCeilingNotConfigured,
    UnknownAttributeLevel,
    attribute_pairs,
    audit_calendar_correlation,
    chi_squared,
    contingency_table,
    cramers_v,
)
from tests.seeded_strategy import (
    VOCABULARY,
    channel_payload,
    seed_strategy_inputs,
    tactic_payload,
)

#: 05-RESEARCH's Assumption A1. A TEST argument, never a default. See the
#: module docstring and the comment on the invariants key.
ASSUMED_CEILING = 0.3

#: REQ-012's band midpoint, supplied explicitly wherever a calendar is built.
TEST_EXPLORATION_FLOOR = 0.20

#: A Monday whose design index starts a cycle, so the quarter under audit is
#: ONE complete design rather than the tail of one and the head of another.
QUARTER_START = DESIGN_EPOCH + dt.timedelta(weeks=143)


def vocabulary() -> ChannelVocabulary:
    return ChannelVocabulary.model_validate(VOCABULARY)


def observations(pairs, row_attribute="row", column_attribute="col"):
    """Paired observations in the shape the tally consumes."""
    return [{row_attribute: a, column_attribute: b} for a, b in pairs]


def table_from(counts, row_levels, column_levels):
    return ContingencyTable(
        row_attribute="row",
        column_attribute="col",
        row_levels=tuple(row_levels),
        column_levels=tuple(column_levels),
        counts=tuple(tuple(row) for row in counts),
    )


# ---------------------------------------------------------------------------
# 1. The statistic, against arithmetic rather than against itself
# ---------------------------------------------------------------------------


def test_a_perfectly_associated_table_measures_one():
    perfect = table_from([[40, 0], [0, 60]], ("lo", "hi"), ("lo", "hi"))
    assert cramers_v(perfect) == pytest.approx(1.0)

    perfect_3x3 = table_from(
        [[7, 0, 0], [0, 5, 0], [0, 0, 9]], ("a", "b", "c"), ("x", "y", "z")
    )
    assert cramers_v(perfect_3x3) == pytest.approx(1.0)


def test_an_independent_table_measures_zero():
    """
    Exactly zero, not approximately: in a table whose cells equal
    row_total * col_total / n, every chi-squared term is identically zero.
    """
    independent = table_from([[10, 20], [20, 40]], ("lo", "hi"), ("lo", "hi"))
    assert cramers_v(independent) == 0.0
    assert chi_squared(independent) == 0.0


def test_the_worked_example_matches_the_hand_computed_value_to_six_places():
    """
    The table [[10, 20], [30, 40]], computed in closed form and independently.

    n = 100, row totals (30, 70), column totals (40, 60), so the expected
    counts are [[12, 18], [28, 42]] and

        chi2 = 4/12 + 4/18 + 4/28 + 4/42 = 50/63
        V    = sqrt( (50/63) / (100 * (2 - 1)) ) = sqrt(1/126)

    `sqrt(1/126)` is derived from the definition, not read off the
    implementation, which is the only thing that makes this a check rather than
    a snapshot. Built through `contingency_table` from raw pairs so the TALLY is
    under test here too, not just the arithmetic.
    """
    pairs = (
        [("lo", "lo")] * 10
        + [("lo", "hi")] * 20
        + [("hi", "lo")] * 30
        + [("hi", "hi")] * 40
    )
    table = contingency_table(
        observations(pairs),
        row_attribute="row",
        column_attribute="col",
        row_levels=("lo", "hi"),
        column_levels=("lo", "hi"),
    )
    assert table.n == 100
    assert table.counts == ((10, 20), (30, 40))
    assert chi_squared(table) == pytest.approx(50 / 63, abs=1e-12)

    expected = math.sqrt(1 / 126)
    assert round(cramers_v(table), 6) == round(expected, 6)
    assert round(cramers_v(table), 6) == 0.089087


def test_the_definition_is_the_uncorrected_classical_one_and_says_so():
    """
    Bergsma's bias correction would give a DIFFERENT number for the same table,
    so which definition is in force changes what an operator's ceiling means.
    This pins the uncorrected form and pins the docstring that declares it.
    """
    from strategy import correlation

    table = table_from([[10, 20], [30, 40]], ("lo", "hi"), ("lo", "hi"))
    corrected_would_be = _bias_corrected_v([[10, 20], [30, 40]])
    assert cramers_v(table) != pytest.approx(corrected_would_be)
    assert "uncorrected" in correlation.__doc__
    assert "Bergsma" in correlation.__doc__


def _bias_corrected_v(counts):
    """Bergsma 2013, implemented here ONLY to prove it differs. Not shipped."""
    n = sum(sum(row) for row in counts)
    rows, cols = len(counts), len(counts[0])
    chi2 = chi_squared(table_from(counts, range(rows), range(cols)))
    phi2 = max(0.0, chi2 / n - (cols - 1) * (rows - 1) / (n - 1))
    r = rows - (rows - 1) ** 2 / (n - 1)
    c = cols - (cols - 1) ** 2 / (n - 1)
    return math.sqrt(phi2 / min(r - 1, c - 1))


def test_the_statistic_is_transpose_and_permutation_invariant():
    """
    Written down because it disqualifies an obvious-looking test.

    chi-squared and min(r, c) both survive swapping the axes or reordering the
    levels, so a mutation that transposed a CORRECT contingency table would
    change nothing and prove nothing. Any check on the tally has to break the
    joint distribution, not merely relabel it -- which is also why the mis-keyed
    tally recorded in this plan's summary behaves the way it does.
    """
    table = table_from([[10, 20, 5], [30, 40, 15]], ("lo", "hi"), ("a", "b", "c"))
    transposed = table_from(
        [[10, 30], [20, 40], [5, 15]], ("a", "b", "c"), ("lo", "hi")
    )
    assert cramers_v(table) == pytest.approx(cramers_v(transposed))

    reordered = table_from([[20, 10, 5], [40, 30, 15]], ("lo", "hi"), ("b", "a", "c"))
    assert cramers_v(table) == pytest.approx(cramers_v(reordered))


# ---------------------------------------------------------------------------
# 2. Refusals: an unmeasurable association is not an absent one
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "counts, levels, reason",
    [
        pytest.param([[10, 20]], ("only",), "degenerate_table", id="single-row"),
        pytest.param([[10], [20]], ("lo", "hi"), "degenerate_table", id="single-col"),
        pytest.param(
            [[0, 0], [30, 40]], ("lo", "hi"), "degenerate_table", id="one-row-used"
        ),
        pytest.param(
            [[0, 30], [0, 40]], ("lo", "hi"), "degenerate_table", id="one-col-used"
        ),
        pytest.param([[0, 0], [0, 0]], ("lo", "hi"), "empty_table", id="n-zero"),
    ],
)
def test_a_degenerate_table_is_refused_rather_than_measured_as_zero(
    counts, levels, reason
):
    columns = tuple(f"c{i}" for i in range(len(counts[0])))
    table = table_from(counts, levels, columns)
    with pytest.raises(AssociationUnmeasurable) as caught:
        cramers_v(table)
    assert caught.value.reason == reason


def test_a_declared_but_unused_level_does_not_rescue_a_one_level_calendar():
    """
    The trap this refusal exists for.

    A 3x3 table whose observations all landed in one row is a one-row table.
    Counting DECLARED rows instead of USED ones would give min(r, c) - 1 == 2,
    a finite denominator, and a confident 0.0 -- reporting the strongest
    possible confound as the weakest possible association.
    """
    table = table_from(
        [[0, 0, 0], [12, 18, 20], [0, 0, 0]], ("a", "b", "c"), ("x", "y", "z")
    )
    with pytest.raises(AssociationUnmeasurable) as caught:
        cramers_v(table)
    assert caught.value.reason == "degenerate_table"
    assert "0.0" in str(caught.value)


def test_an_attribute_value_outside_the_declared_vocabulary_is_refused_not_bucketed():
    """
    The direct test for the property the mis-keyed-tally mutation exposed.

    A hand-rolled tally that resolved an unknown level with `index.get(v, 0)`
    would keep `n` intact, fold the value into an existing cell, and shift
    chi-squared -- a scrambled joint distribution with no symptom anywhere. So
    the lookup refuses. See the plan summary's mutation record for why this is
    the mutation that matters and the transpose is not.
    """
    pairs = [("lo", "lo")] * 5 + [("lo", "SURPRISE")] * 3
    with pytest.raises(UnknownAttributeLevel) as caught:
        contingency_table(
            observations(pairs),
            row_attribute="row",
            column_attribute="col",
            row_levels=("lo", "hi"),
            column_levels=("lo", "hi"),
        )
    assert "SURPRISE" in str(caught.value)

    # And the symmetric case: an unknown ROW level is refused too.
    with pytest.raises(UnknownAttributeLevel):
        contingency_table(
            observations([("SURPRISE", "lo")]),
            row_attribute="row",
            column_attribute="col",
            row_levels=("lo", "hi"),
            column_levels=("lo", "hi"),
        )


def test_a_null_attribute_value_is_refused():
    """
    `content_attributes`' categorical columns are nullable and the allocator
    always writes all six, so a NULL means some other writer produced the row.
    Dropping such rows per pair would give each pair a different n.
    """
    with pytest.raises(AttributeValueMissing):
        contingency_table(
            [{"row": "lo", "col": None}],
            row_attribute="row",
            column_attribute="col",
        )


def test_each_axis_is_indexed_by_its_OWN_level_list():
    """
    The direct test added because the mis-keyed-tally mutation SURVIVED the two
    tests that were supposed to catch it. Recorded in full in 05-02-SUMMARY.md.

    Replacing the column lookup with the ROW attribute's index -- the classic
    hand-rolled copy-paste -- left
    `test_the_worked_example_matches_the_hand_computed_value_to_six_places`
    green, because that example's two axes share a vocabulary in the same
    order, so the mis-key resolves to the identical index. And it could not
    have been caught by any assertion on V even in principle: **Cramer's V is
    invariant under every injective re-indexing**, so a mis-key that resolves
    at all is a permutation and V does not move. The only mis-keys V can see
    are the ones that crash.

    So this asserts on the COUNTS MATRIX -- the evidence V throws away -- with
    the two axes sharing a vocabulary in DIFFERENT orders, which is exactly the
    configuration where a resolving mis-key produces a different placement.
    """
    pairs = (
        [("lo", "lo")] * 10
        + [("lo", "hi")] * 20
        + [("hi", "lo")] * 30
        + [("hi", "hi")] * 40
    )
    table = contingency_table(
        observations(pairs),
        row_attribute="row",
        column_attribute="col",
        row_levels=("lo", "hi"),
        column_levels=("hi", "lo"),  # SAME values, reversed order.
    )
    # Row "lo": 20 with column "hi", 10 with column "lo" -- in COLUMN order.
    assert table.counts == ((20, 10), (40, 30)), (
        "the column axis was not indexed by column_levels; a mis-keyed tally "
        "would place these as ((10, 20), (30, 40))"
    )
    assert table.row_levels == ("lo", "hi")
    assert table.column_levels == ("hi", "lo")

    # ...and V is the SAME either way, which is the point: only the counts can
    # see this bug.
    reordered = contingency_table(
        observations(pairs),
        row_attribute="row",
        column_attribute="col",
        row_levels=("lo", "hi"),
        column_levels=("lo", "hi"),
    )
    assert cramers_v(table) == pytest.approx(cramers_v(reordered))
    assert table.counts != reordered.counts


def test_every_cell_of_a_three_by_two_tally_lands_where_it_belongs():
    """
    The same property on an ASYMMETRIC table, where a mis-key cannot even be a
    permutation. Asserted cell by cell against counts derived by hand.
    """
    pairs = (
        [("a", "x")] * 1
        + [("a", "y")] * 2
        + [("b", "x")] * 3
        + [("b", "y")] * 4
        + [("c", "x")] * 5
        + [("c", "y")] * 6
    )
    table = contingency_table(
        observations(pairs),
        row_attribute="row",
        column_attribute="col",
        row_levels=("a", "b", "c"),
        column_levels=("x", "y"),
    )
    assert table.counts == ((1, 2), (3, 4), (5, 6))
    assert table.n == 21


def test_a_perfect_association_built_from_pairs_measures_one():
    """
    The perfectly-associated case THROUGH the tally rather than from a
    hand-built table -- the other half of what the surviving mutation showed
    was untested, since `table_from` bypasses the builder entirely.
    """
    pairs = [("a", "z")] * 7 + [("b", "y")] * 5 + [("c", "x")] * 9
    table = contingency_table(
        observations(pairs),
        row_attribute="row",
        column_attribute="col",
        row_levels=("a", "b", "c"),
        column_levels=("x", "y", "z"),
    )
    assert table.counts == ((0, 0, 7), (0, 5, 0), (9, 0, 0))
    assert cramers_v(table) == pytest.approx(1.0)


def test_levels_derived_from_observations_cover_exactly_what_was_seen():
    table = contingency_table(
        observations([("lo", "x"), ("hi", "y"), ("lo", "y")]),
        row_attribute="row",
        column_attribute="col",
    )
    assert table.row_levels == ("hi", "lo")
    assert table.column_levels == ("x", "y")
    assert table.n == 3


# ---------------------------------------------------------------------------
# 3. The ceiling is the operator's, and it is null
# ---------------------------------------------------------------------------


def test_the_invariants_key_exists_and_is_null():
    settings.load_invariants(refresh=True)
    invariants = settings.load_invariants()
    assert "pairwise_correlation_ceiling" in invariants, (
        "the key must EXIST and be null; an absent key reads as an oversight, "
        "a null one reads as a decision not yet made"
    )
    assert invariants["pairwise_correlation_ceiling"] is None


def test_the_getter_refuses_while_the_ceiling_is_unset():
    settings.load_invariants(refresh=True)
    with pytest.raises(CorrelationCeilingNotConfigured) as caught:
        settings.get_pairwise_correlation_ceiling()
    assert "invariants.yaml" in str(caught.value)


def test_the_refusal_is_an_invariant_not_set_so_existing_handlers_still_work():
    """
    Subclassing is the whole point: every `except InvariantNotSet` already
    written -- in the stage bodies, in the spend guard's callers -- keeps
    catching this without being told about a new exception type.
    """
    assert issubclass(CorrelationCeilingNotConfigured, InvariantNotSet)
    settings.load_invariants(refresh=True)
    with pytest.raises(InvariantNotSet):
        settings.get_pairwise_correlation_ceiling()


def test_the_audit_refuses_when_no_ceiling_is_supplied(clean_b5_tables):
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    _write_quarter(conn, seed, slots=10, weeks=1)
    settings.load_invariants(refresh=True)
    with pytest.raises(CorrelationCeilingNotConfigured):
        audit_calendar_correlation(
            conn,
            asset_id=seed.asset_id,
            start=QUARTER_START,
            end=QUARTER_START + dt.timedelta(weeks=DESIGN_CYCLE_WEEKS),
        )


@pytest.mark.parametrize("bad", [0.0, -0.1, 1.5, float("nan"), float("inf")])
def test_a_ceiling_outside_cramers_vs_range_is_refused(clean_b5_tables, bad):
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    with pytest.raises(ValueError):
        audit_calendar_correlation(
            conn,
            asset_id=seed.asset_id,
            start=QUARTER_START,
            end=QUARTER_START + dt.timedelta(weeks=1),
            ceiling=bad,
        )


@pytest.mark.parametrize("value", [0.3, "0.3", 1.0])
def test_a_configured_ceiling_would_be_read_but_none_is_configured(monkeypatch, value):
    """
    The getter WORKS -- it just has nothing to read. Proven by injecting a value
    into the parsed cache rather than by writing one to the governance file,
    which no test in this repository may do.
    """
    settings.load_invariants(refresh=True)
    patched = dict(settings.load_invariants())
    patched["pairwise_correlation_ceiling"] = value
    monkeypatch.setattr(settings, "_cache", patched)
    assert settings.get_pairwise_correlation_ceiling() == float(value)
    # And the file on disk is untouched.
    settings.load_invariants(refresh=True)
    with pytest.raises(CorrelationCeilingNotConfigured):
        settings.get_pairwise_correlation_ceiling()


# ---------------------------------------------------------------------------
# 4. Criterion 5, both halves, over calendars this project actually writes
# ---------------------------------------------------------------------------


def test_a_quarter_from_the_allocator_passes_under_an_explicit_ceiling(
    clean_b5_tables,
):
    """
    Criterion 5's positive half, end to end: rows written by the production
    allocator, read back through the production audit.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    _write_quarter(conn, seed, slots=10, weeks=DESIGN_CYCLE_WEEKS)

    audit = audit_calendar_correlation(
        conn,
        asset_id=seed.asset_id,
        start=QUARTER_START,
        end=QUARTER_START + dt.timedelta(weeks=DESIGN_CYCLE_WEEKS),
        ceiling=ASSUMED_CEILING,
    )

    assert audit.items == 10 * DESIGN_CYCLE_WEEKS
    assert len(audit.pairs) == 15 == len(attribute_pairs())
    assert audit.unmeasurable == ()
    assert audit.offenders == (), audit.describe()
    assert audit.passed

    # Evidence, not a bare bool: every pair carries a number and an n.
    for pair in audit.pairs:
        assert pair.value is not None
        assert 0.0 <= pair.value <= 1.0
        assert pair.n == audit.items
    assert audit.worst is not None
    assert audit.worst.value < 0.10, audit.describe()


def test_a_collapsed_calendar_fails_the_same_audit_and_names_the_pair(
    clean_b5_tables,
):
    """
    Criterion 5's negative half. hook_type is pinned to time_block -- Brief
    §A5's own example of the confound -- and everything else is left alone, so
    the audit has to single out one pair rather than condemn the calendar.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    _write_collapsed_quarter(conn, seed, slots=10, weeks=DESIGN_CYCLE_WEEKS)

    audit = audit_calendar_correlation(
        conn,
        asset_id=seed.asset_id,
        start=QUARTER_START,
        end=QUARTER_START + dt.timedelta(weeks=DESIGN_CYCLE_WEEKS),
        ceiling=ASSUMED_CEILING,
    )

    assert not audit.passed
    offending = {pair.pair for pair in audit.offenders}
    assert ("hook_type", "time_block") in offending
    assert audit.worst is not None
    assert audit.worst.pair == ("hook_type", "time_block")
    assert audit.worst.value == pytest.approx(1.0)
    assert "hook_type x time_block" in audit.describe()

    # The other pairs are still fine -- the audit localises the confound.
    innocent = [p for p in audit.measured if p.pair != ("hook_type", "time_block")]
    assert all(p.value is not None and p.value < ASSUMED_CEILING for p in innocent), (
        audit.describe()
    )


def test_a_quarter_that_straddles_a_design_cycle_measures_worse(clean_b5_tables):
    """
    A measurement, not a target. Recorded because it is the one place today's
    design comes anywhere near a plausible operator ceiling.

    The design's balance counters reset at each cycle boundary, so a window that
    starts mid-cycle sees two truncated designs instead of one complete one. On
    this vocabulary at four posts a week that reaches ~0.24 -- under the 0.3 the
    research proposes, but not by much. `design_cycle_window` exists so a caller
    can align; this test exists so the gap cannot widen unnoticed.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    straddling_start = QUARTER_START - dt.timedelta(weeks=3)
    assert design_week_index(straddling_start) % DESIGN_CYCLE_WEEKS != 0

    _write_quarter(
        conn, seed, slots=4, weeks=DESIGN_CYCLE_WEEKS, start=straddling_start
    )
    audit = audit_calendar_correlation(
        conn,
        asset_id=seed.asset_id,
        start=straddling_start,
        end=straddling_start + dt.timedelta(weeks=DESIGN_CYCLE_WEEKS),
        ceiling=ASSUMED_CEILING,
    )
    assert audit.passed, audit.describe()
    assert audit.worst is not None
    assert 0.15 < audit.worst.value < 0.30, (
        f"the straddled figure moved: {audit.describe()}. Measured 0.244 on "
        f"2026-09-06; a large move in either direction means the design "
        f"changed and the docstring's numbers are now wrong."
    )

    # And the aligned window this helper points at is where the guarantee is.
    first, following = design_cycle_window(design_week_index(straddling_start))
    assert following - first == DESIGN_CYCLE_WEEKS
    assert first <= design_week_index(straddling_start) < following


def test_the_window_is_half_open_so_adjacent_quarters_do_not_double_count(
    clean_b5_tables,
):
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    _write_quarter(conn, seed, slots=10, weeks=2)

    first_week_only = audit_calendar_correlation(
        conn,
        asset_id=seed.asset_id,
        start=QUARTER_START,
        end=QUARTER_START + dt.timedelta(weeks=1),
        ceiling=ASSUMED_CEILING,
    )
    second_week_only = audit_calendar_correlation(
        conn,
        asset_id=seed.asset_id,
        start=QUARTER_START + dt.timedelta(weeks=1),
        end=QUARTER_START + dt.timedelta(weeks=2),
        ceiling=ASSUMED_CEILING,
    )
    both = audit_calendar_correlation(
        conn,
        asset_id=seed.asset_id,
        start=QUARTER_START,
        end=QUARTER_START + dt.timedelta(weeks=2),
        ceiling=ASSUMED_CEILING,
    )
    assert first_week_only.items + second_week_only.items == both.items == 20


def test_an_empty_window_reports_every_pair_unmeasurable_and_does_not_pass(
    clean_b5_tables,
):
    """
    Zero rows is not a clean calendar. A `passed` that ignored an empty window
    would give a green audit to an asset that planned nothing at all.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    audit = audit_calendar_correlation(
        conn,
        asset_id=seed.asset_id,
        start=QUARTER_START,
        end=QUARTER_START + dt.timedelta(weeks=DESIGN_CYCLE_WEEKS),
        ceiling=ASSUMED_CEILING,
    )
    assert audit.items == 0
    assert len(audit.unmeasurable) == 15
    assert audit.measured == ()
    assert not audit.passed
    assert all(p.unmeasurable == "empty_table" for p in audit.pairs)


def test_an_inverted_or_empty_window_is_refused(clean_b5_tables):
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    with pytest.raises(ValueError):
        audit_calendar_correlation(
            conn,
            asset_id=seed.asset_id,
            start=QUARTER_START,
            end=QUARTER_START,
            ceiling=ASSUMED_CEILING,
        )
    with pytest.raises(ValueError):
        audit_calendar_correlation(
            conn,
            asset_id=seed.asset_id,
            start=QUARTER_START,
            end=QUARTER_START - dt.timedelta(days=1),
            ceiling=ASSUMED_CEILING,
        )


def test_a_single_level_attribute_is_reported_unmeasurable_not_zero(clean_b5_tables):
    """
    The audit's version of the degenerate-table refusal. A channel whose
    vocabulary offers one cta_type produces five pairs nobody can measure, and
    the audit must say so rather than report five confident zeroes.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    narrow = ChannelVocabulary.model_validate({**VOCABULARY, "cta_type": ["follow"]})
    _write_quarter(conn, seed, slots=10, weeks=2, vocab=narrow)

    audit = audit_calendar_correlation(
        conn,
        asset_id=seed.asset_id,
        start=QUARTER_START,
        end=QUARTER_START + dt.timedelta(weeks=2),
        ceiling=ASSUMED_CEILING,
    )
    unmeasurable = {p.pair for p in audit.unmeasurable}
    assert len(unmeasurable) == 5
    assert all("cta_type" in pair for pair in unmeasurable)
    assert all(p.unmeasurable == "degenerate_table" for p in audit.unmeasurable)
    assert not audit.passed, (
        "a pair nobody could measure is a pair nobody checked, so the audit's "
        "claim about all 15 pairs is not established"
    )
    assert audit.offenders == (), (
        "unmeasurable is not the same failure as confounded, and the two must "
        "stay distinguishable"
    )


# ---------------------------------------------------------------------------
# 5. No correlation constant may exist in production code (RESEARCH Pitfall 2)
# ---------------------------------------------------------------------------

STRATEGY_DIR = pathlib.Path(__file__).resolve().parents[1] / "strategy"
PRODUCTION_STRATEGY_FILES = sorted(STRATEGY_DIR.glob("*.py"))

#: Identifier fragments that mark a value as a correlation statistic or its
#: ceiling. A comparison between one of these and a bare number is the shape
#: RESEARCH Pitfall 2 names as the warning sign.
CORRELATION_WORDS = ("cramer", "correlation", "ceiling", "association", "chi_squared")

#: The only numbers a correlation value may legitimately be compared against.
#:
#: 0 and 1 are Cramer's V's DEFINITIONAL bounds, not a chosen threshold -- the
#: statistic cannot leave [0, 1], so `0.0 < ceiling <= 1.0` is a range check on
#: an argument, not a governance decision. Every other number is a threshold
#: somebody picked.
#:
#: This narrowing was forced by a real hit: the first version of this scan
#: flagged `strategy/correlation.py`'s own validation of a caller-supplied
#: ceiling, which is the "flag the guard, delete the guard" trap
#: `agents/options.py` warns about. The narrowing is proved not to be a no-op
#: by `test_the_literal_scanner_catches_a_real_hardcoded_ceiling`, which feeds
#: it four thresholds somebody might actually pick.
STATISTIC_BOUNDS = (0, 1)


def _literal_correlation_comparisons(source: str) -> list[str]:
    offenders: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Compare):
            continue
        operands = [node.left, *node.comparators]
        numbers = [
            o.value
            for o in operands
            if isinstance(o, ast.Constant)
            and isinstance(o.value, (int, float))
            and not isinstance(o.value, bool)
        ]
        if not numbers or all(value in STATISTIC_BOUNDS for value in numbers):
            continue
        mentions = any(
            any(word in ast.unparse(o).lower() for word in CORRELATION_WORDS)
            for o in operands
            if not isinstance(o, ast.Constant)
        )
        if mentions:
            offenders.append(ast.unparse(node))
    return offenders


def test_no_strategy_module_compares_a_correlation_against_a_bare_number():
    """
    Pitfall 2's warning sign, mechanised.

    The ceiling may only enter through `config.settings`. A literal compared
    against a Cramer's V would be a governance decision made in a diff, and it
    would read as perfectly ordinary code.
    """
    offenders = {}
    for path in PRODUCTION_STRATEGY_FILES:
        found = _literal_correlation_comparisons(path.read_text(encoding="utf-8"))
        if found:
            offenders[path.name] = found
    assert offenders == {}, offenders


@pytest.mark.parametrize("threshold", ["0.3", "0.15", "0.5", "0.99"])
def test_the_literal_scanner_catches_a_real_hardcoded_ceiling(threshold):
    """
    The scanner is not a no-op, and the STATISTIC_BOUNDS narrowing did not turn
    it into one: four thresholds somebody might plausibly pick are all caught,
    in each of the three shapes the comparison can take.
    """
    assert _literal_correlation_comparisons(
        f"if cramers_v(t) > {threshold}:\n    pass\n"
    )
    assert _literal_correlation_comparisons(f"ok = {threshold} >= correlation_value\n")
    assert _literal_correlation_comparisons(
        f"if pair.correlation_ceiling == {threshold}:\n    pass\n"
    )


def test_the_literal_scanner_does_not_flag_a_settings_read_or_a_range_check():
    """
    The two shapes that must NOT trip it, or the narrowing would have been
    bought by deleting the check somebody then removes as noise.
    """
    assert not _literal_correlation_comparisons("if value >= ceiling:\n    pass\n")
    assert not _literal_correlation_comparisons(
        "if 0.0 < resolved_ceiling <= 1.0:\n    pass\n"
    )
    assert not _literal_correlation_comparisons(
        "if not (0 <= correlation <= 1):\n    pass\n"
    )


def test_the_only_place_zero_point_three_appears_is_prose():
    """
    0.3 is `[ASSUMED]`. It may live in the invariants comment and in this test
    file's explicit argument, and nowhere in `strategy/` at all.
    """
    for path in PRODUCTION_STRATEGY_FILES:
        source = path.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Constant) and isinstance(node.value, float):
                assert node.value != 0.3, f"{path.name} carries a literal 0.3"

    invariants = (STRATEGY_DIR.parent / "config" / "invariants.yaml").read_text(
        encoding="utf-8"
    )
    assert "pairwise_correlation_ceiling: null" in invariants
    assert "0.3" in invariants, "the recommendation must be recorded for the operator"
    assert "Assumption A1" in invariants


# ---------------------------------------------------------------------------
# Helpers: calendars written by the real allocator, and one deliberately bad
# ---------------------------------------------------------------------------


def _tactic_for(conn, seed) -> int:
    from strategy import insert_strategy

    channel_strategy = insert_strategy(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        level="channel",
        output=StrategyOutput.model_validate(channel_payload()),
        created_by_agent="smm",
    )
    output = TacticOutput.model_validate(tactic_payload())
    return int(
        conn.execute(
            "INSERT INTO tactics (strategy_id, owner_agent, description, "
            " target_kpi, mechanism, eval_window_days, status) "
            "VALUES (%s, %s, %s, %s, %s, %s, 'draft') RETURNING id",
            (
                channel_strategy.id,
                output.owner_agent,
                output.description,
                output.target_kpi,
                output.mechanism,
                output.eval_window_days,
            ),
        ).fetchone()[0]
    )


def _write_quarter(conn, seed, *, slots, weeks, start=None, vocab=None):
    """Consecutive weeks written by the PRODUCTION allocator."""
    start = start or QUARTER_START
    tactic_id = _tactic_for(conn, seed)
    for week in range(weeks):
        build_week_calendar(
            conn,
            asset_id=seed.asset_id,
            channel_id=seed.channel_id,
            tactic_id=tactic_id,
            week_start=start + dt.timedelta(weeks=week),
            slots=slots,
            vocabulary=vocab or vocabulary(),
            floor=TEST_EXPLORATION_FLOOR,
        )


def _write_collapsed_quarter(conn, seed, *, slots, weeks):
    """
    The same quarter with hook_type pinned to time_block, written directly.

    Written by hand rather than by breaking the allocator, so the negative case
    cannot pass because of a mutation somebody left behind. The SHAPE is one
    production can produce: same columns, same vocabulary, one item per slot,
    every attributes row present -- the only difference is which combination
    landed in each slot.
    """
    tactic_id = _tactic_for(conn, seed)
    hooks = list(VOCABULARY["hook_type"])
    blocks = list(VOCABULARY["time_block"])
    assert len(hooks) == len(blocks)

    index = 0
    with conn.transaction():
        for week in range(weeks):
            base = QUARTER_START + dt.timedelta(weeks=week)
            designed = assign_attribute_combinations(
                vocabulary(), slots, design_week_index(base)
            )
            for slot in range(slots):
                attributes = dict(designed[slot])
                attributes["time_block"] = blocks[hooks.index(attributes["hook_type"])]
                content_item_id = conn.execute(
                    "INSERT INTO content_items "
                    "(asset_id, tactic_id, kind, planned_for, is_exploration, "
                    " status) VALUES (%s, %s, 'video', %s, false, 'planned') "
                    "RETURNING id",
                    (
                        seed.asset_id,
                        tactic_id,
                        base + dt.timedelta(hours=slot * 168 / slots),
                    ),
                ).fetchone()[0]
                conn.execute(
                    "INSERT INTO content_attributes "
                    "(content_item_id, hook_type, format, topic_cluster, "
                    " cta_type, length_bucket, time_block) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    (
                        content_item_id,
                        *[attributes[column] for column in CATEGORICAL_COLUMNS],
                    ),
                )
                index += 1
