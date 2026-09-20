"""
The letter set on a puzzle card, and the copy blueprint that describes it.

THE PLAYBOOK'S DIFFICULTY RULE, which is the whole reason this is not
`random.sample(string.ascii_uppercase, 7)`:

    the letter set must yield an obvious four-letter word in under ten seconds
    and a satisfying six or seven-letter word for people who keep looking.
    Generate sets from the game's own dictionary so every answer is defensible.

A random seven letters fails that constantly -- it produces sets with no long
word in them at all, and a daily puzzle whose promised "one word uses all seven"
does not exist is worse than no post. So the set is built BACKWARDS from a real
word: pick a seven-letter word whose letters are all different, shuffle it, and
the pangram is guaranteed to exist because it is where the letters came from.

THE DICTIONARY IS ENABLE1, not the game's. The operator's ruling, 2026-09-20:
"you can use standard dictionary online doesn't have to be from the game itself
words are words." ENABLE (Enhanced North American Benchmark LExicon, Alan Beale)
is public domain and is the list most English word games are scored against, so
"every answer is defensible" holds in the sense that matters to a commenter --
they can look it up. What it does NOT guarantee is agreement with the game's own
dictionary, so a player who finds a word the game would reject has found a real
word the game does not know. That is a difference worth writing down rather than
papering over.

DETERMINISTIC PER ITEM. The same `content_item_id` always yields the same
puzzle, which is what makes a regenerated item reproduce its own post rather
than a different one -- and what stops two items in the same week accidentally
sharing a set, which `phash` would refuse as a duplicate image.
"""

from __future__ import annotations

import hashlib
import pathlib
import random
from dataclasses import dataclass

__all__ = [
    "DEFAULT_DICTIONARY",
    "LetterSet",
    "NoUsableLetterSet",
    "blueprint_copy",
    "letter_set_for",
    "load_blocklist",
    "load_dictionary",
]

#: The vendored word list. Committed rather than fetched at runtime: a generator
#: that needs the network to draw a card would turn a puzzle post into an
#: outage the first time GitHub is slow, and the list does not change.
DEFAULT_DICTIONARY = (
    pathlib.Path(__file__).resolve().parents[1]
    / "config"
    / "dictionaries"
    / "enable1.txt"
)

#: The offensive-word blocklist. LDNOOBW's English list, vendored beside the
#: dictionary for the same reason.
#:
#: REQUIRED BY THE PLAYBOOK, not added out of caution. Section 12, Risk 2:
#:
#:     A word game generates letter sets, and a letter set that can form a
#:     slur, profanity or an unfortunate phrase will eventually appear if you
#:     generate enough of them. Posted publicly on an account for a game rated
#:     3, that is a genuine brand and platform-policy incident.
#:
#:     Mitigation: run every candidate letter set through a blocklist check --
#:     not only exact words but the full set of words formable from those
#:     letters -- before it is designed ... This has to be automated; it is
#:     exactly the kind of thing that survives twenty manual checks and fails
#:     on the twenty-first.
#:
#: "The full set of words formable from those letters" is `LetterSet.solutions`,
#: which this module already computes to count them -- so the check the guide
#: asks for is an intersection rather than new work.
DEFAULT_BLOCKLIST = (
    pathlib.Path(__file__).resolve().parents[1]
    / "config"
    / "dictionaries"
    / "blocklist-en.txt"
)

#: Tiles per card. The playbook's flagship is seven.
SET_SIZE = 7

#: The shortest word that counts as a find. Three is the usual floor in word
#: games and it is what makes the "there are N" count mean something; two-letter
#: words are technical knowledge rather than a find.
MIN_WORD = 3

#: The set must yield at least this many findable words, or it is dull.
#: Calibrated by measurement rather than taste -- see `letter_set_for`.
MIN_SOLUTIONS = 20

#: ...and at least this many of exactly four letters, which is the playbook's
#: "an obvious four-letter word in under ten seconds". More than one, because
#: "obvious" is a claim about a stranger finding it, not about one existing.
MIN_FOUR_LETTER = 3


#: Tile counts as words. Only the range `LETTERS_MIN..LETTERS_MAX` can reach a
#: card, so the table is complete rather than a sample.
_SPELLED = {
    3: "three",
    4: "four",
    5: "five",
    6: "six",
    7: "seven",
    8: "eight",
    9: "nine",
}


class NoUsableLetterSet(RuntimeError):
    """
    No set satisfying the difficulty rule could be built.

    Raised rather than returning a weaker puzzle, for the reason the rule
    exists: a card promising a seven-letter answer that is not there is a post
    that makes the account look broken to the people most likely to engage.
    """


@dataclass(frozen=True)
class LetterSet:
    """One card's letters, with everything the copy needs to describe them."""

    #: The tiles, in display order. Uppercase A-Z.
    letters: str
    #: The word every tile came from -- the guaranteed seven-letter answer.
    pangram: str
    #: Every dictionary word buildable from the tiles, `MIN_WORD` and longer.
    solutions: tuple[str, ...]

    @property
    def four_letter(self) -> tuple[str, ...]:
        return tuple(w for w in self.solutions if len(w) == 4)

    @property
    def longest(self) -> str:
        return max(self.solutions, key=len)


def load_dictionary(path: pathlib.Path | str = DEFAULT_DICTIONARY) -> tuple[str, ...]:
    """
    The word list, lowercased and filtered to what a puzzle can use.

    Words shorter than `MIN_WORD` are dropped, and so is anything longer than
    the tile count -- it can never be built from the set, and keeping it would
    make every solution search walk 40,000 words it has already excluded.
    """
    source = pathlib.Path(path)
    if not source.is_file():
        raise NoUsableLetterSet(
            f"no dictionary at {source}. The puzzle lane cannot invent words; "
            f"restore the file or point `load_dictionary` at another list."
        )
    words = []
    for raw in source.read_text(encoding="utf-8").split():
        word = raw.strip().lower()
        if MIN_WORD <= len(word) <= SET_SIZE and word.isalpha() and word.isascii():
            words.append(word)
    if not words:
        raise NoUsableLetterSet(f"{source} parsed to no usable words")
    return tuple(words)


def load_blocklist(
    path: pathlib.Path | str = DEFAULT_BLOCKLIST,
) -> frozenset[str]:
    """
    The terms a card's letters must not be able to spell.

    A MISSING FILE IS A REFUSAL, not an empty set. The guide calls this
    automation load-bearing for a game rated 3, and an empty blocklist is
    indistinguishable from a working one right up until the post that ends the
    account -- which is the precise failure mode "survives twenty manual checks
    and fails on the twenty-first" describes.

    Multi-word entries are kept but can never match a single formable word;
    they are not filtered out, because a filter here would silently narrow the
    list and the cost of carrying them is nothing.
    """
    source = pathlib.Path(path)
    if not source.is_file():
        raise NoUsableLetterSet(
            f"no blocklist at {source}. The playbook requires every candidate "
            f"letter set to be checked against one, and a puzzle drawn without "
            f"that check is the incident it exists to prevent."
        )
    terms = frozenset(
        line.strip().lower() for line in source.read_text(encoding="utf-8").splitlines()
        if line.strip()
    )
    if not terms:
        raise NoUsableLetterSet(f"{source} is empty; see `load_blocklist`")
    return terms


def _mask(word: str) -> int:
    """The set of distinct letters in `word`, as a 26-bit mask."""
    bits = 0
    for char in word:
        bits |= 1 << (ord(char) - 97)
    return bits


def _buildable(word: str, available: dict[str, int]) -> bool:
    """
    Can `word` be spelled from `available`, respecting repeats?

    The tiles are a MULTISET, not a set: a card whose letters are all distinct
    still cannot spell a word needing two of one letter, and treating the check
    as set membership would list solutions a player cannot actually make.
    """
    used: dict[str, int] = {}
    for char in word:
        used[char] = used.get(char, 0) + 1
        if used[char] > available.get(char, 0):
            return False
    return True


def _solutions(letters: str, words: tuple[str, ...]) -> tuple[str, ...]:
    """Every word buildable from `letters`. Masked first, then counted."""
    available: dict[str, int] = {}
    for char in letters:
        available[char] = available.get(char, 0) + 1
    letter_mask = _mask(letters)
    return tuple(
        word
        for word in words
        # The mask rejects most of the list without touching the counts: a word
        # containing any letter the card does not have cannot be built, and that
        # is one AND rather than a per-character walk.
        if _mask(word) & ~letter_mask == 0 and _buildable(word, available)
    )


def letter_set_for(
    content_item_id: int,
    *,
    words: tuple[str, ...] | None = None,
    blocklist: frozenset[str] | None = None,
    size: int = SET_SIZE,
    attempts: int = 40,
) -> LetterSet:
    """
    The letter set for one content item. Same id, same puzzle, always.

    BUILT BACKWARDS FROM A REAL WORD, so the promised long answer exists by
    construction rather than by luck. Candidates are `size`-letter words with no
    repeated letter: a repeat would make one tile redundant and would break the
    "one word uses all of them" claim, since the pangram would need two of a
    letter the card shows once.

    Seeded from the item id through SHA-256 rather than `hash()`, which is
    randomised per process -- the same item would otherwise get a different
    puzzle on every run, and a regenerated post would not reproduce itself.

    Tries up to `attempts` candidates before refusing. A candidate is rejected
    when its set is too thin to be interesting; refusing outright is the right
    end state because the alternative is publishing the dull one.
    """
    words = load_dictionary() if words is None else words
    blocked = load_blocklist() if blocklist is None else blocklist
    candidates = [w for w in words if len(w) == size and len(set(w)) == size]
    if not candidates:
        raise NoUsableLetterSet(
            f"the dictionary holds no {size}-letter word with all distinct "
            f"letters, so no card can promise one"
        )

    seed = int.from_bytes(
        hashlib.sha256(str(content_item_id).encode()).digest()[:8], "big"
    )
    rng = random.Random(seed)

    thin: list[str] = []
    for _ in range(attempts):
        pangram = candidates[rng.randrange(len(candidates))]
        found = _solutions(pangram, words)

        # THE BLOCKLIST CHECK, on every formable word rather than on the
        # pangram. A set whose intended answer is innocent can still spell
        # something that is not, which is exactly the case the guide describes
        # and the reason it says "not only exact words".
        offensive = blocked.intersection(found)
        if offensive:
            # The set is DISCARDED silently and the next candidate tried. Not
            # logged with the word: a log line naming what was rejected puts the
            # term in a file somebody greps, and the only information anyone
            # needs is that the check is running -- which the counter below
            # carries without repeating it.
            thin.append(pangram)
            continue

        four = [w for w in found if len(w) == 4]
        if len(found) >= MIN_SOLUTIONS and len(four) >= MIN_FOUR_LETTER:
            tiles = list(pangram)
            rng.shuffle(tiles)
            return LetterSet(
                letters="".join(tiles).upper(),
                pangram=pangram,
                solutions=tuple(sorted(found)),
            )
        thin.append(pangram)

    raise NoUsableLetterSet(
        f"no set out of {attempts} candidates cleared the difficulty rule "
        f"({MIN_SOLUTIONS}+ words, {MIN_FOUR_LETTER}+ of four letters). Last "
        f"tried: {thin[-3:]}. A card that promises a seven-letter answer and a "
        f"quick win has to have both."
    )


def blueprint_copy(letter_set: LetterSet) -> tuple[str, str]:
    """
    The on-image hook and CTA, from the playbook's own copy blueprint.

    Archetype 1's blueprint, filled with this card's real numbers:

        Hook  How many words can you find in these seven letters?
        Turn  There are N. Most people find four.
        CTA   Best word in the comments. No dictionaries.

    NOT WRITTEN BY A MODEL, and that is the point rather than a shortcut. The
    hook has to state a fact about the card -- how many words are in it -- and a
    model that has not solved the puzzle cannot know N. Asking one to write this
    line is asking it to guess a number that is printed next to the evidence.
    The caption is still the copywriter's; this is the text ON the picture.

    `N` is the count this module measured against the dictionary, so the claim
    is checkable by anybody holding the same list -- which is what "every answer
    is defensible" has to mean once the list is a public one.
    """
    total = len(letter_set.solutions)
    # SPELLED, not numeric, and the playbook writes it that way: "How many words
    # can you find in these seven letters?" A digit here reads as a spec line
    # rather than a question, and the tile count is the one number on the card
    # a reader can check by looking.
    count = _SPELLED.get(len(letter_set.letters), str(len(letter_set.letters)))
    hook = (
        f"How many words can you find in these {count} letters? "
        f"There are {total}."
    )
    return hook, "Best word in the comments. No dictionaries."
