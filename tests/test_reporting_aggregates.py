"""
`ops.reporting.channel_performance_rows`, pinned value by value.

WHY THIS FILE EXISTS. The score-derived columns of this report -- `scored`,
`avg_score`, `best_percentile`, `breakouts` -- were computed by SQL aggregates
over a `LEFT JOIN` against the scores table, and WINDOWS #51 required that join
to move behind `learning.scorecards`' typed accessor. Everything about that
change is invisible on screen: the same four numbers arrive by a different
route, and a reporting regression is the kind nobody notices, because a wrong
average still renders as a plausible average.

So the numbers are pinned FIRST, against the pre-move implementation, and the
same assertions are what the post-move implementation has to satisfy. Written as
literals rather than as a second query: an expectation computed by re-running the
aggregation would agree with it by construction, whichever route it took.

THE FIXTURE IS BUILT TO CONTAIN THE CASES THAT COLLAPSE QUIETLY, because those
are the ones a happy-path seed cannot distinguish:

  * a MEASURED ZERO composite score, which every `x or 0` idiom turns into a
    fabricated zero and every `if x:` filter deletes outright. It is in the
    average below, and the average is wrong without it.
  * a NULL composite score beside it -- "nothing scored this" -- which must not
    become a zero and must not drag the average down.
  * a channel whose only scored post has NULL statistics, so `avg_score` and
    `best_percentile` are `None` rather than `0.0`. Those are opposite claims.
  * a published-but-unmatured post, which counts as published and must NOT count
    as scored (REQ-004).
  * a channel with no publications at all, whose `central_metric_total` is `None` -- "nothing
    was ever collected" -- and not `0`.
  * a second asset, so a per-asset read cannot leak one asset's rows into
    another's counts (REQ-013).
"""

from __future__ import annotations

import pytest

from learning.scoring import CENTRAL_METRIC_BY_PLATFORM
from metrics.collector import MATURATION_DAYS
from ops.reporting import channel_performance_rows


@pytest.fixture()
def db(clean_b5_tables):
    return clean_b5_tables


def _asset(conn, slug, name):
    return conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, 'active') "
        "RETURNING id",
        (slug, name),
    ).fetchone()[0]


def _channel(conn, asset_id, platform, handle):
    return conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, %s, %s, 'active') RETURNING id",
        (asset_id, platform, handle),
    ).fetchone()[0]


def _publication(conn, asset_id, channel_id, *, days_ago, key):
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image', 'published') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    return conn.execute(
        "INSERT INTO publications "
        "(content_item_id, channel_id, idempotency_key, platform_post_id, "
        " ai_disclosed, status, published_at) "
        "VALUES (%s, %s, %s, %s, true, 'published', "
        "        now() - make_interval(days => %s)) RETURNING id",
        (item_id, channel_id, key, f"post-{key}", days_ago),
    ).fetchone()[0]


def _score(conn, publication_id, *, composite, percentile, breakout=False):
    """
    A MATURED score row.

    Seeded with raw SQL rather than through `learning.scorecards.write_post_score`
    on purpose: this file is pinning what the REPORT computes from rows that
    exist, and routing the seed through the writer would couple a reporting
    regression test to the writer's role checks.
    """
    conn.execute(
        "INSERT INTO post_scores "
        "(publication_id, matured_at, percentile_rank, composite_score, breakout) "
        "VALUES (%s, now(), %s, %s, %s)",
        (publication_id, percentile, composite, breakout),
    )


def _reading(conn, publication_id, platform, value):
    conn.execute(
        "INSERT INTO metrics_timeseries (publication_id, metric_name, value) "
        "VALUES (%s, %s, %s)",
        (publication_id, CENTRAL_METRIC_BY_PLATFORM[platform], value),
    )


@pytest.fixture()
def seeded(db):
    """
    Two assets, four channels, and every collapsing case named in the docstring.

    Returns the asset ids so an identity-isolation assertion can name them.
    """
    gold = _asset(db, "gold-asset", "Gold Asset")
    silver = _asset(db, "silver-asset", "Silver Asset")

    # --- Gold, TikTok: the populated channel -------------------------------
    tt = _channel(db, gold, "tiktok", "@gold_tt")
    matured_days = MATURATION_DAYS["tiktok"] + 10
    first = _publication(db, gold, tt, days_ago=matured_days, key="gold-tt-1")
    second = _publication(db, gold, tt, days_ago=matured_days + 5, key="gold-tt-2")
    fresh = _publication(db, gold, tt, days_ago=1, key="gold-tt-3")
    # 0.75 and a MEASURED ZERO. Their average is 0.375; an implementation that
    # drops the zero reports 0.75, which is the same shape of number.
    _score(db, first, composite=0.75, percentile=0.9)
    _score(db, second, composite=0.0, percentile=0.1, breakout=True)
    # `fresh` is inside its window and has no score row at all (REQ-004).
    _reading(db, first, "tiktok", 12345)
    _reading(db, second, "tiktok", 100)
    _reading(db, fresh, "tiktok", 5)

    # --- Gold, Instagram: scored, but every statistic is NULL --------------
    ig = _channel(db, gold, "instagram", "@gold_ig")
    nulls = _publication(
        db, gold, ig, days_ago=MATURATION_DAYS["instagram"] + 2, key="gold-ig-1"
    )
    _score(db, nulls, composite=None, percentile=None)

    # --- Gold, Instagram: a channel that has never published --------------
    _channel(db, gold, "instagram", "@gold_ig_empty")

    # --- Silver: published, never scored ----------------------------------
    silver_tt = _channel(db, silver, "tiktok", "@silver_tt")
    silver_pub = _publication(
        db, silver, silver_tt, days_ago=matured_days, key="silver-tt-1"
    )
    _reading(db, silver_pub, "tiktok", 7)

    return {"gold": gold, "silver": silver}


def _by_handle(rows):
    return {row["handle"]: row for row in rows}


def test_every_channel_aggregate_is_exactly_what_it_was(db, seeded):
    """
    The whole report, value by value. The golden record for WINDOWS #51.

    Every number here was READ OFF the pre-move implementation, not derived from
    the post-move one, which is the only ordering under which this test can
    witness a change of route as a change of answer.
    """
    rows = channel_performance_rows(db)

    # NON-VACUITY FLOOR. Without it every per-channel assertion below is
    # satisfied by a function that returned nothing at all -- and a `.get()`
    # style lookup would then read as "no such channel" rather than as failure.
    assert len(rows) == 4, rows

    by_handle = _by_handle(rows)
    assert set(by_handle) == {
        "@gold_tt",
        "@gold_ig",
        "@gold_ig_empty",
        "@silver_tt",
    }, by_handle

    tt = by_handle["@gold_tt"]
    assert tt["asset_id"] == seeded["gold"]
    assert tt["platform"] == "tiktok"
    assert tt["maturation_days"] == MATURATION_DAYS["tiktok"]
    assert tt["published"] == 3
    assert tt["matured"] == 2
    assert tt["scored"] == 2
    # 0.75 and 0.0. NOT 0.75 -- see the measured-zero note in the module
    # docstring; this single number is the whole reason that row is seeded.
    assert tt["avg_score"] == 0.375
    assert tt["best_percentile"] == 0.9
    assert tt["breakouts"] == 1
    assert tt["central_metric_total"] == 12450.0

    ig = by_handle["@gold_ig"]
    assert ig["published"] == 1
    assert ig["matured"] == 1
    assert ig["scored"] == 1
    # Scored, with nothing measured. `None`, never 0.0: "we scored this and it
    # came out zero" and "nothing scored this" are opposite pieces of news.
    assert ig["avg_score"] is None
    assert ig["best_percentile"] is None
    assert ig["breakouts"] == 0
    assert ig["central_metric_total"] is None

    empty = by_handle["@gold_ig_empty"]
    assert empty["published"] == 0
    assert empty["matured"] == 0
    assert empty["scored"] == 0
    assert empty["avg_score"] is None
    assert empty["best_percentile"] is None
    assert empty["breakouts"] == 0
    assert empty["central_metric_total"] is None

    silver = by_handle["@silver_tt"]
    assert silver["asset_id"] == seeded["silver"]
    assert silver["published"] == 1
    assert silver["matured"] == 1
    # Published and matured, but nothing has scored it. The counts must not
    # borrow Gold's rows -- REQ-013 identity isolation, asserted rather than
    # assumed, because a per-asset read is the shape that can leak.
    assert silver["scored"] == 0
    assert silver["avg_score"] is None
    assert silver["best_percentile"] is None
    assert silver["breakouts"] == 0
    assert silver["central_metric_total"] == 7.0


def test_the_row_order_is_the_one_the_panel_renders(db, seeded):
    """
    ORDER BY platform, handle, channel id -- stable, and relied on upstream.

    `dashboard.routes.performance` groups these rows by asset without sorting
    them again, so the order the report returns IS the order the table renders.
    An unordered read would make the panel reshuffle between refreshes on a page
    whose whole job is to be compared against yesterday's.
    """
    rows = channel_performance_rows(db)
    assert rows, "the report returned no rows to order"
    assert [row["handle"] for row in rows] == [
        "@gold_ig",
        "@gold_ig_empty",
        "@gold_tt",
        "@silver_tt",
    ], [row["handle"] for row in rows]


class CountingConn:
    """
    A connection that answers exactly like the real one and counts statements.

    Copied in shape from `tests/test_dashboard_performance.py` and for its
    reason: wrapping rather than mocking means the SQL still runs against the
    real Postgres and still has to be valid, so this cannot pass by counting
    calls to something that was never going to work.
    """

    def __init__(self, conn):
        self._conn = conn
        self.statements: list[str] = []

    def execute(self, sql, params=None, *args, **kwargs):
        self.statements.append(" ".join(str(sql).split())[:90])
        if params is None:
            return self._conn.execute(sql, *args, **kwargs)
        return self._conn.execute(sql, params, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._conn, name)


@pytest.mark.parametrize("asset_count", [1, 4])
def test_the_score_read_costs_one_round_trip_per_asset_and_no_more(db, asset_count):
    """
    The cost model of the accessor route, counted -- ON A PORTFOLIO THAT HAS
    PUBLISHED SOMETHING.

    THIS TEST EXISTS BECAUSE THE ONE NEXT DOOR CANNOT SEE THIS CASE.
    `test_dashboard_performance.py::test_the_whole_portfolio_costs_two_queries_
    regardless_of_asset_count` still passes and is still right, but it seeds
    assets with channels and NO publications -- and a channel with no
    publications has no scores to fetch, so the accessor is never called and the
    count it pins is blind to the route this report now takes. Leaving that
    unstated would be this project's fifth check that passes while examining
    nothing.

    So the bound is stated instead: ONE statement for the channel report, plus
    ONE accessor call per asset that has published something. Per ASSET is
    forced by `read_matured_post_scores`' signature, which refuses an unscoped
    read because REQ-013's identity isolation is not something a default may
    widen. What this test forbids is the two shapes that would be a genuine
    regression -- a call per CHANNEL or a call per PUBLICATION -- which is why
    each asset below gets three channels and four published posts, and why the
    asset count is parameterised: at N=1, "per asset" and "per channel" and "per
    publication" are indistinguishable.
    """
    for index in range(asset_count):
        asset_id = _asset(db, f"counted-{index}", f"Counted {index}")
        for channel_index in range(3):
            channel_id = _channel(
                db, asset_id, "tiktok", f"@counted_{index}_{channel_index}"
            )
            if channel_index == 2:
                continue  # one channel per asset publishes nothing
            for post_index in range(2):
                _publication(
                    db,
                    asset_id,
                    channel_id,
                    days_ago=MATURATION_DAYS["tiktok"] + 5,
                    key=f"counted-{index}-{channel_index}-{post_index}",
                )

    counting = CountingConn(db)
    rows = channel_performance_rows(counting)

    # NON-VACUITY FLOOR, both directions. "At most N+1 statements" is satisfied
    # perfectly by a function that ran none and returned nothing.
    assert len(rows) == asset_count * 3, rows
    assert sum(row["published"] for row in rows) == asset_count * 4, rows
    assert counting.statements, "no statement was issued at all"

    assert len(counting.statements) == 1 + asset_count, (
        f"{len(counting.statements)} statements for {asset_count} asset(s) with "
        f"{asset_count * 3} channels and {asset_count * 4} published posts; the "
        "report must cost one channel query plus one accessor call per asset:\n  "
        + "\n  ".join(counting.statements)
    )


def test_an_asset_that_has_published_nothing_costs_no_accessor_call(db):
    """
    The cold start -- which is production today -- still costs exactly one query.

    Not an optimisation and not a special case: a publication that does not
    exist cannot have been scored, so asking for this asset's scores could only
    ever return `()`. It is asserted because it is what keeps the dashboard's
    two-query contract true for every state this system has actually been in.
    """
    for index in range(3):
        asset_id = _asset(db, f"cold-{index}", f"Cold {index}")
        _channel(db, asset_id, "instagram", f"@cold_{index}")

    counting = CountingConn(db)
    rows = channel_performance_rows(counting)

    assert len(rows) == 3, rows
    assert all(row["published"] == 0 for row in rows), rows
    assert len(counting.statements) == 1, counting.statements


def test_the_types_are_the_ones_the_template_formats(db, seeded):
    """
    Counts are ints, statistics are floats, and neither is a Decimal.

    Pinned because the aggregation moved out of Postgres, and the natural Python
    rewrite of `avg()` over a `NUMERIC`-shaped mental model returns `Decimal` --
    which renders differently, compares unequal to the float literals above, and
    would be a silent template change. The columns are DOUBLE PRECISION
    (migration 002); float is the honest type for both.
    """
    tt = _by_handle(channel_performance_rows(db))["@gold_tt"]
    for key in ("published", "matured", "scored", "breakouts"):
        assert type(tt[key]) is int, (key, type(tt[key]))
    for key in ("avg_score", "best_percentile", "central_metric_total"):
        assert type(tt[key]) is float, (key, type(tt[key]))
