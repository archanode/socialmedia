"""
REQ-024: an injected step-change freezes the right channel, and only that one.

EVERY SERIES IN THIS FILE IS CONSTRUCTED
------------------------------------------
Read this before quoting any number below in an argument about what the system
knows. Production holds **zero** `metrics_timeseries` rows (re-verified
2026-09-07), so there is no observed series anywhere in this project. Every
value here was written by `constructed_series` a few lines down, day by day,
with a break placed exactly where the test wanted one. The roadmap's own
criterion 7 asks for precisely this -- "an INJECTED platform step-change" -- so
a synthetic series is the right instrument, but it proves the MECHANISM and
nothing whatsoever about how any platform has ever behaved.

The two governance numbers are supplied EXPLICITLY by every test here
(`TEST_SENSITIVITY`, `TEST_FREEZE_CYCLES`, both named for their scope). Neither
is a recommendation. `step_change_sensitivity` and `step_change_freeze_cycles`
both ship null and both refuse, and two tests below assert exactly that on the
production path -- a test that inherited a configured value would be proving the
configuration rather than the rule.

WHY THE BASELINES CARRY NOISE
-------------------------------
A perfectly flat baseline has a median absolute deviation of zero, and
`_departure` then reports `inf` for any change at all -- correct arithmetic, and
a test bed in which the sensitivity multiplier cannot discriminate between a 1%
wobble and a 60% collapse. So every constructed baseline here wobbles, and
`test_the_same_series_breaks_at_one_sensitivity_and_not_at_another` runs ONE
series at two multipliers derived from its own measured departure. That is the
test that proves the multiplier is load-bearing rather than decorative.
"""

from __future__ import annotations

import datetime as dt
import random
from typing import Any

import pytest

from config import settings

from config.settings import FreezeWindowNotSet, StepChangeSensitivityNotSet
from learning.step_change import (
    CLASSIFICATION_CHANNEL,
    CLASSIFICATION_PLATFORM_WIDE,
    MINIMUM_SPAN_DAYS,
    NotAStepChange,
    ROLLING_WINDOW_DAYS,
    StepChangeUnmeasurable,
    active_freeze,
    detect_step_changes,
    record_freeze,
)

#: The `now` every series is measured back from. Pinned so a window boundary
#: asserted here is the same boundary on every machine and in every month.
SERIES_NOW = dt.datetime(2026, 9, 7, 12, 0, 0, tzinfo=dt.timezone.utc)

#: How long each constructed series runs. Three rolling windows: one to warm the
#: median up, one to be a baseline distribution, one to be the recent period.
SERIES_DAYS = 3 * ROLLING_WINDOW_DAYS

#: The day the injected break starts, counted from the series' first day. Inside
#: the final window, so the rolling median has to travel before it crosses --
#: which is the whole point of dating the break at/after N rather than at N.
BREAK_DAY = 60

#: TEST-SCOPED. Not a recommendation, not a default, and deliberately not the
#: value of anything in `config/invariants.yaml` -- that key is null and refuses.
TEST_SENSITIVITY = 3.0

#: TEST-SCOPED, same caveat. `step_change_freeze_cycles` is null on disk.
TEST_FREEZE_CYCLES = 2

#: The metric the constructed series is about. Platform-prefixed verbatim per
#: D-44 -- metric names are the platform's words, never normalised here.
METRIC = "tiktok.video_views"


class StatementRecorder:
    """
    A connection that remembers every SQL string it was handed.

    The 06-03 lesson applied one requirement over: a COUNT cannot see a ROUTE.
    "Detection wrote nothing to `posteriors`" is provable by counting rows, but
    "detection never even looked" is a statement about the statements, and only
    a recorder can make it. Delegates everything else, so the code under test is
    talking to the real database and not to a fake that agrees with it.
    """

    def __init__(self, conn: Any) -> None:
        self._conn = conn
        self.statements: list[str] = []

    def execute(self, sql: str, params: Any = None):
        self.statements.append(sql)
        if params is None:
            return self._conn.execute(sql)
        return self._conn.execute(sql, params)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    def mentioning(self, *needles: str) -> list[str]:
        lowered = [statement.lower() for statement in self.statements]
        return [
            statement
            for statement, low in zip(self.statements, lowered)
            if any(needle in low for needle in needles)
        ]


# ---------------------------------------------------------------------------
# Construction helpers. Nothing below reads a measured number.
# ---------------------------------------------------------------------------


def constructed_series(
    *,
    level: float,
    break_day: int | None = None,
    broken_level: float | None = None,
    days: int = SERIES_DAYS,
    seed: int = 11,
    wobble: float = 0.06,
) -> list[float]:
    """
    A daily series with deterministic multiplicative noise and an optional step.

    CONSTRUCTED. The noise is `random.Random(seed)` so the same series comes out
    on every machine, and it is multiplicative so the broken half is noisy in
    proportion to its own level rather than carrying the baseline's absolute
    spread down with it -- a break that also flattened the variance would be two
    changes at once, and the detector would have an easier job than reality
    offers.
    """
    rng = random.Random(seed)
    out: list[float] = []
    for day in range(days):
        base = level
        if break_day is not None and day >= break_day:
            assert broken_level is not None
            base = broken_level
        out.append(base * (1.0 + rng.uniform(-wobble, wobble)))
    return out


def construct_channel(
    conn: Any, *, asset_slug: str, platform: str, handle: str
) -> tuple[int, int]:
    """One constructed (asset, channel) pair. Returns (asset_id, channel_id)."""
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) "
        "ON CONFLICT (slug) DO UPDATE SET name = EXCLUDED.name RETURNING id",
        (asset_slug, f"Constructed {asset_slug}", "active"),
    ).fetchone()[0]
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (asset_id, platform, handle, "active"),
    ).fetchone()[0]
    return int(asset_id), int(channel_id)


def write_series(
    conn: Any,
    *,
    asset_id: int,
    channel_id: int,
    values: list[float],
    metric_name: str = METRIC,
    now: dt.datetime = SERIES_NOW,
) -> int:
    """
    Write one publication and one metrics row per day of `values`.

    The last value lands on `now`'s day and earlier values walk backwards, so a
    test that says "the break is at day 60" is talking about a day the detector
    will actually see.
    """
    content_item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, %s, %s) RETURNING id",
        (asset_id, "video", "published"),
    ).fetchone()[0]
    first_day = now - dt.timedelta(days=len(values) - 1)
    publication_id = conn.execute(
        "INSERT INTO publications (content_item_id, channel_id, "
        "idempotency_key, platform_post_id, ai_disclosed, status, published_at) "
        "VALUES (%s, %s, %s, %s, true, 'published', %s) RETURNING id",
        (
            content_item_id,
            channel_id,
            f"constructed-series:{content_item_id}:{channel_id}",
            f"post-{content_item_id}",
            first_day,
        ),
    ).fetchone()[0]
    conn.cursor().executemany(
        "INSERT INTO metrics_timeseries "
        "(publication_id, metric_name, value, collected_at) "
        "VALUES (%s, %s, %s, %s)",
        [
            (
                publication_id,
                metric_name,
                value,
                first_day + dt.timedelta(days=offset),
            )
            for offset, value in enumerate(values)
        ],
    )
    return int(publication_id)


def series_start(now: dt.datetime = SERIES_NOW, days: int = SERIES_DAYS) -> dt.date:
    return (now - dt.timedelta(days=days - 1)).date()


def stable_seed(slug: str) -> int:
    """
    A deterministic seed from a slug. NOT `hash()`.

    Python randomises string hashing per process unless `PYTHONHASHSEED` is
    pinned, so `hash(slug)` would give a different constructed series on every
    run -- and a test whose input changes between runs is a test that can pass
    today and fail tomorrow for no reason anybody can find.
    """
    return sum(ord(character) for character in slug)


def broken_channel(conn: Any, *, slug: str, platform: str = "tiktok") -> tuple[int, int]:
    asset_id, channel_id = construct_channel(
        conn, asset_slug=slug, platform=platform, handle=f"@{slug}"
    )
    write_series(
        conn,
        asset_id=asset_id,
        channel_id=channel_id,
        values=constructed_series(
            level=1000.0, break_day=BREAK_DAY, broken_level=400.0, seed=stable_seed(slug)
        ),
    )
    return asset_id, channel_id


def unbroken_channel(
    conn: Any, *, slug: str, platform: str = "tiktok"
) -> tuple[int, int]:
    asset_id, channel_id = construct_channel(
        conn, asset_slug=slug, platform=platform, handle=f"@{slug}"
    )
    write_series(
        conn,
        asset_id=asset_id,
        channel_id=channel_id,
        values=constructed_series(level=1000.0, seed=stable_seed(slug)),
    )
    return asset_id, channel_id


def verdict_for(verdicts, channel_id: int):
    for verdict in verdicts:
        if verdict.channel_id == channel_id:
            return verdict
    raise AssertionError(f"no verdict for channel {channel_id} in {verdicts}")


# ---------------------------------------------------------------------------
# 1. Detection: per channel, from that channel's own median history
# ---------------------------------------------------------------------------


def test_an_injected_step_change_is_detected_and_an_unbroken_series_is_not(
    clean_b5_tables,
):
    """
    Criterion 7's first half. Two channels, one platform, one broken series.

    The unbroken channel is not decoration: a detector that fired on everything
    it looked at would satisfy the first assertion and destroy the requirement,
    and this is the assertion that says the detection is PER CHANNEL, computed
    from that channel's own median history rather than from the run's mood.
    """
    conn = clean_b5_tables
    _, broken_id = broken_channel(conn, slug="constructed-break")
    _, calm_id = unbroken_channel(conn, slug="constructed-calm")

    verdicts = detect_step_changes(
        conn, metric_name=METRIC, sensitivity=TEST_SENSITIVITY, now=SERIES_NOW
    )
    broken = verdict_for(verdicts, broken_id)
    calm = verdict_for(verdicts, calm_id)

    assert broken.is_break is True
    assert broken.direction == "drop"
    assert broken.recent_median < broken.baseline_median
    assert broken.departure_mads > TEST_SENSITIVITY

    assert calm.is_break is False
    assert calm.break_at is None
    assert calm.departure_mads <= TEST_SENSITIVITY


def test_the_break_is_dated_at_or_after_the_day_it_was_injected(clean_b5_tables):
    """
    A 30-day rolling median does not move on the day the level does.

    The break is injected at day 60 and the median cannot cross until enough of
    its window is on the far side of it. So `break_at` is at or after day 60 and
    strictly before the end of the series -- 'at/after N', which is what a
    rolling statistic can honestly claim, rather than the exact day, which it
    cannot.
    """
    conn = clean_b5_tables
    _, broken_id = broken_channel(conn, slug="constructed-dated")

    verdicts = detect_step_changes(
        conn, metric_name=METRIC, sensitivity=TEST_SENSITIVITY, now=SERIES_NOW
    )
    broken = verdict_for(verdicts, broken_id)

    injected = series_start() + dt.timedelta(days=BREAK_DAY)
    assert broken.break_at is not None
    assert broken.break_at >= injected, (
        f"break_at {broken.break_at} predates the injected step at {injected}; "
        f"a rolling median cannot detect a break before it happened"
    )
    assert broken.break_at <= SERIES_NOW.date()


def test_the_day_before_the_break_date_is_not_itself_a_break(clean_b5_tables):
    """
    SUSTAINED, asserted through the production function rather than re-derived.

    `break_at` claims to be the EARLIEST day from which the departure holds. The
    check is to re-run detection with `now` set to the day before, using the
    same code path, and require that it does NOT report a break. Re-implementing
    the walk here would assert the test's arithmetic against itself -- 06-03's
    survivor is what that mistake costs.
    """
    conn = clean_b5_tables
    _, broken_id = broken_channel(conn, slug="constructed-sustained")

    verdicts = detect_step_changes(
        conn, metric_name=METRIC, sensitivity=TEST_SENSITIVITY, now=SERIES_NOW
    )
    broken = verdict_for(verdicts, broken_id)
    assert broken.break_at is not None

    earlier = dt.datetime.combine(
        broken.break_at - dt.timedelta(days=1),
        dt.time(23, 59, 59),
        tzinfo=dt.timezone.utc,
    )
    before = verdict_for(
        detect_step_changes(
            conn,
            metric_name=METRIC,
            channel_ids=[broken_id],
            sensitivity=TEST_SENSITIVITY,
            now=earlier,
        ),
        broken_id,
    )
    assert before.is_break is False, (
        f"the day before break_at ({broken.break_at}) already reads as a break "
        f"at {before.departure_mads:.3f} MADs, so break_at is not the earliest "
        f"day of the sustained departure"
    )


def test_one_extreme_day_is_not_a_step_change(clean_b5_tables):
    """
    A single bad day is noise. The median is chosen precisely so it survives one.

    This is the property that makes REQ-024's freeze safe to have at all: a
    detector that froze a channel's learning every time one post underperformed
    would stop the loop permanently, and the freeze would be indistinguishable
    from the system being switched off.
    """
    conn = clean_b5_tables
    asset_id, channel_id = construct_channel(
        conn, asset_slug="constructed-spike", platform="tiktok", handle="@spike"
    )
    values = constructed_series(level=1000.0, seed=5)
    values[-1] = 1.0
    write_series(conn, asset_id=asset_id, channel_id=channel_id, values=values)

    verdict = verdict_for(
        detect_step_changes(
            conn, metric_name=METRIC, sensitivity=TEST_SENSITIVITY, now=SERIES_NOW
        ),
        channel_id,
    )
    assert verdict.is_break is False


def test_the_same_series_breaks_at_one_sensitivity_and_not_at_another(
    clean_b5_tables,
):
    """
    The multiplier DECIDES. One series, two bars, two answers.

    Both bars come from the series' OWN measured departure, so this cannot be
    satisfied by a detector that ignores the sensitivity and happens to agree
    with a hardcoded pair of numbers. If the multiplier were dead code, both
    runs would return the same verdict.
    """
    conn = clean_b5_tables
    _, channel_id = broken_channel(conn, slug="constructed-two-bars")

    measured = verdict_for(
        detect_step_changes(
            conn, metric_name=METRIC, sensitivity=TEST_SENSITIVITY, now=SERIES_NOW
        ),
        channel_id,
    ).departure_mads
    assert measured > 0

    lenient = verdict_for(
        detect_step_changes(
            conn, metric_name=METRIC, sensitivity=measured / 2.0, now=SERIES_NOW
        ),
        channel_id,
    )
    strict = verdict_for(
        detect_step_changes(
            conn, metric_name=METRIC, sensitivity=measured * 2.0, now=SERIES_NOW
        ),
        channel_id,
    )
    assert lenient.is_break is True
    assert strict.is_break is False


# ---------------------------------------------------------------------------
# 2. Classification: the asset boundary is the whole rule
# ---------------------------------------------------------------------------


def test_a_correlated_drop_across_two_assets_classifies_platform_wide(
    clean_b5_tables,
):
    """
    REQ-024's cross-asset clause, at the MECHANISM level.

    Two CONSTRUCTED assets, one platform, both dropping in the same detection
    run. Production has exactly one real asset, so the live form of this clause
    is deferred and is a business decision (a second brand), not a technical
    one -- 06-RESEARCH's own conclusion, recorded in the SUMMARY as a refusal
    rather than an omission.
    """
    conn = clean_b5_tables
    asset_a, channel_a = broken_channel(conn, slug="constructed-asset-a")
    asset_b, channel_b = broken_channel(conn, slug="constructed-asset-b")
    assert asset_a != asset_b

    verdicts = detect_step_changes(
        conn, metric_name=METRIC, sensitivity=TEST_SENSITIVITY, now=SERIES_NOW
    )
    assert verdict_for(verdicts, channel_a).classification == (
        CLASSIFICATION_PLATFORM_WIDE
    )
    assert verdict_for(verdicts, channel_b).classification == (
        CLASSIFICATION_PLATFORM_WIDE
    )


def test_two_channels_of_ONE_asset_dropping_together_stays_channel_side(
    clean_b5_tables,
):
    """
    The asset boundary, asserted where deleting it would be invisible.

    Two channels dropping at once looks identical to a platform shift until you
    ask whose channels they are. One brand's bad month is a CONTENT result, and
    classifying it `platform_wide` would freeze the learning loop for exactly
    the failure the loop exists to find. Mutation (f) -- classify any two-channel
    drop as platform-wide -- turns this red and nothing else.
    """
    conn = clean_b5_tables
    asset_id, channel_id = construct_channel(
        conn, asset_slug="constructed-one-asset", platform="tiktok", handle="@one"
    )
    second_channel = int(
        conn.execute(
            "INSERT INTO channels (asset_id, platform, handle, status) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (asset_id, "tiktok", "@one_second", "active"),
        ).fetchone()[0]
    )
    for target, seed in ((channel_id, 3), (second_channel, 4)):
        write_series(
            conn,
            asset_id=asset_id,
            channel_id=target,
            values=constructed_series(
                level=1000.0, break_day=BREAK_DAY, broken_level=400.0, seed=seed
            ),
        )

    verdicts = detect_step_changes(
        conn, metric_name=METRIC, sensitivity=TEST_SENSITIVITY, now=SERIES_NOW
    )
    for target in (channel_id, second_channel):
        verdict = verdict_for(verdicts, target)
        assert verdict.is_break is True
        assert verdict.classification == CLASSIFICATION_CHANNEL, (
            f"channel {target} was classified {verdict.classification!r}; both "
            f"broken channels belong to asset {asset_id}, so this is one "
            f"brand's bad month, not a platform shift"
        )


def test_a_drop_and_a_rise_are_not_one_event(clean_b5_tables):
    """
    Grouped by (platform, DIRECTION). Simultaneity alone is not correlation.

    One asset falling while another rises is the opposite of a platform-wide
    shift -- if anything it is evidence that the platform did nothing.
    """
    conn = clean_b5_tables
    _, falling = broken_channel(conn, slug="constructed-falling")
    rising_asset, rising = construct_channel(
        conn, asset_slug="constructed-rising", platform="tiktok", handle="@rising"
    )
    write_series(
        conn,
        asset_id=rising_asset,
        channel_id=rising,
        values=constructed_series(
            level=400.0, break_day=BREAK_DAY, broken_level=1000.0, seed=7
        ),
    )

    verdicts = detect_step_changes(
        conn, metric_name=METRIC, sensitivity=TEST_SENSITIVITY, now=SERIES_NOW
    )
    assert verdict_for(verdicts, falling).direction == "drop"
    assert verdict_for(verdicts, rising).direction == "rise"
    assert verdict_for(verdicts, falling).classification == CLASSIFICATION_CHANNEL
    assert verdict_for(verdicts, rising).classification == CLASSIFICATION_CHANNEL


def rising_channel(
    conn: Any, *, slug: str, platform: str = "tiktok"
) -> tuple[int, int]:
    """A channel whose level STEPS UP -- the same break, pointed the other way."""
    asset_id, channel_id = construct_channel(
        conn, asset_slug=slug, platform=platform, handle=f"@{slug}"
    )
    write_series(
        conn,
        asset_id=asset_id,
        channel_id=channel_id,
        values=constructed_series(
            level=400.0,
            break_day=BREAK_DAY,
            broken_level=1000.0,
            seed=stable_seed(slug),
        ),
    )
    return asset_id, channel_id


def test_a_channel_side_rise_is_detected_classified_and_not_freezable(
    clean_b5_tables,
):
    """
    06-REVIEW CR-03. The loop must not freeze itself on its own successes.

    `is_break` stays direction-blind, because `|recent - baseline|` is what the
    statistic measures and pretending otherwise would be a lie about the
    arithmetic. What changed is that `direction` stopped being a label nothing
    read: a channel-side RISE is detected, classified and reported, and
    `is_freezable` is False, so no `strategy_freezes` row is written and the
    promotion of the strategy that produced the improvement is not refused with
    `channel_frozen`.

    THE PAIRED DROP IS ASSERTED IN THE SAME TEST. Without it this would pass
    against a detector that had simply stopped finding breaks, which is a much
    worse defect wearing this fix's face.
    """
    conn = clean_b5_tables
    _, rising = rising_channel(conn, slug="constructed-rise-only")
    _, falling = broken_channel(conn, slug="constructed-drop-only")

    verdicts = detect_step_changes(
        conn, metric_name=METRIC, sensitivity=TEST_SENSITIVITY, now=SERIES_NOW
    )
    rise = verdict_for(verdicts, rising)
    drop = verdict_for(verdicts, falling)

    assert rise.is_break is True, "the rise must still be DETECTED"
    assert rise.direction == "rise"
    assert rise.classification == CLASSIFICATION_CHANNEL
    assert rise.is_freezable is False

    assert drop.is_break is True
    assert drop.direction == "drop"
    assert drop.is_freezable is True


def test_record_freeze_refuses_a_channel_side_rise_by_type(clean_b5_tables):
    """
    The rule lives in the ONE WRITER, not only in the stage that calls it.

    `run_stepcheck` skips a non-freezable break before it gets here, so this
    refusal is unreachable through the production path today -- which is exactly
    why it matters. A second caller that reproduced the stage's loop and forgot
    the direction check would otherwise freeze a channel for improving, and
    nothing would say so. Same reason `record_freeze` already refuses a
    non-break and an unclassified verdict.
    """
    conn = clean_b5_tables
    _, rising = rising_channel(conn, slug="constructed-rise-refused")
    verdict = verdict_for(
        detect_step_changes(
            conn, metric_name=METRIC, sensitivity=TEST_SENSITIVITY, now=SERIES_NOW
        ),
        rising,
    )
    assert verdict.is_break is True

    with pytest.raises(NotAStepChange) as caught:
        record_freeze(
            conn, verdict=verdict, freeze_cycles=TEST_FREEZE_CYCLES, now=SERIES_NOW
        )
    assert "rise" in str(caught.value)
    assert (
        conn.execute("SELECT count(*) FROM strategy_freezes").fetchone()[0] == 0
    )


def test_a_platform_wide_rise_across_two_assets_is_still_freezable(
    clean_b5_tables,
):
    """
    REQ-024's second clause, applied by its own rationale rather than its noun.

    The requirement's text says "a simultaneous DROP across unrelated assets",
    and its stated PURPOSE is "rather than attributing a platform shift to a
    content decision". A platform-wide RISE is that misattribution pointed the
    other way: the platform hands every asset more reach and the loop credits
    our content for it. It is not symmetric hand-waving -- the reward signal is
    a percentile rank against the channel's own trailing window, so a lift
    arriving PART-WAY THROUGH the window moves recent posts' ranks against older
    comparators and can promote a challenger on the platform's gift.

    `[ASSUMED]`, flagged for operator review, and reachable ONLY with two or
    more distinct assets -- production has one, so this changes no live outcome
    today. `FREEZE_PLATFORM_WIDE_REGARDLESS_OF_DIRECTION` is the one line that
    reverses it.
    """
    conn = clean_b5_tables
    _, first = rising_channel(conn, slug="constructed-rise-asset-a")
    _, second = rising_channel(conn, slug="constructed-rise-asset-b")

    verdicts = detect_step_changes(
        conn, metric_name=METRIC, sensitivity=TEST_SENSITIVITY, now=SERIES_NOW
    )
    for channel_id in (first, second):
        verdict = verdict_for(verdicts, channel_id)
        assert verdict.direction == "rise"
        assert verdict.classification == CLASSIFICATION_PLATFORM_WIDE
        assert verdict.is_freezable is True

    # And the writer accepts it, so the constant is load-bearing rather than a
    # property nothing consults.
    assert (
        record_freeze(
            conn,
            verdict=verdict_for(verdicts, first),
            freeze_cycles=TEST_FREEZE_CYCLES,
            now=SERIES_NOW,
        )
        > 0
    )


# ---------------------------------------------------------------------------
# 3. The freeze: written once, read from the row, expiring on calendar months
# ---------------------------------------------------------------------------


def test_record_freeze_stores_the_window_that_was_in_force_at_detection(
    clean_b5_tables, monkeypatch,
):
    """
    A later operator change must not retroactively re-window an existing freeze.

    The row carries `freeze_cycles`, and `active_freeze` reads it from there.
    This test proves that by moving the INVARIANT after the row is written and
    asserting the freeze's expiry does not move with it -- the getter is
    monkeypatched to a value ten times larger, and a freeze that consulted it at
    read time would still be active long after this one has expired.
    """
    conn = clean_b5_tables
    _, channel_id = broken_channel(conn, slug="constructed-window")
    verdict = verdict_for(
        detect_step_changes(
            conn, metric_name=METRIC, sensitivity=TEST_SENSITIVITY, now=SERIES_NOW
        ),
        channel_id,
    )
    freeze_id = record_freeze(
        conn, verdict=verdict, freeze_cycles=TEST_FREEZE_CYCLES, now=SERIES_NOW
    )

    stored = conn.execute(
        "SELECT freeze_cycles, classification, released_at FROM strategy_freezes "
        " WHERE id = %s",
        (freeze_id,),
    ).fetchone()
    assert stored[0] == TEST_FREEZE_CYCLES
    assert stored[1] == CLASSIFICATION_CHANNEL
    assert stored[2] is None, "a fresh freeze is unreleased; NULL is the predicate"

    # Patched on the MODULE UNDER TEST, not on config.settings: step_change
    # imports the getter by name, so patching the settings module would patch a
    # binding nothing reads and the assertion below would pass vacuously.
    import learning.step_change as step_change_module

    monkeypatch.setattr(
        step_change_module,
        "get_step_change_freeze_cycles",
        lambda: TEST_FREEZE_CYCLES * 10,
    )
    just_after = SERIES_NOW + dt.timedelta(days=31 * TEST_FREEZE_CYCLES + 2)
    assert active_freeze(conn, channel_id=channel_id, now=just_after) is None


def test_the_freeze_is_unexpired_inside_its_window_and_expired_after(
    clean_b5_tables,
):
    """
    Expiry is CALENDAR MONTHS, matching the monthly cadence the check runs on.

    Cycles, never days (RESEARCH A7, D-45's unit lesson). Two cycles from 7
    September is 7 November, so 6 November is frozen and 8 November is not --
    asserted on both sides of the boundary, because a window that never expires
    and a window that expires immediately both pass a one-sided test.
    """
    conn = clean_b5_tables
    _, channel_id = broken_channel(conn, slug="constructed-expiry")
    verdict = verdict_for(
        detect_step_changes(
            conn, metric_name=METRIC, sensitivity=TEST_SENSITIVITY, now=SERIES_NOW
        ),
        channel_id,
    )
    record_freeze(
        conn, verdict=verdict, freeze_cycles=TEST_FREEZE_CYCLES, now=SERIES_NOW
    )

    live = active_freeze(conn, channel_id=channel_id, now=SERIES_NOW)
    assert live is not None
    assert live.freeze_cycles == TEST_FREEZE_CYCLES
    assert live.expires_at == dt.datetime(
        2026, 11, 7, 12, 0, 0, tzinfo=dt.timezone.utc
    )

    day_before = dt.datetime(2026, 11, 6, 12, 0, 0, tzinfo=dt.timezone.utc)
    day_after = dt.datetime(2026, 11, 8, 12, 0, 0, tzinfo=dt.timezone.utc)
    assert active_freeze(conn, channel_id=channel_id, now=day_before) is not None
    assert active_freeze(conn, channel_id=channel_id, now=day_after) is None


def test_a_released_freeze_no_longer_blocks(clean_b5_tables):
    """
    `released_at IS NULL` is the ACTIVE predicate, in that direction.

    Mutation (e) -- treat a null `released_at` as released -- inverts this and
    turns the unexpired assertion above red while leaving this one green, which
    is why both halves are asserted and neither alone would do.
    """
    conn = clean_b5_tables
    _, channel_id = broken_channel(conn, slug="constructed-released")
    verdict = verdict_for(
        detect_step_changes(
            conn, metric_name=METRIC, sensitivity=TEST_SENSITIVITY, now=SERIES_NOW
        ),
        channel_id,
    )
    freeze_id = record_freeze(
        conn, verdict=verdict, freeze_cycles=TEST_FREEZE_CYCLES, now=SERIES_NOW
    )
    assert active_freeze(conn, channel_id=channel_id, now=SERIES_NOW) is not None

    conn.execute(
        "UPDATE strategy_freezes SET released_at = %s WHERE id = %s",
        (SERIES_NOW, freeze_id),
    )
    assert active_freeze(conn, channel_id=channel_id, now=SERIES_NOW) is None


def test_a_freeze_on_one_channel_does_not_freeze_its_sibling(clean_b5_tables):
    """Per channel. A freeze is a fact about one channel's series, not a mood."""
    conn = clean_b5_tables
    _, broken_id = broken_channel(conn, slug="constructed-sib-broken")
    _, calm_id = unbroken_channel(conn, slug="constructed-sib-calm")
    verdicts = detect_step_changes(
        conn, metric_name=METRIC, sensitivity=TEST_SENSITIVITY, now=SERIES_NOW
    )
    record_freeze(
        conn,
        verdict=verdict_for(verdicts, broken_id),
        freeze_cycles=TEST_FREEZE_CYCLES,
        now=SERIES_NOW,
    )
    assert active_freeze(conn, channel_id=broken_id, now=SERIES_NOW) is not None
    assert active_freeze(conn, channel_id=calm_id, now=SERIES_NOW) is None


def test_record_freeze_refuses_a_verdict_that_is_not_a_break(clean_b5_tables):
    """A freeze nobody can audit back to an observation is a freeze on nothing."""
    conn = clean_b5_tables
    _, calm_id = unbroken_channel(conn, slug="constructed-nobreak")
    verdict = verdict_for(
        detect_step_changes(
            conn, metric_name=METRIC, sensitivity=TEST_SENSITIVITY, now=SERIES_NOW
        ),
        calm_id,
    )
    with pytest.raises(NotAStepChange):
        record_freeze(
            conn, verdict=verdict, freeze_cycles=TEST_FREEZE_CYCLES, now=SERIES_NOW
        )
    assert (
        conn.execute("SELECT count(*) FROM strategy_freezes").fetchone()[0] == 0
    )


# ---------------------------------------------------------------------------
# 4. Fail-closed: both governed numbers refuse today
# ---------------------------------------------------------------------------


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


def test_detection_refuses_while_the_sensitivity_is_unset(
    clean_b5_tables, monkeypatch
):
    """
    The PRODUCTION path with no sensitivity configured.

    Called with no explicit multiplier, which is what a production caller would
    do. An unset sensitivity is not a sensitivity of zero -- that would call
    every dip a platform step-change and freeze the channel for it.

    The null is injected; the operator set `step_change_sensitivity` to 4.0 on
    2026-09-19.
    """
    conn = clean_b5_tables
    broken_channel(conn, slug="constructed-failclosed-sens")
    _unset(monkeypatch, "step_change_sensitivity")
    with pytest.raises(StepChangeSensitivityNotSet):
        detect_step_changes(conn, metric_name=METRIC, now=SERIES_NOW)


def test_freezing_refuses_while_the_window_is_unset(clean_b5_tables, monkeypatch):
    """
    The PRODUCTION path with no freeze window configured.

    06-RESEARCH searched the whole tree and found criterion 7's "the defined
    window" defined nowhere, and nothing here invents one. The operator defined
    it on 2026-09-19 (4 cycles), so the unset state is injected -- the refusal
    is a property of `record_freeze`, not of an empty key.
    """
    conn = clean_b5_tables
    _, channel_id = broken_channel(conn, slug="constructed-failclosed-window")
    verdict = verdict_for(
        detect_step_changes(
            conn, metric_name=METRIC, sensitivity=TEST_SENSITIVITY, now=SERIES_NOW
        ),
        channel_id,
    )
    _unset(monkeypatch, "step_change_freeze_cycles")
    with pytest.raises(FreezeWindowNotSet):
        record_freeze(conn, verdict=verdict, now=SERIES_NOW)
    assert (
        conn.execute("SELECT count(*) FROM strategy_freezes").fetchone()[0] == 0
    )


@pytest.mark.parametrize("bad", [0.0, -1.0, float("nan"), float("inf")])
def test_an_explicit_sensitivity_is_still_range_checked(clean_b5_tables, bad):
    """
    Supplying the number explicitly does not exempt it from being a number.

    `tests/test_correlation_audit.py`'s precedent: a value that arrives by the
    test-scoped route still has to be one a multiplier can be.
    """
    conn = clean_b5_tables
    broken_channel(conn, slug="constructed-range")
    with pytest.raises(StepChangeSensitivityNotSet):
        detect_step_changes(
            conn, metric_name=METRIC, sensitivity=bad, now=SERIES_NOW
        )


def test_a_series_too_short_refuses_rather_than_detecting_on_a_fragment(
    clean_b5_tables,
):
    """
    `AssociationUnmeasurable`'s shape, one requirement over.

    A 30-day rolling median computed over 20 days is a different statistic
    wearing the same name, and a break detected against it would look exactly
    like a real one. Refusing is the only direction that keeps the two
    distinguishable.
    """
    conn = clean_b5_tables
    asset_id, channel_id = construct_channel(
        conn, asset_slug="constructed-short", platform="tiktok", handle="@short"
    )
    write_series(
        conn,
        asset_id=asset_id,
        channel_id=channel_id,
        values=constructed_series(level=1000.0, days=MINIMUM_SPAN_DAYS - 1, seed=2),
    )
    with pytest.raises(StepChangeUnmeasurable) as caught:
        detect_step_changes(
            conn,
            metric_name=METRIC,
            channel_ids=[channel_id],
            sensitivity=TEST_SENSITIVITY,
            now=SERIES_NOW,
        )
    assert str(channel_id) in str(caught.value)
    assert caught.value.channel_id == channel_id


def flat_baseline_channel(
    conn: Any,
    *,
    slug: str,
    recent_level: float | None,
    platform: str = "tiktok",
    metric_name: str = METRIC,
) -> tuple[int, int]:
    """
    A channel whose BASELINE daily values are all the same number. MAD = 0.

    `wobble=0.0`, so every baseline day is exactly `level` and the median
    absolute deviation of the baseline period is exactly zero. This is the ONE
    construction the module docstring used to say no test in this repository
    builds -- which was true, and was the reason a reachable production branch
    went untested for a whole phase.

    NOT AN EXOTIC SHAPE. A day's value is the MEDIAN OF THAT DAY'S POSTS, so a
    low-traffic channel posting once a day on an integer metric that has not
    moved produces this directly. `recent_level=None` leaves the series flat all
    the way through.
    """
    asset_id, channel_id = construct_channel(
        conn, asset_slug=slug, platform=platform, handle=f"@{slug}"
    )
    write_series(
        conn,
        asset_id=asset_id,
        channel_id=channel_id,
        metric_name=metric_name,
        values=constructed_series(
            level=1000.0,
            break_day=None if recent_level is None else BREAK_DAY,
            broken_level=recent_level,
            wobble=0.0,
        ),
    )
    return asset_id, channel_id


@pytest.mark.parametrize("sensitivity", [TEST_SENSITIVITY, 1e9])
def test_a_zero_mad_baseline_refuses_instead_of_breaking_at_every_sensitivity(
    clean_b5_tables, sensitivity
):
    """
    06-REVIEW CR-04. `inf > sensitivity` is true for every multiplier there is.

    A channel whose baseline daily values are constant has `MAD = 0`, and
    `_departure` then reports `inf` for any non-zero movement. Under the old
    code that cleared EVERY finite bar, so the operator's sensitivity stopped
    discriminating and the channel was frozen whatever they set -- permanently,
    because nothing releases a freeze and the next cycle re-reads the same flat
    baseline.

    THE SECOND PARAMETER IS THE POINT. At `1e9` no real departure could clear
    the bar, so a test that only ran at 3.0 could pass because the channel
    happened not to break. Asserting the REFUSAL at a bar nothing can clear
    proves the code took the degenerate-reference path rather than the ordinary
    no-break one, and it is the assertion that goes red if `baseline_mad <= 0`
    is ever softened back into a comparison.
    """
    conn = clean_b5_tables
    _, channel_id = flat_baseline_channel(
        conn, slug="constructed-flat-rise", recent_level=1400.0
    )

    with pytest.raises(StepChangeUnmeasurable) as caught:
        detect_step_changes(
            conn,
            metric_name=METRIC,
            channel_ids=[channel_id],
            sensitivity=sensitivity,
            now=SERIES_NOW,
        )
    assert caught.value.channel_id == channel_id
    assert "zero spread" in str(caught.value)


def test_a_series_that_never_moves_at_all_also_refuses_rather_than_passing(
    clean_b5_tables,
):
    """
    The flat series with NO movement refused for the RIGHT reason, not by luck.

    Old behaviour returned "no break" here, and it was right by accident: `gap`
    was zero so `_departure` returned `0.0` rather than `inf`. The verdict was
    correct and the reasoning underneath it was not -- there is no scale on this
    series to judge ANY movement against, so a later day that moved by one view
    would have flipped straight to `inf`. Refusing says the true thing: this
    series cannot discriminate a break from noise in either case.
    """
    conn = clean_b5_tables
    _, channel_id = flat_baseline_channel(
        conn, slug="constructed-flat-still", recent_level=None
    )

    with pytest.raises(StepChangeUnmeasurable) as caught:
        detect_step_changes(
            conn,
            metric_name=METRIC,
            channel_ids=[channel_id],
            sensitivity=TEST_SENSITIVITY,
            now=SERIES_NOW,
        )
    assert caught.value.channel_id == channel_id


def test_a_flat_channel_does_not_stop_a_healthy_sibling_being_judged(
    clean_b5_tables,
):
    """
    06-REVIEW WR-07, reached through CR-04's new refusal path.

    `detect_step_changes` builds its verdicts in a list comprehension, so ONE
    unmeasurable channel aborts the batch for every channel beside it. The
    detector is right to refuse -- that is its fail-closed contract, and its
    docstring says the CALLER must choose which channels to ask about. This
    asserts the exception carries enough for a caller to make that choice
    again: the id of the channel that refused, so the batch can shrink by one
    rather than collapse to nothing.

    Asserted at the DETECTOR here and across the stage in
    `tests/test_learning_cycle.py`, because the caller's retry and the
    exception's payload are two different defects if either is missing.
    """
    conn = clean_b5_tables
    _, flat_id = flat_baseline_channel(
        conn, slug="constructed-flat-sibling", recent_level=1400.0
    )
    _, broken_id = broken_channel(conn, slug="constructed-healthy-sibling")

    with pytest.raises(StepChangeUnmeasurable) as caught:
        detect_step_changes(
            conn,
            metric_name=METRIC,
            channel_ids=[flat_id, broken_id],
            sensitivity=TEST_SENSITIVITY,
            now=SERIES_NOW,
        )
    assert caught.value.channel_id == flat_id

    # The caller narrows its request by exactly the channel that refused, which
    # is what `run_stepcheck` now does, and the healthy sibling is judged.
    verdicts = detect_step_changes(
        conn,
        metric_name=METRIC,
        channel_ids=[broken_id],
        sensitivity=TEST_SENSITIVITY,
        now=SERIES_NOW,
    )
    assert verdict_for(verdicts, broken_id).is_break is True


# ---------------------------------------------------------------------------
# 5. Detection is not a strategy change
# ---------------------------------------------------------------------------


def test_detection_writes_no_belief_state_and_never_reads_one(clean_b5_tables):
    """
    A step-change FREEZES updates. It is not itself a strategy change.

    Counted AND recorded. The counts prove nothing was written; the statement
    recorder proves the detector never even looked at `strategies`, `posteriors`
    or `playbook` -- which a count cannot see, and which is exactly the
    distinction 06-03's survivor was about.
    """
    conn = clean_b5_tables
    broken_channel(conn, slug="constructed-nowrite")
    before = {
        table: conn.execute(
            "SELECT count(*) FROM " + table  # noqa: S608 - fixed literal set
        ).fetchone()[0]
        for table in ("strategies", "posteriors", "playbook", "post_scores")
    }

    recorder = StatementRecorder(conn)
    detect_step_changes(
        recorder, metric_name=METRIC, sensitivity=TEST_SENSITIVITY, now=SERIES_NOW
    )

    after = {
        table: conn.execute(
            "SELECT count(*) FROM " + table  # noqa: S608 - fixed literal set
        ).fetchone()[0]
        for table in ("strategies", "posteriors", "playbook", "post_scores")
    }
    assert before == after
    assert recorder.mentioning("strategies", "posteriors", "playbook") == [], (
        "the step-change detector touched a strategy or belief table: "
        f"{recorder.mentioning('strategies', 'posteriors', 'playbook')}"
    )
    assert recorder.statements, "the recorder saw nothing -- it is not wired in"


def test_the_detector_does_not_read_its_own_bookkeeping(clean_b5_tables):
    """
    D-43/CR-01, applied here. Freeze state is a ROW, and detection ignores it.

    A detector that decided anything by replaying its own `events` would report
    a healthy cycle for the exact failure it exists to catch. Migration 014 put
    the freeze on a table for this reason; this asserts the detector does not
    reach back into either the table or the log while judging a series.
    """
    conn = clean_b5_tables
    recorder = StatementRecorder(conn)
    broken_channel(conn, slug="constructed-bookkeeping")
    detect_step_changes(
        recorder, metric_name=METRIC, sensitivity=TEST_SENSITIVITY, now=SERIES_NOW
    )
    assert recorder.mentioning("strategy_freezes", "events") == []
