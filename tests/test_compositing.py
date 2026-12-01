"""
The layout system: three formats, real pixels, and text that cannot overflow.

How these tests look at the output
------------------------------------
By reading PIXELS, not by trusting the calls. Asserting that `draw.text` was
invoked proves the code ran; it does not prove anything reached the canvas at a
position a human would see. Every "is it there" assertion below compares a
region of the rendered image against the same region of a control render made
with the element removed -- so a headline drawn off-canvas, drawn in the
background colour, or drawn at 0px fails, and only "visibly present" passes.

The overflow tests are the ones worth reading. Pillow draws outside the canvas
without complaint, so a headline that runs off the bottom edge produces a valid
JPEG, a passing spec gate and a broken post.
"""

from __future__ import annotations

import pathlib

import pytest
from PIL import Image

from generation import compositing
from generation.brand_kit import load_brand_kit
from generation.compositing import LAYOUTS, composite_image, composite_layout

FIXTURE_KIT = pathlib.Path(__file__).parent / "fixtures" / "generation" / "brandkit"

HEADLINE = "Deal yourself in"
CTA = "Free on the App Store"

#: A headline no safe area can hold at full size. Not a synthetic 'x' * 500 --
#: a plausible over-long headline, because the wrap path behaves differently on
#: text with word boundaries and that is the text a copywriter produces.
LONG_HEADLINE = (
    "Deal yourself in this Sunday afternoon and play a long unhurried hand of "
    "gin rummy with someone you have not spoken to in far too long, the way "
    "the two of you used to at the kitchen table every single weekend"
)


@pytest.fixture()
def kit(tmp_path):
    import shutil

    root = tmp_path / "brand"
    shutil.copytree(FIXTURE_KIT, root / "grs")
    return load_brand_kit("grs", root=root)


@pytest.fixture()
def background(tmp_path) -> pathlib.Path:
    """A flat, dark, KNOWN background so any drawn pixel is detectable."""
    path = tmp_path / "bg.png"
    Image.new("RGB", (1536, 1536), (22, 11, 51)).save(path)
    return path


#: Per-pixel difference below which two JPEG renders count as the same.
#:
#: MEASURED, not guessed. Comparing a render against one with the logo removed,
#: the "empty" trim edge beyond the logo showed a maximum per-channel difference
#: of 7/3/11 and ZERO pixels above 12 -- JPEG quantisation ringing bleeding
#: across 8x8 DCT block boundaries near a high-contrast edge. An exact-equality
#: comparison on a lossy format reports that as content, which is what the first
#: version of this file did and why three logo tests failed against a renderer
#: that was correct. Drawn text and a pasted logo differ by far more than this.
JPEG_NOISE_FLOOR = 12


def region_differs(a: Image.Image, b: Image.Image, box, *, min_pixels: int = 1) -> bool:
    """True when `box` contains at least `min_pixels` genuinely-changed pixels."""
    from PIL import ImageChops

    diff = ImageChops.difference(a.crop(box), b.crop(box)).convert("L")
    changed = sum(diff.histogram()[JPEG_NOISE_FLOOR + 1 :])
    return changed >= min_pixels


def rendered(tmp_path, background, kit, layout, **overrides) -> Image.Image:
    args = {"headline": HEADLINE, "cta": CTA}
    args.update(overrides)
    out = tmp_path / f"out-{layout}-{abs(hash(tuple(sorted(args.items()))))}.jpg"
    composite_layout(background, out, layout=layout, brand_kit=kit, **args)
    return Image.open(out).convert("RGB")


# ---------------------------------------------------------------------------
# 1. Exact dimensions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "layout,size",
    [("feed", (1080, 1350)), ("story", (1080, 1920)), ("square", (1080, 1080))],
)
def test_each_layout_produces_exactly_its_dimensions(
    tmp_path, background, kit, layout, size
):
    out = tmp_path / f"{layout}.jpg"
    composite_layout(
        background, out, layout=layout, brand_kit=kit, headline=HEADLINE, cta=CTA
    )
    with Image.open(out) as image:
        assert image.size == size


@pytest.mark.parametrize("layout", list(LAYOUTS))
def test_a_wildly_wrong_aspect_background_still_yields_exact_dimensions(
    tmp_path, kit, layout
):
    """
    Cover-fit, not letterbox. A 3:1 panorama and a 1:3 column both have to come
    out at the format's exact size with no bars -- bars on a social post read as
    a mistake, and a distorted logo is worse.
    """
    for name, size in (("wide", (2400, 800)), ("tall", (800, 2400))):
        source = tmp_path / f"{name}.png"
        Image.new("RGB", size, (22, 11, 51)).save(source)
        out = tmp_path / f"{name}-{layout}.jpg"
        composite_layout(
            source, out, layout=layout, brand_kit=kit, headline=HEADLINE, cta=CTA
        )
        with Image.open(out) as image:
            assert image.size == LAYOUTS[layout].size


def test_cover_fitting_does_not_distort_the_background(tmp_path, kit):
    """
    A circle must stay a circle. Non-uniform scaling would satisfy every
    dimension assertion above while making every logo and face in the artwork
    subtly wrong -- the kind of defect that looks like "the model is bad at
    hands" rather than like a bug in our code.
    """
    from PIL import ImageDraw

    from generation.brand_kit import BrandKit

    source = tmp_path / "circle.png"
    image = Image.new("RGB", (2400, 800), (0, 0, 0))
    # CENTRED in the source, so the centre-crop keeps the whole circle. Placed
    # off-centre (as the first version of this test had it) the crop clips one
    # side and the measured width is the crop's, not the scaling's -- the test
    # would then fail for a reason that has nothing to do with distortion.
    ImageDraw.Draw(image).ellipse([900, 100, 1500, 700], fill=(255, 255, 255))
    image.save(source)

    # No logo and no text: both are bright marks that the luminance threshold
    # below would measure as part of the circle. The first version of this test
    # left the logo on and measured 810x875 for a circle that was, in fact,
    # perfectly round.
    bare = BrandKit(font_path=kit.font_path, palette=kit.palette)

    out = tmp_path / "circle-square.jpg"
    composite_layout(source, out, layout="square", brand_kit=bare, headline="", cta="")
    with Image.open(out).convert("L") as result:
        bbox = result.point(lambda p: 255 if p > 128 else 0).getbbox()
    width, height = bbox[2] - bbox[0], bbox[3] - bbox[1]
    assert abs(width - height) / max(width, height) < 0.03, (
        f"the circle came out {width}x{height} -- the background was stretched"
    )


# ---------------------------------------------------------------------------
# 2. Headline, CTA and logo are visibly present
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("layout", list(LAYOUTS))
def test_the_headline_is_drawn_in_the_upper_safe_area(
    tmp_path, background, kit, layout
):
    with_text = rendered(tmp_path, background, kit, layout)
    without = rendered(tmp_path, background, kit, layout, headline="")

    spec = LAYOUTS[layout]
    margin = int(min(spec.size) * spec.safe_margin_ratio)
    box = (margin, margin, spec.width - margin, margin + int(spec.height * 0.34))
    assert region_differs(with_text, without, box), (
        "nothing was drawn in the headline region -- a headline off-canvas or "
        "in the background colour produces a valid JPEG and a broken post"
    )


@pytest.mark.parametrize("layout", list(LAYOUTS))
def test_the_cta_is_drawn_and_is_not_the_headline(
    tmp_path, background, kit, layout
):
    """
    Two assertions in one, and the second is the load-bearing one: comparing
    against a render with the CTA removed but the headline intact means a CTA
    that overlapped the headline, or was never drawn at all, fails.
    """
    both = rendered(tmp_path, background, kit, layout)
    headline_only = rendered(tmp_path, background, kit, layout, cta="")

    spec = LAYOUTS[layout]
    margin = int(min(spec.size) * spec.safe_margin_ratio)
    box = (margin, margin, spec.width - margin, spec.height - margin)
    assert region_differs(both, headline_only, box)


@pytest.mark.parametrize("layout", list(LAYOUTS))
def test_the_logo_lands_in_the_bottom_right_inside_the_margin(
    tmp_path, background, kit, layout
):
    from generation.brand_kit import BrandKit

    spec = LAYOUTS[layout]
    with_logo = rendered(tmp_path, background, kit, layout)

    no_logo_kit = BrandKit(
        logo_path=None,
        font_path=kit.font_path,
        body_font_path=kit.body_font_path,
        palette=kit.palette,
        loaded_from_disk=True,
    )
    out = tmp_path / f"nologo-{layout}.jpg"
    composite_layout(
        background, out, layout=layout, brand_kit=no_logo_kit,
        headline=HEADLINE, cta=CTA,
    )
    without_logo = Image.open(out).convert("RGB")

    margin = int(min(spec.size) * spec.safe_margin_ratio)
    logo_w = int(spec.width * spec.logo_width_ratio)
    box = (
        spec.width - margin - logo_w,
        spec.height - margin - logo_w,
        spec.width - margin,
        spec.height - margin,
    )
    assert region_differs(with_logo, without_logo, box)

    # And nothing of it spills into the margin itself.
    edge = (spec.width - margin + 1, 0, spec.width, spec.height)
    assert not region_differs(with_logo, without_logo, edge), (
        "the logo crosses the safe margin into the trim edge"
    )


# ---------------------------------------------------------------------------
# 3. Text never overflows
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("layout", list(LAYOUTS))
def test_a_long_headline_never_leaves_the_canvas(
    tmp_path, background, kit, layout
):
    """
    The failure mode is silent: Pillow draws outside the canvas without error,
    so an overflowing headline yields a valid JPEG that passes the spec gate.

    The bottom band is checked against a control with no headline at all -- if
    the headline reached down there, the two renders differ.
    """
    long_render = rendered(tmp_path, background, kit, layout, headline=LONG_HEADLINE)
    no_headline = rendered(tmp_path, background, kit, layout, headline="", cta="")

    spec = LAYOUTS[layout]
    reserved_bottom = int(spec.height * 0.34) + int(spec.height * 0.14) + int(
        min(spec.size) * spec.safe_margin_ratio
    )
    # Below everything the renderer reserves, and above the logo's corner.
    band = (0, reserved_bottom + 40, spec.width // 2, spec.height)
    assert not region_differs(long_render, no_headline, band), (
        "the long headline rendered below the space reserved for it"
    )


@pytest.mark.parametrize("layout", list(LAYOUTS))
def test_a_long_headline_shrinks_rather_than_being_dropped(
    tmp_path, background, kit, layout
):
    """
    Non-vacuity for the test above. "Nothing below the reserved band" is also
    satisfied by a renderer that draws nothing at all, so the headline region
    must still be non-empty.
    """
    long_render = rendered(tmp_path, background, kit, layout, headline=LONG_HEADLINE)
    no_headline = rendered(tmp_path, background, kit, layout, headline="")

    spec = LAYOUTS[layout]
    margin = int(min(spec.size) * spec.safe_margin_ratio)
    box = (margin, margin, spec.width - margin, margin + int(spec.height * 0.34))
    assert region_differs(long_render, no_headline, box)


@pytest.mark.parametrize("layout", list(LAYOUTS))
def test_a_long_headline_does_not_push_the_cta_off_the_canvas(
    tmp_path, background, kit, layout
):
    """
    The CTA is what the post is FOR. Reserving its band up front, rather than
    letting the headline take what it wants, is the only reason a 40-word
    headline cannot displace it.
    """
    long_render = rendered(tmp_path, background, kit, layout, headline=LONG_HEADLINE)
    no_cta = rendered(
        tmp_path, background, kit, layout, headline=LONG_HEADLINE, cta=""
    )
    spec = LAYOUTS[layout]
    margin = int(min(spec.size) * spec.safe_margin_ratio)
    box = (margin, margin, spec.width - margin, spec.height - margin)
    assert region_differs(long_render, no_cta, box)


def test_a_single_unbreakable_word_wider_than_the_canvas_is_not_dropped(
    tmp_path, background, kit
):
    """
    Wrapping cannot help a word with no spaces in it, so the shrink pass has to.
    Emitting it on its own line rather than splitting mid-glyph is deliberate:
    a hyphen inserted at an arbitrary index is a typographic error we chose.
    """
    word = "Supercalifragilisticexpialidociousginrummytournament"
    # 2026-12-01: still never dropped or hyphenated -- and a word that runs off
    # the canvas is now REFUSED by the feed safe-zone check rather than
    # published cut, which is the "operator should see it" outcome this test
    # was written for (`generation.safe_zone`).
    from generation import safe_zone

    with pytest.raises(safe_zone.UnsafeLayout, match="Supercalifragilistic"):
        rendered(tmp_path, background, kit, "feed", headline=word)
    fits = "Supercalifragilistic"
    with_word = rendered(tmp_path, background, kit, "feed", headline=fits)
    without = rendered(tmp_path, background, kit, "feed", headline="")
    spec = LAYOUTS["feed"]
    margin = int(min(spec.size) * spec.safe_margin_ratio)
    box = (margin, margin, spec.width - margin, margin + int(spec.height * 0.34))
    assert region_differs(with_word, without, box)


def test_the_shrink_floor_is_documented_as_a_default_not_a_measurement():
    """
    There is no measured legibility floor in this project's evidence base.
    Inventing one and writing it as a bare number is how folklore enters a
    codebase -- the same guard 03-03 put on the phash constants.
    """
    import inspect

    source = inspect.getsource(compositing)
    marker = source.index("MIN_HEADLINE_RATIO")
    preamble = source[max(0, marker - 700) : marker]
    assert "ENGINEERING DEFAULT" in preamble
    assert "not an evidence-derived" in preamble


# ---------------------------------------------------------------------------
# 4. The text comes from the copy object and nowhere else
# ---------------------------------------------------------------------------


def test_the_drawn_headline_is_the_copyset_field(tmp_path, background, kit):
    """
    REQ-025's compositing half, tied to the copywriter: what gets DRAWN is the
    CopySet's own fields. Two different hooks must produce two different images;
    if the renderer ignored its argument they would be byte-identical.
    """
    from generation.copy import CopySet

    a = CopySet(
        hook="Deal yourself in", caption="0123456789ab", cta="Play free", hashtags=[]
    )
    b = CopySet(
        hook="Knock when you are ready",
        caption="0123456789ab",
        cta="Play free",
        hashtags=[],
    )

    outs = []
    for i, copy_set in enumerate((a, b)):
        out = tmp_path / f"copy-{i}.jpg"
        composite_layout(
            background,
            out,
            layout="feed",
            brand_kit=kit,
            headline=copy_set.hook,
            cta=copy_set.cta,
        )
        outs.append(out.read_bytes())

    assert outs[0] != outs[1]


def test_compositing_never_imports_the_brief_builder():
    """
    Structural, not conventional. The generation brief and the composited text
    are the two halves REQ-025 keeps apart; a compositing module that could read
    the brief is one edit away from drawing what the brief asked the model for.

    AST, not a substring scan -- and the first version of this test learned why
    the hard way. `compositing.py`'s docstring EXPLAINS its relationship to
    `briefs.py`, so a text search flags the prose that documents the rule, and
    the obvious fix is to delete the explanation. That is 03-01's recorded
    lesson (never search a region you did not delimit) arriving a second time in
    the same package.
    """
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(compositing))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
            imported.update(alias.name for alias in node.names)

    assert not {name for name in imported if "brief" in name.lower()}, (
        f"compositing imports from the brief side of REQ-025: {sorted(imported)}"
    )

    # And no real call to the builder, docstrings excluded.
    calls = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and getattr(n.func, "id", getattr(n.func, "attr", "")) == "build_generation_brief"
    ]
    assert not calls


# ---------------------------------------------------------------------------
# 5. The tracer entry point is untouched
# ---------------------------------------------------------------------------


def test_composite_image_still_keeps_the_models_own_canvas(
    tmp_path, background, kit
):
    """
    03-01's path. `composite_image` does NOT resize -- the spec gate judges
    aspect and edge bounds on whatever the vendor produced, and silently
    reformatting here would change what that gate is looking at.
    """
    out = tmp_path / "native.jpg"
    composite_image(background, out, brand_kit=kit, headline=HEADLINE, cta=CTA)
    with Image.open(out) as image:
        assert image.size == (1536, 1536)


def test_both_entry_points_share_one_renderer():
    """
    A layout change that applied to one and not the other would mean two text
    engines, and the one nobody looks at is the one that rots.
    """
    import inspect

    for fn in (compositing.composite_image, compositing.composite_layout):
        assert "_render(" in inspect.getsource(fn)


def test_a_scrim_darkens_the_text_region_on_a_bright_background(kit, tmp_path):
    """
    The contrast fix (2026-09-13). White headline text on a bright still used to
    vanish -- the "white on a near-white plate" defect the D-68 A/B rejected.
    `_scrim_behind` now lays a semi-transparent dark panel behind the text, so on
    a PURE WHITE background the text region must contain a mass of dark pixels
    (the scrim ~95L) that could only be the panel -- without it, white-on-white
    leaves the region uniformly bright and the headline is invisible.
    """
    white = tmp_path / "white.png"
    Image.new("RGB", (1536, 1536), (255, 255, 255)).save(white)
    out = composite_image(
        white,
        tmp_path / "out.jpg",
        brand_kit=kit,
        headline="Read the discards before you knock",
        cta="Play a hand now",
    )
    lum = Image.open(out).convert("L")
    w, h = lum.size
    top_band = lum.crop((0, 0, w, int(h * 0.5)))  # headline + CTA live up here
    dark_pixels = sum(top_band.histogram()[:140])  # count luminance bins 0..139
    assert dark_pixels > 2000, (
        "no dark scrim behind the text on a white background -- the headline "
        "would be invisible, which is exactly the defect the scrim prevents"
    )

# ---------------------------------------------------------------------------
# A post with no call to action (2026-09-18)
# ---------------------------------------------------------------------------


def _blank_canvas():
    from PIL import Image

    return Image.new("RGB", (540, 675), (32, 28, 48))


def _kit():
    from generation.brand_kit import load_brand_kit

    return load_brand_kit("clickbid")


def test_a_none_cta_renders_instead_of_crashing():
    """
    THE CRASH THIS FIXES, 2026-09-18 18:42. `_cta_for_composite` correctly
    started returning None for `cta_type: none`, and `_wrap` calls
    `text.split()` -- so word-match's generate stage died with "'NoneType'
    object has no attribute 'split'" several frames deep, with the real cause
    (a policy decision about CTAs) nowhere in the message.
    """
    from generation.compositing import _render

    img = _render(
        _blank_canvas(),
        brand_kit=_kit(),
        headline="A headline.",
        cta=None,
        safe_margin_ratio=0.06,
        logo_width_ratio=0.22,
    )
    assert img.size == (540, 675)


def test_an_empty_cta_renders_too():
    from generation.compositing import _render

    assert _render(
        _blank_canvas(),
        brand_kit=_kit(),
        headline="A headline.",
        cta="",
        safe_margin_ratio=0.06,
        logo_width_ratio=0.22,
    )


def test_no_cta_draws_strictly_less_than_a_cta():
    """
    'Renders without crashing' is not the requirement -- it must draw NOTHING
    in the CTA band. Compared by pixels, because a guard that silently drew the
    string 'None' would satisfy every other assertion here.
    """
    from generation.compositing import _render

    kit = _kit()
    with_cta = _render(
        _blank_canvas(), brand_kit=kit, headline="A headline.",
        cta="Add the pass", safe_margin_ratio=0.06, logo_width_ratio=0.22,
    )
    without = _render(
        _blank_canvas(), brand_kit=kit, headline="A headline.",
        cta=None, safe_margin_ratio=0.06, logo_width_ratio=0.22,
    )
    assert list(with_cta.getdata()) != list(without.getdata())

    # STRICTLY LESS INK, measured rather than located. Counting bright pixels
    # is robust to where the CTA band actually lands (which moves with headline
    # length), and it is the assertion that matters: a guard that silently drew
    # the string "None" would pass every other check in this file.
    def ink(img):
        return sum(1 for px in img.convert("L").getdata() if px > 200)

    assert ink(without) < ink(with_cta), (
        "a post with no CTA must draw less than one with a CTA"
    )
    # ...and the difference is the CTA, not the headline or the logo.
    assert ink(without) > 0, "the headline and logo are still drawn"

# ---------------------------------------------------------------------------
# The scrim is MEASURED, not unconditional (2026-09-18)
# ---------------------------------------------------------------------------
#
# Operator: "I don't like the way you overlay text on image (with the white
# text and the dark background which is blocking the image)." The panel was
# painted over EVERY still, so a scene deliberately composed with a clean,
# correctly-lit zone for the type got a box over that zone anyway. The
# guarantee this gives is CONTRAST, not a panel.


def _field(rgb, size=(600, 400)):
    from PIL import Image

    return Image.new("RGB", size, rgb)


BOX = (40, 40, 520, 200)


def test_a_dark_even_region_needs_no_scrim():
    from generation.compositing import _region_carries_its_own_contrast

    assert _region_carries_its_own_contrast(_field((18, 16, 30)), BOX) is True


def test_a_near_white_region_still_gets_one():
    """The exact defect the D-68 A/B rejected: white type on a near-white plate."""
    from generation.compositing import _region_carries_its_own_contrast

    assert _region_carries_its_own_contrast(_field((235, 232, 225)), BOX) is False


def test_mid_grey_gets_one():
    from generation.compositing import _region_carries_its_own_contrast

    assert _region_carries_its_own_contrast(_field((128, 128, 128)), BOX) is False


def test_a_dark_region_with_one_small_highlight_still_gets_one():
    """
    THE CASE THAT BROKE MY FIRST MEASURE. A 40x40 white spot is 0.73% of this
    region -- a 99th-percentile ceiling never saw it, and the standard
    deviation it moved was 20 against a threshold of 42. A spot that small is
    still wider than a letter stroke, and a glyph landing on it is illegible.
    Counting the bright FRACTION catches what a percentile is built to ignore.
    """
    from generation.compositing import _region_carries_its_own_contrast

    img = _field((18, 16, 30))
    for x in range(200, 240):
        for y in range(80, 120):
            img.putpixel((x, y), (255, 255, 255))
    assert _region_carries_its_own_contrast(img, BOX) is False


def test_an_unmeasurable_region_fails_CLOSED():
    """
    A scrim nobody needed costs a less attractive post. Skipping one that was
    needed costs an unreadable one. Degenerate boxes take the scrim.
    """
    from generation.compositing import _region_carries_its_own_contrast

    dark = _field((18, 16, 30))
    assert _region_carries_its_own_contrast(dark, (10, 10, 10, 10)) is False
    assert _region_carries_its_own_contrast(dark, (-50, -50, -40, -40)) is False
    assert _region_carries_its_own_contrast(dark, ("x", 0, 10, 10)) is False


def test_the_scrim_actually_disappears_on_a_clean_dark_scene():
    """
    End to end rather than on the predicate: the rendered pixels must show no
    panel. Measured as darkening -- a scrim is a translucent BLACK rectangle, so
    it can only push the region's mean luminance DOWN.
    """
    from generation.brand_kit import load_brand_kit
    from generation.compositing import _render

    kit = load_brand_kit("clickbid")

    def mean_luma(img, box):
        crop = img.crop(box).convert("L")
        data = list(crop.getdata())
        return sum(data) / len(data)

    dark = _field((18, 16, 30), size=(1080, 1350))
    rendered = _render(
        dark.copy(), brand_kit=kit, headline="Two words.", cta=None,
        safe_margin_ratio=0.06, logo_width_ratio=0.22,
    )
    # Sample a band inside the headline region but away from the glyphs.
    band = (700, 70, 1000, 200)
    assert abs(mean_luma(rendered, band) - mean_luma(dark, band)) < 2.0, (
        "a clean dark scene was darkened, so a scrim was painted over it"
    )
