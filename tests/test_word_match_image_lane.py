"""
Word Match's image strategy (operator, 2026-10-06): the rotation, the banks,
the drawn puzzle folded into it, and the duplicate gate. Mirrors
tests/test_grs_image_lane.py; the shared checks live in tests/_image_lane_checks.py.
"""

from __future__ import annotations

import datetime as dt

import pytest

from generation import grs_image_lane as L
from tests import _image_lane_checks as C

SLUG = "word-match"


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


def test_no_bank_line_is_engagement_bait():
    C.check_no_bait(SLUG)


def test_targets_sum_to_two_a_day_and_every_template_is_drawable():
    C.check_targets(SLUG, 14)


def test_the_theme_draws_only_approved_pairs():
    C.check_theme_pairs(SLUG)


def test_no_statistic_from_the_playbook_is_encoded():
    """[F] here: nothing measured 'most people find four' or a 41-second average."""
    text = " ".join(C.bank_strings(SLUG)).lower()
    for phrase in ("most people", "average time", "seconds to find", "% of players", "nobody found"):
        assert phrase not in text, phrase


def test_rules_state_no_point_values():
    """The tutorial's point badges are unreadable; no number of points may be claimed."""
    cfg = L.config(SLUG)
    for e in cfg["rule_cards"] + [s for c in cfg["teach_carousels"] for s in c["slides"]]:
        assert "point" not in " ".join(C.strings(e)).lower(), e


def test_the_duel_posts_name_the_relationship_never_tag_anyone():
    cfg = L.config(SLUG)
    for e in cfg["word_duels"] + cfg["who_taught"]:
        assert "tag" not in " ".join(C.strings(e)).lower().split()


def test_tile_words_are_real_dictionary_words():
    from generation.letter_sets import load_dictionary

    words = set(load_dictionary())
    cfg = L.config(SLUG)
    tiles = [e["hand"] for e in cfg["word_duels"]] + [e["fan"] for e in cfg["who_taught"]]
    tiles += [w for e in cfg["rule_cards"] for w in (e.get("example") or {}).get("tiles", [])]
    tiles += [w for c in cfg["teach_carousels"] for s in c["slides"] for w in s.get("tiles", [])]
    for w in tiles:
        assert w.lower() in words, w


# --------------------------------------------------------------------------- the lanes


def test_the_puzzle_lane_is_folded_into_the_rotation():
    """Left on, the puzzle lane is checked first and takes every still: two lanes, one invisible."""
    from orchestrator.stages.generation_stage import puzzle_formats_for

    assert puzzle_formats_for(SLUG) == frozenset()
    assert L.handles(SLUG, "image")
    targets = L.config(SLUG)["targets_per_week"]
    assert targets["word_puzzle"] >= 3        # still the flagship


def test_gin_only_templates_never_register_for_word_match():
    for t in ("hand_puzzle", "puzzle_carousel", "room_ladder", "minigame", "minigame_carousel"):
        assert not L.registered(t, SLUG)
    for t in ("word_puzzle", "longest_word", "word_puzzle_carousel"):
        assert not L.registered(t, "ginrummysuper")


def test_the_carousel_answer_is_the_sets_own_pangram_and_a_common_word(tmp_path):
    from generation import story_concepts
    from generation.brand_kit import load_brand_kit

    kit = load_brand_kit(SLUG)
    common = story_concepts.load_display_words()
    for seed in (5, 17, 101):
        b = L.build(kit, asset_slug=SLUG, template="word_puzzle_carousel", key=str(seed),
                    content_format="single_image", work=tmp_path / str(seed))
        assert len(b.slides) == 3
        answer = b.extra["pangram"]
        assert sorted(answer) == sorted(b.extra["letters"]), "the answer must use exactly the tiles"
        assert answer.lower() in common


def test_a_word_puzzle_story_is_native_9_16(tmp_path):
    from PIL import Image

    from generation.brand_kit import load_brand_kit

    b = L.build(load_brand_kit(SLUG), asset_slug=SLUG, template="word_puzzle", key="42",
                content_format="story_image", work=tmp_path)
    assert len(b.slides) == 1 and Image.open(b.slides[0]).size == (1080, 1920)
    assert "VOICE FOR THIS POST" in b.describe and " she " not in b.describe


# --------------------------------------------------------------------------- rotation


def test_never_the_same_template_twice_in_a_row(history):
    C.check_never_twice(SLUG, history)


def test_a_fortnight_of_choices_follows_the_targets(history, carousels_routable):
    C.check_follows_targets(SLUG, history)


def test_stories_never_get_a_carousel(history, carousels_routable):
    C.check_stories_never_carousels(SLUG, history)


def test_puzzle_templates_are_seeded_by_the_item(history):
    for day in range(30):
        at = C.NOW + dt.timedelta(hours=12 * day)
        template, key = C.choose(SLUG, at=at)
        if template in L.SEEDED:
            assert key == "999"
        history.append((template, key, at))


# --------------------------------------------------------------------------- guards


def test_a_frame_outside_a_reviewed_window_is_refused(tmp_path):
    with pytest.raises(ValueError, match="reviewed"):
        L._frame(SLUG, "spin the wheel.mp4", 3.0, tmp_path / "f.png")       # rejected outright
    with pytest.raises(ValueError, match="reviewed"):
        L._frame(SLUG, "intro of the game.mp4", 10.0, tmp_path / "f.png")   # the staked lobby


def test_a_refused_screenshot_is_refused():
    with pytest.raises(ValueError, match="refused"):
        L._screen(SLUG, "WhatsApp Image 2026-09-20 at 10.52.566.jpeg")     # staked lobby tiers
    with pytest.raises(ValueError, match="refused"):
        L._screen(SLUG, "WhatsApp Image 2026-09-20 at 10.52.574.jpeg")     # lone coin


def test_every_bank_frame_and_screen_is_reviewed(tmp_path):
    C.check_media_reviewed(SLUG, tmp_path)


# --------------------------------------------------------------------------- the duplicate gate


@pytest.mark.slow
def test_no_two_bank_posts_look_like_duplicates_to_the_gate(tmp_path):
    """Every bank entry, every carousel slide and twelve puzzles of each kind: 0 pairs <= 5."""
    C.check_no_phash_collisions(C.build_all(SLUG, tmp_path))
