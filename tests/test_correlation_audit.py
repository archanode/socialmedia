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
    VocabularyNotDeclared,
    attribute_pairs,
    audit_calendar_correlation,
    chi_squared,
    contingency_table,
    cramers_v,
    declared_levels,
)
from config.story_types import STORY_TYPES
from tests.seeded_strategy import (
    VOCABULARY,
    channel_payload,
    seed_strategy_inputs,
    tactic_payload,
)

#: 05-RESEARCH's Assumption A1. A TEST argument, never a default. See the
#: module docstring and the comment on the invariants key.
ASSUMED_CEILING = 0.3

#: The 15 pairs of the six DESIGN columns, and the six pairs `story_type` (038)
#: added. The design's measured guarantees are claims about the first set;
#: story_type is nested in the video lane, balanced in its own pass, and its
#: pairs are measured on video rows only (`strategy.correlation.NESTED_COLUMNS`).
DESIGN_PAIRS = tuple(pair for pair in attribute_pairs() if "story_type" not in pair)
STORY_PAIRS = tuple(pair for pair in attribute_pairs() if "story_type" in pair)


def _design_worst(audit):
    return max(
        (p for p in audit.measured if p.pair in DESIGN_PAIRS), key=lambda p: p.value
    )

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
# 3. The ceiling is the operator's, and the operator has now set it
# ---------------------------------------------------------------------------


@pytest.fixture()
def ceiling_in_force(monkeypatch):
    """
    Put a chosen `pairwise_correlation_ceiling` in force for one test -- `None`
    meaning UNSET.

    THE STATE THIS FIXTURE REPLACES, 2026-09-19. Until today the key really was
    null in `config/invariants.yaml`, so the fail-closed tests below could reach
    the refusal just by reading the operator's file. The operator has now made
    the decision the null was waiting for (0.15, the tight end of the range the
    key's own comment lays out), and every test that reached the refusal through
    the real file started failing -- not because the refusal broke, but because
    the precondition did.

    The fail-closed property has not stopped mattering: the operator can clear
    the number again, and a fresh asset's file starts unset. So the unset state
    is INJECTED here instead of borrowed from disk, which is what it should
    always have been -- a test that depends on a governance file holding one
    particular value is a test that breaks when governance happens.

    Patching the parsed cache is sound for THIS getter specifically:
    `get_pairwise_correlation_ceiling` reads `load_invariants()` with no
    refresh. `get_spend_cap` does refresh, and the same trick was silently dead
    there for months -- see `tests/test_spend_guard.py::inject_cap`.
    """

    def _force(value):
        settings.load_invariants(refresh=True)
        patched = dict(settings.load_invariants())
        patched["pairwise_correlation_ceiling"] = value
        monkeypatch.setattr(settings, "_cache", patched)

    return _force


def test_the_invariants_key_exists_and_carries_the_operators_number():
    """
    The key EXISTS and holds a number an operator chose.

    Both halves were load-bearing when the value was null -- an absent key reads
    as an oversight, a null one as a decision not yet made -- and the second
    half is what changed: the decision has been made. What is asserted is the
    RANGE, not the number. Pinning 0.15 here would make the test a second,
    shadow copy of the governance value, so the next operator edit would "fail
    the suite" and get argued with instead of applied.

    Cramer's V is defined on (0, 1]: a ceiling of 0 would refuse every calendar
    including a perfectly balanced one, and there is nothing above 1 to permit.
    """
    settings.load_invariants(refresh=True)
    invariants = settings.load_invariants()
    assert "pairwise_correlation_ceiling" in invariants, (
        "the key must EXIST; an absent key reads as an oversight rather than "
        "as a decision"
    )
    ceiling = invariants["pairwise_correlation_ceiling"]
    assert ceiling is not None, (
        "null means the governance decision has not been made and the audit "
        "refuses; if that is deliberate, this assertion is the place to say so"
    )
    assert 0.0 < float(ceiling) <= 1.0


def test_the_getter_refuses_while_the_ceiling_is_unset(ceiling_in_force):
    ceiling_in_force(None)
    with pytest.raises(CorrelationCeilingNotConfigured) as caught:
        settings.get_pairwise_correlation_ceiling()
    assert "invariants.yaml" in str(caught.value)


def test_the_refusal_is_an_invariant_not_set_so_existing_handlers_still_work(
    ceiling_in_force,
):
    """
    Subclassing is the whole point: every `except InvariantNotSet` already
    written -- in the stage bodies, in the spend guard's callers -- keeps
    catching this without being told about a new exception type.
    """
    assert issubclass(CorrelationCeilingNotConfigured, InvariantNotSet)
    ceiling_in_force(None)
    with pytest.raises(InvariantNotSet):
        settings.get_pairwise_correlation_ceiling()


def test_the_audit_refuses_when_no_ceiling_is_supplied(
    clean_b5_tables, ceiling_in_force
):
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    _write_quarter(conn, seed, slots=10, weeks=1)
    ceiling_in_force(None)
    with pytest.raises(CorrelationCeilingNotConfigured):
        audit_calendar_correlation(
            conn,
            asset_id=seed.asset_id,
            channel_id=seed.channel_id,
            vocabulary=vocabulary(),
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
            channel_id=seed.channel_id,
            vocabulary=vocabulary(),
            start=QUARTER_START,
            end=QUARTER_START + dt.timedelta(weeks=1),
            ceiling=bad,
        )


@pytest.mark.parametrize("value", [0.3, "0.3", 1.0])
def test_the_getter_reads_whatever_the_operator_configured(ceiling_in_force, value):
    """
    The getter reads the operator's number, whatever it is, and a string parses.

    Injected rather than written to the governance file, which no test in this
    repository may do -- REQ-008 makes that file read-only to agents, and a test
    that edits it is an agent editing it.

    The string case is not a curiosity: a YAML value can come back quoted, and a
    getter that returned '0.15' to a `<` comparison would raise deep inside the
    audit rather than here.
    """
    ceiling_in_force(value)
    assert settings.get_pairwise_correlation_ceiling() == float(value)

    # And clearing it restores the refusal -- the fail-closed direction is a
    # property of the getter, not a leftover of the file having been null.
    ceiling_in_force(None)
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
        channel_id=seed.channel_id,
        vocabulary=vocabulary(),
        start=QUARTER_START,
        end=QUARTER_START + dt.timedelta(weeks=DESIGN_CYCLE_WEEKS),
        ceiling=ASSUMED_CEILING,
    )

    assert audit.items == 10 * DESIGN_CYCLE_WEEKS
    assert len(audit.pairs) == 21 == len(attribute_pairs())
    assert len(DESIGN_PAIRS) == 15 and len(STORY_PAIRS) == 6
    assert audit.unmeasurable == ()
    assert audit.offenders == (), audit.describe()
    assert audit.passed

    videos = conn.execute(
        "SELECT count(*) FROM content_items WHERE asset_id = %s AND kind = 'video'",
        (seed.asset_id,),
    ).fetchone()[0]
    # Evidence, not a bare bool: every pair carries a number and an n -- the
    # whole window for a design pair, the video rows for a story_type pair.
    for pair in audit.pairs:
        assert pair.value is not None
        assert 0.0 <= pair.value <= 1.0
        assert pair.n == (audit.items if pair.pair in DESIGN_PAIRS else videos)
    assert 0 < videos < audit.items
    assert _design_worst(audit).value < 0.10, audit.describe()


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
        channel_id=seed.channel_id,
        vocabulary=vocabulary(),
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
        channel_id=seed.channel_id,
        vocabulary=vocabulary(),
        start=straddling_start,
        end=straddling_start + dt.timedelta(weeks=DESIGN_CYCLE_WEEKS),
        ceiling=ASSUMED_CEILING,
    )
    # The DESIGN pairs: story_type's pairs at four posts a week sit over this
    # ceiling on cell arithmetic alone (see the allocator's docstring), which
    # is a different finding from the one this test pins.
    assert all(
        p.value < ASSUMED_CEILING for p in audit.measured if p.pair in DESIGN_PAIRS
    ), audit.describe()
    assert 0.15 < _design_worst(audit).value < 0.30, (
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
        channel_id=seed.channel_id,
        vocabulary=vocabulary(),
        start=QUARTER_START,
        end=QUARTER_START + dt.timedelta(weeks=1),
        ceiling=ASSUMED_CEILING,
    )
    second_week_only = audit_calendar_correlation(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        vocabulary=vocabulary(),
        start=QUARTER_START + dt.timedelta(weeks=1),
        end=QUARTER_START + dt.timedelta(weeks=2),
        ceiling=ASSUMED_CEILING,
    )
    both = audit_calendar_correlation(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        vocabulary=vocabulary(),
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
        channel_id=seed.channel_id,
        vocabulary=vocabulary(),
        start=QUARTER_START,
        end=QUARTER_START + dt.timedelta(weeks=DESIGN_CYCLE_WEEKS),
        ceiling=ASSUMED_CEILING,
    )
    assert audit.items == 0
    assert len(audit.unmeasurable) == 21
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
            channel_id=seed.channel_id,
            vocabulary=vocabulary(),
            start=QUARTER_START,
            end=QUARTER_START,
            ceiling=ASSUMED_CEILING,
        )
    with pytest.raises(ValueError):
        audit_calendar_correlation(
            conn,
            asset_id=seed.asset_id,
            channel_id=seed.channel_id,
            vocabulary=vocabulary(),
            start=QUARTER_START,
            end=QUARTER_START - dt.timedelta(days=1),
            ceiling=ASSUMED_CEILING,
        )


def test_a_single_level_attribute_is_reported_unmeasurable_not_zero(clean_b5_tables):
    """
    The audit's version of the degenerate-table refusal. A channel whose
    vocabulary offers one cta_type produces six pairs nobody can measure (five
    design pairs and cta_type x story_type), and the audit must say so rather
    than report six confident zeroes.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    narrow = ChannelVocabulary.model_validate({**VOCABULARY, "cta_type": ["follow"]})
    _write_quarter(conn, seed, slots=10, weeks=2, vocab=narrow)

    # The channel's OWN vocabulary, which is the narrow one it planned with.
    # Passing the wide one would declare two cta_type levels the calendar was
    # never allowed to draw -- and `cramers_v` counts levels ACTUALLY USED, so
    # the pair would still be refused; the refusal would just be answering a
    # question about a vocabulary this channel does not have.
    audit = audit_calendar_correlation(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        vocabulary=narrow,
        start=QUARTER_START,
        end=QUARTER_START + dt.timedelta(weeks=2),
        ceiling=ASSUMED_CEILING,
    )
    unmeasurable = {p.pair for p in audit.unmeasurable}
    assert len(unmeasurable) == 6
    assert all("cta_type" in pair for pair in unmeasurable)
    assert all(p.unmeasurable == "degenerate_table" for p in audit.unmeasurable)
    assert not audit.passed, (
        "a pair nobody could measure is a pair nobody checked, so the audit's "
        "claim about all 21 pairs is not established"
    )
    # Design pairs only: two weeks hold 13 videos over eight story types, so
    # story_type's pairs are genuinely over the ceiling here, which is a
    # different (and correct) finding from the one this test is about.
    assert [p for p in audit.offenders if p.pair in DESIGN_PAIRS] == [], (
        "unmeasurable is not the same failure as confounded, and the two must "
        "stay distinguishable"
    )


# ---------------------------------------------------------------------------
# 4b. WR-06: ONE channel, and its OWN declared vocabulary
#
# 05-VERIFICATION called this the reason criterion 5 is NOT MET rather than
# merely blocked: with a ceiling set and a caller wired, the number the audit
# produced would still not have been the number the criterion asks about.
# `_load_window` filtered on `asset_id` alone, and `contingency_table` was
# called with no declared levels.
# ---------------------------------------------------------------------------

#: A second channel's vocabulary, DISJOINT from `VOCABULARY` at every column.
#:
#: Disjoint on purpose and not as an exaggeration. Each channel's vocabulary is
#: chosen by its own SMM call from its own platform's constraints, so two
#: channels sharing no level is a state the cascade can produce; and it is the
#: state that makes the pooled window's damage MEASURABLE rather than a matter
#: of degree. A partial overlap would confound the number by an amount nobody
#: could pin, which is worse to reason about and impossible to assert on.
OTHER_VOCABULARY = {
    "hook_type": ["b_question", "b_statement", "b_stat"],
    "format": ["b_talking_head", "b_broll", "b_screen"],
    "topic_cluster": ["b_howto", "b_bts"],
    "cta_type": ["b_follow", "b_comment"],
    "length_bucket": ["b_short", "b_medium"],
    "time_block": ["b_morning", "b_midday", "b_evening"],
    # REQUIRED on the model since the allocator's lane fix, and not optional
    # here just because this file only cares about correlation: every format
    # declares the lane it generates on, so a vocabulary that skips it is one
    # the cascade could never have produced. Deliberately NOT all one value,
    # for the reason `seeded_strategy.VOCABULARY` states -- a double where
    # every format is `video` lets the allocator collapse to a constant and
    # still pass, which is the defect the field exists to stop.
    "format_lanes": {
        "b_talking_head": "video",
        "b_broll": "video",
        "b_screen": "image",
    },
}


#: `VOCABULARY` with the metadata stripped: what `declared_levels` is actually
#: for.
#:
#: THE DISTINCTION THIS FILE LOST, 2026-09-19. `seeded_strategy.VOCABULARY` is a
#: MODEL-OUTPUT DOUBLE -- the payload a live SMM call has to produce -- and it
#: grew `format_lanes` when the allocator learned to route formats to a
#: generation lane. `declared_levels` takes something else: a mapping of the six
#: CATEGORICAL columns to their levels. The two were the same object only while
#: the payload happened to contain exactly those six keys, and handing one to
#: the other stopped working the moment it did not.
#:
#: `declared_levels` is RIGHT to refuse the extra key -- a level list nothing
#: reads is a level list somebody will trust -- and production never hands it
#: one: `learning_stage` filters to `CATEGORICAL_COLUMNS` before the call, and
#: `ChannelVocabulary.columns()` excludes `_NON_COLUMN_FIELDS`. This constant is
#: the same filter, so the mapping path is exercised with the shape production
#: actually passes it.
VOCABULARY_COLUMNS = {
    column: values
    for column, values in VOCABULARY.items()
    if column in CATEGORICAL_COLUMNS
}


def other_vocabulary() -> ChannelVocabulary:
    return ChannelVocabulary.model_validate(OTHER_VOCABULARY)


def _second_channel(conn, seed) -> int:
    """A second active channel on the SAME asset. §B5 permits many."""
    return int(
        conn.execute(
            "INSERT INTO channels (asset_id, platform, handle, follower_tier, "
            " autonomy_level, status) "
            "VALUES (%s, 'instagram', '@seeded_second_channel', 'nano', "
            " 'gated', 'active') RETURNING id",
            (seed.asset_id,),
        ).fetchone()[0]
    )


def _pooled_observations(conn, seed) -> list[dict]:
    """
    Every attributes row of the ASSET in the quarter -- the pre-fix window.

    Written out here rather than by calling the old `_load_window` (which no
    longer exists) so the comparison is against a query anybody can read, not
    against a deleted implementation.
    """
    selected = ", ".join(f"ca.{column}" for column in CATEGORICAL_COLUMNS)
    rows = conn.execute(
        f"SELECT {selected} FROM content_attributes ca "
        "  JOIN content_items ci ON ci.id = ca.content_item_id "
        " WHERE ci.asset_id = %s AND ci.planned_for >= %s AND ci.planned_for < %s "
        " ORDER BY ci.planned_for, ci.id",
        (seed.asset_id, QUARTER_START,
         QUARTER_START + dt.timedelta(weeks=DESIGN_CYCLE_WEEKS)),
    ).fetchall()
    return [dict(zip(CATEGORICAL_COLUMNS, row)) for row in rows]


def test_pooling_two_channels_manufactures_the_confound_the_audit_hunts(
    clean_b5_tables,
):
    """
    WR-06's first half, measured on both sides of the fix in one test.

    Two channels of one asset, each planned by the production allocator over the
    SAME cycle-aligned quarter, each from its own vocabulary. Measured
    2026-09-06 on this project's own vocabulary at 10 posts/week over 13 weeks:

        per channel   all 15 pairs 0.015 - 0.033   (worst: hook_type x length_bucket)
        POOLED        all 15 pairs 0.448 - 0.578   (min:   hook_type x format)

    Every pair of the pooled read clears 0.3 -- the ceiling the research
    proposes -- by a wide margin, while each channel's own design sits an order
    of magnitude below it. The pooled number is not measuring the calendar. It
    is measuring the fact that the asset has two channels.

    NOT 1.0, and the reason is worth writing down because 1.0 was this test's
    first (wrong) guess. Two disjoint vocabularies make each contingency table
    block-diagonal, and a row tells you which BLOCK but not which cell inside
    it -- strong association, not a functional relationship. So the pre-fix
    audit would not even have failed in an obviously broken way; it would have
    reported a plausible-looking 0.45-0.58 that an operator could mistake for a
    real finding about hooks and formats.

    THE INTERACTION WITH `design_cycle_window`, which is the thing worth saying:
    this window is ALIGNED. `QUARTER_START` starts a design cycle, so the
    allocator's own advice -- align the window or take a weaker measurement --
    was followed exactly, and it bought nothing. Alignment fixes a window that
    straddles two truncated designs OF ONE CHANNEL; it has no purchase at all on
    a window holding two channels' complete designs at once. So the two are
    independent controls and both are needed: `design_cycle_window` for WHEN,
    the channel scope for WHOSE. Before this fix an aligned two-channel quarter
    read 1.0 while looking like the recommended usage.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    assert design_week_index(QUARTER_START) % DESIGN_CYCLE_WEEKS == 0, (
        "this test's claim is about an ALIGNED window; the fixture drifted"
    )

    channel_b = _second_channel(conn, seed)
    _write_quarter(conn, seed, slots=10, weeks=DESIGN_CYCLE_WEEKS)
    _write_quarter_for_channel(
        conn, seed, channel_b, slots=10, weeks=DESIGN_CYCLE_WEEKS,
        vocab=other_vocabulary(),
    )

    window = {
        "start": QUARTER_START,
        "end": QUARTER_START + dt.timedelta(weeks=DESIGN_CYCLE_WEEKS),
        "ceiling": ASSUMED_CEILING,
    }
    first = audit_calendar_correlation(
        conn, asset_id=seed.asset_id, channel_id=seed.channel_id,
        vocabulary=vocabulary(), **window,
    )
    second = audit_calendar_correlation(
        conn, asset_id=seed.asset_id, channel_id=channel_b,
        vocabulary=other_vocabulary(), **window,
    )

    for audit, channel in ((first, seed.channel_id), (second, channel_b)):
        assert audit.channel_id == channel
        assert audit.items == 10 * DESIGN_CYCLE_WEEKS, (
            "the window pooled channels or dropped rows"
        )
        assert audit.passed, audit.describe()
        assert _design_worst(audit).value < 0.05, audit.describe()

    # The same rows, read the way the audit read them before this fix.
    pooled = _pooled_observations(conn, seed)
    assert len(pooled) == 2 * 10 * DESIGN_CYCLE_WEEKS
    pooled_values = [
        cramers_v(
            contingency_table(pooled, row_attribute=row, column_attribute=column)
        )
        for row, column in DESIGN_PAIRS
    ]
    assert len(pooled_values) == 15
    assert min(pooled_values) > ASSUMED_CEILING, (
        f"pooling two disjoint-vocabulary channels must put EVERY pair over a "
        f"plausible ceiling; the weakest measured {min(pooled_values):.4f}"
    )
    assert 0.40 < min(pooled_values) < 0.50, (
        f"the pooled figure moved: {min(pooled_values):.4f}. Measured 0.4476 on "
        f"2026-09-06; a large move means the design changed and this "
        f"docstring's numbers are now wrong."
    )
    assert 0.55 < max(pooled_values) < 0.62, f"{max(pooled_values):.4f}"

    # The gap, stated as the comparison the fix is about: every pooled pair is
    # worse than the worst per-channel pair, by more than a factor of ten.
    worst_per_channel = max(_design_worst(first).value, _design_worst(second).value)
    assert worst_per_channel < 0.05
    assert min(pooled_values) > 10 * worst_per_channel


def test_an_item_no_tactic_claims_is_not_evidence_about_a_channel(clean_b5_tables):
    """
    WR-06's join, from the excluded side.

    `content_items.tactic_id` is nullable and production holds four such rows --
    Phase 3 hand-writes, and `ops.submit` writes more. An item no tactic claims
    reaches no channel, belongs to no channel's design, and must not land in a
    channel's measurement. The INNER join is what excludes it, so this test is
    what notices if somebody makes the join LEFT to "not lose rows".
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    _write_quarter(conn, seed, slots=10, weeks=2)

    orphan = int(
        conn.execute(
            "INSERT INTO content_items (asset_id, tactic_id, kind, planned_for, "
            " is_exploration, status) "
            "VALUES (%s, NULL, 'video', %s, false, 'planned') RETURNING id",
            (seed.asset_id, QUARTER_START + dt.timedelta(days=1)),
        ).fetchone()[0]
    )
    columns = ", ".join(CATEGORICAL_COLUMNS)
    first_levels = {**VOCABULARY, "story_type": ["listicle"]}
    placeholders = ", ".join(["%s"] * (1 + len(CATEGORICAL_COLUMNS)))
    conn.execute(
        f"INSERT INTO content_attributes (content_item_id, {columns}) "
        f"VALUES ({placeholders})",
        (orphan, *[first_levels[column][0] for column in CATEGORICAL_COLUMNS]),
    )

    audit = audit_calendar_correlation(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        vocabulary=vocabulary(),
        start=QUARTER_START,
        end=QUARTER_START + dt.timedelta(weeks=2),
        ceiling=ASSUMED_CEILING,
    )
    assert audit.items == 20, (
        "an item with no tactic reached a channel's audit; it belongs to no "
        "channel's design"
    )


def test_a_level_outside_the_channels_declared_vocabulary_is_refused(
    clean_b5_tables,
):
    """
    WR-06's second half: the refusal 05-02 built now runs on THIS path.

    Declared levels were never passed, so the level set was whatever the window
    happened to hold and an out-of-vocabulary value quietly became a new level.
    A calendar drawing outside its own design is a defect, and a defect reported
    as one more level is a defect reported as more variety.

    It PROPAGATES rather than being folded into `unmeasurable`: reporting it per
    pair would leave the audit answering confidently for the other fourteen
    while one of them is built on rows the design did not authorise.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    _write_quarter(conn, seed, slots=10, weeks=2)

    conn.execute(
        "UPDATE content_attributes SET hook_type = 'not_in_the_vocabulary' "
        " WHERE content_item_id = ("
        "   SELECT id FROM content_items WHERE asset_id = %s "
        "    ORDER BY id LIMIT 1)",
        (seed.asset_id,),
    )

    with pytest.raises(UnknownAttributeLevel) as caught:
        audit_calendar_correlation(
            conn,
            asset_id=seed.asset_id,
            channel_id=seed.channel_id,
            vocabulary=vocabulary(),
            start=QUARTER_START,
            end=QUARTER_START + dt.timedelta(weeks=2),
            ceiling=ASSUMED_CEILING,
        )
    assert "not_in_the_vocabulary" in str(caught.value)
    assert "declared levels" in str(caught.value)


def test_the_channel_and_the_vocabulary_have_no_defaults():
    """
    Neither WR-06 half may be re-opened by omitting an argument.

    A `channel_id=None` meaning "every channel" IS the pooled window, and a
    `vocabulary=None` meaning "whatever turned up" IS the derived level set. So
    both are required keyword arguments and omitting either is a TypeError at
    the call, not a quieter measurement at run time.
    """
    import inspect

    parameters = inspect.signature(audit_calendar_correlation).parameters
    for name in ("channel_id", "vocabulary"):
        assert name in parameters, name
        assert parameters[name].default is inspect.Parameter.empty, (
            f"{name} acquired a default; the WR-06 defect is reachable again"
        )
        assert parameters[name].kind is inspect.Parameter.KEYWORD_ONLY


@pytest.mark.parametrize(
    "bad",
    [
        {column: VOCABULARY[column] for column in list(VOCABULARY)[:5]},
        {**VOCABULARY, "extra_column": ["a", "b"]},
        {**VOCABULARY, "cta_type": []},
        {**VOCABULARY, "cta_type": ["follow", "follow"]},
        "not a mapping",
        None,
    ],
)
def test_an_unusable_declared_vocabulary_is_refused_rather_than_repaired(bad):
    """
    Five shapes, each of which would corrupt the measurement in its own way.

    A missing column makes its five pairs unauditable; an extra one declares
    levels nothing reads; an empty list gives an observation nothing to be
    inside or outside of; a repeated level splits one value's count across two
    cells, which reads as balance. None of them is tidied.
    """
    with pytest.raises(VocabularyNotDeclared):
        declared_levels(bad)


@pytest.mark.parametrize(
    "slots,worst", [(4, 0.0720), (7, 0.0673), (10, 0.0325), (14, 0.0264), (21, 0.0274)]
)
def test_declaring_the_levels_does_not_move_an_honest_calendars_number(slots, worst):
    """
    The fix REFUSES a bad row without changing what a good calendar measures.

    That is the claim a level-declaring change most needs to make and least
    obviously does: declared levels add all-zero rows and columns to the table,
    and if `min(r, c)` counted them, V's denominator would grow and every
    quarter would silently start measuring lower -- a compliance improvement
    made of arithmetic. `cramers_v` counts rows and columns ACTUALLY USED, so it
    does not, and this measures that rather than trusting it: all 21 pairs, both
    ways, at five slot counts -- story_type's on the video rows they are
    measured on.

    The worst-pair figures are the ones REQ-021's traceability entry quotes
    (0.027-0.072 over an aligned quarter), so they are pinned here too -- a
    design change that moved them would otherwise leave that entry quietly
    wrong.
    """
    levels = declared_levels(VOCABULARY_COLUMNS)
    observations = []
    for week in range(DESIGN_CYCLE_WEEKS):
        index = design_week_index(QUARTER_START + dt.timedelta(weeks=week))
        observations += [
            dict(combination)
            for combination in assign_attribute_combinations(
                vocabulary(), slots, index
            )
        ]
    assert len(observations) == slots * DESIGN_CYCLE_WEEKS

    derived_worst = 0.0
    for row, column in attribute_pairs():
        rows = [
            o for o in observations
            if (row, column) in DESIGN_PAIRS or o["story_type"] in STORY_TYPES
        ]
        derived = cramers_v(
            contingency_table(rows, row_attribute=row, column_attribute=column)
        )
        declared = cramers_v(
            contingency_table(
                rows,
                row_attribute=row,
                column_attribute=column,
                row_levels=levels[row],
                column_levels=levels[column],
            )
        )
        assert declared == pytest.approx(derived, abs=1e-12), (
            f"{row} x {column} moved when the levels were declared: "
            f"{derived} -> {declared}"
        )
        if (row, column) in DESIGN_PAIRS:
            derived_worst = max(derived_worst, derived)

    assert derived_worst == pytest.approx(worst, abs=5e-4), (
        f"the aligned quarter's worst pair at {slots} slots/week moved: "
        f"{derived_worst:.4f}, measured {worst} on 2026-09-06"
    )


def test_the_declared_vocabulary_accepts_the_model_the_cascade_produces():
    """
    Non-vacuity, and the duck-typing contract stated as a test.

    `ChannelVocabulary.columns()` is the accessor `strategy/correlation.py`
    reaches for without importing the model -- so if that accessor were renamed,
    this file is where it is noticed rather than at the first production call.
    """
    from_model = declared_levels(vocabulary())
    from_mapping = declared_levels(VOCABULARY_COLUMNS)
    assert from_model == from_mapping
    assert set(from_model) == set(CATEGORICAL_COLUMNS)
    assert from_model["hook_type"] == tuple(VOCABULARY["hook_type"])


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


def test_the_ceiling_lives_in_invariants_and_never_as_a_literal_in_strategy():
    """
    The tripwire that outlived the null: 0.3 is `[ASSUMED]` and may not be code.

    05-RESEARCH proposes Cramer's V at 0.3 and labels it Assumption A1 in the
    same sentence -- a general-statistics convention, sourced from no
    requirement, no brief section and no measurement this project has taken.
    The danger was never the number itself; it was the number reaching
    `strategy/` as a float literal, where later work would cite it as settled.
    That is the [M]-into-fact failure CLAUDE.md names as this project's most
    likely cause of death, and this half of the test is unchanged.

    WHAT CHANGED 2026-09-19: the key is no longer null. It used to assert
    `pairwise_correlation_ceiling: null`, which was a statement about a decision
    being OPEN -- and the operator has now closed it. Asserting a specific value
    in its place would just move the shadow copy, so what is asserted is that
    the ceiling lives in the governance file at all, which is the property that
    has to hold whatever number it holds. The recommendation and its `[ASSUMED]`
    label stay required in the file: an operator revisiting the number needs to
    read that 0.3 was a textbook default and not a finding.
    """
    for path in PRODUCTION_STRATEGY_FILES:
        source = path.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Constant) and isinstance(node.value, float):
                assert node.value != 0.3, f"{path.name} carries a literal 0.3"

    invariants = (STRATEGY_DIR.parent / "config" / "invariants.yaml").read_text(
        encoding="utf-8"
    )
    assert "pairwise_correlation_ceiling:" in invariants, (
        "the ceiling belongs in the governance file -- if it is not there, "
        "something has moved it into code"
    )
    assert "0.3" in invariants, "the recommendation must be recorded for the operator"
    assert "Assumption A1" in invariants


# ---------------------------------------------------------------------------
# Helpers: calendars written by the real allocator, and one deliberately bad
# ---------------------------------------------------------------------------


def _tactic_for(conn, seed, *, channel_id=None) -> int:
    from strategy import insert_strategy

    channel_strategy = insert_strategy(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id if channel_id is None else channel_id,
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
    _write_quarter_for_channel(
        conn, seed, seed.channel_id, slots=slots, weeks=weeks, start=start,
        vocab=vocab,
    )


def _write_quarter_for_channel(
    conn, seed, channel_id, *, slots, weeks, start=None, vocab=None
):
    """
    The same, for any channel of the asset.

    Split out for WR-06's two-channel test: the calendar reaches a channel
    through its tactic's strategy, so a second channel needs its own channel
    strategy and its own tactic, not merely a different `channel_id` argument.
    """
    start = start or QUARTER_START
    tactic_id = _tactic_for(conn, seed, channel_id=channel_id)
    for week in range(weeks):
        build_week_calendar(
            conn,
            asset_id=seed.asset_id,
            channel_id=channel_id,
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
                    " cta_type, length_bucket, time_block, story_type) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        content_item_id,
                        *[attributes[column] for column in CATEGORICAL_COLUMNS],
                    ),
                )
                index += 1
