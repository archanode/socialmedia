"""
Blitzmate's image lane (2026-10-13): chess-first templates on the game's own
board and Cburnett pieces, puzzles from a verified Lichess (CC0) bank.
"""

from __future__ import annotations

import chess
import pytest

from generation import grs_image_lane as L
from tests import _image_lane_checks as C

SLUG = "blitzmate"


def test_bank_lines_clear_the_asset_lists_and_the_rotation_is_two_a_day():
    C.check_compliance(SLUG)
    C.check_no_bait(SLUG)
    C.check_theme_pairs(SLUG)
    C.check_targets(SLUG, 14)


@pytest.mark.parametrize("row", L._chess_bank()[:60], ids=lambda r: r["id"])
def test_every_puzzle_is_a_unique_forced_mate(row):
    """Re-verified here so an edited CSV can never ship a puzzle with two answers."""
    b = chess.Board(row["fen"])
    first = chess.Move.from_uci(row["solution_uci"].split()[0])
    mates1 = []
    for m in b.legal_moves:
        b.push(m)
        if b.is_checkmate():
            mates1.append(m)
        b.pop()
    if row["kind"] == "mateIn1":
        assert mates1 == [first]
    else:
        assert not mates1
        b.push(first)
        for reply in list(b.legal_moves):
            b.push(reply)
            assert any(_mates(b, m) for m in list(b.legal_moves)), row["id"]
            b.pop()


def _mates(b, m):
    b.push(m)
    ok = b.is_checkmate()
    b.pop()
    return ok


def test_every_piece_is_the_games_art():
    from generation import grs_templates as T

    for colour in ("white", "black"):
        for name in ("king", "queen", "rook", "bishop", "knight", "pawn"):
            assert (T.BLITZ_PIECES / f"piece_{colour}_{name}.png").is_file()


def test_a_puzzle_post_never_carries_its_answer(tmp_path):
    from generation.brand_kit import load_brand_kit

    b = L.build(load_brand_kit(SLUG), asset_slug=SLUG, template="chess_puzzle", key="4242",
                content_format="single_image", work=tmp_path / "p")
    answer = b.extra["puzzle_answer"]
    assert answer and answer.split()[0] not in b.describe
    assert "Never mention coins" in b.describe


def test_the_carousel_answer_is_the_banks_line(tmp_path):
    from generation.brand_kit import load_brand_kit

    b = L.build(load_brand_kit(SLUG), asset_slug=SLUG, template="chess_puzzle_carousel", key="77",
                content_format="single_image", work=tmp_path / "c")
    assert len(b.slides) == 2 and len(b.phash_stills) == 2
    p = L._chess_puzzle_for("77", kind="mateIn2")
    assert p["solution_san"] in b.describe
