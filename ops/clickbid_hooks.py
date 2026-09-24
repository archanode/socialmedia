"""
Four hook archetypes x four approved recordings = sixteen test videos.

Operator, 2026-09-24: "make a video hook of just 2-3 seconds and stich it to
one of the videos of clickbid ... 4 videos i want 16 total video posts each
video with 4 different hook variations. important! the video hook is always
before the video and it should only be 2-3 seconds long and stiched seamlesly."

THE HOOKS ARE REFRAMED, AND THE REFRAMING IS NOT COSMETIC
----------------------------------------------------------
The archetypes supplied were money-making hooks -- "How I made $1,000 this
week", "Stop saving money in a traditional bank account", an "Investment Hook",
and a verbal hook "addressing the viewer's financial frustration". Every one of
them is refused by ClickBid's own compliance record, and not marginally:

  * `must_never_imply` -- "that ClickBid is employment or gig work ... FTC
    business-opportunity exposure begins the moment this is implied"
  * `must_never_imply` -- "that ClickBid is an investment or financial product
    ... a far worse regime to fall into than rewards"
  * `must_never_imply` -- "knowledge of the viewer's financial situation", with
    a whole `financial_status_targeting` term group behind it for Meta's
    personal-attributes policy
  * `may_lean_on` -- "Pocket money, not an income", "a few dollars to a few
    tens of dollars a month for casual players"
  * and the catch-all: "any claim an ad asserts that is not visibly true at
    https://clickbid.io/ within one scroll"

So the four archetypes keep their STRUCTURE -- desire, contrarian, honest-cost,
curiosity -- and their claims come from `may_lean_on`, several verbatim. Two of
them are the brand's own approved lines. The operator confirmed the reframing
on 2026-09-24.

WHY THE HOOK IS GENERATED AND THE BODY IS NOT
-----------------------------------------------
The body is real screen-recorded product footage, cut to a reviewed window.
Nothing about it is invented, which is the point of D-50's lineage rule and of
`gameplay.video`'s segment gate. The hook is the only generated frame in the
cut, and it never shows the product -- it is a hand, a phone turning over, a
wallet card. A generated ClickBid UI is exactly what `must_never_imply`'s last
clause forbids.
"""

from __future__ import annotations

import dataclasses

__all__ = ["HOOKS", "Hook", "combinations"]


@dataclasses.dataclass(frozen=True)
class Hook:
    """
    One 2-3 second opener: what the camera does, what the screen says, and why.

    `text` is the Triple-Stack's on-screen promise -- 3-to-5 words, burned over
    the hook, readable while the visual interrupt lands. `claim_source` names
    the `may_lean_on` line it is derived from, so a reviewer can check the
    claim against the record without re-deriving the argument.
    """

    key: str
    archetype: str
    text: str
    prompt: str
    claim_source: str


#: THE SHARED VISUAL GRAMMAR. Every hook is shot the same way so the sixteen
#: cuts read as one campaign rather than four: portrait 9:16 to match the
#: recordings (384x848, and `gameplay.orientation: portrait`), one phone, real
#: hands, no face, no ClickBid UI drawn anywhere. The last clause is load-
#: bearing -- an invented product screen is the failure this asset's record
#: names, and it is the one the blank-magenta work of 2026-09-22 shipped twice.
_GRAMMAR = (
    "Vertical 9:16, handheld, natural light, real skin texture. An adult's "
    "hands only -- no face, no head, nobody under 25 implied. The phone screen "
    "is NOT visible to camera in this shot: it is turned away, face down, or "
    "cropped out. No app interface, no logos, no lettering of any kind rendered "
    "in the image. Two to three seconds, one continuous movement, ending on a "
    "held frame so the next clip can cut in cleanly."
)

HOOKS: tuple[Hook, ...] = (
    Hook(
        key="desire",
        archetype="Desire-based",
        text="Turn play into pay",
        claim_source='may_lean_on: "Turn play into pay."',
        prompt=(
            "A thumb flicks quickly through a phone held low in one hand, the "
            "screen angled away from camera so nothing on it is readable, then "
            "the hand stops dead and holds still. " + _GRAMMAR
        ),
    ),
    Hook(
        key="contrarian",
        archetype="Contrarian",
        text="Nobody gets a salary",
        claim_source=(
            'may_lean_on: "Anyone promising a salary from playing games is '
            'lying to you." -- verbatim'
        ),
        prompt=(
            "A hand drops a phone face down onto a wooden table with a small "
            "decisive movement, then pushes it an inch away and stops. The "
            "screen is never seen. " + _GRAMMAR
        ),
    ),
    Hook(
        key="honest_cost",
        archetype="Honest-cost",
        text="Small amounts. Real ones.",
        claim_source=(
            'may_lean_on: "Most people earn small amounts" / "Pocket money, '
            'not an income."'
        ),
        prompt=(
            "Close on a hand turning a few coins over between finger and thumb "
            "above a plain table, unhurried, then letting them settle flat and "
            "going still. No phone in this shot. " + _GRAMMAR
        ),
    ),
    Hook(
        key="curiosity",
        archetype="Curiosity gap",
        text="It lives in your wallet",
        claim_source=(
            'may_lean_on: "ClickBid lives in your phone\'s wallet -- no app to '
            'install."'
        ),
        prompt=(
            "A hand slides a plain unbranded card out of a worn leather wallet "
            "just far enough to be seen, pauses, and holds it there. The card "
            "face is blank -- no text, no logo, no markings. " + _GRAMMAR
        ),
    ),
)


def combinations(segments) -> list[tuple[Hook, object]]:
    """
    Every hook against every approved recording, hook-major.

    Hook-major so a run that is stopped halfway has tried all four ARCHETYPES
    against at least one video, rather than exhausting one archetype across
    four. Sixteen renders is real money; the first four should be the ones that
    answer whether the archetypes work at all.
    """
    return [(hook, seg) for hook in HOOKS for seg in segments]
