"""
The link's first comment, checked after publish (2026-10-30), and the caption
line that tells readers where the link is.

Found live: ClickBid's Facebook posts from 2026-10-28 were published WITH
`firstComment` and none had a comment, while their Instagram twins did; and no
ClickBid caption said where the link was. No network, no database here.
"""

from __future__ import annotations

import json

import httpx
import pytest

from community import first_comment_check as check
from community.zernio_comments import ZernioOwnPostComments
from connectors.zernio_client import API_KEY_ENTRY, ZernioPublisher
from generation.attribution import caption_with_comment_pointer, load_attribution_config

COMMENT = "Play Now: https://clickbid.io?utm_content=16fb2950"


# ---------------------------------------------------------------------------
# The caption pointer
# ---------------------------------------------------------------------------


def test_clickbid_declares_a_pointer_naming_the_first_comment():
    pointer = load_attribution_config("clickbid").comment_pointer
    assert pointer and "first comment" in pointer and "clickbid.io" in pointer


def test_the_pointer_goes_in_once_and_before_the_hashtags():
    caption = "Cash out to PayPal.\n\nMade with AI.\n\n#rewards #games"
    out = caption_with_comment_pointer("clickbid", caption, COMMENT)
    pointer = load_attribution_config("clickbid").comment_pointer
    assert out.count(pointer) == 1
    assert out.index(pointer) < out.index("#rewards")
    assert "made with ai" in out.casefold()
    assert caption_with_comment_pointer("clickbid", out, COMMENT) == out


def test_a_caption_still_carrying_the_link_gets_no_second_pointer():
    caption = f"Cash out.\n\nMade with AI.\n\n{COMMENT}"
    assert caption_with_comment_pointer("clickbid", caption, COMMENT) == caption


def test_an_asset_without_a_pointer_is_untouched():
    caption = "A calm hand.\n\nMade with AI."
    assert caption_with_comment_pointer("ginrummysuper", caption, "Play Now: https://x/g/1") == caption


# ---------------------------------------------------------------------------
# The adapter's three calls, over httpx.MockTransport
# ---------------------------------------------------------------------------


class _Row:
    def __init__(self, row):
        self._row = row

    def fetchone(self):
        return self._row


class _OneRowConn:
    def execute(self, sql, params=None):
        return _Row(("facebook", "zpost1", "acct-8"))


@pytest.fixture
def _secret(monkeypatch):
    monkeypatch.setattr(
        "connectors.zernio_client.get_secret",
        lambda name: "zk_test" if name == API_KEY_ENTRY else None,
    )


def _adapter(handler):
    transport = httpx.MockTransport(handler)
    return ZernioOwnPostComments(
        _OneRowConn(),
        publisher_factory=lambda account_id, platform: ZernioPublisher(
            account_id=account_id, platform=platform, transport=transport
        ),
    )


def test_the_adapter_reads_the_sent_comment_and_our_own_comments(_secret):
    def handler(request):
        if request.url.path.endswith("/v1/posts/zpost1"):
            return httpx.Response(200, json={"post": {"platforms": [
                {"platform": "facebook", "platformSpecificData": {"firstComment": COMMENT}}]}})
        return httpx.Response(200, json={"comments": [
            {"id": "a", "message": COMMENT, "from": {"isOwner": True}},
            {"id": "b", "message": "nice", "from": {"isOwner": False}}]})

    adapter = _adapter(handler)
    assert adapter.sent_first_comment(publication_id=495) == COMMENT
    assert adapter.own_comment_bodies(publication_id=495) == [COMMENT]


def test_the_backfill_is_a_top_level_comment_with_a_stable_key(_secret):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"status": "success"})

    _adapter(handler).comment_on_own_post(publication_id=495, text=COMMENT)
    (request,) = seen
    assert request.method == "POST" and request.url.path.endswith("/v1/inbox/comments/zpost1")
    assert json.loads(request.content) == {"accountId": "acct-8", "message": COMMENT}
    assert request.headers["Idempotency-Key"] == "first-comment-495"


# ---------------------------------------------------------------------------
# The sweep's outcomes
# ---------------------------------------------------------------------------


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


class _SweepConn:
    def __init__(self, rows):
        self.rows = rows
        self.events = []

    def execute(self, sql, params=None):
        if sql.lstrip().startswith("INSERT INTO events"):
            self.events.append((params[0], json.loads(params[1])))
            return _Result([])
        return _Result(self.rows)


class _Transport:
    def __init__(self, sent, ours, fail=False):
        self.sent, self.ours, self.fail = sent, ours, fail
        self.posted = []

    def sent_first_comment(self, *, publication_id):
        if self.fail:
            raise RuntimeError("boom")
        return self.sent

    def own_comment_bodies(self, *, publication_id):
        return self.ours

    def comment_on_own_post(self, *, publication_id, text):
        self.posted.append((publication_id, text))


@pytest.mark.parametrize(
    ("sent", "ours", "backfilled_before", "outcome", "posts"),
    [
        (None, [], False, "none_sent", 0),
        (COMMENT, [COMMENT], False, "present", 0),
        (COMMENT, [], False, "backfilled", 1),
        (COMMENT, [], True, "still_missing", 0),
    ],
)
def test_each_outcome(sent, ours, backfilled_before, outcome, posts):
    conn = _SweepConn([(495, backfilled_before)])
    transport = _Transport(sent, ours)
    assert check.ensure_first_comments(conn, transport) == {outcome: 1}
    assert len(transport.posted) == posts
    assert conn.events == [(check.EVENT, {"publication_id": 495, "outcome": outcome})]


def test_a_failure_is_recorded_and_the_sweep_goes_on():
    conn = _SweepConn([(1, False), (2, False)])
    assert check.ensure_first_comments(conn, _Transport(None, [], fail=True)) == {"check_failed": 2}
    assert [e[1]["outcome"] for e in conn.events] == ["check_failed", "check_failed"]


def test_a_failed_check_is_retried_then_left_alone():
    assert "check_failed" not in check.TERMINAL
    assert check.MAX_FAILED_CHECKS == 2


def test_still_missing_and_backfilled_are_kept_apart():
    """A retried comment that vanished again was REMOVED, not dropped: it must
    stop, not be posted every tick forever."""
    assert "still_missing" in check.TERMINAL
    assert "backfilled" not in check.TERMINAL
