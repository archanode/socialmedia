"""
The UGC format family: which video posts are UGC, and what that changes.

OPERATOR, 2026-10-26: "introduce ... a new kind of video post (reels/stories/
video posts), the concept is UGC, people playing, interacting, talking about or
in different social scenarios ... gate it on `template_id: ugc` ... make sure
the rules the system has will not apply to this specific template (like using
real people, faces etc.)".

THE GATE IS ONE VALUE IN ONE COLUMN. An item is UGC when its
`content_attributes.template_id` is exactly `ugc`. Everything this family
changes keys on that value and nothing else, so an item without it is built
exactly as it was before this module existed -- the cut lane, the motion lane,
the treated lane and the art-directed lane are all byte-for-byte unchanged for
every non-UGC post. Two ways a value lands there:

  * SELECTION -- `claim()`, called by the generation stage for a video item
    whose `template_id` is still empty. An asset record with an enabled
    `ugc_video` block takes a deterministic `share` of its eligible video
    formats. Deterministic on the item id, for `treatment`'s reason: the same
    item always makes the same choice, so a crash-and-resume regenerates the
    post that was chosen rather than a different one.
  * BY HAND -- `ops/mark_ugc.py` writes it for named items or the next N
    planned video items of an asset, which is how the operator forces one.

WHAT IT CHANGES, and every one of these is scoped to `template_id = ugc`:

  1. ROUTING. A UGC item skips the drawn, cut, template, motion and treated
     lanes -- none of them can put a person on screen -- and goes to the
     art-directed lane, the only one that generates people.
  2. THE ART DIRECTOR'S CHARTER. The "NO FACES IN VIDEO" section and the
     faceless-recognition craft that follows it are replaced for this family
     (`art_direction.charter_for`). Every other charter rule is kept.
  3. THE PLAYBOOK. `config/assets/guides/_shared/ugc-video.md` is injected
     into the Art Director's prompt below the asset's own video playbook
     (`guides.ugc_block`).
  4. THE MINOR-WORD SCAN accepts unambiguous ADULT relatives ("her
     son-in-law", "her adult daughter") -- see
     `art_direction.mask_adult_relatives`. The core list is unchanged and the
     vision safety gate is not touched at all.
  5. THE COPYWRITER gets `COPY_NOTE` appended to its occasion brief.

WHAT IT DELIBERATELY DOES NOT CHANGE: the vision safety gate (minors, nsfw,
gambling positioning), the compliance word filters, AI disclosure and C2PA
(REQ-002), the real-capture-on-every-screen rule, the audio rights rule
(REQ-026), the spend cap and the credit floor. Those are law, platform policy
or money, not house style, and a format family is not a reason to relax them.
"""

from __future__ import annotations

import hashlib
import logging
from typing import Any

from generation import compliance

__all__ = [
    "COPY_NOTE",
    "DEFAULT_FORMATS",
    "TEMPLATE_ID",
    "UgcConfig",
    "claim",
    "config_for",
    "is_ugc",
    "selects",
]

logger = logging.getLogger(__name__)

#: The `content_attributes.template_id` value that IS the gate.
TEMPLATE_ID = "ugc"

#: The record key that enables selection for an asset.
RECORD_KEY = "ugc_video"

#: Video-lane formats a UGC post may take when the record names none. Every
#: one is 9:16 in `agents.hypotheses.PLATFORM_FORMATS`.
DEFAULT_FORMATS: frozenset[str] = frozenset({"reel", "story_video", "video", "native_video"})

#: Appended to the copywriter's occasion brief for a UGC post.
#:
#: CHECKED AGAINST EVERY ASSET'S BLOCKED TERMS by `tests/test_ugc_family.py`.
#: The occasion brief is scanned by `copy.refuse_blocked_brief` with the same
#: patterns the caption filter uses, so a note that named a blocked word in
#: an innocent sense -- "win", "chance", "comment below" -- would refuse every
#: UGC post on that asset before a caption was written. That is why it says
#: "who was right" and not the obvious alternatives.
COPY_NOTE = (
    "UGC FORMAT FAMILY. This video is a dramatised everyday scene played by "
    "adult characters. It is not a review and nobody in it is a customer. "
    "Write the caption as the next beat of that scene: extend the on-screen "
    "hook, never repeat it word for word. Never present anyone on screen as a "
    "real player, never quote them as one, and never claim a result for "
    "them. One ask only, after the payoff, in plain words, and say the "
    "product is free to start only where this brand's approved wording says "
    "so. Point to the link the way this brand always does. If the scene "
    "leaves a real question open -- who was right, what she should have "
    "played -- end by naming the two sides and asking which one the reader "
    "is on."
)


class UgcConfig:
    """One asset's `ugc_video` block, validated. Absent or disabled is None."""

    __slots__ = ("share", "formats")

    def __init__(self, share: float, formats: frozenset[str]) -> None:
        self.share = share
        self.formats = formats

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"UgcConfig(share={self.share!r}, formats={sorted(self.formats)!r})"


def is_ugc(template_id: Any) -> bool:
    """Is this `template_id` the UGC gate? Exact match, nothing looser."""
    return str(template_id or "").strip().lower() == TEMPLATE_ID


def config_for(asset_slug: str | None) -> UgcConfig | None:
    """
    This asset's selection config, or None when it selects nothing.

    None for a missing slug, a missing or unreadable record, an absent block,
    `enabled: false`, or a share outside (0, 1]. A malformed block selects
    nothing rather than raising: this sits on the per-item hot path, and a
    typo in a YAML file is a reason to make no UGC posts, not to make no posts.
    A hand-marked item (`ops/mark_ugc.py`) is UGC whatever this returns.
    """
    if not asset_slug:
        return None
    try:
        record = compliance.load_asset_record(str(asset_slug))
    except Exception:  # noqa: BLE001 - no record means no selection
        return None
    block = (record or {}).get(RECORD_KEY)
    if not isinstance(block, dict) or block.get("enabled") is not True:
        return None
    try:
        share = float(block.get("share", 0))
    except (TypeError, ValueError):
        return None
    if not 0 < share <= 1:
        return None
    raw = block.get("formats")
    if raw is None:
        formats = DEFAULT_FORMATS
    elif isinstance(raw, (list, tuple)):
        formats = frozenset(str(f).strip().lower() for f in raw if str(f).strip())
    else:
        return None
    return UgcConfig(share, formats) if formats else None


def _draw(asset_slug: str, item_id: int) -> float:
    """A stable number in [0, 1) for this asset and item."""
    digest = hashlib.sha256(f"ugc:{asset_slug}:{int(item_id)}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


def selects(
    asset_slug: str | None, item_id: int, kind: str | None, content_format: str | None
) -> bool:
    """
    Would SELECTION make this item UGC? Pure: reads the record, writes nothing.

    Video lane only, and only the formats the record allows -- a UGC cut is a
    9:16 people video, so an image item or an unlisted format is never chosen.
    """
    if str(kind or "").strip().lower() != "video":
        return False
    cfg = config_for(asset_slug)
    if cfg is None:
        return False
    if str(content_format or "").strip().lower() not in cfg.formats:
        return False
    return _draw(str(asset_slug), item_id) < cfg.share


def claim(conn: Any, item: dict[str, Any], asset_slug: str | None) -> bool:
    """
    Decide whether this claimed item is built as UGC, recording a selection.

    True when the item already carries `template_id = ugc` (hand-marked or
    selected on an earlier tick), or when selection chooses it now -- in which
    case the value is WRITTEN FIRST, before any lane runs, so a crash after
    this point resumes as UGC rather than re-rolling into a different lane.
    The write is conditional on the column still being empty, so a template
    another lane already chose is never overwritten.

    False for every other item, and then nothing was written.
    """
    if str(item.get("kind") or "").strip().lower() != "video":
        return False
    current = item.get("template_id")
    # A UGC cut is art-directed, and for a game asset the art-directed video
    # lane needs an approved phone-fill recording. Without one the item can
    # never be built (2026-11-21: Blitzmate and E4 have none, and their UGC
    # picks were re-briefed every tick at ~$0.65 a call). Not selected, and an
    # earlier pick -- or a hand mark -- is RELEASED back to the asset's own
    # lane with an event, because the alternative is a slot that never posts.
    from generation import gameplay_video

    if not gameplay_video.can_fill_screens(asset_slug):
        if is_ugc(current):
            conn.execute(
                "UPDATE content_attributes SET template_id = NULL "
                "WHERE content_item_id = %s AND template_id = %s",
                (item["id"], TEMPLATE_ID),
            )
            item["template_id"] = None
            try:
                from db.client import log_event

                log_event(
                    conn,
                    "generation.ugc_released_unbuildable",
                    content_item_id=item["id"],
                    asset_slug=asset_slug,
                    reason="asset declares gameplay and has no approved phone-fill recording",
                )
            except Exception:  # noqa: BLE001 - a log failure never changes the routing
                logger.warning("ugc: could not log release of item %s", item.get("id"))
        return False
    if is_ugc(current):
        return True
    if current not in (None, ""):
        return False
    # SELECTION NEEDS A TACTIC. The art-directed lane reaches the platform and
    # the tactics through `content_items.tactic_id` (`load_direction`), and an
    # operator-scheduled item carries none on purpose -- so selecting one would
    # route it to a lane that refuses it, where its own lane would have built
    # it. Only enforced when the caller says (the stage always does).
    if "tactic_id" in item and item.get("tactic_id") is None:
        return False
    if not selects(asset_slug, int(item["id"]), item.get("kind"), item.get("format")):
        return False
    cursor = conn.execute(
        "UPDATE content_attributes SET template_id = %s "
        "WHERE content_item_id = %s AND (template_id IS NULL OR template_id = '')",
        (TEMPLATE_ID, item["id"]),
    )
    # No attributes row (or a race that filled it) means nothing was written:
    # the item is not UGC, and its own lane will say why it cannot be built.
    if getattr(cursor, "rowcount", 1) == 0:
        return False
    item["template_id"] = TEMPLATE_ID
    try:
        from db.client import log_event

        log_event(
            conn,
            "generation.ugc_selected",
            content_item_id=item["id"],
            asset_slug=asset_slug,
            format=item.get("format"),
        )
    except Exception:  # noqa: BLE001 - a log failure never changes the routing
        logger.warning("ugc: could not log selection of item %s", item.get("id"))
    return True
