"""
Which story a Word Match `story_image` is, and the words it shows.

`config/assets/word-match.yaml` -> `story_concepts`. The drawn card asks "how
many words can you find in these seven letters" -- a SOLO PUZZLE -- while the
product is a real-time 1v1 race. `content_pillars` calls `the_duel` "safe to
claim AND the core differentiator", and until 2026-09-27 nothing in this system
drew it.

SELECTION IS DETERMINISTIC, on `gameplay.creative_for`'s rule and for its
reason: the same item always resolves to the same concept and the same words, so
an item regenerated after a crash is the post that was approved rather than a
different one that happens to pass the same gates.

THE WORDS ARE NEVER INVENTED. Every one comes from `LetterSet.solutions`, which
is "every dictionary word buildable from the tiles" -- so a duel cannot show a
word the shared set does not make, and the renderer refuses one anyway. That
double check is deliberate: this module chooses, `puzzle_card` verifies, and the
drawn lane's whole claim is that its letters are right by construction.

NO VALUE LANGUAGE IS PRODUCED HERE. `never_say.real_world_value` is the leg of
Apple's three-part gambling test Word Match does not have, and language alone
can create the appearance of it. These concepts describe a race and a climb;
nothing is awarded.
"""

from __future__ import annotations

import dataclasses
import functools
import hashlib
import pathlib

from generation import letter_sets

__all__ = [
    "DISPLAY_WORDLIST",
    "DuelStory",
    "LadderStory",
    "STORY_CONCEPTS",
    "load_display_words",
    "plan_story",
]

#: Words these concepts are allowed to PUT ON SCREEN.
#:
#: THE DICTIONARY THAT DECIDES VALIDITY IS THE WRONG ONE FOR DISPLAY, and this
#: is the whole reason this file exists. `letter_sets` uses ENABLE1 -- 172,823
#: words, the Scrabble list -- which is exactly right for "is this a word the
#: player could have made" and exactly wrong for "should this be on a poster".
#: Sampling 24 real sets on 2026-09-27 produced `supe`, `coden`, `codein`,
#: `arf`, `carneys`, `recta` and `sec` alongside perfectly good words like
#: `racket`, `gambit` and `trail`.
#:
#: The existing card never had this exposure: it shows a COUNT, so an obscure
#: solution inflates a number nobody can see. These concepts show the words
#: themselves, which is a new kind of claim about what the game is like.
#:
#: NO FREQUENCY SOURCE IS VENDORED YET and none was invented. There is no
#: offline word-frequency data in this repo or its environment, and a heuristic
#: for "looks common" would be a guess wearing a filter's clothes -- the exact
#: move the evidence discipline forbids. So until this file exists,
#: `plan_story` returns None and the caller draws the ordinary card, which is
#: safe because it displays no words at all.
#:
#: One word per line, lowercase. A list of the few thousand most frequent
#: English words is the right shape.
DISPLAY_WORDLIST = (
    pathlib.Path(__file__).resolve().parents[1]
    / "config"
    / "dictionaries"
    / "common-en.txt"
)

#: The concepts this module can draw, in the order `story_concepts` lists them.
#: `one_word`, `the_streak` and `think_fast` are declared in the asset record
#: and not built yet -- `the_streak` needs operator captures of the real album.
STORY_CONCEPTS: tuple[str, ...] = ("the_duel", "the_ladder")

#: The shortest word either concept will display.
#:
#: THREE-LETTER WORDS ARE THE BOTTOM RUNG AND NOTHING LESS. `letter_sets`
#: already refuses shorter, and a two-letter word on screen reads as a filler
#: rather than as an answer.
MIN_DISPLAY = 3


@dataclasses.dataclass(frozen=True)
class DuelStory:
    """The shared set and the two words built from it."""

    letters: str
    yours: str
    theirs: str
    headline: str
    cta: str

    concept = "the_duel"

    @property
    def key(self) -> str:
        return f"duel-{self.yours.lower()}-{self.theirs.lower()}"


@dataclasses.dataclass(frozen=True)
class LadderStory:
    """Words of increasing length, and the length of the one withheld."""

    letters: str
    rungs: tuple[str, ...]
    withheld: int
    headline: str
    cta: str

    concept = "the_ladder"

    @property
    def key(self) -> str:
        return f"ladder-{'-'.join(w.lower() for w in self.rungs)}"


@functools.lru_cache(maxsize=1)
def load_display_words() -> frozenset[str] | None:
    """
    The words allowed on screen, or None when no list is installed.

    None is not an error and must not be treated as one: it is the honest state
    of a system that has a validity dictionary and no frequency data. The caller
    falls back to the ordinary card.
    """
    try:
        text = DISPLAY_WORDLIST.read_text(encoding="utf-8")
    except OSError:
        return None
    words = frozenset(
        line.strip().lower() for line in text.splitlines() if line.strip()
    )
    return words or None


def _displayable(words: "list[str] | tuple[str, ...]") -> bool:
    """Every one of these may go on screen. False when no list is installed."""
    allowed = load_display_words()
    if allowed is None:
        return False
    return all(word.lower() in allowed for word in words)


def _seed(asset_slug: str, what: str, content_item_id: int) -> int:
    """`gameplay.creative_for`'s seed rule, kept identical on purpose."""
    return int.from_bytes(
        hashlib.sha256(
            f"{asset_slug}:{what}:{content_item_id}".encode()
        ).digest()[:8],
        "big",
    )


def _by_length(puzzle: letter_sets.LetterSet) -> dict[int, list[str]]:
    """Solutions grouped by length, each group in a stable order."""
    groups: dict[int, list[str]] = {}
    for word in puzzle.solutions:
        if len(word) >= MIN_DISPLAY:
            groups.setdefault(len(word), []).append(word)
    for words in groups.values():
        words.sort()
    return groups


def plan_story(
    content_item_id: int, asset_slug: str = "word-match"
) -> DuelStory | LadderStory | None:
    """
    The story this item is, or None when its letters cannot carry one.

    NONE RATHER THAN A FALLBACK. A set with only three-letter solutions makes a
    ladder with one rung and a duel between two words of the same length --
    neither is the picture the concept promises, and drawing it anyway would be
    the format quietly degrading rather than the caller choosing something else.
    The caller falls back to the ordinary card, which that set can carry.
    """
    puzzle = letter_sets.letter_set_for(content_item_id)
    groups = _by_length(puzzle)
    if len(groups) < 2:
        return None

    lengths = sorted(groups)
    concept = STORY_CONCEPTS[
        _seed(asset_slug, "story_concept", content_item_id) % len(STORY_CONCEPTS)
    ]

    if concept == "the_duel":
        # TWO DIFFERENT LENGTHS, longest for "yours". The picture's argument is
        # that two people saw the same letters and found different things; two
        # words of equal length blunts it, and the longer one reading as the
        # viewer's is the flattering half of a duel nobody loses anything in.
        longest, shorter = lengths[-1], lengths[0]
        yours = groups[longest][
            _seed(asset_slug, "duel_yours", content_item_id) % len(groups[longest])
        ]
        theirs = groups[shorter][
            _seed(asset_slug, "duel_theirs", content_item_id) % len(groups[shorter])
        ]
        if not _displayable([yours, theirs]):
            return None
        return DuelStory(
            letters=puzzle.letters,
            yours=yours,
            theirs=theirs,
            headline="Same letters. Same sixty seconds.",
            cta="Think fast, spell sharp.",
        )

    # THE LADDER climbs one word per length, shortest first, and withholds the
    # longest -- which is the thing worth commenting under. The withheld row is
    # the PANGRAM's length, because that answer is guaranteed to exist: the set
    # was built from it.
    rungs: list[str] = []
    for length in lengths:
        if length >= len(puzzle.pangram):
            break
        words = groups[length]
        rungs.append(
            words[_seed(asset_slug, f"rung{length}", content_item_id) % len(words)]
        )
    if len(rungs) < 2 or not _displayable(rungs):
        return None
    return LadderStory(
        letters=puzzle.letters,
        rungs=tuple(rungs),
        withheld=len(puzzle.pangram),
        headline=f"{len(rungs)} rungs. One to go.",
        cta="Best word in the comments. No dictionaries.",
    )
