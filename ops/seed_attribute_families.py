"""
Seed `attribute_families` from the operator-approved map (migration 041).

Operator 2026-11-25 (.planning/PLAN-cross-brand-family-pooling.md §6): the
`backfill` block of `config/learning_families.yaml` assigns a family to every
hook/topic label that existed that day. This writes it, as
`source = 'operator_backfill'`, which the SMM can never overwrite.

Dry by default. Re-runnable: an unchanged row is left alone, and a row the
SMM wrote is replaced by the operator's assignment. Also prints every
hook/topic belief the map does not cover, so a gap is seen before it matters.

Usage:
    python -m ops.seed_attribute_families            # dry run
    python -m ops.seed_attribute_families --apply
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from typing import Any

import psycopg

from db.client import get_conn, log_event
from learning.families import (
    SOURCE_OPERATOR,
    backfill_assignments,
    unmapped_labels,
    write_family_assignments,
)


def seed(conn: Any, *, apply: bool) -> dict[str, Any]:
    ids = {str(slug): int(i) for i, slug in conn.execute("SELECT id, slug FROM assets").fetchall()}
    grouped: dict[tuple[int, str], dict[str, str | None]] = defaultdict(dict)
    unknown_slugs: set[str] = set()
    for slug, attribute, label, family in backfill_assignments():
        if slug not in ids:
            unknown_slugs.add(slug)
            continue
        grouped[(ids[slug], attribute)][label] = family

    report: dict[str, Any] = {"unknown_slugs": sorted(unknown_slugs), "written": 0, "unchanged": 0}
    with conn.transaction():
        for (asset_id, attribute), assignments in sorted(grouped.items()):
            outcome = write_family_assignments(
                conn, asset_id=asset_id, attribute=attribute,
                assignments=assignments, source=SOURCE_OPERATOR,
            )
            report["written"] += len(outcome["written"])
            report["unchanged"] += len(outcome["unchanged"])
        report["still_unmapped"] = unmapped_labels(conn)
        if apply:
            log_event(conn, "learning.families_seeded",
                      written=report["written"], unchanged=report["unchanged"],
                      still_unmapped=len(report["still_unmapped"]))
        else:
            raise psycopg.Rollback()  # dry: everything above is undone
    report["applied"] = apply
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ops.seed_attribute_families")
    parser.add_argument("--apply", action="store_true", help="write; without it nothing is kept")
    args = parser.parse_args(argv)
    with get_conn() as conn:
        report = seed(conn, apply=args.apply)
    for key, value in report.items():
        print(f"{key}: {value}")
    if not args.apply:
        print("DRY RUN -- nothing written. Re-run with --apply.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
