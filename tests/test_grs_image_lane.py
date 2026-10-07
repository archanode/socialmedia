"""
Gin Rummy Super's image strategy (operator, 2026-10-06): the rotation, the
content banks, and the drawn templates' duplicate-gate behaviour. Reads the REAL
asset record, so the next edit to a bank is checked too.
"""

from __future__ import annotations

import datetime as dt
import itertools
import pathlib

import pytest

from generation import compliance, grs_image_lane as L
from generation.gin_rules import _ace_high_could_matter, discard_puzzle, parse

SLUG = "ginrummysuper"
NOW = dt.datetime(2026, 10, 10, 18, 0, tzinfo=dt.timezone.utc)


def _strings(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for v in o.values():
            yield from _strings(v)
    elif isinstance(o, list):
        for v in o:
            yield from _strings(v)


def test_every_word_in_every_bank_clears_the_asset_lists():
    rules = compliance.load_compliance_rules(SLUG)
    for s in _strings(L.config(SLUG)):
        for term in (*rules.deny_terms, *rules.review_terms):
            assert not compliance.term_pattern(term).search(s), (term, s)


def test_rules_content_never_states_the_unresolved_rules():
    """Lay-offs against gin and ace-high are unconfirmed for GRS."""
    text = " ".join(_strings(L.config(SLUG))).lower()
    assert "lay off" not in text and "layoff" not in text
    assert "ace high" not in text and "ace-high" not in text


def test_the_tag_posts_name_the_relationship_never_tag_a_friend():
    cfg = L.config(SLUG)
    for e in cfg["nemesis"] + cfg["who_taught"]:
        assert "tag a friend" not in " ".join(_strings(e)).lower()


# --------------------------------------------------------------------------- rotation


@pytest.fixture
def history(monkeypatch):
    rows: list[tuple[str, str, dt.datetime]] = []
    monkeypatch.setattr(L, "_history", lambda conn, asset_id, item_id, since: list(rows))
    return rows


def _choose(fmt="single_image", at=NOW):
    return L.choose(None, asset_slug=SLUG, asset_id=6, item_id=999,
                    content_format=fmt, planned_for=at)


def test_never_the_same_template_twice_in_a_row(history):
    for day in range(30):
        at = NOW + dt.timedelta(hours=12 * day)
        template, key = _choose(at=at)
        if history:
            assert template != history[-1][0], (day, template)
        history.append((template, key, at))


@pytest.fixture
def carousels_routable(monkeypatch):
    import agents.hypotheses as hyp

    instagram = dict(hyp.PLATFORM_FORMATS["instagram"])
    instagram.setdefault("carousel", {"lane": "image", "placement": "feed", "aspect": "4:5"})
    monkeypatch.setitem(hyp.PLATFORM_FORMATS, "instagram", instagram)


def test_a_fortnight_of_choices_follows_the_targets(history, carousels_routable):
    targets = L.config(SLUG)["targets_per_week"]
    for step in range(25):                    # ~12.5 a week for two weeks
        at = NOW + dt.timedelta(hours=13.4 * step)
        template, key = _choose(at=at)
        history.append((template, key, at))
    counts = {t: sum(1 for h in history if h[0] == t) for t in targets}
    for t, target in targets.items():
        if target >= 1:
            assert counts[t] >= 1, f"{t} never appeared in two weeks: {counts}"
    assert counts["phone_in_hand"] <= 4, f"the old concept is capped: {counts}"


def test_stories_never_get_a_carousel(history):
    carousels = set(L.config(SLUG)["carousels"])
    for day in range(20):
        at = NOW + dt.timedelta(hours=12 * day)
        template, key = _choose(fmt="story_image", at=at)
        assert template not in carousels
        history.append((template, key, at))


def test_no_carousel_is_chosen_while_nothing_can_publish_one(history, monkeypatch):
    import agents.hypotheses as hyp

    instagram = {k: v for k, v in hyp.PLATFORM_FORMATS["instagram"].items() if k != "carousel"}
    monkeypatch.setitem(hyp.PLATFORM_FORMATS, "instagram", instagram)
    carousels = set(L.config(SLUG)["carousels"])
    for day in range(20):
        at = NOW + dt.timedelta(hours=12 * day)
        template, key = _choose(at=at)
        assert template not in carousels
        history.append((template, key, at))


def test_bank_entries_rotate_least_used_first():
    bank = L.config(SLUG)["two_option"]
    history: list[tuple[str, str, dt.datetime]] = []
    seen = []
    for i in range(len(bank)):
        key = L.pick_key(bank, "two_option", history)
        assert key not in seen, "an entry repeated before the bank was used up"
        seen.append(key)
        history.append(("two_option", key, NOW + dt.timedelta(days=i)))
    # Then the oldest comes round again.
    assert L.pick_key(bank, "two_option", history) == seen[0]


def test_template_ids_round_trip():
    assert L.parse_template_id(L.template_id("rule_card", "undercut")) == ("rule_card", "undercut")
    assert L.parse_template_id("B1:H01:0") is None
    assert L.parse_template_id(None) is None


# --------------------------------------------------------------------------- guards


def test_a_frame_outside_a_reviewed_window_is_refused(tmp_path):
    with pytest.raises(ValueError, match="reviewed"):
        L._frame(SLUG, "gin6.mp4", 3.0, tmp_path / "f.png")       # video poker: rejected
    with pytest.raises(ValueError, match="reviewed"):
        L._frame(SLUG, "gin3.mp4", 1.0, tmp_path / "f.png")       # loading spinner


def test_every_bank_frame_sits_in_a_reviewed_window(tmp_path):
    cfg = L.config(SLUG)
    for e in cfg["moments"] + cfg["minigames"]:
        L._frame(SLUG, e["file"], float(e["t"]), tmp_path / f"{e['key']}.png")


def test_ace_high_hands_are_never_puzzles():
    assert _ace_high_could_matter(parse("AS KS QS 5H 6H 7H 2C 2D 9C 9D 4H"))
    assert _ace_high_could_matter(parse("AH KH 2H 5S 6S 7S 2C 3D 9C 9D 4C"))
    assert not _ace_high_could_matter(parse("AS 2S 3S KH QH 7H 2C 2D 9C 9D 4H"))
    for seed in range(1, 40):
        p = discard_puzzle(seed)
        assert not _ace_high_could_matter([*p.hand, p.drawn])


# --------------------------------------------------------------------------- the duplicate gate


@pytest.mark.slow
def test_no_two_bank_posts_look_like_duplicates_to_the_gate(tmp_path):
    """
    Every bank entry and every carousel slide, hashed the way the gate will
    hash it, must sit above the duplicate threshold from every other. A
    collision here is a post refused forever (the drawn lane has no retry).
    """
    import imagehash
    from PIL import Image

    from generation import qa_gates
    from generation.brand_kit import load_brand_kit

    kit = load_brand_kit(SLUG)
    cfg = L.config(SLUG)
    stills: dict[str, pathlib.Path] = {}
    for template, bank in L._BANK.items():
        for e in cfg.get(bank) or []:
            built = L.build(kit, asset_slug=SLUG, template=template, key=e["key"],
                            content_format="single_image", work=tmp_path / f"{template}-{e['key']}")
            for i, still in enumerate(built.phash_stills):
                stills[f"{template}:{e['key']}:{i}"] = still
    for seed in range(1, 21):
        built = L.build(kit, asset_slug=SLUG, template="hand_puzzle", key=str(seed),
                        content_format="single_image", work=tmp_path / f"p{seed}")
        stills[f"hand_puzzle:{seed}"] = built.phash_stills[0]
    size = qa_gates.PHASH_TEMPLATE_HASH_SIZE
    hashes = {k: imagehash.phash(Image.open(v), hash_size=size) for k, v in stills.items()}
    close = [(a, b, hashes[a] - hashes[b]) for a, b in itertools.combinations(hashes, 2)
             if hashes[a] - hashes[b] <= qa_gates.PHASH_DUPLICATE_DISTANCE]
    assert not close, close


def test_every_playing_card_is_downloaded_art_never_drawn(monkeypatch):
    """
    Operator 2026-10-07: "only use the exact same card designs as are in the gin
    rummy super game, or alternatively download a playing card design set to use
    but dont generate yourself". Every face and the back must exist as art, and
    a card must come out of that art -- with the art gone, rendering one fails
    rather than falling back to drawing.
    """
    from generation import grs_templates as T
    from generation.brand_kit import load_brand_kit
    from generation.gin_rules import RANKS, SUITS, Card

    names = [f"{r}{s}" for r in RANKS for s in SUITS] + ["back"]
    assert all((T.CARD_ART_DIR / f"{n}.png").is_file() for n in names)
    assert (T.CARD_ART_DIR / "SOURCE.md").is_file()

    kit = T._Kit(load_brand_kit("ginrummysuper"))
    face = T._card(kit, Card(12, "S"), 150)
    assert face.size == (150, 210)
    assert face.getextrema()[3][1] == 255  # opaque art, not an empty box

    T._card_art.cache_clear()
    monkeypatch.setattr(T, "CARD_ART_DIR", T.CARD_ART_DIR / "missing")
    with pytest.raises(FileNotFoundError):
        T._card(kit, Card(1, "H"), 150)
    with pytest.raises(FileNotFoundError):
        T._card_back(kit, 120)
    T._card_art.cache_clear()
