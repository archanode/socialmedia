"""
Drawn image templates, for any asset whose record declares `image_templates`.

BUILT FOR GIN RUMMY SUPER FIRST (operator, 2026-10-06): "you constantly do the
same concept of an image post ... i want you to build a strategy and tactics for
6 different image post templates ... and alternate between different image
posts". Every GRS still before this was one Nano Banana render of a phone in a
hand. The templates here are the operator's own playbook archetypes
(`config/assets/guides/ginrummysuper/image.md`, section 8) that can be DRAWN: no
image model, no credits, and every card, number and word correct by
construction because Pillow put it there (`generation/puzzle_card.py`'s
argument, measured at 41% garbled text when a model was asked to draw it).

  hand_puzzle   archetype 1  The Hand Puzzle -- a computed, unambiguous discard
  rule_card     archetype 2  The Three-Move Teach, one-card form (Gin Rummy 101)
  two_option    archetype 11 The Two-Option Question (the "survey")
  this_or_that  archetype 11, lifestyle form -- a split choice
  nemesis       archetype 6  The Nemesis -- name the relationship
  moment        a real frame from a REVIEWED recording window, lightly framed

GENERALISED, operator 2026-10-06 (round 3): "same template concepts ... for
word match" and "for clickbid ... a collection of templates". What used to be
Gin Rummy Super's in these renderers -- its colours, its playing cards, its
"GIN RUMMY 101" kicker -- now comes from a `Look`: the asset's brand kit plus a
THEME (semantic role -> that kit's palette key) and a MOTIF (playing cards for
GRS, letter tiles for Word Match, the real brand icon for ClickBid). A bare
`BrandKit` still works and means the GRS look, so every GRS render is
byte-identical to what it was before the change (measured, 376 slides and
stills, 2026-10-06).

Every renderer draws on the asset's own brand kit (`generation.brand_kit`), and
a theme may only name pairs the kit lists as approved -- `tests/` checks every
theme's text/ground pairs against `approved_pairs`. 4:5, 1080x1350.
"""

from __future__ import annotations

import dataclasses
import pathlib
from typing import Any, Mapping, Sequence

from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 1080, 1350
MARGIN = 64
SUIT_FONT_CANDIDATES = (
    pathlib.Path("C:/Windows/Fonts/seguisym.ttf"),
    pathlib.Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
)

__all__ = [
    "GRS_THEME",
    "Look",
    "render_hand_puzzle",
    "render_moment",
    "render_nemesis",
    "render_rule_card",
    "render_statement",
    "render_step_card",
    "render_straight_answer",
    "render_this_or_that",
    "render_two_option",
]

#: Gin Rummy Super's roles, exactly the colours the templates were first drawn
#: in. Values are palette keys of the asset's kit, or literal hex for the two
#: colours the GRS kit does not carry (the green felt and its gold rail).
GRS_THEME: dict[str, str] = {
    "ground": "ink",
    "glow": "purple_deep",
    "text": "white",
    "accent": "gold",
    "on_accent": "ink",
    "panel": "purple",
    "panel_text": "white",
    "panel_accent": "gold",
    "panel_alt": "purple_deep",
    "panel_alt_text": "white",
    "panel_alt_accent": "gold",
    "cta": "cta",
    "cta_text": "white",
    "table": "#176934",
    "table_edge": "#C98C28",
    "table_text": "white",
    "table_accent": "gold",
    "card_back": "purple",
    "card_back_inner": "purple_deep",
    "suit_red": "suit_red",
    "suit_blue": "suit_blue",
    "tile_face": "white",
    "tile_text": "black",
    "muted": "white",
}


@dataclasses.dataclass(frozen=True)
class Look:
    """
    One asset's drawing instructions: its kit, its theme, its motif.

    `theme` overrides `GRS_THEME` role by role, so an asset states only what
    differs. `motif` is what the decorative object is: `cards` (GRS), `tiles`
    (Word Match) or `icon` (ClickBid -- its real brand icon, never a rebuilt
    wallet pass: the ClickBid playbook forbids redrawing the card). `kickers`
    replaces template kicker text ("GIN RUMMY 101"). `footnote` is a small
    standing line above the footer (ClickBid's 18+ / no purchase line).
    """

    kit: Any
    theme: Mapping[str, str] = dataclasses.field(default_factory=dict)
    motif: str = "cards"
    kickers: Mapping[str, str] = dataclasses.field(default_factory=dict)
    footnote: str | None = None
    icon: pathlib.Path | None = None

    def kicker(self, template: str, default: str) -> str:
        return str(self.kickers.get(template, default))


def _rgb(hex_: str) -> tuple[int, int, int]:
    hex_ = hex_.lstrip("#")
    return tuple(int(hex_[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


class _Kit:
    def __init__(self, kit: Any) -> None:
        look = kit if isinstance(kit, Look) else Look(kit=kit)
        self.look = look
        kit = look.kit
        palette = {k: _rgb(v) for k, v in kit.palette.items()}
        theme = {**GRS_THEME, **dict(look.theme)}
        self.p: dict[str, tuple[int, int, int]] = {}
        for role, value in theme.items():
            if str(value).startswith("#"):
                self.p[role] = _rgb(str(value))
            elif value in palette:
                self.p[role] = palette[value]
        self.head = str(kit.font_path)
        self.body = str(kit.body_font_path or kit.font_path)
        self.logo = pathlib.Path(kit.logo_path) if kit.logo_path else None
        self.suit = next((str(p) for p in SUIT_FONT_CANDIDATES if p.exists()), self.body)
        self.logo_plate = bool((getattr(kit, "logo_rules", None) or {}).get("scrim_required_over"))
        self.motif = look.motif

    def font(self, which: str, size: int) -> ImageFont.FreeTypeFont:
        return ImageFont.truetype({"head": self.head, "body": self.body, "suit": self.suit}[which], size)


# --------------------------------------------------------------------------- text


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, width: int) -> list[str]:
    lines: list[str] = []
    for para in text.split("\n"):
        cur = ""
        for word in para.split():
            test = f"{cur} {word}".strip()
            if draw.textlength(test, font=font) <= width:
                cur = test
            else:
                if cur:
                    lines.append(cur)
                cur = word
        lines.append(cur)
    return lines


def _fit(draw, text, k: _Kit, which: str, max_size: int, width: int, max_lines: int):
    """Largest size (down to 60% of max) at which `text` fits in `max_lines`."""
    size = max_size
    while size > max_size * 0.6:
        font = k.font(which, size)
        lines = _wrap(draw, text, font, width)
        if len(lines) <= max_lines and all(draw.textlength(l, font=font) <= width for l in lines):
            return font, lines
        size -= 4
    font = k.font(which, size)
    return font, _wrap(draw, text, font, width)


def _text_block(draw, lines, font, *, y: int, fill, x_center: int = W // 2, gap: float = 1.12) -> int:
    asc, desc = font.getmetrics()
    lh = int((asc + desc) * gap)
    for line in lines:
        tw = draw.textlength(line, font=font)
        draw.text((x_center - tw / 2, y), line, font=font, fill=fill)
        y += lh
    return y


def _block_height(lines, font, gap: float = 1.12) -> int:
    asc, desc = font.getmetrics()
    return len(lines) * int((asc + desc) * gap)


# --------------------------------------------------------------------------- pieces


def _ground(k: _Kit) -> Image.Image:
    """Ink ground with a soft glow from the top -- the kit's surface roles."""
    img = Image.new("RGB", (W, H), k.p["ground"])
    glow = Image.new("RGB", (W, H), k.p["glow"])
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).ellipse([-W * 0.4, -H * 0.55, W * 1.4, H * 0.55], fill=190)
    img.paste(glow, (0, 0), mask.filter(ImageFilter.GaussianBlur(160)))
    return img


def _footer(img: Image.Image, k: _Kit, *, cta: str | None = None) -> None:
    """Logo bottom-left, optional CTA pill bottom-right (the action colour = action only)."""
    draw = ImageDraw.Draw(img)
    base_y = H - MARGIN - 110
    if k.logo and k.logo.exists():
        logo = Image.open(k.logo).convert("RGBA")
        logo.thumbnail((260, 150) if not k.logo_plate else (200, 112))
        ly = base_y + (96 - logo.height) // 2
        if k.logo_plate:
            # The kit's own rule (`logo_rules.scrim_required_over`): a light
            # plate BEHIND the unmodified mark on a dark ground. Word Match.
            pad = 10
            draw.rounded_rectangle([MARGIN - pad, ly - pad, MARGIN + logo.width + pad, ly + logo.height + pad],
                                   radius=18, fill=(255, 255, 255))
        img.paste(logo, (MARGIN, ly), logo)
    if cta:
        font = k.font("head", 40)
        tw = draw.textlength(cta, font=font)
        x1 = W - MARGIN
        x0 = x1 - tw - 72
        draw.rounded_rectangle([x0, base_y + 8, x1, base_y + 88], radius=40, fill=k.p["cta"])
        bb = draw.textbbox((0, 0), cta, font=font)
        ty = base_y + 22 if k.look.motif == "cards" else base_y + 48 - (bb[1] + bb[3]) / 2
        draw.text((x0 + 36, ty), cta, font=font, fill=k.p["cta_text"])
    if k.look.footnote:
        ff = k.font("body", 24)
        note = k.look.footnote
        draw.text(((W - draw.textlength(note, font=ff)) / 2, H - MARGIN + 6), note, font=ff, fill=k.p["muted"])


def _card(k: _Kit, card: Any, w: int, *, highlight: bool = False) -> Image.Image:
    """One face-up card, GRS style: white face, red and deep-blue suits."""
    h = int(w * 1.4)
    pad = 10 if highlight else 0
    img = Image.new("RGBA", (w + 2 * pad, h + 2 * pad), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if highlight:
        d.rounded_rectangle([0, 0, w + 2 * pad - 1, h + 2 * pad - 1], radius=int(w * 0.14) + pad, fill=k.p["accent"])
    d.rounded_rectangle([pad, pad, pad + w - 1, pad + h - 1], radius=int(w * 0.12), fill=(255, 255, 255),
                        outline=(205, 205, 215), width=2)
    colour = k.p["suit_red"] if card.red else k.p["suit_blue"]
    rank_font = k.font("head", int(w * 0.30))
    suit_small = k.font("suit", int(w * 0.20))
    d.text((pad + w * 0.07, pad + h * 0.03), card.label, font=rank_font, fill=colour)
    d.text((pad + w * 0.09, pad + h * 0.03 + w * 0.34), card.glyph, font=suit_small, fill=colour)

    def glyph_at(x: float, y: float, size: float, text: str, font_kind: str = "suit") -> None:
        f = k.font(font_kind, max(8, int(size)))
        bb = d.textbbox((0, 0), text, font=f)
        d.text((pad + x - (bb[2] - bb[0]) / 2 - bb[0], pad + y - (bb[3] - bb[1]) / 2 - bb[1]),
               text, font=f, fill=colour)

    # REAL PIP LAYOUTS, measured 2026-10-06: a corner "10" over ONE big suit
    # (the in-game style) was read by the vision gate as "a rank that disagrees
    # with the pips" -- garbled_text -- and refused a correct card. That rule is
    # right for generated cards, so the card is drawn the way a deck prints it:
    # n pips for 2-10, one large pip for an ace, a large letter for a face card.
    cx = w * 0.58
    lx, rx = w * 0.40, w * 0.76
    top, bottom = h * 0.30, h * 0.86
    mid = (top + bottom) / 2
    q1, q3 = top + (bottom - top) / 3, top + 2 * (bottom - top) / 3
    pip = w * 0.20
    layouts = {
        2: [(cx, top), (cx, bottom)],
        3: [(cx, top), (cx, mid), (cx, bottom)],
        4: [(lx, top), (rx, top), (lx, bottom), (rx, bottom)],
        5: [(lx, top), (rx, top), (cx, mid), (lx, bottom), (rx, bottom)],
        6: [(lx, top), (rx, top), (lx, mid), (rx, mid), (lx, bottom), (rx, bottom)],
        7: [(lx, top), (rx, top), (cx, (top + mid) / 2), (lx, mid), (rx, mid), (lx, bottom), (rx, bottom)],
        8: [(lx, top), (rx, top), (cx, (top + mid) / 2), (lx, mid), (rx, mid), (cx, (mid + bottom) / 2),
            (lx, bottom), (rx, bottom)],
        9: [(lx, top), (rx, top), (lx, q1), (rx, q1), (cx, mid), (lx, q3), (rx, q3), (lx, bottom), (rx, bottom)],
        10: [(lx, top), (rx, top), (cx, (top + q1) / 2), (lx, q1), (rx, q1), (lx, q3), (rx, q3),
             (cx, (q3 + bottom) / 2), (lx, bottom), (rx, bottom)],
    }
    if card.rank == 1:
        glyph_at(cx, h * 0.60, w * 0.56, card.glyph)
    elif card.rank >= 11:
        glyph_at(cx, h * 0.52, w * 0.52, card.label, "head")
        glyph_at(cx, h * 0.80, w * 0.24, card.glyph)
    else:
        for x, y in layouts[card.rank]:
            glyph_at(x, y, pip, card.glyph)
    return img


def _card_back(k: _Kit, w: int) -> Image.Image:
    h = int(w * 1.4)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, w - 1, h - 1], radius=int(w * 0.12), fill=(255, 255, 255))
    inner = [int(w * 0.08), int(w * 0.08), int(w * 0.92), int(h - w * 0.08)]
    d.rounded_rectangle(inner, radius=int(w * 0.08), fill=k.p["card_back"])
    # Diamond lattice, the classic card back, in gold on purple.
    step = max(10, w // 6)
    lattice = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ld = ImageDraw.Draw(lattice)
    for x in range(-h, w + h, step):
        ld.line([(x, 0), (x + h, h)], fill=k.p["accent"] + (150,), width=2)
        ld.line([(x, h), (x + h, 0)], fill=k.p["accent"] + (150,), width=2)
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle(inner, radius=int(w * 0.08), fill=255)
    img.paste(lattice, (0, 0), Image.composite(lattice.getchannel("A"), mask, mask))
    d.rounded_rectangle(inner, radius=int(w * 0.08), outline=k.p["accent"], width=3)
    pip = k.font("suit", int(w * 0.42))
    bb = d.textbbox((0, 0), "♣", font=pip)
    cx, cy = w / 2, h / 2
    d.ellipse([cx - w * 0.28, cy - w * 0.28, cx + w * 0.28, cy + w * 0.28], fill=k.p["card_back_inner"],
              outline=k.p["accent"], width=3)
    d.text((cx - (bb[2] - bb[0]) / 2 - bb[0], cy - (bb[3] - bb[1]) / 2 - bb[1]), "♣", font=pip, fill=k.p["accent"])
    return img


def _tile(k: _Kit, letter: str | None, size: int) -> Image.Image:
    """
    One letter tile (Word Match's motif). Uppercase, heavy, centred on the glyph.

    `None` is a face-down tile: the opponent's hand, which nobody can read.
    No point value in the corner -- a drawn number would be an invented game
    value, and the playbook bans corner-numbered tiles (Scrabble trade dress).
    """
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    r = int(size * 0.18)
    if letter is None:
        d.rounded_rectangle([0, 0, size - 1, size - 1], radius=r, fill=k.p["panel"], outline=k.p["accent"],
                            width=max(3, size // 24))
        return img
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=r, fill=k.p["tile_face"])
    f = k.font("head", int(size * 0.62))
    bb = d.textbbox((0, 0), letter, font=f)
    d.text(((size - (bb[2] - bb[0])) / 2 - bb[0], (size - (bb[3] - bb[1])) / 2 - bb[1]), letter, font=f,
           fill=k.p["tile_text"])
    return img


def _tile_row(img: Image.Image, k: _Kit, word: str, *, size: int, y: int, cx: int = W // 2,
              gap_ratio: float = 0.14) -> int:
    """A centred row of tiles spelling `word` (spaces become gaps). Returns the bottom edge."""
    gap = int(size * gap_ratio)
    span = len(word) * size + (len(word) - 1) * gap
    x = cx - span // 2
    for ch in word:
        if ch != " ":
            t = _tile(k, ch.upper() if ch != "?" else None, size)
            img.paste(t, (x, y), t)
        x += size + gap
    return y + size


def _felt(img: Image.Image, box: tuple[int, int, int, int], k: _Kit | None = None) -> None:
    """The table the game itself is played on (green felt for GRS)."""
    d = ImageDraw.Draw(img)
    fill = k.p["table"] if k else (23, 105, 52)
    edge = k.p["table_edge"] if k else (201, 140, 40)
    d.rounded_rectangle(box, radius=48, fill=fill, outline=edge, width=8)


def _centred(img: Image.Image, k: _Kit, content, top: int, bottom: int) -> int:
    """
    Draw `content(layer, y) -> end_y` and centre it vertically between top and bottom.

    GRS (`cards`) keeps its original top-anchored layout byte for byte; every
    other motif is centred, because a short rule or slide top-anchored leaves
    half the canvas empty (measured on the first Word Match samples).
    """
    if k.motif == "cards":
        return content(img, top)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    end = content(layer, top)
    off = max(0, (bottom - top - (end - top)) // 2)
    img.paste(layer, (0, off), layer)
    return end + off


def _save(img: Image.Image, out: pathlib.Path) -> pathlib.Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, quality=95)
    return out


# --------------------------------------------------------------------------- templates


def render_hand_puzzle(kit: Any, puzzle: Any, out: pathlib.Path, *, hook: str) -> pathlib.Path:
    """Archetype 1. Ten cards held, the card just drawn highlighted, one question."""
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    font, lines = _fit(d, hook, k, "head", 84, W - 2 * MARGIN, 3)
    y = _text_block(d, lines, font, y=MARGIN + 10, fill=k.p["text"])

    table = (MARGIN - 20, y + 30, W - MARGIN + 20, H - MARGIN - 180)
    _felt(img, table, k)
    sub = k.font("body", 34)
    label = "You just drew:"
    d.text((table[0] + 48, table[1] + 34), label, font=sub, fill=(235, 240, 230))
    drawn = _card(k, puzzle.drawn, 150, highlight=True)
    img.paste(drawn, (table[0] + 48 + int(d.textlength(label, font=sub)) + 28, table[1] + 22), drawn)

    held = sorted(puzzle.hand, key=lambda c: ("SHDC".index(c.suit), c.rank))
    cw = 150
    rows = (held[:5], held[5:])
    top = table[1] + 22 + int(150 * 1.4) + 20 + 40
    for r, row in enumerate(rows):
        span = len(row) * cw + (len(row) - 1) * 18
        x = (W - span) // 2
        for card in row:
            face = _card(k, card, cw)
            img.paste(face, (x, top + r * (int(cw * 1.4) + 22)), face)
            x += cw + 18
    _footer(img, k, cta="Your move?")
    return _save(img, out)


def render_rule_card(kit: Any, rule: dict[str, Any], out: pathlib.Path) -> pathlib.Path:
    """Archetype 2, one-card form: a rule, plainly, with its worked example."""
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    kt = rule.get("kicker") or k.look.kicker("rule_card", "GIN RUMMY 101")
    example = rule.get("example") or {}

    def content(layer: Image.Image, y: int) -> int:
        d = ImageDraw.Draw(layer)
        kicker = k.font("body", 36)
        d.text(((W - d.textlength(kt, font=kicker)) / 2, y), kt, font=kicker, fill=k.p["accent"])
        font, lines = _fit(d, rule["title"], k, "head", 104, W - 2 * MARGIN, 2)
        y = _text_block(d, lines, font, y=y + 60, fill=k.p["text"])
        body_font, body_lines = _fit(d, rule["body"], k, "body", 44 if example or k.motif == "cards" else 52,
                                     W - 2 * MARGIN - 40, 5)
        return _text_block(d, body_lines, body_font, y=y + 26, fill=k.p["text"], gap=1.3)

    if example or k.motif == "cards":
        y = content(img, MARGIN + 6)
    else:
        y = _centred(img, k, content, MARGIN + 6, H - MARGIN - 170)

    if example.get("tiles"):
        # Word Match: the example IS the letters -- words drawn as tiles.
        words = [w.upper() for w in example["tiles"]]
        size = min(150, int((W - 2 * MARGIN - 80) / (max(len(w) for w in words) * 1.14)))
        ef, el = _fit(d, example.get("text", ""), k, "body", 40, W - 2 * MARGIN - 80, 3)
        text_h = _block_height(el, ef, 1.25) if example.get("text") else 0
        box_h = 40 + text_h + len(words) * (size + 24) + 30
        free = (H - MARGIN - 170) - (y + 34)
        top = y + 34 + max(0, (free - box_h) // 2)
        d.rounded_rectangle((MARGIN, top, W - MARGIN, top + box_h), radius=36, fill=k.p["panel_alt"])
        ey = top + 40
        if example.get("text"):
            ey = _text_block(d, el, ef, y=ey, fill=k.p["panel_alt_text"], gap=1.25)
        for w in words:
            ey = _tile_row(img, k, w, size=size, y=ey) + 24
    elif example:
        inner_w = W - 2 * MARGIN - 80
        ef, el = _fit(d, example["text"], k, "body", 40, inner_w, 4)
        big = k.font("head", 128)
        line_h = int(sum(ef.getmetrics()) * 1.25)
        box_h = 40 + len(el) * line_h + 20 + 150 + 30
        free = (H - MARGIN - 170) - (y + 34)
        top = y + 34 + max(0, (free - box_h) // 2)
        d.rounded_rectangle((MARGIN, top, W - MARGIN, top + box_h), radius=36, fill=k.p["panel_alt"])
        ey = _text_block(d, el, ef, y=top + 40, fill=k.p["panel_alt_text"], gap=1.25)
        result = str(example["result"])
        d.text(((W - d.textlength(result, font=big)) / 2, ey + 14), result, font=big, fill=k.p["panel_alt_accent"])
    _footer(img, k, cta=rule.get("cta"))
    return _save(img, out)


def _split(img: Image.Image, k: _Kit, top: int, left: str, right: str, tags: Sequence[str]) -> None:
    d = ImageDraw.Draw(img)
    gap = 24
    half = (W - 2 * MARGIN - gap) // 2
    bottom = min(H - MARGIN - 170, top + 640)
    sides = ((left, tags[0], "panel"), (right, tags[1], "panel_alt"))
    for i, (word, tag, role) in enumerate(sides):
        x0 = MARGIN + i * (half + gap)
        d.rounded_rectangle([x0, top, x0 + half, bottom], radius=40, fill=k.p[role],
                            **({"outline": k.p["panel_edge"], "width": 3} if "panel_edge" in k.p else {}))
        tf = k.font("head", 150)
        d.text((x0 + (half - d.textlength(tag, font=tf)) / 2, top + 40), tag, font=tf, fill=k.p[f"{role}_accent"])
        wf, wl = _fit(d, word, k, "head", 72, half - 60, 4)
        block_h = len(wl) * int(sum(wf.getmetrics()) * 1.12)
        _text_block(d, wl, wf, y=(top + 230 + bottom) // 2 - block_h // 2, fill=k.p[f"{role}_text"],
                    x_center=x0 + half // 2)


def render_two_option(kit: Any, q: dict[str, Any], out: pathlib.Path) -> pathlib.Path:
    """Archetype 11: two options, never four. Answered in the comments."""
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    font, lines = _fit(d, q["question"], k, "head", 88, W - 2 * MARGIN, 3)
    y = _text_block(d, lines, font, y=MARGIN + 10, fill=k.p["text"])
    _split(img, k, y + 40, q["a"], q["b"], ("", ""))
    _footer(img, k, cta=q.get("cta", "Which, and why?"))
    return _save(img, out)


def render_this_or_that(kit: Any, q: dict[str, Any], out: pathlib.Path) -> pathlib.Path:
    """Archetype 11, lifestyle form: THIS or THAT, one tap to answer."""
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    kicker = k.font("head", 96)
    title = q.get("title", "This or that?")
    d.text(((W - d.textlength(title, font=kicker)) / 2, MARGIN), title, font=kicker, fill=k.p["accent"])
    sub_font, sub_lines = _fit(d, q.get("context", "At the card table:"), k, "body", 42, W - 2 * MARGIN, 2)
    y = _text_block(d, sub_lines, sub_font, y=MARGIN + 130, fill=k.p["text"])
    _split(img, k, y + 30, q["this"], q["that"], ("", ""))
    _footer(img, k, cta=q.get("cta", "Which is you?"))
    return _save(img, out)


def render_nemesis(kit: Any, n: dict[str, Any], out: pathlib.Path) -> pathlib.Path:
    """Archetype 6: two hands facing off across the table. Name the relationship."""
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    font, lines = _fit(d, n["hook"], k, "head", 90, W - 2 * MARGIN, 3)
    y = _text_block(d, lines, font, y=MARGIN + 10, fill=k.p["text"])
    table = (MARGIN - 20, y + 30, W - MARGIN + 20, H - MARGIN - 180)
    _felt(img, table, k)
    cx, top, bottom = W // 2, table[1], table[3]
    vs = k.font("head", 120)
    names = k.font("body", 40)
    if k.motif == "tiles":
        # Word Match: the opponent's tiles face down, yours spelling a real word.
        size = 112
        _tile_row(img, k, "?" * 5, size=size, y=top + 44)
        word = str(n.get("hand", "DUEL")).upper()
        _tile_row(img, k, word, size=size, y=bottom - 44 - size)
    else:
        from generation.gin_rules import parse

        back = _card_back(k, 120)
        for i in range(5):  # opponent: face-down fan at the top
            img.paste(back, (cx - 300 + i * 120, top + 40), back)
        for i, card in enumerate(parse(n.get("hand", "7H 8H 9H QS QD"))):  # you: face up
            face = _card(k, card, 120)
            img.paste(face, (cx - 300 + i * 120, bottom - 40 - face.height), face)
    d.text((cx - d.textlength("VS", font=vs) / 2, (top + bottom) // 2 - 80), "VS", font=vs, fill=k.p["table_accent"])
    d.text((table[0] + 40, (top + bottom) // 2 - 40), n.get("left", "You"), font=names, fill=k.p["table_text"])
    right = n.get("right", "Them")
    d.text((table[2] - 40 - d.textlength(right, font=names), (top + bottom) // 2 - 40), right, font=names,
           fill=k.p["table_text"])
    _footer(img, k, cta=n.get("cta", "Tell us about them"))
    return _save(img, out)


def _contain(shot: Image.Image, max_w: int, max_h: int) -> Image.Image:
    """Scale to the width, unless that is too tall -- never cropped (an interface stays whole)."""
    w = max_w
    h = int(w * shot.height / shot.width)
    if h > max_h:
        h = max_h
        w = int(h * shot.width / shot.height)
    return shot.resize((w, h))


def render_moment(kit: Any, frame: pathlib.Path, m: dict[str, Any], out: pathlib.Path,
                  *, page: int | None = None, pages: int | None = None) -> pathlib.Path:
    """A real frame of the product, lightly framed -- the imperfection is the credibility."""
    k = _Kit(kit)
    shot = Image.open(frame).convert("RGB")
    bg = shot.copy()
    s = max(W / bg.width, H / bg.height)
    bg = bg.resize((int(bg.width * s) + 1, int(bg.height * s) + 1)).crop((0, 0, W, H))
    bg = bg.filter(ImageFilter.GaussianBlur(40))
    base = Image.blend(bg, Image.new("RGB", (W, H), k.p["ground"]), 0.55)
    d = ImageDraw.Draw(base)
    font, lines = _fit(d, m["headline"], k, "head", 88, W - 2 * MARGIN, 3)
    y = _text_block(d, lines, font, y=MARGIN + 10 + (40 if page else 0), fill=k.p["text"])
    framed_w = W - 2 * MARGIN + 40
    sub_room = 0
    if m.get("sub"):
        sf, sl = _fit(d, m["sub"], k, "body", 42, W - 2 * MARGIN, 3)
        sub_room = _block_height(sl, sf, 1.25) + 40
    max_h = (H - MARGIN - 170) - (y + 40) - sub_room
    pic = _contain(shot, framed_w, max_h)
    py = max(y + 40, (H - pic.height) // 2)
    if py + pic.height + sub_room > H - MARGIN - 170:
        py = y + 40
    px = (W - pic.width) // 2
    d.rounded_rectangle([px - 8, py - 8, px + pic.width + 8, py + pic.height + 8], radius=24, fill=k.p["accent"])
    base.paste(pic, (px, py))
    if m.get("sub"):
        _text_block(d, sl, sf, y=py + pic.height + 40, fill=k.p["text"], gap=1.25)
    _footer(base, k, cta=m.get("cta"))
    _page(base, k, page, pages)
    return _save(base, out)


# --------------------------------------------------------------------------- 2026-10-06, round 2
#
# Operator: "add to the templates carousels, tag posts as well ... the full list
# of 15 room names (Room Ladder), posts dedicated to all the different mini
# games". The fifteen rooms are the playbook's own list (image.md section 4,
# "a real, legible ladder"). Mini-games are drawn ONLY from reviewed recording
# windows -- the video poker table and the paid prize wheel are rejected in
# `gameplay.video` and can never reach a frame here.

ROOMS = (
    "Amateur", "Rookie", "Novice", "Expert", "Pro", "Champion", "Exclusive",
    "Card Shark", "All Star", "Epic", "Premiere", "Prestige", "Elite", "Master",
    "Legend",
)


def _page(img: Image.Image, k: _Kit, page: int | None, pages: int | None) -> None:
    """Carousel page marker top-right, and a swipe cue on every slide but the last."""
    if not page or not pages:
        return
    d = ImageDraw.Draw(img)
    f = k.font("body", 30)
    label = f"{page}/{pages}"
    tw = d.textlength(label, font=f)
    d.rounded_rectangle([W - MARGIN - tw - 36, 22, W - MARGIN, 72], radius=25, fill=k.p["panel_alt"])
    d.text((W - MARGIN - tw - 18, 30), label, font=f, fill=k.p["panel_alt_text"])
    if page < pages:
        # The arrow is DRAWN: Lilita One has no arrow glyph and renders nothing.
        cue = "Swipe"
        cf = k.font("head", 40)
        cw = d.textlength(cue, font=cf)
        ax = W - MARGIN - 34
        ay = H - MARGIN - 60
        d.text((ax - 14 - cw, H - MARGIN - 82), cue, font=cf, fill=k.p["accent"])
        d.polygon([(ax, ay - 16), (ax + 30, ay), (ax, ay + 16)], fill=k.p["accent"])


def render_room_ladder(kit: Any, ladder: dict[str, Any], out: pathlib.Path,
                       *, page: int | None = None, pages: int | None = None) -> pathlib.Path:
    """Archetype 4: the fifteen rooms as a ladder, Amateur at the bottom."""
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    font, lines = _fit(d, ladder["hook"], k, "head", 76, W - 2 * MARGIN, 2)
    y = _text_block(d, lines, font, y=MARGIN + 6, fill=k.p["text"])
    top, bottom = y + 24, H - MARGIN - 150
    rungs = tuple(ladder.get("rungs") or ROOMS)
    n = len(rungs)
    step = (bottom - top) / n
    pill_h = int(step * 0.78)
    highlight = set(ladder.get("highlight", ()))
    rf = k.font("head", int(pill_h * 0.62))
    for i, room in enumerate(reversed(rungs)):  # the top rung first
        py = int(top + i * step)
        width = 380 + int(i * 22)                 # wider toward the bottom, like a ladder
        x0 = (W - width) // 2
        hot = room in highlight
        d.rounded_rectangle([x0, py, x0 + width, py + pill_h], radius=pill_h // 2,
                            fill=k.p["accent"] if hot else k.p["panel"])
        tw = d.textlength(room, font=rf)
        d.text(((W - tw) / 2, py + pill_h * 0.12), room, font=rf,
               fill=k.p["on_accent"] if hot else k.p["panel_text"])
    _footer(img, k, cta=ladder.get("cta", "Where are you?"))
    _page(img, k, page, pages)
    return _save(img, out)


def render_who_taught(kit: Any, t: dict[str, Any], out: pathlib.Path) -> pathlib.Path:
    """Archetype 5 as a tag post: warm, text-led, names the relationships."""
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    if k.motif == "tiles":
        # A loose fan of letter tiles spelling a real word, low in the frame.
        word = str(t.get("fan", "WORDS")).upper()
        n = len(word)
        for i, ch in enumerate(word):
            tile = _tile(k, ch, 150).rotate(18 - i * (36 / max(1, n - 1)), expand=True, resample=Image.BICUBIC)
            x = W // 2 - (n * 150) // 2 + i * 150 - 10
            img.paste(tile, (x, H - MARGIN - 400 + int(abs(i - (n - 1) / 2)) * 22), tile)
    else:
        from generation.gin_rules import parse

        # A loose fan of real cards low in the frame, behind nothing.
        for i, card in enumerate(parse(t.get("fan", "KH QH JH 10H 9H"))):
            face = _card(k, card, 170).rotate(24 - i * 12, expand=True, resample=Image.BICUBIC)
            img.paste(face, (W // 2 - 400 + i * 130, H - MARGIN - 430 + abs(i - 2) * 26), face)
    font, lines = _fit(d, t["hook"], k, "head", 96, W - 2 * MARGIN, 4)
    y = _text_block(d, lines, font, y=MARGIN + 20, fill=k.p["text"])
    if t.get("sub"):
        sf, sl = _fit(d, t["sub"], k, "body", 42, W - 2 * MARGIN, 3)
        y = _text_block(d, sl, sf, y=y + 20, fill=k.p["accent"], gap=1.25)
    chips = t.get("chips", ["Grandma", "Mom", "Dad", "An aunt", "A neighbour"])
    cf = k.font("body", 36)
    widths = [d.textlength(c, font=cf) + 56 for c in chips]
    rows: list[list[tuple[str, float]]] = []
    row: list[tuple[str, float]] = []
    rw = 0.0
    for c, w_ in zip(chips, widths):
        if rw + w_ > W - 2 * MARGIN and row:
            rows.append(row)
            row, rw = [], 0.0
        row.append((c, w_))
        rw += w_ + 16
    rows.append(row)
    cy = y + 34
    for row in rows:
        total = sum(w_ for _, w_ in row) + 16 * (len(row) - 1)
        x = (W - total) / 2
        for c, w_ in row:
            d.rounded_rectangle([x, cy, x + w_, cy + 64], radius=32, outline=k.p["accent"], width=3,
                                fill=k.p["panel_alt"])
            bb = d.textbbox((0, 0), c, font=cf)
            ty = cy + 11 if k.motif == "cards" else cy + 32 - (bb[1] + bb[3]) / 2
            d.text((x + 28, ty), c, font=cf, fill=k.p["panel_alt_text"])
            x += w_ + 16
        cy += 80
    _footer(img, k, cta=t.get("cta", "Tell us below"))
    return _save(img, out)


def render_minigame(kit: Any, frame: pathlib.Path, g: dict[str, Any], out: pathlib.Path,
                    *, page: int | None = None, pages: int | None = None) -> pathlib.Path:
    """A mini-game spotlight: its name, a real frame, one plain line."""
    render_moment(kit, frame, {"headline": g["headline"], "sub": g.get("sub", "")}, out)
    k = _Kit(kit)
    img = Image.open(out).convert("RGB")
    d = ImageDraw.Draw(img)
    kf = k.font("body", 30)
    kicker = f"MINI-GAME · {g['name'].upper()}"
    tw = d.textlength(kicker, font=kf)
    d.rounded_rectangle([MARGIN, 18, MARGIN + tw + 48, 66], radius=24, fill=k.p["accent"])
    d.text((MARGIN + 24, 24), kicker, font=kf, fill=k.p["on_accent"])
    _page(img, k, page, pages)
    img.save(out, quality=95)
    return out


def render_puzzle_answer(kit: Any, puzzle: Any, out: pathlib.Path,
                         *, page: int | None = None, pages: int | None = None) -> pathlib.Path:
    """Carousel slide 2: the answer, the hand regrouped into its melds."""
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    font, lines = _fit(d, f"Throw the {puzzle.answer.spoken()}.", k, "head", 84, W - 2 * MARGIN, 2)
    y = _text_block(d, lines, font, y=MARGIN + 40, fill=k.p["accent"])
    eleven = [*puzzle.hand, puzzle.drawn]
    kept = [c for c in eleven if c != puzzle.answer]
    melded = [sorted(m, key=lambda c: (c.suit, c.rank)) for m in puzzle.melds_after]
    loose = sorted((c for c in kept if not any(c in m for m in puzzle.melds_after)), key=lambda c: c.rank)
    groups = melded + ([loose] if loose else [])
    cw = 112
    gy = y + 30
    lf = k.font("body", 32)
    for gi, group in enumerate(groups):
        is_loose = bool(loose) and gi == len(groups) - 1
        label = "Deadwood" if is_loose else ("Set" if len({c.rank for c in group}) == 1 else "Run")
        d.text((MARGIN, gy + 58), label, font=lf, fill=k.p["accent"] if is_loose else k.p["text"])
        x = MARGIN + 200
        for c in group:
            face = _card(k, c, cw)
            img.paste(face, (x, gy), face)
            x += cw + 10
        gy += int(cw * 1.4) + 22
    big = k.font("head", 88)
    res = "Gin!" if puzzle.deadwood_after == 0 else f"{puzzle.deadwood_after} deadwood. Knock."
    d.text(((W - d.textlength(res, font=big)) / 2, gy + 10), res, font=big, fill=k.p["text"])
    _footer(img, k)
    _page(img, k, page, pages)
    return _save(img, out)


def render_text_slide(kit: Any, s: dict[str, Any], out: pathlib.Path,
                      *, page: int | None = None, pages: int | None = None) -> pathlib.Path:
    """A carousel title / explanation / closing slide: kicker, headline, body, CTA."""
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)

    def content(layer: Image.Image, y: int) -> int:
        d = ImageDraw.Draw(layer)
        if s.get("kicker"):
            kf = k.font("body", 36)
            d.text(((W - d.textlength(s["kicker"], font=kf)) / 2, y), s["kicker"], font=kf, fill=k.p["accent"])
            y += 70
        font, lines = _fit(d, s["headline"], k, "head", 110, W - 2 * MARGIN, 4)
        y = _text_block(d, lines, font, y=y, fill=k.p["text"])
        if s.get("tiles"):
            words = [w.upper() for w in s["tiles"]]
            size = min(130, int((W - 2 * MARGIN) / (max(len(w) for w in words) * 1.14)))
            y += 40
            for w in words:
                y = _tile_row(layer, k, w, size=size, y=y) + 20
        if s.get("body"):
            bf, bl = _fit(d, s["body"], k, "body", 46, W - 2 * MARGIN - 40, 7)
            y = _text_block(d, bl, bf, y=y + 40, fill=k.p["text"], gap=1.32)
        return y

    y = _centred(img, k, content, MARGIN + 90, H - MARGIN - (330 if s.get("note") else 170))
    if s.get("note"):
        # A standing disclaimer, verbatim, in a panel so it cannot read as fine print.
        nf, nl = _fit(d, s["note"], k, "body", 34, W - 2 * MARGIN - 80, 3)
        nh = _block_height(nl, nf, 1.3)
        top = max(y + 40, H - MARGIN - 190 - nh - 60)
        d.rounded_rectangle([MARGIN, top, W - MARGIN, top + nh + 50], radius=28, fill=k.p["panel"])
        _text_block(d, nl, nf, y=top + 25, fill=k.p["panel_text"], gap=1.3)
    _footer(img, k, cta=s.get("cta"))
    _page(img, k, page, pages)
    return _save(img, out)


# --------------------------------------------------------------------------- 2026-10-06, round 3
#
# Templates that are not Gin Rummy Super's: text-led and step cards, built for
# ClickBid's "show the work, not the wallet" (its playbook archetypes 2, 3 and
# 14: The Two-Second Add, The Catch, The Straight Answer) and reused by any
# asset. No numbers are drawn here that the bank entry did not state.


def _icon(img: Image.Image, k: _Kit, *, cx: int, cy: int, size: int) -> None:
    """The asset's REAL brand icon (never a redrawn product surface)."""
    path = k.look.icon
    if not path or not pathlib.Path(path).is_file():
        return
    icon = Image.open(path).convert("RGBA")
    icon = icon.resize((size, size), Image.LANCZOS)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1], radius=int(size * 0.22), fill=255)
    alpha = Image.composite(icon.getchannel("A"), mask, mask)
    icon.putalpha(alpha)
    d = ImageDraw.Draw(img)
    pad = 10
    d.rounded_rectangle([cx - size // 2 - pad, cy - size // 2 - pad, cx + size // 2 + pad, cy + size // 2 + pad],
                        radius=int(size * 0.22) + pad, fill=k.p["accent"])
    img.paste(icon, (cx - size // 2, cy - size // 2), icon)


def _compose(img: Image.Image, k: _Kit, content, top: int, bottom: int) -> int:
    """
    Fit `content(layer, y, scale) -> end_y` between top and bottom, then centre it.

    Shrinks the type (scale 1.0 down to 0.6) until the block fits: the first
    ClickBid samples ran a long answer into the footer at full size.
    """
    scale = 1.0
    while True:
        probe = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        end = content(probe, top, scale)
        if end <= bottom or scale <= 0.6:
            break
        scale = round(scale - 0.05, 2)
    off = max(0, (bottom - end) // 2)
    img.paste(probe, (0, off), probe)
    return end + off


def _kicker(d, k: _Kit, text: str, y: int, scale: float) -> int:
    kf = k.font("body", int(34 * max(scale, 0.8)))
    d.text(((W - d.textlength(text, font=kf)) / 2, y), text, font=kf, fill=k.p["accent"])
    return y + int(66 * max(scale, 0.8))


def render_statement(kit: Any, s: dict[str, Any], out: pathlib.Path,
                     *, page: int | None = None, pages: int | None = None) -> pathlib.Path:
    """
    A plain sentence on the ground, with the brand icon and up to three points.

    ClickBid's "Plain type on ground" asset and its no-app / wallet posts: the
    product is never redrawn (the playbook forbids it), the icon is the real
    one, and every line is a `may_lean_on` sentence.
    """
    k = _Kit(kit)
    img = _ground(k)

    def content(layer: Image.Image, y: int, sc: float) -> int:
        d = ImageDraw.Draw(layer)
        if s.get("kicker"):
            y = _kicker(d, k, s["kicker"], y, sc)
        if s.get("icon", True) and k.look.icon:
            size = int(200 * sc)
            _icon(layer, k, cx=W // 2, cy=y + size // 2 + 10, size=size)
            y += size + 60
        font, lines = _fit(d, s["headline"], k, "head", int(104 * sc), W - 2 * MARGIN, 3)
        y = _text_block(d, lines, font, y=y, fill=k.p["text"])
        if s.get("body"):
            bf, bl = _fit(d, s["body"], k, "body", int(44 * sc), W - 2 * MARGIN - 40, 4)
            y = _text_block(d, bl, bf, y=y + 26, fill=k.p["text"], gap=1.3)
        points = list(s.get("points") or [])
        if points:
            pf = k.font("body", int(36 * max(sc, 0.8)))
            y += 40
            for p in points:
                pl = _wrap(d, p, pf, W - 2 * MARGIN - 110)
                ph = _block_height(pl, pf, 1.25) + 36
                d.rounded_rectangle([MARGIN, y, W - MARGIN, y + ph], radius=26, fill=k.p["panel"])
                d.ellipse([MARGIN + 30, y + ph // 2 - 10, MARGIN + 50, y + ph // 2 + 10], fill=k.p["accent"])
                yy = y + 18
                for line in pl:
                    d.text((MARGIN + 80, yy), line, font=pf, fill=k.p["panel_text"])
                    yy += int(sum(pf.getmetrics()) * 1.25)
                y += ph + 16
        return y

    _compose(img, k, content, MARGIN + 40 + (40 if page else 0), H - MARGIN - 180)
    _footer(img, k, cta=s.get("cta"))
    _page(img, k, page, pages)
    return _save(img, out)


def render_straight_answer(kit: Any, s: dict[str, Any], out: pathlib.Path,
                           *, page: int | None = None, pages: int | None = None) -> pathlib.Path:
    """The question people actually ask, in a panel; the plain answer beneath it."""
    k = _Kit(kit)
    img = _ground(k)
    kt = s.get("kicker") or k.look.kicker("straight_answer", "STRAIGHT ANSWER")

    def content(layer: Image.Image, y: int, sc: float) -> int:
        d = ImageDraw.Draw(layer)
        y = _kicker(d, k, kt, y, sc) + 10
        qf, ql = _fit(d, s["question"], k, "head", int(66 * sc), W - 2 * MARGIN - 100, 3)
        qh = _block_height(ql, qf) + 80
        d.rounded_rectangle([MARGIN, y, W - MARGIN, y + qh], radius=36, fill=k.p["panel"])
        _text_block(d, ql, qf, y=y + 40, fill=k.p["panel_text"])
        y += qh + 60
        af, al = _fit(d, s["answer"], k, "head", int(96 * sc), W - 2 * MARGIN, 4)
        y = _text_block(d, al, af, y=y, fill=k.p["accent"])
        if s.get("body"):
            bf, bl = _fit(d, s["body"], k, "body", int(44 * max(sc, 0.8)), W - 2 * MARGIN - 40, 5)
            y = _text_block(d, bl, bf, y=y + 30, fill=k.p["text"], gap=1.3)
        return y

    _compose(img, k, content, MARGIN + 40 + (40 if page else 0), H - MARGIN - 180)
    _footer(img, k, cta=s.get("cta"))
    _page(img, k, page, pages)
    return _save(img, out)


def render_step_card(kit: Any, s: dict[str, Any], out: pathlib.Path,
                     *, page: int | None = None, pages: int | None = None) -> pathlib.Path:
    """One step, large: its number in the accent disc, a title, one plain line."""
    k = _Kit(kit)
    img = _ground(k)
    note_h = 0
    if s.get("note"):
        d0 = ImageDraw.Draw(img)
        nf2, nl = _fit(d0, s["note"], k, "body", 34, W - 2 * MARGIN - 80, 3)
        note_h = _block_height(nl, nf2, 1.3) + 50

    def content(layer: Image.Image, y: int, sc: float) -> int:
        d = ImageDraw.Draw(layer)
        if s.get("kicker"):
            y = _kicker(d, k, s["kicker"], y, sc)
        r = int(130 * sc)
        cx, cy = W // 2, y + r
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=k.p["accent"])
        nf = k.font("head", int(170 * sc))
        num = str(s.get("step", ""))
        bb = d.textbbox((0, 0), num, font=nf)
        d.text((cx - (bb[2] - bb[0]) / 2 - bb[0], cy - (bb[3] - bb[1]) / 2 - bb[1]), num, font=nf,
               fill=k.p["on_accent"])
        y = cy + r + 50
        font, lines = _fit(d, s["headline"], k, "head", int(100 * sc), W - 2 * MARGIN, 3)
        y = _text_block(d, lines, font, y=y, fill=k.p["text"])
        if s.get("body"):
            bf, bl = _fit(d, s["body"], k, "body", int(44 * max(sc, 0.8)), W - 2 * MARGIN - 40, 5)
            y = _text_block(d, bl, bf, y=y + 30, fill=k.p["text"], gap=1.3)
        return y

    bottom = H - MARGIN - 180 - (note_h + 30 if note_h else 0)
    _compose(img, k, content, MARGIN + 40 + (40 if page else 0), bottom)
    if s.get("note"):
        # A standing disclaimer, verbatim, in a panel so it cannot read as fine print.
        d = ImageDraw.Draw(img)
        top = H - MARGIN - 180 - note_h
        d.rounded_rectangle([MARGIN, top, W - MARGIN, top + note_h], radius=28, fill=k.p["panel"])
        _text_block(d, nl, nf2, y=top + 25, fill=k.p["panel_text"], gap=1.3)
    _footer(img, k, cta=s.get("cta"))
    _page(img, k, page, pages)
    return _save(img, out)


def as_story(kit: Any, still: pathlib.Path, out: pathlib.Path) -> pathlib.Path:
    """Any 4:5 template on a 9:16 Story ground, inside the Stories safe zones."""
    k = _Kit(kit)
    sw, sh = 1080, 1920
    ground = Image.new("RGB", (sw, sh), k.p["ground"])
    card = Image.open(still).convert("RGB")
    # Stories safe zones: ~250px top (profile bar), ~340px bottom (reply bar).
    top, bottom = 250, sh - 340
    scale = min((bottom - top) / card.height, sw / card.width)
    card = card.resize((int(card.width * scale), int(card.height * scale)), Image.LANCZOS)
    ground.paste(card, ((sw - card.width) // 2, top + (bottom - top - card.height) // 2))
    out.parent.mkdir(parents=True, exist_ok=True)
    ground.save(out, quality=95)
    return out
