"""
The four text-overlay archetypes, and the rotation that alternates them.

WHY THIS EXISTS, operator 2026-09-18: "I don't like the way you overlay text on
image (with the white text and the dark background which is blocking the
image)." That is a fair description of what `compositing.py` does -- a dark
rounded plate over the top third, white type on it, the picture behind it
obscured.

AND IT IS THE DEFECT REQ-025's AMENDMENT WAS WRITTEN ABOUT. D-68, 2026-09-10,
from a measured A/B on this portfolio's own brand: the model-rendered frame
"spelled both lines correctly with clean kerning and typographic apostrophes,
and LIT THE SCENE FOR THE TYPE", while the composited one "painted white type
onto a near-white plate and overflowed its band". So asking the image model to
integrate the type is not a deviation from the invariant; it is the path the
invariant was amended to open, and `RenderText` is its one typed door.

WHAT THESE ARE. Four DISTINCT layout archetypes, rendered one per image post in
rotation so their outcomes can be compared rather than argued about. Each is
typographic DIRECTION -- where type sits, how it relates to the subject, what
lights it -- and none of them carries content: only `headline` and `cta` are
ever quoted to the model, by `briefs._render_text_instruction`, which is the
property that lets the fidelity gate check the pixels against the exact strings.

APPLIES TO EVERY ASSET, PRESENT AND FUTURE, and that is deliberate rather than
incidental. These are facts about how type and photographs interact, not about
gin rummy; the asset-specific half stays where it already lives -- the
Designer's `layout_tactic` on the channel strategy -- and is appended after the
archetype rather than replaced by it. The eighth instance of the one-asset bug
was a constant that was right for one product; the fix is not to write four
more, it is to keep the per-asset part per-asset.
"""

from __future__ import annotations

import dataclasses

__all__ = [
    "ARCHETYPES",
    "FIDELITY_RULES",
    "MAX_MODEL_RENDERED_CHARS",
    "MODEL_RENDERED_ARCHETYPES",
    "MAX_MODEL_RENDERED_WORDS",
    "TextOverlayArchetype",
    "archetype_for",
    "hook_ceiling_for",
    "may_model_render",
    "treatment_for",
]


@dataclasses.dataclass(frozen=True)
class TextOverlayArchetype:
    """One layout archetype: an id to record, and the direction to send."""

    id: str
    name: str
    #: What the image model is told about where type lives and how the scene
    #: must be built for it. Never content -- see the module docstring.
    direction: str
    #: Why it is in the set, for whoever reads the A/B afterwards.
    rationale: str


#: THE FIDELITY RULES, appended to every archetype.
#:
#: The operator's own framing, and it matches what this codebase already
#: learned the hard way: "vague type direction is the single biggest cause of
#: garbled glyphs". `_render_text_instruction` already pins the exact strings;
#: these constrain the SHAPE of the request so the model is not being asked to
#: do something it is bad at.
#:
#: Two strings maximum is not a style preference -- `RenderText` carries exactly
#: `headline` and `cta`, and `expected_strings()` is what the fidelity gate
#: checks. A third string would be unverifiable by construction.
FIDELITY_RULES = (
    "TYPE FIDELITY, and these bind harder than the layout. Render ONLY the "
    "exact strings quoted above -- never more than two -- and render them "
    "character for character. Prefer the type large: a headline that occupies "
    "less than about a tenth of the frame's height is where glyphs start to "
    "deform. Set it in a clean, heavy, unadorned sans; no script, no "
    "handwriting, no distressed or condensed faces, no letterpress or chrome "
    "effects, no outlines, no drop shadows on the glyphs themselves. Keep every "
    "line horizontal and on one baseline family -- no arcs, no rotation beyond "
    "a degree or two, no per-letter variation. If a line will not fit legibly "
    "at that size, break it at a word boundary rather than shrinking it."
)


ARCHETYPES: tuple[TextOverlayArchetype, ...] = (
    TextOverlayArchetype(
        id="negative_space_field",
        name="A - Negative-Space Field",
        direction=(
            "LAYOUT A, NEGATIVE-SPACE FIELD. Compose the subject into one "
            "third of the frame and build a genuinely clean, low-detail zone "
            "across the other two thirds -- an unbroken wall, a table surface, "
            "sky, a shallow-focus fall-off. That zone is not empty space left "
            "over; it is built on purpose and lit on purpose, a little "
            "brighter or a little darker than the type so the contrast is in "
            "the PHOTOGRAPH and not in a plate laid over it. Sit the text in "
            "that zone and align its first baseline to a real horizontal "
            "already in the scene -- a table edge, a window frame, a shelf, a "
            "horizon. No panel, no scrim, no box behind the words."
        ),
        rationale=(
            "The direct answer to the operator's complaint: the type gets room "
            "without anything being covered, because the room was composed."
        ),
    ),
    TextOverlayArchetype(
        id="type_as_object",
        name="B - Type as Object",
        direction=(
            "LAYOUT B, TYPE AS OBJECT. The words are a PHYSICAL THING inside "
            "the scene rather than a layer on top of it -- painted on a wall, "
            "printed on a hanging banner or card, spelled in neon, chalked on "
            "a board, embossed on a surface. Whatever it is made of, it obeys "
            "the scene: the same perspective as the surface it lives on, the "
            "same light source, the same depth of field, its own shadow where "
            "one belongs. It may be lit by the scene or be a light source in "
            "it. Keep the object dead-on enough that every glyph stays fully "
            "legible -- a strong angle is what turns this from striking into "
            "unreadable."
        ),
        rationale=(
            "The strongest scroll-stopper because it reads as a photograph "
            "rather than an advert -- and the highest fidelity risk, which is "
            "why the perspective limit is part of the direction."
        ),
    ),
    TextOverlayArchetype(
        id="framed_inset",
        name="C - Framed Inset",
        direction=(
            "LAYOUT C, FRAMED INSET. Inset the photograph inside a flat, solid "
            "field of a single brand colour, leaving a wide, even margin band "
            "on one side or along the bottom. The type lives ENTIRELY in that "
            "band, on the flat colour, never over the photograph -- the image "
            "is not occluded anywhere. Keep the inset's corners consistent "
            "with the brand's own radius and its edges parallel to the frame."
        ),
        rationale=(
            "Zero occlusion and near-zero fidelity risk, because the type sits "
            "on flat colour. The safe choice when the photograph is busy or "
            "its subject is centred, and the control the other three are "
            "measured against."
        ),
    ),
    TextOverlayArchetype(
        id="depth_sandwich",
        name="D - Depth Sandwich",
        direction=(
            "LAYOUT D, DEPTH SANDWICH. Put the type on the MIDDLE depth plane: "
            "behind a foreground element and in front of the background, so "
            "the picture has three layers. Let the foreground element cross "
            "and clip roughly a tenth to a fifth of ONE letter at one end of "
            "one line -- a hand, a leaf, a mug, the edge of a phone -- so the "
            "type is unmistakably inside the space. Never clip the middle of a "
            "line, never obscure a whole glyph, and never let the clipped "
            "letter be one the word cannot be read without."
        ),
        rationale=(
            "The most premium-looking and the highest risk: the same occlusion "
            "that sells the depth destroys legibility one step too far, which "
            "is why the direction bounds which letter and how much."
        ),
    ),
)


def archetype_for(content_item_id: int) -> TextOverlayArchetype:
    """
    Which archetype this item uses. Deterministic, and evenly spread.

    KEYED ON THE ITEM ID rather than on a counter or a random draw, for two
    reasons. A counter is state that has to live somewhere and be correct after
    a crash; a random draw makes the same item render differently on a
    regeneration, so a re-run would be testing a different thing than the one
    that failed. The id is already unique, already stable, and already the
    thing every other record keys on.

    Modulo over a four-element tuple, so consecutive items cycle A, B, C, D --
    which is what the operator asked for and also what makes the comparison
    fair: each archetype meets the same mix of topics and formats over a week
    rather than being handed whichever posts happened to draw it.
    """
    return ARCHETYPES[int(content_item_id) % len(ARCHETYPES)]


def treatment_for(content_item_id: int, designer_tactic: str | None = None) -> str:
    """
    The full typographic direction for one item: archetype, rules, then asset.

    ORDER IS DELIBERATE. The archetype and the fidelity rules are portfolio-wide
    facts about type and photographs; `designer_tactic` is the Designer's
    channel-level direction for THIS asset -- its palette pairs, its type stack,
    its contrast floors. The asset-specific half goes LAST so it qualifies the
    general direction rather than being drowned by it, and it is appended rather
    than replaced because it is the only part that knows which brand this is.
    """
    archetype = archetype_for(content_item_id)
    parts = [archetype.direction, FIDELITY_RULES]
    if designer_tactic and designer_tactic.strip():
        parts.append(
            "Brand-specific direction, which qualifies everything above: "
            + designer_tactic.strip()
        )
    return " ".join(parts)


# ---------------------------------------------------------------------------
# When the image model may draw the lettering
# ---------------------------------------------------------------------------
#
# D-68 WAS REVERTED ON 2026-09-13 AND THIS IS WHY THE GUARD EXISTS. Model-drawn
# text failed `text_fidelity` "about a dozen times running -- the model could
# not render the hook sentence -- so no image reached the feed for days." That
# is the measured history, operator-directed, and it is not overturned by
# anything here.
#
# What changed enough to try again, and it is two things rather than optimism:
#
#   1. ROTATION MEANS HALF THE OUTPUT IS SAFE BY CONSTRUCTION. In September
#      every still was model-rendered, so a run of fidelity failures was a run
#      of lost posts. Archetypes A and C are composited; only B and D ask the
#      model for lettering. A bad streak now costs half the posts, not all of
#      them, and the other half keeps the feed alive while it is diagnosed.
#
#   2. THE GUARD TARGETS THE MEASURED CAUSE. The failure was a SENTENCE. These
#      ceilings are deliberately tight -- a few short words, the kind of string
#      image models render reliably -- so B and D attempt lettering only where
#      the evidence says it works, and fall back to composited otherwise.
#
# The fallback is the important half: failing the guard is not a refusal, it is
# a quieter layout. Nothing is lost, and `text_fidelity` still checks whatever
# does get rendered.
#: The two archetypes whose type is a thing IN the scene, so only these ask
#: the image model for lettering. A and C are composited and always ship --
#: which is what makes a fidelity streak cost half the output instead of all
#: of it, the way it did in September.
MODEL_RENDERED_ARCHETYPES: frozenset[str] = frozenset(
    {"type_as_object", "depth_sandwich"}
)

MAX_MODEL_RENDERED_CHARS = 32
MAX_MODEL_RENDERED_WORDS = 5


def hook_ceiling_for(content_item_id: int) -> tuple[int, int] | None:
    """
    The length a hook must fit for THIS item, or None when nothing constrains it.

    Returns `(max_chars, max_words)` for the two archetypes whose type the image
    model draws, and `None` for the two that are composited -- where Pillow
    shrinks text to fit a box and no ceiling applies.

    WHY THIS EXISTS (measured 2026-09-21, across the last 45 still variants)
    ------------------------------------------------------------------------
    The rotation assigns a model-rendered archetype to roughly half the output.
    The copy cleared `may_model_render` FOUR TIMES IN FORTY-FIVE::

        archetype ASKED for model-rendered text : 21
        prompt ACTUALLY asked for it            :  3
        headline lengths: min 19, median 72, max 109   (the ceiling is 32)

    So the lane ran at ~7%, not the ~50% the rotation intends, and the D-68
    comment's premise -- "a bad streak now costs half the posts, not all of
    them" -- described a design nobody was running. The cause is not a bad
    guard: it is that the COPYWRITER WAS NEVER TOLD. It writes a hook, and only
    afterwards does `may_model_render` measure it and silently pick the other
    lane.

    This is the same argument `generation_stage` already makes for threading
    `hook_type` / `cta_type` / `length_bucket` into the prompt -- copy written
    blind to its own `content_attributes` row makes the loop "learn from
    labels, not posts". A hook written blind to its own LAYOUT does the same
    thing to the layout rotation.

    WHY A NUMBER IS LEGITIMATE HERE, TWENTY LINES FROM A RULE THAT FORBIDS ONE
    --------------------------------------------------------------------------
    `copy.HOOK_TYPE_GUIDANCE` says, correctly, "deliberately NO numbers
    anywhere in these strings", because character-count prescriptions are `[F]`
    in the brief. That rule is about PERFORMANCE: "captions of N characters get
    more reach" is folklore and stays excluded.

    This number is not that claim. It is a MECHANICAL rendering limit -- what a
    diffusion model can spell correctly in one line -- and its provenance is a
    measured failure, not a study: D-68 was reverted on 2026-09-13 because the
    model "could not render the hook sentence". It asserts nothing about what
    performs. It is also the EXACT value `may_model_render` enforces two
    functions down, and that exactness is the point: telling the model "keep it
    short" while the guard tests 32 reproduces the silent fallback this
    function exists to end.
    """
    archetype = archetype_for(content_item_id)
    if archetype.id not in MODEL_RENDERED_ARCHETYPES:
        return None
    return (MAX_MODEL_RENDERED_CHARS, MAX_MODEL_RENDERED_WORDS)


def may_model_render(headline: str | None, cta: str | None = None) -> bool:
    """
    Is this copy short enough to hand to the image model?

    Both strings are measured, not just the headline: `RenderText` sends both
    and `expected_strings()` checks both, so a short headline with a long CTA
    fails fidelity just as surely.

    Refuses anything with a character the model has to interpret rather than
    draw -- a curly quote, an em dash, an ellipsis glyph. Those are where
    "spelled exactly as written" quietly stops being true, and the fidelity gate
    then fails on a difference no human would have called a misspelling.
    """
    strings = [s for s in (headline, cta) if s and s.strip()]
    if not strings:
        return False
    for text in strings:
        text = text.strip()
        if len(text) > MAX_MODEL_RENDERED_CHARS:
            return False
        if len(text.split()) > MAX_MODEL_RENDERED_WORDS:
            return False
        if any(ord(ch) > 127 for ch in text):
            return False
    return True
