"""
Gin Rummy Super's drawn image templates (operator, 2026-10-06).

"you constantly do the same concept of an image post ... i want you to build a
strategy and tactics for 6 different image post templates ... and alternate
between different image posts". Every GRS still before this was one Nano Banana
render of a phone in a hand. The templates here are the operator's own playbook
archetypes (`config/assets/guides/ginrummysuper/image.md`, section 8) that can
be DRAWN: no image model, no credits, and every card, number and word correct by
construction because Pillow put it there (`generation/puzzle_card.py`'s
argument, measured at 41% garbled text when a model was asked to draw it).

  hand_puzzle   archetype 1  The Hand Puzzle -- a computed, unambiguous discard
  rule_card     archetype 2  The Three-Move Teach, one-card form (Gin Rummy 101)
  two_option    archetype 11 The Two-Option Question (the "survey")
  this_or_that  archetype 11, lifestyle form -- a split choice
  nemesis       archetype 6  The Nemesis -- name the relationship
  moment        a real frame from a REVIEWED recording window, lightly framed

Every renderer draws on the asset's own brand kit (`generation.brand_kit`):
Lilita One headlines, Montserrat body, ink ground, gold emphasis, green ONLY on
the action element, and only the kit's approved text/ground pairs. 4:5, 1080x1350.
"""

from __future__ import annotations

import pathlib
from typing import Any, Sequence

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from generation.gin_rules import Card, Puzzle

W, H = 1080, 1350
MARGIN = 64
SUIT_FONT_CANDIDATES = (
    pathlib.Path("C:/Windows/Fonts/seguisym.ttf"),
    pathlib.Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
)

__all__ = [
    "render_hand_puzzle",
    "render_moment",
    "render_nemesis",
    "render_rule_card",
    "render_this_or_that",
    "render_two_option",
]


def _rgb(hex_: str) -> tuple[int, int, int]:
    hex_ = hex_.lstrip("#")
    return tuple(int(hex_[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


class _Kit:
    def __init__(self, kit: Any) -> None:
        self.p = {k: _rgb(v) for k, v in kit.palette.items()}
        self.head = str(kit.font_path)
        self.body = str(kit.body_font_path or kit.font_path)
        self.logo = pathlib.Path(kit.logo_path) if kit.logo_path else None
        self.suit = next((str(p) for p in SUIT_FONT_CANDIDATES if p.exists()), self.body)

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
        if len(lines) <= max_lines:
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


# --------------------------------------------------------------------------- pieces


def _ground(k: _Kit) -> Image.Image:
    """Ink ground with a soft purple glow from the top -- the kit's surface roles."""
    img = Image.new("RGB", (W, H), k.p["ink"])
    glow = Image.new("RGB", (W, H), k.p["purple_deep"])
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).ellipse([-W * 0.4, -H * 0.55, W * 1.4, H * 0.55], fill=190)
    img.paste(glow, (0, 0), mask.filter(ImageFilter.GaussianBlur(160)))
    return img


def _footer(img: Image.Image, k: _Kit, *, cta: str | None = None) -> None:
    """Logo bottom-left, optional green CTA pill bottom-right (green = action only)."""
    draw = ImageDraw.Draw(img)
    base_y = H - MARGIN - 110
    if k.logo and k.logo.exists():
        logo = Image.open(k.logo).convert("RGBA")
        logo.thumbnail((260, 150))
        img.paste(logo, (MARGIN, base_y + (96 - logo.height) // 2), logo)
    if cta:
        font = k.font("head", 40)
        tw = draw.textlength(cta, font=font)
        x1 = W - MARGIN
        x0 = x1 - tw - 72
        draw.rounded_rectangle([x0, base_y + 8, x1, base_y + 88], radius=40, fill=k.p["cta"])
        draw.text((x0 + 36, base_y + 22), cta, font=font, fill=k.p["white"])


def _card(k: _Kit, card: Card, w: int, *, highlight: bool = False) -> Image.Image:
    """One face-up card, GRS style: white face, red and deep-blue suits."""
    h = int(w * 1.4)
    pad = 10 if highlight else 0
    img = Image.new("RGBA", (w + 2 * pad, h + 2 * pad), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if highlight:
        d.rounded_rectangle([0, 0, w + 2 * pad - 1, h + 2 * pad - 1], radius=int(w * 0.14) + pad, fill=k.p["gold"])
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
    d.rounded_rectangle(inner, radius=int(w * 0.08), fill=k.p["purple"])
    # Diamond lattice, the classic card back, in gold on purple.
    step = max(10, w // 6)
    lattice = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ld = ImageDraw.Draw(lattice)
    for x in range(-h, w + h, step):
        ld.line([(x, 0), (x + h, h)], fill=k.p["gold"] + (150,), width=2)
        ld.line([(x, h), (x + h, 0)], fill=k.p["gold"] + (150,), width=2)
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle(inner, radius=int(w * 0.08), fill=255)
    img.paste(lattice, (0, 0), Image.composite(lattice.getchannel("A"), mask, mask))
    d.rounded_rectangle(inner, radius=int(w * 0.08), outline=k.p["gold"], width=3)
    pip = k.font("suit", int(w * 0.42))
    bb = d.textbbox((0, 0), "♣", font=pip)
    cx, cy = w / 2, h / 2
    d.ellipse([cx - w * 0.28, cy - w * 0.28, cx + w * 0.28, cy + w * 0.28], fill=k.p["purple_deep"], outline=k.p["gold"], width=3)
    d.text((cx - (bb[2] - bb[0]) / 2 - bb[0], cy - (bb[3] - bb[1]) / 2 - bb[1]), "♣", font=pip, fill=k.p["gold"])
    return img


def _felt(img: Image.Image, box: tuple[int, int, int, int]) -> None:
    """The green table the game itself is played on."""
    d = ImageDraw.Draw(img)
    d.rounded_rectangle(box, radius=48, fill=(23, 105, 52), outline=(201, 140, 40), width=8)


# --------------------------------------------------------------------------- templates


def render_hand_puzzle(kit: Any, puzzle: Puzzle, out: pathlib.Path, *, hook: str) -> pathlib.Path:
    """Archetype 1. Ten cards held, the card just drawn highlighted, one question."""
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    font, lines = _fit(d, hook, k, "head", 84, W - 2 * MARGIN, 3)
    y = _text_block(d, lines, font, y=MARGIN + 10, fill=k.p["white"])

    table = (MARGIN - 20, y + 30, W - MARGIN + 20, H - MARGIN - 180)
    _felt(img, table)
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
    _footer(img, k, cta="Call it below")
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, quality=95)
    return out


def render_rule_card(kit: Any, rule: dict[str, Any], out: pathlib.Path) -> pathlib.Path:
    """Archetype 2, one-card form: a GRS rule, plainly, with its worked example."""
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    kicker = k.font("body", 36)
    kt = "GIN RUMMY 101"
    d.text(((W - d.textlength(kt, font=kicker)) / 2, MARGIN + 6), kt, font=kicker, fill=k.p["gold"])
    font, lines = _fit(d, rule["title"], k, "head", 104, W - 2 * MARGIN, 2)
    y = _text_block(d, lines, font, y=MARGIN + 66, fill=k.p["white"])
    body_font, body_lines = _fit(d, rule["body"], k, "body", 44, W - 2 * MARGIN - 40, 5)
    y = _text_block(d, body_lines, body_font, y=y + 26, fill=k.p["white"], gap=1.3)

    example = rule.get("example") or {}
    if example:
        inner_w = W - 2 * MARGIN - 80
        ef, el = _fit(d, example["text"], k, "body", 40, inner_w, 4)
        big = k.font("head", 128)
        line_h = int(sum(ef.getmetrics()) * 1.25)
        box_h = 40 + len(el) * line_h + 20 + 150 + 30
        free = (H - MARGIN - 170) - (y + 34)
        top = y + 34 + max(0, (free - box_h) // 2)
        d.rounded_rectangle((MARGIN, top, W - MARGIN, top + box_h), radius=36, fill=k.p["purple_deep"])
        ey = _text_block(d, el, ef, y=top + 40, fill=k.p["white"], gap=1.25)
        result = str(example["result"])
        d.text(((W - d.textlength(result, font=big)) / 2, ey + 14), result, font=big, fill=k.p["gold"])
    _footer(img, k)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, quality=95)
    return out


def _split(img: Image.Image, k: _Kit, top: int, left: str, right: str, tags: Sequence[str]) -> None:
    d = ImageDraw.Draw(img)
    gap = 24
    half = (W - 2 * MARGIN - gap) // 2
    bottom = min(H - MARGIN - 170, top + 640)
    for i, (word, tag, ground) in enumerate(((left, tags[0], k.p["purple"]), (right, tags[1], k.p["purple_deep"]))):
        x0 = MARGIN + i * (half + gap)
        d.rounded_rectangle([x0, top, x0 + half, bottom], radius=40, fill=ground)
        tf = k.font("head", 150)
        d.text((x0 + (half - d.textlength(tag, font=tf)) / 2, top + 40), tag, font=tf, fill=k.p["gold"])
        wf, wl = _fit(d, word, k, "head", 72, half - 60, 4)
        block_h = len(wl) * int(sum(wf.getmetrics()) * 1.12)
        _text_block(d, wl, wf, y=(top + 230 + bottom) // 2 - block_h // 2, fill=k.p["white"], x_center=x0 + half // 2)


def render_two_option(kit: Any, q: dict[str, Any], out: pathlib.Path) -> pathlib.Path:
    """Archetype 11: two options, never four. Answered in the comments."""
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    font, lines = _fit(d, q["question"], k, "head", 88, W - 2 * MARGIN, 3)
    y = _text_block(d, lines, font, y=MARGIN + 10, fill=k.p["white"])
    _split(img, k, y + 40, q["a"], q["b"], ("A", "B"))
    _footer(img, k, cta="Pick one below")
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, quality=95)
    return out


def render_this_or_that(kit: Any, q: dict[str, Any], out: pathlib.Path) -> pathlib.Path:
    """Archetype 11, lifestyle form: THIS or THAT, one tap to answer."""
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    kicker = k.font("head", 96)
    title = "This or that?"
    d.text(((W - d.textlength(title, font=kicker)) / 2, MARGIN), title, font=kicker, fill=k.p["gold"])
    sub_font, sub_lines = _fit(d, q.get("context", "At the card table:"), k, "body", 42, W - 2 * MARGIN, 2)
    y = _text_block(d, sub_lines, sub_font, y=MARGIN + 130, fill=k.p["white"])
    _split(img, k, y + 30, q["this"], q["that"], ("1", "2"))
    _footer(img, k, cta="Comment 1 or 2")
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, quality=95)
    return out


def render_nemesis(kit: Any, n: dict[str, Any], out: pathlib.Path) -> pathlib.Path:
    """Archetype 6: two hands facing off across the table. Name the relationship."""
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    font, lines = _fit(d, n["hook"], k, "head", 90, W - 2 * MARGIN, 3)
    y = _text_block(d, lines, font, y=MARGIN + 10, fill=k.p["white"])
    table = (MARGIN - 20, y + 30, W - MARGIN + 20, H - MARGIN - 180)
    _felt(img, table)
    cx, top, bottom = W // 2, table[1], table[3]
    back = _card_back(k, 120)
    for i in range(5):  # opponent: face-down fan at the top
        img.paste(back, (cx - 300 + i * 120, top + 40), back)
    vs = k.font("head", 120)
    d.text((cx - d.textlength("VS", font=vs) / 2, (top + bottom) // 2 - 80), "VS", font=vs, fill=k.p["gold"])
    names = k.font("body", 40)
    d.text((table[0] + 40, (top + bottom) // 2 - 40), n.get("left", "You"), font=names, fill=k.p["white"])
    right = n.get("right", "Them")
    d.text((table[2] - 40 - d.textlength(right, font=names), (top + bottom) // 2 - 40), right, font=names, fill=k.p["white"])
    from generation.gin_rules import parse
    for i, card in enumerate(parse(n.get("hand", "7H 8H 9H QS QD"))):  # you: face up
        face = _card(k, card, 120)
        img.paste(face, (cx - 300 + i * 120, bottom - 40 - face.height), face)
    _footer(img, k, cta="Name them below")
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, quality=95)
    return out


def render_moment(kit: Any, frame: pathlib.Path, m: dict[str, Any], out: pathlib.Path) -> pathlib.Path:
    """A real frame of the game, lightly framed -- the imperfection is the credibility."""
    k = _Kit(kit)
    shot = Image.open(frame).convert("RGB")
    bg = shot.copy()
    s = max(W / bg.width, H / bg.height)
    bg = bg.resize((int(bg.width * s) + 1, int(bg.height * s) + 1)).crop((0, 0, W, H))
    bg = bg.filter(ImageFilter.GaussianBlur(40))
    base = Image.blend(bg, Image.new("RGB", (W, H), k.p["ink"]), 0.55)
    d = ImageDraw.Draw(base)
    font, lines = _fit(d, m["headline"], k, "head", 88, W - 2 * MARGIN, 3)
    y = _text_block(d, lines, font, y=MARGIN + 10, fill=k.p["white"])
    framed_w = W - 2 * MARGIN + 40
    pic = shot.resize((framed_w, int(framed_w * shot.height / shot.width)))
    py = max(y + 40, (H - pic.height) // 2)
    d.rounded_rectangle([MARGIN - 28, py - 8, MARGIN - 28 + framed_w + 16, py + pic.height + 8], radius=24, fill=k.p["gold"])
    base.paste(pic, (MARGIN - 20, py))
    if m.get("sub"):
        sf, sl = _fit(d, m["sub"], k, "body", 42, W - 2 * MARGIN, 3)
        _text_block(d, sl, sf, y=py + pic.height + 40, fill=k.p["white"], gap=1.25)
    _footer(base, k)
    out.parent.mkdir(parents=True, exist_ok=True)
    base.save(out, quality=95)
    return out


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
    d.rounded_rectangle([W - MARGIN - tw - 36, 22, W - MARGIN, 72], radius=25, fill=k.p["purple_deep"])
    d.text((W - MARGIN - tw - 18, 30), label, font=f, fill=k.p["white"])
    if page < pages:
        # The arrow is DRAWN: Lilita One has no arrow glyph and renders nothing.
        cue = "Swipe"
        cf = k.font("head", 40)
        cw = d.textlength(cue, font=cf)
        ax = W - MARGIN - 34
        ay = H - MARGIN - 60
        d.text((ax - 14 - cw, H - MARGIN - 82), cue, font=cf, fill=k.p["gold"])
        d.polygon([(ax, ay - 16), (ax + 30, ay), (ax, ay + 16)], fill=k.p["gold"])


def render_room_ladder(kit: Any, ladder: dict[str, Any], out: pathlib.Path,
                       *, page: int | None = None, pages: int | None = None) -> pathlib.Path:
    """Archetype 4: the fifteen rooms as a ladder, Amateur at the bottom."""
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    font, lines = _fit(d, ladder["hook"], k, "head", 76, W - 2 * MARGIN, 2)
    y = _text_block(d, lines, font, y=MARGIN + 6, fill=k.p["white"])
    top, bottom = y + 24, H - MARGIN - 150
    n = len(ROOMS)
    step = (bottom - top) / n
    pill_h = int(step * 0.78)
    highlight = set(ladder.get("highlight", ()))
    rf = k.font("head", int(pill_h * 0.62))
    for i, room in enumerate(reversed(ROOMS)):  # Legend first, at the top
        py = int(top + i * step)
        width = 380 + int(i * 22)                 # wider toward the bottom, like a ladder
        x0 = (W - width) // 2
        hot = room in highlight
        d.rounded_rectangle([x0, py, x0 + width, py + pill_h], radius=pill_h // 2,
                            fill=k.p["gold"] if hot else k.p["purple"])
        tw = d.textlength(room, font=rf)
        d.text(((W - tw) / 2, py + pill_h * 0.12), room, font=rf,
               fill=k.p["ink"] if hot else k.p["white"])
    _footer(img, k, cta=ladder.get("cta", "Name your room"))
    _page(img, k, page, pages)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, quality=95)
    return out


def render_who_taught(kit: Any, t: dict[str, Any], out: pathlib.Path) -> pathlib.Path:
    """Archetype 5 as a tag post: warm, text-led, names the relationships."""
    from generation.gin_rules import parse

    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    # A loose fan of real cards low in the frame, behind nothing.
    for i, card in enumerate(parse(t.get("fan", "KH QH JH 10H 9H"))):
        face = _card(k, card, 170).rotate(24 - i * 12, expand=True, resample=Image.BICUBIC)
        img.paste(face, (W // 2 - 400 + i * 130, H - MARGIN - 430 + abs(i - 2) * 26), face)
    font, lines = _fit(d, t["hook"], k, "head", 96, W - 2 * MARGIN, 4)
    y = _text_block(d, lines, font, y=MARGIN + 20, fill=k.p["white"])
    if t.get("sub"):
        sf, sl = _fit(d, t["sub"], k, "body", 42, W - 2 * MARGIN, 3)
        y = _text_block(d, sl, sf, y=y + 20, fill=k.p["gold"], gap=1.25)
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
            d.rounded_rectangle([x, cy, x + w_, cy + 64], radius=32, outline=k.p["gold"], width=3,
                                fill=k.p["purple_deep"])
            d.text((x + 28, cy + 11), c, font=cf, fill=k.p["white"])
            x += w_ + 16
        cy += 80
    _footer(img, k, cta=t.get("cta", "Tag them below"))
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, quality=95)
    return out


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
    d.rounded_rectangle([MARGIN, 18, MARGIN + tw + 48, 66], radius=24, fill=k.p["gold"])
    d.text((MARGIN + 24, 24), kicker, font=kf, fill=k.p["ink"])
    _page(img, k, page, pages)
    img.save(out, quality=95)
    return out


def render_puzzle_answer(kit: Any, puzzle: Puzzle, out: pathlib.Path,
                         *, page: int | None = None, pages: int | None = None) -> pathlib.Path:
    """Carousel slide 2: the answer, the hand regrouped into its melds."""
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    font, lines = _fit(d, f"Throw the {puzzle.answer.spoken()}.", k, "head", 84, W - 2 * MARGIN, 2)
    y = _text_block(d, lines, font, y=MARGIN + 40, fill=k.p["gold"])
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
        d.text((MARGIN, gy + 58), label, font=lf, fill=k.p["gold"] if is_loose else k.p["white"])
        x = MARGIN + 200
        for c in group:
            face = _card(k, c, cw)
            img.paste(face, (x, gy), face)
            x += cw + 10
        gy += int(cw * 1.4) + 22
    big = k.font("head", 88)
    res = "Gin!" if puzzle.deadwood_after == 0 else f"{puzzle.deadwood_after} deadwood. Knock."
    d.text(((W - d.textlength(res, font=big)) / 2, gy + 10), res, font=big, fill=k.p["white"])
    _footer(img, k)
    _page(img, k, page, pages)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, quality=95)
    return out


def render_text_slide(kit: Any, s: dict[str, Any], out: pathlib.Path,
                      *, page: int | None = None, pages: int | None = None) -> pathlib.Path:
    """A carousel title / explanation / closing slide: kicker, headline, body, CTA."""
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    y = MARGIN + 90
    if s.get("kicker"):
        kf = k.font("body", 36)
        d.text(((W - d.textlength(s["kicker"], font=kf)) / 2, y), s["kicker"], font=kf, fill=k.p["gold"])
        y += 70
    font, lines = _fit(d, s["headline"], k, "head", 110, W - 2 * MARGIN, 4)
    y = _text_block(d, lines, font, y=y, fill=k.p["white"])
    if s.get("body"):
        bf, bl = _fit(d, s["body"], k, "body", 46, W - 2 * MARGIN - 40, 7)
        _text_block(d, bl, bf, y=y + 40, fill=k.p["white"], gap=1.32)
    _footer(img, k, cta=s.get("cta"))
    _page(img, k, page, pages)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, quality=95)
    return out


def as_story(kit: Any, still: pathlib.Path, out: pathlib.Path) -> pathlib.Path:
    """Any 4:5 template on a 9:16 Story ground, inside the Stories safe zones."""
    k = _Kit(kit)
    sw, sh = 1080, 1920
    ground = Image.new("RGB", (sw, sh), k.p["ink"])
    card = Image.open(still).convert("RGB")
    # Stories safe zones: ~250px top (profile bar), ~340px bottom (reply bar).
    top, bottom = 250, sh - 340
    scale = min((bottom - top) / card.height, sw / card.width)
    card = card.resize((int(card.width * scale), int(card.height * scale)), Image.LANCZOS)
    ground.paste(card, ((sw - card.width) // 2, top + (bottom - top - card.height) // 2))
    out.parent.mkdir(parents=True, exist_ok=True)
    ground.save(out, quality=95)
    return out
