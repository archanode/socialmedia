# Blitzmate game art — provenance

`pieces/piece_{white,black}_{king,queen,rook,bishop,knight,pawn}.png` are the
game's own pieces, exported by the developer session from the exact app SVGs
(`src/components/game/cburnettPieces.ts`), resized to 320 px. They are the
**Cburnett set by Colin M.L. Burnett, licensed CC BY-SA 3.0**, used unmodified.
Every post that shows them carries "Chess pieces: Cburnett (CC BY-SA 3.0)"
(the asset's `mandatory_creative_footer`; operator 2026-10-13).

The board is drawn from the game's own tokens (`src/theme/colors.ts`): light
squares #C9C3B6, dark #45454D, last-move #D8B49E / #6E5650, check #B5483F —
the app draws its board as flat coloured squares, so this is the game's design,
not an imitation of it.
