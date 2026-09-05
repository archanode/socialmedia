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

What is tracer-thin here, stated plainly
------------------------------------------
The attribute ASSIGNMENT is a deterministic offset round-robin, and it is
CORRELATED BY CONSTRUCTION -- each column advances one step per slot, so
hook_type and format move in lockstep at a fixed lag. That is a functionality
gap, not an architectural one: 05-02 replaces `assign_attributes` with a
fractional-factorial design and nothing else in this module changes. Until it
does, **no attribute-level result may be read off a calendar this function
built** -- the correlation is in the design, so any apparent effect of hook_type
is indistinguishable from an effect of format. REQ-021's decorrelation ceiling
is 05-02's to meet.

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
import math
from typing import Any, Mapping, Sequence

from agents.hypotheses import ChannelVocabulary
from db.client import log_event

__all__ = [
    "EXPLORATION_FLOOR_BAND",
    "ExplorationFloorOutOfBand",
    "WeekCalendar",
    "allocate_exploration_slots",
    "assign_attributes",
    "build_week_calendar",
    "exploration_slot_indices",
]

#: REQ-012's band, verbatim: "15-25% of weekly posts".
EXPLORATION_FLOOR_BAND = (0.15, 0.25)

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


def assign_attributes(
    vocabulary: ChannelVocabulary, slot_index: int
) -> dict[str, str]:
    """
    One attribute combination for one slot. Deterministic, and correlated.

    See the module docstring: each column advances by the slot index plus its
    own position, which avoids the degenerate case where every column takes its
    first value on slot 0 forever, but leaves the columns moving at a fixed
    relative lag. That is 05-02's problem to solve with a fractional-factorial
    design; it is stated here so nobody reads decorrelation into a round-robin.
    """
    columns: Mapping[str, tuple[str, ...]] = vocabulary.columns()
    return {
        name: values[(slot_index + position) % len(values)]
        for position, (name, values) in enumerate(columns.items())
    }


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
    """
    exploration_slots = allocate_exploration_slots(slots, floor)
    exploring = exploration_slot_indices(slots, exploration_slots)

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
            _insert_content_attributes(
                conn, content_item_id, assign_attributes(vocabulary, index)
            )
            item_ids.append(content_item_id)
            if is_exploration:
                exploration_ids.append(content_item_id)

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
    )
    return WeekCalendar(
        content_item_ids=tuple(item_ids),
        exploration_item_ids=tuple(exploration_ids),
        slots=slots,
        exploration_slots=exploration_slots,
        floor=float(floor),
        week_start=week_start,
    )


def attribute_columns(vocabulary: ChannelVocabulary) -> Sequence[str]:
    """The `content_attributes` columns this allocator writes."""
    return tuple(vocabulary.columns())
