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
