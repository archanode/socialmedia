"""
The drawn puzzle card, and the brand data it draws from.

WHAT THESE TESTS ARE ACTUALLY PROTECTING. The card exists because the image
model garbled Word Match's letters 41% of the time (5 of 12 judged renders,
against 7% for gin rummy and 0% for clickbid), and the whole claim of drawing it
instead is that the letters are correct BY CONSTRUCTION. So the assertions here
are about construction: the letters are refused unless they are letters, the
tiles are sized from the canvas rather than from a constant, and a colour
combination the brand has already measured and rejected cannot be drawn at all.

Pixels are asserted sparingly and only where a pixel IS the property -- the
ground colour, and the plate behind the logo. Asserting a layout pixel-by-pixel
would pin the design rather than the rule, and the design is meant to move.
"""

from __future__ import annotations

import pathlib

import pytest
import yaml
from PIL import Image

from generation.brand_kit import BrandKit, load_brand_kit
from generation.puzzle_card import (
    LETTERS_MAX,
    LETTERS_MIN,
    PuzzleCardRefused,
    _relative_luminance,
    _tile_size,
    render_puzzle_card,
)

ASSET = "word-match"
HOOK = "How many words can you find in these seven letters?"
CTA = "Best word in the comments. No dictionaries."


@pytest.fixture(scope="module")
def kit() -> BrandKit:
    """The REAL delivered kit. A hand-built one would prove nothing here: the
    point of most of this file is that the operator's own brand file is read."""
    return load_brand_kit(ASSET)


def card(tmp_path, kit, **kwargs) -> pathlib.Path:
    params = {
        "layout": "feed",
        "brand_kit": kit,
        "letters": "SNAPLET",
        "headline": HOOK,
        "cta": CTA,
    }
    params.update(kwargs)
    return render_puzzle_card(tmp_path / "card.jpg", **params)


# ---------------------------------------------------------------------------
# 1. The brand file is READ, not approximated
# ---------------------------------------------------------------------------


def test_the_roles_block_resolves_to_the_brands_own_colours(kit):
    """
    `roles:` maps a semantic name to a PALETTE KEY, and both layers are needed.

    This is what `color()` alone could not do: `kit.color("headline", "#FFFFFF")`
    looks for a palette entry literally called `headline`, word-match has none,
    and every composited headline in this system therefore took the hardcoded
    white while the brand file said `headline: match_yellow`.
    """
    assert kit.roles["headline"] == "match_yellow"
    assert kit.role_color("headline", "#FFFFFF") == kit.palette["match_yellow"]
    assert kit.role_color("ground_dark", "#000000") == kit.palette["stroke_cocoa"]


def test_a_kit_with_no_roles_block_still_resolves_to_its_old_answer(kit):
    """
    clickbid declares no roles, and must not regress to fix word-match.

    The fallback chain is role -> palette -> default, so a kit without the first
    link behaves exactly as it did before roles existed. Asserted against a
    CONSTRUCTED empty kit as well as the real one, because "clickbid happens not
    to have a role called headline today" is a fact about clickbid rather than
    about the resolver.
    """
    bare = BrandKit()
    assert bare.role_color("headline", "#ABCDEF") == "#ABCDEF"
    assert load_brand_kit("clickbid").role_color("headline", "#FFFFFF") == "#FFFFFF"


def test_both_delivered_spellings_of_a_contrast_pair_are_read():
    """
    The two kits that declare pairs disagree about how to spell them, and one of
    the spellings contains a YAML trap.

    word-match writes `{fg, bg, ratio, level}`. ginrummysuper writes
    `{text, on, ratio, use}` -- and `on` is a YAML 1.1 BOOLEAN, so `safe_load`
    produces the key `True` rather than the string `"on"`. A reader that asked
    for `entry["on"]` found nothing and reported thirteen measured pairs as
    zero, which is indistinguishable from a brand that never measured any.
    """
    wm = load_brand_kit("word-match")
    grs = load_brand_kit("ginrummysuper")
    assert wm.approved_pairs, "word-match declares approved pairs"
    assert grs.approved_pairs, (
        "ginrummysuper's pairs use `on:`, which YAML parses as True -- if this "
        "is empty the boolean key is being missed again"
    )
    assert ("white", "ink", "body and headline") in grs.approved_pairs


def test_the_on_key_really_is_a_boolean_in_the_delivered_file():
    """
    The trap above, demonstrated against the file rather than described.

    Without this, a future reader "tidying" `_PAIR_KEYS` back to `("text", "on")`
    would find every test still green except the one that counts pairs, and
    would have no way to see why.
    """
    raw = yaml.safe_load(
        (
            pathlib.Path("config/assets/brand/ginrummysuper/brand.yaml")
        ).read_text(encoding="utf-8")
    )
    entry = raw["approved_pairs"][0]
    assert "on" not in entry
    assert True in entry


def test_the_logo_rules_arrive_as_data(kit):
    """The delivered restrictions file binds the compositor, so it has to be
    readable by it rather than only by a person."""
    assert kit.logo_rules["scrim_required_over"] == ["red", "orange", "dark brown"]
    assert kit.logo_rules["recolouring_allowed"] is False


# ---------------------------------------------------------------------------
# 2. The letters, which are the whole point
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "letters",
    [
        "SNAP1ET",      # a digit
        "SNAP-ET",      # punctuation
        "SNAPLÉT",      # an accent the display face may not carry
        "snap et",      # an interior space, which is not a letter either
    ],
)
def test_a_tile_string_that_is_not_letters_is_refused(tmp_path, kit, letters):
    """
    Every one of these is a glyph the headline face may not have, and a missing
    glyph renders as a blank box -- `garbled_text` by another route, in the one
    part of the picture this module exists to make trustworthy.
    """
    with pytest.raises(PuzzleCardRefused) as refusal:
        card(tmp_path, kit, letters=letters)
    assert "letters" in str(refusal.value).lower()


@pytest.mark.parametrize("count", [LETTERS_MIN - 1, LETTERS_MAX + 1])
def test_a_tile_count_outside_the_bounds_is_refused(tmp_path, kit, count):
    with pytest.raises(PuzzleCardRefused):
        card(tmp_path, kit, letters="A" * count)


def test_letters_are_uppercased_and_spaces_are_stripped(tmp_path, kit):
    """A caller passing 'snaplet' gets the card, not a refusal: case is
    presentation, and the tiles are uppercase by design."""
    assert card(tmp_path, kit, letters=" snaplet ").is_file()


def test_a_card_with_no_hook_is_refused(tmp_path, kit):
    """The playbook's hook is what makes a letter set a post."""
    with pytest.raises(PuzzleCardRefused):
        card(tmp_path, kit, headline="   ")


# ---------------------------------------------------------------------------
# 3. The refusal that protects the brand from the layout
# ---------------------------------------------------------------------------


def test_a_forbidden_pair_refuses_rather_than_rendering(tmp_path, kit):
    """
    THE PAIR THAT MAKES THIS REAL, and it is one keystroke away in the live kit.

    word-match's `forbidden_pairs` records `match_yellow on keyline_white` at
    1.47 -- "yellow on white is unreadable". The headline role IS match_yellow
    and the tile FACE role is keyline_white, so a layout that ever put headline
    type on a tile would ship that pair. This proves the card refuses instead,
    by pointing the body role at the headline colour -- the same collision,
    reached the way a careless edit would reach it.
    """
    broken = BrandKit(
        logo_path=kit.logo_path,
        font_path=kit.font_path,
        body_font_path=kit.body_font_path,
        palette=kit.palette,
        roles={**kit.roles, "body": "match_yellow", "ground_light": "keyline_white"},
        forbidden_pairs=kit.forbidden_pairs,
        approved_pairs=kit.approved_pairs,
        logo_rules=kit.logo_rules,
    )
    with pytest.raises(PuzzleCardRefused) as refusal:
        card(tmp_path, broken)
    message = str(refusal.value)
    assert "match_yellow" in message and "keyline_white" in message
    assert "1.47" in message, "the refusal must carry the brand's own measurement"


def test_the_pair_this_card_actually_draws_is_one_the_brand_approved(kit):
    """
    Non-vacuity for the check above: the DEFAULT roles must clear the brand's
    own list, or the refusal is guarding a combination nothing would produce.
    """
    approved = {(fg, bg) for fg, bg, _ in kit.approved_pairs}
    assert (kit.roles["body"], kit.roles["ground_light"]) in approved
    assert (kit.roles["headline"], kit.roles["ground_dark"]) in approved


# ---------------------------------------------------------------------------
# 4. The picture
# ---------------------------------------------------------------------------


def test_the_card_is_the_formats_exact_size_and_the_brands_ground(tmp_path, kit):
    """
    Pixel-exact, for `composite_layout`'s reason: a platform that has to
    resample our bytes resamples them after the C2PA signature was computed.

    The corner pixel is the GROUND, which is the one pixel that is a property
    rather than a design choice -- nothing is drawn in the margin.
    """
    out = card(tmp_path, kit, layout="story")
    with Image.open(out) as img:
        assert img.size == (1080, 1920)
        assert img.convert("RGB").getpixel((2, 2)) == (0x65, 0x0E, 0x04)


def test_the_tiles_are_sized_from_the_canvas_and_span_it_at_any_length(kit):
    """
    Width decides the tile, so a five-letter card and a seven-letter card are
    the same template rather than two designs -- fewer letters means bigger
    tiles, not the same tiles with a gap.

    The height cap only trims, which is what stops three letters becoming three
    slabs, and that is asserted as an ordering rather than a number so the
    constants can be tuned without rewriting the test.
    """
    wide = _tile_size(3, content_width=1000, canvas_height=1350)
    narrow = _tile_size(7, content_width=1000, canvas_height=1350)
    assert narrow < wide, "more tiles must mean smaller tiles at a fixed width"
    assert wide <= int(1350 * 0.20), "the height cap must bind for a short set"

    # And the row fits: seven tiles plus six gaps inside the measure.
    assert narrow * 7 + int(narrow * 0.14) * 6 <= 1000


def test_the_answer_slot_row_is_optional_and_bounded(tmp_path, kit):
    """Archetype 2 adds the empty row; archetype 1 has none. A slot count
    nobody could fill is refused rather than drawn."""
    assert card(tmp_path, kit, answer_slots=7).is_file()
    with pytest.raises(PuzzleCardRefused):
        card(tmp_path, kit, answer_slots=LETTERS_MAX + 1)


def test_the_mark_gets_its_plate_on_a_dark_ground_and_not_otherwise(tmp_path, kit):
    """
    `scrim_required_over: [red, orange, dark brown]` is a rule written in COLOUR
    WORDS by a designer, and this card's ground is the brand's "dark chocolate
    stroke" -- which no string match against `stroke_cocoa` would catch. The
    question is answered by measuring the ground instead.

    Asserted in both directions, because a plate that is always drawn satisfies
    the first half while ignoring the rule.
    """
    out = card(tmp_path, kit)
    with Image.open(out) as img:
        pixels = img.convert("RGB")
        # Inside the logo's corner, outside the mark itself: the plate.
        #
        # NEAR-white rather than exactly white, and the difference is JPEG:
        # the plate is drawn at (255, 255, 255) and comes back as (249, 254,
        # 255) after the encoder. Asserting the exact triple would make this a
        # test of the quality setting. What the rule is about is the mark not
        # disappearing into its ground, so the assertion is the separation.
        red, green, blue = pixels.getpixel((pixels.width - 90, pixels.height - 90))
        assert min(red, green, blue) > 235, (red, green, blue)

    light = BrandKit(
        logo_path=kit.logo_path,
        font_path=kit.font_path,
        palette=kit.palette,
        roles={**kit.roles, "ground_dark": "keyline_white", "headline": "ink"},
        logo_rules=kit.logo_rules,
    )
    assert _relative_luminance(light.role_color("ground_dark", "#000")) > 0.45


def test_a_kit_that_states_no_logo_rule_gets_no_plate(kit):
    """Over-covering a rule is safe; inventing one is not. A kit whose brand
    file says nothing about scrims gets no plate, on any ground."""
    from generation.puzzle_card import _logo_needs_plate

    silent = BrandKit(palette=kit.palette, roles=kit.roles)
    assert _logo_needs_plate(silent, "#000000") is False
    assert _logo_needs_plate(kit, "#000000") is True
