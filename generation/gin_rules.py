"""
Gin rummy as Gin Rummy Super scores it: cards, melds, deadwood, and the scoring.

WHY THIS EXISTS. The Hand Puzzle (playbook archetype 1) asks "which card goes?"
in public, under the brand, to an audience whose whole motivation is being good
at this game. A puzzle whose answer is wrong is worse than no post. So the answer
is COMPUTED here -- minimum deadwood over every meld arrangement -- never written
by a model, and a puzzle is only offered when its best discard is unique.

THE SCORING, operator 2026-10-06, derived from ~30k live `round_end` rows (round
1 of each game, last 10 days). Evidence tag [E]: a disclosed method over the
game's own data, not a rules screen. Held in `config/assets/ginrummysuper.yaml`
under `gin_rules` and loaded from there; the numbers below are the reference the
tests compare against.

  knock limit 10 · knock win = difference · undercut = 25 + difference, a tie
  goes to the defender · gin = 25 + opponent deadwood · SUPER GIN = 31 +
  opponent deadwood (not the 30/31 "big gin" of other apps) · games to 1, 10,
  30 or 50 points.

OPEN AND EXCLUDED: whether a defender may lay off against a gin. About 14% of
gins score exactly 25, which is either lay-offs against gin (standard rules
forbid it) or a 25-point floor; the data cannot tell them apart. Nothing in this
module computes lay-offs, and no puzzle or rule card may depend on them, until a
developer confirms from the scoring code.
"""

from __future__ import annotations

import dataclasses
import itertools
import random
from typing import Iterable, Sequence

__all__ = [
    "Card",
    "Hand",
    "best_melds",
    "deadwood",
    "discard_puzzle",
    "parse",
    "RANKS",
    "SUITS",
]

RANKS = ("A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K")
SUITS = ("S", "H", "D", "C")
SUIT_GLYPH = {"S": "♠", "H": "♥", "D": "♦", "C": "♣"}
SUIT_NAME = {"S": "spades", "H": "hearts", "D": "diamonds", "C": "clubs"}
RANK_NAME = {"A": "ace", "J": "jack", "Q": "queen", "K": "king"}


@dataclasses.dataclass(frozen=True, order=True)
class Card:
    rank: int  # 1 (ace) .. 13 (king)
    suit: str

    @property
    def value(self) -> int:
        return min(self.rank, 10)

    @property
    def label(self) -> str:
        return RANKS[self.rank - 1]

    @property
    def glyph(self) -> str:
        return SUIT_GLYPH[self.suit]

    @property
    def red(self) -> bool:
        return self.suit in ("H", "D")

    def __str__(self) -> str:
        return f"{self.label}{self.glyph}"

    def spoken(self) -> str:
        """'9 of clubs', 'queen of hearts' -- how a player says it."""
        return f"{RANK_NAME.get(self.label, self.label)} of {SUIT_NAME[self.suit]}"


Hand = tuple[Card, ...]


def parse(text: str) -> Hand:
    """'AS 2S 3S 10H' -> cards. Rank then suit letter."""
    cards = []
    for token in text.split():
        rank, suit = token[:-1].upper(), token[-1].upper()
        cards.append(Card(RANKS.index(rank) + 1, suit))
    return tuple(cards)


def _candidate_melds(cards: Sequence[Card]) -> list[frozenset[Card]]:
    melds: list[frozenset[Card]] = []
    by_rank: dict[int, list[Card]] = {}
    by_suit: dict[str, list[Card]] = {}
    for card in cards:
        by_rank.setdefault(card.rank, []).append(card)
        by_suit.setdefault(card.suit, []).append(card)
    for same in by_rank.values():
        for size in (3, 4):
            melds.extend(frozenset(c) for c in itertools.combinations(same, size))
    for suited in by_suit.values():
        ranks = {c.rank: c for c in suited}
        # Runs: 3+ consecutive ranks, ace LOW only (A-2-3, never Q-K-A).
        for start in range(1, 12):
            run = []
            for rank in range(start, 14):
                if rank not in ranks:
                    break
                run.append(ranks[rank])
                if len(run) >= 3:
                    melds.append(frozenset(run))
    return melds


def best_melds(cards: Iterable[Card]) -> tuple[int, tuple[frozenset[Card], ...]]:
    """(minimum deadwood, the melds achieving it). Exhaustive; hands are small."""
    cards = tuple(cards)
    melds = _candidate_melds(cards)
    total = sum(c.value for c in cards)
    best = (total, ())

    def search(start: int, used: frozenset[Card], chosen: tuple, melded: int) -> None:
        nonlocal best
        dead = total - melded
        if dead < best[0]:
            best = (dead, chosen)
        for i in range(start, len(melds)):
            meld = melds[i]
            if meld & used:
                continue
            search(i + 1, used | meld, chosen + (meld,), melded + sum(c.value for c in meld))

    search(0, frozenset(), (), 0)
    return best


def deadwood(cards: Iterable[Card]) -> int:
    return best_melds(cards)[0]


@dataclasses.dataclass(frozen=True)
class Puzzle:
    hand: Hand            # the 10 cards held before the draw
    drawn: Card           # the 11th card just drawn
    answer: Card          # the unique best discard
    deadwood_after: int   # deadwood once the answer is thrown
    runner_up: Card       # the most tempting wrong discard
    runner_up_deadwood: int
    melds_after: tuple[frozenset[Card], ...]

    @property
    def can_knock(self) -> bool:
        return self.deadwood_after <= 10

    def plain_explanation(self) -> str:
        """The answer in words only -- no suit glyphs -- for body type and copy."""
        plural = {"A": "aces", "J": "jacks", "Q": "queens", "K": "kings", "6": "sixes"}
        parts = []
        for meld in self.melds_after:
            cards = sorted(meld, key=lambda c: c.rank)
            if len({c.rank for c in cards}) == 1:
                label = cards[0].label
                parts.append(f"a set of {plural.get(label, label + 's')}")
            else:
                parts.append(
                    f"a {'-'.join(c.label for c in cards)} run of {SUIT_NAME[cards[0].suit]}"
                )
        kept = ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1]
        outcome = (
            "that's gin" if self.deadwood_after == 0
            else f"you're left with {self.deadwood_after} deadwood"
            + (", low enough to knock" if self.can_knock else "")
        )
        return (
            f"Throw the {self.answer.spoken()}. You keep {kept}, and {outcome}. "
            f"Throwing the {self.runner_up.spoken()} instead leaves "
            f"{self.runner_up_deadwood}."
        )

    def explanation(self) -> str:
        groups = "; ".join(
            " ".join(str(c) for c in sorted(m, key=lambda c: (c.suit, c.rank)))
            for m in self.melds_after
        )
        outcome = (
            "gin" if self.deadwood_after == 0
            else f"{self.deadwood_after} deadwood, "
                 + ("low enough to knock" if self.can_knock else "not yet knockable")
        )
        return (
            f"Throw the {self.answer.spoken()}. That leaves {outcome}"
            f" (melds: {groups}). Throwing the {self.runner_up.spoken()} instead "
            f"leaves {self.runner_up_deadwood}."
        )


def _ace_high_could_matter(cards: Sequence[Card]) -> bool:
    """True if an ace shares a suit with a king plus a queen or a two."""
    for ace in (c for c in cards if c.rank == 1):
        suited = {c.rank for c in cards if c.suit == ace.suit}
        if 13 in suited and (12 in suited or 2 in suited):
            return True
    return False


def discard_puzzle(seed: int, *, max_tries: int = 20000) -> Puzzle:
    """
    A deterministic Hand Puzzle from `seed`: 10 held + 1 drawn, with a UNIQUE
    best discard that leaves a knockable hand, and a tempting runner-up at least
    two points worse. Refuses rather than publish an ambiguous puzzle.
    """
    rng = random.Random(seed)
    deck = [Card(r, s) for s in SUITS for r in range(1, 14)]
    for _ in range(max_tries):
        eleven = rng.sample(deck, 11)
        hand, drawn = tuple(eleven[:10]), eleven[10]
        scores = []
        for card in eleven:
            rest = [c for c in eleven if c != card]
            scores.append((best_melds(rest)[0], card))
        scores.sort(key=lambda s: (s[0], s[1].rank, s[1].suit))
        best_dw, answer = scores[0]
        second_dw, runner = scores[1]
        if not (1 <= best_dw <= 10):        # knockable, and not trivially gin
            continue
        if second_dw - best_dw < 2:         # unique, and not a coin-flip
            continue
        if answer == drawn:                  # "throw what you drew" is no puzzle
            continue
        # ACE-HIGH IS UNCONFIRMED for GRS: the operator's round_end analysis
        # fixed the scoring, not whether Q-K-A or K-A-2 runs exist. A hand
        # where such a run is even possible could have a different answer under
        # the other rule, so it is never offered.
        if _ace_high_could_matter(eleven):
            continue
        # The answer must not be the single highest card -- a puzzle a
        # beginner solves by "drop the king" proves nothing.
        if answer.value == max(c.value for c in eleven) and answer.value >= 10:
            continue
        melds = best_melds([c for c in eleven if c != answer])[1]
        if len(melds) < 2:
            continue
        return Puzzle(hand, drawn, answer, best_dw, runner, second_dw, melds)
    raise RuntimeError(f"no unambiguous puzzle found for seed {seed}")
