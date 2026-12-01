"""
The feed safe zone (operator 2026-12-01: "check that the image is not cut when
displayed on the users feed"). See `generation/safe_zone.py` for the [M]
evidence behind the crops and why this is a layout rule, not a claim.

Every registered feed template of every asset is rendered from its REAL bank
and must keep every recorded headline, kicker, logo, CTA and piece of
information inside the zone, with no logo over text. `_save` raises on a
violation, so a template that breaks the rule cannot reach a post either.
"""

from __future__ import annotations

import pathlib

import pytest
from PIL import Image, ImageDraw, ImageFont

from generation import grs_image_lane as L
from generation import safe_zone
from generation.brand_kit import load_brand_kit

ASSETS = [s for s in ("ginrummysuper", "word-match", "clickbid", "blitzmate", "e4-chess-trainer")
          if L.config(s)]


def _keys(cfg: dict, template: str, *, all_keys: bool) -> list[str]:
    if template in L._BANK:
        keys = [e["key"] for e in L._bank(cfg, template)]
        return keys if all_keys else keys[:1]
    if template == "minigame_carousel":
        return ["tour"]
    seeds = ["1", "2", "3", "7", "11"] if all_keys else ["1"]
    return seeds


def _cases(all_keys: bool):
    for slug in ASSETS:
        cfg = L.config(slug) or {}
        vendor = set(cfg.get("vendor_templates") or ())
        for template, n in (cfg.get("targets_per_week") or {}).items():
            if n <= 0 or template in vendor or not L.registered(template, slug):
                continue
            for key in _keys(cfg, template, all_keys=all_keys):
                yield pytest.param(slug, template, key, id=f"{slug}:{template}:{key}")


def _render(slug, template, key, tmp_path):
    kit = load_brand_kit(slug)
    built = L.build(kit, asset_slug=slug, template=template, key=key,
                    content_format="single_image", work=tmp_path / "w")
    assert built.slides
    for s in built.slides:
        assert Image.open(s).size == (1080, 1350)


@pytest.mark.parametrize("slug,template,key", list(_cases(all_keys=False)))
def test_every_feed_template_keeps_information_inside_the_safe_zone(slug, template, key, tmp_path):
    _render(slug, template, key, tmp_path)


@pytest.mark.slow
@pytest.mark.parametrize("slug,template,key", list(_cases(all_keys=True)))
def test_every_bank_entry_keeps_information_inside_the_safe_zone(slug, template, key, tmp_path):
    _render(slug, template, key, tmp_path)


def test_the_zone_is_the_intersection_of_the_square_and_the_grid_crop():
    # 1080x1350: square crop loses 135px top and bottom, the 3:4 grid ~34px a side.
    assert safe_zone.safe_box(1080, 1350) == (58, 159, 1022, 1191)
    assert safe_zone.safe_box(1080, 1920) is None          # a Story: its own insets


def test_text_drawn_outside_the_zone_is_refused():
    img = Image.new("RGB", (1080, 1350))
    with safe_zone.recording():
        ImageDraw.Draw(img).text((100, 40), "Cut off", font=ImageFont.load_default(size=40))
        with pytest.raises(safe_zone.UnsafeLayout, match="Cut off"):
            safe_zone.check(img)


def test_text_on_a_layer_is_measured_where_the_layer_lands():
    img = Image.new("RGB", (1080, 1350))
    with safe_zone.recording():
        layer = Image.new("RGBA", (1080, 1350), (0, 0, 0, 0))
        ImageDraw.Draw(layer).text((100, 1100), "Low", font=ImageFont.load_default(size=40))
        safe_zone.check(layer)                               # inside, on the layer
        img.paste(layer, (0, 150), layer)                    # pushed down past y 1191
        with pytest.raises(safe_zone.UnsafeLayout, match="Low"):
            safe_zone.check(img)


def test_a_logo_over_text_is_refused():
    img = Image.new("RGB", (1080, 1350))
    with safe_zone.recording():
        ImageDraw.Draw(img).text((400, 600), "Headline", font=ImageFont.load_default(size=60))
        safe_zone.mark(img, "logo", "logo", (420, 590, 600, 700))
        with pytest.raises(safe_zone.UnsafeLayout, match="overlaps"):
            safe_zone.check(img)


def test_nothing_is_recorded_outside_a_recording():
    img = Image.new("RGB", (1080, 1350))
    ImageDraw.Draw(img).text((0, 0), "Free", font=ImageFont.load_default(size=40))
    assert safe_zone.active() is None
    assert safe_zone.violations(img) == []


# --------------------------------------------------------------------------- AI-image overlay


def _photo(size):
    import random

    rnd = random.Random(3)
    img = Image.new("RGB", size, (40, 32, 60))
    d = ImageDraw.Draw(img)
    for _ in range(40):          # soft blobs: a photographic-ish, low-edge ground
        x, y = rnd.randrange(size[0]), rnd.randrange(size[1])
        r = rnd.randrange(80, 300)
        d.ellipse([x - r, y - r, x + r, y + r], fill=(rnd.randrange(30, 90),) * 3)
    from PIL import ImageFilter

    return img.filter(ImageFilter.GaussianBlur(40))


@pytest.mark.parametrize("avoid", [None, (0.1, 0.05, 0.9, 0.62), (0.1, 0.05, 0.9, 0.80)])
def test_composited_headline_and_logo_stay_in_the_zone_and_apart(avoid):
    """Item 861's shape: the headline pushed down under the phone, the logo bottom-right."""
    from generation import compositing

    kit = load_brand_kit("oliver-vip-gin")
    canvas = _photo((1856, 2304))
    compositing._render(canvas, brand_kit=kit, headline="Save up or play tonight?",
                        cta="Saver or climber? Tell me", safe_margin_ratio=compositing.SAFE_MARGIN_RATIO,
                        logo_width_ratio=0.18, avoid=avoid)       # raises UnsafeLayout on a violation


def test_the_logo_leaves_a_corner_where_the_model_drew_words():
    from generation import compositing

    kit = load_brand_kit("oliver-vip-gin")
    canvas = _photo((1856, 2304))
    d = ImageDraw.Draw(canvas)
    font = ImageFont.load_default(size=90)
    for i in range(4):           # a model-drawn headline band across the bottom right
        d.text((900, 1700 + i * 110), "Save up tonight?", font=font, fill=(255, 255, 255))
    logo = compositing._logo_image(canvas, kit, 0.18)
    margins = compositing._margins(*canvas.size, compositing.SAFE_MARGIN_RATIO)
    box = compositing._calmest_logo_box(canvas, logo, margins)
    assert box != compositing._logo_box(canvas, logo, margins)    # not bottom-right
    zone = safe_zone.safe_box(*canvas.size)
    assert zone[0] <= box[0] and zone[1] <= box[1] and box[2] <= zone[2] and box[3] <= zone[3]


def test_a_calm_picture_keeps_the_logo_bottom_right():
    from generation import compositing

    kit = load_brand_kit("oliver-vip-gin")
    canvas = _photo((1856, 2304))
    logo = compositing._logo_image(canvas, kit, 0.18)
    margins = compositing._margins(*canvas.size, compositing.SAFE_MARGIN_RATIO)
    assert compositing._calmest_logo_box(canvas, logo, margins) == compositing._logo_box(canvas, logo, margins)
