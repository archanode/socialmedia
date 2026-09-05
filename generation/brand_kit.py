"""
The brand kit: the visual constants one asset composites with, loaded from disk.

Why a typed, enumerating error rather than a fallback
------------------------------------------------------
REQ-025's whole argument is that text reaches pixels through a font engine we
control, in the brand's own typeface, because a diffusion model spells brand
names wrong often enough that it is a question of when. A loader that quietly
falls back to a default face when the brand font is missing defeats that in the
one direction nobody notices: every image renders, nothing errors, and the
output is off-brand in a way only a human comparing it to a style guide would
catch. By then it is published.

So a missing entry is `BrandKitIncomplete`, and the exception ENUMERATES what is
absent -- `['logo', 'headline_font']`, not "the brand kit is incomplete". That
list is the delivery request.

And "missing" means unusable, not merely absent (T-03-16). The loader used to
check `is_file()` and load only the palette, so a present-but-corrupt font or
logo got past it and blew up inside `composite_image` -- which runs after the
generation credits are spent and the bytes are downloaded. Every entry is now
opened with the call the renderer will make, and the failure is
`BrandKitUnreadable`, a `BrandKitIncomplete` so nothing that already refuses on
one needs to learn about the other. The operator is blocked on supplying these files
(plan 03-06 places them), and generating the request from the code means it
cannot drift from what the code actually looks for, which a transcribed list in
an email would.

The one sanctioned fallback, and its blast radius
--------------------------------------------------
`BrandKit(font_path=None)` still falls back to Pillow's bundled default face.
That is 03-01's tracer behaviour and it is kept deliberately: constructing a kit
by hand is what unit tests and the tracer do, and it never touches the
production path, because production goes through `load_brand_kit`, which
refuses. The distinction is between a kit you ASSEMBLED (you chose the
fallback) and a kit you LOADED (you asked the disk what the brand is, and the
disk did not know).

Why the palette lives in the kit directory and not the asset yaml
-------------------------------------------------------------------
The asset record carries exactly two hex values, under
`visual_identity.known_palette_fragment`, and its own `still_needed` block says
what is missing: "full palette with hex + usage rules -- only the two email-spec
fragments above". Reading the palette out of that fragment would encode a known
placeholder as if it were the brand palette. The kit directory is where the real
one arrives, `brand.yaml` is its file, and until it exists the loader says so by
name. `palette_from_asset_record` is offered as an explicit, opt-in bridge for
callers that want the fragment and are willing to say so at the call site.
"""

from __future__ import annotations

import dataclasses
import pathlib
from typing import Any, Iterable

import yaml

from config.settings import ASSETS_DIR

#: Every entry a COMPLETE kit has, mapped to the filenames the loader looks for.
#:
#: An ordered mapping rather than scattered `if path.exists()` checks: the keys
#: are the vocabulary `BrandKitIncomplete` reports in, so "what is missing" and
#: "what is required" cannot disagree. Adding a required entry here extends the
#: delivery request automatically.
REQUIRED_ENTRIES: dict[str, tuple[str, ...]] = {
    # Several spellings accepted per entry, because the operator will deliver
    # whatever their design tool exported and a loader that rejects `logo.PNG`
    # on case, or `.otf` where it wanted `.ttf`, is a loader that generates a
    # support conversation instead of an image.
    "logo": ("logo.png", "logo.PNG"),
    "headline_font": (
        "fonts/headline.otf",
        "fonts/headline.ttf",
        "fonts/headline.OTF",
        "fonts/headline.TTF",
    ),
    "body_font": (
        "fonts/body.otf",
        "fonts/body.ttf",
        "fonts/body.OTF",
        "fonts/body.TTF",
    ),
    "palette": ("brand.yaml", "brand.yml"),
}

#: Where kits live, one directory per asset slug.
#:
#: Anchored on `settings.ASSETS_DIR`, not relative (WR-09). It was
#: `pathlib.Path("config/assets/brand")`, the only relative path in production
#: code, and it resolves against the process CWD -- which for the NSSM service
#: is whatever `AppDirectory` says, plausibly `C:\Windows\System32`. The failure
#: is not a missing-file traceback: `load_brand_kit` finds nothing and raises
#: `BrandKitIncomplete`, which is the exact message 03-06-PROGRESS treats as the
#: operator-delivery request. The operator would be told their brand kit is
#: missing while it sits in the repo.
DEFAULT_KIT_ROOT = ASSETS_DIR / "brand"


def _resolved(directory: pathlib.Path) -> pathlib.Path:
    """`resolve()`, but never let path resolution break an error message."""
    try:
        return pathlib.Path(directory).resolve()
    except OSError:
        return pathlib.Path(directory)


class BrandKitIncomplete(RuntimeError):
    """
    A kit is missing required entries. `.missing` is the enumerated list.

    A `RuntimeError` subclass rather than `FileNotFoundError`: the fault is not
    "one file was not there", it is "this asset cannot be composited yet", and a
    caller catching `FileNotFoundError` around unrelated IO should not swallow
    it.
    """

    def __init__(self, slug: str, directory: pathlib.Path, missing: Iterable[str]):
        self.slug = slug
        self.directory = directory
        #: Sorted for a stable message -- an error whose text depends on dict
        #: iteration order is one nobody can grep the logs for.
        self.missing = sorted(missing)
        super().__init__(
            f"brand kit for {slug!r} is incomplete: missing {self.missing} "
            # RESOLVED, so the message names the directory the code actually
            # looked in. A relative path here tells the operator nothing about
            # where a LocalSystem service was standing when it looked (WR-09).
            f"under {_resolved(directory)}. These are the files the operator "
            f"must deliver; "
            f"compositing does NOT fall back to a default typeface, because an "
            f"off-brand render that succeeds is worse than one that refuses "
            f"(REQ-025). Expected names: "
            + "; ".join(
                f"{key} -> {' | '.join(REQUIRED_ENTRIES[key])}"
                for key in self.missing
                if key in REQUIRED_ENTRIES
            )
        )


class BrandKitUnreadable(BrandKitIncomplete):
    """
    A required entry is PRESENT and cannot be used. T-03-16.

    A subclass rather than a sibling, and that is the whole design. Everything
    that already refuses on `BrandKitIncomplete` -- `orchestrator/stages/
    generation_stage.py`'s third refusal, which is deliberately uncaught so the
    stage generates nothing rather than something off-brand -- refuses on this
    too, with no edit and no chance of a handler that covers one and not the
    other. `.missing` still carries the entry keys, because a corrupt font is
    the same delivery request as an absent one: send this file again.

    The MESSAGE differs because the operator's next action does. "missing
    ['headline_font']" sends someone looking for a file that is sitting right
    there; this says the file is there, names it, and quotes what the font
    engine said about it.
    """

    def __init__(
        self,
        slug: str,
        directory: pathlib.Path,
        entry: str,
        path: pathlib.Path,
        reason: str,
    ):
        self.slug = slug
        self.directory = directory
        self.missing = [entry]
        self.entry = entry
        self.path = path
        #: A SENTENCE, not the exception. Some of these failures have no
        #: exception to quote -- a font that parses and renders nothing raises
        #: nothing at all -- and the original error, where there is one, is on
        #: `__cause__` already.
        self.reason = reason
        # RuntimeError's, not BrandKitIncomplete's: the parent's message is
        # built around the word "missing", which is the one thing this is not.
        RuntimeError.__init__(
            self,
            f"brand kit for {slug!r} has an unusable {entry}: {path} exists but "
            f"could not be loaded ({reason}). Under "
            f"{_resolved(directory)}. A file that passes `is_file()` and fails "
            f"in the font engine is the expensive kind of bad: without this "
            f"check it surfaces inside `composite_image`, which runs AFTER the "
            f"generation credits are spent and the bytes are downloaded "
            f"(T-03-16). Re-deliver {entry}; compositing does NOT fall back to "
            f"a default typeface (REQ-025). Expected names: "
            + " | ".join(REQUIRED_ENTRIES.get(entry, ())),
        )


@dataclasses.dataclass(frozen=True)
class BrandKit:
    """
    The visual constants one asset composites with.

    A frozen dataclass rather than a dict so a typo is an AttributeError at the
    call site instead of a silently-missing logo in a published image.

    `font_path=None` falls back to Pillow's bundled scalable default (Aileron,
    public domain, ships inside the pinned wheel). That keeps the tracer
    reproducible with no font committed to the repo and no licence question,
    while a real asset supplies its own. See the module docstring for why the
    fallback is safe HERE and refused in `load_brand_kit`.

    `body_font_path=None` means "use the headline face for body text too" --
    a real degradation, but a legible one, and unlike a missing headline face it
    does not change what the brand's most prominent words look like.
    """

    logo_path: pathlib.Path | None = None
    font_path: pathlib.Path | None = None
    body_font_path: pathlib.Path | None = None
    palette: dict[str, str] = dataclasses.field(default_factory=dict)
    #: True only for a kit that came off disk through `load_brand_kit`.
    #: Lets a caller distinguish a kit somebody assembled from one the brand
    #: actually specifies, without inspecting paths.
    loaded_from_disk: bool = False

    def color(self, role: str, default: str) -> str:
        return self.palette.get(role, default)

    def body_font(self) -> pathlib.Path | None:
        return self.body_font_path or self.font_path


def _first_existing(
    directory: pathlib.Path, candidates: Iterable[str]
) -> pathlib.Path | None:
    for name in candidates:
        candidate = directory / name
        if candidate.is_file():
            return candidate
    return None


def load_brand_kit(
    slug: str, root: str | pathlib.Path = DEFAULT_KIT_ROOT
) -> BrandKit:
    """
    Load one asset's kit. Returns a `BrandKit` or raises `BrandKitIncomplete`.

    A missing DIRECTORY and an empty one are the same outcome and report the
    same list -- everything. Distinguishing them would only tell the operator
    something they can see, at the cost of two error paths that have to agree.

    LOAD means load (T-03-16). Every entry is opened with the same library call
    the renderer will make, here, before the caller spends anything -- so
    `BrandKitUnreadable` (a `BrandKitIncomplete`) is what a corrupt font or logo
    produces, at the same point in the tick a missing one does.
    """
    directory = pathlib.Path(root) / slug

    found: dict[str, pathlib.Path] = {}
    missing: list[str] = []
    for key, candidates in REQUIRED_ENTRIES.items():
        path = _first_existing(directory, candidates) if directory.is_dir() else None
        if path is None:
            missing.append(key)
        else:
            found[key] = path

    if missing:
        raise BrandKitIncomplete(slug, directory, missing)

    # -- Present is not the same as usable (T-03-16) -------------------------
    #
    # The check above is `is_file()` and nothing more, and the threat register
    # claimed it happened "before any generation spend". It did not. A
    # present-but-corrupt font -- a renamed PNG, a Git LFS pointer, a truncated
    # upload, a zero-byte placeholder -- passes `is_file()` and raises a bare
    # `OSError` out of `ImageFont.truetype` (compositing.py `_font`); a corrupt
    # logo raises `UnidentifiedImageError` out of `Image.open` (`_paste_logo`).
    # Both fire inside `composite_image`, which runs AFTER `_submit_and_poll`
    # has spent the credits and downloaded the bytes, and both arrive at the
    # state machine as an untyped Pillow error rather than as a delivery
    # request. Only the palette was actually LOADED here; now all four are.
    #
    # This is timely rather than theoretical: the real kit is about to be
    # delivered, and a subtly bad font would burn credits on every attempt.
    for key in ("headline_font", "body_font"):
        _probe_font(slug, directory, key, found[key])
    _probe_image(slug, directory, "logo", found["logo"])

    palette = _load_palette(found["palette"])

    return BrandKit(
        logo_path=found["logo"],
        font_path=found["headline_font"],
        body_font_path=found["body_font"],
        palette=palette,
        loaded_from_disk=True,
    )


#: Any size parses the whole face; 32 is a size `compositing._font` really gets
#: asked for, so nothing here is exercised at a size production never uses.
_FONT_PROBE_SIZE = 32

#: Ascender and descender in three characters. The mask this produces is what
#: the check below measures, so the string has to have vertical extent: a probe
#: of `"..."` would report zero height for a perfectly good face.
_FONT_PROBE_TEXT = "Ag1"


def _probe_font(
    slug: str, directory: pathlib.Path, entry: str, path: pathlib.Path
) -> None:
    """
    Parse the face AND render with it, because parsing is not enough.

    `ImageFont.truetype` is the exact API `compositing._font` uses, deliberately:
    a cheaper check (magic bytes, extension, size > 0) would pass files this one
    rejects. It catches a renamed PNG (`OSError: unknown file format`) and a
    zero-byte placeholder (`OSError: cannot open resource`).

    It does NOT catch truncation, and that is measured, not assumed. On this
    machine 2026-09-05, `headline.otf` cut to 25% and to 50% of its bytes BOTH
    parsed without an error and rendered a glyph mask of height 0 -- i.e. the
    headline composites as nothing at all, invisibly, with every function
    returning success. That is precisely the "off-brand render that succeeds"
    this module exists to refuse, so `truetype()` alone would have been a check
    that passes on the failure it was written for. Cut to 10% it does raise; the
    band in between is the dangerous one.

    Hence the render. `getmask` is what Pillow's text drawing calls underneath,
    and a face that cannot produce a non-degenerate mask for three Latin
    characters cannot set a headline. A brand headline font that legitimately
    has no Latin coverage would be refused here -- correctly, for this system.

    The parsed object is thrown away rather than cached on the kit: `BrandKit`
    is a frozen dataclass of PATHS, callers construct one by hand in tests, and
    caching a font object would make the kit unpicklable for no gain --
    `truetype` on a warm page cache is sub-millisecond.
    """
    from PIL import ImageFont

    try:
        font = ImageFont.truetype(str(path), size=_FONT_PROBE_SIZE)
        width, height = font.getmask(_FONT_PROBE_TEXT).size
    except Exception as exc:  # noqa: BLE001 - re-typed; nothing untyped escapes
        raise BrandKitUnreadable(
            slug, directory, entry, path, f"{type(exc).__name__}: {exc}"
        ) from exc

    if width <= 0 or height <= 0:
        raise BrandKitUnreadable(
            slug,
            directory,
            entry,
            path,
            f"the face parses but renders nothing: {_FONT_PROBE_TEXT!r} at "
            f"{_FONT_PROBE_SIZE}px produced a {width}x{height} glyph mask. A "
            f"truncated font does exactly this -- it raises no error and "
            f"composites invisible text",
        )


def _probe_image(
    slug: str, directory: pathlib.Path, entry: str, path: pathlib.Path
) -> None:
    """
    Decode the image, not just its header.

    `.load()` rather than `.verify()`, because `.load()` is what `_paste_logo`
    effectively does (`Image.open(...).convert("RGBA")`) and the only failures
    worth refusing here are the ones the renderer will hit. Measured on this
    machine 2026-09-05, both calls do reject a truncated PNG -- so this is a
    match-the-renderer choice rather than a claim that `verify()` is weaker for
    this format.
    """
    from PIL import Image

    try:
        with Image.open(path) as image:
            image.load()
    except Exception as exc:  # noqa: BLE001 - re-typed; nothing untyped escapes
        raise BrandKitUnreadable(
            slug, directory, entry, path, f"{type(exc).__name__}: {exc}"
        ) from exc


def _load_palette(path: pathlib.Path) -> dict[str, str]:
    """
    Read `brand.yaml`'s palette. A present-but-unreadable file is incomplete.

    `safe_load`, never `load` -- same reasoning as everywhere else in this
    project: a YAML parser that can construct arbitrary Python objects has no
    business switched on for a file an operator drops into a directory.
    """
    try:
        parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise BrandKitIncomplete(
            path.parent.name, path.parent, ["palette"]
        ) from exc
    if not isinstance(parsed, dict):
        raise BrandKitIncomplete(path.parent.name, path.parent, ["palette"])

    palette = parsed.get("palette")
    if not isinstance(palette, dict) or not palette:
        # A brand.yaml with no palette in it is not a partial success. It is the
        # same gap as no file at all, and reporting it as complete would hand
        # compositing an empty dict whose every `.color()` silently returns the
        # hardcoded default.
        raise BrandKitIncomplete(path.parent.name, path.parent, ["palette"])

    return {str(k): str(v) for k, v in palette.items()}


def palette_from_asset_record(record: dict[str, Any]) -> dict[str, str]:
    """
    The asset yaml's `known_palette_fragment`, as an EXPLICIT opt-in bridge.

    Deliberately not wired into `load_brand_kit`. The record's own
    `still_needed` block says the fragment is not a palette -- "full palette
    with hex + usage rules -- only the two email-spec fragments above" -- and a
    loader that silently upgraded a documented placeholder into the brand
    palette would be laundering exactly the kind of known-incomplete value this
    project's evidence discipline exists to stop. A caller that wants the
    fragment says so here, at a call site a reviewer can see.
    """
    fragment = ((record or {}).get("visual_identity") or {}).get(
        "known_palette_fragment"
    ) or {}
    palette: dict[str, str] = {}
    for key, value in fragment.items():
        if isinstance(value, str):
            palette[str(key)] = value
        elif isinstance(value, (list, tuple)) and value:
            # `cta_gradient: ["#7AE830", "#2EA313"]` -- the first stop is the
            # usable flat colour; a gradient is not something a flat fill can
            # express and pretending otherwise picks a colour nobody chose.
            palette[str(key)] = str(value[0])
    return palette
