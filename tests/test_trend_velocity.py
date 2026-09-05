"""
Criterion 5's formula, its refusals, and the fake's grounding in live envelopes.

Two concerns, one file, and they belong together: the velocity edge battery and
the fixture-grounding check are both answers to the same question -- "is this
number about the real world, or about something we made up?" One asks it of the
arithmetic, the other of the data the arithmetic is fed.

No database and no network anywhere in this module.
"""

from __future__ import annotations

import json
import pathlib

import pytest

from connectors.fakes.fake_creative_center import (
    EMPTY_FIXTURE,
    FIXTURE_DIR,
    LONG_WINDOW_FIXTURE,
    REFUSAL_FIXTURE,
    SHAPE_CHANGE_FIXTURE,
    TRENDING_FIXTURE,
    FakeCreativeCenter,
    load_fixture,
)
from research.creative_center import (
    CreativeCenterUnavailable,
    parse_hashtag_envelope,
    snapshot_trends,
)
from research.velocity import (
    BASELINE_WINDOW_DAYS,
    RISING_RATIO_MIN,
    SATURATED_RATIO_MAX,
    TRAILING_WINDOW_DAYS,
    VelocityUnmeasurable,
    compute_velocity,
    stage_for,
    velocity_from_daily_series,
)


# ---------------------------------------------------------------------------
# The formula
# ---------------------------------------------------------------------------


def test_the_baseline_is_normalised_to_a_48h_equivalent_window():
    """
    Criterion 5 verbatim: 30d/15, because thirty days hold fifteen 48h windows.

    A flat series is the case that pins the normalisation down. 30 days at 100
    per day is 3000; two days at that rate is 200; 3000/15 is 200; the ratio is
    exactly 1.0. Any other divisor -- 30, 1, 2 -- gives a number that is not 1.0
    for a series that is by construction perfectly average, which is what makes
    this assertion able to catch a wrong constant rather than merely exercising
    the right one.
    """
    assert compute_velocity(200, 3000) == pytest.approx(1.0)
    assert compute_velocity(400, 3000) == pytest.approx(2.0)
    assert compute_velocity(100, 3000) == pytest.approx(0.5)


@pytest.mark.parametrize("days", [7, 30, 90])
def test_a_flat_series_is_neutral_in_every_supported_window(days):
    """
    04 review CR-02. The property that pins the divisor to the SERIES.

    A perfectly flat popularity curve is neither rising nor decaying, in any
    window, and the only ratio that says so is exactly 1.0. Before the fix the
    divisor was the hardcoded `BASELINE_WINDOWS` (30/2 = 15) regardless of how
    many points were supplied, so the same flat curve returned 4.286 at n=7
    (staging `rising`) and 0.333 at n=90 (staging `saturated`) -- the formula
    was reporting the REQUEST, not the series.

    7, 30 and 90 are not arbitrary: `fetch_trending_hashtags` validates
    `period_days in (7, 30, 90)` and `snapshot_trends` passes the choice
    through to `expected_days`, so all three are supported inputs rather than
    misuse.

    The stage assertion is deliberately here as well as the ratio. A test that
    only checked the number could still pass while the number meant nothing to
    the operator; `stage_for` is what reaches the digest.
    """
    ratio = velocity_from_daily_series([100.0] * days, expected_days=days)
    assert ratio == pytest.approx(1.0)
    assert stage_for(ratio, [100.0] * days) == "peak"


def test_the_divisor_follows_the_series_length_not_the_requested_window():
    """
    The companion to the flat-series test: a series LONGER than requested.

    `expected_days` is a floor, not an equality -- a surface may return more
    points than were asked for, and `baseline` is the sum of the WHOLE series.
    So the divisor has to come from `len(values)`, and using `expected_days`
    would be a second, subtler version of the same bug. 40 flat points against
    a 30-day expectation is still a flat series and still 1.0.
    """
    assert velocity_from_daily_series([5.0] * 40, expected_days=30) == pytest.approx(1.0)

    # And a genuinely non-flat 90-day series still moves, so the fix has not
    # simply flattened the statistic into always-1.0.
    spiky = [1.0] * 88 + [50.0, 50.0]
    ratio = velocity_from_daily_series(spiky, expected_days=90)
    assert ratio > RISING_RATIO_MIN
    assert stage_for(ratio, spiky) == "rising"


def test_an_impossible_baseline_window_count_refuses():
    """
    `baseline_windows` is a divisor, so zero or negative is not a baseline.

    Unreachable from `velocity_from_daily_series` (the `series_too_short` guard
    already forces at least `TRAILING_WINDOW_DAYS` points, so the derived count
    is at least 1.0), but `compute_velocity` is exported and a future caller
    could pass one. Refusing beats a ZeroDivisionError or a negative ratio.
    """
    for bad in (0, -15.0):
        with pytest.raises(VelocityUnmeasurable) as exc:
            compute_velocity(200, 3000, baseline_windows=bad)
        assert exc.value.reason == "baseline_windows_invalid"


def test_a_zero_baseline_refuses_instead_of_dividing():
    """
    The division-blowup guard. `inf`, `0.0` and `1.0` are all claims this data
    does not support, so none of them is returned.
    """
    with pytest.raises(VelocityUnmeasurable) as exc:
        compute_velocity(17, 0)
    assert exc.value.reason == "baseline_zero"

    # And the both-zero case, which is the one a "helpful" special case would
    # have called a steady state.
    with pytest.raises(VelocityUnmeasurable):
        compute_velocity(0, 0)


def test_a_missing_window_is_not_a_zero_window():
    for pair in ((None, 3000), (200, None), (None, None)):
        with pytest.raises(VelocityUnmeasurable) as exc:
            compute_velocity(*pair)
        assert exc.value.reason == "window_missing"


def test_negative_windows_are_refused():
    with pytest.raises(VelocityUnmeasurable) as exc:
        compute_velocity(-1, 3000)
    assert exc.value.reason == "window_negative"


def test_a_single_snapshot_cannot_produce_a_48h_window():
    """
    One daily point is not a two-day window, and refusing says so.

    This is the plan's "counts present but the 48h window is underivable from a
    single snapshot" case: the values are perfectly real, there just are not
    enough of them to span the window the ratio would claim to measure.
    """
    with pytest.raises(VelocityUnmeasurable) as exc:
        velocity_from_daily_series([42.0], identifier="onepoint", expected_days=1)
    assert exc.value.reason == "series_too_short"
    assert exc.value.identifier == "onepoint"


def test_a_short_series_refuses_rather_than_quietly_rebasing():
    """
    A 62-day series is a different baseline from a 30-day one, not a noisier one.

    Grounded in a live envelope: the captured 90-day response contains a hashtag
    whose curve has 62 points because it did not exist for the whole window.
    Silently accepting it would make brand-new hashtags -- the exact population a
    trend detector exists to find -- compare against a baseline shorter than the
    one the stored number claims, and they would all look calm.
    """
    series = [10.0] * 20
    with pytest.raises(VelocityUnmeasurable) as exc:
        velocity_from_daily_series(series, identifier="short", expected_days=30)
    assert exc.value.reason == "baseline_window_incomplete"
    assert exc.value.identifier == "short"


def test_the_refusal_carries_the_identifier_through_the_pure_formula():
    """
    `compute_velocity` never sees an identifier; the series wrapper re-attaches
    it, so a `research.velocity_refused` event can name which hashtag was
    skipped rather than only why.
    """
    with pytest.raises(VelocityUnmeasurable) as exc:
        velocity_from_daily_series([0.0] * 30, identifier="allzero", expected_days=30)
    assert exc.value.reason == "baseline_zero"
    assert exc.value.identifier == "allzero"


# ---------------------------------------------------------------------------
# Staging, and the cutoffs being the actual source of the outcome
# ---------------------------------------------------------------------------


def test_a_rising_series_stages_rising():
    series = [10.0] * 28 + [90.0, 95.0]
    ratio = velocity_from_daily_series(series, expected_days=30)
    assert ratio > RISING_RATIO_MIN
    assert stage_for(ratio, series) == "rising"


def test_a_decaying_series_stages_saturated():
    series = [100.0] * 28 + [5.0, 4.0]
    ratio = velocity_from_daily_series(series, expected_days=30)
    assert ratio < SATURATED_RATIO_MAX
    assert stage_for(ratio, series) == "saturated"


def test_a_flat_series_stages_peak():
    series = [50.0] * 30
    ratio = velocity_from_daily_series(series, expected_days=30)
    assert ratio == pytest.approx(1.0)
    assert stage_for(ratio, series) == "peak"


def test_a_flat_after_spike_series_stages_saturated_not_peak():
    """
    History is load-bearing, and this is the case that proves it.

    A ratio near 1.0 means "the last two days matched the window average" --
    which describes both a hashtag holding its plateau and one that spiked early
    and has been sagging back toward the mean ever since. Those are opposite
    signals for anyone deciding whether to use it. With the peak outside the
    trailing window, a mid-band ratio is `saturated`.

    The same ratio WITHOUT history stages `peak`, which is what makes `history`
    the cause of the difference rather than a decorative parameter.
    """
    # Constructed so the ratio lands at exactly 1.0 -- dead centre of the band
    # where the ratio alone cannot decide -- while the spike sits at the far end
    # of the window: 2*60*15 / (2*190 + 26*50 + 2*60) == 1800/1800.
    series = [190.0, 190.0] + [50.0] * 26 + [60.0, 60.0]
    ratio = velocity_from_daily_series(series, expected_days=30)
    assert ratio == pytest.approx(1.0)
    assert SATURATED_RATIO_MAX < ratio < RISING_RATIO_MIN, ratio
    assert stage_for(ratio, series) == "saturated"
    assert stage_for(ratio) == "peak"


@pytest.mark.parametrize(
    "ratio,expected",
    [
        (RISING_RATIO_MIN, "rising"),
        (RISING_RATIO_MIN - 0.001, "peak"),
        (SATURATED_RATIO_MAX, "saturated"),
        (SATURATED_RATIO_MAX + 0.001, "peak"),
    ],
)
def test_the_comparison_boundary_sits_exactly_on_the_constant(ratio, expected):
    """
    Boundary-exact on both cutoffs, from both sides, expressed SYMBOLICALLY.

    This pins the comparison operators: `>=` becoming `>` (or `<=` becoming
    `<`) flips the on-the-cutoff rows. What it deliberately does NOT pin is the
    VALUE -- because the parameters are computed from the constants, changing a
    constant moves the test input with it and every row still passes. That gap
    is real and is closed by the two tests below rather than left to be
    discovered by a mutation run.

    A test that only checked 3.0 -> rising and 0.1 -> saturated would pass
    against almost any pair of cutoffs and would be asserting that the function
    contains an if-statement.
    """
    assert stage_for(ratio) == expected


def test_the_cutoff_VALUES_are_pinned_not_merely_referenced():
    """
    The literals, stated once. Moving either constant reddens this immediately.

    Symbolic assertions cannot do this job -- they move with the thing they are
    checking. These two lines are what make the constants un-editable in
    silence, which matters because they are the entire definition of three words
    that end up in front of an operator.
    """
    assert RISING_RATIO_MIN == 1.20
    assert SATURATED_RATIO_MAX == 0.85


@pytest.mark.parametrize(
    "ratio,expected",
    [
        (1.20, "rising"),
        (1.19, "peak"),
        (1.00, "peak"),
        (0.86, "peak"),
        (0.85, "saturated"),
        (0.84, "saturated"),
    ],
)
def test_hardcoded_ratios_stage_as_documented(ratio, expected):
    """
    The same boundaries again, as LITERALS. Mutation-verified: widening
    RISING_RATIO_MIN to 1.25 turns the first row red, and tightening
    SATURATED_RATIO_MAX to 0.80 turns the fifth red. Duplicating the symbolic
    test on purpose -- the two catch different mutations and neither catches
    both.
    """
    assert stage_for(ratio) == expected


def test_every_stage_is_in_the_database_check_constraint():
    """
    `trend_signals.stage` CHECKs `('rising','peak','saturated')`. A fourth
    string here would be a runtime INSERT failure inside an unattended job.
    """
    allowed = {"rising", "peak", "saturated"}
    for ratio in (0.0, 0.5, 0.85, 1.0, 1.2, 5.0, 1e9):
        assert stage_for(ratio) in allowed


def test_the_window_constants_agree_with_criterion_five():
    assert TRAILING_WINDOW_DAYS == 2
    assert BASELINE_WINDOW_DAYS == 30


# ---------------------------------------------------------------------------
# Fake grounding: the fake may not invent a field
# ---------------------------------------------------------------------------


def _key_paths(node, prefix=""):
    """Every dotted key path in a nested JSON structure."""
    paths = set()
    if isinstance(node, dict):
        for key, value in node.items():
            here = f"{prefix}.{key}" if prefix else key
            paths.add(here)
            paths |= _key_paths(value, here)
    elif isinstance(node, list):
        for item in node:
            paths |= _key_paths(item, f"{prefix}[]")
    return paths


def _observed_key_paths():
    observed = set()
    for path in FIXTURE_DIR.glob("*.json"):
        if path.name == "manifest.json":
            continue
        observed |= _key_paths(json.loads(path.read_text(encoding="utf-8")))
    return observed


@pytest.mark.parametrize("fail_mode", ["none", "partial_write", "4xx"])
def test_the_fake_emits_no_field_that_was_never_observed(fail_mode):
    """
    The 03-02 grounding pattern: the fake's key set must be a SUBSET of the
    live-captured fixtures' key set. An invented field fails here.

    WINDOWS #4 is the ledger entry for the last time this project shipped a
    fake whose shape was composed rather than captured, and it cost a live
    incident. This test is what makes that impossible to repeat quietly.
    """
    observed = _observed_key_paths()
    assert observed, "no fixtures found -- the grounding check would be vacuous"

    emitted = _key_paths(FakeCreativeCenter(fail_mode=fail_mode).body_for_mode())
    assert emitted <= observed, f"fake invented: {sorted(emitted - observed)}"


def test_the_grounding_check_would_actually_catch_an_invention():
    """
    The guard on the guard. A subset assertion passes trivially against an
    empty emitted set, so this proves the check has teeth by feeding it a field
    the live surface has never sent.
    """
    observed = _observed_key_paths()
    fake = FakeCreativeCenter(envelope={"BaseResp": {"StatusCode": 0}, "items": [],
                                        "engagementScore": 0.9})
    emitted = _key_paths(fake.body_for_mode())
    assert not emitted <= observed
    assert "engagementScore" in emitted - observed


def test_the_fake_refuses_to_fall_back_when_a_fixture_is_missing():
    """
    No composed fallback. A fake that quietly substituted a hardcoded body when
    its fixture went missing would keep every test green while becoming
    ungrounded -- the failure this arrangement exists to prevent.
    """
    with pytest.raises(FileNotFoundError):
        load_fixture("no_such_capture.json")


def test_every_named_fixture_exists_and_parses():
    """
    The fixture names are constants in the fake, so a rename that broke one
    would otherwise surface as an unrelated test failing much later.
    """
    for name in (
        TRENDING_FIXTURE,
        LONG_WINDOW_FIXTURE,
        EMPTY_FIXTURE,
        REFUSAL_FIXTURE,
        SHAPE_CHANGE_FIXTURE,
    ):
        assert isinstance(load_fixture(name), dict)
    assert (FIXTURE_DIR / "README.md").is_file(), "provenance README is missing"
    assert (FIXTURE_DIR / "manifest.json").is_file(), "capture manifest is missing"


# ---------------------------------------------------------------------------
# The fake's fail modes drive the production client's refusal paths
# ---------------------------------------------------------------------------


def test_the_4xx_mode_drives_creative_center_unavailable_through_the_real_parser():
    fake = FakeCreativeCenter(fail_mode="4xx")
    with pytest.raises(CreativeCenterUnavailable) as exc:
        parse_hashtag_envelope(fake.body_for_mode())
    assert "40101" in str(exc.value)


def test_the_partial_write_mode_is_a_successful_empty_answer_not_an_error():
    """
    The distinction this whole module exists to preserve: an empty result set is
    DATA, and must not raise. If it raised, the caller would file the source's
    quietest and most dangerous failure as a transport error and retry it.
    """
    fake = FakeCreativeCenter(fail_mode="partial_write")
    assert parse_hashtag_envelope(fake.body_for_mode()) == []


def test_the_shape_change_envelope_refuses():
    with pytest.raises(CreativeCenterUnavailable) as exc:
        parse_hashtag_envelope(load_fixture(SHAPE_CHANGE_FIXTURE))
    assert "items" in str(exc.value)


def test_items_null_is_a_contract_break_not_an_empty_day():
    """
    `items: []` and `items: null` are different facts. Collapsing them would
    file a broken contract as a quiet week -- which is exactly how a stalled
    ingest stays invisible.
    """
    with pytest.raises(CreativeCenterUnavailable):
        parse_hashtag_envelope({"BaseResp": {"StatusCode": 0}, "items": None})


def test_snapshot_trends_accepts_no_connection_free_path():
    """
    `snapshot_trends` writes rows, so it needs a connection -- there is no
    "compute but do not persist" mode, and there should not be. A staging
    decision that is computed and discarded is one nobody can audit.
    """
    fake = FakeCreativeCenter()
    with pytest.raises((AttributeError, TypeError)):
        snapshot_trends(None, items=parse_hashtag_envelope(fake.body_for_mode()))
