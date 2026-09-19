"""
Criterion 4: `views / that account's median views in the same window`.

The criterion exists to surface FORMAT breakthroughs rather than "big accounts
get big numbers". The obvious way to get that wrong is to forget the median
entirely. The non-obvious way — the one this file is mostly about — is to keep
the median and get its GRAIN wrong.

`competitors.platform_handles` is JSONB and its schema comment says "one
competitor, many platform handles", so a competitor posting to TikTok AND
YouTube is the DESIGNED normal case. `competitors.median_views` is one column.
Pooling a TikTok median with a YouTube median calibrates every score by
PLATFORM MIX instead of by performance — platform scale substituted for account
scale, which is criterion 4's own failure mode wearing a different hat.

So the denominator lives at `(competitor_id, platform)` in `competitor_medians`
(migration 006), and the tests below fail loudly under pooling rather than
returning plausible numbers nobody can check.
"""

from __future__ import annotations

import ast
import json
import datetime as dt
import pathlib
import re

import pytest

from config import settings

from research.scoring import (
    METRIC_PREFERENCE,
    WINDOW_DAYS,
    InsufficientHistory,
    ScoringConfigNotSet,
    compute_outlier_scores,
    resolve_partition_metric,
)
from tests.seeded_research import SEED_NOW, seed_research

SCORING_SOURCE = pathlib.Path(__file__).resolve().parents[1] / "research" / "scoring.py"

# ---------------------------------------------------------------------------
# Hand-computed expectations. Derived on paper from the seed, NOT from the code
# and NOT from the fixture at runtime -- a value the test computes the same way
# the code does pins nothing (the 04-01 boundary-test lesson).
# ---------------------------------------------------------------------------

CROSS_TIKTOK_MEDIAN = 2500.0  # median(900, 1000, 2000, 3000, 7500, 30000)
CROSS_YOUTUBE_MEDIAN = 250000.0  # median(80k, 100k, 250k, 400k, 3M)
SMALL_MEDIAN = 400.0  # median(100, 300, 400, 600, 4800)
HUGE_MEDIAN = 1000000.0  # median(900k, 950k, 1M, 1.05M, 1.1M)

#: What a POOLED median over the same competitor's eleven usable posts would be:
#: median(900, 1000, 2000, 3000, 7500, 30000, 80k, 100k, 250k, 400k, 3M) = 30000.
#: Written as a literal so the pooling mutation has something to disagree with.
CROSS_POOLED_MEDIAN = 30000.0

TT = "https://www.tiktok.com/@crossposter/video/"
YT = "https://www.youtube.com/watch?v=cross000"

CROSS_TIKTOK_EXPECTED = {
    f"{TT}1001": 0.36,  # 900 / 2500
    f"{TT}1002": 0.40,  # 1000 / 2500
    f"{TT}1003": 0.80,  # 2000 / 2500
    f"{TT}1004": 1.20,  # 3000 / 2500
    f"{TT}1005": 3.00,  # 7500 / 2500 -- the breakout the grain proof turns on
    f"{TT}1006": 12.00,  # 30000 / 2500
}

CROSS_YOUTUBE_EXPECTED = {
    f"{YT}1": 0.32,  # 80000 / 250000
    f"{YT}2": 0.40,  # 100000 / 250000
    f"{YT}3": 1.00,  # 250000 / 250000 -- an utterly median YouTube post
    f"{YT}4": 1.60,  # 400000 / 250000
    f"{YT}5": 12.00,  # 3000000 / 250000
}

UNUSABLE_POSTS = (f"{TT}1007", f"{TT}1008")  # no views key; views as a string
SMALL_BREAKOUT = "https://www.tiktok.com/@smallformat/video/2005"  # 4800 -> 12.0x
SMALL_STALE = "https://www.tiktok.com/@smallformat/video/2000"  # 200 days old
HUGE_BEST = "https://www.tiktok.com/@hugechannel/video/3005"  # 1.1M -> 1.1x


def _score(conn, url):
    return conn.execute(
        "SELECT outlier_score FROM competitor_posts WHERE url = %s", (url,)
    ).fetchone()[0]


def _events(conn, category):
    return [
        r[0]
        for r in conn.execute(
            "SELECT detail FROM events WHERE category = %s ORDER BY id", (category,)
        ).fetchall()
    ]


# ---------------------------------------------------------------------------
# The formula, exactly as criterion 4 states it
# ---------------------------------------------------------------------------


def test_each_score_is_views_over_its_own_partition_median(clean_b5_tables):
    conn = clean_b5_tables
    seeded = seed_research(conn)

    compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=5)

    for url, expected in {**CROSS_TIKTOK_EXPECTED, **CROSS_YOUTUBE_EXPECTED}.items():
        assert _score(conn, url) == pytest.approx(expected), url


def test_the_median_and_sample_size_are_recorded_at_the_platform_grain(clean_b5_tables):
    conn = clean_b5_tables
    seeded = seed_research(conn)

    compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=5)

    rows = {
        (r[0], r[1]): (r[2], r[3], r[4])
        for r in conn.execute(
            "SELECT competitor_id, platform, median_value, sample_n, window_days "
            "FROM competitor_medians"
        ).fetchall()
    }
    cross = seeded.competitors["cross"]
    assert rows[(cross, "tiktok")] == (CROSS_TIKTOK_MEDIAN, 6, WINDOW_DAYS)
    assert rows[(cross, "youtube")] == (CROSS_YOUTUBE_MEDIAN, 5, WINDOW_DAYS)
    assert rows[(seeded.competitors["small"], "tiktok")] == (SMALL_MEDIAN, 5, WINDOW_DAYS)
    assert rows[(seeded.competitors["huge"], "tiktok")] == (HUGE_MEDIAN, 5, WINDOW_DAYS)


# ---------------------------------------------------------------------------
# The grain proof -- the test that must go red if the partition is removed
# ---------------------------------------------------------------------------


def test_one_competitor_two_platforms_scores_against_each_platforms_own_median(
    clean_b5_tables,
):
    """
    The blocker's regression guard.

    `Crossposter` posts to TikTok in the low thousands and to YouTube in the
    hundreds of thousands. A 3x-its-TikTok-median TikTok post must read 3.0, and
    a bang-on-median YouTube post must read 1.0. Both are exact, both are on the
    SAME competitor row, and neither survives pooling.
    """
    conn = clean_b5_tables
    seeded = seed_research(conn)

    compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=5)

    assert _score(conn, f"{TT}1005") == pytest.approx(3.0)
    assert _score(conn, f"{YT}3") == pytest.approx(1.0)


def test_a_pooled_median_would_get_both_of_those_backwards(clean_b5_tables):
    """
    States what pooling produces, so the mutation has a documented target.

    Under one median across both platforms (30,000) the genuine 3x TikTok
    breakout reads **0.25** -- a flop, filtered out of every digest -- and the
    utterly ordinary YouTube post reads **8.33**, promoted as a format
    breakthrough. Not merely noisier: inverted, on both posts, in the direction
    that makes the bigger platform look like the better format.
    """
    conn = clean_b5_tables
    seeded = seed_research(conn)

    compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=5)

    tiktok_pooled = 7500.0 / CROSS_POOLED_MEDIAN  # 0.25
    youtube_pooled = 250000.0 / CROSS_POOLED_MEDIAN  # 8.333...

    assert _score(conn, f"{TT}1005") != pytest.approx(tiktok_pooled)
    assert _score(conn, f"{YT}3") != pytest.approx(youtube_pooled)
    # And the direction of the error, named rather than implied.
    assert tiktok_pooled < 1.0 < _score(conn, f"{TT}1005")
    assert _score(conn, f"{YT}3") < 1.0 + 1e-9 < youtube_pooled


def test_no_competitor_medians_row_pools_platforms(clean_b5_tables):
    """
    The grain, asserted on the table rather than on a score.

    Under pooling there is one row per competitor. At the right grain there are
    two for `Crossposter`, and their medians differ by two orders of magnitude.
    """
    conn = clean_b5_tables
    seeded = seed_research(conn)

    compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=5)

    platforms = [
        r[0]
        for r in conn.execute(
            "SELECT platform FROM competitor_medians WHERE competitor_id = %s "
            "ORDER BY platform",
            (seeded.competitors["cross"],),
        ).fetchall()
    ]
    assert platforms == ["tiktok", "youtube"]


# ---------------------------------------------------------------------------
# The display rollup is structurally excluded from scoring
# ---------------------------------------------------------------------------


def test_mutating_the_display_rollup_changes_no_score(clean_b5_tables):
    """
    `competitors.median_views` survives (Brief §B5 names it) as a display-only
    rollup. This proves the word "display-only" is structural and not a comment.
    """
    conn = clean_b5_tables
    seeded = seed_research(conn)

    compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=5)
    before = {
        r[0]: r[1]
        for r in conn.execute(
            "SELECT url, outlier_score FROM competitor_posts"
        ).fetchall()
    }

    conn.execute("UPDATE competitors SET median_views = %s", (1.0,))
    compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=5)

    after = {
        r[0]: r[1]
        for r in conn.execute(
            "SELECT url, outlier_score FROM competitor_posts"
        ).fetchall()
    }
    assert after == before


def test_scoring_sql_never_reads_the_display_rollup():
    """
    Belt to the previous test's braces, at the source rather than the behaviour.

    Every SQL string in `research/scoring.py` that mentions `median_views`
    alongside the `competitors` table must be an UPDATE. A SELECT would mean the
    rollup can reach a score, whether or not today's arithmetic happens to use it.
    """
    tree = ast.parse(SCORING_SOURCE.read_text(encoding="utf-8"))
    statements = ("SELECT", "WITH", "INSERT", "UPDATE", "DELETE")
    sql_literals = [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.value.lstrip().upper().startswith(statements)
    ]
    # Guard against the check becoming vacuous if the SQL is ever restructured
    # into something this walk cannot see (a builder, an f-string, a .sql file).
    assert any("competitor_medians" in text for text in sql_literals)

    offenders = [
        text
        for text in sql_literals
        if "median_views" in text
        and re.search(r"\bcompetitors\b", text)
        and not text.lstrip().upper().startswith("UPDATE")
    ]
    assert offenders == [], offenders


def test_the_schema_comment_says_display_only(clean_b5_tables):
    """Migration 006's redefinition is queryable from the database, not just readable."""
    conn = clean_b5_tables
    comment = conn.execute(
        "SELECT col_description('competitors'::regclass, "
        "  (SELECT attnum FROM pg_attribute "
        "    WHERE attrelid = 'competitors'::regclass AND attname = 'median_views'))"
    ).fetchone()[0]
    assert comment is not None
    assert "display" in comment.lower()
    assert "competitor_medians" in comment


# ---------------------------------------------------------------------------
# Refusal: the floor, per partition
# ---------------------------------------------------------------------------


def test_a_partition_below_the_floor_refuses_while_its_sibling_platform_scores(
    clean_b5_tables,
):
    """
    One competitor, two platforms, one floor: TikTok has 6 usable posts and
    YouTube has 5. At `min_n=6` the same competitor row must score on one
    platform and refuse on the other -- which a per-competitor floor cannot do.
    """
    conn = clean_b5_tables
    seeded = seed_research(conn)

    result = compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=6)

    assert _score(conn, f"{TT}1005") == pytest.approx(3.0)
    for url in CROSS_YOUTUBE_EXPECTED:
        assert _score(conn, url) is None, url

    refused = {(p.competitor_id, p.platform) for p in result.refused}
    assert (seeded.competitors["cross"], "youtube") in refused
    assert (seeded.competitors["cross"], "tiktok") not in refused


def test_the_refusal_event_names_the_competitor_and_the_platform(clean_b5_tables):
    conn = clean_b5_tables
    seeded = seed_research(conn)

    compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=6)

    details = _events(conn, "research.insufficient_history")
    match = [
        d
        for d in details
        if d["competitor_id"] == seeded.competitors["cross"] and d["platform"] == "youtube"
    ]
    assert len(match) == 1
    assert match[0]["sample_n"] == 5
    assert match[0]["min_n"] == 6
    assert match[0]["reason"] == "insufficient_history"


def test_a_refused_partition_records_its_sample_size_with_a_null_median(clean_b5_tables):
    """
    The refusal is not a silent skip: the row exists, says n=5, and its
    denominator is NULL. An operator can query "which partitions are below the
    floor and by how much" without re-running anything, and nothing downstream
    can divide by a number that was never computed.
    """
    conn = clean_b5_tables
    seeded = seed_research(conn)

    compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=6)

    row = conn.execute(
        "SELECT median_value, sample_n FROM competitor_medians "
        "WHERE competitor_id = %s AND platform = %s",
        (seeded.competitors["cross"], "youtube"),
    ).fetchone()
    assert row == (None, 5)


def test_a_stale_score_is_cleared_when_the_partition_falls_below_the_floor(
    clean_b5_tables,
):
    """
    Scoring at min_n=5 then re-scoring at min_n=6 must not leave YouTube's old
    numbers sitting in the column. A refusal that leaves yesterday's answer
    behind is not a refusal -- every reader downstream still sees a score.
    """
    conn = clean_b5_tables
    seeded = seed_research(conn)

    compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=5)
    assert _score(conn, f"{YT}3") == pytest.approx(1.0)

    compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=6)
    assert _score(conn, f"{YT}3") is None


def test_insufficient_history_carries_the_partition_when_raised(clean_b5_tables):
    """
    `InsufficientHistory` is a real exception, not a string in a result object:
    a caller scoring ONE partition gets a refusal it cannot mistake for a score.
    """
    conn = clean_b5_tables
    seeded = seed_research(conn)
    from research.scoring import partition_median

    with pytest.raises(InsufficientHistory) as excinfo:
        partition_median(
            conn,
            seeded.competitors["cross"],
            "youtube",
            min_n=6,
            now=SEED_NOW,
        )
    assert excinfo.value.competitor_id == seeded.competitors["cross"]
    assert excinfo.value.platform == "youtube"
    assert excinfo.value.sample_n == 5


# ---------------------------------------------------------------------------
# Refusal: the floor is not set at all
# ---------------------------------------------------------------------------


def _unset_min_n(monkeypatch):
    """
    Put `competitor_median_min_n` back to null for one test.

    It shipped null and the refusal below reached it by reading the file. The
    operator set it to 10 on 2026-09-19, so the unset state is injected now --
    the refusal is a property of `compute_outlier_scores`, not of what the
    operator had got round to.

    Patching the parsed cache is enough here: nothing on this path launches a
    pipeline stage, and a stage launch is what re-reads the file (via
    `get_spend_cap(refresh=True)`) and would discard the patch.
    """
    settings.load_invariants(refresh=True)
    patched = dict(settings.load_invariants())
    patched["competitor_median_min_n"] = None
    monkeypatch.setattr(settings, "_cache", patched)


def test_an_unset_floor_refuses_before_touching_any_row(
    clean_b5_tables, monkeypatch
):
    """
    An unset `competitor_median_min_n` REFUSES. The test does not default it in
    -- the refusal IS the behaviour under test (REQ-005/REQ-008) -- and it
    refuses BEFORE writing anything, which is the half the row counts below
    check.
    """
    conn = clean_b5_tables
    seeded = seed_research(conn)
    _unset_min_n(monkeypatch)

    with pytest.raises(ScoringConfigNotSet):
        compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW)

    scored = conn.execute(
        "SELECT count(*) FROM competitor_posts WHERE outlier_score IS NOT NULL"
    ).fetchone()[0]
    medians = conn.execute("SELECT count(*) FROM competitor_medians").fetchone()[0]
    assert (scored, medians) == (0, 0)


def test_an_explicit_none_floor_is_not_a_floor_of_one(clean_b5_tables):
    conn = clean_b5_tables
    seeded = seed_research(conn)

    with pytest.raises(ScoringConfigNotSet):
        compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=None)


def test_a_floor_below_one_is_refused(clean_b5_tables):
    conn = clean_b5_tables
    seeded = seed_research(conn)

    with pytest.raises(ScoringConfigNotSet):
        compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=0)


def test_the_injected_null_is_what_makes_the_refusal_tests_mean_anything(
    monkeypatch,
):
    """
    Guards the refusal tests above against becoming vacuous.

    It used to do that by asserting the operator had not set
    `competitor_median_min_n` -- a real hazard, since those tests would pass for
    the wrong reason the day somebody did. The operator set it to 10 on
    2026-09-19 and this fired exactly as designed.

    The vacuity risk moved rather than disappeared: the tests now INJECT the
    null, so what has to hold is that the injection reaches the getter. If
    `_unset_min_n` ever stopped working -- a getter that starts refreshing from
    disk would do it, which has silently disarmed tests three times in this
    repository -- the refusals would come from a configured floor being
    mis-read, or not at all.

    So this asserts both directions through the same door: injected null
    refuses, real file resolves.
    """
    from config.settings import InvariantNotSet, get_competitor_median_min_n

    _unset_min_n(monkeypatch)
    with pytest.raises(InvariantNotSet):
        get_competitor_median_min_n()

    settings.load_invariants(refresh=True)
    if settings.load_invariants().get("competitor_median_min_n") is None:
        return
    assert get_competitor_median_min_n() >= 1, (
        "a configured floor below one is not a floor"
    )


# ---------------------------------------------------------------------------
# The criterion's whole point
# ---------------------------------------------------------------------------


def test_a_small_accounts_breakout_outscores_a_huge_accounts_good_week(clean_b5_tables):
    """
    100-view account's 4,800-view post (12.0x) beats a million-view account's
    1.1M-view post (1.1x). Raw views say the opposite by a factor of 229.
    """
    conn = clean_b5_tables
    seeded = seed_research(conn)

    compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=5)

    small = _score(conn, SMALL_BREAKOUT)
    huge = _score(conn, HUGE_BEST)
    assert small == pytest.approx(12.0)
    assert huge == pytest.approx(1.1)
    assert small > huge


# ---------------------------------------------------------------------------
# The window
# ---------------------------------------------------------------------------


def test_posts_outside_the_window_neither_score_nor_contaminate_the_denominator(
    clean_b5_tables,
):
    """
    `small` carries a 200-day-old 999,999-view post. Counted, it moves the
    median from 400 to 500 and the breakout from 12.0x to 9.6x -- a real
    number, quietly wrong, with nothing to notice it by.
    """
    conn = clean_b5_tables
    seeded = seed_research(conn)

    compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=5)

    assert _score(conn, SMALL_BREAKOUT) == pytest.approx(12.0)
    assert _score(conn, SMALL_STALE) is None
    sample_n = conn.execute(
        "SELECT sample_n FROM competitor_medians WHERE competitor_id = %s",
        (seeded.competitors["small"],),
    ).fetchone()[0]
    assert sample_n == 5


def test_the_window_constant_is_the_trailing_ninety_days():
    assert WINDOW_DAYS == 90


def test_a_post_dated_in_the_future_is_not_scored(clean_b5_tables):
    conn = clean_b5_tables
    seeded = seed_research(conn)
    conn.execute(
        "INSERT INTO competitor_posts (competitor_id, platform, url, captured_json, posted_at) "
        "VALUES (%s, %s, %s, %s, %s)",
        (
            seeded.competitors["small"],
            "tiktok",
            "https://www.tiktok.com/@smallformat/video/9999",
            '{"views": 500}',
            SEED_NOW + dt.timedelta(days=1),
        ),
    )

    compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=5)

    assert _score(conn, "https://www.tiktok.com/@smallformat/video/9999") is None
    assert _score(conn, SMALL_BREAKOUT) == pytest.approx(12.0)


# ---------------------------------------------------------------------------
# Unusable view counts
# ---------------------------------------------------------------------------


def test_an_unusable_view_count_is_skipped_and_never_counted_as_zero(clean_b5_tables):
    """
    Two seeded posts have no usable view count: one has no `views` key, the
    other has the string `"12000"`. Counting either -- as zero, or by coercing
    the string -- moves the TikTok median off 2,500, so the 3.0 assertion below
    is what actually pins the skip. The log event is corroboration, not the proof.
    """
    conn = clean_b5_tables
    seeded = seed_research(conn)

    compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=5)

    assert _score(conn, f"{TT}1005") == pytest.approx(3.0)
    for url in UNUSABLE_POSTS:
        assert _score(conn, url) is None, url

    reasons = {
        (d["post_id"], d["reason"])
        for d in _events(conn, "research.views_unusable")
    }
    assert (seeded.post_id(UNUSABLE_POSTS[0]), "missing") in reasons
    assert (seeded.post_id(UNUSABLE_POSTS[1]), "not_a_number") in reasons


@pytest.mark.parametrize(
    "raw,reason",
    [
        (None, "missing"),
        ("12000", "not_a_number"),
        (True, "not_a_number"),  # bool is an int in Python and must not be one here
        (-5, "negative"),
        (float("nan"), "not_finite"),
        (float("inf"), "not_finite"),
    ],
)
def test_the_view_accessor_refuses_every_shape_that_is_not_a_view_count(raw, reason):
    from research.scoring import read_views

    captured = {} if raw is None else {"views": raw}
    assert read_views(captured) == (None, reason)


def test_the_view_accessor_accepts_ints_and_floats():
    from research.scoring import read_views

    assert read_views({"views": 1200}) == (1200.0, None)
    assert read_views({"views": 1200.5}) == (1200.5, None)
    assert read_views({"views": 0}) == (0.0, None)


# ---------------------------------------------------------------------------
# Degenerate denominators
# ---------------------------------------------------------------------------


def test_an_all_zero_partition_refuses_rather_than_dividing_by_zero(clean_b5_tables):
    conn = clean_b5_tables
    seeded = seed_research(conn)
    for i in range(5):
        conn.execute(
            "INSERT INTO competitor_posts "
            "(competitor_id, platform, url, captured_json, posted_at) "
            "VALUES (%s, %s, %s, %s, %s)",
            (
                seeded.competitors["huge"],
                "instagram",
                f"https://www.instagram.com/p/zero{i}/",
                '{"views": 0}',
                SEED_NOW - dt.timedelta(days=i + 1),
            ),
        )

    result = compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=5)

    refused = {(p.competitor_id, p.platform): p.reason for p in result.refused}
    assert refused[(seeded.competitors["huge"], "instagram")] == "baseline_zero"
    assert _score(conn, "https://www.instagram.com/p/zero0/") is None


# ---------------------------------------------------------------------------
# The rollup, and the column scoring must NOT touch
# ---------------------------------------------------------------------------


def test_the_display_rollup_is_written_and_spans_platforms(clean_b5_tables):
    """
    Kept because Brief §B5 names the column, and it does mean something: the
    cross-platform median. median(900, 1000, 2000, 3000, 7500, 30000, 80k, 100k,
    250k, 400k, 3M) = 30,000 -- exactly the pooled number that must never reach
    a score, which is why it is worth having somewhere clearly labelled.
    """
    conn = clean_b5_tables
    seeded = seed_research(conn)

    compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=5)

    rollup = conn.execute(
        "SELECT median_views FROM competitors WHERE id = %s",
        (seeded.competitors["cross"],),
    ).fetchone()[0]
    assert rollup == pytest.approx(CROSS_POOLED_MEDIAN)


def test_scoring_does_not_touch_last_scraped_at(clean_b5_tables):
    """
    Scoring did not scrape. Bumping `last_scraped_at` here would tell 04-03's
    scraper that a competitor it has never fetched is freshly fetched, and the
    competitor would then be skipped for exactly as long as scoring kept running.
    """
    conn = clean_b5_tables
    seeded = seed_research(conn)
    marker = SEED_NOW - dt.timedelta(days=45)
    conn.execute(
        "UPDATE competitors SET last_scraped_at = %s WHERE id = %s",
        (marker, seeded.competitors["cross"]),
    )

    compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=5)

    after = conn.execute(
        "SELECT last_scraped_at FROM competitors WHERE id = %s",
        (seeded.competitors["cross"],),
    ).fetchone()[0]
    assert after == marker


# ---------------------------------------------------------------------------
# Re-running
# ---------------------------------------------------------------------------


def test_rescoring_is_idempotent(clean_b5_tables):
    conn = clean_b5_tables
    seeded = seed_research(conn)

    compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=5)
    compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=5)

    assert _score(conn, f"{TT}1005") == pytest.approx(3.0)
    count = conn.execute("SELECT count(*) FROM competitor_medians").fetchone()[0]
    assert count == 4  # cross/tiktok, cross/youtube, small/tiktok, huge/tiktok


def test_another_assets_competitors_are_untouched(clean_b5_tables):
    conn = clean_b5_tables
    seeded = seed_research(conn)
    other_asset = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('other', 'Other', 'test', 'active') RETURNING id"
    ).fetchone()[0]
    other_competitor = conn.execute(
        "INSERT INTO competitors (asset_id, name) VALUES (%s, 'Elsewhere') RETURNING id",
        (other_asset,),
    ).fetchone()[0]
    for i in range(5):
        conn.execute(
            "INSERT INTO competitor_posts "
            "(competitor_id, platform, url, captured_json, posted_at) "
            "VALUES (%s, 'tiktok', %s, %s, %s)",
            (
                other_competitor,
                f"https://www.tiktok.com/@elsewhere/video/{i}",
                '{"views": 1000}',
                SEED_NOW - dt.timedelta(days=i + 1),
            ),
        )

    compute_outlier_scores(conn, seeded.asset_id, now=SEED_NOW, min_n=5)

    assert _score(conn, "https://www.tiktok.com/@elsewhere/video/0") is None
    assert (
        conn.execute(
            "SELECT count(*) FROM competitor_medians WHERE competitor_id = %s",
            (other_competitor,),
        ).fetchone()[0]
        == 0
    )


def _seed_partition(conn, captured_list, platform="instagram"):
    """
    One competitor with hand-written `captured_json` bodies, in window.

    Local to these tests because `seed_research` loads a fixture whose posts
    all carry views -- the exact shape these tests exist to vary.
    """
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('metric-test', 'Metric Test', 'hobby', 'active') "
        "RETURNING id"
    ).fetchone()[0]
    competitor_id = conn.execute(
        "INSERT INTO competitors (asset_id, name, platform_handles) "
        "VALUES (%s, 'Metric Co', '[]'::jsonb) RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    for index, captured in enumerate(captured_list):
        conn.execute(
            "INSERT INTO competitor_posts "
            "(competitor_id, platform, url, captured_json, posted_at, scraped_at) "
            "VALUES (%s, %s, %s, %s, now() - interval '2 days', now())",
            (competitor_id, platform, f"https://example.test/{index}",
             json.dumps(captured)),
        )
    return asset_id

# ---------------------------------------------------------------------------
# Which metric a partition is scored on
# ---------------------------------------------------------------------------


def test_views_wins_when_every_post_has_them():
    """
    Views first because it is the closest thing to REACH these sources expose,
    and reach is what criterion 4's "breakout" means. Engagement is a real
    measurement of a different thing, not a proxy for this one.
    """
    assert resolve_partition_metric([{"views"}, {"views", "engagement"}]) == (
        "views",
        None,
    )


def test_engagement_is_used_when_the_source_cannot_report_views():
    """
    Instagram's `business_discovery` edge exposes `like_count` and
    `comments_count` and NOTHING about reach, impressions or plays. Before
    this, the first 175 competitor posts this system ever held scored zero
    partitions -- every row skipped as "views missing", correctly, with the
    outlier machinery idle on a full table.
    """
    assert resolve_partition_metric([{"engagement"}, {"engagement"}]) == (
        "engagement",
        None,
    )


def test_a_partition_whose_posts_share_no_metric_REFUSES(clean_b5_tables):
    """
    UNANIMITY, not majority, and not "score the subset that agrees". A median
    over a mixture of units is not a median of anything, and it would be a
    float with decimal places indistinguishable on sight from an honest one --
    the "fabricated denominator" this module's header names, one level down.

    Dropping the rows that disagree is equally wrong: the denominator would
    then be computed from a different population than the numerators, and
    nothing downstream could tell.
    """
    metric, reason = resolve_partition_metric([{"views"}, {"engagement"}])
    assert metric is None
    assert reason == "no_metric_common_to_every_post"


def test_a_mixed_partition_scores_NOTHING_rather_than_its_agreeing_subset(
    clean_b5_tables,
):
    """The refusal, end to end, against the database."""
    conn = clean_b5_tables
    asset_id = _seed_partition(
        conn, [{"views": 100}, {"engagement": 50}, {"views": 300}]
    )
    result = compute_outlier_scores(conn, asset_id, min_n=1)

    scores = conn.execute(
        "SELECT outlier_score FROM competitor_posts ORDER BY id"
    ).fetchall()
    assert all(row[0] is None for row in scores), (
        "a partition with two units scored anyway"
    )
    assert result.skipped_posts == 3, (
        "a mixed partition's posts must be counted as skipped, not "
        "silently dropped from the run's own accounting"
    )


def test_the_metric_is_recorded_on_the_median_row(clean_b5_tables):
    """
    A 3.0 is only readable as "3x WHAT" if the row says which. Without this
    column an engagement outlier and a view outlier are the same number in the
    same place, and the difference is a claim about the world.
    """
    conn = clean_b5_tables
    asset_id = _seed_partition(
        conn, [{"engagement": 10}, {"engagement": 20}, {"engagement": 30}]
    )
    compute_outlier_scores(conn, asset_id, min_n=1)

    metric, median = conn.execute(
        "SELECT metric, median_value FROM competitor_medians "
        " WHERE platform = 'instagram'"
    ).fetchone()
    assert metric == "engagement"
    assert median == 20.0


def test_an_engagement_partition_produces_real_scores(clean_b5_tables):
    """The point of the whole change: Instagram posts get outlier scores."""
    conn = clean_b5_tables
    asset_id = _seed_partition(
        conn, [{"engagement": 10}, {"engagement": 10}, {"engagement": 90}]
    )
    compute_outlier_scores(conn, asset_id, min_n=1)

    scores = sorted(
        row[0]
        for row in conn.execute(
            "SELECT outlier_score FROM competitor_posts"
        ).fetchall()
    )
    assert scores[-1] == pytest.approx(9.0), "90 against a median of 10"
    assert scores[0] == pytest.approx(1.0)


def test_rows_written_before_the_metric_column_still_read_as_views():
    """
    The column defaults to 'views' so every row written before 2026-09-16 keeps
    the meaning it was written with. A default that silently rescored history
    would be the migration doing violence to the data it exists to preserve.
    """
    assert METRIC_PREFERENCE[0] == "views"
