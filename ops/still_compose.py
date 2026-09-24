"""
Compose a clickbid screenshot into a feed post, with the headline over it.

The still lane's counterpart to `hook_stitch`: same discipline, same brand
face, same rule that the PRODUCT SURFACE IS REAL and only the type is ours.

WHY THE SCREENSHOT IS NEVER CROPPED TO FILL. A screen capture is an interface,
and cropping an interface removes the part that substantiates the claim -- the
payout column, the goal count, the cash-out row. It is letterboxed onto the
brand's own `ink` background instead, which reads as a deliberate frame rather
than as a mistake because that colour is the site's page background: the
screenshot's own edges dissolve into it.

The same reasoning runs the other way for the HOOK in `hook_stitch`, where
generated footage IS cropped to fill. Real product surface is never resampled
to flatter the composition; invented footage always can be.
"""

from __future__ import annotations

import pathlib

from PIL import Image, ImageDraw, ImageFont

__all__ = ["CANVAS_W", "MAX_H", "MIN_H", "compose_still"]

#: 1080 wide, and the HEIGHT IS COMPUTED rather than fixed.
#:
#: A fixed 4:5 frame was the obvious choice and it composed badly: these
#: captures are wide and short -- 999x387 -- so a 1080x1350 canvas put a thin
#: band of screenshot under the type and left roughly 640px of empty ink
#: below it. Top-heavy, and it read as a post that failed to load rather than
#: one that was designed.
#:
#: So the frame is sized to what is in it, then CLAMPED to the range Instagram
#: shows in-feed without cropping: 4:5 (1350) at the tallest, 1.91:1 (566) at
#: the widest. Inside that band the post is as tall as its content and no
#: taller.
CANVAS_W = 1080
MIN_H, MAX_H = 566, 1350

INK = (20, 16, 31)          # #14101F -- the site's own page background
CREAM = (245, 241, 232)     # #F5F1E8 -- 16.6:1 on ink, per the brand record
GOLD = (255, 197, 61)       # #FFC53D -- primary accent
MUTED = (156, 147, 181)     # #9C93B5 -- 6.5:1 on ink, body-size safe


def compose_still(
    shot_path: pathlib.Path | str,
    out_path: pathlib.Path | str,
    *,
    headline: str,
    kicker: str,
    font_path: pathlib.Path | str,
    body_font_path: pathlib.Path | str | None = None,
) -> pathlib.Path:
    """
    Screenshot + headline + kicker on the brand's ink ground.

    The headline is set in the kit's headline face and the kicker in the body
    face when one is supplied -- the same pairing `brand.yaml` declares
    (Bricolage Grotesque over Inter), so a post and the site are set the same
    way rather than merely similar.
    """
    shot_path, out_path = pathlib.Path(shot_path), pathlib.Path(out_path)

    head_size, kick_size, margin = 82, 38, 72
    headline_font = ImageFont.truetype(str(font_path), head_size)
    kicker_font = ImageFont.truetype(str(body_font_path or font_path), kick_size)

    # MEASURE FIRST, THEN SIZE THE FRAME. Everything below is laid out against
    # a height derived from the type block and the fitted screenshot, so the
    # post has no dead space to explain.
    lines = headline.splitlines()
    type_h = int(head_size * 1.12) * len(lines) + 10 + int(kick_size * 1.6) + 6 + 34

    shot = Image.open(shot_path).convert("RGB")
    avail_w = CANVAS_W - margin * 2
    scale = min(1.0, avail_w / shot.width)
    shot_w, shot_h = int(shot.width * scale), int(shot.height * scale)

    height = max(MIN_H, min(MAX_H, margin + type_h + shot_h + margin))
    canvas = Image.new("RGB", (CANVAS_W, height), INK)
    draw = ImageDraw.Draw(canvas)

    y = margin
    for line in lines:
        draw.text((margin, y), line, font=headline_font, fill=CREAM)
        y += int(head_size * 1.12)

    y += 10
    draw.text((margin, y), kicker, font=kicker_font, fill=MUTED)
    y += int(kick_size * 1.6)

    # A gold rule under the type. The brand record forbids cream ON gold
    # (1.4:1, unreadable) but says nothing against gold as a GRAPHIC element,
    # which is what this is -- no text sits on it.
    draw.rectangle([margin, y, margin + 96, y + 6], fill=GOLD)
    y += 34

    # The screenshot, fitted and NEVER cropped, centred in what is left. If
    # the clamp made the frame shorter than the content wanted, the shot is
    # scaled down to fit rather than bleeding off the bottom edge.
    remaining = height - y - margin
    if shot_h > remaining:
        shrink = remaining / shot_h
        shot_w, shot_h = int(shot_w * shrink), int(shot_h * shrink)
    fitted = shot.resize((max(1, shot_w), max(1, shot_h)), Image.LANCZOS)
    canvas.paste(
        fitted,
        (margin + (avail_w - fitted.width) // 2, y + (remaining - fitted.height) // 2),
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, quality=92)
    return out_path
