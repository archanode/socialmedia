"""
Before/after for family pooling: what each brand's hook/topic beliefs would read.

Operator 2026-11-25 (.planning/PLAN-cross-brand-family-pooling.md §4.8). For
every hook_type/topic_cluster belief, prints the pooled mean and borrowed
weight with families OFF (factor 0 -- the reader before 2026-11-25) and ON
(`--factor`, default the pinned `pooling_family_factor`). Read-only: the family
map comes from config/learning_families.yaml in memory, so this works before
the seed is applied and writes nothing.

Usage:
    python -m ops.family_pooling_preview [--factor 0.5] [--asset ginrummysuper]
"""

from __future__ import annotations

import argparse

from config.settings import get_pooling_family_factor
from db.client import get_conn
from learning.families import FAMILY_ATTRIBUTES, backfill_assignments
from learning.genres import genres_by_asset_id
from learning.posteriors import asset_belief_keys_for, read_pooled_posterior


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ops.family_pooling_preview")
    parser.add_argument("--factor", type=float, default=None)
    parser.add_argument("--asset", default=None, help="one brand slug")
    args = parser.parse_args(argv)
    factor = get_pooling_family_factor() if args.factor is None else args.factor

    with get_conn() as conn:
        slugs = {int(i): str(s) for i, s in conn.execute("SELECT id, slug FROM assets").fetchall()}
        ids = {s: i for i, s in slugs.items()}
        families = {
            (ids[slug], attr, label): family
            for slug, attr, label, family in backfill_assignments() if slug in ids
        }
        genres = genres_by_asset_id(conn)
        rows = asset_belief_keys_for(conn, FAMILY_ATTRIBUTES)
        print(f"family factor ON = {factor}   (OFF = 0, the current reader)\n")
        print(f"{'brand':18} {'attribute':13} {'label':38} {'own n':>5}  "
              f"{'mean off':>8} {'mean on':>8}  {'borrow off':>10} {'borrow on':>9}  family")
        moved: list[float] = []
        for asset_id, attribute, value in rows:
            slug = slugs.get(int(asset_id), str(asset_id))
            if args.asset and slug != args.asset:
                continue
            off = read_pooled_posterior(conn, asset_id=asset_id, attribute=attribute,
                                        value=value, genres=genres, families=families,
                                        family_factor=0.0)
            on = read_pooled_posterior(conn, asset_id=asset_id, attribute=attribute,
                                       value=value, genres=genres, families=families,
                                       family_factor=factor)
            if off is None or on is None:
                continue
            moved.append(abs(on.record.mean - off.record.mean))
            print(f"{slug:18} {attribute:13} {value[:38]:38} {on.own_n:>5}  "
                  f"{off.record.mean:>8.3f} {on.record.mean:>8.3f}  "
                  f"{off.prior_pseudo_obs:>10.1f} {on.prior_pseudo_obs:>9.1f}  "
                  f"{on.family or families.get((asset_id, attribute, value)) or '-'}")
        if moved:
            print(f"\n{len(moved)} beliefs; mean |change| {sum(moved)/len(moved):.3f}; "
                  f"max {max(moved):.3f}. Own n is unchanged everywhere by construction.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
