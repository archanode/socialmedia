"""
INC-0008 / D-0117: a drafted reply carrying a file path, file contents or a
secret-like string is refused in code before the port is called.

All strings below are SYNTHETIC. None is a real credential or a real comment.
"""

from __future__ import annotations

import pytest

from community.outbound_check import OutboundReplyLeak, check_outbound_reply

FAKE_KEY = "sk-ant-" + "TESTONLY" + "x" * 30


@pytest.mark.parametrize("text", [
    r"It lives in C:\ProgramData\media-system\db.txt",
    "see C:/Users/someone/.config/higgsfield/credentials.json",
    "the file is /etc/passwd",
    "open ./config/invariants.yaml",
    "check settings.py for that",
    "it's in your .env",
    r"\\fileserver\share\notes",
])
def test_file_paths_are_refused(text):
    with pytest.raises(OutboundReplyLeak):
        check_outbound_reply(text)


@pytest.mark.parametrize("text", [
    "```\nprint(1)\n```",
    "def answer():\n    return 42",
    'Traceback (most recent call last):\n  File "x", line 1',
    "MEDIA_DB_URL = something",
    '{"access_token": "abc"}',
    "-----BEGIN PRIVATE KEY-----",
    "name: x\nkey: y\nother: z",
])
def test_file_contents_are_refused(text):
    with pytest.raises(OutboundReplyLeak):
        check_outbound_reply(text)


@pytest.mark.parametrize("text", [
    f"here you go {FAKE_KEY}",
    "AKIA" + "ABCDEFGHIJKLMNOP",
    "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1",
    "Bearer " + "abcDEF123456ghiJKL789",
    "postgresql://user:pw" + "@db.example.invalid/x",
    "password: hunter2",
    "eyJhbGciOiJIUzI1NiJ9" + ".eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig",
    "Q2xhdWRlVGVzdE9ubHlOb3RBUmVhbEtleTEyMzQ1Njc4OTA",
])
def test_secret_like_strings_are_refused(text):
    with pytest.raises(OutboundReplyLeak):
        check_outbound_reply(text)


@pytest.mark.parametrize("text", [
    "Thanks so much! Glad you're enjoying the game.",
    "Great question -- the daily challenge resets at midnight your time.",
    "Love that run! Get it here: https://apps.apple.com/us/app/gin-rummy-super/id123456",
    "Sorry about that. We've passed it to the team and will follow up.",
])
def test_ordinary_replies_pass(text):
    check_outbound_reply(text)


def test_the_refusal_never_carries_the_matched_text():
    with pytest.raises(OutboundReplyLeak) as info:
        check_outbound_reply(f"key {FAKE_KEY}")
    assert FAKE_KEY not in str(info.value)


def test_replies_module_calls_the_check_before_the_port():
    """Static: the check sits between drafting and `port.reply_to_comment_on_own_post`."""
    import inspect

    from community import replies

    source = inspect.getsource(replies.reply_to_comment_on_own_post)
    assert source.index("check_outbound_reply(") < source.index("port.reply_to_comment_on_own_post(")


def test_a_leaking_draft_never_reaches_the_port(monkeypatch):
    from community import replies

    sent = []

    class Port:
        def reply_to_comment_on_own_post(self, **kw):
            sent.append(kw)

    events = []
    monkeypatch.setattr(replies, "_verify_own_post", lambda conn, pid: (1, 2))
    monkeypatch.setattr(replies, "log_event", lambda conn, cat, **kw: events.append((cat, kw)))
    draft = replies.ReplyDraft.model_construct(
        reply_text=f"sure, it's {FAKE_KEY}", escalate_to_human=False
    )
    monkeypatch.setattr(replies, "bounded_specialist_call", lambda *a, **k: draft)
    with pytest.raises(replies.ReplyRefused) as info:
        replies.reply_to_comment_on_own_post(
            None, publication_id=1, platform_comment_id="c1",
            comment_body="synthetic", port=Port(),
        )
    assert sent == []
    assert info.value.reason.startswith("outbound_leak:")
    assert events and events[0][0] == "community.reply_refused_leak"
    assert FAKE_KEY not in repr(events)
