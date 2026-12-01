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

PLAYING CARDS ARE PASTED, NEVER DRAWN (operator, 2026-10-07: "dont generate
yourself"). Every card face and back comes from a downloaded public-domain deck
in `generation/assets/cards/` (`SOURCE.md` there has the licences); the text,
layout and frame are still Pillow's.

Every renderer draws on the asset's own brand kit (`generation.brand_kit`), and
a theme may only name pairs the kit lists as approved -- `tests/` checks every
theme's text/ground pairs against `approved_pairs`. 4:5, 1080x1350.
"""

from __future__ import annotations

import contextvars
import dataclasses
import functools
import pathlib
from typing import Any, Mapping, Sequence

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageStat

from generation import safe_zone

W, H = 1080, 1350
MARGIN = 64
#: The feed safe zone (`generation.safe_zone`, operator 2026-12-01): every
#: headline, kicker, logo and CTA sits inside it so neither Facebook's square
#: crop nor the Instagram grid's 3:4 crop cuts it. x 58..1022, y 159..1191.
#: `_save` measures every render against it and refuses one that leaves it.
SAFE = safe_zone.safe_box(W, H)
#: TOP is where a first line's y goes: 10px inside the zone, so an outlined
#: ("game" style) glyph's stroke still lands inside it.
TOP, BOTTOM = SAFE[1] + 10, SAFE[3]
#: Height reserved under the footer row for a kit's standing footnote line.
FOOTNOTE_ROOM = 44
#: Head room a carousel page marker takes above the first line of a slide.
PAGE_ROOM = 70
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
    #: "flat" (the kit's colours on a plain ground) or "game": the asset's own
    #: game UI -- real game art behind, the game's panels, buttons and letter
    #: cards. Operator 2026-10-07 for Word Match: "all your templates if not
    #: directly based on game graphics should be in the design language of the
    #: game". See `_game_ground` and friends.
    style: str = "flat"
    #: Real game art for the "game" ground, cropped not redrawn (provenance in
    #: the kit's game/SOURCE.md). Each post uses `ground_art[ground_index % n]`,
    #: cover-fitted to the canvas, so one landscape file serves 4:5 and 9:16.
    ground_art: tuple[pathlib.Path, ...] = ()
    #: Which art this post uses; the lane sets it per post (template + key).
    ground_index: int = 0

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
        # Optional `avatar.png` beside the logo: the page's profile picture, so a
        # post reads as coming from the account people already follow. Opt-in per
        # kit (E4 Chess Trainer's sunglasses knight, operator 2026-10-16).
        avatar = self.logo.parent / "avatar.png" if self.logo else None
        self.avatar = avatar if avatar and avatar.exists() else None
        self.suit = next((str(p) for p in SUIT_FONT_CANDIDATES if p.exists()), self.body)
        self.logo_plate = bool((getattr(kit, "logo_rules", None) or {}).get("scrim_required_over"))
        self.motif = look.motif
        self.game = look.style == "game"
        # Game titles are outlined (white or yellow letters with a dark rim), so
        # every light line `_text_block` draws in this render gets the rim.
        _STROKE.set(self.p.get("ground") if self.game else None)
        # The bottom edge of everything this render draws: the safe zone's,
        # raised by the footnote line when the kit carries one.
        self.bottom = BOTTOM - (FOOTNOTE_ROOM if look.footnote else 0)
        # A render starts here: measure it from a clean slate (`_save` checks).
        safe_zone.start()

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
    # The "game" outline adds its stroke on both sides of every line: a line
    # fitted to the bare width overran the safe zone by the rim (2026-12-01).
    rim = (lambda sz: 2 * max(2, int(sz * 0.075))) if _STROKE.get() is not None else (lambda sz: 0)
    while size > max_size * 0.6:
        font = k.font(which, size)
        w = width - rim(size)
        lines = _wrap(draw, text, font, w)
        if len(lines) <= max_lines and all(draw.textlength(l, font=font) <= w for l in lines):
            return font, lines
        size -= 4
    font = k.font(which, size)
    return font, _wrap(draw, text, font, width - rim(size))


#: The outline colour for light text in the current render ("game" style only).
_STROKE: contextvars.ContextVar[tuple[int, int, int] | None] = contextvars.ContextVar("_STROKE", default=None)


def _is_light(rgb: Any) -> bool:
    r, g, b = rgb[:3]
    return 0.299 * r + 0.587 * g + 0.114 * b > 150


def _text_block(draw, lines, font, *, y: int, fill, x_center: int = W // 2, gap: float = 1.12) -> int:
    asc, desc = font.getmetrics()
    lh = int((asc + desc) * gap)
    rim = _STROKE.get()
    stroke = {}
    if rim is not None and _is_light(fill):
        stroke = {"stroke_width": max(2, int(font.size * 0.075)), "stroke_fill": rim}
    for line in lines:
        tw = draw.textlength(line, font=font)
        draw.text((x_center - tw / 2, y), line, font=font, fill=fill, **stroke)
        y += lh
    return y


def _block_height(lines, font, gap: float = 1.12) -> int:
    asc, desc = font.getmetrics()
    return len(lines) * int((asc + desc) * gap)


# --------------------------------------------------------------------------- pieces


def _ground(k: _Kit) -> Image.Image:
    """Ink ground with a soft glow from the top -- the kit's surface roles."""
    if k.game and k.look.ground_art:
        return _game_ground(k, W, H, 0)
    img = Image.new("RGB", (W, H), k.p["ground"])
    glow = Image.new("RGB", (W, H), k.p["glow"])
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).ellipse([-W * 0.4, -H * 0.55, W * 1.4, H * 0.55], fill=190)
    img.paste(glow, (0, 0), mask.filter(ImageFilter.GaussianBlur(160)))
    return img


def _footer_logo(k: _Kit) -> Image.Image | None:
    if not (k.logo and k.logo.exists()):
        return None
    logo = Image.open(k.logo).convert("RGBA")
    logo.thumbnail((260, 150) if not k.logo_plate or k.game else (200, 112))
    return logo


def _footer_rows(k: _Kit, logo: Image.Image | None) -> tuple[int, int]:
    """(base_y of the 96px footer row, the topmost y anything in the footer reaches)."""
    half = max(48, (logo.height + 1) // 2 if logo else 0, (AVATAR_D + 1) // 2 if k.avatar else 0)
    base_y = k.bottom - 48 - half
    return base_y, base_y + 48 - half


def footer_top(k: _Kit) -> int:
    """The highest y the footer (logo, avatar, CTA) occupies: content ends above it."""
    return _footer_rows(k, _footer_logo(k))[1]


def _footer(img: Image.Image, k: _Kit, *, cta: str | None = None) -> bool:
    """
    Logo bottom-left, optional CTA pill bottom-right (the action colour = action only).

    Returns whether a CTA was drawn, so `_page` knows the corner is taken.
    """
    draw = ImageDraw.Draw(img)
    logo = _footer_logo(k)
    # The footer row is 96px; a tall logo or the avatar overhangs it evenly
    # above and below. Its BOTTOM sits on `k.bottom`, the safe zone's edge (it
    # was 14px above the canvas margin, which a square crop cut through).
    base_y, _ = _footer_rows(k, logo)
    lx = MARGIN
    if k.avatar:
        aw = _paste_avatar(img, k, x=MARGIN, cy=base_y + 48)
        safe_zone.mark(img, "logo", "avatar", (MARGIN, base_y + 48 - aw // 2, MARGIN + aw, base_y + 48 + aw // 2))
        lx += aw + 22
    logo_right = MARGIN
    if logo is not None:
        ly = base_y + (96 - logo.height) // 2
        # The plate is required only over red / orange / dark brown; the game
        # ground puts the mark on grass, where it stands on its own.
        if k.logo_plate and not k.game:
            # The kit's own rule (`logo_rules.scrim_required_over`): a light
            # plate BEHIND the unmodified mark on a dark ground. Word Match.
            pad = 10
            draw.rounded_rectangle([MARGIN - pad, ly - pad, MARGIN + logo.width + pad, ly + logo.height + pad],
                                   radius=18, fill=(255, 255, 255))
        img.paste(logo, (lx, ly), logo)
        safe_zone.mark(img, "logo", "logo", (lx, ly, lx + logo.width, ly + logo.height))
        logo_right = lx + logo.width
    if cta and k.game:
        _game_button(img, k, cta, right=W - MARGIN, top=base_y + 4, clear=logo_right)
    elif cta:
        # Never over the logo: the label shrinks until the pill clears it.
        size = 40
        while True:
            font = k.font("head", size)
            tw = draw.textlength(cta, font=font)
            if W - MARGIN - tw - 72 >= logo_right + 24 or size <= 26:
                break
            size -= 2
        x1 = W - MARGIN
        x0 = x1 - tw - 72
        draw.rounded_rectangle([x0, base_y + 8, x1, base_y + 88], radius=40, fill=k.p["cta"])
        safe_zone.mark(img, "cta", cta, (x0, base_y + 8, x1, base_y + 88))
        bb = draw.textbbox((0, 0), cta, font=font)
        ty = base_y + 22 if k.look.motif == "cards" and size == 40 else base_y + 48 - (bb[1] + bb[3]) / 2
        draw.text((x0 + 36, ty), cta, font=font, fill=k.p["cta_text"])
    if k.look.footnote:
        ff = k.font("body", 24)
        note = k.look.footnote
        draw.text(((W - draw.textlength(note, font=ff)) / 2, k.bottom + 10), note, font=ff, fill=k.p["muted"])
    return bool(cta)


AVATAR_D = 112


@functools.lru_cache(maxsize=None)
def _avatar_disc(path: str, d: int, ring: tuple[int, int, int]) -> Image.Image:
    """The profile picture as a round badge with a thin accent ring, like the page's own avatar."""
    src = Image.open(path).convert("RGBA")
    side = min(src.size)
    src = src.crop(((src.width - side) // 2, (src.height - side) // 2,
                    (src.width + side) // 2, (src.height + side) // 2))
    s = 4  # draw the mask big, then shrink, so the edge is smooth
    inner = d - 8
    mask = Image.new("L", (inner * s, inner * s), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, inner * s - 1, inner * s - 1], fill=255)
    disc = Image.new("RGBA", (d * s, d * s), (0, 0, 0, 0))
    ImageDraw.Draw(disc).ellipse([0, 0, d * s - 1, d * s - 1], fill=ring + (255,))
    face = src.resize((inner * s, inner * s), Image.LANCZOS)
    disc.paste(face, (4 * s, 4 * s), mask)
    return disc.resize((d, d), Image.LANCZOS)


def _paste_avatar(img: Image.Image, k: _Kit, *, x: int, cy: int) -> int:
    """Paste the kit's avatar centred on `cy`; returns its width."""
    disc = _avatar_disc(str(k.avatar), AVATAR_D, k.p["accent"])
    img.paste(disc, (x, cy - AVATAR_D // 2), disc)
    return AVATAR_D


CARD_ART_DIR = pathlib.Path(__file__).resolve().parent / "assets" / "cards"


@functools.lru_cache(maxsize=None)
def _card_art(name: str) -> Image.Image:
    """
    One card image from the downloaded deck, `AS` .. `KC` or `back`.

    NEVER DRAWN, operator 2026-10-07: "only use the exact same card designs as
    are in the gin rummy super game, or alternatively download a playing card
    design set to use but dont generate yourself". The cards drawn here before
    looked home-made next to the game. Provenance and licences:
    `generation/assets/cards/SOURCE.md`. A missing file raises -- a post with a
    blank where a card should be is worse than no post.
    """
    path = CARD_ART_DIR / f"{name}.png"
    if not path.is_file():
        raise FileNotFoundError(f"card art {path} is missing")
    return Image.open(path).convert("RGBA")


def _fit_card(art: Image.Image, w: int) -> Image.Image:
    """
    The art inside the layout's card box (w x 1.4w), aspect kept, centred.

    Every layout in this module spaces cards on a 1.4 ratio; the deck is ~1.46.
    Fitting by height keeps every layout as it was and never stretches the art.
    """
    h = int(w * 1.4)
    scale = min(w / art.width, h / art.height)
    face = art.resize((max(1, round(art.width * scale)), max(1, round(art.height * scale))), Image.LANCZOS)
    box = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    box.paste(face, ((w - face.width) // 2, (h - face.height) // 2), face)
    safe_zone.mark(box, "art", "card")
    return box


def _card(k: _Kit, card: Any, w: int, *, highlight: bool = False) -> Image.Image:
    """One face-up card from the downloaded deck; `highlight` rings it in the accent."""
    face = _fit_card(_card_art(f"{card.label}{card.suit}"), w)
    if not highlight:
        return face
    pad = 10
    img = Image.new("RGBA", (face.width + 2 * pad, face.height + 2 * pad), (0, 0, 0, 0))
    ImageDraw.Draw(img).rounded_rectangle([0, 0, img.width - 1, img.height - 1], radius=int(w * 0.12) + pad,
                                          fill=k.p["accent"])
    img.paste(face, (pad, pad), face)
    return img


def _card_back(k: _Kit, w: int) -> Image.Image:
    """A face-down card: the downloaded deck's back."""
    return _fit_card(_card_art("back"), w)


def _tile(k: _Kit, letter: str | None, size: int) -> Image.Image:
    """
    One letter tile (Word Match's motif). Uppercase, heavy, centred on the glyph.

    `None` is a face-down tile: the opponent's hand, which nobody can read.
    No point value in the corner -- a drawn number would be an invented game
    value, and the playbook bans corner-numbered tiles (Scrabble trade dress).
    """
    if k.game:
        return _game_tile(k, letter, size)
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
            safe_zone.mark(img, "art", f"tile {ch}", (x, y, x + size, y + size))
        x += size + gap
    return y + size


def _felt(img: Image.Image, box: tuple[int, int, int, int], k: _Kit | None = None) -> None:
    """The table the game itself is played on (green felt for GRS)."""
    if k is not None and k.game and k.motif == "tiles":
        _gingham(img, box)
        return
    if k is not None and k.game:
        # Gin Rummy Super's own table: green felt in a gold rim, on a shadow.
        _shadow(img, tuple(int(v) for v in box), 48, offset=10, blur=14, alpha=110)
    d = ImageDraw.Draw(img)
    fill = k.p["table"] if k else (23, 105, 52)
    edge = k.p["table_edge"] if k else (201, 140, 40)
    d.rounded_rectangle(box, radius=48, fill=fill, outline=edge, width=8)


def _shrink_layer(layer: Image.Image, top: int, end: int, bottom: int) -> tuple[Image.Image, int]:
    """
    Scale the band [top, end] of a transparent layer down, about the centre
    line, until it ends at `bottom`. Returns the new layer and its new end.

    The last resort that keeps a long bank entry inside the feed safe zone
    (2026-12-01): the zone is 190px shorter than the canvas the templates were
    laid out on, and a few entries no longer fit at full size. Their recorded
    boxes are scaled with them, so the check still measures what is drawn.
    """
    if end <= bottom or end <= top:
        return layer, end
    f = (bottom - top) / (end - top)
    band = layer.crop((0, top, W, end))
    nw, nh = max(1, int(W * f)), max(1, int(band.height * f))
    small = band.resize((nw, nh), Image.LANCZOS)
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    x0 = (W - nw) // 2
    out.paste(small, (x0, top), small)
    rec = safe_zone.active()
    if rec is not None:
        for el in rec.elements(layer):
            l, t, r, b = el.box
            if b <= top or t >= end:
                continue
            rec.add(out, safe_zone.Element(el.kind, el.name, (x0 + l * f, top + (t - top) * f,
                                                               x0 + r * f, top + (b - top) * f)))
    return out, top + nh


def _centred(img: Image.Image, k: _Kit, content, top: int, bottom: int) -> int:
    """
    Draw `content(layer, y) -> end_y` and centre it vertically between top and bottom.

    GRS (`cards`) keeps its original top-anchored layout byte for byte; every
    other motif is centred, because a short rule or slide top-anchored leaves
    half the canvas empty (measured on the first Word Match samples).
    """
    if k.motif == "cards" and not k.game:
        return content(img, top)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    end = content(layer, top)
    layer, end = _shrink_layer(layer, top, end, bottom - (44 if k.game else 0))
    if k.game:
        # The game's dialog behind the text, as the tutorial draws it: small
        # white type over pale sky and grass is not readable on a phone.
        pad = 44
        end = end + pad
        off = max(0, (bottom - top - (end - top)) // 2)
        _panel(img, k, (MARGIN - 16, top + off - pad + 20, W - MARGIN + 16, end + off), "panel", radius=44)
        img.paste(layer, (0, off + 20), layer)
        return end + off
    off = max(0, (bottom - top - (end - top)) // 2)
    img.paste(layer, (0, off), layer)
    return end + off


def _on_panel(img: Image.Image, k: _Kit, content, top: int) -> int:
    """Top-anchored content on the game's dialog panel. Returns the panel's bottom."""
    pad = 40
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    end = content(layer, top + pad)
    _panel(img, k, (MARGIN - 16, top, W - MARGIN + 16, end + pad), "panel", radius=44)
    img.paste(layer, (0, 0), layer)
    return end + pad


def _save(img: Image.Image, out: pathlib.Path) -> pathlib.Path:
    """Write the render -- after measuring it against the feed safe zone."""
    try:
        safe_zone.check(img, out.name)
    finally:
        safe_zone.stop()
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
    y = _text_block(d, lines, font, y=TOP + 10, fill=k.p["text"])

    table = (MARGIN - 20, y + 30, W - MARGIN + 20, k.bottom - 180)
    _felt(img, table, k)
    sub = k.font("body", 34)
    label = "You just drew:"
    d.text((table[0] + 48, table[1] + 34), label, font=sub, fill=(235, 240, 230))
    # The cards size to the table (150px at most): the drawn card's row plus
    # two rows of five is 126 + 4.2 x the card width. A fixed 150 ran the
    # second row into the footer once the feed safe zone shortened the canvas.
    cw = max(80, min(150, int((table[3] - table[1] - 126) / 4.2)))
    drawn = _card(k, puzzle.drawn, cw, highlight=True)
    img.paste(drawn, (table[0] + 48 + int(d.textlength(label, font=sub)) + 28, table[1] + 22), drawn)

    held = sorted(puzzle.hand, key=lambda c: ("SHDC".index(c.suit), c.rank))
    rows = (held[:5], held[5:])
    top = table[1] + 22 + int(cw * 1.4) + 20 + 40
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
    canvas = _ground(k)
    # Drawn on a transparent layer, then shrunk if a long rule overruns the
    # footer (`_shrink_layer`), then laid on the ground.
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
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

    if k.game and example:
        y = _on_panel(img, k, content, TOP + 6)
    elif example or k.motif == "cards":
        y = content(img, TOP + 6)
    else:
        y = _centred(img, k, content, TOP + 6, k.bottom - 170)

    if example.get("tiles"):
        # Word Match: the example IS the letters -- words drawn as tiles.
        words = [w.upper() for w in example["tiles"]]
        size = min(150, int((W - 2 * MARGIN - 80) / (max(len(w) for w in words) * 1.14)))
        ef, el = _fit(d, example.get("text", ""), k, "body", 40, W - 2 * MARGIN - 80, 3)
        text_h = _block_height(el, ef, 1.25) if example.get("text") else 0
        box_h = 40 + text_h + len(words) * (size + 24) + 30
        free = (k.bottom - 170) - (y + 34)
        top = y + 34 + max(0, (free - box_h) // 2)
        _panel(img, k, (MARGIN, top, W - MARGIN, top + box_h), "panel_alt", radius=36)
        ey = top + 40
        if example.get("text"):
            ey = _text_block(d, el, ef, y=ey, fill=k.p["panel_alt_text"], gap=1.25)
        for w in words:
            ey = _tile_row(img, k, w, size=size, y=ey) + 24
        y = top + box_h
    elif example:
        inner_w = W - 2 * MARGIN - 80
        ef, el = _fit(d, example["text"], k, "body", 40, inner_w, 4)
        big = k.font("head", 128)
        line_h = int(sum(ef.getmetrics()) * 1.25)
        box_h = 40 + len(el) * line_h + 20 + 150 + 30
        free = (k.bottom - 170) - (y + 34)
        top = y + 34 + max(0, (free - box_h) // 2)
        _panel(img, k, (MARGIN, top, W - MARGIN, top + box_h), "panel_alt", radius=36)
        ey = _text_block(d, el, ef, y=top + 40, fill=k.p["panel_alt_text"], gap=1.25)
        result = str(example["result"])
        d.text(((W - d.textlength(result, font=big)) / 2, ey + 14), result, font=big, fill=k.p["panel_alt_accent"])
        y = top + box_h
    img, _ = _shrink_layer(img, TOP - 30, y, footer_top(k) - 24)
    canvas.paste(img, (0, 0), img)
    _footer(canvas, k, cta=rule.get("cta"))
    return _save(canvas, out)


def _split(img: Image.Image, k: _Kit, top: int, left: str, right: str, tags: Sequence[str]) -> None:
    d = ImageDraw.Draw(img)
    gap = 24
    half = (W - 2 * MARGIN - gap) // 2
    bottom = min(k.bottom - 170, top + 640)
    sides = ((left, tags[0], "panel"), (right, tags[1], "panel_alt"))
    for i, (word, tag, role) in enumerate(sides):
        x0 = MARGIN + i * (half + gap)
        if k.game:
            _panel(img, k, (x0, top, x0 + half, bottom), role, radius=40)
            if k.motif == "cards":
                # A large faded suit behind each option: ♠ on one side, ♥ on the
                # other -- the panels stop being two empty boxes.
                glyph = "♠" if i == 0 else "♥"
                sf = k.font("suit", int(half * 0.62))
                wm = Image.new("RGBA", (half, bottom - top), (0, 0, 0, 0))
                wd = ImageDraw.Draw(wm)
                bb = wd.textbbox((0, 0), glyph, font=sf)
                wd.text(((half - (bb[2] - bb[0])) / 2 - bb[0], (bottom - top) * 0.10 - bb[1]), glyph, font=sf,
                        fill=(255, 255, 255, 40))
                img.paste(wm, (x0, top), wm)
        else:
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
    y = _text_block(d, lines, font, y=TOP + 10, fill=k.p["text"])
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
    rim = {"stroke_width": 7, "stroke_fill": k.p["ground"]} if k.game else {}
    d.text(((W - d.textlength(title, font=kicker)) / 2, TOP), title, font=kicker, fill=k.p["accent"], **rim)
    sub_font, sub_lines = _fit(d, q.get("context", "At the card table:"), k, "body", 42, W - 2 * MARGIN, 2)
    y = _text_block(d, sub_lines, sub_font, y=TOP + 130, fill=k.p["text"])
    _split(img, k, y + 30, q["this"], q["that"], ("", ""))
    _footer(img, k, cta=q.get("cta", "Which is you?"))
    return _save(img, out)


def render_nemesis(kit: Any, n: dict[str, Any], out: pathlib.Path) -> pathlib.Path:
    """Archetype 6: two hands facing off across the table. Name the relationship."""
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    font, lines = _fit(d, n["hook"], k, "head", 90, W - 2 * MARGIN, 3)
    y = _text_block(d, lines, font, y=TOP + 10, fill=k.p["text"])
    table = (MARGIN - 20, y + 30, W - MARGIN + 20, k.bottom - 180)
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
                  *, page: int | None = None, pages: int | None = None, top_room: int = 0) -> pathlib.Path:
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
    y = _text_block(d, lines, font, y=TOP + 10 + max(top_room, PAGE_ROOM if page else 0), fill=k.p["text"])
    framed_w = SAFE[2] - SAFE[0]
    sub_room = 0
    if m.get("sub"):
        sf, sl = _fit(d, m["sub"], k, "body", 42, W - 2 * MARGIN, 3)
        sub_room = _block_height(sl, sf, 1.25) + 40
    max_h = (k.bottom - 170) - (y + 40) - sub_room
    pic = _contain(shot, framed_w, max_h)
    py = max(y + 40, (H - pic.height) // 2)
    if py + pic.height + sub_room > k.bottom - 170:
        py = y + 40
    px = (W - pic.width) // 2
    d.rounded_rectangle([px - 8, py - 8, px + pic.width + 8, py + pic.height + 8], radius=24, fill=k.p["accent"])
    base.paste(pic, (px, py))
    safe_zone.mark(base, "art", "screenshot", (px, py, px + pic.width, py + pic.height))
    if m.get("sub"):
        _text_block(d, sl, sf, y=py + pic.height + 40, fill=k.p["text"], gap=1.25)
    cta_drawn = _footer(base, k, cta=m.get("cta"))
    _page(base, k, page, pages, cue=not cta_drawn)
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


def _page(img: Image.Image, k: _Kit, page: int | None, pages: int | None, *, cue: bool = True) -> None:
    """
    Carousel page marker top-right, and a swipe cue on every slide but the last.

    `cue=False` when `_footer` drew a CTA: the cue sits in the pill's corner in
    the pill's own accent colour, and drawn over it cut "Swipe for it" into the
    garbled_text that failed items 447 and 451 (2026-10-14). The CTA wins; the
    page marker and the platform's own dots still say it is a carousel.
    """
    if not page or not pages:
        return
    d = ImageDraw.Draw(img)
    f = k.font("body", 30)
    label = f"{page}/{pages}"
    tw = d.textlength(label, font=f)
    d.rounded_rectangle([W - MARGIN - tw - 36, TOP, W - MARGIN, TOP + 50], radius=25, fill=k.p["panel_alt"])
    d.text((W - MARGIN - tw - 18, TOP + 8), label, font=f, fill=k.p["panel_alt_text"])
    if page < pages and cue:
        # The arrow is DRAWN: Lilita One has no arrow glyph and renders nothing.
        cue = "Swipe"
        cf = k.font("head", 40)
        cw = d.textlength(cue, font=cf)
        ax = W - MARGIN - 34
        ay = k.bottom - 60
        d.text((ax - 14 - cw, k.bottom - 82), cue, font=cf, fill=k.p["accent"])
        d.polygon([(ax, ay - 16), (ax + 30, ay), (ax, ay + 16)], fill=k.p["accent"])


def render_room_ladder(kit: Any, ladder: dict[str, Any], out: pathlib.Path,
                       *, page: int | None = None, pages: int | None = None) -> pathlib.Path:
    """Archetype 4: the fifteen rooms as a ladder, Amateur at the bottom."""
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    font, lines = _fit(d, ladder["hook"], k, "head", 76, W - 2 * MARGIN, 2)
    y = _text_block(d, lines, font, y=TOP + 6, fill=k.p["text"])
    top, bottom = y + 24, k.bottom - 150
    rungs = tuple(ladder.get("rungs") or ROOMS)
    if k.game and not ladder.get("rungs"):
        # Fifteen rungs are unreadable on a phone (2026-10-07 review): show the
        # highlighted room with two either side, the way a level map scrolls.
        hl = next((r for r in rungs if r in set(ladder.get("highlight", ()))), rungs[len(rungs) // 2])
        i = rungs.index(hl)
        lo = max(0, min(i - 2, len(rungs) - 5))
        rungs = rungs[lo:lo + 5]
    n = len(rungs)
    step = (bottom - top) / n
    pill_h = min(int(step * 0.78), 132 if k.game else 10_000)
    highlight = set(ladder.get("highlight", ()))
    rf = k.font("head", int(pill_h * 0.62))
    for i, room in enumerate(reversed(rungs)):  # the top rung first
        py = int(top + i * step)
        width = (600 + int(i * 50)) if k.game else (380 + int(i * 22))   # wider toward the bottom
        x0 = (W - width) // 2
        hot = room in highlight
        if k.game:
            _panel(img, k, (x0, py, x0 + width, py + pill_h), "panel_alt" if hot else "panel",
                   radius=pill_h // 2, rim=6)
        else:
            d.rounded_rectangle([x0, py, x0 + width, py + pill_h], radius=pill_h // 2,
                                fill=k.p["accent"] if hot else k.p["panel"])
        tw = d.textlength(room, font=rf)
        d.text(((W - tw) / 2, py + pill_h * 0.12), room, font=rf,
               fill=k.p["on_accent"] if hot else k.p["panel_text"])
    cta_drawn = _footer(img, k, cta=ladder.get("cta", "Where are you?"))
    _page(img, k, page, pages, cue=not cta_drawn)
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
            img.paste(tile, (x, k.bottom - 400 + int(abs(i - (n - 1) / 2)) * 22), tile)
    else:
        from generation.gin_rules import parse

        # A loose fan of real cards low in the frame, behind nothing.
        for i, card in enumerate(parse(t.get("fan", "KH QH JH 10H 9H"))):
            face = _card(k, card, 170).rotate(24 - i * 12, expand=True, resample=Image.BICUBIC)
            img.paste(face, (W // 2 - 400 + i * 130, k.bottom - 430 + abs(i - 2) * 26), face)
    font, lines = _fit(d, t["hook"], k, "head", 96, W - 2 * MARGIN, 4)
    y = _text_block(d, lines, font, y=TOP + 20, fill=k.p["text"])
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
            if k.game:
                _panel(img, k, (int(x), cy, int(x + w_), cy + 64), "panel_alt", radius=32, rim=4)
            else:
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
    render_moment(kit, frame, {"headline": g["headline"], "sub": g.get("sub", "")}, out, top_room=PAGE_ROOM)
    k = _Kit(kit)
    img = Image.open(out).convert("RGB")
    d = ImageDraw.Draw(img)
    kf = k.font("body", 30)
    kicker = f"MINI-GAME · {g['name'].upper()}"
    tw = d.textlength(kicker, font=kf)
    d.rounded_rectangle([MARGIN, TOP, MARGIN + tw + 48, TOP + 48], radius=24, fill=k.p["accent"])
    d.text((MARGIN + 24, TOP + 6), kicker, font=kf, fill=k.p["on_accent"])
    _page(img, k, page, pages)
    safe_zone.check(img, out.name)
    safe_zone.stop()
    img.save(out, quality=95)
    return out


def render_puzzle_answer(kit: Any, puzzle: Any, out: pathlib.Path,
                         *, page: int | None = None, pages: int | None = None) -> pathlib.Path:
    """Carousel slide 2: the answer, the hand regrouped into its melds."""
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    font, lines = _fit(d, f"Throw the {puzzle.answer.spoken()}.", k, "head", 84, W - 2 * MARGIN, 2)
    y = _text_block(d, lines, font, y=TOP + 40, fill=k.p["accent"])
    eleven = [*puzzle.hand, puzzle.drawn]
    kept = [c for c in eleven if c != puzzle.answer]
    melded = [sorted(m, key=lambda c: (c.suit, c.rank)) for m in puzzle.melds_after]
    loose = sorted((c for c in kept if not any(c in m for m in puzzle.melds_after)), key=lambda c: c.rank)
    groups = melded + ([loose] if loose else [])
    # The groups shrink to fit above the result line and the footer: at a fixed
    # 112px, four groups ran the result line into the logo (safe-zone test).
    room = (footer_top(k) - 140) - (y + (60 if k.game else 30))
    cw = max(70, min(112, int((room / len(groups) - 22) / 1.4)))
    gy = y + 30
    lf = k.font("body", 32)
    if k.game:
        # The worked answer on the game's felt table: labels and cards on the
        # bright burst were unreadable (2026-10-07 review).
        gy += 30
        table_h = len(groups) * (int(cw * 1.4) + 22) + 150
        _felt(img, (MARGIN - 30, gy - 30, W - MARGIN + 30, gy - 30 + table_h), k)
        d = ImageDraw.Draw(img)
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
    cta_drawn = _footer(img, k)
    _page(img, k, page, pages, cue=not cta_drawn)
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
        if s.get("cards") and k.motif == "cards":
            y = _card_fan(layer, k, s["cards"], cx=W // 2, top=y + 40, w=150) + 10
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

    y = _centred(img, k, content, TOP + 90, k.bottom - (330 if s.get("note") else 170))
    if s.get("note"):
        # A standing disclaimer, verbatim, in a panel so it cannot read as fine print.
        nf, nl = _fit(d, s["note"], k, "body", 34, W - 2 * MARGIN - 80, 3)
        nh = _block_height(nl, nf, 1.3)
        top = max(y + 40, k.bottom - 190 - nh - 60)
        _panel(img, k, (MARGIN, top, W - MARGIN, top + nh + 50), "panel", radius=28)
        _text_block(d, nl, nf, y=top + 25, fill=k.p["panel_text"], gap=1.3)
    cta_drawn = _footer(img, k, cta=s.get("cta"))
    _page(img, k, page, pages, cue=not cta_drawn)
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
    safe_zone.mark(img, "art", "icon", (cx - size // 2, cy - size // 2, cx + size // 2, cy + size // 2))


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

    _compose(img, k, content, TOP + 40 + (PAGE_ROOM if page else 0), k.bottom - 180)
    cta_drawn = _footer(img, k, cta=s.get("cta"))
    _page(img, k, page, pages, cue=not cta_drawn)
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

    _compose(img, k, content, TOP + 40 + (PAGE_ROOM if page else 0), k.bottom - 180)
    cta_drawn = _footer(img, k, cta=s.get("cta"))
    _page(img, k, page, pages, cue=not cta_drawn)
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

    bottom = k.bottom - 180 - (note_h + 30 if note_h else 0)
    _compose(img, k, content, TOP + 40 + (PAGE_ROOM if page else 0), bottom)
    if s.get("note"):
        # A standing disclaimer, verbatim, in a panel so it cannot read as fine print.
        d = ImageDraw.Draw(img)
        top = k.bottom - 180 - note_h
        d.rounded_rectangle([MARGIN, top, W - MARGIN, top + note_h], radius=28, fill=k.p["panel"])
        _text_block(d, nl, nf2, y=top + 25, fill=k.p["panel_text"], gap=1.3)
    cta_drawn = _footer(img, k, cta=s.get("cta"))
    _page(img, k, page, pages, cue=not cta_drawn)
    return _save(img, out)


def as_story(kit: Any, still: pathlib.Path, out: pathlib.Path) -> pathlib.Path:
    """Any 4:5 template on a 9:16 Story ground, inside the Stories safe zones."""
    k = _Kit(kit)
    sw, sh = 1080, 1920
    if k.game and k.look.ground_art:
        # Full width, its top and bottom feathered into the same meadow, so the
        # Story reads as one scene rather than a card pasted on a background.
        ground = _game_ground(k, sw, sh, 0)
        card = Image.open(still).convert("RGB").resize((sw, int(sw * 1350 / 1080)), Image.LANCZOS)
        y0 = 250 + (sh - 340 - 250 - card.height) // 2
        # Short at the top: the headline starts ~70px into the card.
        mask = Image.new("L", (1, card.height), 255)
        for y in range(50):
            mask.putpixel((0, y), int(255 * y / 50))
        for y in range(140):
            mask.putpixel((0, card.height - 1 - y), int(255 * y / 140))
        ground.paste(card, (0, y0), mask.resize(card.size))
        out.parent.mkdir(parents=True, exist_ok=True)
        ground.save(out, quality=95)
        return out
    else:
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


# --------------------------------------------------------------------------- 2026-10-07, the game look
#
# Operator, on Word Match: "make the design based on word match so it will be
# similar to the app in design language, card designs, backgrounds ... all your
# templates if not directly based on game graphics should be in the design
# language of the game". Sampled from the game's own screens: the meadow scene
# (REAL art, cropped -- `Look.ground_art`), the blue pill panel with its gold
# rim, the round button, the gingham table, and the letter cards -- white,
# rounded, an orange-gradient letter with a dark rim. Only `Look.style ==
# "game"` reaches anything below; every other asset renders as before.

_LETTER_TOP = (255, 196, 26)
_LETTER_BOTTOM = (242, 74, 10)
_LETTER_RIM = (122, 29, 0)
_CARD_EDGE = (206, 208, 220)
_FACE_DOWN = (229, 50, 59)
_GINGHAM_CLOTH = (255, 244, 232)
_GINGHAM_CHECK = (229, 100, 106)
_WOOD = (168, 101, 43)
_WOOD_DARK = (120, 68, 26)
_BUTTON_TOP = (255, 228, 92)
_BUTTON_RIM = (200, 138, 0)


def _vgrad(size: tuple[int, int], top: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    w, h = size
    col = Image.new("RGB", (1, max(1, h)))
    for y in range(max(1, h)):
        f = y / max(1, h - 1)
        col.putpixel((0, y), tuple(int(a + (b - a) * f) for a, b in zip(top, bottom)))
    return col.resize((max(1, w), max(1, h)))


def _mix(a: tuple[int, int, int], b: tuple[int, int, int], f: float) -> tuple[int, int, int]:
    return tuple(int(x + (y - x) * f) for x, y in zip(a, b))  # type: ignore[return-value]


def _rounded_mask(size: tuple[int, int], radius: int) -> Image.Image:
    m = Image.new("L", size, 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, size[0] - 1, size[1] - 1], radius=radius, fill=255)
    return m


def _shadow(img: Image.Image, box: tuple[int, int, int, int], radius: int, *, offset: int = 10,
            blur: int = 14, alpha: int = 90) -> None:
    x0, y0, x1, y1 = (int(v) for v in box)
    pad = blur * 3
    sh = Image.new("RGBA", (x1 - x0 + 2 * pad, y1 - y0 + 2 * pad), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle([pad, pad, pad + x1 - x0, pad + y1 - y0], radius=radius,
                                         fill=(0, 20, 50, alpha))
    sh = sh.filter(ImageFilter.GaussianBlur(blur))
    img.paste(sh, (x0 - pad, y0 - pad + offset), sh)


def _game_ground(k: _Kit, w: int, h: int, which: int) -> Image.Image:
    """The game's own meadow art, cover-fitted, with a blue scrim where the title sits."""
    arts = k.look.ground_art
    art = Image.open(arts[(which + k.look.ground_index) % len(arts)]).convert("RGB")
    scale = max(w / art.width, h / art.height)
    art = art.resize((int(art.width * scale + 0.5), int(art.height * scale + 0.5)), Image.LANCZOS)
    left, top = (art.width - w) // 2, (art.height - h) // 2
    art = art.crop((left, top, left + w, top + h)).filter(ImageFilter.GaussianBlur(1.2))
    over = Image.new("RGB", (w, h), k.p["ground"])
    # A bright art (the light-burst loading screen, mean ~198 vs the meadows'
    # ~163) keeps its light: a blue haze over sunshine reads as grey, so the
    # scrim there is light and the type carries the game's dark title rim.
    bright = ImageStat.Stat(art.convert("L")).mean[0] > 180
    top_a, bottom_a = (95, 70) if bright else (175, 120)
    mask = Image.new("L", (1, h))
    for y in range(h):
        f = y / h
        a = top_a * max(0.0, 1 - f / 0.42) + bottom_a * max(0.0, (f - 0.72) / 0.28)
        mask.putpixel((0, y), int(min(255, a)))
    art.paste(over, (0, 0), mask.resize((w, h)))
    return art


def _game_tile(k: _Kit, letter: str | None, size: int) -> Image.Image:
    """A Word Match letter card: white, rounded, the orange-gradient letter with a dark rim."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    cw, ch = int(size * 0.80), size - 6
    x0 = (size - cw) // 2
    r = int(cw * 0.14)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([x0, 5, x0 + cw, ch + 5], radius=r, fill=_CARD_EDGE)  # the card's edge
    if letter is None:
        # The game's deck back: red, a white keyline, soft rings in a lighter red.
        d.rounded_rectangle([x0, 0, x0 + cw, ch], radius=r, fill=_FACE_DOWN)
        light = _mix(_FACE_DOWN, (255, 255, 255), 0.22)
        step = max(10, cw // 3)
        for yy in range(-step // 2, ch, step):
            for xx in range(x0 - step // 2, x0 + cw, step):
                d.ellipse([xx + 3, yy + 3, xx + step - 3, yy + step - 3], outline=light, width=max(2, size // 40))
        mask = _rounded_mask((cw + 1, ch + 1), r)
        card = img.crop((x0, 0, x0 + cw + 1, ch + 1))
        edge = Image.new("RGBA", card.size, (0, 0, 0, 0))
        edge.paste(card, (0, 0), mask)
        img.paste((0, 0, 0, 0), (x0, 0, x0 + cw + 1, ch + 1))
        ImageDraw.Draw(img).rounded_rectangle([x0, 5, x0 + cw, ch + 5], radius=r, fill=_CARD_EDGE)
        img.paste(edge, (x0, 0), edge)
        inset = max(5, size // 18)
        ImageDraw.Draw(img).rounded_rectangle([x0 + inset, inset, x0 + cw - inset, ch - inset],
                                              radius=max(2, r - inset), outline=(255, 255, 255),
                                              width=max(2, size // 36))
        return img
    d.rounded_rectangle([x0, 0, x0 + cw, ch], radius=r, fill=(255, 255, 255))
    f = k.font("head", int(size * 0.66))
    rim = max(2, int(size * 0.045))
    bb = d.textbbox((0, 0), letter, font=f, stroke_width=rim)
    tx = x0 + (cw - (bb[2] - bb[0])) / 2 - bb[0]
    ty = (ch - (bb[3] - bb[1])) / 2 - bb[1] + size * 0.02
    d.text((tx, ty), letter, font=f, fill=_LETTER_RIM, stroke_width=rim, stroke_fill=_LETTER_RIM)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).text((tx, ty), letter, font=f, fill=255)
    gb = mask.getbbox() or (0, 0, size, size)
    grad = Image.new("RGB", (size, size), _LETTER_BOTTOM)
    grad.paste(_LETTER_TOP, (0, 0, size, gb[1]))
    grad.paste(_vgrad((size, gb[3] - gb[1]), _LETTER_TOP, _LETTER_BOTTOM), (0, gb[1]))
    img.paste(grad, (0, 0), mask)
    return img


def _panel(img: Image.Image, k: _Kit, box: tuple[int, int, int, int], role: str = "panel", *,
           radius: int = 36, rim: int = 7) -> None:
    """The game's dialog: a rim around a top-lit fill, on a soft shadow. Flat elsewhere."""
    x0, y0, x1, y1 = (int(v) for v in box)
    if not k.game:
        ImageDraw.Draw(img).rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=k.p[role])
        return
    _shadow(img, (x0, y0, x1, y1), radius, offset=8, blur=10, alpha=80)
    w, h = x1 - x0, y1 - y0
    # Blue panels wear the gold rim; gold panels wear the deep-blue one.
    rim_col = k.p.get("panel_rim") or (k.p["panel_alt"] if role == "panel" else k.p["panel"])
    img.paste(Image.new("RGB", (w, h), rim_col), (x0, y0), _rounded_mask((w, h), radius))
    iw, ih = w - 2 * rim, h - 2 * rim
    if iw <= 0 or ih <= 0:
        return
    base = k.p[role]
    top_col = _mix(base, k.p["glow"], 0.55) if role == "panel" else _mix(base, (255, 255, 255), 0.30)
    img.paste(_vgrad((iw, ih), top_col, base), (x0 + rim, y0 + rim), _rounded_mask((iw, ih), max(4, radius - rim)))
    gloss = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
    ImageDraw.Draw(gloss).rounded_rectangle([0, 0, iw - 1, int(ih * 0.42)], radius=max(4, radius - rim),
                                            fill=(255, 255, 255, 26))
    img.paste(gloss, (x0 + rim, y0 + rim), gloss)


def _gingham(img: Image.Image, box: tuple[int, int, int, int]) -> None:
    """The game's picnic table: a gingham cloth inside a wooden rim."""
    x0, y0, x1, y1 = (int(v) for v in box)
    w, h = x1 - x0, y1 - y0
    _shadow(img, (x0, y0, x1, y1), 44, offset=10, blur=14, alpha=90)
    img.paste(_vgrad((w, h), _WOOD, _WOOD_DARK), (x0, y0), _rounded_mask((w, h), 44))
    inset = 14
    cw, chh = w - 2 * inset, h - 2 * inset
    cloth = Image.new("RGBA", (cw, chh), _GINGHAM_CLOTH + (255,))
    step, band = 92, 46
    for vertical in (True, False):
        stripes = Image.new("RGBA", (cw, chh), (0, 0, 0, 0))
        sd = ImageDraw.Draw(stripes)
        for v in range(-band, cw if vertical else chh, step):
            sd.rectangle([v, 0, v + band, chh] if vertical else [0, v, cw, v + band], fill=_GINGHAM_CHECK + (70,))
        cloth.alpha_composite(stripes)
    img.paste(cloth.convert("RGB"), (x0 + inset, y0 + inset), _rounded_mask((cw, chh), 32))


def _game_button(img: Image.Image, k: _Kit, label: str, *, right: int, top: int, clear: int = MARGIN + 176) -> None:
    """The game's round yellow button, its label in the deep blue."""
    d = ImageDraw.Draw(img)
    x1 = right
    # Never over the logo: the label shrinks until the button clears it.
    size = 40
    while True:
        font = k.font("head", size)
        tw = d.textlength(label, font=font)
        if x1 - tw - 80 >= clear + 24 or size <= 26:
            break
        size -= 2
    x0 = int(x1 - tw - 80)
    h = 84
    _shadow(img, (x0, top, x1, top + h), h // 2, offset=6, blur=8, alpha=90)
    rim = _BUTTON_RIM if k.motif == "tiles" else _mix(k.p["cta"], (0, 0, 0), 0.35)
    top_col = _BUTTON_TOP if k.motif == "tiles" else _mix(k.p["cta"], (255, 255, 255), 0.30)
    img.paste(Image.new("RGB", (x1 - x0, h), rim), (x0, top), _rounded_mask((x1 - x0, h), h // 2))
    body = _vgrad((x1 - x0 - 8, h - 10), top_col, k.p["cta"])
    img.paste(body, (x0 + 4, top + 3), _rounded_mask(body.size, (h - 10) // 2))
    safe_zone.mark(img, "cta", label, (x0, top, x1, top + h))
    bb = d.textbbox((0, 0), label, font=font)
    d.text((x0 + 40, top + 3 + (h - 10) / 2 - (bb[1] + bb[3]) / 2), label, font=font, fill=k.p["cta_text"])


def _fan(img: Image.Image, k: _Kit, letters: str, *, size: int, cx: int, top: int, spread: float = 0.84,
         tilt: float = 4.0, arc: float = 5.0) -> tuple[int, int]:
    """Letter cards fanned like the hand in the game. Returns the (top, bottom) it covered."""
    n = len(letters)
    step = size * spread
    lo, hi = top + 10_000, 0
    for i, ch in enumerate(letters):
        off = i - (n - 1) / 2
        tile = _tile(k, ch.upper(), size).rotate(-off * tilt, expand=True, resample=Image.BICUBIC)
        x = int(cx + off * step - tile.width / 2)
        y = int(top + off * off * arc)
        img.paste(tile, (x, y), tile)
        safe_zone.mark(img, "art", f"letter {ch}", (x, y, x + tile.width, y + tile.height))
        lo, hi = min(lo, y), max(hi, y + tile.height)
    return lo, hi


def _slot_size(n: int, max_w: int) -> int:
    return min(92, int((max_w - 80) / (n * 1.18)))


def _slots(img: Image.Image, k: _Kit, n: int, *, cx: int, top: int, max_w: int) -> int:
    """The empty answer slots, one per letter, on the game's blue pill."""
    s = _slot_size(n, max_w)
    gap = int(s * 0.18)
    span = n * s + (n - 1) * gap
    box = (cx - span // 2 - 34, top, cx + span // 2 + 34, top + s + 52)
    _panel(img, k, box, "panel", radius=(s + 52) // 2, rim=6)
    d = ImageDraw.Draw(img)
    x = cx - span // 2
    for _ in range(n):
        d.rounded_rectangle([x, top + 26, x + s, top + 26 + s], radius=int(s * 0.18), fill=(255, 255, 255),
                            outline=_BUTTON_RIM, width=3)
        x += s + gap
    return box[3]


def render_word_puzzle(kit: Any, out: pathlib.Path, *, letters: str, headline: str, cta: str | None = None,
                       slots: int | None = None, story: bool = False
                       ) -> tuple[pathlib.Path, tuple[int, int, int, int]]:
    """
    The Word Match puzzle in the game's look: the letters as the game's cards,
    fanned on its picnic table, the empty answer slots on its blue pill.

    Returns the path and the region the duplicate gate hashes: the headline down
    to the table's edge, because the letters AND the question are what change
    from one puzzle to the next (two templates can share a letter set). A Story
    is the feed card on the game's 9:16 ground (`as_story`).
    """
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    font, lines = _fit(d, headline, k, "head", 92, W - 2 * MARGIN, 3)
    y = _text_block(d, lines, font, y=TOP + 6, fill=k.p["text"])
    n = len(letters)
    size = min(170, int((W - 2 * MARGIN - 40) / (n * 0.84 + 0.3)))
    tiles_h = size + int(((n - 1) / 2) ** 2 * 5) + 30
    slots_h = (_slot_size(slots, W - 2 * MARGIN) + 52 + 40) if slots else 0
    table_h = 70 + tiles_h + slots_h + 50
    free_top, free_bottom = y + 30, k.bottom - 150
    top = free_top + max(0, (free_bottom - free_top - table_h) // 2)
    table = (MARGIN - 20, top, W - MARGIN + 20, top + table_h)
    _felt(img, table, k)
    _, fan_bottom = _fan(img, k, letters, size=size, cx=W // 2, top=top + 60)
    if slots:
        _slots(img, k, slots, cx=W // 2, top=fan_bottom + 30, max_w=W - 2 * MARGIN)
    _footer(img, k, cta=cta)
    band = (0, TOP, W, table[3])
    if story:
        tmp = out.with_name(out.stem + "-feed" + out.suffix)
        _save(img, tmp)
        return as_story(kit, tmp, out), band
    return _save(img, out), band


# --------------------------------------------------------------------------- 2026-10-07, round 4
#
# Operator: "come up with innovative creative ideas for engaging, viral, funny
# and effective templates". Formats people share because they recognise
# themselves -- the list meme, the hot take, finish-the-sentence, expectation
# versus reality, "which player are you" -- each ending on a real question
# answered in her own words (never tag / vote / comment-a-token: Meta demotes
# engagement bait). Every card is a real card from the downloaded deck.


def _flag(d: ImageDraw.ImageDraw, x: int, y: int, s: int, colour: tuple[int, int, int]) -> None:
    """A small red flag: pole and pennant (the list meme's bullet)."""
    d.rectangle([x, y, x + max(3, s // 9), y + s], fill=(240, 240, 240))
    d.polygon([(x + s // 9, y), (x + s, y + s * 0.22), (x + s // 9, y + s * 0.48)], fill=colour)


def _card_fan(img: Image.Image, k: _Kit, hand: str, *, cx: int, top: int, w: int, spread: float = 0.62,
              tilt: float = 6.0) -> int:
    """Real cards fanned from the downloaded deck (cards motif); returns the bottom edge."""
    from generation.gin_rules import parse

    cards = parse(hand)
    n = len(cards)
    bottom = top
    for i, card in enumerate(cards):
        off = i - (n - 1) / 2
        face = _card(k, card, w).rotate(-off * tilt, expand=True, resample=Image.BICUBIC)
        x = int(cx + off * w * spread - face.width / 2)
        y = int(top + abs(off) * w * 0.06)
        img.paste(face, (x, y), face)
        safe_zone.mark(img, "art", f"card {card.label}{card.suit}", (x, y, x + face.width, y + face.height))
        bottom = max(bottom, y + face.height)
    return bottom


def render_list_card(kit: Any, e: dict[str, Any], out: pathlib.Path) -> pathlib.Path:
    """The list meme ("Gin rummy red flags"): a title and 3-5 short lines on a panel."""
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    font, lines = _fit(d, e["title"], k, "head", 96, W - 2 * MARGIN, 2)
    y = _text_block(d, lines, font, y=TOP + 6, fill=k.p["text"])
    items = list(e["items"])
    inner = W - 2 * MARGIN - 150
    # The items shrink (44 down to 32) until the panel clears the footer.
    for fs in range(44, 30, -2):
        item_font = k.font("body", fs)
        wrapped = [_wrap(d, it, item_font, inner) for it in items]
        lh = int(sum(item_font.getmetrics()) * 1.2)
        block = sum(len(w) * lh + 34 for w in wrapped) + 50
        if y + 40 + block <= footer_top(k) - 24:
            break
    top = y + 40 + max(0, ((k.bottom - 170) - (y + 40) - block) // 2)
    _panel(img, k, (MARGIN - 16, top, W - MARGIN + 16, top + block), "panel", radius=44)
    d = ImageDraw.Draw(img)
    iy = top + 40
    for wl in wrapped:
        if e.get("marker", "flag") == "flag":
            _flag(d, MARGIN + 34, iy + 4, 52, (46, 163, 19) if e.get("flag") == "green" else (226, 38, 50))
        for j, line in enumerate(wl):
            d.text((MARGIN + 110, iy + j * lh), line, font=item_font, fill=k.p["panel_text"])
        iy += len(wl) * lh + 34
    _footer(img, k, cta=e.get("cta", "What's yours?"))
    return _save(img, out)


def render_quote(kit: Any, e: dict[str, Any], out: pathlib.Path) -> pathlib.Path:
    """A hot take or a finish-the-sentence: one big line, a kicker, the question."""
    k = _Kit(kit)
    img = _ground(k)

    def content(layer: Image.Image, y: int) -> int:
        d = ImageDraw.Draw(layer)
        kf = k.font("body", 38)
        kicker = e.get("kicker", "")
        if kicker:
            d.text(((W - d.textlength(kicker, font=kf)) / 2, y), kicker, font=kf, fill=k.p["accent"])
            y += 74
        qf = k.font("head", 150)
        d.text(((W - d.textlength("“", font=qf)) / 2, y - 30), "“", font=qf, fill=k.p["accent"])
        y += 90
        font, lines = _fit(d, e["quote"], k, "head", 92, W - 2 * MARGIN - 40, 5)
        y = _text_block(d, lines, font, y=y, fill=k.p["text"], gap=1.15)
        if e.get("sub"):
            sf, sl = _fit(d, e["sub"], k, "body", 42, W - 2 * MARGIN - 60, 3)
            y = _text_block(d, sl, sf, y=y + 30, fill=k.p["text"], gap=1.25)
        return y

    _centred(img, k, content, TOP + 30, k.bottom - 170)
    _footer(img, k, cta=e.get("cta", "Tell us why"))
    return _save(img, out)


def render_expect_reality(kit: Any, e: dict[str, Any], out: pathlib.Path) -> pathlib.Path:
    """Expectation vs reality, two panels, each holding a real hand (or tiles)."""
    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    font, lines = _fit(d, e.get("title", "Expectation vs reality"), k, "head", 84, W - 2 * MARGIN, 2)
    y = _text_block(d, lines, font, y=TOP + 6, fill=k.p["text"])
    avail = (footer_top(k) - 24) - (y + 30)
    ph = (avail - 30) // 2
    for i, (label, hand, note) in enumerate(((e.get("left_label", "EXPECTATION"), e["expect"], e.get("expect_note", "")),
                                             (e.get("right_label", "REALITY"), e["reality"], e.get("reality_note", "")))):
        top = y + 30 + i * (ph + 30)
        role = "panel" if i == 0 else "panel_alt"
        _panel(img, k, (MARGIN - 16, top, W - MARGIN + 16, top + ph), role, radius=40)
        d = ImageDraw.Draw(img)
        lf = k.font("head", 52)
        d.text((MARGIN + 20, top + 22), label, font=lf, fill=k.p[f"{role}_accent"])
        if note:
            nf = k.font("body", 34)
            d.text((W - MARGIN - 20 - d.textlength(note, font=nf), top + 34), note, font=nf, fill=k.p[f"{role}_text"])
        if k.motif == "cards":
            # 1.6, not 1.45: the outer cards are rotated, which makes them taller.
            cw = min(150, int((ph - 110) / 1.6))
            _card_fan(img, k, hand, cx=W // 2, top=top + 96, w=cw)
        else:
            size = min(120, int((W - 2 * MARGIN - 60) / (len(hand) * 1.14)))
            _tile_row(img, k, hand.replace(" ", ""), size=size, y=top + 100 + (ph - 110 - size) // 2)
    _footer(img, k, cta=e.get("cta", "Which one is your night?"))
    return _save(img, out)


# --------------------------------------------------------------------------- 2026-10-13, Blitzmate
#
# Chess posts drawn from the GAME'S OWN ART: the board is the app's flat squares
# in its own colours (src/theme/colors.ts), the pieces are the exact in-game
# Cburnett PNGs (config/assets/brand/blitzmate/game/, CC BY-SA 3.0 -- credited
# in every caption by the asset's mandatory footer). Positions come from the
# verified Lichess puzzle bank (data/chess/puzzles.csv, CC0). Nothing about a
# piece is drawn here; only the board squares, coordinates and the answer arrow.

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
BLITZ_PIECES = REPO_ROOT / "config" / "assets" / "brand" / "blitzmate" / "game" / "pieces"
_PIECE_NAMES = {"k": "king", "q": "queen", "r": "rook", "b": "bishop", "n": "knight", "p": "pawn"}


def _pieces_dir(k: _Kit) -> pathlib.Path:
    """
    The asset's OWN piece folder, `<kit>/game/pieces` beside its logo.

    2026-10-16: E4 Chess Trainer is the second chess asset. Each kit carries its
    own copy of its pieces, so one brand's render can never read the other's
    folder -- the operator's "make sure we dont confuse this with blitzmate".
    """
    logo = getattr(k.look.kit, "logo_path", None)
    if not logo:
        raise FileNotFoundError("a chess render needs a kit with a logo path to locate its pieces")
    return pathlib.Path(logo).parent / "game" / "pieces"


@functools.lru_cache(maxsize=None)
def _chess_piece(symbol: str, pieces: pathlib.Path = BLITZ_PIECES) -> Image.Image:
    colour = "white" if symbol.isupper() else "black"
    path = pieces / f"piece_{colour}_{_PIECE_NAMES[symbol.lower()]}.png"
    if not path.is_file():
        raise FileNotFoundError(f"piece art {path} is missing")
    return Image.open(path).convert("RGBA")


def _board_image(k: _Kit, fen: str, size: int, *, white_bottom: bool,
                 last_move: str | None = None, arrows: Sequence[str] = ()) -> Image.Image:
    """The game's board: flat squares, coordinates, last-move tint, real pieces."""
    import chess

    board = chess.Board(fen)
    sq = size // 8
    size = sq * 8
    pal = k.look.kit.palette
    light, dark = _rgb(pal["board_light"]), _rgb(pal["board_dark"])
    lm_light, lm_dark = _rgb(pal.get("last_move_light", "#D8B49E")), _rgb(pal.get("last_move_dark", "#6E5650"))
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    hl = set()
    if last_move:
        m = chess.Move.from_uci(last_move)
        hl = {m.from_square, m.to_square}

    def xy(square: int) -> tuple[int, int]:
        f, r = chess.square_file(square), chess.square_rank(square)
        col = f if white_bottom else 7 - f
        row = 7 - r if white_bottom else r
        return col * sq, row * sq

    # 0.25 of a square, not 0.16 (2026-10-16): at 0.16 the coordinates were
    # ~12px in the gate's 1024px inspection copy and vision QA read them as
    # garbled_text on 3 of 5 runs (E4 item 532); at 0.25, 0 of 6. Beginners
    # need them legible anyway to follow an answer like "Qh4+".
    cf = k.font("body", max(18, int(sq * 0.25)))
    for s in chess.SQUARES:
        x, y = xy(s)
        is_light = (chess.square_file(s) + chess.square_rank(s)) % 2 == 1
        fill = (lm_light if is_light else lm_dark) if s in hl else (light if is_light else dark)
        d.rectangle([x, y, x + sq - 1, y + sq - 1], fill=fill)
    # Coordinates, as the current build prints them: files on the bottom rank,
    # ranks on the left file, in the opposite square colour.
    for i in range(8):
        file_char = "abcdefgh"[i if white_bottom else 7 - i]
        rank_char = str(8 - i if white_bottom else i + 1)
        bx, by = i * sq, 7 * sq
        on_light = (i + 7) % 2 == 0
        d.text((bx + sq - cf.size * 0.75, by + sq - cf.size * 1.25), file_char, font=cf, fill=dark if on_light else light)
        on_light_r = i % 2 == 0
        d.text((4, i * sq + 2), rank_char, font=cf, fill=dark if on_light_r else light)
    pieces = _pieces_dir(k)
    for s, piece in board.piece_map().items():
        art = _chess_piece(piece.symbol(), pieces)
        p = art.resize((int(sq * 0.92), int(sq * 0.92)), Image.LANCZOS)
        x, y = xy(s)
        img.paste(p, (x + (sq - p.width) // 2, y + (sq - p.height) // 2), p)
    # The answer arrow(s): the brand's accent, semi-opaque, square centre to centre.
    if arrows:
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ad = ImageDraw.Draw(layer)
        accent = k.p["accent"] + (215,)
        for uci in arrows:
            m = chess.Move.from_uci(uci)
            (x0, y0), (x1, y1) = xy(m.from_square), xy(m.to_square)
            x0, y0, x1, y1 = x0 + sq / 2, y0 + sq / 2, x1 + sq / 2, y1 + sq / 2
            import math
            ang = math.atan2(y1 - y0, x1 - x0)
            head = sq * 0.42
            ex, ey = x1 - math.cos(ang) * head * 0.8, y1 - math.sin(ang) * head * 0.8
            ad.line([(x0, y0), (ex, ey)], fill=accent, width=max(6, int(sq * 0.16)))
            left = (x1 - math.cos(ang) * head + math.sin(ang) * head * 0.6, y1 - math.sin(ang) * head - math.cos(ang) * head * 0.6)
            right = (x1 - math.cos(ang) * head - math.sin(ang) * head * 0.6, y1 - math.sin(ang) * head + math.cos(ang) * head * 0.6)
            ad.polygon([(x1, y1), left, right], fill=accent)
        img.alpha_composite(layer)
    mask = _rounded_mask(img.size, max(6, size // 70))
    out = Image.new("RGBA", img.size, (0, 0, 0, 0))
    out.paste(img, (0, 0), mask)
    return out


def render_chess_puzzle(kit: Any, out: pathlib.Path, *, fen: str, kicker: str, headline: str,
                        cta: str | None = None, last_move: str | None = None, arrows: Sequence[str] = (),
                        sub: str | None = None, page: int | None = None, pages: int | None = None,
                        story: bool = False) -> tuple[pathlib.Path, tuple[int, int, int, int]]:
    """
    One chess position on the game's board under a kicker and a headline.

    The side to move sits at the bottom, as the app shows it. Returns the path
    and the board box -- the region the duplicate gate hashes. A Story is the
    feed card on the 9:16 ground (`as_story`).
    """
    import chess

    k = _Kit(kit)
    img = _ground(k)
    d = ImageDraw.Draw(img)
    kf = k.font("body", 34)
    d.text(((W - d.textlength(kicker, font=kf)) / 2, TOP + 8), kicker, font=kf, fill=k.p["accent"])
    font, lines = _fit(d, headline, k, "head", 76, W - 2 * MARGIN, 2)
    y = _text_block(d, lines, font, y=TOP + 60, fill=k.p["text"])
    if sub:
        sf, sl = _fit(d, sub, k, "body", 36, W - 2 * MARGIN, 2)
        y = _text_block(d, sl, sf, y=y + 6, fill=k.p["muted"], gap=1.2)
    size = min(SAFE[2] - SAFE[0], (k.bottom - 150) - (y + 24))
    white_bottom = chess.Board(fen).turn == chess.WHITE
    board = _board_image(k, fen, size, white_bottom=white_bottom, last_move=last_move, arrows=arrows)
    bx, by = (W - board.width) // 2, y + 24
    _shadow(img, (bx, by, bx + board.width, by + board.height), 12, offset=10, blur=16, alpha=120)
    img.paste(board, (bx, by), board)
    safe_zone.mark(img, "art", "board", (bx, by, bx + board.width, by + board.height))
    cta_drawn = _footer(img, k, cta=cta)
    _page(img, k, page, pages, cue=not cta_drawn)
    box = (bx, by, bx + board.width, by + board.height)
    if story:
        tmp = out.with_name(out.stem + "-feed" + out.suffix)
        _save(img, tmp)
        return as_story(kit, tmp, out), box
    return _save(img, out), box
