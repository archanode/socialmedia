"""
Real gameplay on the phone screen, instead of a screen the model invented.

THE OPERATOR'S RULING, 2026-09-20, and it is two rules:

    whenever you show someone holding a phone and using a game ... that phone
    should [be held] horizontally and not vertically (both Gin Rummy Super and
    Word Match 1v1 are horizontal games)

    whenever you show hands holding a phone and playing either game I don't
    want you to invent what's on the phone screen ... I want showing the actual
    gameplay screenshot of the relevant game ... we want in our images posts and
    video/story/reel posts to show people interacting with the actual game and
    not just random ai content

The charter already said "THE SCREEN IS THE FACE -- what is on the phone carries
the whole emotional beat". It was right, and it was being satisfied with a
picture of a card game the model made up: invented suits, invented scores,
invented UI. For a product nobody has heard of, the screen is the ONLY place a
viewer learns what the thing actually looks like, so an invented one teaches
them something false about the product it is advertising.

HOW IT WORKS, and why it is not "ask the model for a nice screen". The scene is
generated with the phone's screen rendered as a FLAT KEY COLOUR and nothing on
it. The screen region is then found by colour, and the real screenshot is
perspective-warped into that exact quadrilateral. Same argument as
`generation/puzzle_card.py`: the model is asked for the thing it is reliable at
-- light, hands, a room, a device at an angle -- and the thing it is unreliable
at is placed exactly by code.

THE GLARE SURVIVES. A flat paste reads as a sticker, because a real screen in a
photograph carries reflections, falloff and the room's light across it. So the
key region's own brightness variation is measured against the pure key colour
and applied to the warped screenshot as a multiplier -- whatever the model drew
as glare stays as glare, on top of real gameplay.
"""

from __future__ import annotations

import dataclasses
import hashlib
import pathlib
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageDraw

from generation import compliance

__all__ = [
    "GAMEPLAY_KEY",
    "GAMEPLAY_KEY_HEX",
    "CaptionMissingRequiredText",
    "Creative",
    "GameplayUnavailable",
    "VideoSegment",
    "ScreenNotFound",
    "ScreenPartiallyKeyed",
    "ScreenWrongOrientation",
    "creative_for",
    "gameplay_config",
    "manifest_for",
    "has_key_screen",
    "place_gameplay",
    "screenshot_for",
    "prompt_directs_the_key",
    "read_screen_box",
    "screen_region",
    "screenshots_for",
    "write_screen_box",
    "unfilled_screen_fraction",
]

#: The chroma key the phone screen is rendered in.
#:
#: MAGENTA, chosen against both delivered palettes rather than by habit. Gin
#: Rummy Super's nearest colour is `purple #7402A7` and Word Match's is
#: `word_red #AC0000`; neither is within reach of pure magenta at the tolerance
#: below, so no brand surface in a scene can be mistaken for a screen. Green --
#: the film industry's default -- would have been the worst possible choice
#: here: Gin Rummy Super's table felt IS green, and so is its `cta` swatch.
GAMEPLAY_KEY: tuple[int, int, int] = (255, 0, 255)
GAMEPLAY_KEY_HEX = "#FF00FF"

#: The key test is a CHROMA test, not a distance in RGB, and the first draft of
#: this module got that wrong in a way worth recording.
#:
#: A euclidean ball around pure magenta looks reasonable and fails on the one
#: thing a real render always has: light. A glare streak across the screen comes
#: back around (255, 150, 255), which is 150 away from the key -- outside any
#: tolerance tight enough to be safe -- so the glare was NOT counted as screen
#: and stayed RAW MAGENTA in the finished image. A demo against a hand-painted
#: highlight produced exactly that: real gameplay on two thirds of the phone and
#: a magenta blob on the rest.
#:
#: What actually identifies magenta under any lighting is its CHROMA: red and
#: blue both well above green, and red and blue close to each other. Lighting
#: scales all three channels and shifts green far less than it shifts that
#: relationship, so the same test catches a shadowed screen and a blown-out one.
#:
#: `_MIN_KEY_SPREAD` -- how far red and blue must stand above green.
#:
#: CALIBRATED AGAINST THE GAME'S OWN ART, which is the case that set it. Gin
#: Rummy Super's UI is full of mid purples like (150, 85, 175); at a spread of
#: 60 those read as key, so a purple cushion or a branded surface in a scene
#: could compete with the screen for the largest-region vote. At 80 the game's
#: purples fail and every lighting state of real magenta still passes -- pure
#: (255), glare (105), dim (180), shadowed (130).
#:
#: A blown-out highlight around (255, 180, 255) falls below this and is
#: recovered by hole-filling instead: it is enclosed by key, so it is a hole in
#: the mask rather than a region outside it.
#:
#: NOT LOWERED, 2026-09-26, and the attempt is recorded because the reasoning
#: nearly went the other way. Reels shipped twice with a flat pink screen, and
#: across 98 stored artifacts 14 carry a screen-sized region of unmistakable key
#: HUE at a spread of 41-81 -- eleven of them under this floor. Dropping the
#: floor to 35 catches all fourteen and, on that corpus, flags nothing else.
#:
#: That corpus cannot answer the question that matters. It contains FINISHED
#: artifacts, and the risk `test_the_key_threshold_is_not_loosened_to_paper_
#: over_this` names is about SCENES BEFORE placement: at 35 the game's own UI
#: purple (150, 85, 175, spread 65) becomes eligible, and the largest-region
#: vote could paste gameplay onto a purple cushion. Nothing measured here rules
#: that out, so the guard stands and this constant does not move.
#:
#: What moved instead is DETECTION. `unfilled_screen_fraction` finds the shipped
#: defect with a relaxed spread plus a flatness test, and is used only to judge
#: a finished artifact -- never to decide where gameplay is pasted. A false
#: positive there costs a review; a false positive here would cost a post with a
#: card game printed on a sofa.
_MIN_KEY_SPREAD = 80
#: `_MAX_KEY_IMBALANCE` -- how far red and blue may differ. Magenta is balanced
#: by definition; that same purple is 51 apart and a violet further still.
_MAX_KEY_IMBALANCE = 70
#: `_MIN_KEY_LEVEL` -- the key is a LIT screen. A dark violet in a shadow is not
#: one, and this is what separates them once the two tests above agree.
_MIN_KEY_LEVEL = 120

#: A key region smaller than this fraction of the frame is not a phone screen --
#: it is a magenta object, a colour fringe, or a compression artifact.
MIN_SCREEN_FRACTION = 0.004

#: How far to grow the key mask before compositing, in pixels. See
#: `_largest_region` -- this covers the antialiased rim, not the screen.
_RIM_DILATION = 3

#: The placed region must cover at least this much of its own corner quad.
#:
#: The corners are fitted to the region, so a region that fills little of its
#: quad is not a screen-shaped field: it is a torn piece of one, and warping the
#: capture onto those corners distorts it. A thumb over a corner takes a tenth
#: or so; 0.70 refuses only shapes no hand explains. An engineering default --
#: move it on a real refusal of a good render, not on a guess.
_MIN_QUAD_FILL = 0.70

#: Key-coloured pixels left UNPLACED near the phone, as a fraction of the placed
#: region, above which the render is refused. Measured against the finished
#: Oliver defects, where the leftover was a third to a half of the screen; a
#: one-percent floor leaves room for colour fringes on the bezel.
_MAX_LEFTOVER_KEY = 0.01

#: The asset-record block naming this asset's gameplay materials.
GAMEPLAY_KEY_NAME = "gameplay"


class GameplayUnavailable(RuntimeError):
    """
    This asset has no gameplay screenshots, so a phone screen cannot be filled.

    A REFUSAL RATHER THAN A FALLBACK, and the fallback is the thing being
    removed: letting the model's invented screen through is exactly what the
    operator ruled against. An asset whose creatives folder is empty must not
    silently go back to inventing.
    """


class ScreenWrongOrientation(RuntimeError):
    """
    The phone is held the wrong way round for this game.

    ENFORCED RATHER THAN HOPED FOR. The operator's rule is that Gin Rummy Super
    and Word Match 1v1 are both played with the phone HORIZONTAL, so a portrait
    phone in a scene is wrong about the product regardless of how good the
    photograph is. The charter asks for landscape; this is what happens when the
    model does not comply.

    Squashing a 2.17:1 screenshot into a portrait screen is specifically NOT the
    answer: it would distort real gameplay into something that never appears on
    anyone's phone, which is the same lie as an invented screen with extra
    steps. Stochastic, so it is worth re-rolling.
    """


class ScreenNotFound(RuntimeError):
    """
    The render carries no key-coloured screen region.

    Means the image model did not follow the direction -- it drew a phone with
    a picture on it, or no phone at all. Stochastic, so it is worth re-rolling
    rather than terminal; what it must never be is ignored, because ignoring it
    publishes the invented screen.
    """


class ScreenPartiallyKeyed(ScreenNotFound):
    """
    The render's key screen cannot be filled in one piece.

    A subclass of `ScreenNotFound` on purpose: the pipeline already refuses and
    re-rolls on that, and this is the same verdict -- the model did not give us
    one clean screen to place onto. Placing anyway is what published Oliver VIP
    items 517 and 518 with half a phone of purple beside a squeezed capture.
    """


#: Where a per-asset creative manifest lives, if it has one.
MANIFEST_DIR = (
    pathlib.Path(__file__).resolve().parents[1] / "config" / "assets" / "creatives"
)


class CaptionMissingRequiredText(ValueError):
    """
    A caption omits something the creative it is placed beside REQUIRES.

    THE CASE THAT CREATED THIS, operator 2026-09-20: "if you are using the refer
    a friend image there, you have to include in the text the actual referral
    link that shows in the image." The link is PRINTED IN THE PICTURE, so a post
    that carries the image without the link shows somebody a link they can read
    and cannot click.

    Refused rather than patched. Appending the link to a caption the operator
    already approved would publish words they did not read -- the same argument
    `generation/copy.py` makes about the AI disclosure.
    """


@dataclass(frozen=True)
class Creative:
    """
    One screen creative, with the description that makes a caption about it.

    `description` is the load-bearing field and it is why a manifest exists at
    all. A folder of PNGs tells a copywriter nothing: a caption written beside
    "Screenshot 2026-09-20 111243.png" is written blind, and would talk about
    earning money next to a picture of a loyalty tier. Every description in the
    shipped manifest was written by READING the image.
    """

    path: pathlib.Path
    shows: str
    description: str
    #: Strings the caption MUST contain when this creative is used.
    must_include: tuple[str, ...] = ()
    #: `offer` marks the single-offer tiles, which are for posts about one
    #: specific offer rather than about the product.
    category: str = "site"
    #: `phone`, `desktop`, or `any` -- some creatives are framed for one.
    surface: str = "any"

    @property
    def suits_surface(self) -> str:
        """
        The device this creative belongs on, from its own proportions.

        MEASURED, NOT ASSUMED, and the measurement is what makes it necessary:
        ClickBid's page sections run from 1.15:1 to 5.75:1 -- they are wide
        strips cut from a desktop layout. Contained on a portrait phone screen a
        4.94:1 strip is a legible-at-nothing sliver with black above and below
        it, which is a worse advertisement than no screen at all.

        So a wide creative asks for a WIDE surface: a laptop, or a phone held
        landscape. The offer tiles are 0.80-0.99 and suit a phone in the hand.
        An explicit `surface` in the manifest always wins -- the add-the-pass
        creative literally says "You're on a computer", which no ratio knows.
        """
        if self.surface != "any":
            return self.surface
        try:
            with Image.open(self.path) as image:
                ratio = image.width / image.height
        except OSError:
            return "any"
        return "desktop" if ratio >= 1.6 else "phone"

    def missing_from(self, caption: str | None) -> tuple[str, ...]:
        """Which required strings this caption does not carry."""
        text = caption or ""
        return tuple(item for item in self.must_include if item not in text)


def manifest_for(asset_slug: str) -> tuple[Creative, ...]:
    """
    The asset's creative manifest, or empty when it has none.

    Empty is a legitimate state: the two games have full-screen captures where
    the picture IS the description -- a gin rummy hand is a gin rummy hand --
    and no per-file copy guidance is needed. ClickBid's creatives are UI
    fragments whose meaning is not visible from a filename, so they have one.
    """
    import yaml

    path = MANIFEST_DIR / f"{asset_slug}.yaml"
    if not path.is_file():
        return ()
    parsed = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entries = parsed.get("creatives")
    if not isinstance(entries, list):
        return ()

    config = gameplay_config(asset_slug)
    root = config.directory if config else pathlib.Path(".")
    out: list[Creative] = []
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("file"):
            continue
        # A LISTED REFUSAL IS STILL A REFUSAL. `ac65b4c` established the rule on
        # the video side -- "a file listed WITHOUT a window is a recorded
        # rejection with its reason beside it; the refusal is written down
        # rather than expressed by absence" -- and the still manifest had no
        # equivalent, so the only way to exclude a screenshot was to leave it
        # out and hope nobody wondered why.
        #
        # That mattered on 2026-09-22: Gin Rummy Super's folder holds a paid
        # prize wheel and a video poker paytable carrying a "TOTAL BET"
        # control, both already refused on the video side, and both selectable
        # as stills. Writing them down is how the next person learns they were
        # considered; SKIPPING them here is what stops writing them down from
        # putting them back in the pool.
        if entry.get("rejected"):
            continue
        required = entry.get("must_include") or ()
        out.append(
            Creative(
                path=root / str(entry["file"]),
                shows=str(entry.get("shows") or ""),
                description=" ".join(str(entry.get("description") or "").split()),
                must_include=tuple(str(v) for v in required),
                category=str(entry.get("category") or "site"),
                surface=str(entry.get("surface") or parsed.get("surface_default") or "any"),
            )
        )
    return tuple(out)


def rejected_files(asset_slug: str) -> frozenset[str]:
    """
    The filenames this asset's manifest REFUSED, by name.

    Read by `screenshot_for`, which is the fallback path and therefore the one
    that can quietly undo a refusal: it reads the folder, and the folder is the
    operator's drop box. A manifest that shrinks -- a file renamed, an entry
    lost in a merge -- would put a refused screenshot back in the pool without
    anything being edited to say so.
    """
    import yaml

    path = MANIFEST_DIR / f"{asset_slug}.yaml"
    if not path.is_file():
        return frozenset()
    parsed = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entries = parsed.get("creatives")
    if not isinstance(entries, list):
        return frozenset()
    return frozenset(
        str(e["file"])
        for e in entries
        if isinstance(e, dict) and e.get("file") and e.get("rejected")
    )


def creative_for(content_item_id: int, asset_slug: str) -> Creative | None:
    """
    Which creative this post uses, deterministically. None without a manifest.

    Same seed rule as `screenshot_for` -- the same item always shows the same
    thing, so a regenerated post is the post that was approved.
    """
    entries = tuple(c for c in manifest_for(asset_slug) if c.path.is_file())
    if not entries:
        return None
    seed = int.from_bytes(
        hashlib.sha256(f"{asset_slug}:creative:{content_item_id}".encode()).digest()[
            :8
        ],
        "big",
    )
    return entries[seed % len(entries)]


@dataclass(frozen=True)
class GameplayConfig:
    """One asset's gameplay materials, as its record declares them."""

    #: Where the screenshots live, relative to the repository root.
    directory: pathlib.Path
    #: How the phone is held when this game is played. `any` for a product that
    #: is legitimately used both ways.
    orientation: str
    #: `fill` for a full-screen capture, `contain` for a UI fragment.
    fit: str = "fill"
    #: Reviewed SEGMENTS: `(file, from, to, shows)` for each approved stretch.
    #:
    #: SEGMENTS RATHER THAN FILES, since the operator's note that the footage
    #: can be edited: "you can edit, split and clip these video to create more
    #: videos from short clips of them". An 88-second tutorial is not one post,
    #: it is several -- melds, then deadwood, then the undercut -- and keying
    #: the review by file allowed only one of them.
    #:
    #: A file with no segment has not been approved and is not used, which is
    #: what keeps the two paid prize wheels out. A file with several is edited
    #: into several posts.
    video_segments: tuple["VideoSegment", ...] = ()

    def segments_for(self, recording: pathlib.Path) -> tuple["VideoSegment", ...]:
        """Every approved segment cut from one recording."""
        return tuple(s for s in self.video_segments if s.file == recording.name)

    def window_for(self, recording: pathlib.Path) -> tuple[float, float] | None:
        """
        The FIRST approved window of a recording, or None.

        Kept for the phone-placement path, which needs somewhere safe inside a
        file rather than a specific editorial moment: a screen glimpsed in a
        hand is not the post's argument, so which approved stretch it plays is
        not a decision worth making per item.
        """
        found = self.segments_for(recording)
        return (found[0].start, found[0].end) if found else None

    @property
    def phone_orientation(self) -> str | None:
        """
        How this product's PHONE is held: `landscape`, `portrait`, or None.

        THREE-WAY, and each value is a fact about a different product. Operator,
        2026-09-20: "unlike gin rummy super and word match which use the phone
        horizontally in image posts and videos/reels/stories, click bid always
        uses the phone in vertical."

        So a vertical phone is wrong for the games and a horizontal one is wrong
        for ClickBid -- both are refusals, in opposite directions, and a single
        "landscape or nothing" flag could not express the second. None means the
        asset states no rule, which is not the same as stating that either way
        is fine.

        It is about the PHONE. A laptop screen is landscape because laptops are,
        and that is resolved per creative rather than here -- see
        `required_orientation`.
        """
        value = self.orientation.strip().lower()
        if value in ("landscape", "horizontal"):
            return "landscape"
        if value in ("portrait", "vertical"):
            return "portrait"
        return None

    def required_orientation(self, surface: str = "phone") -> str | None:
        """
        The shape the screen in THIS scene must be, for this creative's surface.

        A desktop or laptop screen is landscape whatever the product's phone
        rule says -- ClickBid's page sections are 5.75:1 strips cut from a
        desktop layout, and requiring a portrait screen for one would refuse the
        only surface it fits. The phone rule applies to phones.
        """
        if surface == "desktop":
            return "landscape"
        return self.phone_orientation

    @property
    def is_landscape(self) -> bool:
        return self.orientation.strip().lower() in ("landscape", "horizontal")


def gameplay_config(asset_slug: str) -> GameplayConfig | None:
    """
    The asset's `gameplay:` block, or None when it declares none.

    Declared in the asset record rather than derived from the slug because the
    operator's folder names are not slugs -- "Gin Rummy Super" and "word match"
    -- and a mapping in code would be a second place the truth lives. An asset
    with no block is one where no phone-in-hand rule applies, which is the
    correct state for a brand with no game.
    """
    try:
        record = compliance.load_asset_record(asset_slug)
    except Exception:  # noqa: BLE001 -- a missing record is "not configured"
        return None
    block = record.get(GAMEPLAY_KEY_NAME) if isinstance(record, dict) else None
    if not isinstance(block, dict):
        return None
    directory = block.get("screenshots_dir")
    if not directory:
        return None
    root = pathlib.Path(__file__).resolve().parents[1]
    return GameplayConfig(
        directory=root / str(directory),
        orientation=str(block.get("orientation") or "landscape"),
        fit=str(block.get("fit") or "fill"),
        video_segments=_segments(block.get("video")),
    )


@dataclasses.dataclass(frozen=True)
class VideoSegment:
    """One approved stretch of one recording, and what it shows."""

    file: str
    start: float
    end: float
    shows: str = ""

    @property
    def seconds(self) -> float:
        return self.end - self.start

    @property
    def key(self) -> str:
        """A stable name for this segment, for seeding and for logs."""
        return f"{self.file}@{self.start:g}-{self.end:g}"


def _segments(block: Any) -> tuple[VideoSegment, ...]:
    """
    `video: [{file, usable_from, usable_to}, ...]` as `{name: (from, to)}`.

    BOTH ENDS REQUIRED, and an entry missing either is DROPPED rather than
    half-read. A window with one end is a range somebody started writing, and
    reading it as "from there to the end of the file" would publish the part
    they had not got to yet -- which is the exact material a window exists to
    keep out. Dropping it means the recording stays unreviewed, which refuses.

    An entry with no window at all is legitimate and common: it is how a
    REJECTED recording is recorded, with the reason beside it in the yaml, so
    the rejection is written down rather than expressed by absence.
    """
    if not isinstance(block, list):
        return ()
    out: list[VideoSegment] = []
    for entry in block:
        if not isinstance(entry, dict) or not entry.get("file"):
            continue
        name = str(entry["file"])
        shows = " ".join(str(entry.get("shows") or "").split())
        # `segments:` is the edited form -- several stretches of one file. A
        # bare `usable_from`/`usable_to` on the entry stays valid and means the
        # whole approval is one segment, so a single-clip review does not have
        # to be written as a list of one.
        raw = entry.get("segments")
        candidates = raw if isinstance(raw, list) else [entry]
        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            start, end = candidate.get("usable_from"), candidate.get("usable_to")
            if start is None or end is None:
                continue
            start, end = float(start), float(end)
            if end <= start:
                continue
            out.append(
                VideoSegment(
                    file=name,
                    start=start,
                    end=end,
                    shows=" ".join(str(candidate.get("shows") or shows).split()),
                )
            )
    return tuple(out)


#: Phrasings that mean "this scene has a chroma-key screen in it".
#:
#: The art-direction charter tells the Art Director to do TWO things for a
#: gameplay scene -- "Set `shows_gameplay: true` and describe the phone's screen
#: as A FLAT, EVENLY LIT MAGENTA FIELD WITH NOTHING ON IT" -- and they were
#: coupled only in that sentence. On 2026-09-22 the model did the second and
#: not the first for four consecutive ginrummysuper stills, and because
#: `place_gameplay` runs on the FLAG, the key was never filled. Item 88 reached
#: Instagram and Facebook showing a blank magenta rectangle where the game
#: should be, and every gate passed it: `vision_qa` has no idea that a flat
#: magenta screen is wrong.
_KEY_PHRASES: tuple[str, ...] = (
    "magenta field",
    "magenta screen",
    "magenta rectangle",
    "screen is a flat, evenly lit magenta",
    "flat magenta",
    "evenly lit magenta",
)


def prompt_directs_the_key(scene_prompt: str | None) -> bool:
    """
    Does this scene prompt describe the chroma-key screen?

    Used to reconcile the prompt with `shows_gameplay`, which the charter
    couples and the schema does not. Deliberately a PHRASE list rather than a
    bare "magenta" test: magenta is a legitimate colour for a sweater, a neon
    sign or a flower, and a scene that merely mentions it is not a scene with a
    key in it. Every phrase here pairs the colour with the screen.
    """
    low = " ".join(str(scene_prompt or "").lower().split())
    return any(phrase in low for phrase in _KEY_PHRASES)


#: Words that put a device with a VISIBLE SCREEN in the scene.
#:
#: The third case, and the one nothing checked until 2026-09-23. The existing
#: reconciliation handles "the prompt describes the key but the flag is false"
#: (repair) and "the flag is true but no key is described" (log). It never
#: asked the question that actually shipped bad posts: THE BRIEF PUTS A PHONE
#: IN SHOT AND DIRECTS NO KEY AT ALL. There is nothing to reconcile, so it
#: passed silently, and whatever the model drew on that screen was published.
#:
#: Three live examples, all word-match, all found by reading queued briefs:
#: item 86 published to both channels with "a deep charcoal game interface with
#: one row of five large cream tiles" -- an invented UI; item 85 was queued with
#: "five flat rounded charcoal tiles ... spelling STORM"; item 82 was queued
#: with "the screen is an even flat pale field with nothing on it", which is a
#: BLANK phone, the operator's original complaint.
_DEVICE_WORDS: tuple[str, ...] = (
    "phone",
    "smartphone",
    "handset",
    "tablet",
    "laptop",
)

#: Phrases that put the device in shot with NO screen facing camera. A phone
#: lying face down legitimately shows no screen, and refusing that brief would
#: cost a re-roll to enforce a rule it does not break.
_SCREEN_HIDDEN_PHRASES: tuple[str, ...] = (
    "face down",
    "face-down",
    "screen down",
    "screen-down",
    "facedown",
)


def prompt_shows_a_device(scene_prompt: str | None) -> bool:
    """
    Does this scene put a device with a visible screen in front of the camera?

    Used to catch the brief that describes a phone and directs no key, which is
    how an INVENTED or BLANK screen reaches a feed. Deliberately a device test
    rather than a screen-content test: item 85 never used the word "screen" at
    all -- it described "the glass" and then the tiles on it -- so anything
    keyed on the word would have missed the very case it was written for.

    A device that is explicitly face down is not one of these: its screen is
    not in shot, so there is nothing to place and nothing to invent.
    """
    low = " ".join(str(scene_prompt or "").lower().split())
    if not any(word in low for word in _DEVICE_WORDS):
        return False
    return not any(phrase in low for phrase in _SCREEN_HIDDEN_PHRASES)


def screenshots_for(asset_slug: str) -> tuple[pathlib.Path, ...]:
    """
    Every gameplay screenshot this asset has, sorted for determinism.

    AN EMPTY DIRECTORY RAISES. It is the difference between "this asset does not
    show gameplay" (no block, handled above by returning None) and "this asset
    shows gameplay and has none to show", which is a configuration gap that must
    be visible rather than a quiet return to invented screens.
    """
    config = gameplay_config(asset_slug)
    if config is None:
        raise GameplayUnavailable(
            f"asset {asset_slug!r} declares no `gameplay.screenshots_dir`, so "
            f"there is nothing to put on a phone screen. Add the block, or do "
            f"not direct a scene with the game visible."
        )
    if not config.directory.is_dir():
        raise GameplayUnavailable(
            f"{config.directory} does not exist. {asset_slug!r} declares "
            f"gameplay screenshots that are not there."
        )
    shots = tuple(
        sorted(
            path
            for path in config.directory.iterdir()
            if path.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")
        )
    )
    if not shots:
        raise GameplayUnavailable(
            f"{config.directory} holds no screenshots. Until the operator adds "
            f"gameplay captures, a scene showing this game's screen cannot be "
            f"made honestly -- and inventing one is the thing this module "
            f"exists to stop."
        )
    return shots


def screenshot_for(content_item_id: int, asset_slug: str) -> pathlib.Path:
    """
    Which screenshot this post uses. Same item, same shot, always.

    Seeded through SHA-256 for `letter_sets.letter_set_for`'s reason: `hash()`
    is randomised per process, so a regenerated item would show a different
    moment of the game than the one that was approved.
    """
    # A REFUSAL IN THE MANIFEST BINDS THIS PATH TOO (2026-09-22).
    #
    # This function reads the FOLDER, and `creative_for` reads the manifest, so
    # for a while they disagreed about what was publishable: Gin Rummy Super's
    # folder holds a paid prize wheel and a video poker paytable with a "TOTAL
    # BET" control -- both already refused on the video side by ac65b4c -- and
    # both were selectable here at roughly 13% and 12% of items.
    #
    # The manifest now excludes them, and `pipeline` prefers `creative_for`, so
    # in the normal case this branch never runs for those assets. It is guarded
    # anyway because "never runs" is a property of today's call graph, not of
    # this function, and the failure it would produce -- a casino surface on a
    # card game's feed -- is not one to leave resting on a caller's preference.
    refused = rejected_files(asset_slug)
    shots = tuple(p for p in screenshots_for(asset_slug) if p.name not in refused)
    if not shots:
        raise GameplayUnavailable(
            f"every screenshot {asset_slug!r} has is refused by its creatives "
            f"manifest, so there is nothing publishable to put on a phone "
            f"screen. Approve one in "
            f"config/assets/creatives/{asset_slug}.yaml, or do not direct a "
            f"scene with the game visible."
        )
    seed = int.from_bytes(
        hashlib.sha256(f"{asset_slug}:{content_item_id}".encode()).digest()[:8],
        "big",
    )
    return shots[seed % len(shots)]


def _key_mask(pixels: np.ndarray) -> np.ndarray:
    """
    Boolean mask of pixels that are the key colour under ANY lighting.

    Three tests, and each one is doing separate work: red and blue both well
    above green (it is magenta, not a neutral), red and blue close together (it
    is magenta, not a violet or a pink), and both bright (it is a lit screen,
    not a dark purple object in shadow). See `_MIN_KEY_SPREAD` for what a
    distance test got wrong.
    """
    channels = pixels.astype(np.int32)
    red, green, blue = channels[:, :, 0], channels[:, :, 1], channels[:, :, 2]
    return (
        (np.minimum(red, blue) - green >= _MIN_KEY_SPREAD)
        & (np.abs(red - blue) <= _MAX_KEY_IMBALANCE)
        & (np.minimum(red, blue) >= _MIN_KEY_LEVEL)
    )


def _largest_region(mask: np.ndarray) -> np.ndarray:
    """
    The biggest connected run of key pixels, and only it.

    A generated scene can carry stray key-ish pixels -- a colour fringe on a
    bright edge, a reflection of the screen in a table. Taking the whole mask
    would stretch the warp to include them and skew the screen's corners, which
    is a subtler failure than not finding the screen at all: the screenshot
    would land, slightly wrong, and look like a mistake nobody made on purpose.
    """
    from scipy import ndimage

    labelled, count = ndimage.label(mask)
    if count == 0:
        return mask
    sizes = ndimage.sum(mask, labelled, range(1, count + 1))
    largest = labelled == (int(np.argmax(sizes)) + 1)

    # GROWN BY A FEW PIXELS. The key's outer rim is antialiased against the
    # phone's bezel, so those pixels are half magenta and fail the chroma test
    # -- and `np.where` then leaves them untouched, drawing a magenta HAIRLINE
    # around the finished screen. Dilating covers the rim with placed content;
    # the cost is the creative bleeding a pixel or two onto the bezel, which is
    # invisible, against a fringe that is not.
    # HOLES ARE SCREEN. A specular highlight on a rendered screen washes toward
    # white and stops being saturated enough to key, leaving a blank island in
    # the middle of the region -- which would be left as raw magenta-ish pixels
    # in the finished image. Anything fully enclosed by screen IS screen, so it
    # is filled rather than tested.
    return ndimage.binary_dilation(
        ndimage.binary_fill_holes(largest), iterations=_RIM_DILATION
    )


def _corners(mask: np.ndarray) -> list[tuple[float, float]]:
    """
    The quad's four corners as (top-left, top-right, bottom-right, bottom-left).

    THE ORDER IS THE WHOLE JOB, because it is what decides whether the
    screenshot lands the right way up. Map the screenshot's top-left to the
    screen's top-right and the gameplay comes out MIRRORED -- a picture of a
    game that does not exist, which is worse than the invented screen this
    module replaces, because it looks real.

    Candidates come from the extremes of x+y and x-y: for a rectangle seen in
    perspective the corner nearest the origin minimises x+y, the opposite one
    maximises it, and the other two are the extremes of x-y. That is cheap and
    needs no geometry library.

    BUT THOSE LABELS ARE ONLY RELIABLE NEAR AXIS-ALIGNED. A phone tilted far
    enough -- and a hand holding one always tilts it -- can put the visually
    top-right corner at the minimum of x+y, and the naive labelling then hands
    back a rotated or reflected ordering. So the four points are RE-SORTED by
    angle around their own centroid, which fixes the winding regardless of
    rotation, and the list is then rotated to start at the point nearest the
    frame's top-left. Winding plus a known start is a unique, unflippable
    ordering.
    """
    ys, xs = np.nonzero(mask)
    total, diff = xs + ys, xs - ys
    candidates = [
        (float(xs[total.argmin()]), float(ys[total.argmin()])),
        (float(xs[diff.argmax()]), float(ys[diff.argmax()])),
        (float(xs[total.argmax()]), float(ys[total.argmax()])),
        (float(xs[diff.argmin()]), float(ys[diff.argmin()])),
    ]

    centre_x = sum(x for x, _ in candidates) / 4.0
    centre_y = sum(y for _, y in candidates) / 4.0
    # Image coordinates put y DOWNWARD, so increasing atan2 walks the points
    # clockwise as a viewer sees them -- which is the TL, TR, BR, BL order once
    # the start is pinned below.
    ordered = sorted(
        candidates,
        key=lambda point: np.arctan2(point[1] - centre_y, point[0] - centre_x),
    )
    start = min(
        range(4), key=lambda i: ordered[i][0] + ordered[i][1]
    )
    return ordered[start:] + ordered[:start]


def _is_landscape(corners: list[tuple[float, float]]) -> bool:
    """
    Is this screen wider than it is tall, along its OWN axes?

    Measured edge-to-edge rather than from the bounding box, because a tilted
    landscape phone has a nearly square bounding box and would read as portrait
    from it. The top edge and the left edge are the quad's own width and height.
    """
    top = np.hypot(corners[1][0] - corners[0][0], corners[1][1] - corners[0][1])
    left = np.hypot(corners[3][0] - corners[0][0], corners[3][1] - corners[0][1])
    return top >= left


def _perspective_coefficients(
    destination: list[tuple[float, float]],
    source: list[tuple[float, float]],
) -> list[float]:
    """
    The eight coefficients Pillow's PERSPECTIVE transform wants.

    Pillow maps OUTPUT pixels back to INPUT pixels, so the system is solved in
    that direction -- destination corners against source corners. Getting this
    backwards produces a warp that is visibly almost right, which is worse than
    one that is obviously wrong.
    """
    matrix = []
    for (x, y), (u, v) in zip(destination, source):
        matrix.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        matrix.append([0, 0, 0, x, y, 1, -v * x, -v * y])
    return list(
        np.linalg.solve(
            np.array(matrix, dtype=float),
            np.array(source, dtype=float).reshape(8),
        )
    )


def _quad_aspect(corners: list[tuple[float, float]]) -> float:
    """The screen's own width-to-height ratio, along its own edges."""
    top = np.hypot(corners[1][0] - corners[0][0], corners[1][1] - corners[0][1])
    left = np.hypot(corners[3][0] - corners[0][0], corners[3][1] - corners[0][1])
    return float(top / left) if left else 1.0


def _contained(shot: Image.Image, *, aspect: float) -> Image.Image:
    """
    Letterbox `shot` onto a ground of its own colour, at the screen's aspect.

    The ground is sampled from the creative's top-left pixel rather than set to
    black: ClickBid's sections are cut from a near-black page, and padding with
    that exact value makes the fragment read as part of a page instead of as a
    picture pasted onto a screen.
    """
    if aspect <= 0:
        return shot
    width, height = shot.size
    if width / height > aspect:
        canvas_size = (width, max(1, int(round(width / aspect))))
    else:
        canvas_size = (max(1, int(round(height * aspect))), height)
    canvas = Image.new("RGB", canvas_size, shot.getpixel((0, 0)))
    canvas.paste(
        shot,
        ((canvas_size[0] - width) // 2, (canvas_size[1] - height) // 2),
    )
    return canvas


#: How far a FRONT-ON screen's shape may differ from the capture's before
#: `fill` stops warping corner to corner and keeps the capture's own shape.
#:
#: Operator, 2026-09-29: "not distorted". Corner-to-corner warping is CORRECT
#: under perspective -- a tilted phone's screen really is narrower on camera, and
#: stretching the capture into it is what a photograph of that phone would show.
#: It is only a distortion when the screen faces the camera and its shape still
#: disagrees with the capture's, i.e. the model drew a phone of the wrong
#: proportions. 6% is under what the eye reads as squashed on a phone screen.
_ASPECT_TOLERANCE = 0.06

#: Opposite edges within this ratio of each other = the screen faces the camera.
_FRONTAL_EDGE_RATIO = 0.08

#: Beyond this mismatch a centre crop would cut away game UI, so the capture is
#: letterboxed on its own ground colour instead (`_contained`).
_MAX_COVER_CROP = 0.20


def _edge_lengths(corners: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    """Top, right, bottom, left edge lengths of a TL, TR, BR, BL quad."""
    def length(a: int, b: int) -> float:
        return float(np.hypot(corners[b][0] - corners[a][0], corners[b][1] - corners[a][1]))
    return length(0, 1), length(1, 2), length(3, 2), length(0, 3)


def aspect_safe(shot: Image.Image, corners: list[tuple[float, float]]) -> Image.Image:
    """
    The capture, shaped so a `fill` placement cannot squash or stretch it.

    Returns `shot` untouched when the screen is seen in perspective (warping is
    then the correct geometry) or when its front-on shape already matches. For
    a front-on screen of the wrong proportions it centre-crops to the screen's
    shape when that loses little, and letterboxes when a crop would cut the UI.
    Never raises: a shaping step must not abort the placement it serves.
    """
    try:
        top, right, bottom, left = _edge_lengths(corners)
        if min(top, right, bottom, left) <= 0:
            return shot
        frontal = (
            abs(top - bottom) / max(top, bottom) <= _FRONTAL_EDGE_RATIO
            and abs(left - right) / max(left, right) <= _FRONTAL_EDGE_RATIO
        )
        if not frontal:
            return shot
        target = ((top + bottom) / 2) / ((left + right) / 2)
        source = shot.width / shot.height
        mismatch = abs(source / target - 1.0)
        if mismatch <= _ASPECT_TOLERANCE:
            return shot
        if mismatch > _MAX_COVER_CROP:
            # NOT A LETTERBOX, measured rather than reasoned (2026-09-29): run
            # on Word Match item 103, the first "screen" found was a pink
            # reflection in a pair of glasses -- small, tall, front-on -- and a
            # letterbox squeezed the game into a sliver in a black phone. A
            # mismatch this large is far likelier to be a bad measurement than a
            # badly drawn phone, so the capture is warped corner to corner as
            # before, and the frame checks downstream judge the result.
            return shot
        if source > target:
            new_w = max(1, int(round(shot.height * target)))
            x0 = (shot.width - new_w) // 2
            return shot.crop((x0, 0, x0 + new_w, shot.height))
        new_h = max(1, int(round(shot.width / target)))
        y0 = (shot.height - new_h) // 2
        return shot.crop((0, y0, shot.width, y0 + new_h))
    except Exception:  # noqa: BLE001 -- see the docstring
        return shot


#: The relaxed spread `unfilled_screen_fraction` uses, and ONLY it.
#:
#: Set from the corpus, not from one defect: 98 stored artifacts were scanned at
#: 25, 30, 35 and 40 on 2026-09-26, the same 14 defective ones were found at
#: every threshold, and the other 84 -- correctly placed Gin Rummy and Word
#: Match posts, and 21 ClickBid posts built from real screenshots -- were
#: flagged at none. 35 sits as high as that evidence allows while clearing the
#: faintest real defect, which measured 41.
_UNFILLED_SPREAD = 35

#: The hue floor, as the integer ratio `60*(R-G) >= num*(B-G)` (hue >= 240 + num).
#:
#: 2026-11-22: the relaxed colour test (spread + |R-B| <= 70) also accepts BLUE-
#: leaning purples, and Gin Rummy Super's game-look templates are built on them:
#: the option panels of `this_or_that`, `room_ladder`, `two_option` and
#: `rule_card` measure hue 269-277 deg. 23 correctly rendered GRS posts were
#: declined as 'unfilled screens' in three weeks (variant 995 was a clean image).
#: The key is 300 deg; the defects that actually shipped measure 293 (Word Match,
#: published) and 311 (the faintest in the corpus). 286 sits between, and pinks
#: with R >= B (hue 300-360) are untouched by construction.
_UNFILLED_HUE_FLOOR_NUM = 46

#: How uniform a region must be to count as an UNFILLED screen, as the standard
#: deviation of its grey level.
#:
#: THIS IS WHAT MAKES THE RELAXED SPREAD SAFE. An unfilled key is a flat field:
#: the shipped examples measure 10-23 here. The thing `_MIN_KEY_SPREAD` refuses
#: to admit -- the game's own UI purple, a purple cushion, branded artwork --
#: is textured by anything real: pattern, print, fabric weave, or the gameplay
#: that was correctly pasted into the screen. So detection can relax the colour
#: test as long as it keeps the flatness test, which is exactly the separation
#: placement cannot make (it has to decide BEFORE anything is pasted, when the
#: screen is legitimately flat).
#:
#: AN ENGINEERING DEFAULT, and the asymmetry in the evidence behind it should be
#: stated. The LOW side is measured: the shipped unfilled screens sit at 0-24.
#: The HIGH side is not -- no artifact in this corpus contains the purple
#: cushion the placement guard warns about, so there is no measured figure for
#: what a real branded surface scores. 30 clears every observed defect with room
#: and rejects structured detail in synthetic tests. When a false positive
#: appears on a real post, THAT is the observation that should move it, not a
#: guess made here.
#:
#: In practice the colour test does most of the work on correctly placed posts:
#: once real gameplay is composited in, the magenta is gone and there is no
#: candidate region to measure at all.
_UNFILLED_MAX_STDDEV = 30.0

#: Between this deviation and `_UNFILLED_MAX_STDDEV`, a region must ALSO be
#: nearly solid key colour to count as an unfilled screen.
#:
#: MEASURED 2026-09-29, and it is the operator's own footage that forced it:
#: Word Match's UI -- a pink gingham table, pink letter tiles -- scored as an
#: "unfilled screen" in 42% of frames of a clip that was nothing BUT the
#: operator's recording, at deviations of 24.4 and 29.2. That would have had
#: the maintainer decline correct Word Match videos. What separates them is how
#: much of the region is actually key-hued: 0.72-0.76 for the game's UI (text,
#: tile edges, gingham lines break it up) against 0.75-0.97 for item 103's
#: real unfilled screens -- whose deviations, the decisive part, were 4.8-10.7.
#: So a FLAT region (<= 15) is a hole whatever its fill, and a textured one
#: (15-30) is a hole only if it is almost solid key.
_UNFILLED_TEXTURED_STDDEV = 15.0
_UNFILLED_MIN_KEYFILL = 0.85

#: The key fill below which NO region is a hole, flat or not (2026-11-22).
#:
#: A 1-pixel highlight line on a Gin Rummy Super panel border, dilated by
#: `_RIM_DILATION`, filled a region just over `MIN_SCREEN_FRACTION` (0.0043) at
#: deviation 0.2 -- 'flat', so the rule above never looked at its fill, which was
#: 0.14. Real unfilled screens measure 0.75-0.97 (item 103). A screen is an area
#: of key colour; a line the dilation inflated is not.
_UNFILLED_MIN_ANY_KEYFILL = 0.5


def unfilled_screen_fraction(image: "Image.Image | np.ndarray") -> float:
    """
    How much of this FINISHED artifact is a flat, key-hued, screen-sized field.

    Returns 0.0 when there is none. Never raises on odd input.

    WHY THIS IS NOT `_key_mask`, and must never be used in its place. This
    judges an artifact that is already made; `_key_mask` decides where to PASTE
    gameplay. The costs of being wrong are not comparable -- a false positive
    here sends a post for review, a false positive there prints a card game on a
    sofa cushion -- so this one may relax the colour test and pay for it with a
    flatness test, and `_MIN_KEY_SPREAD` may not.

    WHAT IT CATCHES that the strict mask did not. Reels reached live accounts
    twice showing a flat pink phone screen: the key was present with its hue
    intact, at a spread of 41-67 against the placement floor of 80. Placement
    read those clips as "a shot with no phone in it" and skipped them, and the
    health check, which used the same mask, saw a clean frame.
    """
    try:
        pixels = np.asarray(
            image.convert("RGB") if hasattr(image, "convert") else image
        ).astype(np.int32)
        if pixels.ndim != 3 or pixels.shape[2] < 3:
            return 0.0
        red, green, blue = pixels[:, :, 0], pixels[:, :, 1], pixels[:, :, 2]
        candidate = (
            (np.minimum(red, blue) - green >= _UNFILLED_SPREAD)
            & (np.abs(red - blue) <= _MAX_KEY_IMBALANCE)
            & (np.minimum(red, blue) >= _MIN_KEY_LEVEL)
            & (60 * (red - green) >= _UNFILLED_HUE_FLOOR_NUM * (blue - green))
        )
        if not candidate.any():
            return 0.0
        region = _largest_region(candidate)
        fraction = float(region.mean())
        if fraction < MIN_SCREEN_FRACTION:
            return 0.0
        # MEASURED OVER THE KEY PIXELS, not the region. `_largest_region`
        # fills holes and dilates by `_RIM_DILATION` so the antialiased edge is
        # covered for compositing -- correct there, and here it drags the dark
        # room around the phone into the sample. On a synthetic screen against a
        # dim wall that alone put the deviation at 30.9 and hid the defect.
        screen = region & candidate
        if not screen.any():
            return 0.0
        if float(screen.sum()) / float(region.sum()) < _UNFILLED_MIN_ANY_KEYFILL:
            return 0.0  # an inflated line or edge, not an area -- see the constant
        grey = pixels.mean(axis=2)
        deviation = float(grey[screen].std())
        if deviation > _UNFILLED_MAX_STDDEV:
            # Key-hued and screen-sized, but textured -- so something is ON it.
            # That is a placed screen or a patterned surface, not a hole.
            return 0.0
        if (
            deviation > _UNFILLED_TEXTURED_STDDEV
            and float(screen.sum()) / float(region.sum()) < _UNFILLED_MIN_KEYFILL
        ):
            # Somewhat textured AND broken up: real pink UI, not a hole. See
            # `_UNFILLED_MIN_KEYFILL` for the measurement.
            return 0.0
        return fraction
    except Exception:  # noqa: BLE001 -- a detector must not break its caller
        return 0.0


def has_key_screen(scene_path: str | pathlib.Path) -> bool:
    """
    Does this render carry a key-coloured screen big enough to place onto?

    THE SAME TEST `place_gameplay` MAKES, asked before committing to a lane
    instead of after. It exists so the PIXELS decide whether a scene has a
    gameplay screen in it, rather than a boolean somebody remembered to set.

    WHY THAT MATTERS (2026-09-22). `shows_gameplay` and the scene description
    were coupled only in a sentence of the art-direction charter -- "Set
    `shows_gameplay: true` AND describe the phone's screen as A FLAT, EVENLY
    LIT MAGENTA FIELD WITH NOTHING ON IT". The Art Director did the second and
    not the first across seven items. `place_gameplay` runs on the flag, so the
    key was never filled: item 88 published to Instagram and Facebook showing a
    blank magenta rectangle, and item 91 was a six-shot video in which every
    single shot was one.

    `f78441c` and `29b18e0` reconcile the flag against the prompt TEXT, which
    closes the cases seen so far. This closes the class: a paraphrase those
    phrase lists do not carry still leaves a magenta screen in the render, and
    this function looks at the render.

    Returns False on an unreadable file rather than raising. A detector that
    can abort the variant it is checking would be a worse failure than the one
    it detects -- the caller falls back to the flag, which is where it was.
    """
    try:
        scene = Image.open(scene_path).convert("RGB")
    except Exception:  # noqa: BLE001 - see the docstring
        return False
    mask = _largest_region(_key_mask(np.asarray(scene)))
    return bool(mask.sum() >= MIN_SCREEN_FRACTION * mask.size)



#: Where `place_gameplay` leaves the screen's box for a later step to read.
#:
#: A SIDECAR RATHER THAN A RETURN VALUE, and the reason is the shape of the
#: pipeline rather than taste. Placement hands the next step a PATH, and so does
#: every step after it -- the composite reads a file, the gates read a file, the
#: signer reads a file. Threading a quad through that chain would mean changing
#: four signatures to carry a fact only the last one needs, and every caller in
#: between would have to remember to pass it on. A file beside the file travels
#: with it for free.
SCREEN_BOX_SUFFIX = ".screen.json"


def screen_box_path(image_path: "str | pathlib.Path") -> pathlib.Path:
    """Where the screen box for `image_path` lives."""
    p = pathlib.Path(image_path)
    return p.with_name(p.name + SCREEN_BOX_SUFFIX)


def write_screen_box(
    image_path: "str | pathlib.Path", box: "tuple[float, float, float, float]"
) -> None:
    """
    Record the screen's box as FRACTIONS of the image, not pixels.

    Fractions because the next step resizes and centre-crops (`_cover`), so a
    pixel box would be wrong the moment the picture changed size -- and wrong
    quietly, which is worse than missing.
    """
    import json

    try:
        screen_box_path(image_path).write_text(
            json.dumps({"box": list(box)}), encoding="utf-8"
        )
    except OSError:
        # A missing sidecar means "place the text as before". Failing the render
        # because a hint could not be written would be the tail wagging the dog.
        pass


def read_screen_box(
    image_path: "str | pathlib.Path",
) -> "tuple[float, float, float, float] | None":
    """The recorded box for this image, or None."""
    import json

    try:
        raw = json.loads(screen_box_path(image_path).read_text(encoding="utf-8"))
        box = tuple(float(v) for v in raw["box"])
        return box if len(box) == 4 else None
    except Exception:  # noqa: BLE001 -- an unreadable hint is no hint
        return None


def _relaxed_key_mask(pixels: "np.ndarray") -> "np.ndarray":
    """
    Key HUE at the relaxed spread: magenta, lavender, a dimmer or paler key.

    Never a placement decision on its own -- see `screen_region` and
    `unfilled_screen_fraction` for what each pairs it with.
    """
    channels = pixels.astype(np.int32)
    red, green, blue = channels[:, :, 0], channels[:, :, 1], channels[:, :, 2]
    return (
        (np.minimum(red, blue) - green >= _UNFILLED_SPREAD)
        & (np.abs(red - blue) <= _MAX_KEY_IMBALANCE)
        & (np.minimum(red, blue) >= _MIN_KEY_LEVEL)
    )


#: The leftover check's extra reach into a DIM key: a screen the model lit as if
#: in shadow. Measured on a real refused render (item 257, variant 331): its key
#: sat at (158, 43, 112) -- hue intact, but min(r, b) = 112 is under
#: `_MIN_KEY_LEVEL`, so only a bright sliver was found and filled. The tighter
#: imbalance keeps Gin Rummy Super's brand purple #7402A7 (r-b = 51) out.
_DIM_KEY_LEVEL = 90
_DIM_KEY_IMBALANCE = 50


def _leftover_key_mask(pixels: "np.ndarray") -> "np.ndarray":
    """
    Anything that could be unplaced key: relaxed key, or the same hue dimmer.

    For the leftover CHECK only, never for placement -- a false positive here
    costs a re-roll, one there pastes a card game onto a purple cushion.
    """
    channels = pixels.astype(np.int32)
    red, green, blue = channels[:, :, 0], channels[:, :, 1], channels[:, :, 2]
    dim = (
        (np.minimum(red, blue) - green >= _UNFILLED_SPREAD)
        & (np.abs(red - blue) <= _DIM_KEY_IMBALANCE)
        & (np.minimum(red, blue) >= _DIM_KEY_LEVEL)
    )
    return _relaxed_key_mask(pixels) | dim


def _grow_into_key_shades(region: "np.ndarray", relaxed: "np.ndarray") -> "np.ndarray":
    """
    The strict region plus every relaxed-key run TOUCHING it.

    Oliver VIP item 517: the model rendered half the screen magenta and half a
    paler lavender. The strict mask found the magenta half, the corners were
    fitted to it, and the capture was squeezed into it with lavender beside.
    A paler run joined to the strict screen is the same screen. A paler run
    elsewhere -- a cushion across the room -- does not touch it and is not
    taken, which is the guard `_MIN_KEY_SPREAD` exists for.
    """
    from scipy import ndimage

    labelled, count = ndimage.label(relaxed | region)
    if count == 0:
        return region
    touching = np.unique(labelled[region])
    grown = np.isin(labelled, touching[touching > 0])
    return ndimage.binary_dilation(
        ndimage.binary_fill_holes(grown), iterations=_RIM_DILATION
    )


def _quad_mask(shape: tuple[int, ...], corners: list[tuple[float, float]]) -> "np.ndarray":
    area = Image.new("L", (shape[1], shape[0]), 0)
    ImageDraw.Draw(area).polygon([tuple(c) for c in corners], fill=255)
    return np.asarray(area) > 0


def _require_whole_screen(
    pixels: "np.ndarray", mask: "np.ndarray", corners: list[tuple[float, float]]
) -> None:
    """
    Refuse a render whose key cannot be placed in ONE piece.

    Two failures, both shipped on Oliver VIP's page before this existed:

    * key left OVER. Item 518: a glare band split the screen, one piece was
      filled and the other stayed magenta. Any key-hued run near the phone that
      the placement will not cover is a hole that would publish.
    * a region that is not screen-SHAPED. Corners fitted to a torn piece warp
      the capture into a shape no phone has.

    Looked at on the RENDER, before anything is pasted -- afterwards the
    capture's own purple UI is indistinguishable from leftover key.
    """
    region_px = float(mask.sum())
    quad = _quad_mask(mask.shape, corners)
    if quad.sum() and float((mask & quad).sum()) / float(quad.sum()) < _MIN_QUAD_FILL:
        raise ScreenPartiallyKeyed(
            "the key region fills too little of its own corners to be one "
            "screen; placing onto it would distort the capture"
        )

    from scipy import ndimage

    ys, xs = np.nonzero(mask)
    pad_y = (ys.max() - ys.min()) // 2 + 1
    pad_x = (xs.max() - xs.min()) // 2 + 1
    near = np.zeros_like(mask)
    near[
        max(0, ys.min() - pad_y) : ys.max() + pad_y,
        max(0, xs.min() - pad_x) : xs.max() + pad_x,
    ] = True
    leftover = _leftover_key_mask(pixels) & ~mask & near
    labelled, count = ndimage.label(leftover)
    if count:
        largest = float(np.bincount(labelled.ravel())[1:].max())
        if largest > _MAX_LEFTOVER_KEY * region_px:
            raise ScreenPartiallyKeyed(
                f"key colour the placement would not cover is left beside the "
                f"screen ({largest / region_px:.0%} of it) -- it would publish "
                f"as a purple patch on the phone"
            )


def screen_region(pixels: "np.ndarray") -> "np.ndarray | None":
    """
    The screen to place gameplay onto in this render, or None.

    TWO TIERS, and the second one exists because the first was silently
    refusing real screens. `_key_mask` requires a chroma spread of 80 and the
    renders that actually come back measure 41-67 -- so on 2026-09-25 a keyed
    shot read as "a shot with no phone in it", placement skipped it, and the
    raw screen shipped to live accounts. Twice.

    TIER 1 is the strict mask, GROWN since 2026-10-22 into any paler run of key
    joined to it (`_grow_into_key_shades`). Before that it used the strict
    pixels alone, and an unevenly rendered key placed onto half a screen.

    TIER 2 RELAXES THE COLOUR TEST AND PAYS FOR IT WITH FLATNESS, which is the
    trade `test_the_key_threshold_is_not_loosened_to_paper_over_this` refused --
    correctly -- when it was offered without the flatness half. That guard's
    argument is that at a spread low enough to admit these screens, Gin Rummy
    Super's own UI purple (150, 85, 175, spread 65) becomes eligible and the
    largest-region vote could paste a card game onto a purple cushion. The
    answer is that a CUSHION IS NOT FLAT. Fabric under room light, printed
    artwork, a branded surface with a logo on it -- all carry shading and
    detail. A screen the model was told to render as "a flat, evenly lit
    magenta field with nothing on it" carries none, and the shipped defects
    measure a deviation of 0-24 against a ceiling of 30.

    So the strict SPREAD still guards the case it was chosen for, and the thing
    it cannot see -- a dimmer key -- is admitted only when the region is also
    uniform. `_key_mask` itself is untouched, so everything asserting on it
    still asserts on the same function.
    """
    channels = pixels.astype(np.int32)
    candidate = _relaxed_key_mask(pixels)

    strict = _largest_region(_key_mask(pixels))
    if strict.sum() >= MIN_SCREEN_FRACTION * strict.size:
        # TIER 1 NOW GROWS (2026-10-22): a paler run of key joined to the strict
        # screen is part of it. See `_grow_into_key_shades` for item 517.
        return _grow_into_key_shades(strict, candidate)

    if not candidate.any():
        return None
    region = _largest_region(candidate)
    if region.sum() < MIN_SCREEN_FRACTION * region.size:
        return None

    # Flatness over the KEY pixels, not the dilated region: `_largest_region`
    # grows by `_RIM_DILATION` to cover the antialiased edge, and that rim is
    # the dark room around the phone.
    screen = region & candidate
    if not screen.any():
        return None
    if float(channels.mean(axis=2)[screen].std()) > _UNFILLED_MAX_STDDEV:
        return None
    return region


def place_gameplay(
    scene_path: str | pathlib.Path,
    screenshot_path: str | pathlib.Path,
    out_path: str | pathlib.Path,
    *,
    require_orientation: str | None = "landscape",
    fit: str = "fill",
) -> pathlib.Path:
    """
    Put the real screenshot on the key-coloured screen in `scene_path`.

    Raises `ScreenNotFound` when the render carries no key region big enough to
    be a screen, and `ScreenWrongOrientation` when it found one but the phone is
    held vertically. Both mean the model ignored the direction, and both are
    conditions for re-rolling rather than for publishing what it drew instead.

    `require_orientation` is `"landscape"`, `"portrait"` or None, and all three
    are real states: the games are played with the phone horizontal, ClickBid is
    always used vertical, and a surface with no rule (or an asset that states
    none) enforces nothing. It defaults to landscape because that is what the
    two games -- the only assets with a phone rule at all until 2026-09-20 --
    require, and a default matching nothing would be a setting nobody sets.
    """
    scene = Image.open(scene_path).convert("RGB")
    pixels = np.asarray(scene)

    mask = screen_region(pixels)
    if mask is None:
        raise ScreenNotFound(
            f"no key-coloured screen ({GAMEPLAY_KEY_HEX}) covering at least "
            f"{MIN_SCREEN_FRACTION:.1%} of the frame. The render did not put a "
            f"blank screen in shot, so there is nowhere to place real gameplay "
            f"-- and the alternative is publishing a screen the model invented."
        )

    corners = _corners(mask)
    _require_whole_screen(pixels, mask, corners)
    shot = Image.open(screenshot_path).convert("RGB")

    # CONTAIN, NOT STRETCH, when the creative is not a full screen.
    #
    # The games' captures fill a phone: 2048x945 into a 2.17:1 screen is the
    # same picture. ClickBid's creatives are UI FRAGMENTS cut from a page --
    # aspect ratios from 0.80 to 5.75 -- and warping a 5.75:1 strip across a
    # whole screen would show a ClickBid nobody has ever seen, which is the same
    # failure as inventing one.
    #
    # So a fragment is letterboxed onto a ground sampled from its OWN corner
    # pixel. Every ClickBid creative sits on the site's near-black ground, so
    # the padding reads as more of the page rather than as a border.
    if fit == "contain":
        shot = _contained(shot, aspect=_quad_aspect(corners))
    elif fit == "fill":
        # A full-screen capture, but never squashed: see `aspect_safe`.
        shot = aspect_safe(shot, corners)
    else:
        raise ValueError(f"fit must be 'fill' or 'contain', not {fit!r}")

    # THE PHONE IS HELD THE WAY THE PRODUCT IS USED, checked rather than
    # assumed -- and the check runs in BOTH directions. The games are played
    # horizontal, so a vertical phone is wrong about them; ClickBid is always
    # used vertical, so a horizontal one is wrong about it. A render that got it
    # backwards ignored the direction, and filling it anyway would either
    # distort the capture or crop the product out of its own advertisement.
    actual = "landscape" if _is_landscape(corners) else "portrait"
    if require_orientation and actual != require_orientation:
        raise ScreenWrongOrientation(
            f"the screen in this render is {actual} and this product is used "
            f"{require_orientation}. The capture is {shot.width}x{shot.height}, "
            f"so it cannot go in without distorting into something no user has "
            f"ever seen."
        )

    warped = shot.transform(
        scene.size,
        Image.PERSPECTIVE,
        _perspective_coefficients(
            corners,
            [
                (0.0, 0.0),
                (float(shot.width - 1), 0.0),
                (float(shot.width - 1), float(shot.height - 1)),
                (0.0, float(shot.height - 1)),
            ],
        ),
        Image.BICUBIC,
    )

    # THE GLARE, CARRIED OVER. A flat paste reads as a sticker: a real screen in
    # a photograph has the room's light falling across it and the model drew
    # that light onto the key. Measuring each key pixel's brightness against the
    # pure key colour recovers it as a multiplier, so a screen the model lit
    # from the left stays lit from the left over real gameplay.
    #
    # Clipped at 1.35 rather than left open: an overexposed highlight would
    # otherwise multiply the screenshot into a white blob, losing the thing the
    # whole module exists to show.
    # Measured against the key region's OWN MEDIAN rather than against pure
    # magenta. The model never renders the key exactly, so a fixed reference
    # makes every screen uniformly too dark or too bright -- the median is what
    # this particular render considers an unlit part of this screen, which is
    # the only sensible baseline for "how much brighter is the glare".
    weights = np.array((0.299, 0.587, 0.114), dtype=np.float32)
    scene_luma = pixels.astype(np.float32) @ weights
    baseline = float(np.median(scene_luma[mask])) or 1.0
    shading = np.clip(scene_luma / baseline, 0.35, 1.35)[:, :, None]

    lit = np.clip(np.asarray(warped).astype(np.float32) * shading, 0, 255)
    composited = np.where(mask[:, :, None], lit, pixels.astype(np.float32))

    destination = pathlib.Path(out_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(composited.astype(np.uint8)).save(
        destination, format="JPEG", quality=92
    )

    # LEAVE THE SCREEN'S BOX BESIDE THE PICTURE. This is the last moment anyone
    # knows where the screen is: after this the magenta is gone, and a later
    # step looking for it finds a photograph of a phone like any other. The
    # compositor reads it so the headline does not land on the one part of the
    # frame that shows the product -- see `compositing._avoid_box`.
    #
    # Fractions, not pixels: the next step resizes and centre-crops.
    ys, xs = np.nonzero(mask)
    if len(xs):
        height_px, width_px = mask.shape
        write_screen_box(
            destination,
            (
                float(xs.min()) / width_px,
                float(ys.min()) / height_px,
                float(xs.max()) / width_px,
                float(ys.max()) / height_px,
            ),
        )
    return destination
