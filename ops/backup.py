"""
The daily backup job: one CSV per table, plus a schema snapshot.

    .venv\\Scripts\\python.exe -m ops.backup            # take one now
    .venv\\Scripts\\python.exe -m ops.backup --list     # show what exists

WHAT THIS DOES NOT DO -- read this before trusting it
------------------------------------------------------
It does not verify that anything here can be RESTORED. Restore-and-verify is
Phase 7 (ROADMAP; CONTEXT "Deferred Ideas" defers it explicitly). Writing files
and being able to rebuild a database from them are different claims, and the
gap between them is where organisations discover at recovery time that years of
backups were unusable. The manifest in every snapshot directory therefore
carries `restore_verified: false` as a literal field, so a future reader who
finds these directories cannot mistake "a backup exists" for "a backup works".

Why COPY and not pg_dump
------------------------
`pg_dump` is not installed on this machine and installing it adds a versioned
client-tools dependency that has to track the server (17.6). `COPY ... TO
STDOUT` needs nothing beyond the psycopg connection this system already has, and
works unchanged over the Supabase Session Pooler. The cost is real and is
accepted here: CSV carries no constraints, no indexes, no sequence positions,
and no foreign-key ordering. That is a Phase 7 problem, and Phase 7 is where a
pg_dump-based snapshot belongs -- next to the restore test that would prove it.

Why the table list is discovered, never written down
-----------------------------------------------------
Read from `information_schema` at run time, so migration 004 and everything
after it is backed up the day it lands. A hardcoded list is correct on the day
it is written and silently stops covering every table added afterwards -- and a
table nobody remembered to add to the list is precisely the table nobody
remembers to check the backup for. `tests/test_backup.py` fails on any table
name appearing as a string literal in this file.

Retention deletes directories, so it matches strictly
------------------------------------------------------
`sweep_retention` only ever removes entries whose name matches the exact
timestamp format this module writes. "Delete the oldest entries in this folder",
applied to a folder somebody has also put something else in, is a data-loss bug
wearing a housekeeping costume.
"""

from __future__ import annotations

import argparse
import csv
import datetime
import json
import logging
import pathlib
import re
import shutil
import sys
import urllib.parse

import psycopg
from psycopg import sql

from config import settings
from db.client import log_event

logger = logging.getLogger(__name__)

__all__ = [
    "BACKUP_ROOT",
    "MANIFEST_NAME",
    "RETENTION_DIRECTORIES",
    "SCHEMA_SNAPSHOT_NAME",
    "list_tables",
    "run_backup",
    "sweep_retention",
]

BACKUP_ROOT = settings.REPO_ROOT / "backups"

# Two weeks of daily snapshots. Enough to cover a fortnight's holiday, which is
# the realistic window between "something quietly corrupted data" and "somebody
# noticed" for a single-operator system.
RETENTION_DIRECTORIES = 14

SCHEMA_SNAPSHOT_NAME = "schema.csv"
MANIFEST_NAME = "manifest.json"

# UTC, sortable, filesystem-safe on Windows (no colons). Lexical order is
# chronological order, which is what makes retention a sort-and-slice.
DIRECTORY_FORMAT = "%Y%m%dT%H%M%SZ"
DIRECTORY_PATTERN = re.compile(r"^\d{8}T\d{6}Z$")

# Postgres permits almost anything inside a quoted identifier, including a path
# separator. Percent-encoding anything outside this set makes a hostile or merely
# eccentric table name incapable of escaping the snapshot directory, and is
# reversible, which a lossy substitution would not be.
SAFE_FILENAME = re.compile(r"^[A-Za-z0-9_]+$")


def _filename_for(table: str) -> str:
    if SAFE_FILENAME.match(table):
        return f"{table}.csv"
    return f"{urllib.parse.quote(table, safe='')}.csv"


def list_tables(conn: psycopg.Connection) -> list[str]:
    """
    Every base table in the public schema, alphabetically.

    BASE TABLE only: views and materialized views are derived state and would
    be rebuilt by replaying their definitions, which the schema snapshot
    captures.
    """
    rows = conn.execute(
        """
        SELECT table_name
          FROM information_schema.tables
         WHERE table_schema = 'public'
           AND table_type = 'BASE TABLE'
         ORDER BY table_name
        """
    ).fetchall()
    return [r[0] for r in rows]


def _copy_to_file(conn: psycopg.Connection, statement, destination: pathlib.Path) -> None:
    with destination.open("wb") as handle:
        with conn.cursor() as cur, cur.copy(statement) as copy:
            for chunk in copy:
                handle.write(chunk)


def _count_csv_rows(path: pathlib.Path) -> int:
    """
    Count data rows by PARSING the CSV, not by counting newlines.

    JSONB detail columns and free-text error columns can both contain a newline.
    CSV quotes those rather than escaping them, so a line count over-reports --
    and it over-reports on exactly the rows that recorded something unusual,
    which are the rows most worth having an accurate count of.
    """
    with path.open("r", encoding="utf-8", newline="") as handle:
        return max(sum(1 for _ in csv.reader(handle)) - 1, 0)


def export_table(
    conn: psycopg.Connection, table: str, directory: pathlib.Path
) -> tuple[pathlib.Path, int]:
    """Export one table to CSV. Returns (path, row count as parsed back)."""
    destination = directory / _filename_for(table)
    statement = sql.SQL(
        "COPY (SELECT * FROM {}) TO STDOUT WITH (FORMAT CSV, HEADER)"
    ).format(sql.Identifier(table))
    _copy_to_file(conn, statement, destination)
    return destination, _count_csv_rows(destination)


def export_schema(conn: psycopg.Connection, directory: pathlib.Path) -> pathlib.Path:
    """
    Snapshot every column's type, nullability and default.

    A CSV preserves rendered text and nothing else, so without this a Phase 7
    restore would have to infer every column's type from how its values happen
    to look -- and would get it wrong on the first empty column.
    """
    destination = directory / SCHEMA_SNAPSHOT_NAME
    statement = sql.SQL(
        """
        COPY (
            SELECT table_name, ordinal_position, column_name, data_type,
                   is_nullable, column_default, character_maximum_length,
                   numeric_precision, numeric_scale
              FROM information_schema.columns
             WHERE table_schema = 'public'
             ORDER BY table_name, ordinal_position
        ) TO STDOUT WITH (FORMAT CSV, HEADER)
        """
    )
    _copy_to_file(conn, statement, destination)
    return destination


def _applied_migrations(conn: psycopg.Connection) -> list[str]:
    """Which migrations this snapshot was taken at. Phase 7 needs it to restore."""
    try:
        rows = conn.execute(
            "SELECT filename FROM schema_migrations ORDER BY filename"
        ).fetchall()
    except psycopg.Error:
        return []
    return [r[0] for r in rows]


def _new_directory(root: pathlib.Path, now: datetime.datetime) -> pathlib.Path:
    """
    Create the snapshot directory, never reusing an existing one.

    Two backups inside the same second would otherwise interleave into one
    directory and produce a manifest describing files it did not write. Rare,
    and silent when it happens, which is why it is handled rather than assumed
    away.
    """
    base = now.strftime(DIRECTORY_FORMAT)
    directory = root / base
    suffix = 1
    while directory.exists():
        directory = root / f"{base}-{suffix}"
        suffix += 1
    directory.mkdir(parents=True)
    return directory


def sweep_retention(root: pathlib.Path, keep: int = RETENTION_DIRECTORIES) -> list[pathlib.Path]:
    """
    Delete all but the newest `keep` snapshot directories. Returns what it removed.

    Matches DIRECTORY_PATTERN exactly and requires `is_dir()`. Anything else in
    the folder -- a stray archive, a notes directory, a partially-written
    snapshot with a different name -- is left strictly alone.
    """
    if keep < 1:
        raise ValueError("retention must keep at least one snapshot")
    if not root.exists():
        return []

    snapshots = sorted(
        (p for p in root.iterdir() if p.is_dir() and DIRECTORY_PATTERN.match(p.name)),
        key=lambda p: p.name,
    )
    doomed = snapshots[:-keep] if len(snapshots) > keep else []
    for directory in doomed:
        shutil.rmtree(directory)
        logger.info("retention removed backup %s", directory.name)
    return doomed


def run_backup(
    conn: psycopg.Connection,
    root: pathlib.Path | None = None,
    keep: int = RETENTION_DIRECTORIES,
) -> dict:
    """
    Take one full snapshot. Returns {directory, rows, taken_at, tables}.

    Row counts are read back out of the written files rather than taken from a
    COUNT(*), so what is returned is a statement about the BACKUP, not about the
    database. `tests/test_backup.py` is what asserts the two agree; a function
    that reported the database's own count would agree with it by construction
    and prove nothing about the file.
    """
    root = pathlib.Path(root) if root is not None else BACKUP_ROOT
    root.mkdir(parents=True, exist_ok=True)

    now = datetime.datetime.now(datetime.UTC)
    directory = _new_directory(root, now)

    tables = list_tables(conn)
    rows: dict[str, int] = {}
    for table in tables:
        _, count = export_table(conn, table, directory)
        rows[table] = count

    export_schema(conn, directory)

    taken_at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    manifest = {
        "taken_at": taken_at,
        "tables": len(tables),
        "rows": rows,
        "total_rows": sum(rows.values()),
        "migrations": _applied_migrations(conn),
        "method": "COPY TO STDOUT WITH CSV HEADER",
        # Stated as data, not as prose in a README nobody opens next to a
        # directory somebody is about to bet a recovery on.
        "restore_verified": False,
        "restore_verification_phase": 7,
    }
    (directory / MANIFEST_NAME).write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )

    removed = sweep_retention(root, keep=keep)

    # Logged to the DB, not only to a file: a backup that silently stopped
    # running leaves no local trace to notice, whereas a gap in this event
    # stream is queryable -- and the health job's silent-stream check is
    # watching that same stream.
    log_event(
        conn,
        "backup.completed",
        directory=directory.name,
        tables=len(tables),
        total_rows=manifest["total_rows"],
        retention_removed=[p.name for p in removed],
    )

    logger.info(
        "backup %s: %d tables, %d rows, %d old snapshots removed",
        directory.name,
        len(tables),
        manifest["total_rows"],
        len(removed),
    )
    return {
        "directory": str(directory),
        "rows": rows,
        "taken_at": taken_at,
        "tables": tables,
    }


def backup_job() -> dict | None:
    """
    Scheduler entrypoint. Owns its connection; never raises into APScheduler.

    Swallowing here is deliberate and is not the same as failing silently: a
    backup that raised into the scheduler would kill the job and every
    subsequent run of it, which converts one failed backup into no backups at
    all. The failure is logged AND written to the event stream, so the health
    job can see it.
    """
    from db.client import get_conn

    try:
        with get_conn() as conn:
            return run_backup(conn)
    except Exception as exc:
        logger.exception("backup failed")
        try:
            with get_conn() as conn:
                log_event(
                    conn, "backup.failed", error=f"{type(exc).__name__}: {exc}"
                )
        except Exception:
            logger.exception("could not record the backup failure")
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ops.backup")
    parser.add_argument("--list", action="store_true", help="show existing snapshots")
    parser.add_argument(
        "--keep", type=int, default=RETENTION_DIRECTORIES, help="snapshots to retain"
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    if args.list:
        if not BACKUP_ROOT.exists():
            print(f"No backups yet ({BACKUP_ROOT}).")
            return 0
        for directory in sorted(BACKUP_ROOT.iterdir()):
            if directory.is_dir() and DIRECTORY_PATTERN.match(directory.name):
                manifest_path = directory / MANIFEST_NAME
                if manifest_path.exists():
                    manifest = json.loads(manifest_path.read_text("utf-8"))
                    print(
                        f"{directory.name}  {manifest['tables']:>3} tables  "
                        f"{manifest['total_rows']:>8} rows  "
                        f"restore_verified={manifest['restore_verified']}"
                    )
                else:
                    print(f"{directory.name}  (no manifest)")
        return 0

    from db.client import get_conn

    with get_conn() as conn:
        result = run_backup(conn, keep=args.keep)
    print(f"Wrote {result['directory']}")
    print("NOTE: this snapshot has NOT been restore-tested. That is Phase 7.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
