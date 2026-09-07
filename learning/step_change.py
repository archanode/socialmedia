"""
REQ-024: a platform step-change freezes a channel's strategy updates.

WHAT THIS MODULE IS FOR
------------------------
A channel's numbers can fall for two completely different reasons, and the
learning loop must not confuse them. If OUR CONTENT got worse, the loop should
notice and change the strategy -- that is the whole point of Phase 6. If the
PLATFORM changed underneath us, the same drop is not a fact about our content at
all, and rewriting the strategy in response would teach the system a lesson that
was never true. REQ-024 resolves the ambiguity in the only honest direction
available: when a channel's own 30-day rolling median takes a structural break,
STOP UPDATING THAT CHANNEL'S STRATEGY for a defined window and wait for the
picture to settle.

So this module answers two questions and refuses everything else:

  * `detect_step_changes` -- did any channel's 30-day rolling median depart from
    its own trailing history by more than the operator's sensitivity, and was
    the departure SUSTAINED rather than a single bad day?
  * `active_freeze` -- is this channel frozen right now?

`record_freeze` is the one writer between them.

WHAT THE TESTS PROVE, AND WHAT THEY DO NOT
-------------------------------------------
The mechanism fires on SYNTHETIC breaks. Every series in
`tests/test_step_change.py` was written by the test, day by day, with a break
placed where the test wanted one. **No real platform shift has ever been
observed by this system.** Production holds zero `metrics_timeseries` rows
(re-verified 2026-09-07), so there is no series here that anything measured.

Two consequences that must not be softened by a later reader:

  1. The SENSITIVITY'S VALUE is an operator decision with no evidence behind any
     particular number. `step_change_sensitivity` ships null and
     `get_step_change_sensitivity` refuses. Nothing in this file supplies a
     default, and no test in this repository was allowed to inherit one -- they
     all pass a test-scoped multiplier explicitly, so a passing test is a
     statement about the rule and never about the configuration.
  2. The same is true of the freeze WINDOW. 06-RESEARCH searched the whole tree
     and found that criterion 7's "the defined window" was defined nowhere.
     `step_change_freeze_cycles` ships null and refuses too.

A freeze that silently failed open would be worse than no freeze at all: it
would report a governed system while attributing a platform shift to a content
decision. Both numbers are therefore fail-closed, and the refusal paths have
more tests than the happy path does.

THE DETECTION RULE, STATED IN FULL
------------------------------------
`[ASSUMED]`. REQ-024 names the PROPERTY ("each channel's own 30-day rolling
median is tracked as a time series and step-changes are flagged") and specifies
no method; neither does the brief. What follows is standard robust time-series
practice, not a measured fact about this project's data, and an operator has to
confirm it is the rule they want.

  1. Observations are bucketed by UTC date and each day becomes the MEDIAN of
     that day's values. A day with one outlying post does not become a day.
  2. For every day with a full 30-day lookback, the 30-day rolling median is
     computed. `ROLLING_WINDOW_DAYS` is REQ-024's own number, quoted from the
     requirement rather than chosen here.
  3. The BASELINE period is every day old enough that it is outside the most
     recent window. Its centre and its spread are the MEDIAN and the MEDIAN
     ABSOLUTE DEVIATION of the DAILY values in that period -- median and MAD
     rather than mean and standard deviation, because the statistic whose break
     we are looking for is itself a median, and a mean would be dragged by the
     very break it is supposed to be a reference for.
  4. The departure is `|recent - baseline| / MAD`, in MADs, compared against the
     operator's multiplier. Strictly greater than: a multiplier is a bar to
     clear, and "equal to the bar" is not over it.
  5. DATED, NOT GATED. The break is dated at the EARLIEST recent day from which
     every subsequent day also clears the bar. **This rule used to claim "a
     single day over the line is not a step-change, and this is where that is
     enforced". It is not enforced and it never was** (06-REVIEW WR-06):
     `is_break` is decided from the LATEST day alone, and the backward walk runs
     only `if is_break` and assigns `break_at`. A single excursion therefore
     leaves `break_at` at the latest day and the verdict is still a break.
     What actually damps a one-day spike is step 2 -- the recent level is a
     30-DAY ROLLING MEDIAN, so one day moves it by at most one rank -- and
     `tests/test_step_change.py::test_one_extreme_day_is_not_a_step_change`
     passes because of that, not because of this rule. The mitigation is real;
     the sentence describing where it lived was not, and an operator reading it
     would have relied on a control that does not exist.
     NOT REPAIRED HERE, deliberately: requiring a minimum sustained RUN means
     choosing a run length, and "the whole recent window" is the only
     non-invented candidate -- a rolling median takes ~30 days to travel, so it
     would refuse most real breaks for the first month of their existence. That
     is a detection-behaviour change that needs its own measurement against
     constructed series, not a fix-pass edit. Stated rather than half-done.
  6. DIRECTION DECIDES THE FREEZE, not the detection. Steps 1-5 are direction-
     blind on purpose -- `|recent - baseline|` is what the statistic measures --
     but a break only writes a `strategy_freezes` row when it is freezable:
     a DROP, or a break classified `platform_wide`. See `FREEZE_DIRECTIONS`,
     `FREEZE_PLATFORM_WIDE_REGARDLESS_OF_DIRECTION` and
     `StepChangeVerdict.is_freezable`. A channel-side RISE is detected,
     classified and REPORTED, and freezes nothing.

DIRECTION WAS A LABEL AND IT SHOULD HAVE BEEN A RULE
------------------------------------------------------
The first version set `is_break` from the absolute departure and recorded
`direction` afterwards as a field nothing read, so **a channel that started
performing markedly better was frozen, and the promotion of the strategy that
produced the improvement was refused with `channel_frozen`.** That is the
learning loop stopping itself at the exact moment it exists for.

It was not hypothetical and it was known. `tests/seeded_learning.py` said so
verbatim -- "the detector would call the improvement a platform step-change and
freeze the promotion, which is a REAL interaction" -- and the cycle fixture was
sized under `MINIMUM_SPAN_DAYS` so the stage could never run over it. The
end-to-end proof of the roadmap's criterion 1 therefore held because a component
was structurally unable to fire, and that fact appeared in a fixture comment and
in no SUMMARY. The fixture now spans long enough to be judged (06-REVIEW CR-03).

`config.settings.get_step_change_sensitivity` -- the docstring an operator sets
the number from -- described the multiplier as governing drops the whole time.
The code and its own operator-facing contract disagreed; this is the side of
that disagreement both the requirement and the operator were on.

THE SPREAD IS MEASURED ON DAILY VALUES, AND THE FIRST VERSION WAS WRONG
------------------------------------------------------------------------
The obvious implementation -- and the one this module shipped first -- took the
baseline spread from the ROLLING MEDIANS themselves, on the reasonable-sounding
argument that the recent number is a rolling median so its reference should be
too. **Measured, it produces false positives on pure noise, and the test suite
caught it on the first run.**

The reason is autocorrelation. Consecutive 30-day windows share 29 of their 30
days, so consecutive rolling medians are nearly the same number by construction
and their MAD collapses toward zero -- it measures how much the WINDOW slid, not
how much the CHANNEL varies. On a constructed series at 1000 with +/-6% daily
noise and no break at all, the numbers were:

    MAD of baseline rolling medians   2.99   ->  departure  4.40 MADs   BREAK
    MAD of baseline daily values     31.91   ->  departure  0.34 MADs   no break

At a sensitivity of 3.0 the first version froze a channel whose only event was
ordinary noise -- the precise failure REQ-024's freeze is most dangerous for,
because a freeze that fires on nothing stops the learning loop and looks from
the outside exactly like a system that is working. The same series with a real
60% break reads 22.3 MADs under the daily-value spread, so the discrimination
is not marginal.

So the RECENT level is a 30-day rolling median (REQ-024's tracked statistic,
unchanged) and the REFERENCE it is judged against is the baseline period's
day-to-day variability. "This channel's current level sits N robust daily
deviations away from where it used to sit" is the claim, and it is the claim
the arithmetic actually supports.

A ZERO-MAD BASELINE REFUSES, AND THE FIRST VERSION FIRED
---------------------------------------------------------
If the baseline's MAD is exactly zero -- a series with literally no variation --
then any non-zero departure is infinitely many MADs. The first version let that
number reach the comparison and called it a break, on the argument that it was
arithmetically correct: a perfectly flat history does make any change a
structural one.

**That argument is wrong at the place it matters.** `inf > sensitivity` is true
for EVERY finite multiplier an operator can set, so the operator's number stops
being a bar at all and the channel is frozen at any sensitivity. And the shape
that produces a zero MAD is ordinary, not pathological: a day's value is the
MEDIAN OF THAT DAY'S POSTS, so a low-traffic channel posting once a day on an
integer metric that has not moved -- very plausibly `tiktok.views` sitting at
the same small number, or at 0 -- produces MAD = 0 by arithmetic. Those are
exactly the channels this system starts with, and the blast radius was total:
nothing releases a freeze, expiry is the only exit, and the next monthly cycle
re-reads the same flat baseline and re-freezes. A channel locked out of the
learning loop forever, looking from the outside like a governed system working.

So `_channel_verdict` raises `StepChangeUnmeasurable` when the baseline MAD is
zero. "Every movement is infinitely many MADs" is not a detection -- it is the
absence of a scale to detect against, which is what that exception means
everywhere else in this file. `run_stepcheck` records the channel by id, so
"we did not judge this channel" stays distinguishable from "we judged it and
saw nothing" (06-REVIEW CR-04).

Every OTHER series in this repository's tests carries noise, and one of them
runs the SAME series at two sensitivities to prove the multiplier is
load-bearing rather than decorative.

CROSS-ASSET CLASSIFICATION, AND ITS LIMIT
-------------------------------------------
REQ-024's second clause: "a simultaneous drop across unrelated assets on the
same platform is treated as overwhelmingly platform-side". Contemporaneity here
is not a tunable window -- it is membership of the SAME DETECTION RUN. The check
fires monthly (Brief §B2 Stage 7), so everything one run finds broke inside one
cycle, and inventing a second free parameter to express that would be inventing
a governance number nobody asked for.

Within a run, breaks are grouped by (platform, direction). A group spanning TWO
OR MORE DISTINCT ASSETS classifies `platform_wide`; anything else classifies
`channel`. The asset boundary is the whole rule: two channels of the SAME asset
dropping together is what one brand's bad month looks like, and calling that a
platform shift would excuse exactly the content problem the loop exists to find.

**The live form of this clause is deferred and this is a refusal, not an
omission.** It needs at least two REAL, independent assets on the same platform.
Production has one (`ginrummysuper`; `uat-brand` is a test fixture). Per
06-RESEARCH that is a business decision, not a technical one. The mechanism is
proven here against two CONSTRUCTED assets and may not be quoted as evidence
about live platform behaviour.

WHY THE FREEZE IS A ROW AND NOT AN EVENT
------------------------------------------
`strategy_freezes` (migration 014). D-43/CR-01: the detector never reads its own
bookkeeping. A detector that decided "is this channel frozen" by replaying its
own `events` would report a healthy cycle for the exact failure it exists to
catch. `released_at IS NULL` IS the active predicate -- there is no status
column, because a status and a timestamp can disagree and then something has to
decide which one is true.

`freeze_cycles` is copied onto the row AT DETECTION TIME and `active_freeze`
reads it from there, never from the getter. An operator who shortens the window
next month has shortened it for freezes recorded after that change, not
retroactively re-windowed one already in force.

WHAT THIS MODULE MUST NEVER DO
--------------------------------
Write to `strategies`, `posteriors` or `playbook`. A step-change FREEZES
updates; it is not itself a strategy change, and a detector that adjusted a
belief on its way past would be doing the attribution REQ-024 exists to
prevent. There is no INSERT or UPDATE in this file against any table other than
`strategy_freezes`, and `tests/test_step_change.py` asserts it on table counts
and on the statements actually executed rather than on this paragraph.
"""

from __future__ import annotations

import calendar
import dataclasses
import datetime as dt
import math
import statistics
from typing import Any

from config.settings import (
    FreezeWindowNotSet,
    StepChangeSensitivityNotSet,
    get_step_change_freeze_cycles,
    get_step_change_sensitivity,
)
from db.client import log_event

__all__ = [
    "ActiveFreeze",
    "CLASSIFICATION_CHANNEL",
    "CLASSIFICATION_PLATFORM_WIDE",
    "DIRECTION_DROP",
    "DIRECTION_RISE",
    "FREEZE_DIRECTIONS",
    "FREEZE_PLATFORM_WIDE_REGARDLESS_OF_DIRECTION",
    "FreezeWindowNotSet",
    "MINIMUM_SPAN_DAYS",
    "NotAStepChange",
    "ROLLING_WINDOW_DAYS",
    "StepChangeSensitivityNotSet",
    "StepChangeUnmeasurable",
    "StepChangeVerdict",
    "active_freeze",
    "detect_step_changes",
    "record_freeze",
]


#: REQ-024's own number: "each channel's own 30-DAY rolling median". Quoted from
#: the requirement, not chosen here, which is why it is a module constant and
#: not a governance key -- an operator who changed it would be changing the
#: requirement rather than tuning the system.
ROLLING_WINDOW_DAYS = 30

#: The shortest series this module will judge. Two windows: one to be the
#: baseline period the recent level is compared against, one to be the recent
#: period that might have broken. Anything shorter and the "30-day rolling
#: median" is computed over a window that is partly the warm-up, which is a
#: different statistic wearing the same name.
MINIMUM_SPAN_DAYS = 2 * ROLLING_WINDOW_DAYS

CLASSIFICATION_CHANNEL = "channel"
CLASSIFICATION_PLATFORM_WIDE = "platform_wide"

#: `strategy_freezes.classification`'s vocabulary, restated here so the module
#: and the CHECK constraint can be compared rather than assumed equal.
CLASSIFICATIONS = (CLASSIFICATION_CHANNEL, CLASSIFICATION_PLATFORM_WIDE)

DIRECTION_DROP = "drop"
DIRECTION_RISE = "rise"

#: The directions a CHANNEL-side break may freeze on. `[ASSUMED]`, 06-REVIEW CR-03.
#:
#: THE DEFECT THIS CLOSES. `is_break` is computed from the ABSOLUTE departure and
#: `direction` was recorded afterwards as a label nothing read. So a channel that
#: started performing markedly BETTER was frozen, and the promotion of the very
#: strategy that produced the improvement was refused with `channel_frozen` --
#: the learning loop stopping itself at the exact moment it exists for. The
#: interaction was known: `tests/seeded_learning.py` said so verbatim, and the
#: cycle fixture was sized under `MINIMUM_SPAN_DAYS` so the detector could never
#: see it.
#:
#: WHY DROPS. REQ-024 is written about drops in both of its clauses ("a
#: simultaneous DROP across unrelated assets"), and the operator-facing contract
#: agrees -- `config.settings.get_step_change_sensitivity` is the docstring an
#: operator sets the number from. Code and documentation disagreed; this is the
#: side of that disagreement the requirement and the operator are both on.
#:
#: A RISE IS STILL DETECTED, still classified, and still reported in
#: `run_stepcheck`'s `output["breaks"]`. It is worth an operator's attention. It
#: does not write a `strategy_freezes` row.
FREEZE_DIRECTIONS = (DIRECTION_DROP,)

#: Whether a PLATFORM-WIDE break freezes regardless of direction. `[ASSUMED]`.
#:
#: This one goes BEYOND REQ-024's literal text and the reason is its own
#: rationale, so it is a constant an operator can flip rather than a rule buried
#: in a condition. REQ-024's purpose is stated as "rather than attributing a
#: platform shift to a content decision", and a platform-wide RISE is that
#: misattribution pointed the other way: the platform hands every asset more
#: reach, and the loop credits our content for it. That is not symmetric
#: hand-waving -- the reward signal is a percentile rank against the channel's
#: own trailing window, so a lift that arrives PART-WAY THROUGH the window moves
#: recent posts' ranks against older comparators and can promote a challenger on
#: the platform's gift. `[M]`-into-fact, arriving through a step-change nobody
#: froze.
#:
#: The channel-side case is deliberately NOT covered by this: `_classify` says a
#: single asset moving alone is a CONTENT result, and freezing a content result
#: that went UP is exactly CR-03's defect.
#:
#: LIVE REACH TODAY: NONE. `platform_wide` needs two or more DISTINCT assets in
#: one detection run and production has one, so this constant cannot change any
#: outcome until the roster grows. Flagged for operator review rather than
#: presented as settled.
FREEZE_PLATFORM_WIDE_REGARDLESS_OF_DIRECTION = True


class StepChangeUnmeasurable(Exception):
    """
    Not enough series to say anything. Refuses rather than judging a fragment.

    `strategy/correlation.py`'s `AssociationUnmeasurable` precedent. A detector
    that answered on 20 days of data would be answering about the warm-up period
    of its own rolling window, and the answer would look exactly like a real
    one.

    CARRIES THE CHANNEL IT IS ABOUT, and that is not decoration. `detect_step_changes`
    judges a whole platform's channels in ONE call because REQ-024's cross-asset
    clause is computed across whatever a single run was handed, so one refusal
    aborts the batch. A caller that cannot tell WHICH channel refused has only
    two moves -- give up on the platform, or ask channel by channel and destroy
    the clause. With the id on the exception it has a third: drop that channel,
    record it by name, and re-ask for the rest. `channel_id` is `None` only for a
    refusal that is not about one channel.
    """

    def __init__(self, message: str, *, channel_id: int | None = None) -> None:
        super().__init__(message)
        self.channel_id = channel_id


class NotAStepChange(Exception):
    """`record_freeze` was handed a verdict that is not a break."""


@dataclasses.dataclass(frozen=True)
class StepChangeVerdict:
    """
    One channel's answer, with everything it was computed from attached.

    Frozen, and deliberately WITHOUT `__bool__` or `__len__` -- the prohibition
    `PosteriorRecord`, `PlaybookEntry` and `EvidenceVerdict` all carry. `if
    verdict:` is truthy for every dataclass, so a caller who wrote it would have
    built a detector that fires on every channel it looked at. Read `is_break`.

    `classification` is `None` until the run has seen every channel: whether a
    break is platform-wide is a fact about the OTHER channels, not about this
    one, so it cannot be filled in while this verdict is being computed.
    """

    channel_id: int
    asset_id: int
    platform: str
    metric_name: str
    is_break: bool
    #: `'drop'` or `'rise'`. Meaningful whether or not `is_break` -- it says
    #: which way the recent median sits relative to the baseline.
    direction: str
    recent_median: float
    baseline_median: float
    #: Median absolute deviation of the baseline period's DAILY values. Not of
    #: its rolling medians -- see the module docstring for the measurement that
    #: settled that.
    baseline_mad: float
    #: `|recent - baseline| / mad`. `inf` when the baseline had zero spread.
    departure_mads: float
    #: The multiplier this verdict was judged against. On the record, because a
    #: verdict read six months later must say what bar it cleared.
    sensitivity: float
    #: The first day of the SUSTAINED departure. `None` when `is_break` is False.
    break_at: dt.date | None
    observed_days: int
    classification: str | None = None

    @property
    def is_freezable(self) -> bool:
        """
        Does this break write a `strategy_freezes` row? 06-REVIEW CR-03.

        `is_break` says the departure cleared the bar, in either direction --
        that is what the arithmetic measures and renaming it would be a lie
        about the statistic. THIS says whether REQ-024's freeze applies, which
        is a policy question the module answers in two named constants
        (`FREEZE_DIRECTIONS`, `FREEZE_PLATFORM_WIDE_REGARDLESS_OF_DIRECTION`)
        rather than in a condition somebody has to go and find.

        A property rather than a field, so it cannot be set to disagree with the
        three values it is derived from -- the same reason `strategy_freezes`
        has no status column beside `released_at`.

        `False` for an UNCLASSIFIED verdict whose direction is not freezable:
        whether a break is platform-wide is a fact about the OTHER channels in
        the run, so a verdict `_classify` has not seen yet cannot claim the
        platform-wide exemption. `record_freeze` refuses an unclassified verdict
        outright, so this is belt and braces rather than the only guard.
        """
        if not self.is_break:
            return False
        if self.direction in FREEZE_DIRECTIONS:
            return True
        return (
            FREEZE_PLATFORM_WIDE_REGARDLESS_OF_DIRECTION
            and self.classification == CLASSIFICATION_PLATFORM_WIDE
        )


@dataclasses.dataclass(frozen=True)
class ActiveFreeze:
    """One unexpired `strategy_freezes` row, with its expiry already computed."""

    id: int
    channel_id: int
    platform: str
    detected_at: dt.datetime
    freeze_cycles: int
    classification: str
    expires_at: dt.datetime


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _median_absolute_deviation(values: list[float], centre: float) -> float:
    """Robust spread. The MAD, not a standard deviation -- see the docstring."""
    return statistics.median([abs(value - centre) for value in values])


def _daily_medians(rows: list[tuple[Any, Any]]) -> dict[dt.date, float]:
    """
    Collapse raw observations to one value per UTC day: that day's median.

    A day is a day. Two posts on Tuesday do not make Tuesday count twice, and a
    single freak post does not make Tuesday a step-change.
    """
    buckets: dict[dt.date, list[float]] = {}
    for collected_at, value in rows:
        stamp = collected_at
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=dt.timezone.utc)
        day = stamp.astimezone(dt.timezone.utc).date()
        buckets.setdefault(day, []).append(float(value))
    return {day: statistics.median(values) for day, values in buckets.items()}


def _rolling_medians(daily: dict[dt.date, float]) -> dict[dt.date, float]:
    """
    The 30-day rolling median, for every day that HAS a full 30-day lookback.

    Days inside the warm-up are absent rather than computed over a short window.
    A "30-day median" taken over four days is a different statistic wearing the
    same name, and a break detected against one of those would be a break
    against the shape of the warm-up.
    """
    days = sorted(daily)
    if not days:
        return {}
    earliest = days[0]
    out: dict[dt.date, float] = {}
    for day in days:
        window_start = day - dt.timedelta(days=ROLLING_WINDOW_DAYS - 1)
        if earliest > window_start:
            continue
        window = [daily[d] for d in days if window_start <= d <= day]
        out[day] = statistics.median(window)
    return out


def _departure(value: float, centre: float, spread: float) -> float:
    """
    How many MADs `value` sits from `centre`.

    The zero-spread case is still `inf` HERE, and that is the arithmetic being
    honest: a gap divided by no spread is unbounded. What changed (06-REVIEW
    CR-04) is that `_channel_verdict` no longer lets that number reach a
    comparison. `inf > sensitivity` is true for EVERY finite multiplier an
    operator can set, so a flat baseline made the multiplier decorative and
    froze the channel at any sensitivity -- and the production shape that
    reaches it is ordinary rather than exotic: a low-traffic channel posting
    once a day on an integer metric that has not moved has `MAD = 0` by
    arithmetic. The refusal lives at the verdict, where there is a channel id to
    name and a `StepChangeUnmeasurable` path already built for a degenerate
    reference distribution.
    """
    gap = abs(value - centre)
    if spread > 0:
        return gap / spread
    return math.inf if gap > 0 else 0.0


def _channel_verdict(
    conn: Any,
    *,
    channel_id: int,
    asset_id: int,
    platform: str,
    metric_name: str,
    sensitivity: float,
    now: dt.datetime,
) -> StepChangeVerdict:
    """One channel's rolling-median history, judged. Raises if too short."""
    rows = conn.execute(
        "SELECT m.collected_at, m.value "
        "  FROM metrics_timeseries m "
        "  JOIN publications p ON p.id = m.publication_id "
        " WHERE p.channel_id = %s AND m.metric_name = %s "
        "   AND m.collected_at <= %s "
        " ORDER BY m.collected_at",
        (channel_id, metric_name, now),
    ).fetchall()

    daily = _daily_medians(list(rows))
    days = sorted(daily)
    span = 0 if not days else (days[-1] - days[0]).days + 1
    if span < MINIMUM_SPAN_DAYS:
        raise StepChangeUnmeasurable(
            f"channel {channel_id} has {len(days)} day(s) of {metric_name!r} "
            f"spanning {span} day(s); a {ROLLING_WINDOW_DAYS}-day rolling "
            f"median needs at least {MINIMUM_SPAN_DAYS} days of span before it "
            f"has a baseline distribution to break AWAY from. Refusing rather "
            f"than detecting on a fragment: an answer computed over the warm-up "
            f"period of the window looks exactly like a real one.",
            channel_id=channel_id,
        )

    medians = _rolling_medians(daily)
    median_days = sorted(medians)
    latest = median_days[-1]
    recent_median = medians[latest]

    boundary = latest - dt.timedelta(days=ROLLING_WINDOW_DAYS)
    # DAILY values, not the rolling medians. Overlapping windows share 29 of
    # their 30 days, so a MAD taken over the medians measures how far the window
    # slid rather than how much the channel varies, and it collapses toward zero
    # -- which turned ordinary noise into a 4.40-MAD "break" the first time this
    # ran. The module docstring carries the measured numbers.
    baseline_values = [daily[d] for d in days if d <= boundary]
    if not baseline_values:
        raise StepChangeUnmeasurable(
            f"channel {channel_id} has no observation older than "
            f"{ROLLING_WINDOW_DAYS} days, so every day it has is inside the "
            f"most recent window. There is nothing for the recent median to be "
            f"compared against that is not partly itself.",
            channel_id=channel_id,
        )
    baseline_median = statistics.median(baseline_values)
    baseline_mad = _median_absolute_deviation(baseline_values, baseline_median)

    # A DEGENERATE REFERENCE DISTRIBUTION REFUSES. It does not fire.
    #
    # 06-REVIEW CR-04. The module docstring used to name this case and dismiss
    # it as "arithmetically correct and a weak test bed", which conceded a
    # reachable production branch was untested and then left it reachable.
    # `_departure` returns `inf` for any non-zero movement off a zero-spread
    # baseline, `inf > sensitivity` holds for every finite multiplier, so the
    # operator's number stops discriminating entirely and the channel is frozen
    # at ANY sensitivity. The shape that produces it is a small channel: the
    # daily value is the MEDIAN OF A DAY'S POSTS, so one post a day on an
    # integer metric that has not moved gives MAD = 0 directly -- exactly the
    # channels this system starts with.
    #
    # "Every movement is infinitely many MADs" is not a detection; it is the
    # absence of a scale to detect against, which is what
    # `StepChangeUnmeasurable` already means everywhere else in this file. And
    # the fail-open direction is not available either: refusing means the
    # channel is NOT frozen, which is the same state as a channel nothing has
    # judged, and `run_stepcheck` records it by id.
    if baseline_mad <= 0.0:
        raise StepChangeUnmeasurable(
            f"channel {channel_id}'s baseline daily values of {metric_name!r} "
            f"have zero spread (median {baseline_median}, over "
            f"{len(baseline_values)} day(s)). A MAD of 0 makes every movement "
            f"infinitely many MADs, so the sensitivity multiplier stops "
            f"discriminating and this series cannot tell a break from noise. "
            f"Refusing rather than freezing: a flat history is a reference "
            f"distribution that does not exist, not evidence that everything "
            f"is a structural break.",
            channel_id=channel_id,
        )

    departure_mads = _departure(recent_median, baseline_median, baseline_mad)
    is_break = departure_mads > sensitivity
    direction = DIRECTION_DROP if recent_median < baseline_median else DIRECTION_RISE

    break_at: dt.date | None = None
    if is_break:
        # THIS LOOP DATES THE BREAK. IT DOES NOT GATE IT, and the comment here
        # used to say it enforced the word SUSTAINED (06-REVIEW WR-06). It does
        # not: `is_break` was already decided above, from the LATEST day alone,
        # and this runs only `if is_break`. Walk BACKWARDS from the latest day
        # for as long as every day also clears the bar; the first day that does
        # not ends the run. A single day over the line leaves `break_at` at the
        # latest day -- honest about the DATE, and the verdict is still a break.
        # What actually stops one spike freezing a channel is that the recent
        # level is a 30-day rolling median. See rule 5 in the module docstring
        # for why a real sustained-run gate is a measured change rather than an
        # edit.
        recent_days = [d for d in median_days if d > boundary]
        break_at = latest
        for day in reversed(recent_days):
            if _departure(medians[day], baseline_median, baseline_mad) > sensitivity:
                break_at = day
            else:
                break

    return StepChangeVerdict(
        channel_id=channel_id,
        asset_id=asset_id,
        platform=platform,
        metric_name=metric_name,
        is_break=is_break,
        direction=direction,
        recent_median=recent_median,
        baseline_median=baseline_median,
        baseline_mad=baseline_mad,
        departure_mads=departure_mads,
        sensitivity=sensitivity,
        break_at=break_at,
        observed_days=len(days),
    )


def _classify(
    verdicts: list[StepChangeVerdict],
) -> tuple[StepChangeVerdict, ...]:
    """
    REQ-024's cross-asset clause: two or more DISTINCT ASSETS makes it platform-side.

    The asset boundary is the entire rule. Two channels of one asset falling
    together is what one brand's bad month looks like, and classifying that
    `platform_wide` would excuse the content problem the learning loop exists to
    find. Grouped by (platform, direction) because a drop on one channel and a
    rise on another are not one event, however simultaneous.
    """
    assets_by_group: dict[tuple[str, str], set[int]] = {}
    for verdict in verdicts:
        if not verdict.is_break:
            continue
        key = (verdict.platform, verdict.direction)
        assets_by_group.setdefault(key, set()).add(verdict.asset_id)

    out: list[StepChangeVerdict] = []
    for verdict in verdicts:
        if not verdict.is_break:
            out.append(verdict)
            continue
        assets = assets_by_group[(verdict.platform, verdict.direction)]
        out.append(
            dataclasses.replace(
                verdict,
                classification=(
                    CLASSIFICATION_PLATFORM_WIDE
                    if len(assets) > 1
                    else CLASSIFICATION_CHANNEL
                ),
            )
        )
    return tuple(out)


def detect_step_changes(
    conn: Any,
    *,
    metric_name: str,
    channel_ids: list[int] | tuple[int, ...] | None = None,
    sensitivity: float | None = None,
    now: dt.datetime | None = None,
) -> tuple[StepChangeVerdict, ...]:
    """
    Judge every requested channel's rolling median, then classify across assets.

    `sensitivity` is the operator's multiplier. Supplied explicitly by every
    test in this project -- a test that inherited the production value would be
    proving the configuration rather than the rule, the convention Phase 5 set
    for `exploration_floor` and 06-02 kept for `evidence_verdict`'s precision.

    When it is NOT supplied it comes from `config.settings.
    get_step_change_sensitivity`, which RAISES today: `step_change_sensitivity`
    is null, so the production path refuses. That is the correct behaviour and
    not a gap to be papered over -- an unset sensitivity is not a sensitivity of
    zero, which would call every dip a platform step-change.

    Raises `StepChangeUnmeasurable` for any REQUESTED channel whose series is
    too short, rather than silently omitting it. Omission is the fail-open
    direction: a caller would see a clean run and could not tell it from a run
    that looked at nothing.
    """
    if sensitivity is None:
        sensitivity = get_step_change_sensitivity()
    sensitivity = float(sensitivity)
    if not math.isfinite(sensitivity) or sensitivity <= 0.0:
        raise StepChangeSensitivityNotSet(
            f"sensitivity must be a positive finite multiplier; got "
            f"{sensitivity!r}. A non-positive multiplier fires on every "
            f"observation, which is a freeze with no detection in front of it."
        )
    now = now or _utcnow()

    if channel_ids is None:
        rows = conn.execute(
            "SELECT id, asset_id, platform FROM channels ORDER BY id"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT id, asset_id, platform FROM channels "
            " WHERE id = ANY(%s) ORDER BY id",
            (list(channel_ids),),
        ).fetchall()

    verdicts = [
        _channel_verdict(
            conn,
            channel_id=int(channel_id),
            asset_id=int(asset_id),
            platform=str(platform),
            metric_name=metric_name,
            sensitivity=sensitivity,
            now=now,
        )
        for channel_id, asset_id, platform in rows
    ]
    return _classify(verdicts)


def _add_months(stamp: dt.datetime, months: int) -> dt.datetime:
    """
    Calendar-month arithmetic, clamping the day to the target month's length.

    Cycles, never days. `get_step_change_freeze_cycles`'s docstring names the
    reason: the check fires monthly and `strategy_freezes.freeze_cycles` stores
    the same unit, so a days-here/cycles-there mismatch cannot arise. That
    silent almost-equivalence already cost this project once (D-45).
    """
    zero_based = stamp.month - 1 + months
    year = stamp.year + zero_based // 12
    month = zero_based % 12 + 1
    day = min(stamp.day, calendar.monthrange(year, month)[1])
    return stamp.replace(year=year, month=month, day=day)


def record_freeze(
    conn: Any,
    *,
    verdict: StepChangeVerdict,
    freeze_cycles: int | None = None,
    now: dt.datetime | None = None,
) -> int:
    """
    Write ONE `strategy_freezes` row for a detected break. The only writer.

    `freeze_cycles` is copied ONTO THE ROW rather than looked up later, and that
    is the whole reason the column exists: an operator who shortens the window
    next month has shortened it for freezes recorded afterwards, not
    retroactively re-windowed one already in force. `active_freeze` reads the
    row and never the getter.

    Refuses a non-break by type. A freeze recorded for a channel that did not
    break is a freeze nobody can audit back to an observation.
    """
    if not verdict.is_break:
        raise NotAStepChange(
            f"channel {verdict.channel_id}'s recent median sits "
            f"{verdict.departure_mads:.3f} MADs from its baseline, against a "
            f"sensitivity of {verdict.sensitivity}. That is not a step-change, "
            f"and freezing a channel's learning for it would stop the loop on "
            f"the strength of nothing."
        )
    if verdict.classification not in CLASSIFICATIONS:
        raise NotAStepChange(
            f"verdict for channel {verdict.channel_id} carries classification "
            f"{verdict.classification!r}, which is not one of "
            f"{CLASSIFICATIONS}. A verdict is classified across the whole "
            f"detection run; one that was never classified has not been "
            f"compared against the other channels yet."
        )
    if not verdict.is_freezable:
        # 06-REVIEW CR-03. Enforced HERE and not only at the stage, because
        # `record_freeze` is documented as the one writer of `strategy_freezes`
        # and a rule that lives in the caller is a rule the next caller does not
        # get. The stage skips these before it arrives; this is what stops a
        # second caller from freezing a channel for improving.
        raise NotAStepChange(
            f"channel {verdict.channel_id}'s recent median sits "
            f"{verdict.departure_mads:.3f} MADs {verdict.direction} from its "
            f"baseline and the break is classified "
            f"{verdict.classification!r}. REQ-024 freezes a channel so a "
            f"PLATFORM shift is not attributed to a content decision; a "
            f"channel-side {DIRECTION_RISE} is a content result, and freezing "
            f"it would refuse the promotion of the strategy that produced the "
            f"improvement -- the learning loop stopping itself at the moment it "
            f"exists for. Freezable directions are {list(FREEZE_DIRECTIONS)}."
        )

    if freeze_cycles is None:
        freeze_cycles = get_step_change_freeze_cycles()
    freeze_cycles = int(freeze_cycles)
    if freeze_cycles < 1:
        raise FreezeWindowNotSet(
            f"freeze_cycles is {freeze_cycles!r}. A freeze shorter than one "
            f"cycle freezes nothing, i.e. no freeze at all."
        )
    now = now or _utcnow()

    freeze_id = conn.execute(
        "INSERT INTO strategy_freezes "
        "(channel_id, platform, detected_at, freeze_cycles, classification) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (
            verdict.channel_id,
            verdict.platform,
            now,
            freeze_cycles,
            verdict.classification,
        ),
    ).fetchone()[0]

    log_event(
        conn,
        "strategy.freeze_recorded",
        freeze_id=int(freeze_id),
        channel_id=verdict.channel_id,
        asset_id=verdict.asset_id,
        platform=verdict.platform,
        classification=verdict.classification,
        metric_name=verdict.metric_name,
        freeze_cycles=freeze_cycles,
        # The ONSET of the break, which is not the same thing as `detected_at`
        # and has no column of its own. The row records when we noticed; the
        # event records when it started.
        break_at=None if verdict.break_at is None else verdict.break_at.isoformat(),
        departure_mads=verdict.departure_mads,
        sensitivity=verdict.sensitivity,
    )
    return int(freeze_id)


def active_freeze(
    conn: Any,
    *,
    channel_id: int,
    now: dt.datetime | None = None,
) -> ActiveFreeze | None:
    """
    Is this channel frozen right now? `None` when it is not.

    `released_at IS NULL` IS the predicate. Migration 014 declined to add a
    status column for exactly this reason: a status and a timestamp can
    disagree, and then something has to decide which one is true.

    Two conditions, both required. The row must be unreleased AND its window
    must not have run out -- an unreleased row whose cycles have elapsed is a
    historical record, not a live freeze. When several qualify, the one that
    expires LAST wins: a second break during a freeze extends it, and taking the
    earliest expiry would let the newer observation shorten the older one's
    window.
    """
    now = now or _utcnow()
    rows = conn.execute(
        "SELECT id, channel_id, platform, detected_at, freeze_cycles, "
        "       classification "
        "  FROM strategy_freezes "
        " WHERE channel_id = %s AND released_at IS NULL "
        " ORDER BY id",
        (channel_id,),
    ).fetchall()

    live: list[ActiveFreeze] = []
    for row in rows:
        detected_at = row[3]
        if detected_at.tzinfo is None:
            detected_at = detected_at.replace(tzinfo=dt.timezone.utc)
        cycles = int(row[4])
        expires_at = _add_months(detected_at, cycles)
        if now < expires_at:
            live.append(
                ActiveFreeze(
                    id=int(row[0]),
                    channel_id=int(row[1]),
                    platform=str(row[2]),
                    detected_at=detected_at,
                    freeze_cycles=cycles,
                    classification=str(row[5]),
                    expires_at=expires_at,
                )
            )
    if not live:
        return None
    return max(live, key=lambda freeze: freeze.expires_at)
