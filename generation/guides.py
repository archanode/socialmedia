"""
The operator's per-asset post playbooks, delivered to the agents that write posts.

WHAT THESE ARE, operator 2026-09-19: "extensive and extremely detailed guides
for each one of the projects on how to create video posts and how to create
image and text posts ... use these guides as the basic bible for all the agents
relevant to the post production."

Six documents, one per asset per lane, extracted from the delivered PDFs into
`config/assets/guides/<slug>/<lane>.md`. They carry what no prompt in this
repository could: who the viewer actually is, a format library to pick from
instead of a blank page, hook taxonomies, beat structures with timecodes,
banned vocabulary, and a pre-publish checklist per asset.

THE STANDING INSTRUCTION, and it is the operator's own framing rather than
mine: these are the BASIC guideline, not a cage. "It's ok to eventually based
on learning and optimization vary on these instructions and use creativity to
improve posts." So the prompt says exactly that -- follow the playbook, and
depart from it deliberately and for a reason, which is a different thing from
not having read it.

PER ASSET, ALWAYS, AND NEVER A FALLBACK. `guide_for` returns "" when an asset
has no playbook; it never reaches for another asset's. That is the ninth time
this rule has had to be written into a reader in this project, and the reason
has not changed: ClickBid's playbook opens by listing "five GRS rules that are
wrong here", so handing a rewards platform the card game's bible would be worse
than handing it nothing.

WHY THE FULL TEXT RATHER THAN A SUMMARY. Summarising these would mean deciding,
now, which of the operator's rules matter -- and the parts most likely to be cut
are the specific ones that make a post good rather than merely compliant. They
are static per asset and lane, so they sit at the FRONT of the prompt where the
prefix cache makes them nearly free after the first call. That ordering is
CLAUDE.md's standing rule and it is what makes this affordable.
"""

from __future__ import annotations

import pathlib

from config.settings import ASSETS_DIR
from research.digest import refuse_delimiter_forgery

__all__ = [
    "CRAFT_CLOSE",
    "CRAFT_OPEN",
    "GUIDES_DIR",
    "LANES",
    "PLAYBOOK_CLOSE",
    "PLAYBOOK_OPEN",
    "REELS_CLOSE",
    "REELS_OPEN",
    "UGC_CLOSE",
    "UGC_OPEN",
    "craft_block",
    "craft_for",
    "guide_block",
    "guide_for",
    "has_guide",
    "reels_block",
    "reels_for",
    "ugc_block",
    "ugc_for",
]

#: Delimiters around the operator's document, and they are load-bearing
#: rather than decorative.
#:
#: `copy.py` divides its prompt into a PROHIBITION block and everything
#: else, and a standing test asserts that no blocked term appears in that
#: "everything else" -- because a forbidden word where nothing says "never"
#: reads as an instruction rather than a constraint.
#:
#: A playbook breaks that division, and not by accident: these documents
#: carry their own banned-vocabulary sections, so they contain forbidden
#: words BY DESIGN and in a prohibitive context the positional test cannot
#: see. Marking the region lets that test keep its exact property over the
#: prompt this repository GENERATES, while the operator's own document is
#: excluded as a third thing that is neither half.
#:
#: Forged markers are refused at the sink, for `research.digest`'s reason:
#: a document that could close its own region could put text after it that
#: reads as the prompt's own voice.
PLAYBOOK_OPEN = "<<<PLAYBOOK>>>"
PLAYBOOK_CLOSE = "<<<END-PLAYBOOK>>>"

GUIDES_DIR = pathlib.Path(ASSETS_DIR) / "guides"

#: The two lanes a playbook can cover. `kind` on a content item is `image` or
#: `video`; anything else has no playbook and gets none rather than a guess.
LANES = ("image", "video")


def _path_for(asset_slug: str, lane: str) -> pathlib.Path:
    return GUIDES_DIR / str(asset_slug).strip() / f"{str(lane).strip()}.md"


def has_guide(asset_slug: str, lane: str) -> bool:
    """Does this asset have a playbook for this lane?"""
    return lane in LANES and _path_for(asset_slug, lane).is_file()


def guide_for(asset_slug: str, lane: str) -> str:
    """
    One asset's playbook for one lane, or "" when it has none.

    An absence is the ordinary state for a newly added asset and must not stop
    a post being written -- the agent then works from the asset record and its
    tactics, which is what every post before 2026-09-19 was written from.

    Unreadable is treated as absent rather than raised. This sits on the
    per-post hot path, and a playbook that cannot be read is a reason to write
    the post without it, not a reason to write no post.
    """
    if lane not in LANES:
        return ""
    path = _path_for(asset_slug, lane)
    try:
        if not path.is_file():
            return ""
        return path.read_text(encoding="utf-8").strip()
    except Exception:  # noqa: BLE001 - a missing playbook is not a failed post
        return ""


def guide_block(asset_slug: str, lane: str) -> str:
    """
    The playbook framed for a prompt, or "" when there is none.

    The framing is short on purpose. The document does the work; what this adds
    is (a) whose document it is, (b) that it is authoritative, and (c) the
    operator's own permission to depart from it for a reason. Without (c) an
    agent treats every line as a hard constraint and the posts stop improving;
    without (b) it reads as one input among several and gets averaged away.
    """
    text = guide_for(asset_slug, lane)
    if not text:
        return ""
    lane_word = "VIDEO" if lane == "video" else "IMAGE AND TEXT"
    return "\n".join(
        [
            f"## The {asset_slug} {lane_word} playbook -- read this first",
            "",
            "This is the operator's own playbook for this brand and this lane. "
            "It is the BASIC GUIDELINE for everything you produce here: who the "
            "viewer is, which formats exist, how a hook is built, what is "
            "banned, and what has to be true before anything ships.",
            "",
            "Work FROM it rather than around it. Where it names a format, pick "
            "one rather than inventing a shape. Where it bans something, that "
            "ban holds.",
            "",
            "You may depart from it -- deliberately, for a stated reason, when "
            "something you have learned says a different choice is better. That "
            "is not the same as ignoring it, and it is not a licence to fall "
            "back on generic social-media instincts. If you depart, the brief "
            "you return should make clear what you did instead and why.",
            "",
            "Where this playbook and any other instruction disagree, the "
            "playbook wins on CREATIVE questions -- what to show, how to open, "
            "what to say. It does NOT override this asset's compliance record "
            "or the safety rules: those are refusals, not preferences.",
            "",
            PLAYBOOK_OPEN,
            # Generic by design: `_DELIMITER_SHAPE` catches ANY `<<<...>>>`
            # marker, not only this region's, so a playbook cannot close its
            # own region and continue in the prompt's own voice.
            refuse_delimiter_forgery(text, where=f"{asset_slug} {lane} playbook"),
            PLAYBOOK_CLOSE,
        ]
    )


# ---------------------------------------------------------------------------
# The craft guide (operator 2026-10-06, docs/SKILL_ROUTING.md)
# ---------------------------------------------------------------------------
#
# Third-party creative skills (vyral hooks/captions, marketingskills `social`,
# blader/humanizer, the brand-voice plugin's method) DISTILLED into one short
# shared file, plus this asset's consolidated voice checklist. The runtime
# agents load no skills by design (REQ-010), and pasting ~250k tokens of skill
# text into every per-post call would break CLAUDE.md's cost rule; a ~4k-token
# distillation in the cached prefix costs almost nothing.
#
# LOWER AUTHORITY than the operator's playbook, and the framing says so. It
# carries NO performance numbers: every statistic in the sources was stripped
# (CLAUDE.md evidence discipline), and `tests/test_craft_guide.py` holds that.
# Pinned sources and what was stripped: vendor/LOCKFILE.md.

CRAFT_OPEN = "<<<CRAFT>>>"
CRAFT_CLOSE = "<<<END-CRAFT>>>"
SHARED_DIR = GUIDES_DIR / "_shared"


def craft_for(asset_slug: str) -> str:
    """Shared craft notes, then this asset's voice checklist, or ""."""
    parts = []
    shared = SHARED_DIR / "craft.md"
    if shared.is_file():
        parts.append(shared.read_text(encoding="utf-8").strip())
    voice = GUIDES_DIR / asset_slug / "voice.md"
    if voice.is_file():
        parts.append(voice.read_text(encoding="utf-8").strip())
    return "\n\n".join(p for p in parts if p)


def craft_block(asset_slug: str) -> str:
    """The craft notes framed for a prompt, or "" when there are none."""
    text = craft_for(asset_slug)
    if not text:
        return ""
    return "\n".join(
        [
            "## Craft notes and voice checklist",
            "",
            "General writing craft (hooks, captions, plain human prose) and this "
            "brand's voice checklist. Use them to execute well. They are LOWER in "
            "authority than the operator's playbook above: where the two differ, "
            "the playbook wins, and neither overrides compliance. They contain no "
            "performance figures, and you must not add any.",
            "",
            CRAFT_OPEN,
            refuse_delimiter_forgery(text, where=f"{asset_slug} craft notes"),
            CRAFT_CLOSE,
        ]
    )


# ---------------------------------------------------------------------------
# The UGC format family (operator 2026-10-26, generation/ugc.py)
# ---------------------------------------------------------------------------
#
# ONE shared document for every asset, injected only for a post whose
# `content_attributes.template_id` is `ugc`. It sits BELOW the asset's own
# video playbook and ABOVE the craft notes -- the authority order the document
# states about itself -- and it carries no performance numbers
# (`tests/test_ugc_family.py` holds that, with `test_craft_guide`'s shapes).
#
# Shared rather than per asset because the per-asset differences live INSIDE
# it (its Part 11 overlays), read against each asset's own compliance record,
# which still outranks it.

# ---------------------------------------------------------------------------
# Reels craft (operator 2026-10-28, Meta's Reels ads Creative Playbook)
# ---------------------------------------------------------------------------
#
# ONE shared document, injected into the Art Director's prompt for every VIDEO
# post on every asset. Kept out of `craft.md` on purpose: that file goes to the
# copywriter too, who writes no shots or sound, and it sits near its word cap.
# Same contract as `craft.md`: structural only, no performance figures
# (`tests/test_reels_guide.py`).

REELS_OPEN = "<<<REELS>>>"
REELS_CLOSE = "<<<END-REELS>>>"
REELS_PATH = SHARED_DIR / "reels.md"


def reels_for() -> str:
    """The Reels craft guide, or "" when the file is missing or unreadable."""
    try:
        if not REELS_PATH.is_file():
            return ""
        return REELS_PATH.read_text(encoding="utf-8").strip()
    except Exception:  # noqa: BLE001 - a missing guide is not a failed post
        return ""


def reels_block(asset_slug: str) -> str:
    """The Reels craft guide framed for the Art Director's prompt, or ""."""
    text = reels_for()
    if not text:
        return ""
    return "\n".join(
        [
            "## Reels craft",
            "",
            "Platform craft for vertical video: hooks, editing, audio, on-screen "
            "text and story types, distilled from Meta's own Reels guidance. It is "
            "LOWER in authority than this asset's video playbook and the UGC family "
            "playbook above it; neither it nor they override compliance. It "
            "contains no performance figures, and you must not add any.",
            "",
            REELS_OPEN,
            refuse_delimiter_forgery(text, where=f"{asset_slug} reels craft"),
            REELS_CLOSE,
        ]
    )


UGC_OPEN = "<<<UGC-FAMILY>>>"
UGC_CLOSE = "<<<END-UGC-FAMILY>>>"
UGC_PATH = SHARED_DIR / "ugc-video.md"


def ugc_for() -> str:
    """The UGC family playbook, or "" when the file is missing or unreadable."""
    try:
        if not UGC_PATH.is_file():
            return ""
        return UGC_PATH.read_text(encoding="utf-8").strip()
    except Exception:  # noqa: BLE001 - a missing playbook is not a failed post
        return ""


def ugc_block(asset_slug: str) -> str:
    """
    The UGC family framed for the Art Director's prompt, or "".

    The framing names the asset so the model goes to ITS overlay, restates the
    authority order, and says the one thing a model is most likely to get
    wrong: the people in these videos are acting scenes, never testifying.
    """
    text = ugc_for()
    if not text:
        return ""
    return "\n".join(
        [
            f"## The UGC video format family -- this post is in it ({asset_slug})",
            "",
            "This post's template is `ugc`: people on camera, playing, reacting, "
            "competing, in an everyday social situation. The document below is the "
            "operator's playbook for that family. It sits BELOW this asset's own "
            "video playbook above and ABOVE the craft notes; it never overrides the "
            "compliance record or the safety rules.",
            "",
            f"Go to its per-asset overlay for `{asset_slug}` (Part 11) before you "
            "choose a scenario, and choose one from its library (Part 4) rather "
            "than inventing a shape. Every person you generate plays a SCENE "
            "(source C in its Part 1): never a review, an endorsement or a "
            "first-person claim of real experience. Part 13b maps its script "
            "template onto the brief you return.",
            "",
            UGC_OPEN,
            refuse_delimiter_forgery(text, where=f"{asset_slug} ugc family playbook"),
            UGC_CLOSE,
        ]
    )
