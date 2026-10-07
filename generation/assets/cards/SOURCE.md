# Playing-card art — provenance

Operator, 2026-10-07: "only use the exact same card designs as are in the gin
rummy super game, or alternatively download a playing card design set to use
but dont generate yourself". The game's own cards could not be used: the only
copies are the gameplay recordings (1300-1500px wide, a discard card ~60px), too
small to scale up to a post. So this is a downloaded set, unmodified apart from
rasterising, resizing to 360px wide and palette compression.

| Files | Source | Licence |
|---|---|---|
| `AS.png` ... `KC.png` (52 faces) | Byron Knoll, *vector-playing-cards* (Google Code), via github.com/notpeter/Vector-Playing-Cards `cards-svg/` | Public domain (WTFPL where PD is not recognised) — commercial use allowed, per the repo README |
| `back.png` | Wikimedia Commons, `File:Card_back_red.svg`, by Trocche100 | CC0 |

Rasterised 2026-10-07 with resvg (a throwaway install, not a project
dependency). The jokers in the source set are not shipped: gin rummy plays
without them.

To replace this set with the game's own card sprites, drop 53 PNGs with the
same names here (rank `A 2..10 J Q K` + suit `S H D C`, plus `back.png`).
Nothing else changes: `generation/grs_templates.py` only pastes these files.
