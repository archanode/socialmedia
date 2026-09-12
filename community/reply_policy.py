"""
Who we may auto-answer, and who we must hand to a human -- Stage 1.5.

This module is the policy half of the own-post reply path. `community/replies.py`
owns the SECURITY boundary (is this a comment on our own post? does its body forge
a prompt delimiter?). This owns the EDITORIAL one: even on our own post, some
comments must never get an automated answer, and the decision has to be made
before a single token of spend -- so it is deterministic keyword screening, not a
model call, and it fails toward the human queue.

Why fail-closed toward a human, and why over-inclusive on purpose
------------------------------------------------------------------
The page speaks for a real-money-adjacent card game to players aged 45+. An
automated reply that lands wrong on a refund dispute, a "you took my money", an
abuse complaint, or anything touching a minor is a public, screenshot-able
mistake that the kill switch cannot un-send. So the screen is deliberately
greedy: its only failure mode is queuing a perfectly benign comment for a human,
which costs a human thirty seconds and never costs the brand a bad post. A missed
sensitive comment, by contrast, is the exact harm 1.5 exists to prevent. When in
doubt, queue.

The drafter's own `escalate_to_human` flag is the SECOND layer, for the nuance a
keyword list cannot catch. This layer runs first and free; that one runs on the
model's read of the whole comment. A comment either layer flags is queued, never
sent. Neither is a claim to have solved sentiment -- they are two cheap nets with
different holes, stacked.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: Topics that must NEVER get an automated reply -- the operator answers these by
#: hand. Money, account loss, abuse, and minors, as v2 §1.5 names them. Matched
#: as whole words (so "account" does not fire on "accountable") against the
#: lower-cased comment, word-boundary anchored. Over-inclusive by design; see the
#: module docstring. Folklore-free: this is a SAFETY routing list, not a claim
#: about which words perform -- it never touches the learning loop.
BLOCKLIST_TERMS: tuple[str, ...] = (
    # money / payments / refunds
    "refund", "refunds", "chargeback", "charge back", "charged", "billing",
    "payment", "payments", "paid", "money", "deposit", "withdraw", "withdrawal",
    "cash", "scam", "scammed", "fraud", "stole", "stolen", "rip off", "ripoff",
    "purchase", "subscription", "unsubscribe", "invoice",
    # account loss / access / security
    "hacked", "banned", "locked out", "locked me out", "can't log in",
    "cant log in", "cannot log in", "lost my account", "lost account",
    "account gone", "password", "login", "logged out", "suspended",
    # abuse / harm / legal
    "sue", "lawyer", "lawsuit", "legal action", "report you", "reported",
    "gambling", "addiction", "addicted", "self harm", "self-harm", "suicide",
    # minors
    "my kid", "my son", "my daughter", "my child", "underage", "minor",
    "12 year", "13 year", "14 year", "15 year", "16 year", "17 year",
    "year old", "years old",
)


@dataclass(frozen=True)
class ScreenVerdict:
    """
    `eligible` False means route to a human. `category` and `matched` say why,
    for the event log and the operator's review -- never a bare boolean, because
    a queued comment somebody has to explain is a queued comment somebody
    second-guesses.
    """

    eligible: bool
    category: str | None = None
    matched: str | None = None

    @property
    def reason(self) -> str:
        if self.eligible:
            return "eligible"
        return f"{self.category}:{self.matched}"


# Pre-compiled once: each term as a word-boundary pattern. `\b` around a term
# that starts/ends with a non-word char (e.g. "rip off") still anchors on the
# word edges, which is what we want.
_BLOCK_RE = re.compile(
    r"\b(" + "|".join(re.escape(t) for t in BLOCKLIST_TERMS) + r")\b",
    re.IGNORECASE,
)


def screen_comment(body: str) -> ScreenVerdict:
    """
    Decide, deterministically and for free, whether this comment may be
    auto-answered. Runs BEFORE any model spend.

    Matches the blocklist against the raw comment text. We screen the raw body,
    not the prompt-folded form: folding is a prompt-safety transform and can drop
    characters this screen wants to see, and a sensitive word is sensitive
    however the commenter spaced it. An empty or whitespace body is eligible --
    there is nothing sensitive in it, and the drafter will handle the emptiness.
    """
    text = str(body or "")
    hit = _BLOCK_RE.search(text)
    if hit is not None:
        return ScreenVerdict(eligible=False, category="blocklist", matched=hit.group(1).lower())
    return ScreenVerdict(eligible=True)
