"""
Pillow overlay: headline, CTA and logo laid onto a generated background.

This is REQ-025's other half. `briefs.py` refuses to ASK the model for text;
this module is what makes that refusal affordable, because the text still has to
appear and it appears here -- rendered by a font engine that spells correctly
every time, in the brand's own typeface, at a position we chose.

Deliberately minimal. One layout, one safe-margin rule, no template system: the
layout engine is plan 03-04's job and building half of it here would be building
it twice. What this must get right today is the CONTRACT -- take a background
plus a brand kit, return a path to composited bytes -- so that 03-04 replaces
the body without touching the pipeline.

Output is JPEG at quality 90 and that number is not arbitrary either: these
bytes are the input to C2PA signing, and the signature binds to exactly them.
Anything that re-encodes afterwards destroys the manifest (03-TOOLING-PROBE.md
§4), so this module is the LAST place a pixel may change.
"""

from __future__ import annotations

import dataclasses
import pathlib

from PIL import Image, ImageDraw, ImageFont

#: Fraction of the shorter edge kept clear of content on every side.
#:
#: 6% is a compromise, recorded as such: platform-agnostic safe areas do not
#: exist -- Reels crops differently from a feed post, which crops differently
#: from a Story -- so this is a single conservative inset rather than a claim
#: about any platform's chrome. Per-surface safe areas belong in 03-04 with the
#: layout system that can express them.
SAFE_MARGIN_RATIO = 0.06

#: JPEG quality for the final composite. See the module docstring.
JPEG_QUALITY = 90


@dataclasses.dataclass(frozen=True)
class BrandKit:
    """
    The visual constants one asset composites with.

    A frozen dataclass rather than a dict so a typo is an AttributeError at the
    call site instead of a silently-missing logo in a published image.

    `font_path=None` falls back to Pillow's bundled scalable default (Aileron,
    open-licensed, ships inside the pinned wheel). That keeps the tracer
    reproducible with no font committed to the repo and no license question,
    while a real asset supplies its own -- brand typography is not optional in
    production, it is just not something a fixture needs to assert.
    """

    logo_path: pathlib.Path | None = None
    font_path: pathlib.Path | None = None
    palette: dict[str, str] = dataclasses.field(default_factory=dict)

    def color(self, role: str, default: str) -> str:
        return self.palette.get(role, default)


def _font(kit: BrandKit, size: int) -> ImageFont.FreeTypeFont:
    if kit.font_path is not None:
        return ImageFont.truetype(str(kit.font_path), size=size)
    return ImageFont.load_default(size=size)


def _draw_text_block(
    draw: ImageDraw.ImageDraw,
    text: str,
    *,
    font: ImageFont.FreeTypeFont,
    fill: str,
    max_width: int,
    left: int,
    top: int,
    line_gap: int,
) -> int:
    """Wrap `text` to `max_width` and draw it. Returns the bottom y coordinate."""
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if draw.textlength(candidate, font=font) <= max_width or not current:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)

    y = top
    for line in lines:
        # A 2px offset shadow rather than a full scrim box. The background is a
        # photographic still life whose luminance we do not control, and white
        # text on an unpredictably bright region is the single most common way
        # a composited headline becomes unreadable.
        draw.text((left + 2, y + 2), line, font=font, fill="#00000099")
        draw.text((left, y), line, font=font, fill=fill)
        bbox = font.getbbox(line)
        y += (bbox[3] - bbox[1]) + line_gap
    return y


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
    width, height = background.size
    margin = int(min(width, height) * SAFE_MARGIN_RATIO)
    content_width = width - 2 * margin

    draw = ImageDraw.Draw(background)
    headline_font = _font(brand_kit, max(24, int(height * 0.065)))
    cta_font = _font(brand_kit, max(18, int(height * 0.038)))

    bottom = _draw_text_block(
        draw,
        headline,
        font=headline_font,
        fill=brand_kit.color("headline", "#FFFFFF"),
        max_width=content_width,
        left=margin,
        top=margin,
        line_gap=int(headline_font.size * 0.25),
    )
    _draw_text_block(
        draw,
        cta,
        font=cta_font,
        fill=brand_kit.color("cta", "#F5C542"),
        max_width=content_width,
        left=margin,
        top=bottom + int(headline_font.size * 0.4),
        line_gap=int(cta_font.size * 0.25),
    )

    if brand_kit.logo_path is not None and pathlib.Path(brand_kit.logo_path).is_file():
        logo = Image.open(brand_kit.logo_path).convert("RGBA")
        target_w = max(1, int(width * 0.18))
        scale = target_w / logo.width
        logo = logo.resize((target_w, max(1, int(logo.height * scale))))
        # Bottom-right, inside the same margin as the text. `logo` is its own
        # mask so transparency composites rather than painting a black box.
        background.paste(
            logo,
            (width - margin - logo.width, height - margin - logo.height),
            logo,
        )

    background.save(dest, format="JPEG", quality=JPEG_QUALITY)
    return dest
