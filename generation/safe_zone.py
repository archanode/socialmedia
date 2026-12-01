"""
The feed SAFE ZONE: where text, logo and CTA may sit so no feed view cuts them.

WHY (operator, 2026-12-01): "whenever doing an image post, please check that
the image is not cut when displayed on the users feed, i saw a few posts where
the top/bottom of the image wasnt sized well and was cut". Seen on Facebook
desktop, the phone feed and the Instagram profile grid.

The uploaded files were checked first and are NOT the cause: every feed still
goes out at exactly 4:5 (1080x1350), byte-identical in the provider's storage
(measured 2026-12-01 on items 816 and 1136). The cut happens where the post is
DISPLAYED:

  - Facebook can show a 4:5 post cropped to a centred SQUARE, losing ~10% at
    the top and at the bottom.                                          [M]
  - The Instagram profile grid shows a centred 3:4 crop of a 4:5 post, losing
    ~3% on each side.                                                   [M]

Both are `[M]`: marketing size guides (metricool, kapwing, buffer and others,
2026), not Meta's own documentation, and they disagree in places. So this is a
LAYOUT RULE that costs nothing if the claim is wrong -- information simply sits
inside the strictest crop either source describes -- and never a performance
claim. If Meta documents something different, change `_crops` and nothing else.

The zone is the intersection of those two crops, inset by a small pad so a
glyph is never flush with the cut. On 1080x1350 that is x 58..1022, y 159..1191.

THE CHECK. Drawing code cannot be trusted to remember a constant, so the zone
is enforced by measurement: while a `recording()` is active, every
`ImageDraw.text` call records the box its text actually covers, every paste
carries the boxes recorded on the pasted image onto the target (shifted by the
paste offset), and drawing code `mark()`s the informational images it places
(logo, CTA pill, board, cards, screenshots). `check()` then fails the render,
naming the element, if any box leaves the zone or a logo overlaps text.
Decoration -- grounds, glows, shadows, rotated fans behind nothing -- is never
recorded (a rotate or resize returns an image with no record), so it may run to
the edge as before.

Only feed canvases are checked: a 9:16 Story has its own platform chrome and
its own insets (`grs_templates.as_story`, `compositing.LAYOUTS["story"]`).
"""

from __future__ import annotations

import contextlib
import contextvars
import dataclasses
from typing import Any, Iterator

from PIL import Image, ImageDraw

#: The inset inside the crop, at 1080px wide; scales with the canvas.
PAD_AT_1080 = 24

#: Canvases at least this tall relative to their width are Stories/Reels (9:16
#: is 1.78), which this zone does not describe.
_STORY_MIN_RATIO = 1.5

Box = tuple[float, float, float, float]


def _crops(width: int, height: int) -> list[Box]:
    """The display crops a feed post can suffer, as boxes on the canvas. [M]"""
    crops: list[Box] = []
    side = min(width, height)
    crops.append(((width - side) / 2, (height - side) / 2, (width + side) / 2, (height + side) / 2))
    # Instagram grid: a centred 3:4 (portrait) crop.
    if width / height > 3 / 4:
        cw = height * 3 / 4
        crops.append(((width - cw) / 2, 0.0, (width + cw) / 2, float(height)))
    else:
        ch = width * 4 / 3
        crops.append((0.0, (height - ch) / 2, float(width), (height + ch) / 2))
    return crops


def is_feed(width: int, height: int) -> bool:
    return height / width < _STORY_MIN_RATIO


def safe_box(width: int, height: int) -> tuple[int, int, int, int] | None:
    """The zone for a canvas, or None when the canvas is not a feed shape."""
    if not is_feed(width, height):
        return None
    l, t, r, b = 0.0, 0.0, float(width), float(height)
    for cl, ct, cr, cb in _crops(width, height):
        l, t, r, b = max(l, cl), max(t, ct), min(r, cr), min(b, cb)
    pad = PAD_AT_1080 * width / 1080
    import math

    return (math.ceil(l + pad), math.ceil(t + pad), math.floor(r - pad), math.floor(b - pad))


class UnsafeLayout(ValueError):
    """A render put information where a feed crop would cut it."""


@dataclasses.dataclass
class Element:
    kind: str      # "text" | "logo" | "cta" | "art"
    name: str
    box: Box


class Recorder:
    """Elements recorded per image, keyed by id() with the image held alive."""

    def __init__(self) -> None:
        self._by_id: dict[int, tuple[Image.Image, list[Element]]] = {}

    def add(self, img: Image.Image, el: Element) -> None:
        entry = self._by_id.get(id(img))
        if entry is None or entry[0] is not img:
            entry = (img, [])
            self._by_id[id(img)] = entry
        entry[1].append(el)

    def elements(self, img: Image.Image) -> list[Element]:
        entry = self._by_id.get(id(img))
        return list(entry[1]) if entry and entry[0] is img else []

    def transfer(self, src: Image.Image, dst: Image.Image, dx: float, dy: float) -> None:
        for el in self.elements(src):
            l, t, r, b = el.box
            self.add(dst, Element(el.kind, el.name, (l + dx, t + dy, r + dx, b + dy)))


_REC: contextvars.ContextVar[Recorder | None] = contextvars.ContextVar("safe_zone_recorder", default=None)


def start() -> Recorder:
    """Begin recording for the render about to happen (replaces any previous one)."""
    rec = Recorder()
    _REC.set(rec)
    return rec


def stop() -> None:
    _REC.set(None)


@contextlib.contextmanager
def recording() -> Iterator[Recorder]:
    token = _REC.set(Recorder())
    try:
        yield _REC.get()  # type: ignore[misc]
    finally:
        _REC.reset(token)


def active() -> Recorder | None:
    return _REC.get()


def mark(img: Image.Image, kind: str, name: str, box: Box | None = None) -> None:
    """Record an informational element on `img` (default: the whole image)."""
    rec = _REC.get()
    if rec is None:
        return
    if box is None:
        box = (0, 0, img.width, img.height)
    rec.add(img, Element(kind, name, tuple(float(v) for v in box)))  # type: ignore[arg-type]


def _intersects(a: Box, b: Box) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def violations(img: Image.Image, elements: list[Element] | None = None) -> list[str]:
    """Every reason this canvas would be cut or garbled in a feed. Empty = safe."""
    zone = safe_box(*img.size)
    if zone is None:
        return []
    if elements is None:
        rec = _REC.get()
        elements = rec.elements(img) if rec else []
    out: list[str] = []
    zl, zt, zr, zb = zone
    for el in elements:
        l, t, r, b = el.box
        if r - l < 1 or b - t < 1:
            continue
        if l < zl or t < zt or r > zr or b > zb:
            out.append(
                f"{el.kind} {el.name!r} at ({l:.0f},{t:.0f},{r:.0f},{b:.0f}) leaves the feed safe zone "
                f"({zl},{zt},{zr},{zb}) of a {img.width}x{img.height} canvas"
            )
    # The footer marks (logo, avatar, CTA) must not sit on the content (text,
    # cards, boards, letters) -- except the CTA's own label, inside its pill.
    footer = [e for e in elements if e.kind in ("logo", "cta")]
    content = [e for e in elements if e.kind in ("text", "art")
               and not any(_contains(f.box, e.box) for f in footer if f.kind == "cta")]
    seen: set[tuple[str, str]] = set()
    for f in footer:
        for c in content:
            if _intersects(f.box, c.box) and (f.name, c.name) not in seen:
                seen.add((f.name, c.name))
                out.append(f"{f.kind} {f.name!r} overlaps {c.kind} {c.name!r}")
    return out


def _contains(outer: Box, inner: Box, slack: float = 4.0) -> bool:
    return (inner[0] >= outer[0] - slack and inner[1] >= outer[1] - slack
            and inner[2] <= outer[2] + slack and inner[3] <= outer[3] + slack)


def check(img: Image.Image, what: str = "render") -> None:
    """Raise `UnsafeLayout` if `img` puts information outside the zone."""
    found = violations(img)
    if found:
        raise UnsafeLayout(f"{what}: " + "; ".join(found[:6]) + (f" (+{len(found) - 6} more)" if len(found) > 6 else ""))


# --------------------------------------------------------------------------- recording hooks
#
# Installed once, inert unless a recording is active in this context.

_orig_text = ImageDraw.ImageDraw.text
_orig_paste = Image.Image.paste
_orig_alpha_composite = Image.Image.alpha_composite
_orig_convert = Image.Image.convert
_orig_copy = Image.Image.copy


def _text(self: ImageDraw.ImageDraw, xy: Any, text: Any, *args: Any, **kwargs: Any) -> Any:
    rec = _REC.get()
    if rec is not None and isinstance(text, str) and text.strip():
        target = getattr(self, "_image", None)
        if target is not None:
            try:
                font = kwargs.get("font", args[1] if len(args) > 1 else None)
                bbox = self.textbbox(
                    xy, text, font=font, anchor=kwargs.get("anchor"),
                    stroke_width=kwargs.get("stroke_width", 0),
                )
                rec.add(target, Element("text", text[:40], tuple(float(v) for v in bbox)))  # type: ignore[arg-type]
            except Exception:  # noqa: BLE001 -- recording must never break drawing
                pass
    return _orig_text(self, xy, text, *args, **kwargs)


def _paste(self: Image.Image, im: Any, box: Any = None, mask: Any = None) -> Any:
    rec = _REC.get()
    if rec is not None and isinstance(im, Image.Image):
        if box is None:
            dx, dy = 0, 0
        else:
            dx, dy = box[0], box[1]
        rec.transfer(im, self, dx, dy)
    return _orig_paste(self, im, box, mask)


def _alpha_composite(self: Image.Image, im: Image.Image, dest: Any = (0, 0), source: Any = (0, 0)) -> Any:
    rec = _REC.get()
    if rec is not None:
        rec.transfer(im, self, dest[0] - (source[0] if len(source) else 0), dest[1] - (source[1] if len(source) > 1 else 0))
    return _orig_alpha_composite(self, im, dest, source)


def _convert(self: Image.Image, *args: Any, **kwargs: Any) -> Any:
    out = _orig_convert(self, *args, **kwargs)
    rec = _REC.get()
    if rec is not None and out is not self and out.size == self.size:
        rec.transfer(self, out, 0, 0)
    return out


def _copy(self: Image.Image) -> Any:
    out = _orig_copy(self)
    rec = _REC.get()
    if rec is not None:
        rec.transfer(self, out, 0, 0)
    return out


ImageDraw.ImageDraw.text = _text  # type: ignore[method-assign]
Image.Image.paste = _paste  # type: ignore[method-assign]
Image.Image.alpha_composite = _alpha_composite  # type: ignore[method-assign]
Image.Image.convert = _convert  # type: ignore[method-assign]
Image.Image.copy = _copy  # type: ignore[method-assign]
