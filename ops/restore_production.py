"""
Load a snapshot back into the LIVE database. The path `ops/backup.py` refuses.

    .venv\\Scripts\\python.exe -m ops.restore_production backups/20260924T013000Z
    .venv\\Scripts\\python.exe -m ops.restore_production backups/20260924T013000Z --apply

WHY THIS EXISTS, written 2026-09-24 while recovering from a real loss.
`ops/backup.py` takes excellent snapshots and can restore them only into
`restore_scratch` on the TEST project -- `_assert_scratch_target_is_safe`
refuses `public` and refuses the production DSN, deliberately and correctly,
because the first thing its restore does is DROP the target schema.

That makes the weekly restore-verify job real: it proves a snapshot LOADS. It
also means that when the live database was truncated by the test suite, there
was tooling to prove the backup was good and none to put it back. A backup you
can only restore to scratch is a verification mechanism, not a recovery one,
and the difference is invisible until the morning you need the second thing.

WHAT THIS DOES DIFFERENTLY, and why each difference is safe:

* It targets `public` on the LIVE database. That is the whole point, so the
  guard cannot be "refuse production" -- it has to be something else.
* It NEVER DROPS A SCHEMA. `backup.restore_backup` drops and recreates because
  it owns its scratch schema; here the tables, their constraints and their
  indexes are the live ones and must survive. Rows are deleted per table, in
  dependency order, inside the same transaction as the load.
* IT REFUSES A DATABASE THAT STILL HAS DATA unless `--force`. Recovery is for a
  database that lost something; running it against a healthy one would destroy
  exactly what it is meant to protect. The count of live rows against the
  snapshot's is printed either way, so the operator sees what they are about to
  replace.
* ONE TRANSACTION, CONSTRAINTS DEFERRED. Either the whole snapshot lands and
  its foreign keys validate at COMMIT, or nothing changes. A partial restore of
  a system of record is worse than no restore: it looks like data.

Sequences are advanced to the highest restored id, or the next INSERT collides
with a row that was just put back.
"""

from __future__ import annotations

import argparse
import pathlib
import sys
from typing import Any

from psycopg import sql

from db.client import get_conn
from ops.backup import (
    SOURCE_SCHEMA,
    _advance_sequences,
    _copy_table_in,
    _csv_header,
    _foreign_keys,
    _load_manifest,
    _migration_table_order,
    _table_counts,
    list_tables,
)

__all__ = ["RestoreRefused", "plan_restore", "restore_into_live"]


class RestoreRefused(RuntimeError):
    """The restore would have destroyed something it was not asked to."""


def plan_restore(conn: Any, manifest_dir: pathlib.Path) -> dict[str, Any]:
    """
    What is in the snapshot, what is live now, and what order to load in.

    Read-only. This is what `--apply` omitted prints, so the operator decides
    against numbers rather than against a promise.
    """
    manifest = _load_manifest(manifest_dir)
    expected: dict[str, int] = manifest.get("rows") or {}

    live_tables = set(list_tables(conn))
    vanished = sorted(set(expected) - live_tables)
    if vanished:
        raise RestoreRefused(
            f"the snapshot holds tables this schema does not: "
            f"{', '.join(vanished)}. Restore against a tree whose migrations "
            f"still create them."
        )

    declared = _migration_table_order(manifest.get("migrations") or [])
    ordered = [t for t in declared if t in expected]
    ordered += sorted(set(expected) - set(ordered))

    # `schema_migrations` IS NOT DATA AND MUST NOT BE RESTORED. It records which
    # migrations this SCHEMA has had applied, and the schema is whatever the
    # tree is at now -- not whatever it was when the snapshot was taken.
    # Restoring an older list tells `db.migrate` to re-apply migrations whose
    # columns already exist. Caught on 2026-09-24: the snapshot held 34 and the
    # live schema was at 35, and the plan cheerfully offered to "replace data".
    ordered = [t for t in ordered if t != "schema_migrations"]
    expected = {t: n for t, n in expected.items() if t != "schema_migrations"}

    current = _table_counts(conn, SOURCE_SCHEMA, ordered)
    return {
        "taken_at": manifest.get("started_at") or manifest.get("taken_at"),
        "ordered": ordered,
        "expected": expected,
        "current": current,
        "live_rows": sum(current.values()),
        "snapshot_rows": sum(expected.values()),
    }


def restore_into_live(
    conn: Any, manifest_dir: pathlib.Path, *, force: bool = False
) -> dict[str, int]:
    """
    Replace the live contents of every table in the snapshot. One transaction.

    THE GUARD IS "IS ANYTHING THERE", not "is this production" -- this is the
    one tool that is SUPPOSED to write production, so the check that keeps it
    honest has to be about the damage instead of the destination.
    """
    manifest_dir = pathlib.Path(manifest_dir)
    plan = plan_restore(conn, manifest_dir)
    ordered = plan["ordered"]

    if plan["live_rows"] and not force:
        busiest = sorted(
            ((t, n) for t, n in plan["current"].items() if n), key=lambda p: -p[1]
        )[:5]
        raise RestoreRefused(
            f"the live database still holds {plan['live_rows']:,} rows "
            f"({', '.join(f'{t}={n:,}' for t, n in busiest)}).\n"
            f"Restoring would delete them and put the snapshot in their place. "
            f"If that is genuinely what you want -- because those rows are the "
            f"wreckage of a failure, not the data -- pass --force."
        )

    headers = {t: _csv_header(manifest_dir, t) for t in ordered}
    copied: dict[str, int] = {}

    # THE LIVE FOREIGN KEYS ARE MADE DEFERRABLE FOR THE LOAD, THEN PUT BACK.
    #
    # Two failures got here, and the second is why this is necessary rather
    # than merely convenient:
    #
    #   * DELETE in reverse `ordered` died on the parent going first. Fixed by
    #     TRUNCATE-ing the whole set in one statement.
    #   * INSERT in `ordered` then died the other way -- `pipeline_runs` before
    #     `assets`, because that list is migration-declaration order and
    #     migration 001 predates 002.
    #
    # Sorting topologically does not rescue it: `backup.py` records that this
    # FK graph is "genuinely tangled (content_variants and generation_jobs
    # reference each other)", and a cycle has NO valid insert order while the
    # constraints are immediate.
    #
    # `SET CONSTRAINTS ALL DEFERRED` cannot help either -- it only affects
    # constraints declared DEFERRABLE, and these are not. `restore_backup`
    # sidesteps all of this by creating its own copies as deferrable in a
    # scratch schema; these are the live ones.
    #
    # So they are ALTERed deferrable, deferred, loaded, validated at COMMIT,
    # and altered back. Validation is preserved, which is the whole reason not
    # to reach for `session_replication_role = replica` -- that would disable
    # the checks rather than postpone them, and a snapshot whose rows do not
    # hang together would load silently and look like data.
    #
    # If this process dies between the two ALTERs the constraints stay
    # DEFERRABLE: a mild, detectable, reversible state, and the right direction
    # to fail in when the alternative is a half-restored system of record.
    keys = [
        (child, name)
        for child, _parent, name, _ccols, _pcols in _foreign_keys(conn, SOURCE_SCHEMA)
        if child in set(ordered)
    ]
    for child, name in keys:
        conn.execute(
            sql.SQL(
                "ALTER TABLE {}.{} ALTER CONSTRAINT {} DEFERRABLE INITIALLY IMMEDIATE"
            ).format(
                sql.Identifier(SOURCE_SCHEMA), sql.Identifier(child),
                sql.Identifier(name),
            )
        )
    conn.commit()

    try:
        return _load(conn, manifest_dir, ordered, headers, copied)
    finally:
        for child, name in keys:
            conn.execute(
                sql.SQL(
                    "ALTER TABLE {}.{} ALTER CONSTRAINT {} NOT DEFERRABLE"
                ).format(
                    sql.Identifier(SOURCE_SCHEMA), sql.Identifier(child),
                    sql.Identifier(name),
                )
            )
        conn.commit()


def _load(
    conn: Any,
    manifest_dir: pathlib.Path,
    ordered: list[str],
    headers: dict[str, list[str]],
    copied: dict[str, int],
) -> dict[str, int]:
    """The load itself, with every foreign key deferred to COMMIT."""
    with conn.transaction():
        conn.execute("SET CONSTRAINTS ALL DEFERRED")
        # ONE `TRUNCATE` OVER THE WHOLE SET, NOT PER-TABLE DELETES.
        #
        # The first version deleted table by table in reverse `ordered` and
        # died on `pipeline_runs_asset_id_fkey`. Two wrong assumptions, both
        # inherited from `backup.restore_backup` without what makes them true
        # there:
        #
        #   * `SET CONSTRAINTS ALL DEFERRED` only affects constraints declared
        #     DEFERRABLE, and production's are not. `restore_backup` RECREATES
        #     its foreign keys as deferrable in a schema it owns; these are the
        #     live ones and cannot be redefined.
        #   * `ordered` is migration-declaration order, not a topological sort.
        #     Migration 001 created `pipeline_runs` before 002 created
        #     `assets`, so reversing it deletes the parent first -- exactly
        #     backwards. It works for `restore_backup` because that starts from
        #     an empty schema and never deletes anything.
        #
        # `TRUNCATE a, b, c` in ONE statement empties them simultaneously, so
        # no intermediate state violates a foreign key and the declaration
        # order stops mattering.
        #
        # DELIBERATELY NO `CASCADE`. If a table outside this set references one
        # inside it, TRUNCATE fails and NAMES that table -- which is a fact
        # worth learning. `CASCADE` would silently empty it too, which is how a
        # restore quietly destroys something the snapshot cannot put back.
        conn.execute(
            sql.SQL("TRUNCATE {}").format(
                sql.SQL(", ").join(
                    sql.SQL("{}.{}").format(
                        sql.Identifier(SOURCE_SCHEMA), sql.Identifier(table)
                    )
                    for table in ordered
                )
            )
        )
        for table in ordered:
            copied[table] = _copy_table_in(
                conn, SOURCE_SCHEMA, table, headers[table], manifest_dir
            )
    # Leaving the block is the COMMIT, and the COMMIT is where every deferred
    # foreign key in the restored set is validated at once.

    restored = _table_counts(conn, SOURCE_SCHEMA, ordered)
    disagreed = [
        f"{t}: server reported {copied[t]} copied, {restored[t]} present"
        for t in ordered
        if copied[t] >= 0 and copied[t] != restored[t]
    ]
    if disagreed:
        raise RestoreRefused(
            "the load did not land intact:\n  " + "\n  ".join(disagreed)
        )

    _advance_sequences(conn, SOURCE_SCHEMA)
    return restored


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest_dir", help="a directory under backups/")
    parser.add_argument(
        "--apply", action="store_true", help="actually write (default: plan only)"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="restore even though the live database still holds rows",
    )
    args = parser.parse_args(argv)

    manifest_dir = pathlib.Path(args.manifest_dir)
    with get_conn() as conn:
        plan = plan_restore(conn, manifest_dir)
        print(f"snapshot taken: {plan['taken_at']}")
        print(f"{'table':<26} {'live now':>10} {'snapshot':>10}")
        for table in plan["ordered"]:
            live = plan["current"].get(table, 0)
            snap = plan["expected"].get(table, 0)
            if live or snap:
                mark = "  <-- replaces data" if live else ""
                print(f"{table:<26} {live:>10,} {snap:>10,}{mark}")
        print(f"{'TOTAL':<26} {plan['live_rows']:>10,} {plan['snapshot_rows']:>10,}")

        if not args.apply:
            print("\nPLAN ONLY -- nothing written. Re-run with --apply.")
            return 0

        try:
            restored = restore_into_live(conn, manifest_dir, force=args.force)
        except RestoreRefused as exc:
            print(f"\nREFUSED: {exc}")
            return 1
        conn.commit()
        print(f"\nrestored {sum(restored.values()):,} rows across {len(restored)} tables.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
