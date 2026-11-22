"""
Per-post metrics first, per-day account totals only as the fallback (2026-11-22).

The per-day read credited every post of a day with the whole day's total (GRS IG
2026-11-14: three posts recorded reach 57; their own reach was 15, 26, 19), so the
learning loop could not tell same-day posts apart. What must hold: a synced
per-post block wins; anything the per-post read cannot answer falls through to the
per-day read; a rate limit still stops the cycle.
"""

from __future__ import annotations

import datetime as dt

import httpx
import pytest

from connectors.zernio_client import API_KEY_ENTRY, RateLimited, ZernioPublisher

DAY = dt.date(2026, 11, 14)
DAILY = {"dailyData": [{"date": "2026-11-14", "platformMetrics": {"instagram": {"reach": 57, "postCount": 3}}}]}


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setattr("connectors.zernio_client.get_secret",
                        lambda name: "k" if name == API_KEY_ENTRY else None)


SINGLE = {"dailyData": [{"date": "2026-11-14", "platformMetrics": {"instagram": {"reach": 57, "postCount": 1}}}]}


def _client(per_post_status, per_post_body, seen=None, daily=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request.url.path)
        if request.url.path.endswith("/daily-metrics"):
            return httpx.Response(200, json=daily or SINGLE)
        return httpx.Response(per_post_status, json=per_post_body)
    return ZernioPublisher(account_id="acct", platform="instagram", transport=httpx.MockTransport(handler))


def test_a_synced_per_post_block_wins_over_the_day_total():
    body = {"syncStatus": "synced", "analytics": {"reach": 99},
            "platformAnalytics": [{"platform": "instagram", "syncStatus": "synced", "analytics": {"reach": 15}}]}
    r = _client(200, body).get_analytics_for_day(DAY, "p1")
    assert r.payload == {"reach": 15} and not r.pending


def test_a_pending_per_post_read_falls_back_to_a_single_post_day():
    body = {"syncStatus": "pending", "analytics": None, "message": "syncing"}
    r = _client(202, body).get_analytics_for_day(DAY, "p1")
    assert r.payload == {"reach": 57, "postCount": 1} and not r.pending


def test_a_shared_day_total_is_never_written_as_one_posts_reading():
    """The rescore's leak: a multi-post day's SUM must come back pending, not as data."""
    body = {"syncStatus": "pending", "analytics": None}
    r = _client(202, body, daily=DAILY).get_analytics_for_day(DAY, "p1")
    assert r.pending and r.payload == {}


def test_an_all_null_block_is_not_zeros_and_falls_back():
    body = {"syncStatus": "synced", "analytics": {"reach": None, "lastUpdated": "x"}}
    assert _client(200, body).get_analytics_for_day(DAY, "p1").payload["reach"] == 57


def test_a_404_on_the_post_falls_back_rather_than_stopping_collection():
    r = _client(404, {"error": "Post not found"}).get_analytics_for_day(DAY, "p1")
    assert r.payload["reach"] == 57


def test_no_post_id_reads_only_the_day():
    seen: list[str] = []
    _client(200, {}, seen).get_analytics_for_day(DAY, None)
    assert seen == ["/api/v1/analytics/daily-metrics"]


def test_a_rate_limit_on_the_per_post_read_still_stops_the_cycle():
    with pytest.raises(RateLimited):
        _client(429, {"error": "rate limited"}).get_analytics_for_day(DAY, "p1")
