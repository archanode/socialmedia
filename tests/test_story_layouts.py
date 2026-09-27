"""
The duel and the ladder: two story layouts drawn for a tall frame.

WHY THEY EXIST. `config/assets/word-match.yaml` -> `story_concepts`. The drawn
card asks "how many words can you find in these seven letters", which is a SOLO
PUZZLE -- and Word Match is a real-time 1v1 race. `content_pillars` calls
`the_duel` "safe to claim AND the core differentiator" and nothing in this
system had ever drawn it: the flagship format was describing a different game
than the one being installed.

They are also built FOR 9:16 rather than fitted into it. `story_image` joined
the drawn lane on 2026-09-27 and renders the feed card at story size, which
leaves large empty bands above and below the tile row.

WHAT IS NOT TESTED HERE: that the pictures are attractive. `tests/
test_puzzle_card.py` sets the precedent -- geometry and refusals are checkable,
composition is looked at. Both of these were rendered and opened before this
file was written.
"""

from __future__ import annotations

import pytest
from PIL import Image

from generation.brand_kit import load_brand_kit
from generation.puzzle_card import (
    PuzzleCardRefused,
    _row_width_for,
    _tile_size,
    render_duel_story,
    render_ladder_story,
)

STORY = (1080, 1920)


@pytest.fixture()
def kit():
    return load_brand_kit("word-match")


# ---------------------------------------------------------------------------
# The duel
# ---------------------------------------------------------------------------


def test_the_duel_draws_at_story_size(kit, tmp_path):
    out = render_duel_story(
        tmp_path / "duel.jpg",
        brand_kit=kit,
        letters="SNAPLET",
        yours="PLANETS",
        theirs="PASTEL",
        headline="Same letters. Same sixty seconds.",
        cta="Think fast, spell sharp.",
    )
    with Image.open(out) as card:
        assert card.size == STORY


def test_a_duel_refuses_a_word_the_letters_cannot_build(kit, tmp_path):
    """
    THE GUARD THAT MATTERS MOST HERE.

    The drawn lane's entire argument is that the letters are correct by
    construction -- it exists because the image model garbled this asset's
    letters 41% of the time. A duel that displays a word the shared set cannot
    spell would give that away in the one format whose whole point is that it
    cannot be wrong.
    """
    with pytest.raises(PuzzleCardRefused) as excinfo:
        render_duel_story(
            tmp_path / "bad.jpg",
            brand_kit=kit,
            letters="SNAPLET",
            yours="ZEBRA",  # no Z, no B, no R
            theirs="PASTEL",
            headline="Same letters.",
        )
    assert "ZEBRA" in str(excinfo.value)


def test_a_duel_refuses_reusing_a_tile_it_does_not_have(kit, tmp_path):
    """
    One tile, one use. "PASSES" needs three S and the set has one, so the word
    is unbuildable even though every letter in it appears somewhere.
    """
    with pytest.raises(PuzzleCardRefused):
        render_duel_story(
            tmp_path / "bad.jpg",
            brand_kit=kit,
            letters="SNAPLET",
            yours="PASSES",
            theirs="PLANE",
            headline="Same letters.",
        )


def test_a_duel_needs_a_hook(kit, tmp_path):
    with pytest.raises(PuzzleCardRefused):
        render_duel_story(
            tmp_path / "bad.jpg",
            brand_kit=kit,
            letters="SNAPLET",
            yours="PLANETS",
            theirs="PASTEL",
            headline="   ",
        )


# ---------------------------------------------------------------------------
# The ladder
# ---------------------------------------------------------------------------


def test_the_ladder_draws_at_story_size(kit, tmp_path):
    out = render_ladder_story(
        tmp_path / "ladder.jpg",
        brand_kit=kit,
        rungs=["NAP", "PLAN", "PLANE", "PASTEL"],
        withheld=7,
        headline="Four rungs. One to go.",
        cta="Best word in the comments.",
    )
    with Image.open(out) as card:
        assert card.size == STORY


def test_a_ladder_must_climb(kit, tmp_path):
    """
    Shortest first, and refused otherwise. The picture's whole argument is the
    climb -- rungs in any other order is a list of words with a hook on top.
    """
    with pytest.raises(PuzzleCardRefused) as excinfo:
        render_ladder_story(
            tmp_path / "bad.jpg",
            brand_kit=kit,
            rungs=["PASTEL", "NAP", "PLAN"],
            headline="Four rungs.",
        )
    assert "shortest first" in str(excinfo.value)


def test_a_ladder_needs_more_than_one_rung(kit, tmp_path):
    with pytest.raises(PuzzleCardRefused):
        render_ladder_story(
            tmp_path / "bad.jpg", brand_kit=kit, rungs=["NAP"], headline="One."
        )


def test_the_withheld_row_is_optional(kit, tmp_path):
    out = render_ladder_story(
        tmp_path / "no-slots.jpg",
        brand_kit=kit,
        rungs=["NAP", "PLAN", "PLANE"],
        headline="Three rungs.",
    )
    with Image.open(out) as card:
        assert card.size == STORY


# ---------------------------------------------------------------------------
# One tile size across rows -- what makes a ladder read as a ladder
# ---------------------------------------------------------------------------


def test_every_rung_gets_the_same_tile_size():
    """
    `_row_width_for` inverts `_tile_size` so a caller can ask for a specific
    tile and get it at any word length.

    Without it each row sizes itself from the full content width, and a
    three-letter rung comes back with tiles twice the height of the
    seven-letter one below it -- which reads as several designs stacked rather
    than as one climb. This is the arithmetic that stops that, so it is checked
    rather than eyeballed.
    """
    height = STORY[1]
    target = _tile_size(7, content_width=1000, canvas_height=height)
    for count in (3, 4, 5, 6, 7):
        span = _row_width_for(target, count)
        got = _tile_size(count, content_width=span, canvas_height=height)
        assert abs(got - target) <= 1, (
            f"a {count}-letter row came back at {got}px against {target}px"
        )


# ---------------------------------------------------------------------------
# Choosing the concept, and refusing to show a word nobody knows
# ---------------------------------------------------------------------------


def test_no_story_is_planned_without_a_display_wordlist(monkeypatch, tmp_path):
    """
    THE GATE THAT KEEPS `codein` OFF A POSTER.

    `letter_sets` uses ENABLE1 -- the Scrabble list, 172,823 words -- which is
    right for "could the player have made this" and wrong for "should this be
    on screen". Sampling 24 real sets produced `supe`, `coden`, `codein`, `arf`
    and `carneys` next to `racket`, `gambit` and `trail`.

    The existing card never had this exposure because it shows a COUNT. These
    concepts show the words, so they are gated on a list that does not exist
    yet -- and with no list, no story is planned and the caller draws the
    ordinary card. A missing list costs variety, never a bad post.
    """
    from generation import story_concepts

    monkeypatch.setattr(
        story_concepts, "DISPLAY_WORDLIST", tmp_path / "absent.txt"
    )
    story_concepts.load_display_words.cache_clear()
    try:
        assert story_concepts.load_display_words() is None
        assert all(
            story_concepts.plan_story(i) is None for i in range(400, 430)
        ), "a story was planned with no list saying its words are readable"
    finally:
        story_concepts.load_display_words.cache_clear()


def test_a_story_is_planned_once_the_words_are_allowed(monkeypatch, tmp_path):
    """
    The gate opens, and what comes out is deterministic and buildable.

    The words are checked against the puzzle's own solutions, which is the
    property `render_duel_story` also enforces -- this module chooses and the
    renderer verifies, so neither is the only thing standing between the letters
    and a wrong word.
    """
    from generation import letter_sets, story_concepts

    wordlist = tmp_path / "common.txt"
    wordlist.write_text(
        "\n".join(
            ["bag", "magi", "begat", "gambit", "girl", "trail", "racket",
             "ark", "kite", "doe", "done", "boar", "abode", "plan", "plane"]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(story_concepts, "DISPLAY_WORDLIST", wordlist)
    story_concepts.load_display_words.cache_clear()
    try:
        planned = [
            (i, story_concepts.plan_story(i))
            for i in range(400, 460)
        ]
        made = [(i, p) for i, p in planned if p is not None]
        assert made, "the gate never opened even with matching words"

        for item_id, story in made:
            # Deterministic: the same item is the same post on a re-run.
            again = story_concepts.plan_story(item_id)
            assert again.key == story.key

            solutions = set(letter_sets.letter_set_for(item_id).solutions)
            words = (
                [story.yours, story.theirs]
                if story.concept == "the_duel"
                else list(story.rungs)
            )
            for word in words:
                assert word in solutions, (
                    f"{word!r} is not buildable from item {item_id}'s letters"
                )
    finally:
        story_concepts.load_display_words.cache_clear()


def test_a_ladder_plan_climbs_and_withholds_the_longest(monkeypatch, tmp_path):
    from generation import story_concepts

    wordlist = tmp_path / "common.txt"
    wordlist.write_text(
        "\n".join(["bag", "magi", "begat", "gambit"]), encoding="utf-8"
    )
    monkeypatch.setattr(story_concepts, "DISPLAY_WORDLIST", wordlist)
    story_concepts.load_display_words.cache_clear()
    try:
        ladders = [
            p
            for p in (story_concepts.plan_story(i) for i in range(400, 460))
            if p is not None and p.concept == "the_ladder"
        ]
        assert ladders, "no ladder was planned from the probe list"
        for ladder in ladders:
            lengths = [len(w) for w in ladder.rungs]
            assert lengths == sorted(lengths), lengths
            assert ladder.withheld > lengths[-1], (
                "the withheld answer must be longer than the last rung, or the "
                "picture is not withholding anything"
            )
    finally:
        story_concepts.load_display_words.cache_clear()


def test_the_installed_wordlist_carries_no_banned_vocabulary():
    """
    A statement about the file that ships, not about the loader.

    `never_say.real_world_value` is the leg of Apple's three-part gambling test
    Word Match does not have, and a ladder rung reading WIN, BET, ODDS or
    PAYOUT would create the appearance of it in the creative itself. The build
    filters these out; this asserts the artifact actually has them removed, so
    a regenerated list cannot quietly reintroduce them.
    """
    from generation.story_concepts import load_display_words

    words = load_display_words()
    if words is None:
        pytest.skip("no display wordlist installed")
    for term in ("win", "bet", "odds", "payout", "stake", "casino",
                 "jackpot", "wager", "prize", "cash"):
        assert term not in words, f"{term!r} may not be shown on a Word Match post"


def test_a_duel_is_close_and_not_a_truncation():
    """
    Two properties the pictures need, measured over real sets.

    CLOSE, because `may_lean_on` says "beat real players at your level" and a
    race is only worth watching if the other player was near. The first version
    took the SHORTEST length and produced ACRES against EAR.

    NOT A TRUNCATION, because FORK against FOR reads as one word with letters
    taken off -- an opponent who ran out of time rather than thought
    differently.
    """
    from generation.story_concepts import load_display_words, plan_story

    if load_display_words() is None:
        pytest.skip("no display wordlist installed")
    duels = [
        p
        for p in (plan_story(i) for i in range(400, 700))
        if p is not None and p.concept == "the_duel"
    ]
    assert duels, "no duels planned from the installed list"
    for duel in duels:
        assert len(duel.yours) > len(duel.theirs)
        assert duel.theirs not in duel.yours and duel.yours not in duel.theirs, (
            f"{duel.yours}/{duel.theirs} is one word truncated"
        )


def test_no_ladder_is_shorter_than_a_climb():
    from generation.story_concepts import MIN_RUNGS, load_display_words, plan_story

    if load_display_words() is None:
        pytest.skip("no display wordlist installed")
    ladders = [
        p
        for p in (plan_story(i) for i in range(400, 700))
        if p is not None and p.concept == "the_ladder"
    ]
    assert ladders
    assert all(len(p.rungs) >= MIN_RUNGS for p in ladders)
