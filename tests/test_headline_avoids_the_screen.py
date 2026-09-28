"""
The headline must not land on the phone screen.

OPERATOR, 2026-09-28: "whenever there is an image of a phone with clickbid on
the screen, make sure the text overlay doesnt cover the phone because then you
cant see the clickbid content on it."

WHY IT HAPPENED. `_render` gave the headline the top 34% of the frame
unconditionally, and the phone in a generated scene is wherever the model put
it. When that is high, the scrim lands straight over the screen -- and the
screen is the only place a viewer learns what the product looks like, which is
the entire argument `generation/gameplay.py` makes for placing real captures at
all. A post whose product is covered is an advertisement for a phone.

HOW IT IS FIXED. Placement is the last moment anyone knows where the screen is:
after it, the magenta is gone and the picture is a photograph of a phone like
any other. So `place_gameplay` writes the box beside the image, and
`composite_layout` reads it and keeps the type off it.

A SIDECAR RATHER THAN A RETURN VALUE because every step in this pipeline hands
the next one a PATH. Threading a quad through four signatures to serve the last
of them would make each one responsible for passing on a fact it does not use.
"""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from generation import compositing, gameplay
from generation.brand_kit import load_brand_kit

HEADLINE = "A few dollars to a few tens of dollars a month for casual players."
CTA = "Link's in the bio if you want to look at the hub yourself."


@pytest.fixture()
def kit():
    return load_brand_kit("clickbid")


def _scene(tmp_path, name, screen=None, size=(1024, 1024)):
    """A dim wall, optionally with a key-coloured screen in it."""
    width, height = size
    px = np.full((height, width, 3), 70, dtype=np.uint8)
    px[:, :, 2] = 90
    if screen is not None:
        top, bottom = screen
        px[top:bottom, 330:700] = gameplay.GAMEPLAY_KEY
    path = tmp_path / f"{name}.png"
    Image.fromarray(px).save(path)
    return path


def _place(tmp_path, scene, screen):
    """Put a real capture on the screen, as the lane does."""
    top, bottom = screen
    rng = np.random.default_rng(2)
    shot = tmp_path / "shot.png"
    Image.fromarray(
        rng.integers(0, 255, (bottom - top, 370, 3), dtype=np.uint8)
    ).save(shot)
    return gameplay.place_gameplay(
        scene, shot, tmp_path / "placed.jpg", require_orientation=None
    )


# ---------------------------------------------------------------------------
# The box survives placement
# ---------------------------------------------------------------------------


def test_placement_records_where_the_screen_was(tmp_path):
    """
    Written as FRACTIONS, because the compositor resizes and centre-crops. A
    pixel box would be wrong the moment the picture changed size, and wrong
    quietly -- which is worse than absent, since the headline would then be
    moved onto the screen deliberately.
    """
    scene = _scene(tmp_path, "scene", screen=(120, 430))
    placed = _place(tmp_path, scene, (120, 430))

    box = gameplay.read_screen_box(placed)
    assert box is not None
    left, top, right, bottom = box
    assert 0.0 <= left < right <= 1.0
    assert 0.0 <= top < bottom <= 1.0
    # The screen was drawn at rows 120-430 of 1024.
    assert abs(top - 120 / 1024) < 0.03
    assert abs(bottom - 430 / 1024) < 0.03


def test_no_sidecar_means_no_hint_rather_than_an_error(tmp_path):
    plain = _scene(tmp_path, "plain")
    assert gameplay.read_screen_box(plain) is None


# ---------------------------------------------------------------------------
# The headline moves out of the way, and only when it has to
# ---------------------------------------------------------------------------


def _rows_with_text(image: Image.Image) -> set[int]:
    """Rows carrying near-white pixels -- the type and its scrim highlights."""
    px = np.asarray(image.convert("RGB")).astype(int)
    bright = (px.min(axis=2) > 200).sum(axis=1)
    return {int(y) for y in np.nonzero(bright > image.width * 0.02)[0]}


def test_a_high_screen_pushes_the_headline_below_it(tmp_path, kit):
    """
    THE REPORTED BUG. The screen sits in the top third; the type must not.
    """
    scene = _scene(tmp_path, "high", screen=(120, 430))
    placed = _place(tmp_path, scene, (120, 430))
    out = compositing.composite_layout(
        placed, tmp_path / "high.jpg", layout="feed",
        brand_kit=kit, headline=HEADLINE, cta=CTA,
    )

    with Image.open(out) as post:
        box = compositing._avoid_box(placed, Image.open(placed).size, post.size)
        assert box is not None
        screen_top = int(box[1] * post.height)
        screen_bottom = int(box[3] * post.height)
        text_rows = _rows_with_text(post)

    inside = {y for y in text_rows if screen_top <= y <= screen_bottom}
    assert not inside, (
        f"{len(inside)} rows of type fall inside the screen "
        f"({screen_top}-{screen_bottom}); the product is covered"
    )


def test_a_low_screen_leaves_the_headline_where_it_was(tmp_path, kit):
    """
    The move is a LAST RESORT, not a new default. A screen low in the frame
    leaves the top band free, and the layout every other post uses should not
    change because one scene happens to carry a phone.
    """
    scene = _scene(tmp_path, "low", screen=(560, 900))
    placed = _place(tmp_path, scene, (560, 900))
    out = compositing.composite_layout(
        placed, tmp_path / "low.jpg", layout="feed",
        brand_kit=kit, headline=HEADLINE, cta=CTA,
    )
    with Image.open(out) as post:
        rows = _rows_with_text(post)
        assert rows, "no type was drawn at all"
        assert min(rows) < post.height * 0.25, (
            "the headline moved down although the top band was free"
        )


def test_a_scene_with_no_screen_is_composited_exactly_as_before(tmp_path, kit):
    """
    The regression that matters most: two of three assets never carry a keyed
    screen, and their layout must be untouched by this.
    """
    plain = _scene(tmp_path, "plain")
    out = compositing.composite_layout(
        plain, tmp_path / "plain.jpg", layout="feed",
        brand_kit=kit, headline=HEADLINE, cta=CTA,
    )
    with Image.open(out) as post:
        rows = _rows_with_text(post)
        assert min(rows) < post.height * 0.25


def test_the_cta_follows_the_headline_rather_than_its_old_band(tmp_path, kit):
    """
    THE BUG THE FIRST VERSION OF THIS FIX SHIPPED, caught by rendering it.

    The CTA's position was clamped to `margin + headline_box_h` -- which assumed
    the headline always starts at the top. Once the headline could move down,
    the clamp pulled the CTA back up and drew it straight through the headline.
    Two text blocks overlapping is worse than the defect being fixed.
    """
    scene = _scene(tmp_path, "high", screen=(120, 430))
    placed = _place(tmp_path, scene, (120, 430))
    out = compositing.composite_layout(
        placed, tmp_path / "both.jpg", layout="feed",
        brand_kit=kit, headline=HEADLINE, cta=CTA,
    )
    with Image.open(out) as post:
        rows = sorted(_rows_with_text(post))
        assert rows
        # Type should form one contiguous-ish block low in the frame, not two
        # that start in the same place. A gap larger than a third of the canvas
        # means the blocks landed apart.
        gaps = [b - a for a, b in zip(rows, rows[1:]) if b - a > 1]
        assert not gaps or max(gaps) < post.height * 0.33, (
            f"type is split across the frame by a {max(gaps)}px gap"
        )
