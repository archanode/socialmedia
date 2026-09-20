"""
The letter set: the difficulty rule, the blocklist, and determinism.

THE THREE CLAIMS THIS FILE CHECKS, each of which the playbook makes explicitly:

  * the set yields "an obvious four-letter word in under ten seconds and a
    satisfying six or seven-letter word for people who keep looking";
  * every candidate is run "through a blocklist check -- not only exact words
    but the full set of words formable from those letters";
  * the same post reproduces the same puzzle, which is what stops a regenerated
    item publishing a different one and what stops two items colliding into a
    `phash` duplicate.
"""

from __future__ import annotations

import pytest

from generation.letter_sets import (
    MIN_FOUR_LETTER,
    MIN_SOLUTIONS,
    NoUsableLetterSet,
    blueprint_copy,
    letter_set_for,
    load_blocklist,
    load_dictionary,
)


@pytest.fixture(scope="module")
def words():
    return load_dictionary()


@pytest.fixture(scope="module")
def blocked():
    return load_blocklist()


# ---------------------------------------------------------------------------
# 1. The difficulty rule
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("item_id", [1, 42, 80, 86, 101, 777, 20260920])
def test_every_set_clears_the_playbooks_difficulty_rule(item_id, words, blocked):
    """
    Checked over several ids rather than one, because the failure this guards
    is distributional: a rule that holds for the first set and not the tenth is
    a daily puzzle that breaks on a Tuesday.
    """
    puzzle = letter_set_for(item_id, words=words, blocklist=blocked)

    # "a satisfying six or seven-letter word" -- guaranteed by construction,
    # since the tiles ARE a real word's letters. Asserted anyway: that is the
    # claim the card prints, and construction is an argument rather than a test.
    assert puzzle.pangram in puzzle.solutions
    assert len(puzzle.pangram) == len(puzzle.letters)
    assert sorted(puzzle.pangram.upper()) == sorted(puzzle.letters)

    # "an obvious four-letter word in under ten seconds"
    assert len(puzzle.four_letter) >= MIN_FOUR_LETTER
    assert len(puzzle.solutions) >= MIN_SOLUTIONS


def test_the_tiles_are_all_different(words, blocked):
    """
    A repeated tile would break the card's own claim.

    "One word uses all of them" cannot be true of a set showing one letter twice
    unless the answer needs it twice -- and the pangram is a distinct-letter
    word, so it never does. The redundant tile would make the puzzle look
    padded.
    """
    puzzle = letter_set_for(86, words=words, blocklist=blocked)
    assert len(set(puzzle.letters)) == len(puzzle.letters)


def test_every_solution_is_really_buildable_from_the_tiles(words, blocked):
    """
    The count on the card is a promise, and this is the promise checked.

    Letters are a MULTISET: a word needing two of something the card shows once
    is not buildable, and listing it would inflate the number printed on a post
    people are about to argue with in the comments.
    """
    puzzle = letter_set_for(42, words=words, blocklist=blocked)
    available = list(puzzle.letters.lower())
    for word in puzzle.solutions:
        pool = list(available)
        for char in word:
            assert char in pool, f"{word!r} needs {char!r} the tiles do not have"
            pool.remove(char)


# ---------------------------------------------------------------------------
# 2. The blocklist, which the guide calls load-bearing
# ---------------------------------------------------------------------------


def test_no_generated_set_can_spell_a_blocklisted_word(words, blocked):
    """
    Section 12, Risk 2, executed rather than described.

    Checked on the FULL solution set, not the pangram, because that is the case
    the guide names: "not only exact words but the full set of words formable
    from those letters". A set whose intended answer is innocent can still spell
    something that is not.
    """
    for item_id in range(1, 40):
        puzzle = letter_set_for(item_id, words=words, blocklist=blocked)
        assert not blocked.intersection(puzzle.solutions), (
            f"item {item_id} ({puzzle.letters}) can spell a blocklisted word"
        )


def test_the_blocklist_actually_rejects_sets_rather_than_never_firing(words):
    """
    NON-VACUITY, and it is the assertion that makes the test above mean
    anything. A blocklist that matched nothing would pass every check while
    protecting nothing -- the exact shape of control this project has
    repeatedly found green and empty.

    Measured: roughly one candidate set in five can spell something on the list.
    The assertion is a floor well under that, so it proves the check bites
    without pinning a number that depends on the word list.
    """
    from generation.letter_sets import _solutions

    blocked = load_blocklist()
    candidates = [w for w in words if len(w) == 7 and len(set(w)) == 7][:300]
    rejected = sum(
        1 for word in candidates if blocked.intersection(_solutions(word, words))
    )
    assert rejected > 20, (
        f"only {rejected} of {len(candidates)} candidate sets were rejected -- "
        f"the blocklist may not be loading"
    )


def test_a_missing_blocklist_refuses_rather_than_running_unprotected(tmp_path):
    """
    An empty blocklist is indistinguishable from a working one right up until
    the post that ends the account. So its absence is a refusal.
    """
    with pytest.raises(NoUsableLetterSet) as refusal:
        load_blocklist(tmp_path / "nothing-here.txt")
    assert "blocklist" in str(refusal.value)


# ---------------------------------------------------------------------------
# 3. Determinism
# ---------------------------------------------------------------------------


def test_the_same_item_always_gets_the_same_puzzle(words, blocked):
    """
    Seeded from the item id through SHA-256, not `hash()`, which is randomised
    per process -- a regenerated item would otherwise publish a different
    puzzle from the one that was approved.
    """
    first = letter_set_for(86, words=words, blocklist=blocked)
    second = letter_set_for(86, words=words, blocklist=blocked)
    assert first.letters == second.letters
    assert first.solutions == second.solutions


def test_different_items_get_different_puzzles(words, blocked):
    """
    Two items sharing a set would render two near-identical cards, and `phash`
    would refuse the second as a duplicate -- a gate failure whose cause is
    upstream of the gate and invisible from it.
    """
    sets = {
        letter_set_for(i, words=words, blocklist=blocked).letters
        for i in range(1, 30)
    }
    assert len(sets) == 29


# ---------------------------------------------------------------------------
# 4. The copy blueprint
# ---------------------------------------------------------------------------


def test_the_hook_states_a_number_only_the_solver_could_know(words, blocked):
    """
    The hook is not model-written, and this is why: it claims how many words are
    in the set. A model that has not solved the puzzle would be guessing a
    number printed next to the evidence, in front of an audience whose whole
    engagement behaviour is to check it.
    """
    puzzle = letter_set_for(101, words=words, blocklist=blocked)
    hook, cta = blueprint_copy(puzzle)
    assert str(len(puzzle.solutions)) in hook
    assert "seven letters" in hook, hook
    assert cta == "Best word in the comments. No dictionaries."
