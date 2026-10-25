"""
Which brands learn from each other at full weight: the genre map for pooling.

Operator decision 3, 2026-10-25: a brand borrows its prior from the other
brands, at full weight within its genre and discounted across genres
(`pooling_cross_genre_factor`). The genres themselves are named by the
operator -- card (ginrummysuper, oliver-vip-gin), word (word-match), chess
(blitzmate, e4-chess-trainer) -- and live beside each brand's other identity
facts, as `learning_genre:` in `config/assets/<slug>.yaml`.

A brand with no `learning_genre` maps to `None`, which
`learning.posteriors.read_pooled_posterior` treats as "no genre": everything it
borrows is discounted. That is the direction that borrows LESS, so a brand added
without a genre is never silently pooled at full weight with strangers.
"""

from __future__ import annotations

from typing import Any

import yaml

from config.settings import ASSETS_DIR

__all__ = ["GENRE_KEY", "genres_by_asset_id"]

#: The yaml key. Named for what reads it, so nobody mistakes it for a
#: marketing category.
GENRE_KEY = "learning_genre"


def genres_by_asset_id(conn: Any) -> dict[int, str | None]:
    """
    Every brand's genre word, keyed by `assets.id`. `None` when it has none.

    Read from the yaml on every call rather than cached: the learning stage runs
    weekly, and a cache is how an operator's edit goes unread until a restart.
    A value that is present but not a non-empty string RAISES -- the operator
    wrote something, and reading it as "no genre" would discount a brand they
    meant to group.
    """
    genres: dict[int, str | None] = {}
    for asset_id, slug in conn.execute(
        "SELECT id, slug FROM assets ORDER BY id"
    ).fetchall():
        path = ASSETS_DIR / f"{slug}.yaml"
        genre: str | None = None
        if path.exists():
            parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
            raw = parsed.get(GENRE_KEY) if isinstance(parsed, dict) else None
            if raw is not None:
                if not isinstance(raw, str) or not raw.strip():
                    raise ValueError(
                        f"{path.name}:{GENRE_KEY} is {raw!r}; it must be a "
                        f"genre word such as 'card', 'word' or 'chess'."
                    )
                genre = raw.strip().lower()
        genres[int(asset_id)] = genre
    return genres
