"""
Word Match's flagship post, drawn rather than generated.

WHY THIS EXISTS, and it is the operator's own playbook rather than an
optimisation somebody thought of. `config/assets/guides/word-match/image.md`
describes archetype 1, The Daily Puzzle, as the format that carries the account:

    Visual: Seven letter tiles, large, clean, high contrast, on a flat
    background. Nothing else in frame except a small mark in a fixed corner.
    The hook sits above the tiles; the tiles occupy roughly half the canvas.

and says plainly how it is made:

    One template plus a letter set equals a post. ... the variable -- the
    letters -- can be generated programmatically from the game's own
    dictionary. No photo shoots, no renders, no writers.

The system was doing the opposite. Every Word Match still went to an image model
with a scene description that asked it to DRAW the letters -- "one row of five
large cream rounded tiles, each bearing a single bold near-black uppercase
letter, spelling MATCH" -- and the model got them wrong 41% of the time.

THE NUMBER, measured 2026-09-19 over every judged image render:

    word-match     5 of 12 garbled   (41%)
    ginrummysuper  2 of 28           ( 7%)
    clickbid       0 of  6           ( 0%)

Six times gin rummy's rate, and not by chance: gin rummy keeps its cards out of
shot, clickbid has no text-bearing product surface, and Word Match's product
surface IS letters. Item 86 took three renders to land -- v86 garbled, v87
garbled, v88 clean -- and each re-roll costs the image credits plus about $0.58
of model calls, because the fifteen-persona sandbox panel re-runs per variant.

So this module draws the card. No image model, no credits, no dice roll, and
the letters are correct by construction because Pillow put them there. That is
REQ-025's own argument -- text is composited in the brand's font rather than
requested from a generator -- applied to the product surface rather than only to
the headline.

WHAT THIS MODULE DOES NOT DO. It does not choose the letters. The playbook wants
sets generated from the game's own dictionary, with a difficulty rule ("an
obvious four-letter word in under ten seconds and a satisfying six or seven
letter word for people who keep looking"), and no dictionary exists in this
repository. Inventing a word list here would be exactly the [M]-into-fact
failure CLAUDE.md names: a made-up corpus dressed as the game's. The letters are
an INPUT, and where they come from is a separate, operator-blocked decision.
"""

from __future__ import annotations

import pathlib
import string
from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from generation.brand_kit import BrandKit
from generation.compositing import (
    JPEG_QUALITY,
    LAYOUTS,
    Layout,
    _draw_text_block,
    _font,
)

__all__ = [
    "LETTERS_MAX",
    "LETTERS_MIN",
    "PuzzleCardRefused",
    "render_puzzle_card",
]


class PuzzleCardRefused(ValueError):
    """
    The card cannot be drawn as asked, and the reason names what to change.

    A `ValueError` rather than a bespoke hierarchy because every case is the
    same shape: a caller handed this function something it must not render. It
    refuses instead of rendering something almost right, for the reason the
    whole module exists -- an almost-right letter tile is what the image model
    was already producing.
    """


#: Tile-count bounds. The playbook's flagship is SEVEN letters; The Longest Word
#: and the theme-world variants use the same row at other lengths.
#:
#: The floor is 3 because two tiles is not a puzzle. The ceiling is 9 because
#: past it the tiles stop being "large, clean, high contrast" at 1080px wide --
#: nine tiles across a feed post's content width is already a 100px tile, and
#: the playbook's whole claim for this format is that it is legible at thumbnail
#: size to a literate stranger.
LETTERS_MIN = 3
LETTERS_MAX = 9

#: Gap between tiles, as a fraction of the tile's own edge.
_TILE_GAP_RATIO = 0.14

#: Corner radius, likewise. The playbook calls them "tiles", and a tile with
#: square corners reads as a table cell.
_TILE_RADIUS_RATIO = 0.18

#: A tile never taller than this fraction of the canvas, so a three-letter set
#: does not produce three enormous slabs. Width still decides below the cap.
_TILE_MAX_HEIGHT_RATIO = 0.20

#: The tile row gets a NARROWER side margin than the type does, as a fraction
#: of the canvas's short edge.
#:
#: The playbook asks for tiles that are "large, clean, high contrast" and says
#: they "occupy roughly half the canvas". At a feed post's 6% text margin, seven
#: tiles come out about 130px on a 1080px canvas and read as a thin strip in a
#: large empty field -- correct, legible, and plainly not what was asked for.
#: The row is width-limited, so the only way to make the tiles bigger is to give
#: them more width.
#:
#: Type keeps the wider margin, because the two have different reasons for
#: having one: type is inset for READING comfort and for platform chrome, a
#: tile is inset only so it does not look glued to the edge.
_TILE_SIDE_MARGIN_RATIO = 0.035

#: Where the tile row's centre sits, as a fraction of canvas height. Slightly
#: below the middle, because the hook above it is heavier than the CTA below and
#: an optically centred row sits a little low of the geometric centre.
_TILE_CENTRE_RATIO = 0.52

#: The glyph occupies this much of the tile. Leaves the optical padding that
#: makes a letter look set IN a tile rather than cropped by it.
_GLYPH_FIT_RATIO = 0.60

#: Relative luminance at or below which a ground counts as DARK. Used only to
#: decide whether the logo needs a plate behind it -- see `_logo_needs_plate`.
_DARK_GROUND_LUMA = 0.45


@dataclass(frozen=True)
class _Palette:
    """The four colours one card is drawn from, already resolved to hex."""

    ground: str
    headline: str
    tile_face: str
    tile_letter: str


def _hex_to_rgb(value: str) -> tuple[int, int, int]:
    raw = value.strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(c * 2 for c in raw)
    if len(raw) != 6:
        raise PuzzleCardRefused(f"{value!r} is not a hex colour")
    try:
        return (int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16))
    except ValueError as exc:
        raise PuzzleCardRefused(f"{value!r} is not a hex colour") from exc


def _relative_luminance(value: str) -> float:
    """
    WCAG 2.1 relative luminance, computed rather than estimated.

    `brand.yaml` says `contrast_standard: "WCAG 2.1, relative luminance,
    computed not estimated"`, and this is the same formula the operator's own
    ratios were computed with -- so a decision taken here and a ratio written
    there cannot disagree about what "dark" means.
    """

    def channel(raw: int) -> float:
        srgb = raw / 255.0
        return srgb / 12.92 if srgb <= 0.04045 else ((srgb + 0.055) / 1.055) ** 2.4

    red, green, blue = (channel(c) for c in _hex_to_rgb(value))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _resolve_palette(kit: BrandKit) -> _Palette:
    """
    The four roles this card needs, through the kit's own `roles:` block.

    `role_color` falls back to `color` and then to the default, so a kit with no
    roles block still renders -- clickbid declares none. The defaults are
    deliberately plain (near-black ground, white type) rather than a guess at
    somebody's brand: a card that comes out generic is a visible problem, and a
    card that comes out confidently in the wrong brand's colours is not.
    """
    return _Palette(
        ground=kit.role_color("ground_dark", "#111111"),
        headline=kit.role_color("headline", "#FFFFFF"),
        tile_face=kit.role_color("ground_light", "#FFFFFF"),
        tile_letter=kit.role_color("body", "#111111"),
    )


def _refuse_forbidden_pairs(kit: BrandKit) -> None:
    """
    Refuse a combination the brand has already measured and rejected.

    THE PAIR THAT MAKES THIS REAL: word-match's `forbidden_pairs` records
    `match_yellow on keyline_white -- 1.47, yellow on white is unreadable`. The
    headline role IS match_yellow and the tile face role IS keyline_white, so a
    card that ever drew headline type on a tile would be shipping a combination
    the brand measured at 1.47:1. Nothing here does that today; this refuses the
    day somebody rearranges the layout and does.

    Checked by PALETTE KEY rather than by hex, because that is how the brand
    file writes them -- and because two keys can hold the same hex, which would
    make a hex comparison report a pair the brand never spoke about.
    """
    checks = (
        ("headline", "ground_dark"),
        ("body", "ground_light"),
    )
    for fg_role, bg_role in checks:
        fg_key, bg_key = kit.roles.get(fg_role), kit.roles.get(bg_role)
        if not fg_key or not bg_key:
            continue
        why = kit.pair_is_forbidden(fg_key, bg_key)
        if why is not None:
            raise PuzzleCardRefused(
                f"the brand forbids {fg_key} on {bg_key} ({why}), and this "
                f"card's {fg_role}-on-{bg_role} is exactly that pair. Fix the "
                f"roles block or the layout; do not ship the combination."
            )


def _normalise_letters(letters: str) -> str:
    """
    The tile string: A-Z only, uppercase, within the tile-count bounds.

    NO PUNCTUATION, NO DIGITS, NO ACCENTS, and the refusal is the point. Every
    one of those is a glyph the headline face may not carry, and a missing glyph
    renders as a blank box -- which is `garbled_text` by a different route, in
    the one part of the picture this module exists to make trustworthy.
    """
    # OUTER whitespace only. Joining across interior spaces would turn
    # "SNAP ET" into a six-tile "SNAPET" -- a silent change to what the caller
    # asked for, in the one field where being almost right is the failure this
    # module exists to remove. Trailing spaces from a copy-paste are not that.
    cleaned = letters.strip().upper()
    if not cleaned:
        raise PuzzleCardRefused("no letters were supplied")
    bad = sorted(set(cleaned) - set(string.ascii_uppercase))
    if bad:
        raise PuzzleCardRefused(
            f"the tile string contains {bad}, which are not letters A-Z. The "
            f"tiles carry one letter each; anything else is a glyph the brand "
            f"face may not have."
        )
    if not LETTERS_MIN <= len(cleaned) <= LETTERS_MAX:
        raise PuzzleCardRefused(
            f"{len(cleaned)} tiles is outside {LETTERS_MIN}-{LETTERS_MAX}: "
            f"fewer is not a puzzle, more stops being legible at thumbnail "
            f"size, which is the whole claim this format makes."
        )
    return cleaned


def _tile_font(kit: BrandKit, tile: int) -> ImageFont.FreeTypeFont:
    """
    The largest headline-face size whose CAPITALS fit the tile's glyph box.

    Measured on a real string through the real face rather than derived from the
    point size: a display face's cap height is its own business, and Luckiest
    Guy (word-match's headline font) sits very differently in its em box from
    the body face. Sized once for the whole row so every tile matches -- per
    tile, a W and an I would come out at different sizes.
    """
    target = int(tile * _GLYPH_FIT_RATIO)
    best = _font(kit, max(8, target))
    for size in range(max(8, int(tile * 0.95)), 7, -2):
        font = _font(kit, size)
        # The widest and tallest capitals, so the chosen size fits EVERY letter
        # rather than the one that happens to be in this set.
        left, top, right, bottom = font.getbbox("MW")
        if (right - left) / 2 <= target and (bottom - top) <= target:
            return font
        best = font
    return best


def _tile_size(count: int, *, content_width: int, canvas_height: int) -> int:
    """
    One tile's edge, in pixels.

    Width decides it and the height cap only trims it, so the row always spans
    the content width at any length -- which is what keeps a five-letter card
    and a seven-letter card looking like the same template rather than two
    designs.

    Separated from the drawing so the CALLER can know how tall the tile block
    will be before it commits to where the block goes. Without that, the row's
    position has to be guessed at a fixed fraction of the canvas, and a
    two-line hook then leaves a lake of empty ground between the question and
    its subject.
    """
    span = count + _TILE_GAP_RATIO * (count - 1)
    return int(min(content_width / span, canvas_height * _TILE_MAX_HEIGHT_RATIO))


def _draw_tile_row(
    canvas: Image.Image,
    letters: str,
    *,
    kit: BrandKit,
    palette: _Palette,
    centre_y: int,
    content_width: int,
    left: int,
) -> tuple[int, int, int]:
    """
    Draw the letter row centred on `centre_y`. Returns `(top, bottom, tile)`.
    """
    count = len(letters)
    tile = _tile_size(
        count, content_width=content_width, canvas_height=canvas.height
    )
    gap = int(tile * _TILE_GAP_RATIO)
    row_width = count * tile + gap * (count - 1)

    origin_x = left + (content_width - row_width) // 2
    top = centre_y - tile // 2
    radius = int(tile * _TILE_RADIUS_RATIO)

    draw = ImageDraw.Draw(canvas)
    font = _tile_font(kit, tile)
    face = _hex_to_rgb(palette.tile_face)
    ink = _hex_to_rgb(palette.tile_letter)

    for index, letter in enumerate(letters):
        x = origin_x + index * (tile + gap)
        draw.rounded_rectangle(
            (x, top, x + tile, top + tile), radius=radius, fill=face
        )
        # Centred on the GLYPH's own box, not on the font's line box: a display
        # face's ascent and descent include space for accents and descenders
        # that a capital never uses, and centring on those puts every letter
        # visibly high in its tile.
        box = draw.textbbox((0, 0), letter, font=font)
        draw.text(
            (
                x + (tile - (box[2] - box[0])) / 2 - box[0],
                top + (tile - (box[3] - box[1])) / 2 - box[1],
            ),
            letter,
            font=font,
            fill=ink,
        )
    return top, top + tile, tile


def _draw_answer_slots(
    canvas: Image.Image,
    count: int,
    *,
    palette: _Palette,
    top: int,
    content_width: int,
    left: int,
    tile: int,
) -> int:
    """
    The empty slots of archetype 2, The Longest Word. Returns their bottom edge.

    The playbook: "The same letter tiles with a row of empty slots beneath, one
    slot per letter of the target word. The empty slots are the hook -- they
    state exactly how long the answer is and dare the reader to fill them."

    So they are OUTLINES, not filled tiles. A filled slot reads as a letter
    whose glyph failed to render, which is the exact impression this module
    exists to prevent.
    """
    slot = int(tile * 0.62)
    gap = int(slot * _TILE_GAP_RATIO)
    row_width = count * slot + gap * (count - 1)
    origin_x = left + (content_width - row_width) // 2
    radius = int(slot * _TILE_RADIUS_RATIO)
    outline = _hex_to_rgb(palette.tile_face)
    draw = ImageDraw.Draw(canvas)
    for index in range(count):
        x = origin_x + index * (slot + gap)
        draw.rounded_rectangle(
            (x, top, x + slot, top + slot),
            radius=radius,
            outline=outline,
            width=max(2, slot // 18),
        )
    return top + slot


def _logo_needs_plate(kit: BrandKit, ground: str) -> bool:
    """
    Does the delivered restrictions file require a scrim behind the logo here?

    Word Match's `logo_rules` carries `scrim_required_over: [red, orange, dark
    brown]` -- COLOUR WORDS, written by a designer, not palette keys. Matching
    those words to hexes would be an interpretation dressed as a lookup, and it
    would get `stroke_cocoa` (the brand's own "dark chocolate stroke", and the
    ground this card uses) wrong on a string comparison.

    So the question is answered by MEASUREMENT instead: a plate goes behind the
    logo on any dark ground. That deliberately over-covers the rule -- it also
    plates grounds the file never mentioned -- and over-covering is the safe
    direction for a logo-protection rule, where the failure being prevented is
    the mark disappearing into its background. A kit that states no rule at all
    gets no plate, because then there is nothing to over-cover.
    """
    if not kit.logo_rules.get("scrim_required_over"):
        return False
    return _relative_luminance(ground) <= _DARK_GROUND_LUMA


def _paste_logo_on_plate(
    canvas: Image.Image, kit: BrandKit, *, margin: int, width_ratio: float, plate: bool
) -> None:
    """
    The mark in its fixed corner, on a light plate where the rules demand one.

    `compositing._paste_logo` is not reused: it has no plate, and adding one
    there would change every photographic composite in the system to fix a
    format that does not exist yet. The placement rule is the same (bottom
    right, inside the text margin) so the two agree where it matters.

    `recolouring_allowed: false` and `extra_effects_allowed: false` are honoured
    by construction -- the logo is pasted unmodified and the plate is drawn
    BEHIND it, which is what a scrim is. Nothing here tints, rotates, crops or
    stretches the mark.
    """
    if kit.logo_path is None or not pathlib.Path(kit.logo_path).is_file():
        return
    logo = Image.open(kit.logo_path).convert("RGBA")
    target_w = max(1, int(canvas.width * width_ratio))
    scale = target_w / logo.width
    logo = logo.resize((target_w, max(1, int(logo.height * scale))))

    x = canvas.width - margin - logo.width
    y = canvas.height - margin - logo.height
    if plate:
        pad = max(6, int(target_w * 0.10))
        ImageDraw.Draw(canvas).rounded_rectangle(
            (x - pad, y - pad, x + logo.width + pad, y + logo.height + pad),
            radius=pad,
            fill=(255, 255, 255),
        )
    canvas.paste(logo, (x, y), logo)


def tile_band(card: "Image.Image") -> "Image.Image":
    """
    The horizontal strip of a rendered card that holds the letter tiles.

    WHAT IT IS FOR. `qa_gates` hashes this instead of the whole card, because
    the whole card is mostly template and the template is identical on every
    post -- see `PHASH_TEMPLATE_HASH_SIZE` for the 276-pair measurement. The
    tiles are the only part that differs between two cards, so they are the part
    that has to be compared.

    DERIVED FROM THE SAME CONSTANTS THAT PLACE THE TILES, never a fraction
    written out by hand. `_TILE_CENTRE_RATIO` puts the row's centre and
    `_TILE_MAX_HEIGHT_RATIO` caps its height, so this band moves when the layout
    moves. A hard-coded 0.42-0.62 would have measured the same pixels today and
    silently pointed at the headline the first time somebody nudged the row.

    Full width on purpose: the tiles span nearly the whole canvas
    (`_TILE_SIDE_MARGIN_RATIO` is 0.035), and cropping the sides would trim the
    first and last tile on a wide set for no gain.
    """
    top = _TILE_CENTRE_RATIO - _TILE_MAX_HEIGHT_RATIO / 2
    bottom = _TILE_CENTRE_RATIO + _TILE_MAX_HEIGHT_RATIO / 2
    return card.crop(
        (0, int(card.height * top), card.width, int(card.height * bottom))
    )


def render_puzzle_card(
    out_path: str | pathlib.Path,
    *,
    layout: str | Layout,
    brand_kit: BrandKit,
    letters: str,
    headline: str,
    cta: str | None = None,
    answer_slots: int | None = None,
) -> pathlib.Path:
    """
    Draw one puzzle card at a named format's exact pixel size.

    `letters` is the tile string -- "SNAPLET", "MATCH". `answer_slots` adds the
    empty row of archetype 2 beneath the tiles; `None` omits it.

    NO IMAGE MODEL IS INVOLVED. The whole picture is drawn here, which is why
    the letters cannot be garbled and why the post costs nothing to render.
    """
    letters = _normalise_letters(letters)
    if not (headline or "").strip():
        raise PuzzleCardRefused(
            "a puzzle card with no hook is a letter set nobody was asked "
            "anything about -- the playbook's hook is what makes it a post"
        )
    if answer_slots is not None and not LETTERS_MIN <= answer_slots <= LETTERS_MAX:
        raise PuzzleCardRefused(
            f"{answer_slots} answer slots is outside {LETTERS_MIN}-"
            f"{LETTERS_MAX}; the slot row states how long the answer is, so a "
            f"count nobody could fill is worse than none"
        )

    _refuse_forbidden_pairs(brand_kit)
    palette = _resolve_palette(brand_kit)

    spec = LAYOUTS[layout] if isinstance(layout, str) else layout
    dest = pathlib.Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)

    canvas = Image.new("RGB", spec.size, _hex_to_rgb(palette.ground))
    width, height = canvas.size
    margin = int(min(width, height) * spec.safe_margin_ratio)
    content_width = width - 2 * margin

    # The hook sits ABOVE the tiles, per the playbook, and gets the top band.
    headline_bottom = _draw_text_block(
        canvas,
        headline,
        kit=brand_kit,
        fill=palette.headline,
        max_width=content_width,
        max_height=int(height * 0.24),
        left=margin,
        top=margin,
        start_size=max(24, int(height * 0.062)),
        min_size=max(12, int(height * 0.030)),
    )

    # The tiles sit just below the optical centre, on their OWN wider measure.
    #
    # Clamped so a long hook pushes them down rather than being overlapped by
    # them: the hook is the post's question and the tiles are its subject, and a
    # collision between the two is the one composition failure that makes the
    # card unreadable rather than merely unbalanced.
    cta_band = int(height * 0.16)
    tile_margin = int(min(width, height) * _TILE_SIDE_MARGIN_RATIO)
    tile_width = width - 2 * tile_margin

    # THE BLOCK IS CENTRED IN THE BAND IT HAS, not placed at a fixed fraction.
    #
    # The band runs from under the hook to the top of the CTA's. Its height
    # depends on how many lines the hook took, which depends on the copy, so a
    # constant here cannot be right for both a one-line and a three-line hook --
    # and at a fixed 52% a two-line hook left roughly 400px of empty ground
    # between the question and the letters it is asking about.
    #
    # The SLOT ROW is part of the block. Centring only the tiles and then
    # hanging the slots underneath pushes the pair low and reintroduces the gap
    # above, which is the same defect wearing the other shoe.
    slot_gap = 0
    slot_height = 0
    if answer_slots is not None:
        provisional = _tile_size(
            len(letters), content_width=tile_width, canvas_height=height
        )
        slot_gap = int(provisional * 0.40)
        slot_height = int(provisional * 0.62)

    block_height = (
        _tile_size(len(letters), content_width=tile_width, canvas_height=height)
        + slot_gap
        + slot_height
    )
    band_top = headline_bottom + int(height * 0.03)
    band_floor = height - margin - cta_band
    block_top = band_top + max(0, (band_floor - band_top - block_height) // 2)
    centre_y = block_top + _tile_size(
        len(letters), content_width=tile_width, canvas_height=height
    ) // 2
    _, tiles_bottom, tile = _draw_tile_row(
        canvas,
        letters,
        kit=brand_kit,
        palette=palette,
        centre_y=centre_y,
        content_width=tile_width,
        left=tile_margin,
    )


    if answer_slots is not None:
        tiles_bottom = _draw_answer_slots(
            canvas,
            answer_slots,
            palette=palette,
            top=tiles_bottom + int(tile * 0.40),
            content_width=tile_width,
            left=tile_margin,
            tile=tile,
        )

    if cta:
        # WIDTH REDUCED BY THE MARK'S COLUMN. The CTA's band and the logo's
        # fixed corner are the same band, so a full-width CTA wraps its second
        # line straight under the logo plate. Reserving the column is what keeps
        # "a small mark in a fixed corner" from needing the layout rearranged
        # every time the copywriter writes a longer line.
        logo_column = int(width * spec.logo_width_ratio) + margin
        _draw_text_block(
            canvas,
            cta,
            kit=brand_kit,
            fill=palette.headline,
            max_width=content_width - logo_column,
            max_height=cta_band,
            left=margin,
            top=max(tiles_bottom + int(height * 0.03), band_floor),
            start_size=max(18, int(height * 0.036)),
            min_size=max(10, int(height * 0.020)),
        )

    _paste_logo_on_plate(
        canvas,
        brand_kit,
        margin=margin,
        width_ratio=spec.logo_width_ratio,
        plate=_logo_needs_plate(brand_kit, palette.ground),
    )
    canvas.save(dest, format="JPEG", quality=JPEG_QUALITY)
    return dest


# ---------------------------------------------------------------------------
# Story layouts (operator 2026-09-27)
# ---------------------------------------------------------------------------
#
# WHY THESE ARE SEPARATE RENDERERS rather than options on `render_puzzle_card`.
# That function draws ONE shape -- hook, a row of tiles, a call to action -- and
# every proportion in it is tuned for that shape. These are different pictures
# that happen to share its primitives: a duel is two rows facing each other, a
# ladder is four rows climbing. Folding them in would turn a function with one
# composition into a function with three and a flag, which is how the tile row
# ends up at a fraction that is right for none of them.
#
# WHAT THEY EXIST FOR. `story_concepts` in `config/assets/word-match.yaml`: the
# drawn card asks "how many words can you find in these seven letters", which is
# a SOLO PUZZLE, and Word Match is a real-time 1v1 race. `content_pillars` calls
# `the_duel` "safe to claim AND the core differentiator" and nothing in this
# system had drawn it. These two pick up that pillar and the vertical frame at
# the same time -- `story_image` had been rendering the feed card at 9:16,
# leaving large empty bands top and bottom.
#
# NO VALUE LANGUAGE ANYWHERE IN HERE, and it is not a style rule.
# `never_say.real_world_value` is the leg of Apple's three-part gambling test
# that Word Match does not have, and language alone can create the appearance of
# it. A duel is won; nothing is awarded. There is no score, no prize, no reward.


def _row_width_for(tile: int, count: int) -> int:
    """
    The `content_width` that makes `_tile_size` return exactly `tile`.

    Inverts the one line in `_tile_size` rather than re-deriving it, so a change
    to `_TILE_GAP_RATIO` moves both together. Without this every row in a ladder
    sizes itself independently and a three-letter row comes back with tiles
    twice the height of the seven-letter one below it -- which reads as three
    designs stacked, not as one climb.
    """
    return int(tile * (count + _TILE_GAP_RATIO * (count - 1)))


def _draw_label(
    canvas: Image.Image,
    text: str,
    *,
    kit: BrandKit,
    fill: str,
    top: int,
    margin: int,
    content_width: int,
) -> int:
    """
    A small label -- "YOU", "THEM". Returns its bottom.

    Goes through `_draw_text_block` rather than drawing directly, so it picks up
    the same face, fitting and fallback as every other string on the card. A
    second text path is a second place the brand font can silently stop being
    used.

    CENTRED BY GIVING IT A NARROW BOX, because `_draw_text_block` lays text from
    the left and takes no alignment. A one-word label left-aligned at the margin
    under a centred tile row reads as a mistake rather than as a label. The box
    is wide enough for the words this draws ("YOU", "THEM") and narrow enough
    that centring it centres them; anything longer belongs in the headline.
    """
    box = int(canvas.width * 0.22)
    return _draw_text_block(
        canvas,
        text,
        kit=kit,
        body=True,
        fill=fill,
        max_width=box,
        max_height=int(canvas.height * 0.035),
        left=(canvas.width - box) // 2,
        top=top,
        start_size=max(14, int(canvas.height * 0.024)),
        min_size=max(10, int(canvas.height * 0.016)),
    )


# ---------------------------------------------------------------------------
# STORY CARD LOOKS (operator, 2026-10-01)
# ---------------------------------------------------------------------------
#
# "redesign them to actually differ". Every story card was one layout on one
# flat ground in one palette, and at two posts a day the phash gate refused
# nearly every new one as a near-copy of the last (distances 0-4 against a
# threshold of 5, items 225/231/232/239/243): the gate compares global
# structure on a downsampled frame, and the letters -- the only thing that
# changed -- barely register at that scale.
#
# So a card's LOOK now varies per item, deterministically (a regenerated item
# is the post that was approved): a colour scheme, a backdrop that changes the
# global structure the gate actually measures, and a layout. Every colour pair
# comes from the brand's own APPROVED pairs and is re-checked against its
# forbidden list; a kit without these palette keys draws the original card.

#: (ground, headline, second ground or "") as palette keys. Only approved
#: pairs: match_yellow on stroke_cocoa (8.82) and on word_red (5.18), ink on
#: duel_teal (10.01); tiles stay keyline_white with ink letters (18.41).
_STORY_SCHEMES: tuple[tuple[str, str, str], ...] = (
    ("stroke_cocoa", "match_yellow", "word_red"),
    ("word_red", "match_yellow", "stroke_cocoa"),
    ("duel_teal", "ink", ""),
)

#: Backdrops, chosen because each moves the downsampled structure phash reads.
#: NO "flat": measured on the first render pass, two flat red duels in the same
#: layout came out at phash distance 4 -- a flat ground adds no structure, so
#: two flat cards differ only in their letters, which is the original defect.
_STORY_BACKDROPS: tuple[str, ...] = ("split", "glow", "ghost")


@dataclass(frozen=True)
class StoryStyle:
    """One card's look: colour scheme index, backdrop, layout (0 or 1)."""

    scheme: int = 0
    backdrop: str = "flat"  # the original card; `story_style_for` never picks it
    layout: int = 0
    #: Where the tile block sits in the free band: 0 high, 1 centred, 2 low.
    #: Added after 18 looks still left 10 of 49 cards refused in a simulated
    #: 2-a-day sequence -- vertical placement moves the downsampled structure
    #: more than anything else on the card.
    anchor: int = 1
    #: Tile face: 0 keyline_white, 1 duel_teal (ink letters; approved 10.01).
    #: Added because phash reads GREYSCALE, where cocoa and red are the same
    #: dark -- measured: scheme 0 and 1 cards collided at distance 0-4. The
    #: tiles are the brightest, largest element on the card, so white against
    #: teal is the strongest structural change available. A teal-ground scheme
    #: keeps white tiles (teal on teal would vanish).
    tiles: int = 0


#: How many distinct looks `story_style_for` can return.
STORY_LOOKS = len(_STORY_SCHEMES) * len(_STORY_BACKDROPS) * 2 * 3 * 2


def story_style_for(index: int) -> StoryStyle:
    """
    Look number `index` (taken modulo `STORY_LOOKS`): 3 schemes x 3 backdrops
    x 2 layouts x 3 anchors = 54. Callers step through looks rather than draw
    them at random (`story_concepts.look_index`), so neighbouring posts differ.
    """
    i = index % STORY_LOOKS
    schemes, backdrops = len(_STORY_SCHEMES), len(_STORY_BACKDROPS)
    return StoryStyle(
        scheme=i % schemes,
        tiles=(i // schemes) % 2,
        backdrop=_STORY_BACKDROPS[(i // (schemes * 2)) % backdrops],
        layout=(i // (schemes * 2 * backdrops)) % 2,
        anchor=(i // (schemes * 2 * backdrops * 2)) % 3,
    )


def _anchored(free: int, style: StoryStyle) -> int:
    """Offset of the tile block inside `free` pixels of spare band height."""
    return max(0, free) * style.anchor // 2


def _story_palette(kit: BrandKit, style: StoryStyle) -> tuple[_Palette, str | None]:
    """The card's palette and optional second ground, or the original card's."""
    ground_key, headline_key, second_key = _STORY_SCHEMES[style.scheme]
    needed = {ground_key, headline_key} | ({second_key} if second_key else set())
    if not needed <= set(kit.palette):
        return _resolve_palette(kit), None
    for bg in (ground_key, second_key):
        if bg and kit.pair_is_forbidden(headline_key, bg):
            raise PuzzleCardRefused(
                f"story scheme {style.scheme} puts {headline_key} on {bg}, which "
                f"the brand forbids ({kit.pair_is_forbidden(headline_key, bg)})."
            )
    base = _resolve_palette(kit)
    teal_tiles = (
        style.tiles == 1
        and ground_key != "duel_teal"
        and "duel_teal" in kit.palette
        and "ink" in kit.palette
        and not kit.pair_is_forbidden("ink", "duel_teal")
    )
    palette = _Palette(
        ground=kit.color(ground_key, base.ground),
        headline=kit.color(headline_key, base.headline),
        tile_face=kit.palette["duel_teal"] if teal_tiles else base.tile_face,
        tile_letter=kit.palette["ink"] if teal_tiles else base.tile_letter,
    )
    return palette, (kit.color(second_key, "") or None) if second_key else None


def _blend(a: str, b: str, amount: float) -> tuple[int, int, int]:
    ra, rb = _hex_to_rgb(a), _hex_to_rgb(b)
    return tuple(int(round(x + (y - x) * amount)) for x, y in zip(ra, rb))  # type: ignore[return-value]


def _paint_backdrop(
    canvas: Image.Image,
    style: StoryStyle,
    palette: _Palette,
    second: str | None,
    *,
    kit: BrandKit,
    letters: str,
    seed: int,
) -> None:
    """Paint the backdrop. Subtle by design: tiles and type sit on top of it."""
    width, height = canvas.size
    draw = ImageDraw.Draw(canvas)
    backdrop = style.backdrop
    if backdrop == "split" and not second:
        backdrop = "glow"  # a scheme with no approved second ground
    if backdrop == "split":
        # A diagonal band of the second ground across the lower part. Headline
        # type is approved on BOTH grounds, so text crossing it stays legible.
        rise = int(height * (0.30 + (seed % 5) * 0.04))
        if seed % 2:
            poly = [(0, height - rise), (width, height - rise // 3), (width, height), (0, height)]
        else:
            poly = [(0, height - rise // 3), (width, height - rise), (width, height), (0, height)]
        draw.polygon(poly, fill=_hex_to_rgb(second))
    elif backdrop == "glow":
        # A soft lift of the ground toward white, off-centre.
        glow = Image.radial_gradient("L").resize((int(width * 1.4), int(width * 1.4)))
        glow = glow.point(lambda v: int((255 - v) * 0.38))  # strong enough for phash to see
        cx = int(width * (0.2 + (seed % 7) * 0.1))
        cy = int(height * (0.25 + (seed % 3) * 0.2))
        light = Image.new("RGB", glow.size, _blend(palette.ground, "#FFFFFF", 1.0))
        canvas.paste(light, (cx - glow.width // 2, cy - glow.height // 2), glow)
    elif backdrop == "ghost":
        # One giant letter from the set, a faint tone of the ground.
        letter = letters[seed % len(letters)]
        font = _font(kit, int(height * 0.85))
        box = draw.textbbox((0, 0), letter, font=font)
        x = (width - (box[2] - box[0])) * (seed % 3) / 2 - box[0]
        y = height * 0.08 - box[1]
        draw.text((x, y), letter, font=font,
                  fill=_blend(palette.ground, palette.headline, 0.26))  # visible to phash, still behind the tiles


def _draw_vs_badge(canvas: Image.Image, *, kit: BrandKit, centre_y: int, size: int) -> None:
    """A round VS mark: ink on duel_teal (approved 10.01), else the tile pair."""
    teal, ink = kit.palette.get("duel_teal"), kit.palette.get("ink")
    face = _hex_to_rgb(teal) if teal else _hex_to_rgb(_resolve_palette(kit).tile_face)
    text = _hex_to_rgb(ink) if ink else _hex_to_rgb(_resolve_palette(kit).tile_letter)
    draw = ImageDraw.Draw(canvas)
    cx = canvas.width // 2
    draw.ellipse((cx - size // 2, centre_y - size // 2, cx + size // 2, centre_y + size // 2), fill=face)
    font = _font(kit, int(size * 0.42))
    box = draw.textbbox((0, 0), "VS", font=font)
    draw.text((cx - (box[2] - box[0]) / 2 - box[0], centre_y - (box[3] - box[1]) / 2 - box[1]),
              "VS", font=font, fill=text)


def render_duel_story(
    out_path: str | pathlib.Path,
    *,
    brand_kit: BrandKit,
    letters: str,
    yours: str,
    theirs: str,
    headline: str,
    cta: str | None = None,
    style: StoryStyle | None = None,
    seed: int = 0,
) -> pathlib.Path:
    """
    The 1v1, drawn as a vertical stand-off: the shared set, then two answers.

    `style` picks the look (see `story_style_for`); None draws the original
    card. Layout 1 puts the two answers first, a VS mark between them, and the
    shared set beneath -- the same facts, a different picture.

    `letters` is the set both players raced on; `yours` and `theirs` are words
    built from it. The picture says what the product is without a sentence
    having to: same letters, two people, different answers.

    Refuses a word that is not buildable from the set. A duel showing a word
    the letters cannot make is the drawn lane committing the exact error it
    exists to prevent -- `render_puzzle_card`'s whole argument is that letters
    are correct by construction.
    """
    letters = _normalise_letters(letters)
    yours = _normalise_letters(yours)
    theirs = _normalise_letters(theirs)
    if not (headline or "").strip():
        raise PuzzleCardRefused("a duel with no hook is two rows of letters")
    for word, whose in ((yours, "yours"), (theirs, "theirs")):
        if not _buildable_from(word, letters):
            raise PuzzleCardRefused(
                f"{whose} word {word!r} cannot be built from {letters!r}. The "
                f"drawn lane exists so the letters are right by construction; "
                f"a duel that shows an impossible word gives that away."
            )

    _refuse_forbidden_pairs(brand_kit)
    style = style or StoryStyle()
    palette, second = _story_palette(brand_kit, style)
    spec = LAYOUTS["story"]
    dest = pathlib.Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)

    canvas = Image.new("RGB", spec.size, _hex_to_rgb(palette.ground))
    _paint_backdrop(canvas, style, palette, second, kit=brand_kit, letters=letters, seed=seed)
    width, height = canvas.size
    margin = int(min(width, height) * spec.safe_margin_ratio)
    content_width = width - 2 * margin
    tile_margin = int(min(width, height) * _TILE_SIDE_MARGIN_RATIO)
    tile_width = width - 2 * tile_margin

    headline_bottom = _draw_text_block(
        canvas,
        headline,
        kit=brand_kit,
        fill=palette.headline,
        max_width=content_width,
        max_height=int(height * 0.20),
        left=margin,
        top=margin,
        start_size=max(24, int(height * 0.055)),
        min_size=max(12, int(height * 0.028)),
    )

    # ONE TILE SIZE FOR ALL THREE ROWS, taken from the longest. The shared set
    # is the widest thing here, so it sets the measure and the two answers sit
    # under it at the same scale -- which is what makes them read as answers to
    # the same question rather than as three unrelated rows.
    longest = max(len(letters), len(yours), len(theirs))
    tile = _tile_size(longest, content_width=tile_width, canvas_height=height)

    cta_band = int(height * 0.14)
    band_top = headline_bottom + int(height * 0.035)
    band_floor = height - margin - cta_band

    label_gap = int(tile * 0.55)
    block = tile * 3 + label_gap * 2 + int(tile * 1.30)
    if style.layout == 1:
        # The VS mark and the third label make this layout taller; without
        # counting them a low-anchored block ran into the CTA (seen on the
        # first render pass, 2026-10-01).
        block += label_gap + int(tile * 0.60)
    cursor = band_top + _anchored(band_floor - band_top - block, style)

    def row(word: str, centre: int) -> None:
        span = _row_width_for(tile, len(word))
        _draw_tile_row(
            canvas,
            word,
            kit=brand_kit,
            palette=palette,
            centre_y=centre,
            content_width=span,
            left=(width - span) // 2,
        )

    if style.layout == 1:
        # Answers first, a VS mark between them, the shared set beneath.
        cursor = _draw_label(canvas, "YOU", kit=brand_kit, fill=palette.headline,
                             top=cursor, margin=margin, content_width=content_width)
        row(yours, cursor + tile // 2)
        cursor += tile + label_gap // 2
        _draw_vs_badge(canvas, kit=brand_kit, centre_y=cursor + label_gap // 2,
                       size=int(label_gap * 1.6))
        cursor += label_gap
        cursor = _draw_label(canvas, "THEM", kit=brand_kit, fill=palette.headline,
                             top=cursor, margin=margin, content_width=content_width)
        row(theirs, cursor + tile // 2)
        cursor += tile + label_gap
        cursor = _draw_label(canvas, "SAME LETTERS", kit=brand_kit, fill=palette.headline,
                             top=cursor, margin=margin, content_width=content_width)
        row(letters, cursor + tile // 2)
    else:
        # The shared set, at the top: the thing both players were given.
        row(letters, cursor + tile // 2)
        cursor += tile + label_gap

        cursor = _draw_label(canvas, "YOU", kit=brand_kit, fill=palette.headline,
                             top=cursor, margin=margin, content_width=content_width)
        row(yours, cursor + tile // 2)
        cursor += tile + label_gap

        cursor = _draw_label(canvas, "THEM", kit=brand_kit, fill=palette.headline,
                             top=cursor, margin=margin, content_width=content_width)
        row(theirs, cursor + tile // 2)

    if cta:
        logo_column = int(width * spec.logo_width_ratio) + margin
        _draw_text_block(
            canvas,
            cta,
            kit=brand_kit,
            fill=palette.headline,
            max_width=content_width - logo_column,
            max_height=cta_band,
            left=margin,
            top=band_floor,
            start_size=max(18, int(height * 0.032)),
            min_size=max(10, int(height * 0.018)),
        )

    _paste_logo_on_plate(
        canvas,
        brand_kit,
        margin=margin,
        width_ratio=spec.logo_width_ratio,
        plate=_logo_needs_plate(brand_kit, palette.ground),
    )
    canvas.save(dest, format="JPEG", quality=JPEG_QUALITY)
    return dest


def render_ladder_story(
    out_path: str | pathlib.Path,
    *,
    brand_kit: BrandKit,
    rungs: "list[str]",
    headline: str,
    withheld: int | None = None,
    cta: str | None = None,
    style: StoryStyle | None = None,
    seed: int = 0,
    letters: str = "",
) -> pathlib.Path:
    """
    The same letters solved upward: short words first, the best one withheld.

    `style` picks the look (see `story_style_for`); None draws the original
    card. Layout 1 steps the rungs diagonally, left to right, so the picture
    reads as a staircase rather than a centred stack. `letters` (the set)
    feeds the "ghost" backdrop; without it the rungs' letters are used.

    `rungs` are the words, shortest first. `withheld` draws a final row of empty
    slots that long -- the answer the post does not give, which is the thing
    worth commenting under.

    Rows share one tile size (see `_row_width_for`), so the picture reads as a
    climb rather than as four designs stacked.
    """
    rungs = [_normalise_letters(word) for word in rungs]
    if len(rungs) < 2:
        raise PuzzleCardRefused("a ladder needs at least two rungs to climb")
    if not (headline or "").strip():
        raise PuzzleCardRefused("a ladder with no hook is a list of words")
    if sorted(rungs, key=len) != rungs:
        raise PuzzleCardRefused(
            f"rungs must be shortest first, got {[len(w) for w in rungs]}. The "
            f"picture's whole argument is that it climbs."
        )

    _refuse_forbidden_pairs(brand_kit)
    style = style or StoryStyle()
    palette, second = _story_palette(brand_kit, style)
    spec = LAYOUTS["story"]
    dest = pathlib.Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)

    canvas = Image.new("RGB", spec.size, _hex_to_rgb(palette.ground))
    _paint_backdrop(canvas, style, palette, second, kit=brand_kit,
                    letters=(letters or "".join(rungs)).upper(), seed=seed)
    width, height = canvas.size
    margin = int(min(width, height) * spec.safe_margin_ratio)
    content_width = width - 2 * margin
    tile_margin = int(min(width, height) * _TILE_SIDE_MARGIN_RATIO)
    tile_width = width - 2 * tile_margin

    headline_bottom = _draw_text_block(
        canvas,
        headline,
        kit=brand_kit,
        fill=palette.headline,
        max_width=content_width,
        max_height=int(height * 0.20),
        left=margin,
        top=margin,
        start_size=max(24, int(height * 0.055)),
        min_size=max(12, int(height * 0.028)),
    )

    longest = max(max(len(word) for word in rungs), withheld or 0)
    tile = _tile_size(longest, content_width=tile_width, canvas_height=height)

    cta_band = int(height * 0.14)
    band_top = headline_bottom + int(height * 0.035)
    band_floor = height - margin - cta_band

    rows = len(rungs) + (1 if withheld else 0)
    gap = int(tile * 0.42)
    block = rows * tile + gap * (rows - 1)
    cursor = band_top + _anchored(band_floor - band_top - block, style)

    def row_left(index: int, span: int) -> int:
        if style.layout != 1 or rows < 2:
            return (width - span) // 2
        # Staircase: each row slides further right, first flush left.
        return tile_margin + int((tile_width - span) * index / (rows - 1))

    for index, word in enumerate(rungs):
        span = _row_width_for(tile, len(word))
        _draw_tile_row(
            canvas,
            word,
            kit=brand_kit,
            palette=palette,
            centre_y=cursor + tile // 2,
            content_width=span,
            left=row_left(index, span),
        )
        cursor += tile + gap

    if withheld:
        span = _row_width_for(tile, withheld)
        _draw_answer_slots(
            canvas,
            withheld,
            palette=palette,
            top=cursor,
            content_width=span,
            left=row_left(rows - 1, span),
            tile=tile,
        )

    if cta:
        logo_column = int(width * spec.logo_width_ratio) + margin
        _draw_text_block(
            canvas,
            cta,
            kit=brand_kit,
            fill=palette.headline,
            max_width=content_width - logo_column,
            max_height=cta_band,
            left=margin,
            top=band_floor,
            start_size=max(18, int(height * 0.032)),
            min_size=max(10, int(height * 0.018)),
        )

    _paste_logo_on_plate(
        canvas,
        brand_kit,
        margin=margin,
        width_ratio=spec.logo_width_ratio,
        plate=_logo_needs_plate(brand_kit, palette.ground),
    )
    canvas.save(dest, format="JPEG", quality=JPEG_QUALITY)
    return dest


def _buildable_from(word: str, letters: str) -> bool:
    """Can `word` be spelled from `letters`, each tile used at most once?"""
    from collections import Counter

    pool = Counter(letters)
    return not (Counter(word) - pool)
