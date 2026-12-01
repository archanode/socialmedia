# Chess puzzle bank — provenance

`puzzles.csv` comes from the **Lichess puzzle database**
(https://database.lichess.org/#puzzles), released by Lichess under **CC0**
(public domain). Streamed 2026-10-13: mate-in-1 and mate-in-2 puzzles rated
900-1900, popularity >= 85, >= 500 plays (`lichess_mates_raw.csv`).

Every row in `puzzles.csv` was re-verified with python-chess before keeping it:
- `fen` is the puzzle position (Lichess's first move applied), solver to move.
- mate in 1: exactly ONE checkmating move, equal to Lichess's solution.
- mate in 2: no mate in 1 exists, and exactly ONE first move forces mate against
  every reply -- so "find the move" has a single right answer.
Rejected rows are simply left out. `source` links each puzzle on Lichess.

## Tactic riddles — `tactics.csv` (2026-12-01)

Blitzmate's non-mate riddles (`chess_tactic`, `chess_tactic_carousel`). Same
source and licence: the **Lichess puzzle database**, CC0, streamed 2026-12-01 by
`python -m ops.build_chess_tactics` (re-runnable; it writes both files below).
`lichess_tactics_raw.csv` holds the Lichess rows as streamed, `tactics.csv` the
bank the image lane reads. Kept in a SEPARATE file on purpose: the mate templates
(Blitzmate and E4) read every row of `puzzles.csv` and label it "MATE IN n".

Selection rule, both kinds: rating 900-1800, popularity >= 85, >= 500 plays, at
most two solver moves (theme `oneMove` or `short`, <= 4 moves in the line), and
no mate theme.
- `winMaterial` ("find the winning move"): themes fork, pin, skewer,
  hangingPiece, discoveredAttack, doubleAttack; no one theme over a quarter of
  the kind. First 300 matches in file order.
- `defend` ("find the save"): themes defensiveMove or equality. First 300.

What IS verified here, per row, with python-chess: the FEN and every move of the
line are legal, the side to move after Lichess's first move is the solver, the
line alternates solver/reply correctly, and the line does not end in mate.
`solution_san` is the whole line, replies included (the same shape as
`puzzles.csv`).

What is NOT verified here, unlike the mate bank: that the answer is the ONLY
good move. A mate can be checked exhaustively without an engine; "wins
material" cannot. That property rests on Lichess's own generator, which builds
puzzles from Stockfish analysis — so copy says "the winning move" / "the save",
never "the only move".
