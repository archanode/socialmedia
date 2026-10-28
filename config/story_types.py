"""
The reel story types: one spelling, read by the schema, the allocator and the audit.

`config/assets/guides/_shared/reels.md` section G is where each type's craft is
written down; this tuple is the same list as an attribute vocabulary, so a reel's
narrative shape is an experiment the learning loop scores rather than guidance it
cannot see. A test holds the two in step.

A leaf with no imports on purpose. `agents/hypotheses.py` (the vocabulary model)
and `strategy/correlation.py` (a statistics module on the publish path) both need
these names and neither may import the other.

Deliberately absent: `testimonial` and `street_interview` (a generated person
never testifies) and `unboxing` (no physical product). See reels.md G.
"""

from __future__ import annotations

#: The eight story types, in reels.md G's order.
STORY_TYPES: tuple[str, ...] = (
    "listicle",
    "before_after",
    "photo_dump",
    "qa",
    "day_in_the_life",
    "app_demo",
    "mockumentary",
    "product_showcase",
)

#: The item is not a video, so it has no story type.
NOT_A_VIDEO = "none"

#: Written before migration 038, or by a writer that does not know the type.
UNSPECIFIED = "unspecified"

#: Values the column may hold that are NOT levels of the attribute. They say
#: "not applicable" and "not recorded"; scoring either one would produce a
#: posterior about the image lane or about history, labelled as a story type.
NON_LEVELS: frozenset[str] = frozenset({NOT_A_VIDEO, UNSPECIFIED})


def is_level(value: object) -> bool:
    """True when `value` is a real story type rather than a non-level."""
    return isinstance(value, str) and value in STORY_TYPES


def default_for_kind(kind: str) -> str:
    """The story_type a writer that was not told one records for an item."""
    return NOT_A_VIDEO if kind == "image" else UNSPECIFIED
