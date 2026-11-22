"""
Catching a finished artifact that shipped with a hole where the product goes.

THE DEFECT, reported by the operator twice. Reels for Gin Rummy Super and Word
Match published with a flat pink phone screen. The chroma key WAS in the file
and its hue was intact -- red and blue together, green far below -- but
`min(R,B) - G` measured 41-67 against the placement floor of 80.

THREE THINGS FAILED AT ONCE, which is why nobody saw it:

  * `gameplay_video.clip_has_key_screen` uses the strict placement mask, so a
    desaturated screen reads as "a shot with no phone in it" and placement
    skips the clip in silence.
  * `_unfilled_key_in_artifact` selected `kind = 'image'`, on a note claiming
    "the video lane is covered at RENDER time by the per-clip placement
    instead" -- which is the bullet above, so nothing covered video at all.
  * `gameplay.has_key_screen` opens its argument with Pillow. Handed an `.mp4`
    it raises, returns False, and reports nothing. Even a video that reached
    the check would have passed it.

WHY THE PLACEMENT THRESHOLD WAS NOT LOWERED. It is the obvious fix and
`test_the_key_threshold_is_not_loosened_to_paper_over_this` exists to refuse it:
at a spread low enough to admit these screens, Gin Rummy Super's own UI purple
(150, 85, 175, spread 65) becomes eligible too, and the largest-region vote
could paste gameplay onto a purple cushion. Scanning 98 finished artifacts found
no such false positive -- but finished artifacts cannot answer a question about
SCENES BEFORE placement, so that evidence does not touch the guard's argument.

Detection is a different question with different costs, so it gets a different
test: `unfilled_screen_fraction` relaxes the colour test and pays for it with a
FLATNESS test. On the posts that matter, though, it is the COLOUR test doing the
work -- once real gameplay is composited in there is no magenta left to measure,
which is what the placement test below demonstrates.
"""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from generation import gameplay

#: Measured in the PUBLISHED word-match reel (item 103, variant 114) at four
#: seconds. Not invented -- read off the file the operator was looking at.
PUBLISHED_UNFILLED = (210, 145, 219)

#: The faintest unfilled screen in the corpus (item 111, spread 41). Detection
#: has to clear this or the defect ships again at the quiet end.
FAINTEST_UNFILLED = (227, 177, 218)


def _frame(colour, *, frac=0.25, patterned=False, size=(360, 640)):
    """
    A dim room with a screen-sized rectangle of `colour` in it.

    `patterned` draws BANDS rather than noise, because that is what the thing
    being excluded actually looks like. Uniform noise is a poor model of a
    printed surface: averaging three channels pulls its deviation down -- +-70
    per channel measures only 24 -- so a noise-based test would quietly assert
    much less than it appears to.
    """
    w, h = size
    px = np.full((h, w, 3), 40, dtype=np.uint8)
    px[:, :, 2] = 60
    side = int((h * w * frac) ** 0.5)
    y0, x0 = (h - side) // 2, (w - side) // 2
    patch = np.full((side, side, 3), colour, dtype=np.int32)
    if patterned:
        rows = np.arange(side)[:, None]
        patch = np.where((rows // 6) % 2 == 0, patch, patch * 0.45)
    px[y0 : y0 + side, x0 : x0 + side] = np.clip(patch, 0, 255).astype(np.uint8)
    return Image.fromarray(px)


# ---------------------------------------------------------------------------
# The colours that actually shipped
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "colour, label",
    [
        (PUBLISHED_UNFILLED, "the published word-match reel"),
        (FAINTEST_UNFILLED, "the faintest unfilled screen in the corpus"),
        (gameplay.GAMEPLAY_KEY, "pure key, which must still be caught"),
    ],
)
def test_the_screens_that_shipped_are_detected(colour, label):
    assert gameplay.unfilled_screen_fraction(_frame(colour)) > 0.0, label


def test_the_strict_placement_mask_still_misses_them():
    """
    The reason a second detector had to exist, pinned rather than asserted in
    prose. If this ever goes green, `_key_mask` has been loosened and
    `test_the_key_threshold_is_not_loosened_to_paper_over_this` should have
    caught it first.
    """
    px = np.asarray(_frame(PUBLISHED_UNFILLED).convert("RGB"))
    assert not gameplay._key_mask(px).any(), (
        "the placement mask now sees the shipped screen -- if that is "
        "deliberate, this whole detector may be redundant"
    )


# ---------------------------------------------------------------------------
# Flatness is what makes the relaxed colour test safe
# ---------------------------------------------------------------------------


def test_a_screen_that_was_correctly_filled_reports_nothing(tmp_path):
    """
    THE PROPERTY THAT MATTERS, and the one that is actually true end to end.

    An earlier version of this test asserted that a TEXTURED patch of the same
    hue is rejected by the flatness test. That case was contrived -- the dark
    half of a banded patch fails `_MIN_KEY_LEVEL`, leaving one flat stripe that
    is correctly reported -- and it was asserting a protection this detector has
    not actually been shown to have. `_UNFILLED_MAX_STDDEV` says so in its own
    note: the low side is measured, the high side is not.

    What IS demonstrable is the case the check exists to distinguish: run a real
    screenshot through `place_gameplay` and the magenta is gone, so there is no
    candidate region left to measure at all. That is why correctly placed posts
    never appear in this finding -- the colour test does the work, not the
    flatness test.
    """
    scene = tmp_path / "scene.png"
    _frame(gameplay.GAMEPLAY_KEY, frac=0.25).save(scene)
    assert gameplay.unfilled_screen_fraction(Image.open(scene)) > 0.0, (
        "the unplaced scene should report a hole"
    )

    shot = tmp_path / "shot.png"
    rng = np.random.default_rng(7)
    Image.fromarray(
        rng.integers(0, 255, (180, 320, 3), dtype=np.uint8)
    ).save(shot)

    placed = gameplay.place_gameplay(
        scene, shot, tmp_path / "placed.png", require_orientation=None
    )
    assert gameplay.unfilled_screen_fraction(Image.open(placed)) == 0.0, (
        "a screen with real gameplay composited into it was still reported as "
        "an unfilled hole"
    )


def test_a_region_too_small_to_be_a_screen_is_ignored():
    """A magenta trinket is not a phone. `MIN_SCREEN_FRACTION`'s job."""
    tiny = gameplay.unfilled_screen_fraction(
        _frame(gameplay.GAMEPLAY_KEY, frac=0.001)
    )
    assert tiny == 0.0


# ---------------------------------------------------------------------------
# What must never be reported
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "colour, label",
    [
        ((116, 2, 167), "Gin Rummy Super's brand purple #7402A7"),
        ((172, 0, 0), "Word Match's red #AC0000"),
        ((200, 150, 140), "a skin midtone"),
        ((154, 107, 67), "oak"),
        ((59, 90, 140), "denim"),
    ],
)
def test_ordinary_surfaces_are_never_reported(colour, label):
    assert gameplay.unfilled_screen_fraction(_frame(colour)) == 0.0, label


def test_unreadable_input_returns_zero_rather_than_raising():
    """
    `has_key_screen`'s rule, restated: a detector that aborts the run it is
    auditing is a worse failure than the one it looks for.
    """
    assert gameplay.unfilled_screen_fraction(np.zeros((4, 4))) == 0.0
    assert gameplay.unfilled_screen_fraction(object()) == 0.0


# ---------------------------------------------------------------------------
# Placement: fill the screen instead of detecting the hole afterwards
# ---------------------------------------------------------------------------


def _shaded(colour, *, frac=0.25, size=(360, 640)):
    """
    The same hue as a screen, but lit like an object.

    This is the cushion `test_the_key_threshold_is_not_loosened_to_paper_over_
    this` warns about: a purple surface under room light, carrying the shading
    that any real object has and a rendered "flat, evenly lit magenta field"
    does not.
    """
    w, h = size
    px = np.full((h, w, 3), 40, dtype=np.uint8)
    px[:, :, 2] = 60
    side = int((h * w * frac) ** 0.5)
    y0, x0 = (h - side) // 2, (w - side) // 2
    rng = np.random.default_rng(1)
    patch = np.full((side, side, 3), colour, dtype=np.float64)
    patch *= 0.55 + 0.45 * rng.random((side, side, 1))
    px[y0 : y0 + side, x0 : x0 + side] = np.clip(patch, 0, 255).astype(np.uint8)
    return px


def test_placement_still_takes_a_strict_key_exactly_as_before():
    """
    Tier 1 is unchanged. Every render that works today must keep working, so
    this asserts the strict mask alone would also have found it.
    """
    px = np.asarray(_frame(gameplay.GAMEPLAY_KEY).convert("RGB"))
    strict = gameplay._largest_region(gameplay._key_mask(px))
    assert strict.sum() >= gameplay.MIN_SCREEN_FRACTION * strict.size
    assert gameplay.screen_region(px) is not None


@pytest.mark.parametrize(
    "colour, label",
    [(PUBLISHED_UNFILLED, "the published word-match reel"),
     (FAINTEST_UNFILLED, "the faintest screen in the corpus")],
)
def test_placement_now_finds_the_screens_it_used_to_skip(colour, label):
    """
    THE CREDITS THIS STOPS WASTING. These renders were paid for, carried a real
    screen, and were thrown away as "a shot with no phone in it".
    """
    px = np.asarray(_frame(colour).convert("RGB"))
    assert not gameplay._key_mask(px).any(), (
        "the strict mask now sees this, so tier 2 is not what is being tested"
    )
    assert gameplay.screen_region(px) is not None, label


def test_placement_refuses_a_shaded_purple_object():
    """
    THE GUARD'S CASE: Gin Rummy Super's own UI purple on a lit surface.

    Two mechanisms reject it and both matter. Shading drops much of the surface
    below `_MIN_KEY_LEVEL` -- that floor is on `min(R, B)`, and 150/175 has
    little room above 120 -- which shrinks the surviving region to 0.2% of the
    frame, under the screen floor. What is left is then flat enough only
    because it is a fragment.

    WHAT THIS TEST DELIBERATELY DOES NOT CLAIM: that a BRIGHT magenta-hued field
    with a gradient across it is rejected. It is not, and it must not be. A real
    screen in a photograph carries reflections and falloff -- `place_gameplay`
    preserves exactly that glare on purpose -- so a detector that refused
    gradients would refuse the screens it exists to find. A bright, screen-sized,
    magenta-hued field IS a screen for this system's purposes, shaded or not.
    """
    assert gameplay.screen_region(_shaded((150, 85, 175))) is None, (
        "a shaded purple object was accepted as a phone screen"
    )


def test_a_desaturated_screen_gets_real_gameplay_placed_into_it(tmp_path):
    """
    End to end, and stated the way the operator stated it: the game screenshot
    ends up ON the phone screen, and what publishes carries no magenta hole.
    """
    scene = tmp_path / "scene.png"
    _frame(PUBLISHED_UNFILLED).save(scene)
    assert gameplay.unfilled_screen_fraction(Image.open(scene)) > 0.0

    shot = tmp_path / "shot.png"
    rng = np.random.default_rng(3)
    Image.fromarray(
        rng.integers(0, 255, (180, 320, 3), dtype=np.uint8)
    ).save(shot)

    placed = gameplay.place_gameplay(
        scene, shot, tmp_path / "out.png", require_orientation=None
    )
    assert gameplay.unfilled_screen_fraction(Image.open(placed)) == 0.0, (
        "the screen was filled and the artifact still reports a hole"
    )


def test_a_desaturated_clip_gets_the_recording_placed_into_it(tmp_path):
    """
    THE VIDEO HALF, end to end, because the reels are what reached the feed.

    `clip_has_key_screen` is the gate that failed silently: it asked the strict
    mask whether each sampled frame had a screen, got False on a real one, and
    reported "a shot with no phone in it" -- so `place_gameplay_clip` was never
    called and the raw screen shipped. This builds a clip at the colour that
    actually published and drives the whole path.
    """
    import subprocess

    from generation import gameplay_video
    from ops.child_env import ffmpeg_env
    from ops.install_ffmpeg import FFMPEG

    def _encode(image_path, out, seconds=4):
        subprocess.run(
            [str(FFMPEG), "-y", "-loop", "1", "-i", str(image_path), "-t",
             str(seconds), "-r", "30", "-c:v", "libx264", "-pix_fmt",
             "yuv420p", "-crf", "24", str(out)],
            capture_output=True, env=ffmpeg_env(),
        )
        return out

    scene = tmp_path / "scene.png"
    px = np.full((640, 360, 3), 40, dtype=np.uint8)
    px[:, :, 2] = 60
    # A LANDSCAPE screen, as the games are played.
    px[258:382, 70:290] = PUBLISHED_UNFILLED
    Image.fromarray(px).save(scene)
    clip = _encode(scene, tmp_path / "clip.mp4")
    if not clip.is_file():
        pytest.skip("ffmpeg unavailable in this environment")

    assert gameplay_video.clip_has_key_screen(clip), (
        "the clip carries the exact screen colour that published, and the "
        "placement path still cannot see it"
    )

    shot = tmp_path / "rec.png"
    rng = np.random.default_rng(5)
    Image.fromarray(
        rng.integers(0, 255, (240, 428, 3), dtype=np.uint8)
    ).save(shot)
    recording = _encode(shot, tmp_path / "rec.mp4")

    out = gameplay_video.place_gameplay_clip(
        clip, recording, tmp_path / "out.mp4",
        require_orientation="landscape", window=(0.0, 4.0),
    )

    frame = tmp_path / "check.jpg"
    subprocess.run(
        [str(FFMPEG), "-y", "-ss", "2", "-i", str(out), "-frames:v", "1",
         str(frame)],
        capture_output=True, env=ffmpeg_env(),
    )
    assert frame.is_file()
    assert gameplay.unfilled_screen_fraction(Image.open(frame)) == 0.0, (
        "the recording was placed and the cut still shows a hole"
    )


@pytest.mark.parametrize(
    "colour",
    [(132, 62, 176), (140, 104, 178), (80, 26, 138)],
    ids=["panel-top", "panel-highlight", "panel-shadow"],
)
def test_gin_rummy_super_option_panels_are_not_unfilled_screens(colour):
    """
    2026-11-22: GRS's game-look template panels (hue 269-277) passed the relaxed
    colour test, and 23 correctly rendered posts were declined as unfilled screens.
    Measured off variant 995 (`tpl:this_or_that:deck`), a clean image.
    """
    assert gameplay.unfilled_screen_fraction(_frame(colour)) == 0.0


def test_a_one_pixel_key_hued_line_is_not_a_screen():
    """2026-11-22: a GRS panel's 1-px top highlight, dilated, crossed the size floor (keyfill 0.14)."""
    px = np.full((1350, 1080, 3), 40, dtype=np.uint8)
    px[692, 95:984] = (141, 95, 144)
    assert gameplay.unfilled_screen_fraction(Image.fromarray(px)) == 0.0
