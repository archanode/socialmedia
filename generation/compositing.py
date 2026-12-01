"""
Pillow overlay: headline, CTA and logo laid onto a generated background.

This is REQ-025's other half. `briefs.py` refuses to ASK the model for text;
this module is what makes that refusal affordable, because the text still has to
appear and it appears here -- rendered by a font engine that spells correctly
every time, in the brand's own typeface, at a position we chose.

Two entry points, and the difference between them is the canvas:

  `composite_image`  keeps the model's own canvas and draws on it. This is
                     03-01's tracer path and the pipeline's default; the spec
                     gate judges aspect and edge bounds, and the vendor chooses
                     the dimensions.

  `composite_layout` produces a NAMED PLATFORM FORMAT -- 4:5 feed, 9:16 story,
                     1:1 square -- at exact pixel dimensions, cover-fitting the
                     background into it.

Both draw through the same renderer, so a change to how text is laid out cannot
apply to one and not the other.

Output is JPEG at quality 90 and that number is not arbitrary either: these
bytes are the input to C2PA signing, and the signature binds to exactly them.
Anything that re-encodes afterwards destroys the manifest (03-TOOLING-PROBE.md
§4), so this module is the LAST place a pixel may change.

Text never overflows, and never silently
------------------------------------------
`_fit_text_block` wraps first and shrinks second, down to a floor. Wrapping
alone is not enough -- a long headline wraps into more lines than the safe area
has room for and runs off the bottom edge, which Pillow does without complaint
because drawing outside the canvas is not an error. Shrinking alone is not
enough either: it drives a long headline to unreadable sizes rather than using
the width it has. The floor matters most: below it the text is not legible, so
the renderer stops shrinking and CLIPS the overflowing lines rather than
rendering an illegible smear. A visibly truncated headline is a defect a human
spots in one glance; a 6px one is a defect nobody sees until it is published.
"""

from __future__ import annotations

import pathlib

from PIL import Image, ImageDraw, ImageFont

from generation import safe_zone
from generation.brand_kit import BrandKit

#: Re-exported so `from generation.compositing import BrandKit` keeps working.
#:
#: An alias, NOT a second definition. The class moved to `generation/brand_kit.py`
#: when the loader was written, because a dataclass in one module and a loader
#: for it in another that each described the kit's shape would be two records of
#: one fact -- the defect this project has paid for three times.
__all__ = [
    "BrandKit",
    "LAYOUTS",
    "Layout",
    "composite_image",
    "composite_layout",
]

#: Fraction of the shorter edge kept clear of content on every side.
#:
#: 6% is a compromise, recorded as such: platform-agnostic safe areas do not
#: exist -- Reels crops differently from a feed post, which crops differently
#: from a Story. This is the default for `composite_image`, which does not know
#: what surface its output is for. Named layouts override it with their own.
SAFE_MARGIN_RATIO = 0.06

#: JPEG quality for the final composite. See the module docstring.
JPEG_QUALITY = 90

#: Smallest point size the renderer will shrink to before clipping instead.
#:
#: ENGINEERING DEFAULT, not an evidence-derived figure -- there is no measured
#: legibility floor in this project's evidence base and inventing one would be
#: exactly the folklore CLAUDE.md warns about. It is expressed as a fraction of
#: the canvas height so it scales with format, and it is set where a headline
#: stops being a headline.
MIN_HEADLINE_RATIO = 0.028
MIN_CTA_RATIO = 0.020


class Layout:
    """
    One named output format. Plain class, frozen by convention via `LAYOUTS`.

    `safe_margin_ratio` is per-format because the reason for a margin differs by
    surface: a feed post is inset for composition, a story is inset because the
    top and bottom bands are covered by platform chrome. A single shared number
    would be wrong for at least one of them, and the wrongness is invisible
    until someone looks at a phone.
    """

    __slots__ = ("name", "width", "height", "safe_margin_ratio", "logo_width_ratio")

    def __init__(
        self,
        name: str,
        width: int,
        height: int,
        *,
        safe_margin_ratio: float,
        logo_width_ratio: float = 0.18,
    ) -> None:
        self.name = name
        self.width = width
        self.height = height
        self.safe_margin_ratio = safe_margin_ratio
        self.logo_width_ratio = logo_width_ratio

    @property
    def size(self) -> tuple[int, int]:
        return (self.width, self.height)

    def __repr__(self) -> str:  # pragma: no cover - diagnostics only
        return f"Layout({self.name!r}, {self.width}x{self.height})"


#: The three formats this system publishes.
#:
#: Dimensions are the platforms' own published maxima for each aspect, which is
#: why they are pixel-exact rather than derived from a ratio: uploading a 4:5 at
#: some other size means the platform resamples it, and a resample after our
#: last write is a resample the C2PA signature did not see.
LAYOUTS: dict[str, Layout] = {
    "feed": Layout("feed", 1080, 1350, safe_margin_ratio=0.06),
    # Wider inset top and bottom: Stories and Reels put UI over both bands.
    "story": Layout("story", 1080, 1920, safe_margin_ratio=0.09),
    "square": Layout("square", 1080, 1080, safe_margin_ratio=0.06),
}


def _font(kit: BrandKit, size: int, *, body: bool = False) -> ImageFont.FreeTypeFont:
    path = kit.body_font() if body else kit.font_path
    if path is not None:
        return ImageFont.truetype(str(path), size=size)
    return ImageFont.load_default(size=size)


def _wrap(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width: int,
) -> list[str]:
    """
    Greedy word wrap to `max_width`.

    A single word wider than `max_width` is emitted on its own line rather than
    dropped or split mid-glyph: it will be handled by the shrink pass, and if it
    survives that it is a real content problem an operator should see, not one
    the renderer should hide by hyphenating somewhere arbitrary.
    """
    lines: list[str] = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if not current or draw.textlength(candidate, font=font) <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _line_height(font: ImageFont.FreeTypeFont, line_gap_ratio: float) -> int:
    """
    Uniform advance per line, from the FONT's metrics, not per-line bboxes.

    Using each line's own bbox height -- which this module used to do -- makes
    the leading depend on whether a line happens to contain a descender, so
    "Deal yourself in" and "Play a hand" sit at different spacings in the same
    block. Ascent+descent is constant for the face and is what leading means.
    """
    ascent, descent = font.getmetrics()
    return int((ascent + descent) * (1.0 + line_gap_ratio))


def _fit_text_block(
    draw: ImageDraw.ImageDraw,
    text: str,
    *,
    kit: BrandKit,
    body: bool,
    max_width: int,
    max_height: int,
    start_size: int,
    min_size: int,
    line_gap_ratio: float,
) -> tuple[ImageFont.FreeTypeFont, list[str]]:
    """
    Wrap, then shrink until the block fits. Returns the font and its lines.

    Wrap-then-shrink, in that order, because they fail differently: wrapping
    alone runs a long headline off the bottom edge (Pillow draws outside the
    canvas without complaint), and shrinking alone makes a headline tiny while
    the width beside it goes unused.

    At `min_size` the loop stops and the caller CLIPS. Continuing to shrink
    would keep the text inside the canvas and make it illegible, which turns a
    defect a human spots instantly into one nobody sees until it is published.
    """
    size = max(start_size, min_size)
    font = _font(kit, size, body=body)
    lines = _wrap(draw, text, font, max_width)

    while size > min_size:
        if len(lines) * _line_height(font, line_gap_ratio) <= max_height:
            break
        # 8% steps: fine enough that the chosen size is close to the largest
        # that fits, coarse enough to converge in a handful of iterations.
        size = max(min_size, int(size * 0.92))
        font = _font(kit, size, body=body)
        lines = _wrap(draw, text, font, max_width)

    max_lines = max(1, max_height // max(1, _line_height(font, line_gap_ratio)))
    return font, lines[:max_lines]


def _draw_lines(
    draw: ImageDraw.ImageDraw,
    lines: list[str],
    *,
    font: ImageFont.FreeTypeFont,
    fill: str,
    left: int,
    top: int,
    line_gap_ratio: float,
) -> int:
    """Draw pre-wrapped lines. Returns the bottom y coordinate."""
    step = _line_height(font, line_gap_ratio)
    y = top
    for line in lines:
        # A 2px offset shadow rather than a full scrim box. The background is a
        # photographic still life whose luminance we do not control, and white
        # text on an unpredictably bright region is the single most common way
        # a composited headline becomes unreadable.
        draw.text((left + 2, y + 2), line, font=font, fill="#00000099")
        draw.text((left, y), line, font=font, fill=fill)
        y += step
    return y


#: How dark the region behind the type must already be to go without a scrim.
#:
#: White type is the fill everywhere in this module, so this is a ceiling on
#: mean luminance, 0-255. 110 is comfortably below mid-grey: at that mean,
#: white type clears the ~4.5:1 contrast ratio WCAG asks for body text with
#: margin to spare, and the shadow in `_draw_lines` covers the rest.
SCRIM_FREE_MAX_MEAN_LUMA = 110

#: How UNIFORM it must be. A mean alone is blind to a small bright highlight
#: sitting under one letter -- a lamp, a reflection, a patch of sky -- and that
#: is exactly the "white on near-white" defect the D-68 A/B rejected. Standard
#: deviation over the same region catches it.
SCRIM_FREE_MAX_LUMA_STDDEV = 42

#: Any pixel above this is too bright to carry white type.
SCRIM_FREE_BRIGHT_CUTOFF = 170

#: And how much of the region is allowed to be that bright: essentially none.
#:
#: A PERCENTILE DOES NOT WORK HERE, measured rather than reasoned. The first
#: version of this used a 99th-percentile ceiling and passed a dark field
#: carrying a 40x40 white highlight -- 0.73% of the region, so the 99th
#: percentile never saw it, and the standard deviation it moved was 20 against
#: a threshold of 42. A spot that small is still bigger than a letter stroke,
#: and a glyph landing on it is illegible. Counting the bright FRACTION catches
#: what a percentile is built to ignore.
SCRIM_FREE_MAX_BRIGHT_FRACTION = 0.002


def _region_carries_its_own_contrast(canvas: Image.Image, box: tuple) -> bool:
    """
    Is the area behind the text already dark and even enough for white type?

    Three tests, all of which must pass, because each is blind to what the
    others catch: a dark MEAN with a bright patch in it, an even region that is
    uniformly too light, and a region whose mean and spread are both fine but
    which holds one small specular highlight.

    Fails CLOSED. Any error measuring -- a zero-area box, a mode that will not
    convert, a crop outside the canvas -- returns False and the scrim is drawn.
    The cost of a scrim nobody needed is a less attractive post; the cost of
    skipping one that was needed is an unreadable one.
    """
    try:
        left, top, right, bottom = (int(v) for v in box)
        left, top = max(0, left), max(0, top)
        right, bottom = min(canvas.width, right), min(canvas.height, bottom)
        if right - left < 2 or bottom - top < 2:
            return False
        region = canvas.crop((left, top, right, bottom)).convert("L")
        pixels = list(region.getdata())
        if not pixels:
            return False
        n = len(pixels)
        mean = sum(pixels) / n
        variance = sum((px - mean) ** 2 for px in pixels) / n
        stddev = variance ** 0.5
        bright = sum(1 for px in pixels if px > SCRIM_FREE_BRIGHT_CUTOFF) / n
    except Exception:  # noqa: BLE001 - an unmeasurable region gets the scrim
        return False

    return (
        mean <= SCRIM_FREE_MAX_MEAN_LUMA
        and stddev <= SCRIM_FREE_MAX_LUMA_STDDEV
        and bright <= SCRIM_FREE_MAX_BRIGHT_FRACTION
    )


def _scrim_behind(
    canvas: Image.Image,
    lines: list[str],
    *,
    font: ImageFont.FreeTypeFont,
    left: int,
    top: int,
    line_gap_ratio: float,
    alpha: int = 160,
) -> None:
    """
    Paint a semi-transparent dark panel behind a text block WHEN THE PICTURE
    NEEDS ONE, for guaranteed contrast.

    The 2px shadow in `_draw_lines` was the whole contrast defence, and it is
    not enough: white headline text on a bright or busy region of a photographic
    still stays illegible under a thin shadow -- the exact "white on a near-white
    plate" defect the operator's D-68 A/B rejected, and the reason model-drawn
    text was tried instead. Model-drawn text then failed `text_fidelity` in
    production a dozen times over (2026-09-13), so composited text is back ON --
    and this scrim is what makes it reliably readable regardless of what the
    background does under it. A rounded dark panel sized to the wrapped block
    (not a full-frame scrim, which would flatten the image), composited through
    the block's own alpha so the picture still shows through at ~63%.
    """
    if not lines:
        return
    measure = ImageDraw.Draw(canvas)
    step = _line_height(font, line_gap_ratio)
    block_w = max((measure.textlength(line, font=font) for line in lines), default=0)
    block_h = step * len(lines)
    pad = max(8, int(getattr(font, "size", 24) * 0.35))
    box = (left - pad, top - pad, int(left + block_w + pad), int(top + block_h + pad))

    # MEASURED, NOT ASSUMED. Operator, 2026-09-18: "I don't like the way you
    # overlay text on image (with the white text and the dark background which
    # is blocking the image)."
    #
    # They are describing this panel, and the complaint is right: it was
    # UNCONDITIONAL. It painted over every still whether the picture needed it
    # or not -- so a scene deliberately composed with a clean, correctly-lit
    # zone for the type got a box over that zone anyway, and the composition was
    # wasted. The guarantee this function exists to give is CONTRAST, not a
    # panel, and where the photograph already provides the contrast the panel is
    # pure occlusion.
    #
    # So: look at what is actually behind the words. Skip the scrim when that
    # region is already dark enough for white type AND uniform enough that no
    # part of a glyph lands on something bright. Both conditions, because a mean
    # is blind to a bright highlight under one letter -- which is precisely how
    # "white on near-white" happened in the D-68 A/B.
    if _region_carries_its_own_contrast(canvas, box):
        return

    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(overlay).rounded_rectangle(box, radius=pad, fill=(0, 0, 0, alpha))
    # Paste through the overlay's own alpha so only the panel region darkens,
    # blended onto the RGB canvas rather than painted as a solid box.
    canvas.paste(overlay, (0, 0), overlay)


def _draw_text_block(
    canvas: Image.Image,
    text: str,
    *,
    kit: BrandKit,
    body: bool = False,
    fill: str,
    max_width: int,
    max_height: int,
    left: int,
    top: int,
    start_size: int,
    min_size: int,
    line_gap_ratio: float = 0.25,
) -> int:
    """
    Fit `text` into the box, lay a contrast scrim behind it, and draw it.

    Takes the CANVAS rather than a `draw`: the scrim is an alpha panel pasted
    onto the pixels before the text goes on top, which needs the image, not just
    a draw handle. Returns the bottom y coordinate.
    """
    draw = ImageDraw.Draw(canvas)
    font, lines = _fit_text_block(
        draw,
        text,
        kit=kit,
        body=body,
        max_width=max_width,
        max_height=max_height,
        start_size=start_size,
        min_size=min_size,
        line_gap_ratio=line_gap_ratio,
    )
    _scrim_behind(
        canvas, lines, font=font, left=left, top=top, line_gap_ratio=line_gap_ratio
    )
    # Re-open the draw AFTER the scrim paste so the text lands on top of it.
    draw = ImageDraw.Draw(canvas)
    return _draw_lines(
        draw,
        lines,
        font=font,
        fill=fill,
        left=left,
        top=top,
        line_gap_ratio=line_gap_ratio,
    )


def _margins(width: int, height: int, ratio: float) -> tuple[int, int, int, int]:
    """
    (left, top, right, bottom) insets: the format's own margin, or the feed
    safe zone's where that is wider (`generation.safe_zone`, 2026-12-01) -- on
    a 4:5 feed still Facebook's square crop takes ~10% off the top and bottom,
    which a 6% margin put the headline and the logo inside.
    """
    m = int(min(width, height) * ratio)
    zone = safe_zone.safe_box(width, height)
    if zone is None:
        return m, m, m, m
    return max(m, zone[0]), max(m, zone[1]), max(m, width - zone[2]), max(m, height - zone[3])


def _logo_image(canvas: Image.Image, kit: BrandKit, width_ratio: float) -> Image.Image | None:
    if kit.logo_path is None or not pathlib.Path(kit.logo_path).is_file():
        return None
    logo = Image.open(kit.logo_path).convert("RGBA")
    target_w = max(1, int(canvas.width * width_ratio))
    scale = target_w / logo.width
    return logo.resize((target_w, max(1, int(logo.height * scale))))


def _logo_box(canvas: Image.Image, logo: Image.Image, margins: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """Bottom-right, inside the same insets as the text."""
    _, _, right, bottom = margins
    x0, y0 = canvas.width - right - logo.width, canvas.height - bottom - logo.height
    return x0, y0, x0 + logo.width, y0 + logo.height


def _paste_logo(
    canvas: Image.Image, kit: BrandKit, *, margin: int | tuple[int, int, int, int], width_ratio: float
) -> tuple[int, int, int, int] | None:
    """Bottom-right, inside the same margin as the text. No-op without a logo. Returns its box."""
    logo = _logo_image(canvas, kit, width_ratio)
    if logo is None:
        return None
    margins = (margin,) * 4 if isinstance(margin, int) else margin
    box = _logo_box(canvas, logo, margins)
    # `logo` is its own mask so transparency composites rather than painting a
    # black box.
    canvas.paste(logo, box[:2], logo)
    safe_zone.mark(canvas, "logo", "logo", box)
    return box


#: A corner must be this much busier than the calmest before the logo leaves
#: bottom-right: the mark stays where the brand expects it unless something --
#: in practice model-drawn type -- is actually there. ENGINEERING DEFAULTS, not
#: measured thresholds. Calibrated on ONE image, item 861: its bottom-right
#: (over the model's headline) had 2.4% strong-edge pixels, the photographic
#: corners 0.3-1.8%; mean edge energy separated them by only 1.5x.
LOGO_CORNER_BUSY_RATIO = 2.0
LOGO_CORNER_BUSY_FLOOR = 0.005
_STRONG_EDGE = 80


def _edge_energy(canvas: Image.Image, box: tuple[int, int, int, int]) -> float:
    """Share of the box's pixels on a STRONG edge: type is nearly all hard edges, a photo is not."""
    from PIL import ImageFilter

    region = canvas.crop(box).convert("L").filter(ImageFilter.FIND_EDGES)
    hist = region.histogram()
    return sum(hist[_STRONG_EDGE + 1:]) / max(1, region.width * region.height)


def _calmest_logo_box(
    canvas: Image.Image, logo: Image.Image, margins: tuple[int, int, int, int]
) -> tuple[int, int, int, int]:
    """Bottom-right, or the calmest corner when bottom-right is clearly busier."""
    left, top, right, bottom = margins
    w, h = logo.size
    W_, H_ = canvas.size
    corners = [
        (W_ - right - w, H_ - bottom - h),   # bottom-right: the default
        (left, H_ - bottom - h),             # bottom-left
        (W_ - right - w, top),               # top-right
        (left, top),                         # top-left
    ]
    boxes = [(x, y, x + w, y + h) for x, y in corners]
    energy = [_edge_energy(canvas, b) for b in boxes]
    best = min(range(len(boxes)), key=lambda i: energy[i])
    if energy[0] <= max(energy[best] * LOGO_CORNER_BUSY_RATIO, energy[best] + LOGO_CORNER_BUSY_FLOOR):
        return boxes[0]
    return boxes[best]


def _render(
    canvas: Image.Image,
    *,
    brand_kit: BrandKit,
    headline: str,
    cta: str | None,
    safe_margin_ratio: float,
    logo_width_ratio: float,
    avoid: tuple[float, float, float, float] | None = None,
) -> Image.Image:
    """
    Draw headline, CTA and logo onto `canvas` in place. Shared by both entry
    points, so a change to how text is laid out cannot apply to one and not the
    other.

    `cta=None` means this post carries NO call to action -- the calendar's
    `cta_type: none` -- and nothing is drawn in its band. A first-class case,
    not an error: until 2026-09-18 every post had a CTA because the copywriter's
    schema requires the field, so a post that was supposed to have none got the
    model's note ABOUT having none composited onto it instead.
    """
    with safe_zone.recording():
        _render_inner(canvas, brand_kit=brand_kit, headline=headline, cta=cta,
                      safe_margin_ratio=safe_margin_ratio, logo_width_ratio=logo_width_ratio, avoid=avoid)
        # Measured, not assumed: every line drawn and the logo, against the
        # feed safe zone, and the logo never over a line (item 861, Oliver,
        # 2026-11: the mark sat on the end of "Save up or play tonight?").
        safe_zone.check(canvas, "composite")
    return canvas


def _render_inner(
    canvas: Image.Image,
    *,
    brand_kit: BrandKit,
    headline: str,
    cta: str | None,
    safe_margin_ratio: float,
    logo_width_ratio: float,
    avoid: tuple[float, float, float, float] | None = None,
) -> None:
    width, height = canvas.size
    margins = _margins(width, height, safe_margin_ratio)
    left_m, top_m, right_m, bottom_m = margins
    margin = left_m
    content_width = width - left_m - right_m

    # The headline gets the top third; the CTA gets a band under it. Reserving
    # the space UP FRONT rather than letting the headline take what it wants is
    # what stops a long headline from pushing the CTA off the canvas -- the CTA
    # is the thing the post is for.
    headline_box_h = int(height * 0.34)
    # RESERVED WHETHER OR NOT IT IS USED. A headline that expanded to fill the
    # CTA's band on no-CTA posts and not on others would make the same brand's
    # stills two different layouts, and `phash` would then be comparing posts
    # that differ by policy rather than by content.
    cta_box_h = int(height * 0.14)

    # WHERE THE HEADLINE GOES WHEN SOMETHING IS UNDER IT.
    #
    # Operator, 2026-09-28: "whenever there is an image of a phone with clickbid
    # on the screen, make sure the text overlay doesnt cover the phone because
    # then you cant see the clickbid content on it."
    #
    # The headline took the top band unconditionally, and the phone in a
    # generated scene is wherever the model put it. When that is high in the
    # frame the scrim lands straight over the screen -- and the screen is the
    # only place a viewer learns what the product looks like, which is the whole
    # argument `generation/gameplay.py` exists for. Covering it makes the post
    # an advertisement for a phone.
    #
    # `avoid` is the screen's box in FRACTIONS, left by placement. The headline
    # moves to whichever side of it has more room; the CTA follows the headline
    # so the two do not end up split across the picture.
    headline_top = top_m
    needed = headline_box_h + (cta_box_h if cta else 0)
    if avoid is not None:
        above = max(0, int(avoid[1] * height) - top_m)
        below = max(0, height - int(avoid[3] * height) - bottom_m)
        if above < needed and below > above:
            headline_top = min(
                int(avoid[3] * height) + margin // 2,
                max(top_m, height - bottom_m - needed),
            )

    # THE LOGO NEVER SITS ON THE WORDS. It goes bottom-right; when the text's
    # band reaches its rows (a headline moved below the phone, item 861) the
    # text column stops short of it instead of running underneath it.
    logo = _logo_image(canvas, brand_kit, logo_width_ratio)
    logo_box = _logo_box(canvas, logo, margins) if logo is not None else None
    if logo_box is not None and headline_top + needed > logo_box[1] - int(height * 0.01):
        content_width = min(content_width, logo_box[0] - int(width * 0.03) - left_m)

    bottom = _draw_text_block(
        canvas,
        headline,
        kit=brand_kit,
        fill=brand_kit.color("headline", "#FFFFFF"),
        max_width=content_width,
        max_height=headline_box_h,
        left=margin,
        top=headline_top,
        start_size=max(24, int(height * 0.065)),
        min_size=max(12, int(height * MIN_HEADLINE_RATIO)),
    )
    # NOTHING DRAWN when the post carries no call to action. `_wrap` calls
    # `text.split()`, so a None here is an AttributeError several frames deep --
    # which is exactly what it was on 2026-09-18 at 18:42, crashing word-match's
    # generate stage with "'NoneType' object has no attribute 'split'" after
    # `_cta_for_composite` correctly started returning None.
    if cta:
        _draw_text_block(
            canvas,
            cta,
            kit=brand_kit,
            # Operator 2026-09-13: the CTA is styled like the HEADLINE -- white and
            # bold -- not the amber body treatment. Same display font (body=False)
            # and the headline colour, so the two read as one voice. The `cta` brand
            # colour is intentionally no longer consulted here.
            body=False,
            fill=brand_kit.color("headline", "#FFFFFF"),
            max_width=content_width,
            max_height=cta_box_h,
            left=margin,
            # The clamp is DEFENCE IN DEPTH, not the active control, and a mutation
            # proved it: removing `min(...)` left all 31 compositing tests green,
            # because `_fit_text_block` already clips the headline to its box so
            # `bottom` can never exceed `margin + headline_box_h`. Kept because it
            # is free and it is the thing that still holds if the clip regresses --
            # but nobody should read it as the reason the CTA survives a long
            # headline. That reason is the clip.
            #
            # THE CLAMP FOLLOWS THE HEADLINE, not the margin. It was
            # `margin + headline_box_h`, which assumed the headline always
            # starts at the top -- and once `avoid` could move it down, the
            # clamp yanked the CTA back up and drew it straight through the
            # headline. Measured on the first render of the moved layout.
            top=min(bottom + int(height * 0.02), headline_top + headline_box_h),
            start_size=max(18, int(height * 0.038)),
            min_size=max(10, int(height * MIN_CTA_RATIO)),
        )

    _paste_logo(canvas, brand_kit, margin=margins, width_ratio=logo_width_ratio)


def _cover(source: Image.Image, size: tuple[int, int]) -> Image.Image:
    """
    Scale to COVER `size`, then centre-crop. Never letterboxes, never distorts.

    Cover rather than fit because the alternative is bars, and bars on a social
    post read as a mistake. Centre-crop rather than smart-crop because a saliency
    crop is a model call per image for a background we chose the composition of
    -- the scene prompt asks for a still life, and a still life survives a centre
    crop.
    """
    target_w, target_h = size
    scale = max(target_w / source.width, target_h / source.height)
    resized = source.resize(
        (max(1, round(source.width * scale)), max(1, round(source.height * scale))),
        Image.LANCZOS,
    )
    left = (resized.width - target_w) // 2
    top = (resized.height - target_h) // 2
    return resized.crop((left, top, left + target_w, top + target_h))


def composite_image(
    background_path: str | pathlib.Path,
    out_path: str | pathlib.Path,
    *,
    brand_kit: BrandKit,
    headline: str,
    cta: str,
) -> pathlib.Path:
    """
    Lay headline, CTA and logo onto `background_path`; write JPEG to `out_path`.

    Returns the output path. The caller passes these bytes straight to
    `qa_gates.run_gates` and then to `c2pa_embed.embed_manifest`, in that order,
    and nothing writes to the file after the embed.
    """
    source = pathlib.Path(background_path)
    dest = pathlib.Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)

    # RGB, unconditionally. The model returns PNG (measured: `result_url` ends
    # .png), which may carry an alpha channel, and JPEG cannot encode one --
    # the failure is an OSError deep inside save() that names the mode, not the
    # cause.
    background = Image.open(source).convert("RGB")
    _render(
        background,
        brand_kit=brand_kit,
        headline=headline,
        cta=cta,
        safe_margin_ratio=SAFE_MARGIN_RATIO,
        logo_width_ratio=0.18,
    )
    background.save(dest, format="JPEG", quality=JPEG_QUALITY)
    return dest


def composite_logo_only(
    background_path: str | pathlib.Path,
    out_path: str | pathlib.Path,
    *,
    brand_kit: BrandKit,
) -> pathlib.Path:
    """
    Place the brand mark and nothing else. The D-68 companion to model-rendered text.

    When the image model draws the headline and CTA, compositing them again
    would print them twice. But the LOGO never moves to the model: REQ-025's
    amendment covers the caption-side copy block only, because the lockup is an
    exact artifact with a misuse policy behind it and a model asked for a
    wordmark draws something wordmark-shaped. So this path exists to keep the
    one guaranteed-exact element guaranteed and exact.

    It reuses `_paste_logo` and the same margin arithmetic `_render` uses, so
    the mark lands in the same place whichever path produced the frame -- a
    logo that drifts between the two would be visible in a feed as an
    inconsistency long before anyone thought to look for it in the code.
    """
    source = pathlib.Path(background_path)
    dest = pathlib.Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)

    canvas = Image.open(source).convert("RGB")
    width, height = canvas.size
    margins = _margins(width, height, SAFE_MARGIN_RATIO)
    logo = _logo_image(canvas, brand_kit, 0.18)
    if logo is not None:
        # THE MODEL'S WORDS ARE INVISIBLE TO US, so look before pasting. Item
        # 861 (Oliver, 2026-11): the model drew its headline band across the
        # bottom and the mark went bottom-right on top of "tonight?". The logo
        # now takes the calmest corner inside the safe zone -- bottom-right
        # unless that corner is clearly busier (text is all edges).
        box = _calmest_logo_box(canvas, logo, margins)
        canvas.paste(logo, box[:2], logo)
    canvas.save(dest, format="JPEG", quality=JPEG_QUALITY)
    return dest


def _avoid_box(
    source: pathlib.Path,
    source_size: tuple[int, int],
    target_size: tuple[int, int],
) -> tuple[float, float, float, float] | None:
    """
    The recorded screen box, mapped through `_cover` into the final frame.

    `_cover` scales then centre-crops, so a box recorded against the source is
    not the same box in the output -- and being silently wrong about where the
    screen is would be worse than not knowing, because the headline would move
    onto it deliberately.
    """
    from generation import gameplay

    box = gameplay.read_screen_box(source)
    if box is None:
        return None

    src_w, src_h = source_size
    tgt_w, tgt_h = target_size
    scale = max(tgt_w / src_w, tgt_h / src_h)
    scaled_w, scaled_h = round(src_w * scale), round(src_h * scale)
    off_x = (scaled_w - tgt_w) // 2
    off_y = (scaled_h - tgt_h) // 2

    left = (box[0] * src_w * scale - off_x) / tgt_w
    top = (box[1] * src_h * scale - off_y) / tgt_h
    right = (box[2] * src_w * scale - off_x) / tgt_w
    bottom = (box[3] * src_h * scale - off_y) / tgt_h
    # Clamped: a screen partly cropped out of frame still occupies the part of
    # the frame it is in.
    return (
        min(max(left, 0.0), 1.0),
        min(max(top, 0.0), 1.0),
        min(max(right, 0.0), 1.0),
        min(max(bottom, 0.0), 1.0),
    )


def composite_layout(
    background_path: str | pathlib.Path,
    out_path: str | pathlib.Path,
    *,
    layout: str | Layout,
    brand_kit: BrandKit,
    headline: str,
    cta: str,
) -> pathlib.Path:
    """
    Render one NAMED PLATFORM FORMAT at exact pixel dimensions.

    `layout` is a key of `LAYOUTS` or a `Layout`. The background is cover-fitted
    into the format -- never letterboxed, never distorted -- and the text is laid
    out inside that format's own safe margin.

    Unlike `composite_image`, the output size is ours rather than the vendor's.
    That is the point: a story is 1080x1920 or it is not a story, and a platform
    that has to resample our bytes resamples them AFTER the C2PA signature was
    computed over them.
    """
    spec = LAYOUTS[layout] if isinstance(layout, str) else layout

    source = pathlib.Path(background_path)
    dest = pathlib.Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)

    # RGB, unconditionally -- see `composite_image` for why.
    original = Image.open(source).convert("RGB")
    canvas = _cover(original, spec.size)
    _render(
        canvas,
        brand_kit=brand_kit,
        headline=headline,
        cta=cta,
        safe_margin_ratio=spec.safe_margin_ratio,
        logo_width_ratio=spec.logo_width_ratio,
        avoid=_avoid_box(source, original.size, spec.size),
    )
    canvas.save(dest, format="JPEG", quality=JPEG_QUALITY)
    return dest
