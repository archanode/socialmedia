"""
The reporting surfaces the measurement review found missing or wrong:

  * `link_clicks` was written by `site/api/g.js` and read by NOTHING -- the
    north-star sensor (D-70, migration 020) collecting into a void. It now
    reaches `published_post_rows`, the channel report, and the Posts page,
    bot-excluded everywhere.
  * `channel_performance_rows` reported `max(value)` under the key "reach" --
    masking platform-side downward corrections forever, and asserting reach
    for a number that is VIEWS on TikTok. Now latest-by-collected_at under
    `central_metric_total`.
  * follower counts existed NOWHERE (migration 025 + the collector's manual
    entry path are the fix); `instagram.follows` -- per-post follow
    attribution, collected daily -- surfaced nowhere.
  * the operator's boost rule (24-72h, >=6% flat engagement [M]) had no
    surface at all.

Everything here is a pure read over constructed rows.
"""

from __future__ import annotations

import datetime as dt

import pytest

from metrics import collector
from ops.reporting import (
    BOOST_CANDIDATE_MIN_ENGAGEMENT_RATE,
    boost_candidate_rows,
    channel_performance_rows,
    published_post_rows,
)

@pytest.fixture()
def db(clean_b5_tables):
    return clean_b5_tables


def _asset(conn, slug="surface-asset"):
    return conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, 'active') "
        "ON CONFLICT (slug) DO UPDATE SET name = EXCLUDED.name RETURNING id",
        (slug, "Surface Asset"),
    ).fetchone()[0]


def _channel(conn, asset_id, platform="instagram", handle="@surface"):
    return conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, %s, %s, 'active') RETURNING id",
        (asset_id, platform, handle),
    ).fetchone()[0]


def _publication(conn, asset_id, channel_id, *, hours_ago, key):
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image', 'published') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    publication_id = conn.execute(
        "INSERT INTO publications "
        "(content_item_id, channel_id, idempotency_key, platform_post_id, "
        " ai_disclosed, status, published_at) "
        "VALUES (%s, %s, %s, %s, true, 'published', "
        "        now() - make_interval(hours => %s)) RETURNING id",
        (item_id, channel_id, key, f"post-{key}", hours_ago),
    ).fetchone()[0]
    uuid = conn.execute(
        "SELECT uuid::text FROM content_items WHERE id = %s", (item_id,)
    ).fetchone()[0]
    return publication_id, uuid


def _reading(conn, publication_id, metric_name, value, *, hours_ago=0):
    conn.execute(
        "INSERT INTO metrics_timeseries (publication_id, metric_name, value, "
        "collected_at) VALUES (%s, %s, %s, now() - make_interval(hours => %s))",
        (publication_id, metric_name, value, hours_ago),
    )


def _click(conn, uuid, *, family, hours_ago=1):
    conn.execute(
        "INSERT INTO link_clicks (post_uuid, destination, user_agent_family, "
        "clicked_at) VALUES (%s, 'android', %s, now() - make_interval(hours => %s))",
        (uuid, family, hours_ago),
    )


# ---------------------------------------------------------------------------
# latest-by-collected_at, not max()
# ---------------------------------------------------------------------------


def test_a_platform_side_downward_correction_is_believed_not_masked(db):
    """
    Meta reconciles reach and networks claw back fraudulent views -- a LATER,
    SMALLER reading is the platform correcting itself. `max(value)` believed
    the retracted number forever; latest-by-collected_at believes the
    platform's current answer, which is the only defensible read of a series
    whose provider owns the truth.
    """
    asset = _asset(db)
    channel = _channel(db, asset)
    pub, _uuid = _publication(db, asset, channel, hours_ago=200, key="corrected")
    _reading(db, pub, "instagram.reach", 500.0, hours_ago=100)
    _reading(db, pub, "instagram.reach", 400.0, hours_ago=1)  # the correction

    rows = channel_performance_rows(db)
    row = next(r for r in rows if r["channel_id"] == channel)
    assert row["central_metric_total"] == 400.0, (
        f"{row['central_metric_total']}: a max() here is a report refusing to "
        f"believe corrections"
    )
    # The renamed key, and no stale alias left behind for templates to read.
    assert "reach" not in row


# ---------------------------------------------------------------------------
# clicks: read at last, bot-excluded at every surface
# ---------------------------------------------------------------------------


def test_clicks_reach_the_posts_report_bot_excluded(db):
    asset = _asset(db)
    channel = _channel(db, asset)
    pub, uuid = _publication(db, asset, channel, hours_ago=48, key="clicked")
    _click(db, uuid, family="android")
    _click(db, uuid, family="ios")
    _click(db, uuid, family="bot")  # Meta fetching its own preview

    rows = published_post_rows(db, asset_id=asset)
    row = next(r for r in rows if r["id"] == pub)
    assert row["clicks"] == 2, (
        f"clicks={row['clicks']}: the unfurler's fetch is recorded as 'bot' "
        f"by g.js precisely so this read can leave it out"
    )


def test_channel_clicks_totals_split_all_time_from_seven_days(db):
    asset = _asset(db)
    channel = _channel(db, asset)
    _pub, uuid = _publication(db, asset, channel, hours_ago=24 * 20, key="older")
    _click(db, uuid, family="android", hours_ago=24 * 10)  # outside 7d
    _click(db, uuid, family="ios", hours_ago=2)            # inside 7d
    _click(db, uuid, family="bot", hours_ago=2)            # never counted

    rows = channel_performance_rows(db)
    row = next(r for r in rows if r["channel_id"] == channel)
    assert row["clicks_total"] == 2
    assert row["clicks_7d"] == 1


def test_a_channel_with_no_clicks_reads_zero_not_none(db):
    """
    Unlike a metric reading, an absent click row IS the measurement: the
    redirector records every human click, so zero rows means zero humans
    clicked, and rendering a dash would hide the one honest cold-start
    number the operator most needs to see.
    """
    asset = _asset(db)
    channel = _channel(db, asset)
    _publication(db, asset, channel, hours_ago=48, key="unclicked")

    row = next(
        r for r in channel_performance_rows(db) if r["channel_id"] == channel
    )
    assert row["clicks_total"] == 0
    assert row["clicks_7d"] == 0


# ---------------------------------------------------------------------------
# engagement decomposition on the Posts report (read-time, latest readings)
# ---------------------------------------------------------------------------


def test_the_posts_report_derives_the_decomposition_from_raw_rows(db):
    asset = _asset(db)
    channel = _channel(db, asset)
    pub, uuid = _publication(db, asset, channel, hours_ago=48, key="decomposed")
    _reading(db, pub, "instagram.reach", 1000.0)
    _reading(db, pub, "instagram.likes", 30.0)
    _reading(db, pub, "instagram.comments", 10.0)
    _reading(db, pub, "instagram.shares", 5.0)
    _reading(db, pub, "instagram.saves", 5.0)
    _reading(db, pub, "instagram.follows", 3.0)
    _reading(db, pub, "instagram.ig_reels_avg_watch_time", 7.5)
    _click(db, uuid, family="android")
    # The provider's `comments` (10) counts our own link comment, so it is
    # never engagement; AUDIENCE comments come from `own_post_comments`, the
    # scorer's rule (engagement audit 2026-10-30).
    for n in range(10):
        db.execute(
            "INSERT INTO own_post_comments (publication_id, platform_comment_id, body) "
            "VALUES (%s, %s, 'nice')",
            (pub, f"c{n}"),
        )

    row = next(r for r in published_post_rows(db, asset_id=asset) if r["id"] == pub)
    assert row["reach"] == 1000.0
    assert row["engagement_rate"] == 0.05  # (30 likes + 10 audience + 5 + 5)/1000
    assert row["engagement_basis"] == "reach"
    assert row["shares_rate"] == 0.005
    assert row["saves_rate"] == 0.005
    assert row["ctr"] == 1 / 1000.0
    assert row["follows"] == 3.0
    assert row["watch_time"] == 7.5


def test_an_unmeasured_post_renders_absences_not_zeros(db):
    asset = _asset(db)
    channel = _channel(db, asset)
    pub, _uuid = _publication(db, asset, channel, hours_ago=2, key="unmeasured")

    row = next(r for r in published_post_rows(db, asset_id=asset) if r["id"] == pub)
    assert row["reach"] is None
    assert row["engagement_rate"] is None
    assert row["engagement_basis"] is None
    assert row["shares_rate"] is None
    assert row["ctr"] is None
    assert row["clicks"] == 0  # the one honest zero -- see the clicks tests


# ---------------------------------------------------------------------------
# follower counts (migration 025) -- the sensor that did not exist
# ---------------------------------------------------------------------------


def test_a_recorded_follower_count_reaches_the_channel_report(db):
    asset = _asset(db)
    channel = _channel(db, asset)

    collector.record_follower_count(db, channel, 1200)
    collector.record_follower_count(db, channel, 1350)  # later observation

    row = next(
        r for r in channel_performance_rows(db) if r["channel_id"] == channel
    )
    assert row["followers"] == 1350, "the latest observation is the belief"
    assert row["followers_recorded_at"] is not None

    history = db.execute(
        "SELECT count, source FROM follower_counts WHERE channel_id = %s "
        "ORDER BY id",
        (channel,),
    ).fetchall()
    assert [(int(r[0]), r[1]) for r in history] == [
        (1200, "manual"),
        (1350, "manual"),
    ], "append-only: a correction is a new row, and the history survives"


def test_a_channel_never_measured_reads_none_not_zero(db):
    asset = _asset(db)
    channel = _channel(db, asset)
    row = next(
        r for r in channel_performance_rows(db) if r["channel_id"] == channel
    )
    assert row["followers"] is None, (
        "'never recorded' and 'zero followers' are opposite pieces of news"
    )


@pytest.mark.parametrize("bad", [-1, 2.5, True, "1200"])
def test_a_non_count_is_refused_before_any_sql(db, bad):
    asset = _asset(db)
    channel = _channel(db, asset)
    with pytest.raises(ValueError):
        collector.record_follower_count(db, channel, bad)
    assert db.execute("SELECT count(*) FROM follower_counts").fetchone()[0] == 0


def test_an_unregistered_channel_is_refused(db):
    with pytest.raises(LookupError):
        collector.record_follower_count(db, 999_999, 10)


def test_the_source_vocabulary_is_closed(db):
    asset = _asset(db)
    channel = _channel(db, asset)
    with pytest.raises(ValueError):
        collector.record_follower_count(db, channel, 10, source="scraped")


# ---------------------------------------------------------------------------
# boost candidates (operator-directed; REQ-004-legal early READ)
# ---------------------------------------------------------------------------


def _boostable(db, asset, channel, *, hours_ago, reach, likes, key):
    pub, _uuid = _publication(db, asset, channel, hours_ago=hours_ago, key=key)
    _reading(db, pub, "instagram.reach", reach)
    _reading(db, pub, "instagram.likes", likes)
    return pub


def test_only_the_window_and_the_bar_select_a_candidate(db):
    """
    The operator's rule and nothing else: 24-72h old AND flat engagement at
    or above the [M] 6% threshold. Too young is out (the guide's window, and
    a post still in Meta's own early distribution), too old is out (the boost
    moment has passed), below the bar is out, and a post with no denominator
    CANNOT clear a bar expressed as a rate.
    """
    asset = _asset(db)
    channel = _channel(db, asset)

    candidate = _boostable(
        db, asset, channel, hours_ago=48, reach=1000, likes=70, key="hot-48h"
    )
    _boostable(db, asset, channel, hours_ago=48, reach=1000, likes=30, key="cool-48h")
    _boostable(db, asset, channel, hours_ago=10, reach=1000, likes=200, key="too-young")
    _boostable(db, asset, channel, hours_ago=100, reach=1000, likes=200, key="too-old")
    _publication(db, asset, channel, hours_ago=48, key="unmeasured-48h")

    rows = boost_candidate_rows(db, asset_id=asset)
    assert [r["publication_id"] for r in rows] == [candidate]
    only = rows[0]
    assert only["engagement_rate"] == 0.07
    assert only["threshold"] == BOOST_CANDIDATE_MIN_ENGAGEMENT_RATE


def test_exactly_the_bar_clears_the_bar(db):
    """'Clears 6%' includes 6.000% -- a silent > would be a different rule."""
    asset = _asset(db)
    channel = _channel(db, asset)
    pub = _boostable(
        db, asset, channel, hours_ago=48, reach=1000, likes=60, key="exactly-6"
    )
    assert [r["publication_id"] for r in boost_candidate_rows(db)] == [pub]


def test_a_tiktok_post_is_never_a_boost_candidate(db):
    """
    The threshold comes from a FACEBOOK growth guide and the action lives in
    Meta Ads Manager; stretching the [M] number across TikTok would be the
    evidence-discipline failure with a coat of paint.
    """
    asset = _asset(db)
    channel = _channel(db, asset, platform="tiktok", handle="@surface_tt")
    pub, _uuid = _publication(db, asset, channel, hours_ago=48, key="tt-hot")
    _reading(db, pub, "tiktok.views", 1000.0)
    _reading(db, pub, "tiktok.reach", 1000.0)
    _reading(db, pub, "tiktok.likes", 200.0)

    assert boost_candidate_rows(db) == []
