"""
Build `data/chess/tactics.csv`, Blitzmate's NON-mate riddle bank (2026-12-01).

Streams the Lichess puzzle database (CC0, https://database.lichess.org/#puzzles),
keeps a small, theme-balanced sample of two riddle kinds, verifies every row with
python-chess, and writes:

    data/chess/lichess_tactics_raw.csv   the Lichess rows as streamed (provenance)
    data/chess/tactics.csv               the verified bank the image lane reads

Kinds:
    winMaterial  "find the winning move": fork, pin, skewer, hangingPiece,
                 discoveredAttack or doubleAttack, and no mate theme
    defend       "one move saves you": defensiveMove or equality

Selection rule (both kinds): rating 900-1800, popularity >= 85, >= 500 plays,
at most two solver moves (theme `oneMove` or `short`, and <= 4 moves in the line).
See data/chess/SOURCE.md for what is and is not verified here.

Usage: python -m ops.build_chess_tactics [--per-kind 300]
"""

from __future__ import annotations

import argparse
import csv
import io
import pathlib
import urllib.request
from collections import Counter

import chess

URL = "https://database.lichess.org/lichess_db_puzzle.csv.zst"
OUT_DIR = pathlib.Path(__file__).resolve().parent.parent / "data" / "chess"

WIN_THEMES = ("fork", "pin", "skewer", "hangingPiece", "discoveredAttack", "doubleAttack")
DEFEND_THEMES = ("defensiveMove", "equality")
MATE_THEMES = {"mate", "mateIn1", "mateIn2", "mateIn3", "mateIn4", "mateIn5", "backRankMate", "smotheredMate"}
MIN_RATING, MAX_RATING, MIN_POP, MIN_PLAYS = 900, 1800, 85, 500
PER_THEME_CAP = 0.25   # no one theme fills more than a quarter of winMaterial


def classify(row: dict[str, str]) -> tuple[str, str] | None:
    """(kind, theme) for a row that passes the selection rule, else None."""
    themes = set(row["Themes"].split())
    moves = row["Moves"].split()
    if not (MIN_RATING <= int(row["Rating"]) <= MAX_RATING):
        return None
    if int(row["Popularity"]) < MIN_POP or int(row["NbPlays"]) < MIN_PLAYS:
        return None
    if len(moves) > 4 or not themes & {"oneMove", "short"}:
        return None
    if themes & MATE_THEMES:
        return None
    for t in DEFEND_THEMES:
        if t in themes:
            return "defend", t
    for t in WIN_THEMES:
        if t in themes:
            return "winMaterial", t
    return None


def verify(row: dict[str, str], kind: str, theme: str) -> dict[str, str] | None:
    """Replay the line with python-chess. Returns the bank row, or None if anything is off."""
    try:
        board = chess.Board(row["FEN"])
        moves = row["Moves"].split()
        first = chess.Move.from_uci(moves[0])
        if first not in board.legal_moves:
            return None
        board.push(first)
        fen = board.fen()
        solver = board.turn
        sans, ucis = [], []
        # The whole line, replies included -- the same shape as puzzles.csv.
        for i, uci in enumerate(moves[1:]):
            mv = chess.Move.from_uci(uci)
            if mv not in board.legal_moves:
                return None
            if (i % 2 == 0) != (board.turn == solver):
                return None
            sans.append(board.san(mv))
            ucis.append(uci)
            board.push(mv)
        if board.is_checkmate():  # a mate slipped past the theme filter: not this bank's riddle
            return None
    except (ValueError, IndexError):
        return None
    return {
        "id": row["PuzzleId"], "kind": kind, "theme": theme, "fen": fen,
        "to_move": "white" if solver == chess.WHITE else "black",
        "last_move": moves[0], "solution_uci": " ".join(ucis), "solution_san": " ".join(sans),
        "rating": row["Rating"], "popularity": row["Popularity"], "plays": row["NbPlays"],
        "source": f"https://lichess.org/training/{row['PuzzleId']}",
    }


def build(per_kind: int) -> None:
    import zstandard

    raw: list[dict[str, str]] = []
    kept: dict[str, list[dict[str, str]]] = {"winMaterial": [], "defend": []}
    theme_count: Counter[str] = Counter()
    cap = int(per_kind * PER_THEME_CAP)
    req = urllib.request.Request(URL, headers={"User-Agent": "chess-puzzle-bank-builder"})
    with urllib.request.urlopen(req) as resp:
        text = io.TextIOWrapper(zstandard.ZstdDecompressor().stream_reader(resp), encoding="utf-8")
        for row in csv.DictReader(text):
            hit = classify(row)
            if hit is None:
                continue
            kind, theme = hit
            if len(kept[kind]) >= per_kind:
                if all(len(v) >= per_kind for v in kept.values()):
                    break
                continue
            if kind == "winMaterial" and theme_count[theme] >= cap:
                continue
            good = verify(row, kind, theme)
            if good is None:
                continue
            raw.append({**{k: row[k] for k in ("PuzzleId", "FEN", "Moves", "Rating", "Popularity",
                                                "NbPlays", "Themes")}, "Kind": kind})
            kept[kind].append(good)
            theme_count[theme] += 1

    with open(OUT_DIR / "lichess_tactics_raw.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(raw[0]))
        w.writeheader()
        w.writerows(raw)
    rows = kept["winMaterial"] + kept["defend"]
    with open(OUT_DIR / "tactics.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print({k: len(v) for k, v in kept.items()}, dict(theme_count))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-kind", type=int, default=300)
    build(ap.parse_args().per_kind)
