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
    "GUIDES_DIR",
    "LANES",
    "PLAYBOOK_CLOSE",
    "PLAYBOOK_OPEN",
    "guide_block",
    "guide_for",
    "has_guide",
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
