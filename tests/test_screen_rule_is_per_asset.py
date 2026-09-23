r"""
Every asset with captures is told to key its screen -- in ITS OWN orientation.

Why this file exists
--------------------
Reported by the operator on 2026-09-23: "clickbid posts keep coming with blank
screen, videos/reels/stories as well".

They were right, and the cause was a static prompt. `_DIRECTION_CHARTER` is one
system prompt sent to every asset, and its screen section was written entirely
about the two card games -- "the phone shows the REAL game", "THE PHONE IS HELD
HORIZONTALLY ... always. Both of these games are played that way". ClickBid is
an auction site, not a game, and is used UPRIGHT. Reading a charter about suits
and scores, the model concluded none of it applied to ClickBid: across ten
renders measured that day, not one carried `shows_gameplay` and not one prompt
contained the word "magenta". It directed phones with "a dim even standby glow
and nothing legible on it" -- so every ClickBid post, still and video alike,
shipped a blank phone. No gate caught it: a dark screen is not garbled text,
a visible artifact or a warped logo.

The charter had a SECOND bug for the same reason, latent only because the first
one masked it. Had the model set the flag, the charter would have directed a
HORIZONTAL phone -- and `place_gameplay` refuses a landscape screen for
ClickBid, whose own record says portrait. The fix for a blank screen would have
been a refusal.

Same defect as the strategy cascade's: a prompt that does not read the asset
record speaks about the only product the system ever had.
"""

from __future__ import annotations

import pytest

from generation import art_direction, gameplay

GAMES = ("ginrummysuper", "word-match")


def _block(slug, kind="image"):
    return art_direction.gameplay_direction_block(slug, kind)


@pytest.mark.parametrize("slug", ("clickbid",) + GAMES)
def test_every_asset_with_captures_is_told_to_key_the_screen(slug):
    """
    THE DEFECT ITSELF. ClickBid was never asked for a key screen at all, so
    placement never ran and the phone shipped as whatever the model drew --
    "a dim even standby glow and nothing legible on it".
    """
    block = _block(slug)
    assert "shows_gameplay" in block, f"{slug} is never told to set the flag"
    assert "MAGENTA" in block.upper(), f"{slug} is never told to key the screen"


def test_clickbid_is_directed_UPRIGHT_and_the_games_horizontal():
    """
    THE SECOND BUG, which the first one hid. The charter said "HELD
    HORIZONTALLY ... always" for every asset, while ClickBid's own record says
    `orientation: portrait` -- corroborated by the material rather than taken
    on trust, since its recording is 384x848 where both games' are 848x384.
    A landscape ClickBid render is refused by `place_gameplay`.
    """
    clickbid = _block("clickbid")
    assert "UPRIGHT" in clickbid
    assert "Portrait" in clickbid
    assert "HORIZONTALLY" not in clickbid

    for slug in GAMES:
        block = _block(slug)
        assert "HORIZONTALLY" in block, f"{slug} is played with the phone across"
        assert "UPRIGHT" not in block


def test_the_orientation_comes_from_the_RECORD_not_from_this_test():
    """
    Read the rule off each asset's own config, so adding a fourth asset needs
    no edit here and no edit to the charter -- which is the whole point.
    """
    for slug in ("clickbid",) + GAMES:
        config = gameplay.gameplay_config(slug)
        assert config is not None
        expected = config.required_orientation("phone")
        block = _block(slug)
        if expected == "portrait":
            assert "Portrait" in block
        elif expected == "landscape":
            assert "Landscape" in block


def test_the_static_charter_no_longer_hardcodes_the_games_orientation():
    """
    The charter is shared by every asset, so an absolute orientation in it is
    wrong for any asset that does not share it. It must defer to the brief.
    """
    charter = art_direction._DIRECTION_CHARTER
    assert "Both of these games are played that way" not in charter
    assert "THE PHONE IS HELD HORIZONTALLY. Landscape" not in charter
    assert "THIS ASSET'S OWN RULE" in charter


def test_a_video_is_told_the_rule_is_PER_SHOT():
    """
    Item 91 was a six-shot video in which every shot was a blank key. The
    inverse is just as bad and is what a cut invites: keying one shot and
    leaving five with a product nobody can see.
    """
    assert "PER SHOT" in _block("clickbid", "video")
    assert "PER SHOT" not in _block("clickbid", "image")


def test_an_asset_with_no_captures_gets_no_screen_rule():
    """
    A brief must not tell a model to key a screen for a product that has no
    capture to place -- `place_gameplay` would then refuse the render.
    """
    assert _block("no-such-asset") == ""
    assert _block(None) == ""


def test_the_block_is_WIRED_INTO_the_prompt_not_merely_available():
    """
    THE TRAP THIS CODEBASE HAS FALLEN INTO BEFORE, named in
    `test_pipeline_video_lane.py`: "a module tested in isolation and a module
    wired into production look identical in a green suite". 03-03's caption
    filter shipped unwired and 03-04 had to come back and connect it. Every
    assertion above would stay green if `build_direction_prompt` never called
    this, which is exactly how ClickBid shipped blank for days.
    """
    direction = art_direction.ItemDirection(
        content_item_id=1,
        asset_id=8,
        asset_slug="clickbid",
        platform="instagram",
        kind="image",
        is_exploration=False,
        format="single_image",
        topic_cluster=None,
        hook_type=None,
        cta_type=None,
        length_bucket=None,
        tactic_description="d",
        tactic_mechanism="m",
        visual_tactic="v",
        layout_tactic="l",
        must_never_imply=(),
        may_lean_on=(),
        blocked_terms=(),
        visual_constraints=(),
    )
    prompt = art_direction.build_direction_prompt(direction)
    assert "THE PRODUCT ON THE SCREEN" in prompt
    assert "shows_gameplay" in prompt
    assert "UPRIGHT" in prompt
