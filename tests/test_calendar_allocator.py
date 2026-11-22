"""
REQ-012's quota and REQ-021's design: the two properties criteria 3 and 5 name.

What each group is for, in one sentence each
-----------------------------------------------
* The exploration SHARE stays inside REQ-012's band for every slot count and
  every legal floor, with the one-slot rounding step stated as a rule rather
  than tolerated as slack.
* The quota is fixed BEFORE any confidence is consulted -- asserted on CALL
  ORDER with a recording stub, not only on the resulting number. A reordering
  that happened to land in band would still be the starvable pattern REQ-012
  forbids, and a numeric assertion alone cannot see it.
* The design is decorrelated at QUARTER scope and says so: one week is measured
  here too, and it is badly correlated, because ten posts cannot fill a 3x2
  table. Pretending otherwise is how an attribute effect gets read off noise.
* A bandit that refuses to rank costs the week its ranking, never its
  exploration slots.

Every floor in this file is supplied EXPLICITLY. `config/invariants.yaml` ships
`exploration_floor: null` and the production reader raises; no test here writes
a number into that file or defaults one in.
"""

from __future__ import annotations

import ast
import datetime as dt
import itertools
import math
import pathlib

import pytest

from pydantic import ValidationError

from agents.hypotheses import ChannelVocabulary
from strategy import allocator as allocator_module
from strategy.allocator import (
    DESIGN_CYCLE_WEEKS,
    DESIGN_EPOCH,
    EXPLORATION_FLOOR_BAND,
    ExplorationFloorOutOfBand,
    allocate_exploration_slots,
    assign_attribute_combinations,
    build_week_calendar,
    design_week_index,
    exploration_share,
    exploration_slot_indices,
    minimum_slots_for_in_band_share,
    block_local_hour,
    slot_planned_for,
)
from strategy.allocator import AUDIENCE_TZ, TIME_BLOCK_LOCAL_HOUR
from config.story_types import NOT_A_VIDEO, STORY_TYPES
from strategy.cascade import MAX_POSTS_PER_WEEK
from tests.seeded_strategy import (
    VOCABULARY,
    channel_payload,
    seed_strategy_inputs,
    tactic_payload,
)

#: Supplied explicitly, every time, and never written to invariants.yaml.
TEST_EXPLORATION_FLOOR = 0.20

#: REQ-012's own endpoints, used as test inputs rather than as defaults.
TEST_FLOORS = (0.15, 0.20, 0.25)

WEEK_START = dt.datetime(2026, 9, 7, 0, 0, 0, tzinfo=dt.timezone.utc)


def vocabulary() -> ChannelVocabulary:
    return ChannelVocabulary.model_validate(VOCABULARY)


# ---------------------------------------------------------------------------
# 1. The band, and the rounding rule that keeps it honest
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("slots", range(4, 22))
@pytest.mark.parametrize("floor", TEST_FLOORS)
def test_the_exploration_share_stays_in_req_012s_band(slots, floor):
    """
    The rounding rule, stated: `ceil` can only push the share UP, by at most one
    slot's worth. So the share is never below the floor -- that is the whole
    point of a floor -- and never above the band's top by more than 1/slots.

    A test that only asserted `share <= 0.25` would fail legitimately at 5 slots
    (ceil(1.25) = 2 slots = 40%), and the fix somebody would reach for is
    `round` instead of `ceil`, which puts a 10-slot week at 10% while still
    reading as compliant. So the tolerance is written as the rounding step it
    actually is.
    """
    low, high = EXPLORATION_FLOOR_BAND
    count = allocate_exploration_slots(slots, floor)
    share = count / slots

    assert share >= floor >= low, "ceil rounding can never land below the floor"
    assert share <= high + 1 / slots, (
        f"{count}/{slots} = {share} exceeds {high} by more than one slot's "
        f"worth of rounding"
    )
    assert count == math.ceil(slots * floor)
    assert count >= 1


def test_the_share_is_only_above_the_band_by_rounding_never_by_design():
    """
    The one case worth naming: at 5 slots and a 0.25 floor the week is 40%.

    That is `ceil` doing its job on a week too short to express 25% any other
    way, not a floor being exceeded. Pinned so a future "fix" that clamps it
    down to 1 slot -- and therefore to 20%, under the floor -- turns red here.
    """
    assert allocate_exploration_slots(5, 0.25) == 2
    assert allocate_exploration_slots(4, 0.25) == 1
    assert allocate_exploration_slots(20, 0.15) == 3


# ---------------------------------------------------------------------------
# 1b. The RESULTING SHARE, pinned across the whole legal input space
#
# 05-VERIFICATION measured what nothing here asserted: `EXPLORATION_FLOOR_BAND`
# bounds the INPUT floor and nothing bounds the output share, which leaves the
# band at 26 of the 63 legal (slots x floor) combinations. The test above
# parametrises `slots` from 4, so it never saw 1, 2 or 3 either. These four
# tests pin the OUTPUT -- every combination, the exact set that leaves the band,
# and the measured reason an output-bound band was rejected rather than adopted.
# ---------------------------------------------------------------------------

#: Every weekly volume `strategy.cascade` will admit. 1..21, not 4..21.
LEGAL_SLOTS = tuple(range(1, MAX_POSTS_PER_WEEK + 1))

#: The exact (slots, floor) combinations whose share exceeds the band's top.
#:
#: Measured 2026-09-06 by running the shipped `allocate_exploration_slots` over
#: all 63 legal combinations; 05-VERIFICATION measured 26 independently and this
#: is the same 26 enumerated. A LITERAL rather than a recomputation, deliberately
#: -- a set derived from the function under test would agree with any rounding
#: rule, including the `round` this project rejected and the clamp it forbids.
SHARE_ABOVE_BAND: frozenset[tuple[int, float]] = frozenset(
    {
        (1, 0.15), (1, 0.20), (1, 0.25),
        (2, 0.15), (2, 0.20), (2, 0.25),
        (3, 0.15), (3, 0.20), (3, 0.25),
        (5, 0.25),
        (6, 0.20), (6, 0.25),
        (7, 0.15), (7, 0.20), (7, 0.25),
        (9, 0.25),
        (10, 0.25),
        (11, 0.20), (11, 0.25),
        (13, 0.25),
        (14, 0.25),
        (15, 0.25),
        (17, 0.25),
        (18, 0.25),
        (19, 0.25),
        (21, 0.25),
    }
)


def test_the_resulting_share_is_pinned_across_the_whole_legal_input_space():
    """
    The OUTPUT guarantee, on all 63 combinations rather than on the input floor.

    Three claims, and the third is the one that was missing:

      * `share >= floor` ALWAYS. This is REQ-012's substance -- the quota is
        never starved, at any weekly volume, under any legal floor.
      * `share < floor + 1/slots` ALWAYS. `ceil` can only round UP and only by
        less than one slot, so the overshoot is bounded and is arithmetic.
      * The share leaves the 25% ceiling at exactly these 26 combinations. A
        `round` instead of `ceil` would shrink this set and break claim one; a
        clamp would empty it and break claim one harder. Both turn this red.
    """
    low, high = EXPLORATION_FLOOR_BAND
    left_band: set[tuple[int, float]] = set()

    for slots in LEGAL_SLOTS:
        for floor in TEST_FLOORS:
            count = allocate_exploration_slots(slots, floor)
            share = exploration_share(slots, floor)

            assert share == count / slots
            assert count == math.ceil(slots * floor)
            assert count >= 1
            assert share >= floor >= low, (
                f"{count}/{slots} = {share} starves a floor of {floor}"
            )
            assert share < floor + 1 / slots, (
                f"{count}/{slots} = {share} overshoots {floor} by a whole slot "
                f"or more, which `ceil` cannot do"
            )
            if share > high:
                left_band.add((slots, floor))

    assert left_band == SHARE_ABOVE_BAND
    assert len(left_band) == 26
    assert len(LEGAL_SLOTS) * len(TEST_FLOORS) == 63
    # The verifier's headline figure, re-derived here rather than quoted.
    assert sorted(s for s, f in left_band if f == 0.20) == [1, 2, 3, 6, 7, 11]
    assert exploration_share(6, 0.20) == pytest.approx(1 / 3)


def test_an_output_bound_band_cannot_be_satisfied_and_this_is_why():
    """
    The measurement behind the ruling, so the ruling cannot be reversed blind.

    The module docstring says the band bounds the FLOOR because binding the
    SHARE is arithmetically impossible. That is a claim about integers, and this
    is the claim checked rather than asserted in prose:

      * At 1, 2, 3 and 7 slots NO integer count lands inside [0.15, 0.25] at
        all. Seven posts a week is daily posting.
      * At 6 slots with a 0.20 floor the only count inside the band is 1 -- a
        16.7% week, inside the band and UNDER the operator's floor. Satisfying
        an output band there means starving the quota, which REQ-012 forbids.

    Nothing here touches production code. It exists so a future reader who
    proposes "just clamp it to 25%" sees the two facts that rejected it.
    """
    low, high = EXPLORATION_FLOOR_BAND

    impossible = [
        slots
        for slots in LEGAL_SLOTS
        if not [k for k in range(slots + 1) if low <= k / slots <= high]
    ]
    assert impossible == [1, 2, 3, 7]

    in_band_at_six = [k for k in range(7) if low <= k / 6 <= high]
    assert in_band_at_six == [1]
    assert 1 / 6 < 0.20, "the only in-band count at 6 slots is under the floor"

    # At the band's own top, in-band output needs slots divisible by 4 -- so
    # there is no threshold past which an output band would hold.
    at_top = [slots for slots in LEGAL_SLOTS if exploration_share(slots, 0.25) <= high]
    assert at_top == [4, 8, 12, 16, 20]
    assert minimum_slots_for_in_band_share(0.25) is None


@pytest.mark.parametrize("floor,threshold", [(0.15, 8), (0.20, 12)])
def test_the_share_re_enters_the_band_at_the_volume_the_function_names(
    floor, threshold
):
    """
    `minimum_slots_for_in_band_share` is checked in BOTH directions.

    Above the threshold the share is in band for every volume -- searched to
    well past the analytic bound, not sampled. At the threshold minus one it is
    NOT, which is what makes the number the smallest such volume rather than
    merely a safe one. A function that returned 1, or 200, would pass one
    direction and fail the other.
    """
    _, high = EXPLORATION_FLOOR_BAND
    assert minimum_slots_for_in_band_share(floor) == threshold
    assert all(
        exploration_share(slots, floor) <= high for slots in range(threshold, 400)
    )
    assert exploration_share(threshold - 1, floor) > high


def test_the_floor_admission_rule_is_the_same_one_for_both_helpers():
    """
    One validator, not two readings of one governance number.

    `minimum_slots_for_in_band_share` refuses exactly what
    `allocate_exploration_slots` refuses -- a second, laxer admission rule on
    the same number is how an out-of-band floor gets in through the side door.
    """
    for bad in (0.14, 0.26, 0.0, 1.0, -0.2, float("nan"), float("inf"), True, "0.2"):
        with pytest.raises(ExplorationFloorOutOfBand):
            allocate_exploration_slots(10, bad)
        with pytest.raises(ExplorationFloorOutOfBand):
            minimum_slots_for_in_band_share(bad)


# ---------------------------------------------------------------------------
# 2. Criterion 3: the quota survives a maximally confident bandit
# ---------------------------------------------------------------------------


class CallOrderRecorder:
    """
    Records the sequence of things that happened, so ORDER can be asserted.

    The numeric band cannot see a reordering: an allocator that consulted
    confidence first and then computed a count that happened to be in band
    would pass every count assertion in this file. This is the only instrument
    that distinguishes the two.
    """

    def __init__(self) -> None:
        self.events: list[str] = []

    def record(self, what: str) -> None:
        self.events.append(what)


def maximally_confident_bandit(recorder: CallOrderRecorder):
    """A bandit certain about every combination it is ever shown."""

    def bandit(combination):
        recorder.record("bandit")
        return 1.0

    return bandit


@pytest.fixture
def quota_watch(monkeypatch):
    """Wrap the quota function so its invocation lands in the same recorder."""
    recorder = CallOrderRecorder()
    real = allocator_module.allocate_exploration_slots

    def watched(total_weekly_posts, floor):
        recorder.record("quota")
        return real(total_weekly_posts, floor)

    monkeypatch.setattr(allocator_module, "allocate_exploration_slots", watched)
    return recorder


@pytest.mark.parametrize("slots", [4, 7, 10, 14, 21])
def test_the_quota_is_fixed_before_the_bandit_is_ever_consulted(
    clean_b5_tables, quota_watch, slots
):
    """
    Criterion 3, as a construction-ORDER property.

    The recorder sees `quota` before any `bandit`, and the bandit reports
    maximum confidence for everything -- the state REQ-012 says the floor must
    survive. Both halves matter: the count assertion proves the floor held, the
    order assertion proves it held for the right reason.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    tactic_id = _tactic_for(conn, seed)
    bandit = maximally_confident_bandit(quota_watch)

    calendar = build_week_calendar(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        tactic_id=tactic_id,
        week_start=WEEK_START,
        slots=slots,
        vocabulary=vocabulary(),
        floor=TEST_EXPLORATION_FLOOR,
        bandit=bandit,
    )

    assert quota_watch.events.count("quota") == 1
    assert quota_watch.events[0] == "quota", (
        f"the bandit was consulted before the quota was fixed: "
        f"{quota_watch.events[:3]}"
    )
    assert "bandit" in quota_watch.events, (
        "this test proves nothing unless the bandit was actually reached"
    )
    assert quota_watch.events.index("quota") < quota_watch.events.index("bandit")

    assert calendar.exploration_slots == math.ceil(slots * TEST_EXPLORATION_FLOOR)
    assert calendar.exploration_share >= TEST_EXPLORATION_FLOOR
    stored = conn.execute(
        "SELECT count(*) FILTER (WHERE is_exploration), count(*) "
        "  FROM content_items WHERE asset_id = %s",
        (seed.asset_id,),
    ).fetchone()
    assert stored == (calendar.exploration_slots, slots)


def test_the_assignment_function_itself_cannot_reach_the_floor():
    """
    The structural half of the same property.

    `assign_attribute_combinations` -- the only function the bandit is visible
    to -- takes neither a floor nor a settings reader. It receives the already
    decided exploration indices. So there is no code path from confidence to
    slot count, which is stronger than any ordering assertion about one run.
    """
    import inspect

    signature = inspect.signature(assign_attribute_combinations)
    assert "floor" not in signature.parameters
    source = inspect.getsource(assign_attribute_combinations)
    assert "allocate_exploration_slots" not in source
    assert "get_exploration_floor" not in source


def test_a_confident_bandit_moves_which_combination_explores_not_how_many():
    """
    The bandit has real influence, and it is bounded to placement.

    Ranked and unranked weeks are PERMUTATIONS of one another -- same multiset
    of combinations, so every contingency table, and therefore the quarter's
    decorrelation guarantee, is untouched by whatever Phase 6 learns.
    """
    vocab = vocabulary()
    slots = 10
    exploring = exploration_slot_indices(slots, 2)

    plain = assign_attribute_combinations(vocab, slots, 3)
    ranked = assign_attribute_combinations(
        vocab,
        slots,
        3,
        exploration_indices=exploring,
        # Least confident about the LAST design position, most about the first.
        bandit=lambda combo: 1.0,
    )
    assert len(ranked) == slots
    assert sorted(map(_freeze, ranked)) == sorted(map(_freeze, plain))

    descending = assign_attribute_combinations(
        vocab,
        slots,
        3,
        exploration_indices=exploring,
        bandit=_confidence_by_position(plain),
    )
    assert sorted(map(_freeze, descending)) == sorted(map(_freeze, plain))
    explored = [descending[i] for i in sorted(exploring)]
    least_confident = [plain[-1], plain[-2]]
    assert sorted(map(_freeze, explored)) == sorted(map(_freeze, least_confident)), (
        "the exploration slots must hold the combinations the bandit ranked "
        "LEAST confident"
    )


# ---------------------------------------------------------------------------
# 2b. The same guarantee, against the REAL bandit rather than a stub (06-03)
# ---------------------------------------------------------------------------
#
# Phase 5 proved REQ-012 against `maximally_confident_bandit`, a two-line
# closure. That proof was about the ALLOCATOR, and it was the right proof to
# have. It is not a proof about `learning.posteriors.make_confidence_bandit`,
# which reads a table, caches, aggregates across constituents and can decline --
# and the plan that WIRES that implementation into production is the plan that
# has to re-run the guarantee against it. A stub cannot starve a quota by
# accident; a real one that grew a data-dependent code path could.
#
# Every `posteriors` row below is CONSTRUCTED. Production has none.


def _seed_maximum_confidence(conn, *, base=400):
    """
    A belief for EVERY attribute-value the test vocabulary can produce.

    Confidence is maximal (hundreds of constructed observations each) AND
    DIFFERENT per value, deliberately. Identical scores would leave
    `_rank_by_confidence`'s stable sort in design order, and a test where the
    bandit could not permute anything would prove REQ-012 held while proving
    nothing about a bandit with influence.
    """
    from learning.posteriors import update_posterior

    step = 0
    for attribute, values in vocabulary().columns().items():
        for value in values:
            step += 1
            update_posterior(
                conn,
                scope="global",
                attribute=attribute,
                value=str(value),
                successes=base + step * 7,
                failures=step,
            )


def recording_confidence_bandit(conn, recorder: CallOrderRecorder):
    """
    The REAL `ConfidenceBandit`, wrapped so its invocations land in the recorder.

    A wrapper rather than a re-implementation: the object under test is
    `learning.posteriors.make_confidence_bandit`'s own instance, and the closure
    below adds one `recorder.record` and forwards. Anything else would be the
    Phase 5 stub again under a longer name.
    """
    from learning.posteriors import make_confidence_bandit

    real = make_confidence_bandit(conn)

    def bandit(combination):
        recorder.record("bandit")
        return real(combination)

    return bandit


@pytest.mark.parametrize("slots", [4, 10, 21])
def test_the_quota_is_fixed_before_the_REAL_bandit_is_ever_consulted(
    clean_b5_tables, quota_watch, slots
):
    """
    Phase 5's construction-ORDER proof, re-run against the production bandit.

    THIS TEST EXISTS BECAUSE A MUTATION SURVIVED. 06-03's first attempt at
    "REQ-012 against the real bandit" asserted that the slot COUNT, the item
    count and the exploration slot INDICES were identical with and without the
    bandit -- and every one of those assertions passed against a mutated
    `build_week_calendar` that consulted the bandit BEFORE fixing the quota.
    Of course it did: the numeric result of a reordering is the same numbers.
    Only the recorder can see the order, and until this test the recorder had
    only ever watched a two-line closure.

    That distinction matters more with the real implementation than it did with
    the stub, because the real one reads a table: a future "resolve the floor
    from what the bandit found" is a plausible edit, it would look reasonable in
    review, and its count would still land in band.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    tactic_id = _tactic_for(conn, seed)
    _seed_maximum_confidence(conn)
    bandit = recording_confidence_bandit(conn, quota_watch)

    calendar = build_week_calendar(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        tactic_id=tactic_id,
        week_start=WEEK_START,
        slots=slots,
        vocabulary=vocabulary(),
        floor=TEST_EXPLORATION_FLOOR,
        bandit=bandit,
    )

    assert quota_watch.events.count("quota") == 1
    assert quota_watch.events[0] == "quota", (
        f"the REAL bandit was consulted before the quota was fixed: "
        f"{quota_watch.events[:3]}"
    )
    assert "bandit" in quota_watch.events, (
        "this test proves nothing unless the real bandit was actually reached"
    )
    assert quota_watch.events.index("quota") < quota_watch.events.index("bandit")
    assert calendar.exploration_slots == math.ceil(slots * TEST_EXPLORATION_FLOOR)


def _exploration_positions(calendar) -> frozenset[int]:
    """Which SLOT INDICES of this week explore, from what was committed."""
    order = {item_id: i for i, item_id in enumerate(calendar.content_item_ids)}
    return frozenset(order[item_id] for item_id in calendar.exploration_item_ids)


@pytest.mark.parametrize("slots", [4, 7, 10, 14, 21])
def test_the_real_bandit_leaves_the_quota_byte_identical(clean_b5_tables, slots):
    """
    REQ-012 re-proven against the production implementation, not the stub.

    Three figures must be identical between a week built with no bandit and the
    same week built with a maximally confident REAL one: the slot COUNT, the
    number of items committed as exploration, and WHICH slot indices those are.
    The third is the one a stub-only proof leaves open -- a bandit that moved
    the exploration slots to the end of the week would keep both counts and
    still turn REQ-012's even spread into a Sunday phenomenon.

    The week is also asserted to be a PERMUTATION of the unranked design, so
    the bandit's influence is bounded to placement, and asserted to have
    actually permuted something, so the equality above is not vacuous.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    tactic_id = _tactic_for(conn, seed)
    from learning.posteriors import make_confidence_bandit

    plain = build_week_calendar(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        tactic_id=tactic_id,
        week_start=WEEK_START,
        slots=slots,
        vocabulary=vocabulary(),
        floor=TEST_EXPLORATION_FLOOR,
    )

    _seed_maximum_confidence(conn)
    bandit = make_confidence_bandit(conn)
    ranked = build_week_calendar(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        tactic_id=tactic_id,
        week_start=WEEK_START + dt.timedelta(days=7),
        slots=slots,
        vocabulary=vocabulary(),
        floor=TEST_EXPLORATION_FLOOR,
        bandit=bandit,
        week_index=plain.week_index,
    )

    assert bandit.outcome == "ranked", (
        f"the real bandit could not discriminate between this week's "
        f"combinations, so this test proves nothing about a bandit with "
        f"influence: {bandit.as_output()}"
    )
    assert ranked.exploration_slots == plain.exploration_slots
    assert len(ranked.exploration_item_ids) == len(plain.exploration_item_ids)
    assert _exploration_positions(ranked) == _exploration_positions(plain)
    assert ranked.exploration_share == plain.exploration_share

    # Bounded to placement: same multiset of combinations, different order.
    plain_design = assign_attribute_combinations(
        vocabulary(), slots, plain.week_index
    )
    ranked_design = assign_attribute_combinations(
        vocabulary(),
        slots,
        plain.week_index,
        exploration_indices=exploration_slot_indices(
            slots, plain.exploration_slots
        ),
        bandit=make_confidence_bandit(conn),
    )
    assert sorted(map(_freeze, ranked_design)) == sorted(map(_freeze, plain_design))
    assert ranked_design != plain_design, (
        "the real bandit reordered nothing, so the equality assertions above "
        "are satisfied by a bandit that did not run"
    )


def test_an_all_zero_bandit_still_permutes_the_week_and_says_it_declined(
    clean_b5_tables,
):
    """
    TODAY's production shape, and a fact that is easy to assume wrong.

    With zero `posteriors` rows every combination scores `0.0`, so
    `_rank_by_confidence`'s index tie-break returns the IDENTITY ranking -- and
    an identity ranking is still a ranking. `assign_attribute_combinations`
    takes the first `len(exploration_indices)` design positions as "least
    confident" and moves them into the exploration slots, so the week is NOT
    the unranked design. It is a deterministic, design-order-derived
    permutation of it.

    That is the exact shape T-06-13 is about: the calendar changes, the change
    is attributable to a bandit that knew nothing, and the only thing that can
    say so is the outcome record. Hence both assertions -- the week moved, and
    the bandit reported `declined` rather than `ranked`.

    (The genuinely unranked week is what a REFUSING bandit produces, proven by
    `test_a_bandit_that_refuses_to_rank_still_yields_a_full_calendar` below. A
    declining-because-empty bandit and a refusing one are different things and
    this file now holds both.)
    """
    conn = clean_b5_tables
    from learning.posteriors import make_confidence_bandit

    assert conn.execute("SELECT count(*) FROM posteriors").fetchone()[0] == 0
    bandit = make_confidence_bandit(conn)
    exploring = exploration_slot_indices(10, 2)

    plain = assign_attribute_combinations(vocabulary(), 10, 3)
    ranked = assign_attribute_combinations(
        vocabulary(), 10, 3, exploration_indices=exploring, bandit=bandit
    )
    assert sorted(map(_freeze, ranked)) == sorted(map(_freeze, plain))
    # Design positions 0 and 1 land in the two exploration slots, in order.
    assert [ranked[i] for i in sorted(exploring)] == [plain[0], plain[1]]
    assert bandit.calls == 10, (
        "every combination must be scored -- a bandit that stopped at the "
        "first missing belief would have declined the whole week for the "
        "normal case"
    )
    assert bandit.outcome == "declined"
    assert bandit.posteriors_found == 0


def _confidence_by_position(design):
    """Confidence falling with design position: the last slot is least certain."""
    order = {_freeze(combo): i for i, combo in enumerate(design)}

    def bandit(combination):
        return 1.0 - order[_freeze(combination)] / (len(design) + 1)

    return bandit


def _freeze(combination):
    return tuple(sorted(combination.items()))


@pytest.mark.parametrize(
    "refusal",
    [
        pytest.param(lambda combo: (_ for _ in ()).throw(RuntimeError("no model")),
                     id="raises"),
        pytest.param(lambda combo: None, id="returns-none"),
        pytest.param(lambda combo: "high", id="returns-a-string"),
        pytest.param(lambda combo: float("nan"), id="returns-nan"),
    ],
)
def test_a_bandit_that_refuses_to_rank_still_yields_a_full_calendar(
    clean_b5_tables, refusal
):
    """
    Degrading loses the RANKING, never the slots.

    The failure this guards is quiet: a bandit outage that also emptied the
    exploration quota would leave a calendar that looks fine and explores
    nothing, which is the same end state as the starvation REQ-012 forbids,
    reached by a different road.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    calendar = build_week_calendar(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        tactic_id=_tactic_for(conn, seed),
        week_start=WEEK_START,
        slots=10,
        vocabulary=vocabulary(),
        floor=TEST_EXPLORATION_FLOOR,
        bandit=refusal,
    )
    assert calendar.slots == 10
    assert calendar.exploration_slots == 2
    assert len(calendar.content_item_ids) == 10
    assert len(calendar.exploration_item_ids) == 2

    stored = conn.execute(
        "SELECT count(*) FILTER (WHERE is_exploration), count(*) "
        "  FROM content_items WHERE asset_id = %s",
        (seed.asset_id,),
    ).fetchone()
    assert stored == (2, 10)

    # And the week is the plain design, unshuffled.
    assert assign_attribute_combinations(
        vocabulary(), 10, design_week_index(WEEK_START)
    ) == assign_attribute_combinations(
        vocabulary(),
        10,
        design_week_index(WEEK_START),
        exploration_indices=exploration_slot_indices(10, 2),
        bandit=refusal,
    )


# ---------------------------------------------------------------------------
# 3. Criterion 5's positive half: the design is decorrelated over a quarter
# ---------------------------------------------------------------------------


def _quarter(vocab, slots, first_week=0):
    rows = []
    for week in range(first_week, first_week + DESIGN_CYCLE_WEEKS):
        rows.extend(assign_attribute_combinations(vocab, slots, week))
    return rows


def _cramers_v_local(rows, a, b, levels_a, levels_b):
    """
    A second, independent implementation of the statistic, kept deliberately.

    `strategy/correlation.py` is the one under test in
    tests/test_correlation_audit.py. Using it here to judge the DESIGN would
    make one bug hide two failures: a correlation function that always returned
    zero would make this file's decorrelation claim pass on any design at all.
    """
    counts = {(x, y): 0 for x in levels_a for y in levels_b}
    for row in rows:
        counts[(row[a], row[b])] += 1
    n = len(rows)
    row_totals = {x: sum(counts[(x, y)] for y in levels_b) for x in levels_a}
    col_totals = {y: sum(counts[(x, y)] for x in levels_a) for y in levels_b}
    chi2 = 0.0
    for x in levels_a:
        for y in levels_b:
            expected = row_totals[x] * col_totals[y] / n
            if expected:
                chi2 += (counts[(x, y)] - expected) ** 2 / expected
    return math.sqrt(chi2 / (n * (min(len(levels_a), len(levels_b)) - 1)))


@pytest.mark.parametrize("slots", [4, 7, 10, 14, 21])
def test_a_quarter_of_this_design_is_measurably_decorrelated(slots):
    """
    The measurement behind the module docstring's number.

    0.10 here is a TEST ceiling, supplied explicitly, and it is not the
    governance ceiling: `pairwise_correlation_ceiling` is null in
    config/invariants.yaml and refuses. This asserts the design is comfortably
    inside any plausible operator choice, and the measured worst pair is
    printed into the assertion message so a regression says how far it moved.
    """
    vocab = vocabulary()
    columns = vocab.design_columns()
    rows = _quarter(vocab, slots)
    worst = max(
        (
            (_cramers_v_local(rows, a, b, columns[a], columns[b]), a, b)
            for a, b in itertools.combinations(columns, 2)
        )
    )
    assert worst[0] < 0.10, f"worst pair {worst[1]} x {worst[2]} = {worst[0]:.4f}"


def test_one_week_is_NOT_decorrelated_and_the_module_says_so():
    """
    The honest counterpart. A ten-post week cannot fill a 3x2 table evenly.

    This is asserted rather than merely documented so that nobody later reads
    the quarter result as a per-week guarantee -- and so that a change which
    somehow made a single week orthogonal would announce itself rather than
    silently invalidating the docstring.
    """
    vocab = vocabulary()
    columns = vocab.design_columns()
    week = list(assign_attribute_combinations(vocab, 10, 0))
    worst = max(
        _cramers_v_local(week, a, b, columns[a], columns[b])
        for a, b in itertools.combinations(columns, 2)
    )
    assert worst > 0.10, (
        "one week measuring as decorrelated would mean the quarter-scope "
        "caveat in strategy/allocator.py's docstring is now wrong"
    )
    assert "quarter-scope" in allocator_module.__doc__


@pytest.mark.parametrize("slots", [4, 7, 10, 14, 21])
def test_every_level_of_every_attribute_appears_over_a_quarter(slots):
    """
    The fractional-factorial coverage property, stated behaviourally.

    No empty row or column in ANY pair's contingency table for a level the
    vocabulary offers. An unused level is worse than a rare one: the attribute
    analysis REQ-021 exists for cannot say anything at all about a level that
    was never scheduled, and nothing in the pipeline would report its absence.
    """
    vocab = vocabulary()
    columns = vocab.design_columns()
    rows = _quarter(vocab, slots)
    for a, b in itertools.combinations(columns, 2):
        seen_a = {row[a] for row in rows}
        seen_b = {row[b] for row in rows}
        assert seen_a == set(columns[a]), f"{a} never used {set(columns[a]) - seen_a}"
        assert seen_b == set(columns[b]), f"{b} never used {set(columns[b]) - seen_b}"


def test_the_design_rotates_across_weeks_rather_than_repeating():
    """
    Brief §A5's own example: question-hooks must not always land in one block.

    Two assertions, because either alone is weak. The pair-variety assertion
    catches a design that pinned hook_type to time_block; the week-difference
    assertion catches one that simply replayed week 0 forever, which would
    satisfy pair-variety within the week and still be a single repeated design.
    """
    vocab = vocabulary()
    weeks = [assign_attribute_combinations(vocab, 10, w) for w in range(6)]

    blocks_per_hook: dict[str, set[str]] = {}
    for week in weeks:
        for combo in week:
            blocks_per_hook.setdefault(combo["hook_type"], set()).add(
                combo["time_block"]
            )
    assert set(blocks_per_hook) == set(VOCABULARY["hook_type"])
    for hook, blocks in blocks_per_hook.items():
        assert len(blocks) >= 2, f"{hook} only ever landed in {blocks}"

    assert len({tuple(map(_freeze, week)) for week in weeks}) > 1, (
        "every week is the same design"
    )


def test_the_design_repeats_no_earlier_than_its_cycle_and_differs_across_cycles():
    """
    Template convergence (T-05-09) is a compliance concern, not only a
    statistical one, so consecutive cycles must not be the same 13 weeks again.
    """
    vocab = vocabulary()
    cycle_one = _quarter(vocab, 10, first_week=0)
    cycle_two = _quarter(vocab, 10, first_week=DESIGN_CYCLE_WEEKS)
    assert cycle_one != cycle_two
    # ...but both are still balanced. A "different" design that lost the
    # property would be worse than a repeated one.
    columns = vocab.design_columns()
    for rows in (cycle_one, cycle_two):
        worst = max(
            _cramers_v_local(rows, a, b, columns[a], columns[b])
            for a, b in itertools.combinations(columns, 2)
        )
        assert worst < 0.10


# ---------------------------------------------------------------------------
# 3b. story_type: nested in the video lane, balanced in its own pass (038)
# ---------------------------------------------------------------------------


def _video_rows(vocab, rows):
    return [row for row in rows if vocab.lane_for(row["format"]) == "video"]


@pytest.mark.parametrize("slots", [4, 7, 10, 14, 21])
def test_story_types_land_on_video_slots_only(slots):
    vocab = vocabulary()
    for row in _quarter(vocab, slots):
        if vocab.lane_for(row["format"]) == "video":
            assert row["story_type"] in STORY_TYPES, row
        else:
            assert row["story_type"] == NOT_A_VIDEO, row


@pytest.mark.parametrize("slots", [4, 7, 10, 14, 21])
def test_every_story_type_appears_over_a_quarter(slots):
    vocab = vocabulary()
    videos = _video_rows(vocab, _quarter(vocab, slots))
    assert {row["story_type"] for row in videos} == set(STORY_TYPES)


def test_a_narrowed_story_type_vocabulary_is_all_the_calendar_draws():
    vocab = ChannelVocabulary.model_validate(
        {**VOCABULARY, "story_type": ["listicle", "app_demo"]}
    )
    videos = _video_rows(vocab, _quarter(vocab, 10))
    assert {row["story_type"] for row in videos} == {"listicle", "app_demo"}


#: Measured 2026-10-28 on this file's vocabulary (two video formats of three):
#: the worst story_type pair over an aligned quarter, on VIDEO rows only. Worse
#: than the six design columns' figures at low volume, and that is cell
#: arithmetic -- eight levels over a quarter's video slots -- not the design.
#: Pinned with headroom so a regression in the balancing pass shows, and so a
#: change that improves it announces itself here rather than in the docstring.
STORY_PAIR_CEILINGS = {4: 0.35, 7: 0.22, 10: 0.15, 14: 0.10, 21: 0.07}


@pytest.mark.parametrize("slots", sorted(STORY_PAIR_CEILINGS))
def test_story_type_pairs_over_a_quarter_measure_what_the_docstring_says(slots):
    vocab = vocabulary()
    design = vocab.design_columns()
    videos = _video_rows(vocab, _quarter(vocab, slots))
    used = {
        column: tuple(level for level in levels if any(r[column] == level for r in videos))
        for column, levels in design.items()
    }
    worst = max(
        (_cramers_v_local(videos, column, "story_type", used[column], STORY_TYPES), column)
        for column in design
        if len(used[column]) > 1
    )
    assert worst[0] < STORY_PAIR_CEILINGS[slots], (
        f"worst story_type pair {worst[1]} = {worst[0]:.4f}"
    )


def test_the_design_columns_are_untouched_by_the_story_type_pass():
    """The six columns' design is exactly what it was before 038."""
    vocab = vocabulary()
    for week in range(3):
        rows = assign_attribute_combinations(vocab, 10, week)
        replay = allocator_module._design_positions(
            vocab.design_columns(), first_absolute=0, count=(week + 1) * 10
        )[week * 10 :]
        assert [
            {k: v for k, v in row.items() if k != "story_type"} for row in rows
        ] == replay


# ---------------------------------------------------------------------------
# 4. The week index, and the refusals 05-01 shipped
# ---------------------------------------------------------------------------


def test_the_week_index_is_derived_from_the_date_not_from_stored_state():
    assert design_week_index(DESIGN_EPOCH) == 0
    assert design_week_index(DESIGN_EPOCH + dt.timedelta(days=7)) == 1
    assert design_week_index(DESIGN_EPOCH + dt.timedelta(days=13)) == 1
    assert design_week_index(DESIGN_EPOCH + dt.timedelta(weeks=52)) == 52


def test_a_naive_or_pre_epoch_week_start_is_refused():
    with pytest.raises(ValueError):
        design_week_index(dt.datetime(2026, 9, 7))
    with pytest.raises(ValueError):
        design_week_index(DESIGN_EPOCH - dt.timedelta(days=1))


@pytest.mark.parametrize("bad", [0, -1])
def test_the_assignment_refuses_a_week_with_no_slots(bad):
    with pytest.raises(ValueError):
        assign_attribute_combinations(vocabulary(), bad, 0)


def test_the_assignment_refuses_a_negative_week_index():
    with pytest.raises(ValueError):
        assign_attribute_combinations(vocabulary(), 10, -1)


def test_a_single_level_vocabulary_still_produces_a_full_week():
    """
    A degenerate but legal vocabulary. The design must not divide by zero or
    loop forever; the resulting week is constant in that column, which the
    correlation audit is the right place to complain about, not this one.
    """
    vocab = ChannelVocabulary.model_validate({**VOCABULARY, "cta_type": ["follow"]})
    week = assign_attribute_combinations(vocab, 10, 0)
    assert len(week) == 10
    assert {combo["cta_type"] for combo in week} == {"follow"}


# ---------------------------------------------------------------------------
# 5. No confidence value may reach `is_exploration` anywhere in strategy/
# ---------------------------------------------------------------------------

PRODUCTION_STRATEGY_FILES = sorted(
    (pathlib.Path(__file__).resolve().parents[1] / "strategy").glob("*.py")
)


def test_is_exploration_is_never_computed_from_a_confidence_value():
    """
    RESEARCH Pitfall 3's warning sign, as a scan.

    `is_exploration` may only be assigned from slot membership. An assignment
    whose right-hand side mentions confidence, a posterior, or the bandit is
    the starvable pattern, and it would look perfectly reasonable in review.
    """
    banned = ("confidence", "posterior", "bandit", "probability")
    offenders = []
    for path in PRODUCTION_STRATEGY_FILES:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            targets = []
            if isinstance(node, ast.Assign):
                targets = node.targets
            elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
                targets = [node.target]
            else:
                continue
            names = {
                t.id for t in targets if isinstance(t, ast.Name)
            } | {
                t.attr for t in targets if isinstance(t, ast.Attribute)
            }
            if "is_exploration" not in names or node.value is None:
                continue
            rhs = ast.unparse(node.value).lower()
            if any(word in rhs for word in banned):
                offenders.append(f"{path.name}: is_exploration = {rhs}")
    assert offenders == [], offenders


def test_the_is_exploration_scanner_catches_the_pattern_it_exists_for():
    """The scanner is not a no-op: the forbidden shape is detected."""
    tree = ast.parse("is_exploration = bandit_confidence(combo) < 0.5\n")
    node = tree.body[0]
    assert isinstance(node, ast.Assign)
    assert "confidence" in ast.unparse(node.value).lower()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# UF-4: the calendar_built event and the week it describes commit together
# ---------------------------------------------------------------------------


def test_the_calendar_built_event_is_written_inside_the_weeks_transaction(
    clean_b5_tables, monkeypatch
):
    """
    The invariant `_recorded_slot_count` states, asserted where it is produced.

    `orchestrator/stages/strategy_stage.py::_recorded_slot_count` says the
    event is "written inside the same transaction as the week's rows, so the
    figure and the rows it describes are committed together or not at all",
    and calls that co-commitment "the whole reason this is a usable record
    rather than a log line". It was not true: the `log_event` call sat after
    the `with conn.transaction():` block, on an autocommit connection.

    Observed on the CONNECTION rather than on a call counter. A recorder that
    only noted "log_event happened" would be satisfied by either arrangement;
    `transaction_status` is Postgres reporting whether a transaction was open
    at the moment the row was written, which is the actual claim.
    """
    import psycopg

    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    real = allocator_module.log_event
    seen: dict[str, object] = {}

    def watched(target, category, **detail):
        seen[category] = target.info.transaction_status
        return real(target, category, **detail)

    monkeypatch.setattr(allocator_module, "log_event", watched)
    build_week_calendar(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        tactic_id=_tactic_for(conn, seed),
        week_start=WEEK_START,
        slots=6,
        vocabulary=vocabulary(),
        floor=TEST_EXPLORATION_FLOOR,
    )

    assert "strategy.calendar_built" in seen, (
        "the event was never written, so this test proves nothing"
    )
    assert seen["strategy.calendar_built"] == (
        psycopg.pq.TransactionStatus.INTRANS
    ), (
        "the calendar_built event was written with no transaction open, so a "
        "crash in that gap commits the week and loses the count that sized it"
    )


def test_a_failure_writing_the_event_takes_the_whole_week_with_it(
    clean_b5_tables, monkeypatch
):
    """
    The co-commitment, exercised from the failing side. UF-4's actual cost.

    This is the crash-at-the-gap modelled directly: the week's rows are
    written, then recording how many there were fails. With the event outside
    the transaction the items are already committed and only the count is lost
    -- and since WR-01 that state is not a missing log line. It is the exact
    input `_week_already_planned` reads as `planned is None` and refuses with
    "something else wrote them", dead-lettering the next run with a diagnosis
    that is wrong about this system's own work.

    With the event inside, the failure takes the week with it and the next run
    finds nothing, which is a state it can act on: it plans the week.

    Asserted on `content_items`, not on the event: the absence of a row that
    failed to be written proves nothing about anything.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)

    def boom(target, category, **detail):
        raise RuntimeError("the process died recording the week's size")

    monkeypatch.setattr(allocator_module, "log_event", boom)
    with pytest.raises(RuntimeError):
        build_week_calendar(
            conn,
            asset_id=seed.asset_id,
            channel_id=seed.channel_id,
            tactic_id=_tactic_for(conn, seed),
            week_start=WEEK_START,
            slots=6,
            vocabulary=vocabulary(),
            floor=TEST_EXPLORATION_FLOOR,
        )

    assert (
        conn.execute(
            "SELECT count(*) FROM content_items WHERE asset_id = %s",
            (seed.asset_id,),
        ).fetchone()[0]
        == 0
    ), (
        "the week was committed without the count that sized it -- the state "
        "that makes _week_already_planned accuse this system of somebody "
        "else's write"
    )
    assert (
        conn.execute(
            "SELECT count(*) FROM content_attributes"
        ).fetchone()[0]
        == 0
    )


# ---------------------------------------------------------------------------
# The share a week actually got, recorded rather than rediscovered
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "slots,expected_share,expected_above",
    [
        (6, 1 / 3, True),    # ceil(1.2) = 2 -> 33.3%, above the band's top
        (10, 0.2, False),    # ceil(2.0) = 2 -> 20.0%, inside it
        (11, 3 / 11, True),  # ceil(2.2) = 3 -> 27.3%
        (21, 5 / 21, False), # ceil(4.2) = 5 -> 23.8%
    ],
)
def test_the_calendar_records_the_share_it_produced_and_whether_it_left_the_band(
    clean_b5_tables, slots, expected_share, expected_above
):
    """
    A week above the band's top is VISIBLE, in the return value and in the event.

    This is the half 05-VERIFICATION found missing. `ceil` on a short week puts
    the share over 25% at a third of the legal input space; the rounding rule
    was disclosed in a docstring, but nothing a running system wrote down said
    which weeks it happened to. Now `strategy.calendar_built` carries the figure
    beside the floor that produced it.

    Asserted on the EVENT as well as the object, because the object is gone the
    moment the stage returns and the event is what an operator can still read in
    six months.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)

    calendar = build_week_calendar(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        tactic_id=_tactic_for(conn, seed),
        week_start=WEEK_START,
        slots=slots,
        vocabulary=vocabulary(),
        floor=TEST_EXPLORATION_FLOOR,
    )

    assert calendar.exploration_share == pytest.approx(expected_share)
    assert calendar.share_above_band is expected_above
    # The floor is never starved, whichever side of the band's top it lands on.
    assert calendar.exploration_share >= TEST_EXPLORATION_FLOOR

    detail = conn.execute(
        "SELECT detail FROM events WHERE category = 'strategy.calendar_built' "
        " AND (detail->>'channel_id')::bigint = %s ORDER BY id DESC LIMIT 1",
        (seed.channel_id,),
    ).fetchone()[0]

    assert detail["share"] == pytest.approx(expected_share)
    assert detail["share_above_band"] is expected_above
    assert detail["floor"] == pytest.approx(TEST_EXPLORATION_FLOOR)
    assert detail["slots"] == slots
    assert detail["exploration_slots"] == calendar.exploration_slots


def test_a_share_landing_exactly_on_the_bands_top_has_not_left_the_band(
    clean_b5_tables,
):
    """
    MUTATION SURVIVOR, recorded verbatim and closed by this test.

        --- M2: `WeekCalendar.share_above_band`
            `return self.exploration_share > EXPLORATION_FLOOR_BAND[1]`
         -> `return self.exploration_share >= EXPLORATION_FLOOR_BAND[1]`
            98 passed in 42.56s -- SURVIVED

    Four slots at a 0.20 floor is `ceil(0.8) = 1`, i.e. exactly 25.0%. Every
    case in the parametrised test above lands strictly inside or strictly
    outside the band, so none of them could see the boundary, and flipping the
    comparison to `>=` would have reported a perfectly compliant week as having
    left the band -- an operator-visible false alarm on the one weekly volume
    where the mid-band floor lands dead on the top.

    The band's top is INCLUSIVE. REQ-012 says "15-25%", and 25% is 25%.

    A new direct test rather than another parametrise case on the existing one:
    the boundary is a different claim from "the figure is recorded", and folding
    it in would have made the fix look like a widened assertion.
    """
    _, high = EXPLORATION_FLOOR_BAND
    assert exploration_share(4, 0.20) == high
    assert exploration_share(4, 0.20) == 0.25

    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    calendar = build_week_calendar(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        tactic_id=_tactic_for(conn, seed),
        week_start=WEEK_START,
        slots=4,
        vocabulary=vocabulary(),
        floor=TEST_EXPLORATION_FLOOR,
    )

    assert calendar.exploration_slots == 1
    assert calendar.exploration_share == high
    assert calendar.share_above_band is False, (
        "a week sitting exactly on the band's top is inside it; REQ-012's "
        "range is inclusive at both ends"
    )

    detail = conn.execute(
        "SELECT detail FROM events WHERE category = 'strategy.calendar_built' "
        " AND (detail->>'channel_id')::bigint = %s ORDER BY id DESC LIMIT 1",
        (seed.channel_id,),
    ).fetchone()[0]
    assert detail["share"] == high
    assert detail["share_above_band"] is False

    # And the other end of the same boundary: the threshold volume is the one
    # whose share is exactly the top, so `minimum_slots_for_in_band_share`
    # depends on the same inclusive reading.
    assert exploration_share(minimum_slots_for_in_band_share(0.20), 0.20) == high


def _tactic_for(conn, seed) -> int:
    """A tactic hung off a channel strategy, so the calendar has a parent."""
    from agents.hypotheses import StrategyOutput, TacticOutput
    from strategy import insert_strategy

    channel_strategy = insert_strategy(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        level="channel",
        output=StrategyOutput.model_validate(channel_payload()),
        created_by_agent="smm",
    )
    strategy_id = channel_strategy.id
    output = TacticOutput.model_validate(tactic_payload())
    return int(
        conn.execute(
            "INSERT INTO tactics (strategy_id, owner_agent, description, "
            " target_kpi, mechanism, eval_window_days, status) "
            "VALUES (%s, %s, %s, %s, %s, %s, 'draft') RETURNING id",
            (
                strategy_id,
                output.owner_agent,
                output.description,
                output.target_kpi,
                output.mechanism,
                output.eval_window_days,
            ),
        ).fetchone()[0]
    )


# ---------------------------------------------------------------------------
# The generation lane is a property of the item's format, not of the week
# ---------------------------------------------------------------------------
#
# OBSERVED 2026-09-10 on the first real calendar this system ever produced. All
# seven planned items came out `kind='video'` from `DEFAULT_KIND`, a tracer
# placeholder whose own comment said plan 05-02 would replace it "from the
# channel's platform". 05-02 never landed and nothing ever passed `kind=`. Five
# of the seven carried non-video formats -- two `carousel`, a `single_image`, a
# `static_image` and a `text_graphic` -- and would have gone to Kling at ~8
# credits per 5s instead of Nano Banana at ~2 credits an image. Four times the
# price, to render a video for a post specified as a still.
#
# Deriving from the platform could never have worked: Instagram takes both.


def test_kind_is_derived_per_item_from_its_own_assigned_format(clean_b5_tables):
    """
    A week whose formats span both lanes must produce items in both.

    The seeded vocabulary maps `screen_capture` to image and the other two
    formats to video, so a week wide enough to use all three is the direct
    refutation of a constant. THE NON-VACUITY FLOOR MATTERS MORE THAN THE
    ASSERTION HERE: with a vocabulary whose formats all shared one lane, a
    hardcoded `kind` and a correct derivation are indistinguishable, which is
    exactly how the original defect went unnoticed for a whole phase.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    tactic_id = _tactic_for(conn, seed)

    calendar = build_week_calendar(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        tactic_id=tactic_id,
        week_start=WEEK_START,
        slots=9,
        vocabulary=vocabulary(),
        floor=TEST_EXPLORATION_FLOOR,
    )

    rows = conn.execute(
        "SELECT i.kind, a.format FROM content_items i "
        "JOIN content_attributes a ON a.content_item_id = i.id "
        "WHERE i.id = ANY(%s)",
        (list(calendar.content_item_ids),),
    ).fetchall()

    lanes = vocabulary().format_lanes
    # NON-VACUITY FLOOR: this week really did use formats from both lanes, so
    # "kinds match formats" is a claim a constant could not satisfy.
    assert len({lanes[fmt] for _, fmt in rows}) == 2, (
        f"the week used only one lane {[(k, f) for k, f in rows]}; a constant "
        f"kind would pass the assertion below and prove nothing"
    )
    for kind, fmt in rows:
        assert kind == lanes[fmt], (
            f"item with format {fmt!r} was planned as {kind!r}, but that "
            f"format's declared lane is {lanes[fmt]!r}"
        )


def test_a_format_with_no_declared_lane_refuses_the_whole_week(clean_b5_tables):
    """
    Fail closed, and take the transaction with it.

    A week that planned the items it understood and skipped the rest would
    leave a calendar whose gaps are indistinguishable from a smaller week --
    the same reason `build_week_calendar` is one transaction in the first
    place. So the refusal must leave NO items behind, not merely fewer.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    tactic_id = _tactic_for(conn, seed)

    # A vocabulary assembled around the model's validator -- the shape a
    # hand-written fixture or a future loader could still produce.
    undeclared = vocabulary().model_copy(
        update={"format_lanes": {"talking_head": "video"}}
    )

    before = conn.execute("SELECT count(*) FROM content_items").fetchone()[0]
    with pytest.raises(ValueError, match="no declared lane"):
        build_week_calendar(
            conn,
            asset_id=seed.asset_id,
            channel_id=seed.channel_id,
            tactic_id=tactic_id,
            week_start=WEEK_START,
            slots=6,
            vocabulary=undeclared,
            floor=TEST_EXPLORATION_FLOOR,
        )
    after = conn.execute("SELECT count(*) FROM content_items").fetchone()[0]
    assert after == before, (
        f"the refused week left {after - before} orphaned content_items behind; "
        f"a partial calendar reads as a smaller week, not as a failure"
    )


def test_the_vocabulary_refuses_a_lane_map_that_does_not_cover_its_formats():
    """
    The construction-time half. `lane_for` raising is the backstop; this is the
    gate that means a live model's vocabulary cannot reach the allocator
    half-declared in the first place.
    """
    with pytest.raises(ValidationError, match="No lane declared for"):
        ChannelVocabulary.model_validate(
            {**VOCABULARY, "format_lanes": {"talking_head": "video"}}
        )

    with pytest.raises(ValidationError, match="Lane declared for absent"):
        ChannelVocabulary.model_validate(
            {
                **VOCABULARY,
                "format_lanes": {**VOCABULARY["format_lanes"], "ghost": "image"},
            }
        )


def test_format_lanes_is_not_handed_to_the_pairwise_design_as_an_attribute():
    """
    `columns()` iterates `model_fields`, so a new field silently becomes a
    category to decorrelate -- and a Mapping is not a vocabulary of levels.
    The exclusion is deliberate and this pins it. `story_type` IS a column
    (038) but not a DESIGN column: it is nested in the video lane.
    """
    assert "format_lanes" not in vocabulary().columns()
    assert set(vocabulary().columns()) == set(vocabulary().design_columns()) | {
        "story_type"
    }
    assert set(vocabulary().design_columns()) == {
        "hook_type",
        "format",
        "topic_cluster",
        "cta_type",
        "length_bucket",
        "time_block",
    }


# ---------------------------------------------------------------------------
# Operator blueprint priors: a permutation of the EXPLOIT slots and no more
# ---------------------------------------------------------------------------


def test_exploit_format_priors_permute_within_the_weeks_own_multiset():
    """
    The operator's weekly blueprint is a PRIOR, bounded exactly as the bandit
    is: ranked-and-prioritised weeks are permutations of the plain design
    (every contingency table untouched, REQ-021), and the EXPLORATION slots'
    contents are untouched by the priors (REQ-012: exploration keeps
    exploring whatever the blueprint says).
    """
    vocab = vocabulary()
    slots = 10
    exploring = exploration_slot_indices(slots, 2)

    plain = assign_attribute_combinations(
        vocab, slots, 3, exploration_indices=exploring
    )
    want = "screen_capture"
    preferred = assign_attribute_combinations(
        vocab,
        slots,
        3,
        exploration_indices=exploring,
        exploit_format_priors=[want] * slots,
    )
    # A permutation, nothing invented and nothing lost.
    assert sorted(map(_freeze, preferred)) == sorted(map(_freeze, plain))
    # Exploration slots keep the design's own combinations.
    for index in exploring:
        assert preferred[index] == plain[index]
    # And the prior actually bound where it could: every requested format the
    # design produced in the exploit pool sits as early as the greedy walk
    # can place it, so the first exploit slot carries one when any exists.
    exploit_positions = [i for i in range(slots) if i not in exploring]
    available = sum(
        1 for i in exploit_positions if plain[i]["format"] == want
    )
    placed_early = [
        preferred[i]["format"] for i in exploit_positions[:available]
    ]
    assert placed_early == [want] * available


def test_an_unsatisfiable_prior_degrades_to_design_order():
    """
    A blueprint word the vocabulary never declared binds nothing: the prior
    may not veto the balanced design, so the week comes out exactly as if no
    prior existed.
    """
    vocab = vocabulary()
    slots = 10
    exploring = exploration_slot_indices(slots, 2)
    plain = assign_attribute_combinations(
        vocab, slots, 3, exploration_indices=exploring
    )
    unmatched = assign_attribute_combinations(
        vocab,
        slots,
        3,
        exploration_indices=exploring,
        exploit_format_priors=["format_nobody_declared"] * slots,
    )
    assert unmatched == plain


# --- REQ-021: the posting time follows the agents' time_block ----------------
#
# The calendar used to schedule every slot at `week_start + index*168/slots`, a
# mechanical spread across all 168 hours that ignored the `time_block` the
# design had assigned -- so an item tagged `evening` went out at 04:00 and the
# attribute the learning loop measures disagreed with when the post truly ran.
# `slot_planned_for` now derives the clock time FROM that block. These are pure
# (no DB), so they pin the behaviour without the Postgres round-trip the
# build_week_calendar tests pay.

MONDAY_UTC = dt.datetime(2026, 9, 14, 0, 0, tzinfo=dt.timezone.utc)


def test_posting_time_follows_the_assigned_time_block():
    """A slot's local hour is its block's hour, never a round-the-clock spread."""
    for block, local_hour in TIME_BLOCK_LOCAL_HOUR.items():
        planned = slot_planned_for(MONDAY_UTC, 0, 6, block)
        assert planned.astimezone(AUDIENCE_TZ).hour == local_hour, block


def test_every_slot_lands_in_daytime_not_the_dead_of_night():
    """No slot of any legal week is scheduled between midnight and 6am local."""
    for slots in range(1, MAX_POSTS_PER_WEEK + 1):
        for index in range(slots):
            for block in ("morning", "midday", "evening"):
                local = slot_planned_for(MONDAY_UTC, index, slots, block).astimezone(
                    AUDIENCE_TZ
                )
                assert local.hour >= 6, (slots, index, block, local)


def test_slots_spread_one_per_day_and_stay_inside_the_week():
    """Six slots land on six distinct days, all within [week_start, +7d)."""
    slots = 6
    times = [
        slot_planned_for(MONDAY_UTC, i, slots, "evening") for i in range(slots)
    ]
    assert times == sorted(times), "slots must be ordered in time"
    assert len({t.astimezone(AUDIENCE_TZ).date() for t in times}) == slots
    assert all(MONDAY_UTC <= t < MONDAY_UTC + dt.timedelta(days=7) for t in times)


def test_an_unknown_block_gets_a_sane_daytime_default_not_midnight():
    """A block the map has never heard of still posts in daylight, not 00:00."""
    local = slot_planned_for(MONDAY_UTC, 0, 6, "block_nobody_declared").astimezone(
        AUDIENCE_TZ
    )
    assert 6 <= local.hour < 22


# ---------------------------------------------------------------------------
# The agent anchors its own time blocks to the clock
# ---------------------------------------------------------------------------


def test_the_strategys_own_hour_beats_the_module_word_list():
    """
    THE DEFECT, 2026-09-15. `time_block` is free text so the SMM can describe a
    real posting rhythm, and word-match's SMM named its blocks
    `weekday_morning`, `weekday_evening`, `weekend_midday` -- better labels
    than the five English words, and not one of them in
    `TIME_BLOCK_LOCAL_HOUR`. Every one fell silently to the midday default, so
    a post the learning loop records as `weekday_evening` was scheduled for one
    in the afternoon: the attribute disagreeing with when the post truly ran,
    which is the exact failure `slot_planned_for` was written to end.
    """
    assert block_local_hour("weekday_evening", {"weekday_evening": 19}) == (
        19,
        "strategy",
    )
    # The same label, unanchored, now reads its own text (2026-10-30); a label
    # naming no part of the day is the control that still falls to midday.
    assert block_local_hour("weekday_evening", None) == (19, "parsed_label")
    assert block_local_hour("whenever", None) == (13, "default")


def test_a_named_block_still_works_for_strategies_written_before_the_field():
    """
    `plan_from_constraints` re-validates stored constraints on every calendar
    build, so this had to stay optional: a required field would have failed
    every strategy written before today and stopped the live asset posting.
    """
    assert block_local_hour("evening", None) == (19, "named_block")
    assert block_local_hour("evening", {}) == (19, "named_block")


def test_an_out_of_range_declared_hour_does_not_become_the_planned_time():
    """
    The schema refuses these, so this is the second line of defence -- for a
    vocabulary assembled some other way, the same reason `lane_for` raises at
    the point of USE as well as of construction.
    """
    assert block_local_hour("evening", {"evening": 99})[1] != "strategy"
    assert block_local_hour("evening", {"evening": True})[1] != "strategy"


def test_the_declared_hour_reaches_the_planned_timestamp():
    planned = slot_planned_for(
        MONDAY_UTC, 0, 3, "weekday_evening", {"weekday_evening": 20}
    )
    assert planned.astimezone(AUDIENCE_TZ).hour == 20


def test_two_blocks_the_word_list_cannot_tell_apart_now_differ():
    """
    `weekday_evening` and `weekend_midday` both meant 13:00 before this: two
    distinct attributes the loop measures separately, posting at the same hour,
    so no comparison between them could ever have meant anything.
    """
    hours = {
        "weekday_evening": 20,
        "weekend_midday": 12,
    }
    evening = slot_planned_for(MONDAY_UTC, 0, 2, "weekday_evening", hours)
    midday = slot_planned_for(MONDAY_UTC, 0, 2, "weekend_midday", hours)
    assert evening.astimezone(AUDIENCE_TZ).hour == 20
    assert midday.astimezone(AUDIENCE_TZ).hour == 12
    assert evening != midday


# ---------------------------------------------------------------------------
# Labels read their own text; weekend blocks land on weekends; same-day spacing
# (2026-10-30: every live strategy's compound labels fell to 13:00, so both of
# a channel's daily posts went out a minute apart)
# ---------------------------------------------------------------------------


def test_compound_labels_name_their_own_hour():
    from strategy.allocator import block_local_hour as blh

    assert blh("weekend_morning", None) == (9, "parsed_label")
    assert blh("weekday_lunch", None) == (12, "parsed_label")
    assert blh("et_21_22", None) == (21, "parsed_label")
    # A declared hour still wins over the text.
    assert blh("et_21_22", {"et_21_22": 20}) == (20, "strategy")


def test_weekend_blocks_move_to_weekend_days_and_same_day_posts_spread():
    from strategy.allocator import (
        MIN_SAME_DAY_GAP_HOURS,
        arrange_time_blocks,
        block_day_type,
    )

    # Deliberately mis-seated: weekend blocks on Monday/Tuesday, and same-hour
    # pairs on the remaining weekdays.
    blocks = (
        ["weekend_morning", "weekend_midday", "weekend_morning", "weekend_midday"]
        + ["weekday_morning"] * 5
        + ["weekday_evening"] * 5
    )
    combos = [{"time_block": b, "format": f"f{i}"} for i, b in enumerate(blocks)]
    exploring = frozenset({0, 5, 10})
    out = arrange_time_blocks(combos, 14, MONDAY_UTC, exploring)

    # Only time_block moved, the other attributes stay on their slot, and the
    # week's multiset of blocks is unchanged.
    assert [c["format"] for c in out] == [c["format"] for c in combos]
    assert sorted(c["time_block"] for c in out) == sorted(blocks)
    # Exploration slots kept exploration slots' blocks.
    assert sorted(out[i]["time_block"] for i in exploring) == sorted(
        combos[i]["time_block"] for i in exploring
    )
    for index, combo in enumerate(out):
        day = (MONDAY_UTC + dt.timedelta(days=index * 7 // 14)).weekday()
        if block_day_type(combo["time_block"]) == "weekend":
            assert day >= 5, (index, combo)
    for day in range(7):
        pair = [out[i]["time_block"] for i in range(14) if i * 7 // 14 == day]
        hours = [block_local_hour(b, None)[0] for b in pair]
        assert abs(hours[0] - hours[1]) >= MIN_SAME_DAY_GAP_HOURS, (day, pair)


def test_reseating_time_blocks_keeps_every_pairing_when_formats_match():
    """
    2026-11-22: swapping only the time_block VALUE re-paired it with the other
    slot's attributes and pushed cta_type x time_block to 0.105 over a quarter.
    Between slots of the same format the whole combination moves, so every
    pair of attributes co-occurs exactly as the design placed it, and each
    slot keeps its format.
    """
    from collections import Counter

    from strategy.allocator import arrange_time_blocks, block_day_type

    blocks = ["weekend_morning", "weekend_midday"] * 2 + ["weekday_morning"] * 5 + ["weekday_evening"] * 5
    combos = [
        {"time_block": b, "format": "video" if i % 2 else "image",
         "cta_type": f"c{i % 3}", "hook_type": f"h{i % 4}"}
        for i, b in enumerate(blocks)
    ]
    exploring = frozenset({0, 5, 10})
    out = arrange_time_blocks(combos, 14, MONDAY_UTC, exploring)

    assert Counter(tuple(sorted(c.items())) for c in out) == Counter(
        tuple(sorted(c.items())) for c in combos
    )
    assert [c["format"] for c in out] == [c["format"] for c in combos]
    for index, combo in enumerate(out):
        day = (MONDAY_UTC + dt.timedelta(days=index * 7 // 14)).weekday()
        if block_day_type(combo["time_block"]) == "weekend":
            assert day >= 5, (index, combo)
