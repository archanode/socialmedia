"""
E4 Chess Trainer's image lane (2026-10-16): calm coaching templates on E4's own
teal board, puzzles from the easier end of the verified Lichess (CC0) bank.

E4 IS NOT BLITZMATE (operator 2026-10-16: "make sure we dont confuse this with
blitzmate"). The isolation tests here fail if either brand can reach the other's
templates, kit, pieces, name or voice.
"""

from __future__ import annotations

import pytest

from generation import grs_image_lane as L
from tests import _image_lane_checks as C

SLUG = "e4-chess-trainer"


def test_bank_lines_clear_the_asset_lists_and_the_rotation_is_two_a_day():
    C.check_compliance(SLUG)
    C.check_no_bait(SLUG)
    C.check_theme_pairs(SLUG)
    C.check_targets(SLUG, 14)


def test_e4_and_blitzmate_cannot_reach_each_others_templates():
    for t in ("e4_puzzle", "e4_puzzle_carousel"):
        assert L.registered(t, SLUG) and not L.registered(t, "blitzmate")
    for t in ("chess_puzzle", "chess_puzzle_carousel"):
        assert L.registered(t, "blitzmate") and not L.registered(t, SLUG)
    blitz = set(L.config("blitzmate")["targets_per_week"])
    e4 = set(L.config(SLUG)["targets_per_week"])
    assert not {"e4_puzzle", "e4_puzzle_carousel"} & blitz
    assert not {"chess_puzzle", "chess_puzzle_carousel"} & e4


def test_e4_kit_is_its_own_and_never_blitzmates():
    import pathlib

    from generation import grs_templates as T
    from generation.brand_kit import load_brand_kit

    e4, blitz = load_brand_kit(SLUG), load_brand_kit("blitzmate")
    e4_dir = pathlib.Path(e4.logo_path).parent
    assert e4_dir.name == SLUG
    for path in (e4.logo_path, e4.font_path, e4.body_font_path):
        assert "blitzmate" not in str(path).lower()
    assert e4.palette != blitz.palette
    pieces = T._pieces_dir(T._Kit(L.look_for(e4, SLUG)))
    assert pieces == e4_dir / "game" / "pieces" and "blitzmate" not in str(pieces)
    assert len(list(pieces.glob("piece_*.png"))) == 12


def test_no_e4_line_names_blitzmate_and_no_blitzmate_line_names_e4():
    import yaml

    from generation.compliance import load_asset_record

    e4 = yaml.safe_dump(L.config(SLUG)).lower()
    blitz = yaml.safe_dump(L.config("blitzmate")).lower()
    assert "blitzmate" not in e4
    assert "e4 chess" not in blitz
    assert load_asset_record(SLUG)["name"] == "E4 Chess Trainer"


def test_e4_puzzles_come_from_the_easier_end_with_their_own_seed():
    for key in map(str, range(40)):
        p = L._e4_puzzle_for(key)
        assert int(p["rating"]) <= L.E4_MAX_RATING
    picks_e4 = [L._e4_puzzle_for(str(k))["id"] for k in range(30)]
    picks_blitz = [L._chess_puzzle_for(str(k))["id"] for k in range(30)]
    assert picks_e4 != picks_blitz


def test_an_e4_puzzle_never_carries_its_answer_and_speaks_as_a_calm_coach(tmp_path):
    from generation.brand_kit import load_brand_kit

    b = L.build(load_brand_kit(SLUG), asset_slug=SLUG, template="e4_puzzle", key="4242",
                content_format="single_image", work=tmp_path / "p")
    answer = b.extra["puzzle_answer"]
    assert answer and answer.split()[0] not in b.describe
    assert "E4 Chess Trainer" in b.describe and "Blitzmate" not in b.describe
    assert "no clock" in b.describe and "never to a child" in b.describe


def test_the_e4_carousel_answer_is_the_banks_line(tmp_path):
    from generation.brand_kit import load_brand_kit

    b = L.build(load_brand_kit(SLUG), asset_slug=SLUG, template="e4_puzzle_carousel", key="77",
                content_format="single_image", work=tmp_path / "c")
    assert len(b.slides) == 2 and len(b.phash_stills) == 2
    assert L._e4_puzzle_for("77", kind="mateIn2")["solution_san"] in b.describe


@pytest.mark.parametrize("template", sorted(t for t, n in L.config(SLUG)["targets_per_week"].items() if n > 0))
def test_every_template_builds_and_its_brief_clears_the_brief_gate(tmp_path, template):
    from generation import compliance
    from generation.brand_kit import load_brand_kit
    from generation.copy import refuse_blocked_brief
    from orchestrator.stages.generation_stage import _template_copy_rules

    cfg = L.config(SLUG)
    key = "101" if template in L.SEEDED else str(L._bank(cfg, template)[0]["key"])
    b = L.build(load_brand_kit(SLUG), asset_slug=SLUG, template=template, key=key,
                content_format="single_image", work=tmp_path / template)
    assert b.slides
    brief = b.describe + "\n\n" + _template_copy_rules(SLUG)
    refuse_blocked_brief(brief, compliance.load_compliance_rules(SLUG))


@pytest.mark.parametrize("slug", ["e4-chess-trainer", "blitzmate", "ginrummysuper", "word-match", "clickbid"])
def test_the_mandatory_footer_clears_its_own_assets_compliance(slug):
    """
    2026-10-16: E4's ban list held "-3.0" and the term matched the "3.0" in its
    own mandatory "CC BY-SA 3.0" credit, so every caption was refused. A
    footer the system must append can never be a blocked term.
    """
    from generation import compliance

    rules = compliance.load_compliance_rules(slug)
    if not rules.mandatory_footer:
        pytest.skip("no mandatory footer")
    for term in rules.blocked_terms if hasattr(rules, "blocked_terms") else ():
        assert not compliance.term_pattern(term).search(rules.mandatory_footer), term
    for platform in ("instagram", "facebook"):
        v = compliance.check_caption("A real question? Made with AI.\n\n" + rules.mandatory_footer,
                                     platform=platform, rules=rules)
        assert v.status != "deny", v.reasons


def test_only_e4_carries_the_sunglasses_knight_avatar(tmp_path):
    """
    Operator 2026-10-16: the sunglasses knight is the profile picture on both
    E4 pages and goes on every E4 post. It is E4's alone -- no other kit has
    an avatar, and Blitzmate in particular never gets the knight.
    """
    from PIL import Image

    from generation import grs_templates as T
    from generation.brand_kit import load_brand_kit

    e4 = T._Kit(L.look_for(load_brand_kit(SLUG), SLUG))
    assert e4.avatar and e4.avatar.parent.name == SLUG
    for slug in ("blitzmate", "ginrummysuper", "word-match", "clickbid"):
        assert T._Kit(L.look_for(load_brand_kit(slug), slug)).avatar is None, slug
    b = L.build(load_brand_kit(SLUG), asset_slug=SLUG, template="rule_card",
                key=str(L._bank(L.config(SLUG), "rule_card")[0]["key"]),
                content_format="single_image", work=tmp_path / "r")
    img = Image.open(b.slides[0]).convert("RGB")
    # The footer row sits on the feed safe zone's bottom edge (2026-12-01).
    cy = T._footer_rows(e4, T._footer_logo(e4))[0] + 48
    ring = img.getpixel((T.MARGIN + 2, cy))
    assert all(abs(a - c) < 40 for a, c in zip(ring, e4.p["accent"])), ring
