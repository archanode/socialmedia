r"""
A brief that puts a device in shot and directs no key is refused BEFORE render.

Why this file exists
--------------------
Operator, 2026-09-23: "clickbid posts keep coming with blank screen,
videos/reels/stories as well ... please make sure the screen is not blank and is
with a screenshot image or screenshot video if its a video/reel/story".

`brief_for` already reconciled `shows_gameplay` against the prompt in two
directions -- key described but flag false (repaired), flag true but no key
described (logged). Neither asks the question that actually shipped bad posts:
THE BRIEF PUTS A PHONE IN SHOT AND DIRECTS NO KEY AT ALL. There is nothing to
reconcile, so it passed silently and whatever the model drew was published.

Three live cases, all found by reading queued briefs rather than by any test:

  item 86 -- PUBLISHED to both channels at 17:05 UTC, "a deep charcoal game
             interface with one row of five large cream tiles". An invented UI.
  item 85 -- queued for 09-26, "five flat rounded charcoal tiles ... spelling
             STORM, and above them two facing plain unlabelled bars".
  item 82 -- queued for 09-25, "the screen is an even flat pale field with
             nothing on it" -- a BLANK phone, the complaint itself.

The strings in these tests are the real prompts, so a future change to the
detector is measured against what actually happened rather than against a
phrasing invented to pass.
"""

from __future__ import annotations

import pytest

from generation import gameplay

# --- the real prompts, trimmed to the clause that matters ------------------

INVENTED_UI_PUBLISHED = (
    "Over her own shoulder, looking down: the hands of a woman in her forties "
    "holding a phone upright above a worn wooden kitchen table at night. The "
    "screen fills most of the frame: a deep charcoal game interface with one "
    "row of five large cream tiles"
)
INVENTED_UI_QUEUED = (
    "Looking down over a woman in her forties at her own hands: left hand "
    "steadying a phone flat on a dark kitchen table at night, right thumb "
    "stopped mid-air above the glass. The phone fills the top two-thirds of "
    "frame, square-on and sharp: one horizontal row of five flat rounded "
    "charcoal tiles, large, with crisp bright uppercase letters spelling STORM"
)
BLANK_SCREEN_QUEUED = (
    "Seen from just above, a fingertip comes to rest near the top of the phone "
    "screen and holds there; the screen is an even flat pale field with "
    "nothing on it -- no letters, numbers, icons, symbols or graphics"
)
PROPERLY_KEYED = (
    "She holds a phone horizontally in both hands, long edge across, thumbs at "
    "the lower corners. The screen is a flat, evenly lit magenta field with "
    "nothing on it, one soft glare across it."
)
NO_DEVICE_AT_ALL = (
    "Very close, from her position looking down: the hands of a woman in her "
    "fifties hold a fan of three playing cards, printed faces toward her, on a "
    "scrubbed oak table under one warm lamp."
)


@pytest.mark.parametrize(
    "prompt",
    [
        pytest.param(INVENTED_UI_PUBLISHED, id="item86-invented-and-published"),
        pytest.param(INVENTED_UI_QUEUED, id="item85-invented-and-queued"),
        pytest.param(BLANK_SCREEN_QUEUED, id="item82-blank-and-queued"),
    ],
)
def test_the_three_real_bad_briefs_are_caught(prompt):
    """
    Each of these reached a queue, and one reached both channels. All three
    have a device in shot and no key directed -- which is the whole signal.
    """
    assert gameplay.prompt_shows_a_device(prompt) is True
    assert gameplay.prompt_directs_the_key(prompt) is False


def test_a_properly_keyed_brief_is_left_alone():
    """The shape that works must not start being refused."""
    assert gameplay.prompt_shows_a_device(PROPERLY_KEYED) is True
    assert gameplay.prompt_directs_the_key(PROPERLY_KEYED) is True


def test_a_scene_with_no_device_is_not_a_screen_problem():
    """
    Items 84, 32 and 35 were queued with no phone, tablet or laptop anywhere.
    Refusing those would stall real work to enforce a rule they do not break --
    and the first pass of this audit over-flagged exactly these three.
    """
    assert gameplay.prompt_shows_a_device(NO_DEVICE_AT_ALL) is False


def test_a_device_never_matched_on_the_word_screen():
    """
    THE TRAP THE OBVIOUS IMPLEMENTATION FALLS INTO. Item 85 -- a real, queued,
    invented-UI brief -- never uses the word "screen". It says "the glass" and
    then describes the tiles on it. A detector keyed on "screen" would miss the
    very case it was written for, so this asserts the detector does not need it.
    """
    assert "screen" not in INVENTED_UI_QUEUED.lower()
    assert gameplay.prompt_shows_a_device(INVENTED_UI_QUEUED) is True


def test_a_face_down_phone_shows_no_screen_and_is_not_refused():
    """
    A device in shot is not automatically a screen in shot. Refusing a phone
    lying face down would cost a re-roll to enforce a rule it cannot break.
    """
    for phrasing in (
        "the phone lies face down on the oak table beside the mug",
        "she sets the phone screen-down and pushes it away",
        "a matte black smartphone, facedown, next to the reading glasses",
    ):
        assert gameplay.prompt_shows_a_device(phrasing) is False


def test_the_refusal_is_wired_into_the_brief_path():
    """
    Tested in isolation and wired into production look identical in a green
    suite -- this codebase's own recurring lesson. Assert the production
    module actually consults the detector and raises.
    """
    import inspect

    from orchestrator.stages import generation_stage

    src = inspect.getsource(generation_stage.art_directed_brief)
    assert "prompt_shows_a_device" in src
    assert "DirectionInputMissing" in src
    assert "_asset_has_captures" in src, (
        "the refusal must apply only to assets that HAVE captures; an asset "
        "with nothing to place has no key to direct"
    )
    # ...and that guard must really consult the record, not just be named.
    assert generation_stage._asset_has_captures("clickbid") is True
    assert generation_stage._asset_has_captures("no-such-asset") is False
    assert generation_stage._asset_has_captures(None) is False


# --- the branch logic, not the detectors in isolation ----------------------
#
# THE GAP THAT TOOK TWO ASSETS OFF THE AIR. Every test above this line checks a
# DETECTOR -- does this string look like a device, does that one describe the
# key. All of them passed while the refusal was killing perfect briefs, because
# none of them exercised the elif chain the detectors feed. The condition was
# `device in shot AND asset has captures`, with no `not directs_key`, so a
# brief that set the flag and described the key fell past branches 1 and 2 and
# was refused by branch 3.
#
# clickbid lost all six planned items and word-match seven, each parked
# `undirected` and never re-claimed. I had tested that the gate catches bad
# input and never that it passes good input.


def _decide(*, wants: bool, directs: bool, device: bool) -> str:
    """
    The production branch order, evaluated on booleans.

    Mirrors `art_directed_brief`'s chain exactly; `test_the_branch_order_matches
    _production` below asserts that claim against the source rather than
    trusting this comment.
    """
    if not wants and directs:
        return "repair"
    if wants and not directs:
        return "log"
    if not directs and device:
        return "refuse"
    return "accept"


def test_a_correct_brief_is_accepted():
    """
    Flag set, key described, device in shot -- the shape the Art Director
    actually produces for clickbid, verified by re-running it on item 113.
    This returned "refuse" for a day.
    """
    assert _decide(wants=True, directs=True, device=True) == "accept"


def test_a_device_with_no_key_is_still_refused():
    """The defect the gate exists for must survive the fix."""
    assert _decide(wants=False, directs=False, device=True) == "refuse"


def test_a_scene_with_no_device_is_accepted():
    assert _decide(wants=False, directs=False, device=False) == "accept"


def test_a_keyed_prompt_with_the_flag_false_is_repaired_not_refused():
    """Branch 1 still wins: the intent is unambiguous and the repair is free."""
    assert _decide(wants=False, directs=True, device=True) == "repair"


def test_the_branch_order_matches_production():
    """
    NON-VACUITY. `_decide` is a model of the production chain, and a model that
    has drifted proves nothing -- which is exactly how the original gap
    survived a green suite. Assert the real source still guards branch three
    with `not _directs_key`.
    """
    import inspect

    from orchestrator.stages import generation_stage

    src = inspect.getsource(generation_stage.art_directed_brief)
    third = src.split("elif")[2] if src.count("elif") >= 2 else ""
    assert "not _directs_key" in third, (
        "branch three no longer requires the key to be UNdirected, so it will "
        "refuse correct briefs again -- the 2026-09-24 outage"
    )
