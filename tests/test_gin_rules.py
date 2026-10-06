"""
The rules engine behind the Hand Puzzle. A puzzle posted under the brand with a
wrong answer is worse than no post, so the solver is checked against hands
worked by hand, and every generated puzzle against its own guarantees.
"""

from __future__ import annotations

import pytest

from generation.gin_rules import best_melds, deadwood, discard_puzzle, parse


def test_runs_and_sets_score_by_hand():
    # A-2-3 spades, three 7s, J-Q-K hearts, 9 of diamonds left over.
    assert deadwood(parse("AS 2S 3S 7H 7D 7C JH QH KH 9D")) == 9


def test_a_card_shared_by_a_run_and_a_set_goes_where_it_saves_most():
    # 4-5-6 hearts + three 7s (36 melded) beats the 4..8 hearts run (30).
    assert deadwood(parse("5H 6H 7H 7D 7C 2S 9C KD 4H 8H")) == 2 + 9 + 10 + 8


def test_the_ace_is_low_only_no_wraparound():
    assert deadwood(parse("QS KS AS 2C 3D 4H 5S 6C 8D 9H")) == 1 + 2 + 3 + 4 + 5 + 6 + 8 + 9 + 10 + 10


def test_face_cards_count_ten():
    assert deadwood(parse("KS QH JD")) == 30


def test_gin_is_zero():
    assert deadwood(parse("AS 2S 3S 4S 7H 7D 7C JH QH KH")) == 0
    assert len(best_melds(parse("AS 2S 3S 4S 7H 7D 7C JH QH KH"))[1]) == 3


@pytest.mark.parametrize("seed", range(1, 25))
def test_every_puzzle_has_one_right_answer_that_leaves_a_knock(seed):
    p = discard_puzzle(seed)
    eleven = [*p.hand, p.drawn]
    results = sorted(
        (deadwood([c for c in eleven if c != card]), card) for card in eleven
    )
    assert results[0][1] == p.answer and results[0][0] == p.deadwood_after
    assert results[1][0] - results[0][0] >= 2, "a near-tie is not a puzzle"
    assert 1 <= p.deadwood_after <= 10, "the knock limit in GRS is 10"
    assert p.answer != p.drawn


def test_puzzles_are_deterministic():
    assert discard_puzzle(7) == discard_puzzle(7)
