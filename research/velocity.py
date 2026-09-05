"""
Criterion 5's trend-velocity formula, and the refusal that keeps it honest.

The formula (ROADMAP criterion 5, Brief §A2)
--------------------------------------------
Trend velocity is the trailing-48-hour figure measured against the trailing
30-day figure, with the 30-day figure normalised to a 48-hour-equivalent
baseline -- i.e. divided by 15, because thirty days contain fifteen 48-hour
windows:

    velocity_ratio = trailing_48h / (trailing_30d / 15)

A ratio of 1.0 means the last two days ran at exactly the thirty-day average.
2.0 means twice the average. That normalisation is the whole reason the number
is comparable across hashtags with wildly different absolute volumes.

The divisor is 15 BECAUSE the baseline is 30 days, not independently of it
-----------------------------------------------------------------------------
Generalised: `velocity_ratio = trailing_48h / (baseline_sum / baseline_windows)`
where `baseline_windows` is how many 48-hour windows the baseline figure
actually spans. For criterion 5's own case that is 30/2 = 15, which is the
default. It is a PARAMETER and not a constant because the baseline is not
always 30 days: `fetch_trending_hashtags` accepts `period_days in (7, 30, 90)`
and `snapshot_trends` passes the choice straight through to the series wrapper.

Holding the divisor at 15 while the series length varied was a real defect
(04 review CR-02), and the property that pins it is worth stating because it is
the one a reader can check without arithmetic: a FLAT series must return exactly
1.0 in every window. It is neither rising nor decaying, and a formula that
reports a flat 90-day curve as `saturated` (0.333) and a flat 7-day curve as
`rising` (4.29) -- both measured before the fix -- is not measuring the series,
it is measuring the request.

The window is part of the claim, and it is NOT in the row
----------------------------------------------------------
`trend_signals` stores `velocity_ratio` and `stage` with no column naming the
baseline window (see `db/migrations/002_full_schema.sql`). A 7-day-baseline
ratio and a 30-day-baseline ratio are therefore indistinguishable once written,
even though they answer different questions. `research/trends.py` handles this
by TRIMMING to `BASELINE_WINDOW_DAYS` before calling in, so every row it writes
means the same thing; `research/creative_center.py` passes `period_days`
through, so a non-default call there writes a row whose baseline nobody can
reconstruct. Fixing the arithmetic does not fix that, and it is deliberately not
fixed here -- it needs a schema column, which is a migration and a decision
about existing rows. The production stage uses the default 30.

Why the ratio is scale-invariant, and why that matters here
-----------------------------------------------------------
The two arguments must be measured in the SAME unit over the SAME series, but
that unit does not have to be a count. Expanding the formula for a daily
series makes it obvious:

    sum(last 2 days) / (sum(all 30 days) / 15)  ==  mean(last 2 days) / mean(all 30 days)

Any constant multiplier applied to the whole series cancels. That is what lets
this module consume TikTok Creative Center's `popularityCurve` -- a daily
series normalised so the window maximum is 100 -- and still produce a
meaningful velocity, even though the individual LEVELS in that series are not
counts of anything and must never be stored as if they were. See
`research/creative_center.py`'s "Two quantities, and only one of them is a
count" section for the storage rule that follows from this.

Why `VelocityUnmeasurable` exists
---------------------------------
This is `CreditBalanceUnavailable`'s shape applied to a statistic. "The
trailing 48 hours ran at 2.4x baseline" and "we could not measure the trailing
48 hours" are different facts, and only one of them is a trend signal.
Collapsing them -- returning 0.0, or 1.0, or `None` that a caller compares with
`or 0` -- fabricates a stage from a window nobody measured, and a fabricated
stage is indistinguishable downstream from a real one. So the unmeasurable case
raises, the caller skips the identifier, and the skip is written to the event
log where it can be counted. A refusal nobody can see is the same as no refusal.
"""

from __future__ import annotations

from collections.abc import Sequence

__all__ = [
    "BASELINE_WINDOW_DAYS",
    "RISING_RATIO_MIN",
    "SATURATED_RATIO_MAX",
    "TRAILING_WINDOW_DAYS",
    "VelocityUnmeasurable",
    "compute_velocity",
    "stage_for",
    "velocity_from_daily_series",
]

#: The short window criterion 5 names. Two days.
TRAILING_WINDOW_DAYS = 2

#: The long window criterion 5 names. Thirty days.
BASELINE_WINDOW_DAYS = 30

#: How many trailing windows fit in the DEFAULT baseline. 30 / 2 = 15. Derived
#: rather than typed as a literal so the two constants above cannot drift away
#: from the divisor that depends on them.
#:
#: It is the default only. `compute_velocity` takes `baseline_windows` as a
#: parameter and `velocity_from_daily_series` derives it from the series it was
#: actually handed, because a caller may legitimately supply a 7- or 90-day
#: window (`fetch_trending_hashtags` validates `period_days in (7, 30, 90)` and
#: `snapshot_trends` passes it straight through). Hardcoding 15 for those made
#: the ratio wrong by a factor of `30/n` -- see the 04 review's CR-02 and the
#: flat-series test that now pins it.
BASELINE_WINDOWS = BASELINE_WINDOW_DAYS / TRAILING_WINDOW_DAYS

# --- Staging cutoffs --------------------------------------------------------
#
# PROVISIONAL ENGINEERING CONSTANTS, and the distinction from a governance
# threshold is deliberate. REQ-008 puts numbers in config/invariants.yaml when
# they gate a decision an agent could otherwise make for itself -- a spend cap,
# an evidence floor, a minimum-n denominator. These two are not that. They are
# an ANALYTICAL DEFINITION of three words ("rising", "peak", "saturated") over
# a continuous ratio, and nothing in this phase reads a stage as a trigger for
# anything: the stage is written to `trend_signals`, rendered in a digest a
# human reads, and consumed by no automated decision. If a later phase makes a
# stage gate a strategy change, these move into invariants.yaml at that point
# and become the operator's -- but promoting them now would put a number the
# operator has no basis to tune into the file that refuses when unset.
#
# The values themselves are a first cut, not a measured finding. They are wide
# enough that day-to-day noise in a normalised popularity index does not flip a
# stage, and they should be revisited once real staged rows have accumulated.

#: At or above this, the trailing window is running clearly ahead of baseline.
RISING_RATIO_MIN = 1.20

#: At or below this, the trailing window is running clearly behind baseline --
#: the trend is decaying, which is what "saturated" means here: everyone who
#: was going to use it already has.
SATURATED_RATIO_MAX = 0.85


class VelocityUnmeasurable(Exception):
    """
    A velocity could not be measured from the data actually available.

    Carries `reason` (a stable machine-readable slug) and `identifier` so the
    caller can log a refusal that is countable, not just readable. The reason
    slugs are part of this module's contract -- `research.velocity_refused`
    events are queried by them.
    """

    def __init__(self, reason: str, message: str, identifier: str | None = None) -> None:
        super().__init__(message)
        self.reason = reason
        self.identifier = identifier


def compute_velocity(
    trailing_48h: float | int | None,
    trailing_30d: float | int | None,
    *,
    baseline_windows: float = BASELINE_WINDOWS,
) -> float:
    """
    Criterion 5, verbatim: trailing 48h against a 48h-equivalent 30d baseline.

    `baseline_windows` is how many trailing windows the baseline figure spans.
    It defaults to `BASELINE_WINDOWS` (15, criterion 5's own 30-day case) and it
    is keyword-only so no positional caller can supply it by accident. It exists
    because the baseline argument is not always a 30-day figure: a caller
    handing over a 7- or 90-day sum must say so, or the returned ratio is scaled
    by `30/n` and reads as a stage it is not.

    Both arguments must be measured over the SAME series in the SAME unit --
    two counts, or two sums of the same index. The function cannot check that
    and does not try; callers are responsible for not mixing a count with an
    index, which is why `research/creative_center.py` derives both from one
    source and stores only the one that is genuinely a count.

    Raises `VelocityUnmeasurable` rather than returning a number when either
    window is absent, negative, or when the baseline is zero. A zero baseline
    is the case worth being explicit about: the arithmetic would be a
    ZeroDivisionError, and the "obvious" repairs are all worse than refusing.
    Returning `inf` claims infinite growth from no evidence; returning 0.0
    claims the opposite; special-casing "0 baseline and 0 trailing means 1.0"
    invents a steady state out of an empty series. There is no number here, so
    there is no number returned.
    """
    if trailing_48h is None or trailing_30d is None:
        raise VelocityUnmeasurable(
            "window_missing",
            "velocity needs both a trailing-48h and a trailing-30d figure; "
            f"got 48h={trailing_48h!r}, 30d={trailing_30d!r}. A missing window "
            "is not a zero window.",
        )
    if trailing_48h < 0 or trailing_30d < 0:
        raise VelocityUnmeasurable(
            "window_negative",
            f"negative window figures are not measurements: 48h={trailing_48h!r}, "
            f"30d={trailing_30d!r}",
        )
    if baseline_windows <= 0:
        raise VelocityUnmeasurable(
            "baseline_windows_invalid",
            f"a baseline spanning {baseline_windows!r} trailing windows is not a "
            "baseline. The divisor must come from a series that was actually "
            "measured.",
        )
    baseline = trailing_30d / baseline_windows
    if baseline == 0:
        raise VelocityUnmeasurable(
            "baseline_zero",
            "the trailing-30d baseline is zero, so there is no rate to compare "
            "the trailing 48h against. Refusing rather than dividing -- inf, "
            "0.0 and 1.0 are all claims this data does not support.",
        )
    return float(trailing_48h) / float(baseline)


def velocity_from_daily_series(
    values: Sequence[float],
    *,
    identifier: str | None = None,
    expected_days: int = BASELINE_WINDOW_DAYS,
) -> float:
    """
    Velocity from a daily series ordered oldest-first, e.g. a popularity curve.

    The trailing window is the last `TRAILING_WINDOW_DAYS` points; the baseline
    is the whole series. Because the ratio is scale-invariant (see the module
    docstring) the series may be an index rather than a count -- but it must
    genuinely COVER the baseline window, which is what `expected_days` checks.

    Refusing a short series is not pedantry, and it fires on real data: TikTok
    returns curves shorter than the requested window for hashtags that did not
    exist for the whole period (measured 2026-09-04 -- a 90-day request came
    back with a 62-point curve). Dividing the last two days by the mean of a
    62-day-labelled-90-day window would silently compare against a baseline
    that is not the baseline the number claims to use, and the resulting stage
    would be wrong in the direction that matters most: brand-new hashtags, the
    exact population a trend detector exists to surface, would all look calm.
    """
    n = len(values)
    if n < TRAILING_WINDOW_DAYS:
        raise VelocityUnmeasurable(
            "series_too_short",
            f"a {TRAILING_WINDOW_DAYS}-day trailing window needs at least "
            f"{TRAILING_WINDOW_DAYS} daily points; got {n}",
            identifier=identifier,
        )
    if n < expected_days:
        raise VelocityUnmeasurable(
            "baseline_window_incomplete",
            f"the series covers {n} days but the baseline this velocity claims "
            f"is {expected_days} days. A shorter series is a different baseline, "
            f"not a noisier one.",
            identifier=identifier,
        )
    trailing = sum(values[-TRAILING_WINDOW_DAYS:])
    baseline = sum(values)
    # Derived from the series ACTUALLY SUPPLIED, not from `BASELINE_WINDOW_DAYS`
    # and not from `expected_days`. `baseline` above is the sum of the whole
    # series, so the only divisor that makes this `mean(trailing) / mean(series)`
    # is the number of trailing windows the whole series spans. `expected_days`
    # would be wrong whenever a surface returns MORE points than were asked for,
    # and a hardcoded 15 was wrong for every window except 30 -- a flat 90-day
    # series returned 0.333 and staged `saturated`, a flat 7-day series returned
    # 4.29 and staged `rising` (04 review CR-02). A flat series is neither.
    baseline_windows = len(values) / TRAILING_WINDOW_DAYS
    try:
        return compute_velocity(trailing, baseline, baseline_windows=baseline_windows)
    except VelocityUnmeasurable as exc:
        # Re-raise carrying the identifier the pure formula never saw, so the
        # refusal event names which hashtag was skipped rather than just why.
        raise VelocityUnmeasurable(exc.reason, str(exc), identifier=identifier) from None


def stage_for(velocity_ratio: float, history: Sequence[float] | None = None) -> str:
    """
    Map a velocity ratio to `rising` | `peak` | `saturated`.

    Those three strings are the `trend_signals.stage` CHECK constraint's whole
    domain, so there is no fourth outcome and no null -- a caller that cannot
    stage an identifier must not reach this function at all, it must let
    `VelocityUnmeasurable` propagate and write no row.

        ratio >= RISING_RATIO_MIN      -> rising
        ratio <= SATURATED_RATIO_MAX   -> saturated
        otherwise                      -> peak, with one exception below

    `history` is the same oldest-first daily series the ratio came from, and it
    is optional but load-bearing when supplied. It resolves the one genuinely
    ambiguous case: a ratio near 1.0 means "the last two days matched the
    window average", which describes BOTH a hashtag sitting at its plateau and
    a hashtag that spiked early and has been sagging back toward the mean ever
    since. Those are opposite signals for anyone deciding whether to use it.
    When the series maximum is STRICTLY HIGHER than anything in the trailing
    window, the peak has already happened, and a mid-band ratio stages
    `saturated` rather than `peak`.

    That comparison is deliberately "is the trailing window's own maximum below
    the series maximum", not "is the argmax outside the trailing window". The
    two differ on ties, and ties are not an edge case here: a perfectly flat
    series has thirty equal maxima, `max()` returns the FIRST, and an
    argmax-based test would therefore call a hashtag sitting exactly at its
    plateau `saturated` -- which is the one thing this branch exists to
    distinguish it from.
    """
    if velocity_ratio >= RISING_RATIO_MIN:
        return "rising"
    if velocity_ratio <= SATURATED_RATIO_MAX:
        return "saturated"
    if history:
        trailing_peak = max(history[-TRAILING_WINDOW_DAYS:])
        if trailing_peak < max(history):
            return "saturated"
    return "peak"
