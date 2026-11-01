"""
The live comment transport (`community/zernio_comments.py`), over
`httpx.MockTransport`. No network, no database: the publication lookup is a
stub connection returning the row the adapter would read.

Response shapes are the ones observed live on 2026-10-30
(`GET /v1/inbox/comments/{postId}`), including the system's own first comment
with `from.isOwner: true` that every post carries.
"""

from __future__ import annotations

import datetime as dt
import json

import httpx
import pytest

from community.ports import CommentsPort, CommentsSourceUnavailable
from community.zernio_comments import ZernioOwnPostComments
from connectors.ports import PlatformError
from connectors.zernio_client import API_KEY_ENTRY, ZernioPublisher

FAKE_KEY = "zk_test_comments"


class _Row:
    def __init__(self, row):
        self._row = row

    def fetchone(self):
        return self._row


class _Conn:
    def __init__(self, row=("instagram", "zpost123", "acct-9")):
        self.row = row

    def execute(self, sql, params=None):
        return _Row(self.row)


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setattr(
        "connectors.zernio_client.get_secret",
        lambda name: FAKE_KEY if name == API_KEY_ENTRY else None,
    )


def _adapter(handler, conn=None):
    transport = httpx.MockTransport(handler)

    def factory(account_id, platform):
        return ZernioPublisher(account_id=account_id, platform=platform, transport=transport)

    return ZernioOwnPostComments(conn or _Conn(), publisher_factory=factory)


OBSERVED = {
    "status": "success",
    "comments": [
        {
            "id": "own1",
            "message": "Play Now: https://wordmatch.sng.link/x",
            "createdTime": "2026-10-27T23:13:32+0000",
            "from": {"id": "page", "isOwner": True},
        },
        {
            "id": "c1",
            "message": "Definitely coffee!",
            "createdTime": "2026-10-28T10:00:00+0000",
            "from": {"id": "u1", "isOwner": False},
        },
        {
            "id": "c0",
            "message": "older",
            "createdTime": "2026-10-26T10:00:00+0000",
            "from": {"id": "u2", "isOwner": False},
        },
    ],
    "pagination": {"hasMore": False},
}


def test_it_satisfies_the_comments_port():
    assert isinstance(_adapter(lambda r: httpx.Response(200, json={})), CommentsPort)


def test_lists_audience_comments_and_drops_our_own():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        return httpx.Response(200, json=OBSERVED)

    got = _adapter(handler).list_comments_on_own_post(
        publication_id=7, platform_post_id="ignored", since=None
    )
    assert [c.platform_comment_id for c in got] == ["c1", "c0"]
    assert got[0].body == "Definitely coffee!"
    assert got[0].commented_at == dt.datetime(2026, 10, 28, 10, tzinfo=dt.timezone.utc)
    # The post id and account come from OUR rows, never from the caller.
    assert "/v1/inbox/comments/zpost123" in seen["url"]
    assert "accountId=acct-9" in seen["url"]
    assert FAKE_KEY not in seen["url"]


def test_since_skips_comments_already_seen():
    got = _adapter(lambda r: httpx.Response(200, json=OBSERVED)).list_comments_on_own_post(
        publication_id=7,
        platform_post_id="x",
        since=dt.datetime(2026, 10, 27, tzinfo=dt.timezone.utc),
    )
    assert [c.platform_comment_id for c in got] == ["c1"]


def test_a_failed_read_is_an_outage_not_an_empty_list():
    with pytest.raises(CommentsSourceUnavailable):
        _adapter(lambda r: httpx.Response(500, json={"error": "boom"})).list_comments_on_own_post(
            publication_id=7, platform_post_id="x", since=None
        )


def test_a_publication_without_an_account_is_an_outage():
    adapter = _adapter(lambda r: httpx.Response(200, json=OBSERVED), conn=_Conn(row=None))
    with pytest.raises(CommentsSourceUnavailable):
        adapter.list_comments_on_own_post(publication_id=7, platform_post_id="x", since=None)


def test_reply_posts_to_our_post_with_an_idempotency_key():
    seen = {}

    def handler(request):
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        seen["key"] = request.headers.get("Idempotency-Key")
        return httpx.Response(200, json={"success": True, "data": {"commentId": "r1"}})

    _adapter(handler).reply_to_comment_on_own_post(
        publication_id=7, platform_comment_id="c1", text="Coffee it is!"
    )
    assert seen["method"] == "POST"
    assert seen["url"].endswith("/v1/inbox/comments/zpost123")
    assert seen["body"] == {"accountId": "acct-9", "message": "Coffee it is!", "commentId": "c1"}
    assert seen["key"] == "reply-7-c1"


def test_a_failed_reply_raises_platform_error_so_ingest_never_retries_it():
    with pytest.raises(PlatformError):
        _adapter(lambda r: httpx.Response(400, json={"error": "nope"})).reply_to_comment_on_own_post(
            publication_id=7, platform_comment_id="c1", text="hi"
        )


# ---------------------------------------------------------------------------
# Follower counts from the bridge (`metrics.collector.collect_follower_counts`)
# ---------------------------------------------------------------------------


class _FollowerConn:
    """Stub: two channels, one already read today; records the inserts."""

    def __init__(self, now):
        self.now = now
        self.inserted = []

    def execute(self, sql, params=None):
        if sql.lstrip().startswith("SELECT acc.credential_ref"):
            return _Rows(
                [
                    ("acct-fb", 5, None),
                    ("acct-ig", 4, self.now - dt.timedelta(hours=2)),
                ]
            )
        if sql.lstrip().startswith("SELECT 1 FROM channels"):
            return _Row((1,))
        if sql.lstrip().startswith("INSERT INTO follower_counts"):
            self.inserted.append(params)
            return _Row((len(self.inserted),))
        return _Row(None)


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


def test_follower_counts_are_recorded_once_a_day_per_channel(monkeypatch):
    from metrics import collector

    monkeypatch.setattr(collector, "log_event", lambda *a, **k: None)
    now = dt.datetime(2026, 10, 30, 12, tzinfo=dt.timezone.utc)
    conn = _FollowerConn(now)
    accounts = [
        {"_id": "acct-fb", "followersCount": 34845},
        {"_id": "acct-ig", "followersCount": 1923},  # read 2h ago: not due
        {"_id": "someone-else", "followersCount": 30},  # not one of ours
    ]
    written = collector.collect_follower_counts(conn, lambda: accounts, now=now)
    assert written == 1
    assert conn.inserted == [(5, 34845, now, collector.FOLLOWER_SOURCE_BRIDGE)]


def test_an_absent_follower_count_is_not_zero(monkeypatch):
    from metrics import collector

    monkeypatch.setattr(collector, "log_event", lambda *a, **k: None)
    now = dt.datetime(2026, 10, 30, 12, tzinfo=dt.timezone.utc)
    conn = _FollowerConn(now)
    assert collector.collect_follower_counts(conn, lambda: [{"_id": "acct-fb"}], now=now) == 0
    assert conn.inserted == []


# ---------------------------------------------------------------------------
# Publish idempotency (2026-10-30: eleven publishes lost to 30s timeouts)
# ---------------------------------------------------------------------------


def test_publish_sends_a_stable_idempotency_key_and_a_longer_timeout():
    from connectors import zernio_client

    keys = []

    def handler(request):
        keys.append(request.headers.get("Idempotency-Key"))
        return httpx.Response(200, json={"post": {"_id": "zp1"}})

    client = ZernioPublisher(
        account_id="acct-9", platform="instagram", transport=httpx.MockTransport(handler)
    )
    info = {"isAiGenerated": True}
    client.publish(11, 4, "https://example.com/a.jpg", info)
    client.publish(11, 4, "https://example.com/a.jpg", info)
    client.publish(11, 4, "https://example.com/a.jpg", {**info, "firstComment": "x"})
    # Same item, channel and body -> same key (Zernio replays, never re-posts);
    # a different body -> a different key (Zernio would 422 a reused one).
    assert keys[0] == keys[1] and keys[0].startswith("media-11-4-")
    assert keys[2] != keys[0]
    assert zernio_client.PUBLISH_TIMEOUT_SECONDS > zernio_client.TIMEOUT_SECONDS
