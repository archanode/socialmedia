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

What REQ-012's 15-25% band bounds -- the ruling, not a tolerance
------------------------------------------------------------------
**The band bounds the FLOOR an operator may set. It does not bound the
resulting share.** That is stated here rather than left implicit because the
two readings differ across a third of this allocator's legal input space, and
until 05-VERIFICATION measured it the difference was recorded nowhere.

`allocate_exploration_slots` returns `ceil(slots * floor)`, so the share is

    floor  <=  ceil(slots * floor) / slots  <  floor + 1/slots

-- never below the floor, which is what a floor means, and above it by at most
one slot's worth of rounding. Measured 2026-09-06 across the WHOLE legal input
space (`slots` 1..21 per `strategy.cascade.MAX_POSTS_PER_WEEK`, floors 0.15 /
0.20 / 0.25): **26 of the 63 combinations put the share above 0.25**, and at the
mid-band floor of 0.20 six weekly volumes do -- 1, 2, 3, 6, 7 and 11. Six posts
a week at floor 0.20 is 33.3%.

Why binding the SHARE instead was rejected -- measured, not argued
...................................................................
An output-bound band needs an integer count `k` with `0.15 <= k/slots <= 0.25`.
Two measurements taken over the same input space kill it:

  * At `slots` = 1, 2, 3 and **7** no integer `k` satisfies that at all. Seven
    posts a week is daily posting, the most ordinary cadence there is, so an
    output-bound band would make a governance number veto a content cadence.
  * At `floor = 0.25` -- the band's own top, and a legal operator value -- the
    share lands at or under 0.25 only when `slots` is a multiple of 4. There is
    no weekly volume beyond which it is guaranteed. An output-bound band would
    make the operator's own maximum legal floor illegal at 15 of the 21 legal
    volumes.

And where an output band IS satisfiable at a small volume, it is satisfiable
only by going under the floor: at 6 slots with `floor = 0.20` the sole count
whose share lands inside [0.15, 0.25] is 1, i.e. 16.7% -- inside the band and
BELOW the floor. That is the starvation REQ-012 exists to forbid, reached by a
rounding rule instead of by a sampling algorithm, which makes it harder to see
rather than better. Hence no clamp here, and none may be added.

What is enforced, and what is merely recorded
...............................................
  * `EXPLORATION_FLOOR_BAND` validates the INPUT floor. Enforced, by refusal.
  * `share >= floor` holds unconditionally. Enforced, by `ceil`.
  * `share <= 0.25` holds once the week is long enough to express the floor as
    a fraction. NOT enforced -- `minimum_slots_for_in_band_share` COMPUTES that
    volume rather than asserting one, and no code refuses a shorter week.
  * A week whose share left the band is RECORDED: `WeekCalendar.share_above_band`
    and the `share` / `share_above_band` keys on `strategy.calendar_built`. This
    is the half that was missing. The rounding rule was disclosed in a test
    docstring; its consequence for a real week was visible nowhere.

ROADMAP criterion 3's "within the 15-25% band" and REQUIREMENTS REQ-012's
verification line both read as claims about the OUTPUT share. On the ruling
above they are claims about the input floor, and their wording is wrong. That
wording is an owner/operator amendment, not a code change, and it is NOT made
here -- 05-VERIFICATION's human-verification list item 2 is where it sits.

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

story_type: a nested column, balanced in its own pass
-------------------------------------------------------
`story_type` (migration 038) exists only for video. Run through the design
above it would be handed to stills, so `_design_positions` draws the six columns
unchanged and `_assign_story_types` then walks the cycle's VIDEO positions with
the same (pair load, marginal, rotation) greedy rule, balancing each story type
against the six levels already chosen there. Every still gets `none`. Both
passes are pure functions of the cycle, so a week is still reconstructed by
replay, and both run before the bandit ranks, so the bandit sees the complete
combination. The audit measures story_type pairs on video rows only
(`strategy.correlation.NESTED_COLUMNS`) -- the population it is balanced over.

Its pairs measure WORSE than the six columns' at low volume, and that is cell
arithmetic, not the design: eight levels over a quarter's video slots leaves one
or two observations per cell. Measured 2026-10-28, one video format among three,
aligned quarter, worst story_type pair: 0.70 at 4 slots/week (17 videos), 0.33 at
7, 0.20 at 10, 0.13 at 14, 0.11 at 21; with two video formats, 0.31 / 0.19 /
0.13 / 0.09 / 0.06. Scoring marginal-first instead was measured too and is no
better at any volume. A channel that wants these pairs under the ceiling at a
low cadence narrows `vocabulary.story_type`.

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
import re
from typing import Any, Callable, Mapping, Sequence
from zoneinfo import ZoneInfo

from agents.hypotheses import ChannelVocabulary
from config.story_types import NOT_A_VIDEO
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
    "exploration_share",
    "exploration_slot_indices",
    "minimum_slots_for_in_band_share",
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

#: ~~The `content_items.kind` the tracer writes.~~ RETIRED 2026-09-10.
#:
#: This was `"video"`, described as a tracer placeholder that "05-02 draws from
#: the channel's platform". 05-02 never landed, nothing ever passed `kind=`, and
#: on the first real calendar this system produced ALL SEVEN planned items came
#: out `video` -- including two `carousel`, a `single_image`, a `static_image`
#: and a `text_graphic`. Those five would have gone to Kling at ~8 credits per
#: 5s instead of Nano Banana at ~2 credits an image: four times the price, to
#: render a video for a post specified as a still.
#:
#: `kind` is now derived PER ITEM from the format the design assigned it, via
#: `ChannelVocabulary.lane_for`. There is no default, because the default was
#: the defect: a fixed value cannot be right for a channel that posts more than
#: one shape, and the platform cannot decide it either -- Instagram takes both.
#:
#: The agent that invents a format now declares its lane alongside it, and a
#: format with no declared lane refuses rather than falling back.
DEFAULT_KIND = None

#: The `content_items.status` a freshly planned item starts in.
PLANNED_STATUS = "planned"

HOURS_PER_WEEK = 168

#: The audience's local timezone -- the anchor that turns an assigned
#: `time_block` into a wall-clock posting time. US-primary per
#: `config/assets/ginrummysuper.yaml` (audience block: "United States
#: (primary). Secondary EN-language: CA, UK, AU."). US Eastern is the
#: single-anchor approximation for that spread: early-evening ET catches both
#: US coasts and is late-evening in the UK. When a second asset with a
#: different audience lands this becomes a per-asset field read from the asset
#: config (the caller already holds `asset_id`), not a module constant. DST is
#: handled by `ZoneInfo`, so "evening" stays evening across the shifts.
AUDIENCE_TZ = ZoneInfo("America/New_York")

#: Where each `time_block` attribute lands on the audience's clock. These fix
#: only the representative hour WITHIN a block, nothing more: they are PRIORS,
#: not learned facts. The cold-start system has no `post_scores` yet, and
#: REQ-021's whole point is that the learning loop discovers which block wins
#: from measured data -- "best time to post" numbers are [F] folklore and are
#: deliberately NOT encoded here. What this map buys is only that a post the
#: agents tagged `evening` actually goes out in the evening. Before it, the
#: planned time was a mechanical even spread across all 168 hours (the 4am and
#: midnight slots), which made the `time_block` the loop MEASURES disagree with
#: when the post truly ran -- "an observation about nothing", per
#: `ops/publish_tick.py`.
TIME_BLOCK_LOCAL_HOUR = {
    "morning": 9,
    "midday": 13,
    "afternoon": 15,
    "evening": 19,
    "night": 21,
}

#: The local hour for an assigned block the STRATEGY did not anchor and the map
#: above does not name -- midday, the safest daytime default.
#:
#: LAST RESORT, not the ordinary path, since 2026-09-15. The vocabulary now
#: carries `time_block_hour`, where the agent that invents a block declares
#: what hour it means, and the cascade prompt asks for it -- so reaching this
#: constant means a strategy written before that field existed, or one whose
#: block the five English words above do not cover. It stays because raising
#: instead would stop a live channel posting over a label, and a post at midday
#: is recoverable where a dark week is not; but it is LOGGED
#: (`strategy.time_block_unanchored`) rather than taken silently, because
#: silence is exactly how `weekday_evening` came to mean one in the afternoon.
DEFAULT_BLOCK_LOCAL_HOUR = 13

#: Words inside a compound label that name a part of the day. The five block
#: words map through `TIME_BLOCK_LOCAL_HOUR`; these are the synonyms the SMM
#: actually writes. Same status as that map: where a label points on the clock,
#: never a claim about which hour performs.
_LABEL_WORD_HOUR = {
    **TIME_BLOCK_LOCAL_HOUR,
    "noon": 12,
    "lunch": 12,
    "lunchtime": 12,
    "late": 21,
}

#: The two day-type words a compound label can carry (`weekend_morning`).
WEEKEND_WORD = "weekend"
WEEKDAY_WORD = "weekday"

_LABEL_HOUR_DIGITS = re.compile(r"(?<!\d)(\d{1,2})(?!\d)")
_LABEL_WORDS = re.compile(r"[a-z]+")


def _parsed_label_hour(time_block: str) -> int | None:
    """
    The hour a compound label names in its own text, or None.

    Measured 2026-10-30: the live strategies write `weekday_evening`,
    `weekend_morning`, `weekend_midday` and Oliver's `et_21_22`, and none of
    them declared `time_block_hour`, so every one fell to the 13:00 default --
    both of a channel's daily posts went out a minute apart at one in the
    afternoon. An explicit hour in the label (`et_21_22` -> 21) wins over a
    part-of-day word (`weekday_evening` -> 19).
    """
    label = str(time_block).lower()
    for match in _LABEL_HOUR_DIGITS.finditer(label):
        hour = int(match.group(1))
        if 0 <= hour <= 23:
            return hour
    for word in _LABEL_WORDS.findall(label):
        if word in _LABEL_WORD_HOUR:
            return _LABEL_WORD_HOUR[word]
    return None


def block_local_hour(
    time_block: str, time_block_hour: Mapping[str, int] | None = None
) -> tuple[int, str]:
    """
    The audience-local hour for one block, and WHERE that hour came from.

    Four sources, most specific first: the strategy's own
    `vocabulary.time_block_hour` (the agent anchored its own label), the
    five-word module map (a named block from before that field existed), the
    hour the label's own text names (`weekday_evening`, `et_21_22`), and the
    midday default. The source is returned rather than inferred by the caller
    so the fall-through can be logged as what it is.
    """
    if time_block_hour:
        declared = time_block_hour.get(time_block)
        if isinstance(declared, int) and not isinstance(declared, bool):
            if 0 <= declared <= 23:
                return declared, "strategy"
    if time_block in TIME_BLOCK_LOCAL_HOUR:
        return TIME_BLOCK_LOCAL_HOUR[time_block], "named_block"
    parsed = _parsed_label_hour(time_block)
    if parsed is not None:
        return parsed, "parsed_label"
    return DEFAULT_BLOCK_LOCAL_HOUR, "default"


def block_day_type(time_block: str) -> str | None:
    """`weekend`, `weekday`, or None when the label names no day type."""
    words = set(_LABEL_WORDS.findall(str(time_block).lower()))
    if WEEKEND_WORD in words:
        return WEEKEND_WORD
    if WEEKDAY_WORD in words:
        return WEEKDAY_WORD
    return None


#: Two posts on one channel on one day go out at least this far apart. Two
#: posts a minute apart compete for the same audience session, and the second
#: one's reading tells the loop nothing about its time block.
MIN_SAME_DAY_GAP_HOURS = 2


def arrange_time_blocks(
    combinations: Sequence[Mapping[str, str]],
    slots: int,
    week_start: dt.datetime,
    exploring: frozenset[int],
    time_block_hour: Mapping[str, int] | None = None,
) -> list[dict[str, str]]:
    """
    Re-seat the week's `time_block` values so each lands on a day it fits.

    Swaps happen between two slots of the same exploration class: whole
    combinations between slots of the same format first (every pairwise table
    unchanged), and only the `time_block` VALUES as a fallback. Either way the
    week's multiset of every attribute -- the balanced design and REQ-012's
    quota -- is unchanged. Two rules, greedy:

      1. a `weekend_*` block sits on a Saturday or Sunday and a `weekday_*`
         block on Monday-Friday, when a swap partner exists;
      2. two slots on one day resolve to hours at least
         `MIN_SAME_DAY_GAP_HOURS` apart, when a swap partner exists.

    A week no swap can satisfy is left as it is: an awkward hour beats a
    missing post.
    """
    out = [dict(c) for c in combinations]
    if slots <= 1:
        return out

    def day_of(index: int) -> int:
        offset = index * 7 // slots
        return (week_start + dt.timedelta(days=offset)).weekday()

    def fits_day(block: str, index: int) -> bool:
        kind = block_day_type(block)
        if kind is None:
            return True
        weekend = day_of(index) >= 5
        return weekend if kind == WEEKEND_WORD else not weekend

    def hour(block: str) -> int:
        return block_local_hour(block, time_block_hour)[0]

    def day_mates(index: int) -> list[int]:
        offset = index * 7 // slots
        return [j for j in range(slots) if j != index and j * 7 // slots == offset]

    def clashes(block: str, index: int, ignore: int | None = None) -> bool:
        return any(
            abs(hour(out[j]["time_block"]) - hour(block)) < MIN_SAME_DAY_GAP_HOURS
            for j in day_mates(index)
            if j != ignore
        )

    def ok(block: str, index: int, ignore: int | None = None) -> bool:
        return fits_day(block, index) and not clashes(block, index, ignore)

    def same_class(i: int, j: int) -> bool:
        return (i in exploring) == (j in exploring)

    def swap_rows(i: int, j: int) -> None:
        out[i], out[j] = out[j], out[i]

    def swap_blocks(i: int, j: int) -> None:
        out[i]["time_block"], out[j]["time_block"] = (
            out[j]["time_block"], out[i]["time_block"])

    def reseat(good: Callable[[str, int], bool]) -> None:
        # WHOLE-ROW SWAPS FIRST (2026-11-22). Swapping only the time_block
        # VALUE re-pairs it with the other slot's cta_type, hook_type, ... and
        # every such swap moves the week off its balanced design: a quarter
        # measured cta_type x time_block 0.105 where the design gives ~0.03
        # (tests/test_correlation_audit.py). Swapping the whole combination
        # keeps every pairwise table EXACTLY as designed. The partner must
        # carry the same `format` so each slot keeps its format -- the
        # operator's per-slot format priors are positional. Only when no
        # such partner fixes the slot does the value-only swap run.
        for swap, partner_ok in (
            (swap_rows, lambda i, j: out[i].get("format") == out[j].get("format")),
            (swap_blocks, lambda i, j: True),
        ):
            for i in range(slots):
                if good(out[i]["time_block"], i):
                    continue
                for j in range(slots):
                    if j == i or not same_class(i, j) or not partner_ok(i, j):
                        continue
                    a, b = out[i]["time_block"], out[j]["time_block"]
                    if a == b:
                        continue
                    swap(i, j)
                    if good(b, i) and good(a, j):
                        break
                    swap(i, j)

    # Day fit first, then spacing among swaps that keep the day fit.
    reseat(fits_day)
    reseat(ok)
    reseat(ok)
    return out


def slot_planned_for(
    week_start: dt.datetime,
    index: int,
    slots: int,
    time_block: str,
    time_block_hour: Mapping[str, int] | None = None,
) -> dt.datetime:
    """
    When slot `index` of a `slots`-wide week actually posts, in UTC.

    The DAY is an even spread across the week (`index * 7 // slots`), so a
    six-post week lands one post on each of six days rather than bunching. The
    TIME OF DAY is the audience-local hour for the slot's assigned `time_block`
    (the agents' own choice), converted to UTC through `AUDIENCE_TZ` so DST is
    handled. `minute = index` keeps timestamps distinct and ordered on the rare
    dense week that puts two slots on one day.

    `time_block_hour` is the strategy's OWN anchor for its own labels and wins
    over the module map -- see `ChannelVocabulary.time_block_hour`. Without it,
    a block the five English words do not name fell silently to midday, which
    is how a post the loop records as `weekday_evening` came to be scheduled
    for one in the afternoon.

    This REPLACES the old `week_start + index * 168/slots` spread, which ignored
    `time_block` entirely and scheduled posts around the clock (item 41 was
    tagged `evening` and scheduled for 04:00). See `TIME_BLOCK_LOCAL_HOUR`. The
    UTC date of `week_start + day_offset` is used as the local calendar date:
    week_start is a midnight-UTC Monday, so this reads as "day N of the week at
    evening-local", which is the intent. It keeps every slot inside the week
    in the AUDIENCE's days, NOT always inside `[week_start, week_start + 7
    days)` in UTC: a Sunday slot at 20:00 ET or later (19:00 once DST ends) is
    Monday in UTC. `_week_already_planned` counts the week in local days for
    exactly that reason (2026-10-23).
    """
    day_offset = index * 7 // slots
    local_hour, _source = block_local_hour(time_block, time_block_hour)
    day = (week_start + dt.timedelta(days=day_offset)).astimezone(dt.timezone.utc)
    local_dt = dt.datetime(
        day.year,
        day.month,
        day.day,
        local_hour,
        index % 60,
        tzinfo=AUDIENCE_TZ,
    )
    return local_dt.astimezone(dt.timezone.utc)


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

    @property
    def share_above_band(self) -> bool:
        """
        Did `ceil` rounding put this week's share above the band's top?

        A FACT about the week, not a verdict on it. See the module docstring's
        ruling: the band bounds the floor an operator may set, and a short week
        cannot express a 10-point band, so this being True is arithmetic rather
        than a violation. It exists so the arithmetic is visible per week --
        `strategy.calendar_built` carries the same figure -- instead of being
        rediscovered by whoever next divides two numbers in the events table.
        """
        return self.exploration_share > EXPLORATION_FLOOR_BAND[1]


def _require_floor_in_band(floor: float) -> float:
    """
    The floor as a float, or `ExplorationFloorOutOfBand`.

    Split out of `allocate_exploration_slots` so the share helpers below apply
    the SAME admission rule rather than a second reading of it -- two validators
    for one governance number is how the two readings drift apart.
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
    return float(floor)


def allocate_exploration_slots(total_weekly_posts: int, floor: float) -> int:
    """
    How many of the week's slots are exploration. Computed before any are filled.

    Refuses a floor outside REQ-012's band, and refuses a non-positive slot
    count -- a "week" with no posts is not a calendar and the quota question
    does not arise.

    `ceil`, so the RESULT is at least the floor. It may be above the band's top
    at small weekly volumes; that is the module docstring's ruling and it is not
    clamped here or anywhere.
    """
    checked = _require_floor_in_band(floor)
    if total_weekly_posts <= 0:
        raise ValueError(
            f"a week needs at least one slot, got {total_weekly_posts!r}"
        )
    return math.ceil(total_weekly_posts * checked)


def exploration_share(total_weekly_posts: int, floor: float) -> float:
    """
    The share this allocator actually produces for a week of this size.

    Exists so callers and tests read the OUTPUT off one function instead of
    re-deriving `count / slots` each time -- the derivation nobody had written
    down is the reason the band's two readings went unnoticed for a phase.
    """
    return allocate_exploration_slots(total_weekly_posts, floor) / total_weekly_posts


def minimum_slots_for_in_band_share(floor: float) -> int | None:
    """
    The smallest weekly volume at and above which the share is also <= 25%.

    `None` when no such volume exists, which is the case at `floor = 0.25`
    exactly: there the share clears the band's top for every `slots` that is not
    a multiple of 4, forever, so there is no threshold to name.

    COMPUTED, never asserted, and returned rather than enforced. A function that
    refused a shorter week would make REQ-012's governance number veto a content
    cadence -- see the module docstring, where the alternative is measured and
    rejected. This is here so a caller who wants the band to hold on the OUTPUT
    can size the week for it deliberately, and so the tests can pin the
    threshold instead of quoting one.
    """
    _, high = EXPLORATION_FLOOR_BAND
    checked = _require_floor_in_band(floor)
    if checked >= high:
        return None
    # Above `guaranteed` the bound is analytic: ceil(s*f) < s*f + 1 <= s*h
    # whenever s >= 1/(h - f), so every larger week is in band and the search
    # below is complete rather than a sample.
    guaranteed = math.ceil(1.0 / (high - checked))
    smallest = 1
    for slots in range(1, guaranteed + 1):
        if math.ceil(slots * checked) / slots > high:
            smallest = slots + 1
    return smallest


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


def _assign_story_types(
    design: list[dict[str, str]],
    *,
    story_types: Sequence[str],
    is_video: Callable[[str], bool],
    first_absolute: int,
) -> None:
    """
    Give each VIDEO position a story type, balanced against its six columns.

    The same scoring rule as `_design_positions` -- pair load, then marginal,
    then a rotation keyed to the position's absolute index -- over the video
    positions only, because those are the population the story type varies
    over. Stills get `none`. Mutates `design` in place; deterministic, so a
    replayed cycle reassigns the same types.
    """
    marginal = dict.fromkeys(story_types, 0)
    joint: dict[tuple[str, str, str], int] = {}
    for offset, chosen in enumerate(design):
        if not is_video(chosen["format"]):
            chosen["story_type"] = NOT_A_VIDEO
            continue
        absolute = first_absolute + offset
        best_score: tuple[int, int] | None = None
        best_level = story_types[0]
        for step in range(len(story_types)):
            candidate = story_types[(step + absolute) % len(story_types)]
            pair_load = sum(
                joint.get((column, level, candidate), 0)
                for column, level in chosen.items()
            )
            score = (pair_load, marginal[candidate])
            if best_score is None or score < best_score:
                best_score = score
                best_level = candidate
        for column, level in chosen.items():
            key = (column, level, best_level)
            joint[key] = joint.get(key, 0) + 1
        marginal[best_level] += 1
        chosen["story_type"] = best_level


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


def _permute_exploits_toward_format_priors(
    placed: list[dict[str, str]],
    exploit_positions: list[int],
    priors: Sequence[str],
) -> None:
    """
    Reorder the EXPLOIT slots' combinations toward a per-slot format prior.

    A PERMUTATION OF THE WEEK'S OWN MULTISET, and nothing stronger -- the same
    bound the bandit seam carries, for the same reason: a reordering leaves
    every contingency table, and therefore the quarter's decorrelation
    guarantee (REQ-021), untouched, and it cannot reach the exploration count,
    the exploration INDICES, or the combinations sitting in them (REQ-012's
    slots are placed before this runs and are not in `exploit_positions`).

    A PRIOR, not a guarantee: slot i prefers a combination whose `format`
    equals `priors[i]`, greedily in slot order, and a prior the design cannot
    satisfy -- a format the vocabulary never declared, or more requests for a
    format than the design produced -- is simply not matched, leaving design
    order for the remainder. Refusing an unsatisfiable prior would let an
    operator's weekly blueprint veto the balanced design, which is backwards:
    the blueprint is a preference about WHERE shapes land in the week, and the
    design decides WHAT the week contains.
    """
    pool = [placed[position] for position in exploit_positions]
    taken = [False] * len(pool)
    for position in exploit_positions:
        want = priors[position] if position < len(priors) else None
        chosen: int | None = None
        if want:
            for index, combination in enumerate(pool):
                if not taken[index] and combination.get("format") == want:
                    chosen = index
                    break
        if chosen is None:
            for index in range(len(pool)):
                if not taken[index]:
                    chosen = index
                    break
        assert chosen is not None
        taken[chosen] = True
        placed[position] = pool[chosen]


def tilt_counts(shares: Mapping[str, float], total: int) -> dict[str, int]:
    """
    Integer slot counts from target shares, by largest remainder.

    Ties go to the earlier level in `shares`' order, so the same shares give
    the same week.
    """
    levels = list(shares)
    mass = sum(max(0.0, float(shares[v])) for v in levels)
    if total <= 0 or mass <= 0:
        return {v: 0 for v in levels}
    exact = {v: max(0.0, float(shares[v])) / mass * total for v in levels}
    counts = {v: int(math.floor(exact[v])) for v in levels}
    left = total - sum(counts.values())
    order = sorted(levels, key=lambda v: (-(exact[v] - counts[v]), levels.index(v)))
    for v in order[:left]:
        counts[v] += 1
    return counts


def _tilt_exploit_columns(
    placed: list[dict[str, str]],
    exploit_positions: list[int],
    targets: Mapping[str, Mapping[str, float]],
) -> None:
    """
    Re-draw tilted columns over the EXPLOIT slots to hit target shares.

    Operator 2026-11-22: "tilt the weekly mix toward what's working". This is
    the one step in this module that is NOT a permutation of the week's own
    multiset, so its bounds are the whole of its safety:

      * exploration slots are never touched -- `exploit_positions` excludes
        them, and their count and indices were fixed before this runs (REQ-012);
      * only the columns in `targets` move, and the targets come from
        `learning.posteriors.exploit_tilt_shares`, where a level short of
        REQ-005's evidence bar keeps exactly its even share;
      * a slot that changes takes the deficit level it co-occurs with LEAST
        among the other exploit slots, so the tilt does not pile one level
        onto one value of another column (REQ-021's decorrelation, kept as
        far as unequal margins allow; the quarter audit measures it).

    Deterministic: same week, same targets, same result.
    """
    if not exploit_positions:
        return
    for column, shares in targets.items():
        levels = [str(v) for v in shares]
        current = [placed[p].get(column) for p in exploit_positions]
        if not levels or any(v not in levels for v in current):
            continue                    # a vocabulary the targets do not describe
        want = tilt_counts(shares, len(exploit_positions))
        have = {v: current.count(v) for v in levels}
        deficit = {v: want[v] - have[v] for v in levels if want[v] > have[v]}
        if not deficit:
            continue
        surplus = {v: have[v] - want[v] for v in levels if have[v] > want[v]}
        # Change the LAST surplus slots of each level, so earlier days keep
        # the design's own values where they can.
        to_change: list[int] = []
        for v in levels:
            n = surplus.get(v, 0)
            if n:
                holders = [p for p in exploit_positions if placed[p].get(column) == v]
                to_change.extend(holders[-n:])
        for position in sorted(to_change):
            others = {c: x for c, x in placed[position].items() if c != column}

            def load(level: str) -> tuple[int, int]:
                together = sum(
                    1 for q in exploit_positions
                    if q != position and placed[q].get(column) == level
                    for c, x in others.items() if placed[q].get(c) == x
                )
                return together, levels.index(level)

            choice = min((v for v in deficit if deficit[v] > 0), key=load)
            deficit[choice] -= 1
            placed[position] = {**placed[position], column: choice}


def assign_attribute_combinations(
    vocabulary: ChannelVocabulary,
    slots: int,
    week_index: int,
    *,
    exploration_indices: frozenset[int] | set[int] = frozenset(),
    bandit: Callable[[Mapping[str, str]], Any] | None = None,
    exploit_format_priors: Sequence[str] | None = None,
    exploit_tilt: Mapping[str, Mapping[str, float]] | None = None,
) -> tuple[dict[str, str], ...]:
    """
    One attribute combination per slot, from the pairwise-balanced design.

    The bandit -- when supplied and when it ranks -- decides only WHICH of these
    combinations sits in an exploration slot. `exploration_indices` is passed
    IN, already decided; this function never computes it and never consults the
    floor. That separation is REQ-012's substance, not a style choice: see the
    module docstring, and `tests/test_calendar_allocator.py`'s call-order stub.

    `exploit_format_priors` (operator growth directives, per-slot preferred
    `format`) permutes the EXPLOIT slots only, after the exploration placement
    is settled, and only within the week's own multiset -- see
    `_permute_exploits_toward_format_priors` for the exact bound. Exploration
    slots keep exploring whatever the priors say.
    """
    if slots <= 0:
        raise ValueError(f"a week needs at least one slot, got {slots!r}")
    if week_index < 0:
        raise ValueError(f"week_index must be non-negative, got {week_index!r}")

    columns = vocabulary.design_columns()
    cycle_week = week_index % DESIGN_CYCLE_WEEKS
    cycle_start_week = week_index - cycle_week
    cycle = _design_positions(
        columns,
        first_absolute=cycle_start_week * slots,
        count=(cycle_week + 1) * slots,
    )
    _assign_story_types(
        cycle,
        story_types=vocabulary.story_type,
        is_video=lambda value: vocabulary.lane_for(value) == "video",
        first_absolute=cycle_start_week * slots,
    )
    design = cycle[cycle_week * slots :]
    exploit_positions = [i for i in range(slots) if i not in exploration_indices]

    placed: list[dict[str, str]] = list(design)
    if bandit is not None and exploration_indices:
        ranked = _rank_by_confidence(design, bandit)
        if ranked is not None:
            explore_positions = sorted(exploration_indices)
            least_confident = ranked[: len(explore_positions)]
            remaining = sorted(set(range(slots)) - set(least_confident))
            reordered: list[dict[str, str] | None] = [None] * slots
            for position, source in zip(explore_positions, least_confident):
                reordered[position] = design[source]
            for position, source in zip(exploit_positions, remaining):
                reordered[position] = design[source]
            assert all(item is not None for item in reordered)
            placed = [item for item in reordered if item is not None]

    if exploit_tilt:
        # After the exploration placement, before the format permutation: the
        # tilt changes WHAT the exploit slots hold, the priors only WHERE.
        _tilt_exploit_columns(placed, exploit_positions, exploit_tilt)
    if exploit_format_priors:
        _permute_exploits_toward_format_priors(
            placed, exploit_positions, exploit_format_priors
        )
    return tuple(placed)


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
        " length_bucket, time_block, story_type) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        (
            content_item_id,
            attributes["hook_type"],
            attributes["format"],
            attributes["topic_cluster"],
            attributes["cta_type"],
            attributes["length_bucket"],
            attributes["time_block"],
            attributes["story_type"],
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
    status: str = PLANNED_STATUS,
    week_index: int | None = None,
    bandit: Callable[[Mapping[str, str]], Any] | None = None,
    exploit_format_priors: Sequence[str] | None = None,
    exploit_tilt: Mapping[str, Mapping[str, float]] | None = None,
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
    share = exploration_slots / slots

    if week_index is None:
        week_index = design_week_index(week_start)
    combinations = assign_attribute_combinations(
        vocabulary,
        slots,
        week_index,
        exploration_indices=exploring,
        bandit=bandit,
        # Operator blueprint priors, exploit slots only -- a permutation of
        # the week's own multiset, applied strictly AFTER the quota above was
        # fixed and the exploration placement decided. See the assignment
        # function's docstring for the REQ-012/REQ-021 bound.
        exploit_format_priors=exploit_format_priors,
        # Target shares for the exploit slots only (operator 2026-11-22); None
        # is the untilted balanced week, byte for byte.
        exploit_tilt=exploit_tilt,
    )
    # Day fit and same-day spacing, by swapping whole same-format rows (or,
    # failing that, time_block values) within an exploration class.
    combinations = arrange_time_blocks(
        combinations, slots, week_start, exploring, vocabulary.time_block_hour
    )

    item_ids: list[int] = []
    exploration_ids: list[int] = []
    # Blocks that reached the midday default, collected across the week and
    # logged ONCE rather than per slot. Silence is how `weekday_evening` came
    # to mean one in the afternoon; a line per item would be noise nobody
    # reads, which is the same silence wearing a different hat.
    unanchored: dict[str, int] = {}

    with conn.transaction():
        for index in range(slots):
            block = combinations[index]["time_block"]
            _hour, hour_source = block_local_hour(
                block, vocabulary.time_block_hour
            )
            if hour_source == "default":
                unanchored[block] = unanchored.get(block, 0) + 1
            planned_for = slot_planned_for(
                week_start,
                index,
                slots,
                block,
                vocabulary.time_block_hour,
            )
            is_exploration = index in exploring
            # The lane is a property of THIS item's assigned format, not of the
            # week, the channel or the platform. `lane_for` raises on a format
            # with no declared lane, and that raise is inside the transaction
            # on purpose: a week that plans some items and refuses others would
            # leave a calendar whose gaps look like a smaller week.
            item_kind = vocabulary.lane_for(combinations[index]["format"])
            content_item_id = _insert_content_item(
                conn,
                asset_id=asset_id,
                tactic_id=tactic_id,
                kind=item_kind,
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
        if unanchored:
            log_event(
                conn,
                "strategy.time_block_unanchored",
                asset_id=asset_id,
                channel_id=channel_id,
                week_start=week_start.isoformat(),
                blocks=unanchored,
                fell_back_to_local_hour=DEFAULT_BLOCK_LOCAL_HOUR,
                note=(
                    "These time_block values are not in the strategy's "
                    "time_block_hour map and are not one of the five named "
                    "blocks, so they posted at the midday default. The hour "
                    "the calendar used and the attribute the learning loop "
                    "records therefore disagree for these slots."
                ),
            )
        log_event(
            conn,
            "strategy.calendar_built",
            asset_id=asset_id,
            channel_id=channel_id,
            tactic_id=tactic_id,
            slots=slots,
            exploration_slots=exploration_slots,
            floor=float(floor),
            # The resulting SHARE, recorded next to the floor that produced it.
            # `EXPLORATION_FLOOR_BAND` bounds the floor and nothing bounds this,
            # so at small weekly volumes `ceil` puts it above the band's top --
            # 6 slots at floor 0.20 is 33.3%. Written down per week rather than
            # left to be rediscovered by dividing two numbers in this table,
            # which is exactly how it went unrecorded for a phase.
            share=share,
            share_above_band=share > EXPLORATION_FLOOR_BAND[1],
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
