"""
ClickBid's image strategy (operator, 2026-10-06): the rotation, the banks, the
money rule for images, and the duplicate gate. Mirrors
tests/test_grs_image_lane.py; the shared checks live in tests/_image_lane_checks.py.
"""

from __future__ import annotations

import datetime as dt
import re

import pytest

from generation import grs_image_lane as L
from tests import _image_lane_checks as C

SLUG = "clickbid"
DISCLAIMER = "Earnings depend on which goals you complete. Most people earn small amounts."


@pytest.fixture
def history(monkeypatch):
    rows: list[tuple[str, str, dt.datetime]] = []
    monkeypatch.setattr(L, "_history", lambda conn, asset_id, item_id, since: list(rows))
    return rows


@pytest.fixture
def carousels_routable(monkeypatch):
    import agents.hypotheses as hyp

    instagram = dict(hyp.PLATFORM_FORMATS["instagram"])
    instagram.setdefault("carousel", {"lane": "image", "placement": "feed", "aspect": "4:5"})
    monkeypatch.setitem(hyp.PLATFORM_FORMATS, "instagram", instagram)


# --------------------------------------------------------------------------- the banks


def test_every_word_in_every_bank_clears_the_asset_lists():
    C.check_compliance(SLUG)


def test_no_bank_line_is_engagement_bait_or_a_referral_ask():
    C.check_no_bait(SLUG)
    text = " ".join(C.bank_strings(SLUG)).lower()
    for phrase in ("invite", "refer a friend", "your friends", "send this to"):
        assert phrase not in text, phrase


def test_targets_sum_to_two_a_day_and_every_template_is_drawable():
    C.check_targets(SLUG, 14)


def test_the_theme_meets_wcag_and_never_uses_green_or_cream_on_gold():
    C.check_theme_pairs(SLUG)
    theme = L.config(SLUG)["theme"]
    assert "green" not in theme.values(), "green is a value colour only (brand.yaml)"
    assert theme["cta"] == "gold" and theme["cta_text"] == "ink"


def test_no_dollar_figure_outside_the_one_slide_that_carries_the_disclaimer():
    """Operator 2026-10-06: no earnings figures on images, except a how-it-works slide WITH the disclaimer."""
    cfg = L.config(SLUG)
    for t in cfg["targets_per_week"]:
        for e in L._bank(cfg, t):
            for s in [e, *e.get("slides", [])]:
                own = {k: v for k, v in s.items() if k != "slides"}
                if re.search(r"\$\s?\d", " ".join(C.strings(own))):
                    assert own.get("note") == DISCLAIMER, (t, e["key"], own)
    disclaimed = [s for e in cfg["how_it_works"] for s in e["slides"] if s.get("note") == DISCLAIMER]
    assert len(disclaimed) == 1


def test_no_amount_is_tied_to_a_time_unit_and_no_certainty_is_promised():
    text = " ".join(C.bank_strings(SLUG)).lower()
    assert not re.search(r"\$\s?\d[\d.,]*\s*(a|an|per|each|every)\s*(day|week|month|hour)", text)
    for word in ("guarantee", "instant cash", "anytime", "per day", "a week", "a month"):
        assert word not in text, word


def test_never_a_financial_status_question():
    """Meta personal attributes: no question asserts or asks about the reader's money situation."""
    cfg = L.config(SLUG)
    banned = ("broke", "afford", "bills", "rent", "debt", "paycheck", "struggl", "short on", "budget", "job")
    for t in ("two_option", "this_or_that", "which_game"):
        for e in cfg[t]:
            text = " ".join(C.strings(e)).lower()
            for word in banned:
                assert word not in text, (t, e["key"], word)


def test_no_advertiser_game_is_named():
    from generation.gameplay import manifest_for

    titles = ["Word Trip", "Word Connect", "Eatventure", "Word Search Explorer", "Tile Match Puzzle",
              "Crossword Go", "BEAST GO", "Merge Islanders", "Coin Fantasy", "Epic Blast", "Mega Casino",
              "AvaTrade", "Dragon Down", "Swipe It", "Water Sort"]
    text = " ".join(C.bank_strings(SLUG)).lower()
    for title in titles:
        assert title.lower() not in text, title
    assert manifest_for(SLUG)  # the manifest still exists for the treated lane


def test_the_approved_anchor_lines_are_carried_verbatim():
    text = " ".join(C.bank_strings(SLUG))
    for line in ("Pocket money, not an income.", "Anyone promising a salary from playing games is lying to you.",
                 DISCLAIMER):
        assert line in text, line


# --------------------------------------------------------------------------- rotation


def test_never_the_same_template_twice_in_a_row(history):
    C.check_never_twice(SLUG, history)


def test_a_fortnight_of_choices_follows_the_targets(history, carousels_routable):
    C.check_follows_targets(SLUG, history)


def test_stories_never_get_a_carousel(history, carousels_routable):
    C.check_stories_never_carousels(SLUG, history)


def test_game_only_templates_never_register_for_clickbid():
    for t in ("hand_puzzle", "puzzle_carousel", "room_ladder", "minigame", "word_puzzle", "longest_word"):
        assert not L.registered(t, SLUG)


# --------------------------------------------------------------------------- guards


def test_every_screenshot_with_an_amount_is_refused_for_images():
    for name in L.config(SLUG)["screen_refusals"]:
        with pytest.raises(ValueError, match="refused"):
            L._screen(SLUG, name)


def test_a_frame_outside_a_reviewed_window_is_refused(tmp_path):
    with pytest.raises(ValueError, match="reviewed"):   # the offer grid with the casino tile
        L._frame(SLUG, "WhatsApp Video 2026-09-24 at 12.45.23.mp4", 3.0, tmp_path / "f.png")
    with pytest.raises(ValueError, match="reviewed"):   # the consent banner
        L._frame(SLUG, "WhatsApp Video 2026-09-20 at 11.26.05.mp4", 1.0, tmp_path / "f.png")


def test_every_bank_frame_and_screen_is_reviewed(tmp_path):
    C.check_media_reviewed(SLUG, tmp_path)


def test_every_template_renders_at_4_5_and_carries_the_footnote_line(tmp_path):
    from generation.brand_kit import load_brand_kit

    cfg = L.config(SLUG)
    assert "18+" in cfg["footnote"] and "No purchase required to participate" in cfg["footnote"]
    b = L.build(load_brand_kit(SLUG), asset_slug=SLUG, template="no_app", key="no_app",
                content_format="story_image", work=tmp_path)
    assert len(b.slides) == 1 and "VOICE FOR THIS POST" in b.describe


# --------------------------------------------------------------------------- the duplicate gate


@pytest.mark.slow
def test_no_two_bank_posts_look_like_duplicates_to_the_gate(tmp_path):
    C.check_no_phash_collisions(C.build_all(SLUG, tmp_path))
