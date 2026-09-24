"""
The standing creative treatment: which cut, which still, for which post.

OPERATOR, 2026-09-24, after building and reviewing twenty-four posts in this
shape: "i want you to implement this strategy as the main strategy for clickbid
video as well as image posts ... after seeing treatments work i approve it ...
start it now so the new posts after test campaign and rescheduled ones will be
according to this strategy".

WHAT A "TREATMENT" IS HERE, and why it is not another art-direction prompt. The
two approved forms have the same spine: the product surface in the post is a
REAL capture of clickbid.io, and the only generated pixels are the ones that
contain no product. A prompt cannot guarantee that -- it can only ask for it,
and on 2026-09-22 asking for it shipped two posts with an invented screen. So
the guarantee is moved out of the prompt and into the file list: a video is a
cached hook clip plus an APPROVED WINDOW of a real recording, and a still is an
APPROVED SCREENSHOT under a line drawn from `may_lean_on`. Neither path has a
place for a model to invent a screen, because neither path asks one to.

THE GATE IS THE RECORD, NOT THE SLUG. `treats()` reads `creative_treatment:`
from the asset record. An asset without that block goes down the lane it always
went down; the two card games have no such block and are untouched by this
module. Same split as `gameplay_config` and for the same reason -- the folder
is the operator's drop box and the config is the gate.

WHY THE CATALOGUES ARE CODE AND NOT YAML. `HOOKS` carries the generation prompt
for each archetype and `STILLS` carries the headline for each screenshot, and
both were reviewed line by line against `must_never_imply` and
`casino_word_policy` before the operator approved the renders. Moving them into
the asset record would put text that a review passed into a file this system's
own agents can propose edits to, which is REQ-008's argument one layer out.
They live in `ops/` with the review note attached to each entry.

SELECTION IS DETERMINISTIC, on `gameplay.creative_for`'s rule and for its
reason: the same item always resolves to the same hook, window and screenshot,
so an item regenerated after a crash is the post that was approved rather than
a different one that happens to pass the same gates.
"""

from __future__ import annotations

import dataclasses
import hashlib
import pathlib
from typing import Any

from generation import compliance, gameplay

__all__ = [
    "ComposedStill",
    "HookedCut",
    "NoTreatmentMaterial",
    "TreatmentCatalogue",
    "catalogue_for",
    "hook_clip",
    "plan_for",
    "treats",
    "treatment_for",
]

#: The asset-record key. Written by the operator, read here and by
#: `strategy.directives.identity_for` -- the cascade gets the PROSE so tactics
#: are written in this shape, and this module gets the MATERIALS so they are
#: rendered in it. Two readers of one key, which is the point: a treatment that
#: only reached the prompt would be a description of a lane nobody built.
TREATMENT_KEY = "creative_treatment"

#: Where a rendered hook clip is kept once it exists.
#:
#: OUTSIDE THE REPOSITORY, beside the durable variants, for `_persist_durable`'s
#: reason: a temp directory is something Windows is entitled to delete, and a
#: hook that vanishes costs a vendor call to replace. Not in `creatives/`
#: either -- that folder is the operator's drop box, and a file this system
#: wrote into it would be indistinguishable from one the operator dropped.
HOOK_CACHE_DIR = pathlib.Path(r"C:\ProgramData\media-system\hooks")


class NoTreatmentMaterial(RuntimeError):
    """
    The asset declares a treatment but the materials for it are missing.

    RAISED RATHER THAN FALLEN BACK FROM. A treated asset whose recordings have
    gone missing must stop, not quietly produce the generated-scene post the
    treatment exists to replace -- that failure would look exactly like success
    until somebody opened the file. `run_generation_stage` records it as
    undirected, which surfaces it in the health check.
    """


@dataclasses.dataclass(frozen=True)
class TreatmentCatalogue:
    """The approved materials for one asset, in the shape the lanes take them."""

    hooks: tuple[Any, ...]
    stills: tuple[Any, ...]
    shots_dir: pathlib.Path


@dataclasses.dataclass(frozen=True)
class HookedCut:
    """One video post: a cached hook clip, then an approved window of footage."""

    hook: Any
    segment: Any
    recording: pathlib.Path

    @property
    def key(self) -> str:
        return f"{self.hook.key}+{self.segment.key}"

    @property
    def window(self) -> tuple[float, float]:
        return (self.segment.start, self.segment.end)

    def attributes(self) -> dict[str, str]:
        """This cut's `content_attributes`, in the calendar's vocabulary."""
        cluster, hook_type = _HOOK_ATTRIBUTES.get(
            self.hook.key, _DEFAULT_ATTRIBUTES
        )
        return {
            "format": "reel",
            "topic_cluster": cluster,
            "hook_type": hook_type,
            "cta_type": TREATED_CTA_TYPE,
            # SHORT when the cut is, and that is measured rather than assumed:
            # the approved windows run 9-34s, so a single bucket would label a
            # 12-second post and a 37-second post the same thing.
            "length_bucket": "short" if self.segment.seconds <= 12 else "medium",
        }

    def describe(self) -> str:
        """What this cut shows, for the copywriter and for the variant label."""
        return (
            f'[{self.hook.archetype}] "{self.hook.text}" over a {self.hook.key} '
            f"hook, then {self.segment.seconds:.0f}s of real ClickBid screen "
            f"recording showing: {self.segment.shows}"
        )


@dataclasses.dataclass(frozen=True)
class ComposedStill:
    """One image post: an approved screenshot under an approved line."""

    still: Any
    shot: pathlib.Path

    @property
    def key(self) -> str:
        return self.still.key

    def attributes(self) -> dict[str, str]:
        """This still's `content_attributes`, in the calendar's vocabulary."""
        cluster, hook_type = _STILL_ATTRIBUTES.get(
            self.still.key, _DEFAULT_ATTRIBUTES
        )
        return {
            "format": "single_image",
            "topic_cluster": cluster,
            "hook_type": hook_type,
            "cta_type": TREATED_CTA_TYPE,
            "length_bucket": "short",
        }

    def describe(self) -> str:
        return (
            f"A real clickbid.io screenshot under the line "
            f'"{self.still.headline.replace(chr(10), " ")}" with the kicker '
            f'"{self.still.kicker}". Source: {self.still.claim_source}'
        )



# ---------------------------------------------------------------------------
# What a treated post IS, in the calendar's own vocabulary
# ---------------------------------------------------------------------------
#
# REQ-021 gives every content item a `content_attributes` row, and the learning
# loop reads those columns -- they are how "which hook type works" is ever
# answerable. The calendar allocator writes them for items it plans. Items made
# by `ops/test_campaign.create_test_item` had NONE, which is how twenty-four
# approved posts reached the schedule with no format, no topic cluster and no
# hook type: `load_direction` refuses such an item outright, and the refusal
# went unseen because the batch script never called it.
#
# THE VALUES ARE PROPERTIES OF THE TREATMENT, not of the item, so they are
# derived here rather than invented per post. Every one is drawn from the
# vocabulary ClickBid's own calendar already uses -- checked against the live
# `content_attributes` rows on 2026-09-24, not chosen freely.

#: Each hook archetype's topic cluster and hook type. The archetype IS an
#: editorial stance, so this is a restatement rather than a judgement:
#: `contrarian` ("Nobody gets a salary") and `honest_cost` ("Small amounts.
#: Real ones.") are the `honest_scale` cluster by definition, while `desire`
#: ("Turn play into pay") and `curiosity` ("It lives in your wallet") both
#: argue the MECHANIC -- what the thing is and where it lives.
_HOOK_ATTRIBUTES = {
    "desire": ("the_mechanic", "plain_statement"),
    "contrarian": ("honest_scale", "expectation_setting"),
    "honest_cost": ("honest_scale", "honest_scale_line"),
    "curiosity": ("the_mechanic", "mechanic_step"),
}

#: Each still's cluster and hook type, read off the headline it carries.
_STILL_ATTRIBUTES = {
    "hero_earn": ("the_mechanic", "plain_statement"),
    "turn_play": ("the_mechanic", "plain_statement"),
    "every_goal": ("honest_scale", "expectation_setting"),
    "cash_out": ("transparency", "process_fact"),
    "how_it_works": ("the_mechanic", "mechanic_step"),
    "welcome": ("transparency", "process_step"),
    "balance": ("the_mechanic", "mechanic_step"),
}

#: The fallback, used only for a catalogue entry added without a mapping. It is
#: the asset's most common pair, so an unmapped post is filed as ordinary
#: rather than as something distinctive it was never shown to be.
_DEFAULT_ATTRIBUTES = ("the_mechanic", "plain_statement")

#: `cta_type` is `none` for every treated post, and that is a fact about the
#: form rather than a default. Nothing is printed on the picture asking for an
#: action: the still carries a headline and a kicker, the cut carries the hook
#: line. Claiming a CTA the post does not contain would teach the learning loop
#: that CTAs do not matter here, measured on posts that never had one.
TREATED_CTA_TYPE = "none"


def treatment_for(asset_slug: str) -> dict[str, Any] | None:
    """
    The asset's `creative_treatment:` block, or None when it declares none.

    Read through `compliance.load_asset_record`, the single reader of that
    file, for `puzzle_formats_for`'s reason -- a second `yaml.safe_load` here
    would be a second reader of one document.
    """
    try:
        record = compliance.load_asset_record(asset_slug)
    except Exception:  # noqa: BLE001 -- a missing record is "not configured"
        return None
    block = record.get(TREATMENT_KEY) if isinstance(record, dict) else None
    return block if isinstance(block, dict) else None


def treats(asset_slug: str, kind: str) -> bool:
    """
    Whether this asset's posts of this kind are built from the treatment.

    PER KIND, because the record states the two forms separately. An asset that
    declares `video:` and not `image:` gets treated cuts and ordinary stills,
    which is the state a half-migrated asset is legitimately in.
    """
    block = treatment_for(asset_slug)
    if not block:
        return False
    return isinstance(block.get(_form_key(kind)), dict)


def _form_key(kind: str) -> str:
    """`content_items.kind` to the record's own section name."""
    return "image" if str(kind).strip().lower() == "image" else "video"


def catalogue_for(asset_slug: str) -> TreatmentCatalogue | None:
    """
    The reviewed materials for a treated asset, or None when it has none.

    THE REGISTRY IS EXPLICIT AND SMALL. One entry today. It is a mapping rather
    than an import built from the slug so that adding an asset to this lane is
    a decision somebody writes down, not something that happens because a file
    was named in a particular way.
    """
    slug = str(asset_slug).strip().lower()
    if slug != "clickbid":
        return None
    from ops.clickbid_hooks import HOOKS
    from ops.clickbid_stills import SHOTS_DIR, STILLS

    root = pathlib.Path(__file__).resolve().parents[1]
    return TreatmentCatalogue(hooks=HOOKS, stills=STILLS, shots_dir=root / SHOTS_DIR)


def plan_for(
    content_item_id: int, asset_slug: str, kind: str
) -> HookedCut | ComposedStill | None:
    """
    What this item is built from. None when the asset is not treated.

    Raises `NoTreatmentMaterial` when it IS treated and the files are gone --
    see that exception for why the two cases are not the same answer.
    """
    if not treats(asset_slug, kind):
        return None
    catalogue = catalogue_for(asset_slug)
    if catalogue is None:
        raise NoTreatmentMaterial(
            f"{asset_slug} declares a `{TREATMENT_KEY}:` block but no catalogue "
            f"is registered for it in `generation.treatment.catalogue_for`"
        )
    if _form_key(kind) == "image":
        return _still_plan(content_item_id, asset_slug, catalogue)
    return _cut_plan(content_item_id, asset_slug, catalogue)


def _seed(asset_slug: str, what: str, content_item_id: int) -> int:
    """`gameplay.creative_for`'s seed rule, kept identical on purpose."""
    return int.from_bytes(
        hashlib.sha256(
            f"{asset_slug}:{what}:{content_item_id}".encode()
        ).digest()[:8],
        "big",
    )


def _still_plan(
    content_item_id: int, asset_slug: str, catalogue: TreatmentCatalogue
) -> ComposedStill:
    available = tuple(
        s for s in catalogue.stills if (catalogue.shots_dir / s.shot).is_file()
    )
    if not available:
        raise NoTreatmentMaterial(
            f"none of the {len(catalogue.stills)} reviewed screenshots for "
            f"{asset_slug} are present under {catalogue.shots_dir}"
        )
    chosen = available[_seed(asset_slug, "still", content_item_id) % len(available)]
    return ComposedStill(still=chosen, shot=catalogue.shots_dir / chosen.shot)


def _cut_plan(
    content_item_id: int, asset_slug: str, catalogue: TreatmentCatalogue
) -> HookedCut:
    config = gameplay.gameplay_config(asset_slug)
    segments = tuple(config.video_segments) if config is not None else ()
    if not segments:
        raise NoTreatmentMaterial(
            f"{asset_slug} has no approved video windows -- the treatment's "
            f"body is a reviewed window of real footage, and there is none"
        )
    video_dir = config.directory / "video"
    playable = tuple(s for s in segments if (video_dir / s.file).is_file())
    if not playable:
        raise NoTreatmentMaterial(
            f"none of {asset_slug}'s {len(segments)} approved recordings are "
            f"present under {video_dir}"
        )
    if not catalogue.hooks:
        raise NoTreatmentMaterial(f"{asset_slug} has no hook archetypes")

    # TWO INDEPENDENT DRAWS, not one over the sixteen pairs. The pair space is
    # what varies, but a single draw would correlate the two axes -- item ids
    # arrive in runs, and one hash over the product tends to walk the pairs in
    # step. Drawing separately keeps REQ-012's variety on BOTH axes, which is
    # what the sixteen test cuts were built to compare.
    hook = catalogue.hooks[
        _seed(asset_slug, "hook", content_item_id) % len(catalogue.hooks)
    ]
    segment = playable[
        _seed(asset_slug, "window", content_item_id) % len(playable)
    ]
    return HookedCut(hook=hook, segment=segment, recording=video_dir / segment.file)


def hook_clip(asset_slug: str, hook: Any, *, render: Any = None) -> pathlib.Path:
    """
    The cached clip for one hook archetype, rendering it once if it is missing.

    ONE RENDER PER ARCHETYPE, EVER, AND THAT IS THE COST MODEL. The hook never
    mentions the footage it precedes -- it is a coin drop, an envelope
    snapping, a wallet opening -- so the same three seconds are correct in
    front of any approved window. Four clips cover every combination the lane
    can draw, and the stitch is local and free. Re-rendering per post would buy
    a slightly different take of the same idea at full price, and would also
    make two posts of the same archetype incomparable for the learning loop:
    the difference between them would be which take the vendor happened to
    return, not anything the system chose.

    `render` is the vendor call, injected so the cache is testable without one.
    It is only consulted on a miss, so the common path makes no network call
    and needs no credentials.
    """
    path = HOOK_CACHE_DIR / asset_slug / f"{hook.key}.mp4"
    if path.is_file() and path.stat().st_size > 0:
        return path
    if render is None:
        raise NoTreatmentMaterial(
            f"hook '{hook.key}' has no cached clip at {path} and no renderer "
            f"was supplied. Run `python -m ops.render_hooks {asset_slug}` to "
            f"render the missing archetypes once."
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    produced = pathlib.Path(render(hook, path))
    if not produced.is_file() or produced.stat().st_size == 0:
        raise NoTreatmentMaterial(
            f"the renderer returned {produced} for hook '{hook.key}', which is "
            f"not a playable file"
        )
    return produced
