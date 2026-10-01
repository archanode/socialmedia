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

#: The fewest rungs a ladder may have.
#:
#: TWO IS NOT A CLIMB. Measured over 300 real sets: 25 ladders came out with two
#: rungs (`sue` then `pike`, `chi` then `dice`), 75 with three and 51 with four.
#: The four-rung ones are the picture the concept promises -- `pal, lace, cheap,
#: chapel` -- and a two-rung one is two words stacked with a hook on top. When a
#: set cannot reach three, the duel is tried instead, which needs only two
#: lengths and says something different rather than something thinner.
MIN_RUNGS = 3

#: Hook and call-to-action variants, chosen per item by seed (2026-10-01).
#:
#: WHY THEY VARY: identical words on every card are part of what made the cards
#: identical, and the operator asked for redesigned cards that "actually
#: differ" and use "what we learnt so far to increase engagement". What was
#: learnt is thin and is stated as thin: 8 scored word-match posts, the top two
#: both story cards on Facebook (87th percentile, n=2 -- an anecdote, not a
#: finding). So every variant here is a HYPOTHESIS the learning loop scores,
#: built only from priors already in the asset record: the duel is "the core
#: differentiator"; a question with a typed answer is the comment lever the
#: guide names. No value language -- nothing is awarded, nothing is won.
DUEL_HOOKS: tuple[str, ...] = (
    "Same letters. Same sixty seconds.",
    "Which word would YOU play?",
    "Two players. One rack. Who took it?",
)
DUEL_CTAS: tuple[str, ...] = (
    "Think fast, spell sharp.",
    "Pick a side in the comments.",
    "Can you beat both? Drop your word below.",
)
LADDER_HOOKS: tuple[str, ...] = (
    "{rungs} rungs. One to go.",
    "Can you climb to {withheld} letters?",
    "Finish the ladder.",
)
LADDER_CTAS: tuple[str, ...] = (
    "Best word in the comments. No dictionaries.",
    "Your {withheld}-letter word goes below.",
    "Answer in the comments. No peeking.",
)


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
    # `#` LINES ARE PROVENANCE, NOT WORDS. The file carries its own account of
    # where it came from and what was filtered out of it -- which matters here
    # more than usual, because "why is this word allowed and that one not" is
    # the question somebody will have. A loader that treated the header as
    # vocabulary would put `#` and `SOURCE:` on a poster.
    words = frozenset(
        line.strip().lower()
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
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
    """
    DISPLAYABLE solutions grouped by length, each group in a stable order.

    FILTERED BEFORE THE PICK, NOT AFTER, and the difference is the whole yield.
    The first version chose a word at each length from ALL solutions and then
    asked whether it was displayable -- so one obscure pick discarded the entire
    ladder, and across 100 real items only 2 survived. Choosing from the
    displayable words instead takes that to most of them, and the picture is the
    same picture: the deterministic seed still decides WHICH common word, so a
    regenerated item is still the post that was approved.

    Empty when no wordlist is installed, which is how `plan_story` comes to
    return None and the caller falls back to the ordinary card.
    """
    allowed = load_display_words()
    if allowed is None:
        return {}
    groups: dict[int, list[str]] = {}
    for word in puzzle.solutions:
        if len(word) >= MIN_DISPLAY and word.lower() in allowed:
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
    first = STORY_CONCEPTS[
        _seed(asset_slug, "story_concept", content_item_id) % len(STORY_CONCEPTS)
    ]

    # TRY THE CHOSEN CONCEPT, THEN THE OTHER. A set that cannot carry a ladder
    # can usually carry a duel, and falling back to the other CONCEPT is better
    # than falling back to the plain card -- the card is what these exist to
    # vary. The order still comes from the seed, so the same item resolves the
    # same way every time.
    order = (first, *(c for c in STORY_CONCEPTS if c != first))
    for concept in order:
        built = (
            _duel(content_item_id, asset_slug, puzzle, groups, lengths)
            if concept == "the_duel"
            else _ladder(content_item_id, asset_slug, puzzle, groups, lengths)
        )
        if built is not None:
            return built
    return None


def _duel(
    content_item_id: int,
    asset_slug: str,
    puzzle: letter_sets.LetterSet,
    groups: dict[int, list[str]],
    lengths: list[int],
) -> "DuelStory | None":
    # TWO DIFFERENT LENGTHS, AND AS CLOSE AS THE SET ALLOWS. "Yours" is the
    # longest and "theirs" is the NEXT length down, not the shortest.
    #
    # The first version took `lengths[0]` and every duel came out lopsided --
    # ACRES against EAR, SEMI against SUM. That reads as an opponent who is bad
    # at the game, which undersells the product: `gambling_positioning
    # .may_lean_on` says "beat real players at your level", and a race is only
    # worth watching if the other player was close. FLOWER against FLYER is the
    # picture; FLOWER against FEW is a walkover.
    longest = lengths[-1]
    if len(lengths) < 2:
        return None
    shorter = lengths[-2]
    yours = groups[longest][
        _seed(asset_slug, "duel_yours", content_item_id) % len(groups[longest])
    ]
    # NOT THE SAME WORD WITH LETTERS TAKEN OFF. `FORK` against `FOR`, or
    # `ACRES` against `ACRE`, reads as one word truncated rather than as two
    # players finding different things -- it makes the opponent look like they
    # ran out of time rather than thought differently. Scan from the seeded
    # index so the choice stays deterministic, and take the first candidate that
    # is not simply contained in the other.
    candidates = groups[shorter]
    start = _seed(asset_slug, "duel_theirs", content_item_id) % len(candidates)
    theirs = None
    for offset in range(len(candidates)):
        candidate = candidates[(start + offset) % len(candidates)]
        if candidate not in yours and yours not in candidate:
            theirs = candidate
            break
    if theirs is None:
        return None
    # Redundant with `_by_length`'s filter and kept anyway: this module chooses
    # and something else verifies, the same shape as the renderer re-checking
    # that a word is buildable from the tiles.
    if not _displayable([yours, theirs]):
        return None
    return DuelStory(
        letters=puzzle.letters,
        yours=yours,
        theirs=theirs,
        headline=DUEL_HOOKS[_seed(asset_slug, "duel_hook", content_item_id) % len(DUEL_HOOKS)],
        cta=DUEL_CTAS[_seed(asset_slug, "duel_cta", content_item_id) % len(DUEL_CTAS)],
    )


def _ladder(
    content_item_id: int,
    asset_slug: str,
    puzzle: letter_sets.LetterSet,
    groups: dict[int, list[str]],
    lengths: list[int],
) -> "LadderStory | None":
    # One word per length, shortest first, withholding the longest -- which is
    # the thing worth commenting under. The withheld row is the PANGRAM's
    # length, because that answer is guaranteed to exist: the set was built
    # from it.
    rungs: list[str] = []
    for length in lengths:
        if length >= len(puzzle.pangram):
            break
        words = groups[length]
        rungs.append(
            words[_seed(asset_slug, f"rung{length}", content_item_id) % len(words)]
        )
    if len(rungs) < MIN_RUNGS or not _displayable(rungs):
        return None
    withheld = len(puzzle.pangram)
    fill = {"rungs": len(rungs), "withheld": withheld}
    return LadderStory(
        letters=puzzle.letters,
        rungs=tuple(rungs),
        withheld=withheld,
        headline=LADDER_HOOKS[
            _seed(asset_slug, "ladder_hook", content_item_id) % len(LADDER_HOOKS)
        ].format(**fill),
        cta=LADDER_CTAS[
            _seed(asset_slug, "ladder_cta", content_item_id) % len(LADDER_CTAS)
        ].format(**fill),
    )


def look_seed(content_item_id: int, asset_slug: str = "word-match") -> int:
    """The seed for a card's fine variation (split angle, glow spot, ghost letter)."""
    return _seed(asset_slug, "story_look", content_item_id)


#: The stride `look_index` steps by. Coprime with `puzzle_card.STORY_LOOKS`
#: (108 = 2^2 x 3^3), so any 108 consecutive item ids get 108 different looks.
#: tests/test_story_variety.py asserts the coprimality, so a change to the
#: look count that breaks it fails loudly.
_LOOK_STRIDE = 7


def look_index(content_item_id: int) -> int:
    """
    Which of the card looks this item gets -- STEPPED, not hashed.

    A hash picks looks independently, so neighbouring posts collide by chance:
    measured 2026-10-01, 10 of 49 cards would still have been refused by the
    duplicate gate in a 2-a-day sequence. Stepping by a stride coprime with the
    number of looks guarantees consecutive ids differ, which is the property
    the gate's recent-window comparison actually needs.
    """
    return content_item_id * _LOOK_STRIDE
