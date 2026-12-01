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
    assert "Talk only about the chess" in b.describe


def test_the_carousel_answer_is_the_banks_line(tmp_path):
    from generation.brand_kit import load_brand_kit

    b = L.build(load_brand_kit(SLUG), asset_slug=SLUG, template="chess_puzzle_carousel", key="77",
                content_format="single_image", work=tmp_path / "c")
    assert len(b.slides) == 2 and len(b.phash_stills) == 2
    p = L._chess_puzzle_for("77", kind="mateIn2")
    assert p["solution_san"] in b.describe


@pytest.mark.parametrize("template", sorted(t for t, n in L.config(SLUG)["targets_per_week"].items() if n > 0))
def test_every_template_brief_clears_the_brief_gate(tmp_path, template):
    """
    2026-10-13: the puzzle brief said "never mention coins, stakes or prizes" and
    the gate refused it -- naming a banned term is refused even inside "never".
    Every Blitzmate brief, as the copywriter will receive it, must clear the gate.
    """
    from generation import compliance
    from generation.brand_kit import load_brand_kit
    from generation.copy import refuse_blocked_brief
    from orchestrator.stages.generation_stage import _template_copy_rules

    cfg = L.config(SLUG)
    key = "101" if template in L.SEEDED else str(L._bank(cfg, template)[0]["key"])
    b = L.build(load_brand_kit(SLUG), asset_slug=SLUG, template=template, key=key,
                content_format="single_image", work=tmp_path / template)
    brief = b.describe + "\n\n" + _template_copy_rules(SLUG)
    refuse_blocked_brief(brief, compliance.load_compliance_rules(SLUG))


def test_a_carousel_cta_pill_is_never_drawn_over(tmp_path):
    """
    2026-10-14: items 447 and 451 failed vision QA with garbled_text. `_page`
    drew its accent "Swipe" cue and arrow in the bottom-right corner on every
    slide but the last, on top of the accent CTA pill, cutting through "Swipe
    for it". The pill region of slide 1 must match the same render with no
    page marker at all.
    """
    from PIL import Image, ImageChops

    from generation import grs_templates as T
    from generation.brand_kit import load_brand_kit

    kit = L.look_for(load_brand_kit(SLUG), SLUG)
    fen = L._chess_puzzle_for("77", kind="mateIn2")["fen"]
    kw = dict(fen=fen, kicker="K", headline="Find the mate.", cta="Swipe for it")
    paged, _ = T.render_chess_puzzle(kit, tmp_path / "paged.jpg", page=1, pages=2, **kw)
    plain, _ = T.render_chess_puzzle(kit, tmp_path / "plain.jpg", **kw)
    base_y = T.H - T.MARGIN - 110
    pill = (T.W // 2, base_y, T.W, T.H)
    a = Image.open(paged).convert("L").crop(pill)
    b = Image.open(plain).convert("L").crop(pill)
    assert ImageChops.difference(a, b).getbbox() is None


# ----- 2026-12-01: tactic riddles (data/chess/tactics.csv) -----


def test_the_tactic_bank_has_both_kinds_and_no_mate_rows_leak_into_the_mate_bank():
    kinds = {r["kind"] for r in L._tactic_bank()}
    assert kinds == {"winMaterial", "defend"}
    assert {r["kind"] for r in L._chess_bank()} <= {"mateIn1", "mateIn2"}


@pytest.mark.parametrize("row", L._tactic_bank()[::10], ids=lambda r: r["id"])
def test_every_tactic_line_replays_legally_and_is_not_a_mate(row):
    """Re-verified here so an edited CSV can never ship an illegal or mislabelled riddle."""
    b = chess.Board(row["fen"])
    solver = b.turn
    assert row["to_move"] == ("white" if solver == chess.WHITE else "black")
    ucis = row["solution_uci"].split()
    assert len(ucis) in (1, 3) and len(row["solution_san"].split()) == len(ucis)
    for i, uci in enumerate(ucis):
        m = chess.Move.from_uci(uci)
        assert m in b.legal_moves, row["id"]
        assert (b.turn == solver) == (i % 2 == 0)
        b.push(m)
    assert not b.is_checkmate()


@pytest.mark.parametrize("template", ["chess_tactic", "chess_tactic_carousel"])
def test_a_tactic_riddle_never_shows_its_answer_up_front(tmp_path, template):
    from generation.brand_kit import load_brand_kit

    b = L.build(load_brand_kit(SLUG), asset_slug=SLUG, template=template, key="4242",
                content_format="single_image", work=tmp_path / template)
    p = L._tactic_for("4242")
    first = p["solution_san"].split()[0]
    if template == "chess_tactic":
        assert len(b.slides) == 1 and first not in b.describe
        assert b.extra["puzzle_answer"] == p["solution_san"]
    else:
        assert len(b.slides) == 2 and len(b.phash_stills) == 2
        assert p["solution_san"] in b.describe  # slide 2 only; the copywriter is told not to repeat it
    assert "only move" not in b.describe.lower()
    assert "Talk only about the chess" in b.describe


def test_tactic_templates_are_blitzmates_alone_and_in_the_week():
    targets = L.config(SLUG)["targets_per_week"]
    for t in ("chess_tactic", "chess_tactic_carousel"):
        assert L.registered(t, SLUG) and not L.registered(t, "e4-chess-trainer")
        assert targets[t] > 0 and t in L.SEEDED
    assert "chess_tactic_carousel" in L.config(SLUG)["carousels"]
    assert sum(targets.values()) == 14
