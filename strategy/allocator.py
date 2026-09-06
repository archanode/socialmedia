"""
The calendar allocator: REQ-012's quota, fixed at construction time.

No model call happens anywhere in this module, and none may be added. The
calendar is where a governance quota becomes rows, and a quota that a model
participates in setting is not a quota.

Why the exploration count is fixed FIRST
------------------------------------------
REQ-012's substance is that 15-25% of a week's posts use attribute combinations
the model is not confident about, "allocated as explicit calendar slots -- not
left to sampling-algorithm discretion that can be quietly starved as confidence
grows". So the COUNT is computed before a single slot is filled, from the slot
total and the floor, and the assignment loop then works around a decision it
cannot influence. An allocator that decided per slot whether to explore would
satisfy the requirement on the day it was written and drift out of compliance
silently as the bandit sharpened -- which is the exact failure the requirement
names.

`math.ceil`, not `round`. A floor is a floor: 10 slots at 0.15 is 1.5 slots, and
rounding down to 1 puts the week at 10%, under the invariant, while reading as
compliant to anything that checks the floor was "applied".

Where the floor comes from, and why not from here
---------------------------------------------------
It arrives as an explicit parameter. The production path resolves it from
`config.settings.get_exploration_floor()`, which RAISES `InvariantNotSet` while
`exploration_floor` is null in `config/invariants.yaml` -- and it is null today.
That is the `competitor_median_min_n` precedent applied again: an ungoverned
number that gates a decision belongs in the invariants file, null until an
operator writes it, with the code refusing rather than guessing. Nothing has
ever run this on the invariant path; the tracer and the tests supply the floor
explicitly and say so.

The band is checked here anyway, because a floor outside 15-25% is not a
configuration this system has -- REQ-012 states the range, so a value outside it
is a bug wherever it came from.

The attribute design, and the scope of what it guarantees (REQ-021)
---------------------------------------------------------------------
05-01's assignment was a deterministic offset round-robin, correlated by
construction. It is gone. `assign_attribute_combinations` now builds a
**pairwise-balanced greedy design**: walking the week's slots in order, each
attribute takes the level that is currently least paired with the levels already
chosen for the attributes ahead of it in the column order, breaking ties on the
level's own marginal count and then on a rotation keyed to the slot's absolute
index. Every pair of the six categorical columns is therefore driven towards a
flat contingency table by construction rather than audited into one afterwards.

**Its guarantee is quarter-scope, not week-scope, and that is not a caveat --
it is arithmetic.** A ten-post week cannot fill a 3x2 table evenly; measured on
this project's own vocabulary, one week's worst pair reaches Cramer's V ~0.77
while the same design over a 13-week cycle reaches ~0.03 (measured 2026-09-05,
`tests/test_calendar_allocator.py::test_a_quarter_of_this_design_is_measurably_decorrelated`).
That is exactly why `strategy.correlation.audit_calendar_correlation` takes an
explicit [start, end) window and why REQ-021's ceiling is evaluated over a
quarter. Reading an attribute effect off a single week remains invalid, and for
the same reason it was invalid before: there is not enough calendar in a week to
separate the attributes.

Known limits, written down rather than discovered later:

* The design is greedy, not a constructed orthogonal array. It is near-balanced,
  not provably orthogonal, and the audit is what checks it rather than a proof.
* The design cycle is `DESIGN_CYCLE_WEEKS` long and the balance counters reset
  at each cycle boundary, so the guarantee is *within* a cycle. The tie-break
  rotation uses the ABSOLUTE slot index, so consecutive cycles are different
  designs rather than the same 13 weeks replayed -- template convergence
  (T-05-09) is a compliance concern, not only a statistical one.
* The week's design is a pure function of `(vocabulary, slots, week_index)`,
  reconstructed by replaying the cycle from its start. A channel that changes
  `posts_per_week` mid-cycle restarts the design at the new slot count; the
  replayed history for that cycle is then hypothetical, and the audit -- which
  reads the rows that were actually written -- is the thing that would notice.
* **A 13-week audit window that STRADDLES a cycle boundary measures worse than
  an aligned one**, because it sees the tail of one truncated design and the
  head of another rather than one complete design. Measured 2026-09-06 on this
  project's vocabulary: aligned, the worst pair is 0.03-0.07 at every slot
  count tested; straddling, it is 0.045 at 21 slots/week, 0.086 at 10, and
  **0.244 at 4** -- still under the 0.3 the research proposes, but not
  comfortably, and at four posts a week the margin is mostly luck. Use
  `design_cycle_window` to align an audit window, and treat a low-volume
  channel's straddled quarter as a weak measurement rather than a clean pass.
  A rolling trailing-13-week variant was tried as a fix and is WORSE (0.66 at
  4 slots/week, measured the same day): each week then optimises against a
  history the next week does not share, so the weeks stop composing into a
  design at all.

Where the bandit may act, and where it may not
------------------------------------------------
Phase 6 owns the real bandit. The seam is here already, as an optional callable
ranking a combination's confidence, and it is deliberately narrow: the bandit
chooses **which of the week's already-designed combinations occupy the
exploration slots**, and nothing else. It cannot change how many exploration
slots exist (the count is bound before the callable is ever evaluated), and it
cannot introduce a combination the design did not produce -- so the placement is
a permutation of the week's multiset, which leaves every contingency table, and
therefore the quarter's decorrelation guarantee, untouched. A bandit that
refuses to rank degrades to the design order and keeps every exploration slot.

One transaction, both tables
------------------------------
A `content_items` row and its `content_attributes` row are written inside one
transaction, so the pair either both exist or neither does. §B5's comment on
that table says attributes are written BEFORE publish because attributes
recorded after the fact would be chosen knowing the outcome; a crash that left
an item without its attributes would leave exactly the row somebody later
backfills from hindsight.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import itertools
import math
from typing import Any, Callable, Mapping, Sequence

from agents.hypotheses import ChannelVocabulary
from db.client import log_event

__all__ = [
    "DESIGN_CYCLE_WEEKS",
    "DESIGN_EPOCH",
    "EXPLORATION_FLOOR_BAND",
    "ExplorationFloorOutOfBand",
    "WeekCalendar",
    "allocate_exploration_slots",
    "assign_attribute_combinations",
    "attribute_columns",
    "build_week_calendar",
    "design_cycle_window",
    "design_week_index",
    "exploration_slot_indices",
]

#: REQ-012's band, verbatim: "15-25% of weekly posts".
EXPLORATION_FLOOR_BAND = (0.15, 0.25)

#: How many weeks the balanced design runs before its counters reset.
#:
#: Thirteen, because that is a calendar quarter and a quarter is the window the
#: REQ-021 audit is scoped to. The two numbers are the same number on purpose:
#: a design whose balance cycle were longer than the audit window would be
#: audited mid-cycle, i.e. at its least balanced.
#:
#: This is NOT `research/scoring.py`'s 90-day trailing window. That one is a
#: lookback over observed competitor posts; this one is a forward design cycle
#: over slots we are about to create. 05-RESEARCH flags conflating them.
DESIGN_CYCLE_WEEKS = 13

#: The Monday the design cycle counts from. 2024-01-01 was a Monday.
#:
#: An epoch rather than a stored counter: the week index has to be derivable
#: from the week being planned, or a crash-resumed run would restart the design
#: and quietly re-plan a week the previous attempt had already designed.
DESIGN_EPOCH = dt.datetime(2024, 1, 1, tzinfo=dt.timezone.utc)

#: The `content_items.kind` the tracer writes. One value because the tracer is
#: one channel; 05-02 draws it from the channel's platform.
DEFAULT_KIND = "video"

#: The `content_items.status` a freshly planned item starts in.
PLANNED_STATUS = "planned"

HOURS_PER_WEEK = 168


class ExplorationFloorOutOfBand(ValueError):
    """
    The exploration floor is not inside REQ-012's 15-25% band.

    A `ValueError` rather than a silent clamp: clamping an out-of-band floor to
    the nearest legal value would produce a compliant calendar from a
    non-compliant configuration, and the configuration is the thing that needs
    fixing.
    """


@dataclasses.dataclass(frozen=True)
class WeekCalendar:
    """What one call to `build_week_calendar` committed."""

    content_item_ids: tuple[int, ...]
    exploration_item_ids: tuple[int, ...]
    slots: int
    exploration_slots: int
    floor: float
    week_start: dt.datetime
    week_index: int

    @property
    def exploration_share(self) -> float:
        return self.exploration_slots / self.slots if self.slots else 0.0


def allocate_exploration_slots(total_weekly_posts: int, floor: float) -> int:
    """
    How many of the week's slots are exploration. Computed before any are filled.

    Refuses a floor outside REQ-012's band, and refuses a non-positive slot
    count -- a "week" with no posts is not a calendar and the quota question
    does not arise.
    """
    low, high = EXPLORATION_FLOOR_BAND
    if not isinstance(floor, (int, float)) or isinstance(floor, bool):
        raise ExplorationFloorOutOfBand(
            f"the exploration floor must be a number, got {floor!r}"
        )
    if not math.isfinite(float(floor)) or not (low <= float(floor) <= high):
        raise ExplorationFloorOutOfBand(
            f"the exploration floor {floor!r} is outside REQ-012's band "
            f"[{low}, {high}]. The floor is a governance number set by an "
            f"operator in config/invariants.yaml; a value outside the band the "
            f"requirement states is a bug wherever it came from, and clamping "
            f"it would produce a compliant calendar from a broken setting."
        )
    if total_weekly_posts <= 0:
        raise ValueError(
            f"a week needs at least one slot, got {total_weekly_posts!r}"
        )
    return math.ceil(total_weekly_posts * float(floor))


def exploration_slot_indices(slots: int, exploration_slots: int) -> frozenset[int]:
    """
    Which slot indices explore, spread evenly across the week.

    Evenly rather than "the first N": clustering every exploration slot at the
    start of the week makes the quota a Monday phenomenon, and the day of week
    is itself one of the attributes the design is trying to decorrelate.
    """
    if exploration_slots >= slots:
        return frozenset(range(slots))
    return frozenset((i * slots) // exploration_slots for i in range(exploration_slots))


def design_week_index(week_start: dt.datetime) -> int:
    """
    Which week of the design this `week_start` is, counted from `DESIGN_EPOCH`.

    Derived from the date rather than from a stored counter -- see DESIGN_EPOCH.
    A week before the epoch is refused rather than counted negatively, because a
    negative index would silently run the cycle backwards.
    """
    if week_start.tzinfo is None:
        raise ValueError(
            f"week_start {week_start!r} is naive. The design index is a count of "
            f"whole weeks from a UTC epoch, and a naive datetime makes that "
            f"count depend on whoever reads it."
        )
    delta = week_start - DESIGN_EPOCH
    if delta.total_seconds() < 0:
        raise ValueError(
            f"week_start {week_start.isoformat()} precedes the design epoch "
            f"{DESIGN_EPOCH.isoformat()}."
        )
    return delta.days // 7


def design_cycle_window(week_index: int) -> tuple[int, int]:
    """
    The [first, next_first) week indices of the cycle containing `week_index`.

    Exists so an audit window can be aligned to a complete design rather than
    straddling two truncated ones -- see the docstring's measured figures. A
    caller that ignores this gets a valid but weaker measurement, which is why
    this returns the window instead of enforcing it.
    """
    if week_index < 0:
        raise ValueError(f"week_index must be non-negative, got {week_index!r}")
    first = (week_index // DESIGN_CYCLE_WEEKS) * DESIGN_CYCLE_WEEKS
    return first, first + DESIGN_CYCLE_WEEKS


def _design_positions(
    columns: Mapping[str, tuple[str, ...]], *, first_absolute: int, count: int
) -> list[dict[str, str]]:
    """
    The pairwise-balanced greedy design, replayed for `count` consecutive slots.

    `first_absolute` is the absolute slot index of the first position, used only
    for the tie-break rotation -- the balance counters always start empty here,
    so a caller replaying a cycle must start at that cycle's first position.

    The scoring order is (pair load, marginal count, rotation). Pair load first
    because REQ-021's ceiling is a statement about PAIRS: a design that balanced
    marginals first would spread each column evenly and still be free to pair
    the same two levels together every time, which is exactly the confound the
    requirement exists to prevent.
    """
    names = list(columns)
    marginal = {name: dict.fromkeys(columns[name], 0) for name in names}
    joint = {
        (a, b): {(x, y): 0 for x in columns[a] for y in columns[b]}
        for a, b in itertools.combinations(names, 2)
    }

    design: list[dict[str, str]] = []
    for offset in range(count):
        absolute = first_absolute + offset
        chosen: dict[str, str] = {}
        for position, name in enumerate(names):
            levels = columns[name]
            best_score: tuple[int, int] | None = None
            best_level = levels[0]
            # Rotated candidate order, so ties do not always fall to the first
            # level -- which would reintroduce the round-robin lockstep this
            # design replaced.
            for step in range(len(levels)):
                candidate = levels[(step + absolute) % len(levels)]
                pair_load = sum(
                    joint[(earlier, name)][(chosen[earlier], candidate)]
                    for earlier in names[:position]
                )
                score = (pair_load, marginal[name][candidate])
                if best_score is None or score < best_score:
                    best_score = score
                    best_level = candidate
            chosen[name] = best_level
            marginal[name][best_level] += 1
            for earlier in names[:position]:
                joint[(earlier, name)][(chosen[earlier], best_level)] += 1
        design.append(chosen)
    return design


def _rank_by_confidence(
    design: Sequence[Mapping[str, str]], bandit: Callable[[Mapping[str, str]], Any]
) -> list[int] | None:
    """
    The design's slot indices ordered least-confident first, or None.

    None means "the bandit declined", and it is all-or-nothing on purpose: a
    week ranked for some combinations and not others would place SOME
    exploration slots by confidence and the rest by design order, which is a
    third behaviour nobody specified and nobody would notice.
    """
    scores: list[float] = []
    for combination in design:
        try:
            value = bandit(dict(combination))
        except Exception:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if not math.isfinite(float(value)):
            return None
        scores.append(float(value))
    # Index as the tie-break so equal confidences keep design order -- a stub
    # that reports the SAME maximum confidence for everything must not shuffle.
    return sorted(range(len(design)), key=lambda i: (scores[i], i))


def assign_attribute_combinations(
    vocabulary: ChannelVocabulary,
    slots: int,
    week_index: int,
    *,
    exploration_indices: frozenset[int] | set[int] = frozenset(),
    bandit: Callable[[Mapping[str, str]], Any] | None = None,
) -> tuple[dict[str, str], ...]:
    """
    One attribute combination per slot, from the pairwise-balanced design.

    The bandit -- when supplied and when it ranks -- decides only WHICH of these
    combinations sits in an exploration slot. `exploration_indices` is passed
    IN, already decided; this function never computes it and never consults the
    floor. That separation is REQ-012's substance, not a style choice: see the
    module docstring, and `tests/test_calendar_allocator.py`'s call-order stub.
    """
    if slots <= 0:
        raise ValueError(f"a week needs at least one slot, got {slots!r}")
    if week_index < 0:
        raise ValueError(f"week_index must be non-negative, got {week_index!r}")

    columns = vocabulary.columns()
    cycle_week = week_index % DESIGN_CYCLE_WEEKS
    cycle_start_week = week_index - cycle_week
    cycle = _design_positions(
        columns,
        first_absolute=cycle_start_week * slots,
        count=(cycle_week + 1) * slots,
    )
    design = cycle[cycle_week * slots :]

    if bandit is None or not exploration_indices:
        return tuple(design)

    ranked = _rank_by_confidence(design, bandit)
    if ranked is None:
        return tuple(design)

    explore_positions = sorted(exploration_indices)
    least_confident = ranked[: len(explore_positions)]
    remaining = sorted(set(range(slots)) - set(least_confident))
    exploit_positions = [i for i in range(slots) if i not in exploration_indices]

    placed: list[dict[str, str] | None] = [None] * slots
    for position, source in zip(explore_positions, least_confident):
        placed[position] = design[source]
    for position, source in zip(exploit_positions, remaining):
        placed[position] = design[source]
    assert all(item is not None for item in placed)
    return tuple(item for item in placed if item is not None)


def _insert_content_item(
    conn: Any,
    *,
    asset_id: int,
    tactic_id: int | None,
    kind: str,
    planned_for: dt.datetime,
    is_exploration: bool,
    status: str,
) -> int:
    row = conn.execute(
        "INSERT INTO content_items "
        "(asset_id, tactic_id, kind, planned_for, is_exploration, status) "
        "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
        (asset_id, tactic_id, kind, planned_for, is_exploration, status),
    ).fetchone()
    return int(row[0])


def _insert_content_attributes(
    conn: Any, content_item_id: int, attributes: Mapping[str, str]
) -> None:
    conn.execute(
        "INSERT INTO content_attributes "
        "(content_item_id, hook_type, format, topic_cluster, cta_type, "
        " length_bucket, time_block) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (
            content_item_id,
            attributes["hook_type"],
            attributes["format"],
            attributes["topic_cluster"],
            attributes["cta_type"],
            attributes["length_bucket"],
            attributes["time_block"],
        ),
    )


def build_week_calendar(
    conn: Any,
    *,
    asset_id: int,
    channel_id: int,
    tactic_id: int | None,
    week_start: dt.datetime,
    slots: int,
    vocabulary: ChannelVocabulary,
    floor: float,
    kind: str = DEFAULT_KIND,
    status: str = PLANNED_STATUS,
    week_index: int | None = None,
    bandit: Callable[[Mapping[str, str]], Any] | None = None,
) -> WeekCalendar:
    """
    Write one week of planned content items, each with its attributes row.

    `channel_id` is taken and used only for the event trail: `content_items` has
    no channel column in §B5 -- an item belongs to an asset and reaches a
    channel through its publication -- so recording it here is how the calendar
    that produced these rows stays traceable to the channel strategy that sized
    it.

    Everything is inside ONE transaction. A partial week is worse than no week:
    the missing half looks identical to a week that was simply smaller.

    `week_index` defaults to the design index of `week_start`; a caller may pass
    one to plan an out-of-sequence week. `bandit` is Phase 6's seam and is
    evaluated only inside `assign_attribute_combinations`, which happens strictly
    AFTER the two lines below have fixed the quota.
    """
    # --- The quota, fixed here, before anything else in this function runs. ---
    # Nothing between this line and the assignment call may consult confidence:
    # `assign_attribute_combinations` receives the count as an input and has no
    # access to the floor. tests/test_calendar_allocator.py asserts the order
    # with a recording stub, because a reordering would still look correct.
    exploration_slots = allocate_exploration_slots(slots, floor)
    exploring = exploration_slot_indices(slots, exploration_slots)

    if week_index is None:
        week_index = design_week_index(week_start)
    combinations = assign_attribute_combinations(
        vocabulary,
        slots,
        week_index,
        exploration_indices=exploring,
        bandit=bandit,
    )

    item_ids: list[int] = []
    exploration_ids: list[int] = []

    with conn.transaction():
        for index in range(slots):
            planned_for = week_start + dt.timedelta(
                hours=index * HOURS_PER_WEEK / slots
            )
            is_exploration = index in exploring
            content_item_id = _insert_content_item(
                conn,
                asset_id=asset_id,
                tactic_id=tactic_id,
                kind=kind,
                planned_for=planned_for,
                is_exploration=is_exploration,
                status=status,
            )
            _insert_content_attributes(conn, content_item_id, combinations[index])
            item_ids.append(content_item_id)
            if is_exploration:
                exploration_ids.append(content_item_id)

        # INSIDE the transaction, and this is load-bearing rather than tidy.
        #
        # `orchestrator/stages/strategy_stage.py::_recorded_slot_count` says
        # this event is "written inside the same transaction as the week's
        # rows, so the figure and the rows it describes are committed together
        # or not at all". It was not: this call sat after the `with` block, on
        # an autocommit connection, so a crash in the gap committed the week
        # and lost the count.
        #
        # And since WR-01 that gap is not a missing log line, it is a wrong
        # accusation. `_week_already_planned` treats "items exist, no
        # calendar_built event" as its `planned is None` case and raises
        # `StrategyStageInputMissing` saying something ELSE wrote these rows.
        # A crash between the commit and this call would therefore dead-letter
        # the next run at 4am with a diagnosis that is wrong about this
        # system's own work -- the single most expensive kind of error message
        # to be woken up by.
        log_event(
            conn,
            "strategy.calendar_built",
            asset_id=asset_id,
            channel_id=channel_id,
            tactic_id=tactic_id,
            slots=slots,
            exploration_slots=exploration_slots,
            floor=float(floor),
            week_start=week_start.isoformat(),
            week_index=week_index,
        )

    return WeekCalendar(
        content_item_ids=tuple(item_ids),
        exploration_item_ids=tuple(exploration_ids),
        slots=slots,
        exploration_slots=exploration_slots,
        floor=float(floor),
        week_start=week_start,
        week_index=week_index,
    )


def attribute_columns(vocabulary: ChannelVocabulary) -> Sequence[str]:
    """The `content_attributes` columns this allocator writes."""
    return tuple(vocabulary.columns())
