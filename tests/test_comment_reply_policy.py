"""
The editorial screen and the go-live config getters -- Stage 1.5, in isolation.

The ingest tests (`test_community_ingest.py`) prove the gates in the running
loop. This file proves the two pieces under them: the deterministic screen
decides who we may auto-answer, and the getters fail CLOSED toward silence when
the operator has set nothing.
"""

from __future__ import annotations

import pytest

import config.settings as settings
from community.reply_policy import BLOCKLIST_TERMS, screen_comment


# ---------------------------------------------------------------------------
# The screen
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "I want a refund",
        "you charged me twice",
        "my account got hacked",
        "I can't log in anymore",
        "I'm going to sue you",
        "my kid spent money on this",
        "this is gambling and I'm addicted",
        "you STOLE my money",  # case-insensitive
    ],
)
def test_sensitive_comments_are_ineligible(body):
    verdict = screen_comment(body)
    assert verdict.eligible is False
    assert verdict.category == "blocklist"
    assert verdict.matched  # the offending term, for the log


@pytest.mark.parametrize(
    "body",
    [
        "love this game!",
        "how do I join a tournament?",
        "best gin rummy app by far",
        "the animations are so smooth",
        "",  # empty is nothing sensitive
        "   ",
    ],
)
def test_benign_comments_are_eligible(body):
    verdict = screen_comment(body)
    assert verdict.eligible is True
    assert verdict.reason == "eligible"


def test_the_blocklist_anchors_on_whole_words():
    """
    Over-inclusive, but not word-fragment inclusive: 'accountable' must not fire
    on 'account'. A false queue is cheap; firing on every substring would queue
    so much it trains the operator to ignore the queue.
    """
    assert screen_comment("I feel accountable for my wins").eligible is True
    assert screen_comment("lost my account").eligible is False


def test_the_blocklist_is_non_empty_and_covers_each_named_category():
    """Non-vacuity: the four v2 §1.5 categories each have at least one term."""
    joined = " ".join(BLOCKLIST_TERMS)
    assert "refund" in joined  # money
    assert "hacked" in joined  # account loss
    assert "sue" in joined  # abuse / legal
    assert "underage" in joined  # minors


# ---------------------------------------------------------------------------
# The getters fail closed toward silence
# ---------------------------------------------------------------------------


def test_unset_config_means_disabled_dry_run_and_a_bounded_cap(monkeypatch):
    """
    No comment_replies block at all: the kill switch is engaged, the mode is
    dry-run, and the cap is the conservative default -- never unlimited. The
    system never opts itself into sending.
    """
    monkeypatch.setattr(settings, "load_invariants", lambda **_: {})
    assert settings.get_comment_replies_enabled() is False
    assert settings.get_comment_reply_mode() == "dry_run"
    assert settings.get_comment_reply_hourly_cap() == settings.DEFAULT_COMMENT_REPLY_HOURLY_CAP


def test_enabled_requires_the_literal_true(monkeypatch):
    for value in (True, "true", 1, "yes", None):
        monkeypatch.setattr(
            settings, "load_invariants", lambda v=value, **_: {"comment_replies": {"enabled": v}}
        )
        expected = value is True
        assert settings.get_comment_replies_enabled() is expected, value


def test_mode_resolves_anything_but_live_to_dry_run(monkeypatch):
    for value, expected in [
        ("live", "live"),
        ("LIVE", "live"),
        ("dry_run", "dry_run"),
        ("on", "dry_run"),
        (True, "dry_run"),
        (None, "dry_run"),
    ]:
        monkeypatch.setattr(
            settings, "load_invariants", lambda v=value, **_: {"comment_replies": {"mode": v}}
        )
        assert settings.get_comment_reply_mode() == expected, value


def test_a_zero_or_junk_cap_falls_to_the_default_not_unlimited(monkeypatch):
    for value in (0, -5, "lots", None):
        monkeypatch.setattr(
            settings, "load_invariants", lambda v=value, **_: {"comment_replies": {"hourly_cap": v}}
        )
        assert (
            settings.get_comment_reply_hourly_cap()
            == settings.DEFAULT_COMMENT_REPLY_HOURLY_CAP
        ), value


def test_a_positive_cap_is_honoured(monkeypatch):
    monkeypatch.setattr(
        settings, "load_invariants", lambda **_: {"comment_replies": {"hourly_cap": 3}}
    )
    assert settings.get_comment_reply_hourly_cap() == 3
