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
from db.client import KEYRING_DB_URL_ENTRY, log_event
from ops import secrets as ops_secrets

logger = logging.getLogger(__name__)

__all__ = [
    "BACKUP_ROOT",
    "MANIFEST_NAME",
    "RETENTION_DIRECTORIES",
    "SCHEMA_SNAPSHOT_NAME",
    "SCRATCH_DB_SECRET_ENTRY",
    "SCRATCH_SCHEMA",
    "MissingSnapshot",
    "RestoreError",
    "RestoreSchemaDrift",
    "RestoreVerificationFailed",
    "ScratchTargetUnsafe",
    "list_tables",
    "restore_backup",
    "run_backup",
    "sweep_retention",
    "verify_restore",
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


# ---------------------------------------------------------------------------
# Restore and verify -- ROADMAP criterion 4, D-60
# ---------------------------------------------------------------------------
#
# A backup nobody has ever restored is not a backup, it is an unverified belief
# about one. Everything below exists to turn `restore_verified: false` into a
# claim somebody actually checked, and the check is on CONTENT: row counts per
# table against the manifest, plus a JOIN-based referential check. An exit
# status is roughly what `restore_verified: false` already meant.

#: Where a snapshot was taken FROM. Named rather than spelled inline so the
#: source and the target can never be confused for one another at a call site.
SOURCE_SCHEMA = "public"

#: Where a snapshot is rebuilt INTO. A schema, not a database: it is dropped
#: and recreated on every run, which is what makes a previous failed run's
#: leftovers impossible to mistake for this run's result.
SCRATCH_SCHEMA = "restore_scratch"

#: WHICH secret entry names the scratch database -- deliberately the same entry
#: `tests/conftest.py` already uses for the suite's own project. A third
#: Supabase project would be a recurring cost for isolation that a schema
#: already provides, and one more credential nobody rotates.
SCRATCH_DB_SECRET_ENTRY = "supabase_db_url_test"

#: Schemas a restore may never target. The FIRST thing a restore does to its
#: target is DROP it, so the schema name is exactly as dangerous as the DSN and
#: is checked in the same breath.
FORBIDDEN_SCHEMAS = frozenset(
    {"public", "information_schema", "pg_catalog", "pg_toast"}
)


class RestoreError(Exception):
    """Base for everything the restore path refuses to do."""


class ScratchTargetUnsafe(RestoreError):
    """The restore target could be production, or a schema that must not be dropped."""


class MissingSnapshot(RestoreError):
    """The directory named does not hold a snapshot this module wrote."""


class RestoreSchemaDrift(RestoreError):
    """The snapshot describes a table or column the current schema no longer has."""


class RestoreVerificationFailed(RestoreError):
    """The restore ran, and what came back does not match what was backed up."""


def _dsn_identity(dsn: str) -> tuple | None:
    """
    The (host, port, database, user) a DSN actually names, or None if unparsable.

    Raw string equality -- `tests/conftest.py`'s check -- is necessary and not
    sufficient. Two spellings of one database compare unequal as text: the
    default port omitted, the host cased differently, the scheme written as
    `postgres` rather than `postgresql`. A `DROP SCHEMA` would then land on the
    database the comparison had just reported clean.
    """
    try:
        parts = urllib.parse.urlsplit(dsn)
    except ValueError:
        return None
    if not parts.hostname:
        return None
    return (
        parts.hostname.lower(),
        parts.port or 5432,
        (parts.path or "/").lstrip("/").lower(),
        (parts.username or "").lower(),
    )


def _assert_scratch_target_is_safe(scratch_dsn: str | None, schema: str) -> None:
    """
    Refuse, before any SQL, if the restore target could be production.

    This is `tests/conftest.py:308-385`'s fail-closed G-02-1 guard promoted to
    PRODUCTION code. That incident is this project's own: the suite and the live
    orchestrator shared one Supabase project, and the cleanup fixtures TRUNCATE
    REQ-001's anti-double-post ledger. A restore is strictly worse than a
    truncate -- it DROPs a schema and then repopulates it from a file -- so the
    same comparison is made here, on resolved DSNs rather than on entry names,
    because two entries can hold the same connection string and it is the string
    that decides which database gets dropped.

    Never includes a DSN in its message: the value carries the database password.
    """
    name = (schema or "").strip()
    lowered = name.lower()
    if not name or lowered in FORBIDDEN_SCHEMAS or lowered.startswith("pg_"):
        raise ScratchTargetUnsafe(
            f"REFUSING TO RESTORE: {name!r} is not a scratch schema.\n"
            f"The restore path DROPs its target schema before rebuilding it. "
            f"Pointed at {SOURCE_SCHEMA!r} that erases the live database; "
            f"pointed at a catalog schema it breaks the server.\n"
            f"Use {SCRATCH_SCHEMA!r}, or another schema owned by nothing else."
        )

    if not scratch_dsn:
        raise ScratchTargetUnsafe(
            f"REFUSING TO RESTORE: no {SCRATCH_DB_SECRET_ENTRY!r} in the "
            f"machine-scoped secret store ({ops_secrets.store_location()}).\n"
            f"An unresolvable scratch target is not a reason to fall back to the "
            f"default entry -- the default entry is production. Store the scratch "
            f"project's SESSION POOLER URI (port 5432) with:\n"
            f"    .venv\\Scripts\\python.exe ops/store_secret.py "
            f"{SCRATCH_DB_SECRET_ENTRY}"
        )

    production_dsn = ops_secrets.get_secret(KEYRING_DB_URL_ENTRY)
    if not production_dsn:
        # Nothing to compare against means there is no production DSN on this
        # machine to hit, so proceeding is safe -- but say so, because the
        # comparison below is the whole safety argument and a silently skipped
        # check reads exactly like a passed one.
        logger.warning(
            "no %r in the secret store, so the restore target could not be "
            "compared against production; proceeding because there is no "
            "production connection string here to collide with",
            KEYRING_DB_URL_ENTRY,
        )
        return

    same_text = scratch_dsn == production_dsn
    scratch_identity = _dsn_identity(scratch_dsn)
    production_identity = _dsn_identity(production_dsn)
    same_server = (
        scratch_identity is not None and scratch_identity == production_identity
    )
    if same_text or same_server:
        raise ScratchTargetUnsafe(
            f"REFUSING TO RESTORE: {SCRATCH_DB_SECRET_ENTRY!r} resolves to the "
            f"SAME database as {KEYRING_DB_URL_ENTRY!r} "
            f"({'identical connection string' if same_text else 'same host, port, database and user'}).\n"
            f"A restore DROPs schema {schema!r} and rebuilds it from a CSV "
            f"snapshot. Against production that destroys live data and REQ-001's "
            f"record of what has already been published, after which a resubmit "
            f"has nothing telling it to refuse.\n"
            f"Point {SCRATCH_DB_SECRET_ENTRY!r} at a separate Supabase project."
        )


def _open_scratch_connection(dsn: str) -> psycopg.Connection:
    """
    A connection to the scratch target, owned by the caller and never cached.

    Deliberately NOT `db.client.get_conn()`. That pool is constructed once per
    process from whatever `MEDIA_DB_SECRET_ENTRY` resolved to at first use and
    is then pinned for the process's whole life -- so borrowing from it would
    hand a restore a connection to the database it is supposed to stay away
    from. Restore-and-verify needs its own connection to a DIFFERENT database,
    opened and closed inside the function that uses it.
    """
    return psycopg.connect(dsn, connect_timeout=15, autocommit=True)


def _load_manifest(manifest_dir: pathlib.Path) -> dict:
    manifest_path = manifest_dir / MANIFEST_NAME
    if not manifest_path.exists():
        raise MissingSnapshot(
            f"{manifest_dir} holds no {MANIFEST_NAME}. A snapshot directory "
            f"without one is not a snapshot this module wrote, and guessing at "
            f"its contents is how a restore quietly succeeds against the wrong "
            f"set of files."
        )
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def restore_backup(
    manifest_dir: pathlib.Path | str, *, schema: str = SCRATCH_SCHEMA
) -> dict[str, int]:
    """
    Rebuild a snapshot into `schema` on the scratch target. Returns {table: rows}.

    The guard runs FIRST, before the manifest is even read: refusing after work
    has begun is a different and much weaker property than refusing before it.
    """
    scratch_dsn = ops_secrets.get_secret(SCRATCH_DB_SECRET_ENTRY)
    _assert_scratch_target_is_safe(scratch_dsn, schema)

    manifest_dir = pathlib.Path(manifest_dir)
    manifest = _load_manifest(manifest_dir)
    raise NotImplementedError(  # replaced by this plan's next commit
        f"the load path lands in task 2; manifest for "
        f"{manifest.get('taken_at')} read but not restored"
    )


def verify_restore(
    manifest_dir: pathlib.Path | str, *, schema: str = SCRATCH_SCHEMA
) -> dict:
    """Restore, then check the result on content. Task 3 fills this in."""
    scratch_dsn = ops_secrets.get_secret(SCRATCH_DB_SECRET_ENTRY)
    _assert_scratch_target_is_safe(scratch_dsn, schema)
    return restore_backup(manifest_dir, schema=schema)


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
