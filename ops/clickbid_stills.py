"""
A real clickbid.io screenshot, with strong money-forward copy over it.

Operator, 2026-09-24: "instead of a hook put a strong make money kind of copy
on the image, and the image being screecapture from clickbid".

WHY THIS IS NOT THE SAME COMPLIANCE FIGHT AS THE HOOKS. It reads like one and
it is not. ClickBid's OWN SITE is money-forward -- "Play games. Earn real
money.", "Turn play into pay.", "watch real dollars land on your pass", "Get
$1.00 free", "every goal pays on its own" -- and every one of those is in
`may_lean_on` or visible at clickbid.io within one scroll, which is the
catch-all rule the whole record hangs on.

What the record refuses is an INCOME CLAIM: a salary, a weekly figure, a
replacement for work. "Earn real money" is the brand's own promise. "How I made
$1,000 this week" is a different sentence in a different regulatory regime. The
copy below is drawn only from lines the site already makes.

NO HEADLINE ASSERTS AN AMOUNT. The screenshots show real per-offer maxima --
"$164", "earn up to $65.96" -- and those are true of THAT offer. Lifting one
into a headline turns a per-offer ceiling into an implied typical earning,
which is `must_never_imply`'s last clause exactly. The numbers stay where the
product put them: inside the screenshot.
"""

from __future__ import annotations

import dataclasses
import pathlib

__all__ = ["STILLS", "StillTreatment", "SHOTS_DIR", "review_note"]

SHOTS_DIR = pathlib.Path("creatives/clickbid.io")


@dataclasses.dataclass(frozen=True)
class StillTreatment:
    """One screenshot, the line that goes over it, and why that line is safe."""

    key: str
    shot: str
    headline: str
    kicker: str
    claim_source: str


#: REVIEWED 2026-09-24 BY OPENING ALL FOURTEEN. The still lane has the same
#: drop-box/gate split as the video lane and `d029aa1` is why it matters: on
#: the games, `creative_for` returned None, selection fell through to
#: `screenshot_for` reading the FOLDER, and a paid prize wheel plus a video
#: poker table became selectable on the one asset whose whole position is that
#: it is not a casino.
#:
#: Eleven of the fourteen are here. The three left out, and why:
#:
#:   "Screenshot 2026-09-20 110647" and "...111243" -- thin banner crops with
#:   almost no content. Not unsafe, just nothing to look at.
#:
#:   "Screenshot 2026-09-20 110847" (Coin Fantasy: GO!) -- a spin-and-build
#:   tile. `blocked_terms_social` does not list "spin", so this is NOT a rule
#:   violation, and it is excluded anyway: `casino_word_policy` says the
#:   distance from gambling is held by VOCABULARY, and a tile pairing "Coin"
#:   with a spin mechanic is the wrong vocabulary to volunteer when ten clean
#:   alternatives exist. Recorded rather than silently dropped so a later
#:   reviewer can disagree with the judgement rather than rediscover the file.
STILLS: tuple[StillTreatment, ...] = (
    StillTreatment(
        key="hero_earn",
        shot="Screenshot 2026-09-20 110524.png",
        headline="Play games.\nEarn real money.",
        kicker="No app. It lives in your wallet.",
        claim_source="clickbid.io hero, verbatim; may_lean_on wallet line",
    ),
    StillTreatment(
        key="turn_play",
        shot="Screenshot 2026-09-20 110951.png",
        headline="Turn play\ninto pay.",
        kicker="Real dollars land on your pass.",
        claim_source='may_lean_on: "Turn play into pay." -- verbatim',
    ),
    StillTreatment(
        key="every_goal",
        shot="Screenshot 2026-09-20 111044.png",
        headline="Every goal pays\non its own.",
        kicker="You don't need to finish them all.",
        claim_source="clickbid.io Popular Offers copy, verbatim",
    ),
    StillTreatment(
        key="cash_out",
        shot="Screenshot 2026-09-20 111110.png",
        headline="Cash out\nyour way.",
        kicker="PayPal, Amazon or a Visa card.",
        claim_source='may_lean_on: "Redeem for PayPal, Amazon or a Visa card."',
    ),
    StillTreatment(
        key="how_it_works",
        shot="Screenshot 2026-09-20 111018.png",
        headline="Add the pass.\nHit the goals.",
        kicker="That's the whole thing.",
        claim_source='may_lean_on: "Add the pass. Play featured games. Hit the goals."',
    ),
    StillTreatment(
        key="welcome",
        shot="Screenshot 2026-09-20 111146.png",
        headline="You're in.",
        kicker="$1.00 welcome credit, on the pass.",
        claim_source="clickbid.io welcome screen, verbatim; the $1.00 is the site's own",
    ),
    StillTreatment(
        key="balance",
        shot="Screenshot 2026-09-20 110607.png",
        headline="It updates\non your lock screen.",
        kicker="Your balance, where you'll actually see it.",
        claim_source='may_lean_on: "Your balance updates on your lock screen."',
    ),
    # WITHDRAWN 2026-09-24, and it is the entry this catalogue would most like
    # to keep -- "Pocket money, not an income." is the brand's single strongest
    # compliance line and its best positioning wedge. It went because its
    # source file does not exist:
    #
    #     StillTreatment(key="pocket_money",
    #                    shot="Screenshot 2026-09-20 110447.png", ...)
    #
    # There is no `110447` in the drop box and there are ten files where the
    # note above counts fourteen, so the folder changed after the review. The
    # lane skips a treatment whose file is missing (`_still_plan` filters on
    # `is_file`), so nothing was ever going to break -- the entry was simply
    # dead weight that made the catalogue look one deeper than it is.
    #
    # THE TWO UNASSIGNED CAPTURES CANNOT REPLACE IT, and the reason is worth
    # recording because it is not the reason the note above gives for the other
    # exclusions. Neither is about vocabulary:
    #
    #   "...111208" (the two-step onboarding panel) is compositionally the best
    #   unused capture and reads beautifully under this line -- it literally
    #   says "Want it in your pocket too?". It carries a QR code that adds THE
    #   WALLET PASS FOR THIS ACCOUNT ("same account, same balance"). Publishing
    #   it hands every viewer a scannable route into the operator's own pass.
    #
    #   "...111243" (Refer a friend) shows `https://clickbid.io/r/CB-16798BFE`,
    #   a personal referral code, in readable type.
    #
    # Both are ACCOUNT-BOUND IDENTIFIERS in a picture meant for a public feed.
    # Restoring this treatment needs a fresh capture of a panel with no QR and
    # no referral code in it -- an operator action, not a code change.
    # --- CONCEPT-DRIVEN TREATMENTS, added 2026-09-27 ------------------------
    #
    # `creative_concepts` in `config/assets/clickbid.yaml`. The seven above are
    # all one concept -- "this product exists, here is a piece of it" -- and
    # these five say different things over the SAME captures, which is what
    # makes them inventory rather than decoration.
    #
    # REUSING A CAPTURE IS SAFE AND WAS MEASURED, not assumed. Three different
    # headlines over the `cash_out` screenshot came out 14-20 apart on phash
    # against a duplicate threshold of 5, because the type block is a large
    # share of the frame. So a concept does not need a new capture to be a new
    # post -- which matters, since this asset exhausts its approved material on
    # 2026-10-21.
    #
    # EVERY HEADLINE IS A `may_lean_on` LINE, and several are verbatim. That is
    # the rule `must_never_imply`'s last clause enforces: an ad may not assert
    # anything that is not visibly true at clickbid.io within one scroll.
    StillTreatment(
        key="the_ceiling",
        # MOVED OFF THE OFFER GRID, 2026-09-27. Paired with `111044` it landed
        # 6 from `every_goal` on phash against a threshold of 5 -- a margin of
        # one, on two posts sharing a capture. The $1.00 balance is the better
        # picture anyway: "pocket money" over a real balance of one dollar is
        # the claim and its evidence in the same frame.
        shot="Screenshot 2026-09-20 110607.png",
        headline="Pocket money.\nNot an income.",
        kicker="Most people earn small amounts.",
        claim_source=(
            'may_lean_on: "Pocket money, not an income." verbatim, over the '
            "live offer grid whose own per-offer figures are the small amounts "
            "the kicker describes"
        ),
    ),
    StillTreatment(
        key="the_terms_plainly",
        shot="Screenshot 2026-09-20 111110.png",
        headline="Minimum $10\nto redeem.",
        kicker="Most payouts reviewed within 72 hours.",
        claim_source=(
            'may_lean_on: "Minimum $10 to redeem. Most payouts reviewed within '
            '72 hours." verbatim -- and the capture underneath is the cash-out '
            "row that states both, so the claim and its proof are one picture"
        ),
    ),
    StillTreatment(
        key="no_app",
        shot="Screenshot 2026-09-20 111146.png",
        headline="No app\nto install.",
        kicker="It lives in your phone's wallet.",
        claim_source=(
            "may_lean_on: \"ClickBid lives in your phone's wallet -- no app to "
            'install." Split across headline and kicker, both halves verbatim.'
        ),
    ),
    StillTreatment(
        key="free_to_join",
        shot="Screenshot 2026-09-20 111018.png",
        headline="Free to join.",
        kicker="No purchase required. 18+.",
        claim_source=(
            'may_lean_on: "Free to join. No purchase required to participate. '
            '18+." The age gate is part of the line and stays with it.'
        ),
    ),
    StillTreatment(
        key="no_salary",
        # ONE LINE, AND ITS OWN CAPTURE. Two-line headlines of similar length
        # over a shared screenshot come out close on phash -- paired with
        # `110951` and set as two lines this landed 6 from `turn_play`,
        # a margin of one. Measured across every capture and both
        # shapes: one line here is 18 from its nearest neighbour.
        shot="Screenshot 2026-09-20 111146.png",
        headline="Nobody gets a salary.",
        kicker="Anyone promising one is lying to you.",
        claim_source=(
            'may_lean_on: "Anyone promising a salary from playing games is '
            'lying to you." The strongest line this brand owns -- it is the '
            "only sentence in the category that pre-empts the reader's "
            "objection, and it is more ad-approvable rather than less."
        ),
    ),
)


def review_note() -> str:
    """One line per treatment, for the operator's record."""
    return "\n".join(
        f"{t.key:<14} {t.shot[-10:]}  {t.headline!r} / {t.kicker!r}"
        for t in STILLS
    )
