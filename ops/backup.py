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
import contextlib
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
from db.migrate import MIGRATIONS_DIR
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


#: `CREATE TABLE [IF NOT EXISTS] [schema.]name` -- the statement whose ORDER in
#: the migration files is the dependency-safe order to rebuild in. Line comments
#: are stripped before this runs, so a table named only inside a `--` comment
#: cannot enter the order.
_CREATE_TABLE_PATTERN = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:\"?public\"?\.)?\"?"
    r"([A-Za-z_][A-Za-z0-9_]*)\"?",
    re.IGNORECASE,
)
_LINE_COMMENT = re.compile(r"--[^\n]*")

#: Every foreign key inside one schema, decomposed into the column lists needed
#: to reattach it somewhere else. Read from the catalog rather than parsed out
#: of `pg_get_constraintdef`'s rendered text: string surgery on a definition is
#: how a restore ends up attaching a constraint it did not mean to.
_FOREIGN_KEY_QUERY = """
SELECT child.relname,
       parent.relname,
       c.conname,
       (SELECT array_agg(a.attname ORDER BY k.ord)
          FROM unnest(c.conkey) WITH ORDINALITY AS k(attnum, ord)
          JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum),
       (SELECT array_agg(a.attname ORDER BY k.ord)
          FROM unnest(c.confkey) WITH ORDINALITY AS k(attnum, ord)
          JOIN pg_attribute a ON a.attrelid = c.confrelid AND a.attnum = k.attnum)
  FROM pg_constraint c
  JOIN pg_class child ON child.oid = c.conrelid
  JOIN pg_class parent ON parent.oid = c.confrelid
  JOIN pg_namespace cn ON cn.oid = child.relnamespace
  JOIN pg_namespace pn ON pn.oid = parent.relnamespace
 WHERE c.contype = 'f' AND cn.nspname = %s AND pn.nspname = %s
 ORDER BY child.relname, c.conname
"""

#: Which columns in a schema are fed by a sequence, and which sequence. Covers
#: identity columns and old-style serial defaults in one shot by asking the
#: server rather than by pattern-matching a default expression.
_SEQUENCE_QUERY = """
SELECT s.tbl, s.col, s.seq
  FROM (
    SELECT c.table_name AS tbl,
           c.column_name AS col,
           pg_get_serial_sequence(
               quote_ident(c.table_schema) || '.' || quote_ident(c.table_name),
               c.column_name
           ) AS seq
      FROM information_schema.columns c
     WHERE c.table_schema = %s
  ) s
 WHERE s.seq IS NOT NULL
 ORDER BY s.tbl, s.col
"""


def _migration_table_order(
    migrations: list[str], migrations_dir: pathlib.Path | str | None = None
) -> list[str]:
    """
    The order to rebuild tables in, READ from the migration files, never listed.

    Migration 002's own comment states that its table-creation order is
    dependency-safe and that the three backwards-pointing foreign keys are
    attached in one marked section at the end. That property is already
    maintained -- by the migrator, which would fail to apply if it broke -- so
    reusing it costs nothing and re-deriving a topological sort at restore time
    would be a second, unmaintained implementation of a fact the tree already
    holds.

    A hand-written order would be correct on the day it was written and would
    silently stop covering every table added afterwards, which is the same
    failure `list_tables` already refuses for the backup half.
    """
    directory = (
        pathlib.Path(migrations_dir) if migrations_dir is not None else MIGRATIONS_DIR
    )
    order: list[str] = []
    for filename in migrations:
        path = directory / filename
        if not path.exists():
            raise RestoreSchemaDrift(
                f"the snapshot records migration {filename!r}, which is not in "
                f"{directory}.\n"
                f"A migration that has been deleted or renamed since the backup "
                f"was taken means the tree can no longer rebuild the schema this "
                f"snapshot came from. Restoring anyway would produce a DIFFERENT "
                f"database than the one backed up, and report success."
            )
        body = _LINE_COMMENT.sub("", path.read_text(encoding="utf-8"))
        for match in _CREATE_TABLE_PATTERN.finditer(body):
            name = match.group(1)
            if name not in order:
                order.append(name)
    return order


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


@contextlib.contextmanager
def connect_scratch(*, schema: str = SCRATCH_SCHEMA):
    """
    A guarded connection to the scratch target, closed on the way out.

    The guard is INSIDE this, not next to it, so there is no path to a scratch
    connection that skips the production check -- including future call sites
    nobody has written yet.
    """
    dsn = ops_secrets.get_secret(SCRATCH_DB_SECRET_ENTRY)
    _assert_scratch_target_is_safe(dsn, schema)
    conn = _open_scratch_connection(dsn)
    try:
        yield conn
    finally:
        conn.close()


def drop_scratch_schema(schema: str = SCRATCH_SCHEMA) -> None:
    """
    Remove the scratch schema and everything in it.

    T-07-13: a restored schema holds the real contents of the database in a
    second place. Verification needs it for the length of one run and nothing
    needs it afterwards, so leaving it behind widens that data's exposure
    surface for no benefit at all.
    """
    with connect_scratch(schema=schema) as conn:
        conn.execute(
            sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema))
        )


def _read_schema_snapshot(manifest_dir: pathlib.Path) -> dict[str, dict[str, str]]:
    """{table: {column: data_type}} as recorded AT BACKUP TIME."""
    path = manifest_dir / SCHEMA_SNAPSHOT_NAME
    if not path.exists():
        raise MissingSnapshot(
            f"{manifest_dir} has no {SCHEMA_SNAPSHOT_NAME}. Column types are not "
            f"recoverable from a CSV of rendered values, so a restore without it "
            f"would be guessing at every column."
        )
    snapshot: dict[str, dict[str, str]] = {}
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            snapshot.setdefault(row["table_name"], {})[row["column_name"]] = row[
                "data_type"
            ]
    return snapshot


def _csv_header(manifest_dir: pathlib.Path, table: str) -> list[str]:
    """
    The column list the snapshot actually holds, in the order it holds them.

    Read from the file rather than from the current table, so a column added
    since the backup does not shift every value one place to the left on load.
    """
    path = manifest_dir / _filename_for(table)
    if not path.exists():
        raise MissingSnapshot(
            f"{path.name} is missing from {manifest_dir}, but the manifest lists "
            f"{table!r} as backed up. A partial snapshot restored as if it were "
            f"whole is worse than one that refuses."
        )
    with path.open("r", encoding="utf-8", newline="") as handle:
        header = next(csv.reader(handle), None)
    if not header:
        raise MissingSnapshot(f"{path.name} is empty -- not even a header row.")
    return header


def _current_columns(conn: psycopg.Connection, schema: str) -> dict[str, dict[str, str]]:
    rows = conn.execute(
        """
        SELECT table_name, column_name, data_type
          FROM information_schema.columns
         WHERE table_schema = %s
        """,
        (schema,),
    ).fetchall()
    current: dict[str, dict[str, str]] = {}
    for table, column, data_type in rows:
        current.setdefault(table, {})[column] = data_type
    return current


def _assert_no_column_drift(
    schema: str,
    headers: dict[str, list[str]],
    snapshot: dict[str, dict[str, str]],
    current: dict[str, dict[str, str]],
) -> None:
    """
    Every column the snapshot holds must still exist, at the same type.

    Two separate failures, both silent without this. A column DROPPED since the
    backup makes the load fail with a message about a column that "does not
    exist", naming the target rather than the drift. A column RETYPED loads
    without complaint and produces a restored database whose values mean
    something different from the ones backed up.
    """
    problems: list[str] = []
    for table, header in headers.items():
        live = current.get(table, {})
        for column in header:
            if column not in live:
                problems.append(f"{table}.{column} is in the snapshot but not the schema")
        for column, data_type in snapshot.get(table, {}).items():
            if column in live and live[column] != data_type:
                problems.append(
                    f"{table}.{column} was {data_type!r} at backup time and is "
                    f"{live[column]!r} now"
                )
    if problems:
        raise RestoreSchemaDrift(
            "the snapshot does not match the current schema, so what came back "
            "would not be what was backed up:\n  " + "\n  ".join(sorted(problems))
        )


def _foreign_keys(conn: psycopg.Connection, schema: str) -> list[tuple]:
    return conn.execute(_FOREIGN_KEY_QUERY, (schema, schema)).fetchall()


def _copy_table_in(
    conn: psycopg.Connection,
    schema: str,
    table: str,
    header: list[str],
    manifest_dir: pathlib.Path,
) -> int:
    """
    Load one table's CSV. Returns the row count the server reports, or -1.

    Columns are named explicitly from the file's own header, so a column added
    to the table since the backup is left at its default instead of silently
    absorbing the value of the column next to it.
    """
    statement = sql.SQL(
        "COPY {}.{} ({}) FROM STDIN WITH (FORMAT CSV, HEADER)"
    ).format(
        sql.Identifier(schema),
        sql.Identifier(table),
        sql.SQL(", ").join(sql.Identifier(column) for column in header),
    )
    path = manifest_dir / _filename_for(table)
    with conn.cursor() as cur:
        with path.open("rb") as raw, cur.copy(statement) as copy:
            while chunk := raw.read(1 << 16):
                copy.write(chunk)
        return cur.rowcount


def _table_counts(
    conn: psycopg.Connection, schema: str, tables: list[str]
) -> dict[str, int]:
    """
    COUNT(*) per table, in one round trip.

    Counted from the DATABASE, deliberately, while the manifest's numbers were
    counted from the FILES. That makes the comparison in `verify_restore` a
    statement about a round trip through both, rather than two readings of the
    same source agreeing with themselves.
    """
    if not tables:
        return {}
    parts = [
        sql.SQL("SELECT {name} AS t, count(*) AS n FROM {sch}.{tbl}").format(
            name=sql.Literal(table),
            sch=sql.Identifier(schema),
            tbl=sql.Identifier(table),
        )
        for table in tables
    ]
    rows = conn.execute(sql.SQL(" UNION ALL ").join(parts)).fetchall()
    return {table: count for table, count in rows}


def _advance_sequences(conn: psycopg.Connection, schema: str) -> dict[str, int]:
    """
    Point every sequence past the largest value restored into its column.

    CSV carries no sequence positions, so without this every generator in the
    restored database still points at 1 and the first insert after a recovery
    collides with a row that came out of the backup. Derived from the loaded
    data itself, which is the only place the information survives.
    """
    sequences = conn.execute(_SEQUENCE_QUERY, (schema,)).fetchall()
    if not sequences:
        return {}

    parts = [
        sql.SQL(
            "SELECT {seq} AS s, max({col}) AS m FROM {sch}.{tbl}"
        ).format(
            seq=sql.Literal(sequence),
            col=sql.Identifier(column),
            sch=sql.Identifier(schema),
            tbl=sql.Identifier(table),
        )
        for table, column, sequence in sequences
    ]
    maxima = conn.execute(sql.SQL(" UNION ALL ").join(parts)).fetchall()

    advanced = {
        sequence: int(highest) for sequence, highest in maxima if highest is not None
    }
    if advanced:
        conn.execute(
            sql.SQL("SELECT {}").format(
                sql.SQL(", ").join(
                    sql.SQL("setval({seq}, {val}, true)").format(
                        seq=sql.Literal(sequence), val=sql.Literal(highest)
                    )
                    for sequence, highest in advanced.items()
                )
            )
        )
    return advanced


def restore_backup(
    manifest_dir: pathlib.Path | str, *, schema: str = SCRATCH_SCHEMA
) -> dict[str, int]:
    """
    Rebuild a snapshot into `schema` on the scratch target. Returns {table: rows}.

    The guard runs FIRST, before the manifest is even read: refusing after work
    has begun is a different and much weaker property than refusing before it.

    What CSV does not carry, and where each missing piece comes from
    ----------------------------------------------------------------
    * **Table structure** -- from the live schema, via `LIKE ... INCLUDING ALL`.
      Not hand-generated from the snapshot's column list: `data_type` in
      `information_schema` is a rendered summary, not a DDL fragment, and a
      generator built on it gets identity columns, arrays and user-defined types
      wrong -- which is to say, it gets exactly the interesting columns wrong.
      The snapshot's column list is used as the DRIFT CHECK against that
      structure instead, which is a claim it can actually support.
    * **Dependency order** -- from the order tables are declared across the
      migration files the manifest names. Derived, never listed.
    * **Foreign keys** -- from the catalog, reattached DEFERRABLE and checked at
      COMMIT. `LIKE` deliberately does not copy them, so this is explicit.
    * **Sequence positions** -- from the maximum value actually loaded.

    The load runs in ONE transaction with constraints deferred, so the COMMIT is
    where referential integrity is decided. A snapshot whose rows do not hang
    together fails there, loudly, rather than arriving as a database that looks
    fine until something follows a dangling reference.
    """
    scratch_dsn = ops_secrets.get_secret(SCRATCH_DB_SECRET_ENTRY)
    _assert_scratch_target_is_safe(scratch_dsn, schema)

    manifest_dir = pathlib.Path(manifest_dir)
    manifest = _load_manifest(manifest_dir)
    expected: dict[str, int] = manifest.get("rows") or {}
    snapshot_columns = _read_schema_snapshot(manifest_dir)

    with connect_scratch(schema=schema) as conn:
        live = set(list_tables(conn))
        vanished = sorted(set(expected) - live)
        if vanished:
            raise RestoreSchemaDrift(
                f"the snapshot holds tables the current schema does not: "
                f"{', '.join(vanished)}.\n"
                f"Skipping them would restore a database missing whatever they "
                f"held, and report success for it. Either restore against a tree "
                f"whose migrations still create them, or accept that this "
                f"snapshot is no longer restorable and say so."
            )

        declared = _migration_table_order(manifest.get("migrations") or [])
        ordered = [table for table in declared if table in expected]
        ordered += sorted(set(expected) - set(ordered))

        headers = {table: _csv_header(manifest_dir, table) for table in ordered}

        conn.execute(
            sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema))
        )
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))

        for table in ordered:
            conn.execute(
                sql.SQL("CREATE TABLE {}.{} (LIKE {}.{} INCLUDING ALL)").format(
                    sql.Identifier(schema),
                    sql.Identifier(table),
                    sql.Identifier(SOURCE_SCHEMA),
                    sql.Identifier(table),
                )
            )

        restorable = set(ordered)
        for child, parent, name, child_cols, parent_cols in _foreign_keys(
            conn, SOURCE_SCHEMA
        ):
            if child not in restorable or parent not in restorable:
                continue
            conn.execute(
                sql.SQL(
                    "ALTER TABLE {sch}.{child} ADD CONSTRAINT {name} "
                    "FOREIGN KEY ({ccols}) REFERENCES {sch}.{parent} ({pcols}) "
                    "DEFERRABLE INITIALLY DEFERRED"
                ).format(
                    sch=sql.Identifier(schema),
                    child=sql.Identifier(child),
                    name=sql.Identifier(name),
                    ccols=sql.SQL(", ").join(sql.Identifier(c) for c in child_cols),
                    parent=sql.Identifier(parent),
                    pcols=sql.SQL(", ").join(sql.Identifier(c) for c in parent_cols),
                )
            )

        _assert_no_column_drift(
            schema, headers, snapshot_columns, _current_columns(conn, schema)
        )

        copied: dict[str, int] = {}
        with conn.transaction():
            conn.execute("SET CONSTRAINTS ALL DEFERRED")
            for table in ordered:
                copied[table] = _copy_table_in(
                    conn, schema, table, headers[table], manifest_dir
                )
        # Leaving that block is the COMMIT, and the COMMIT is where every
        # deferred foreign key is validated at once.

        restored = _table_counts(conn, schema, ordered)

        # What the server said it loaded, against what is actually sitting in
        # the table. These agree trivially on a healthy load; they diverge on a
        # partial one, and a partial load that reported a full count is the
        # failure this whole module exists to make impossible.
        disagreed = [
            f"{table}: server reported {copied[table]} copied, "
            f"{restored[table]} present"
            for table in ordered
            if copied[table] >= 0 and copied[table] != restored[table]
        ]
        if disagreed:
            raise RestoreVerificationFailed(
                "the load did not land intact:\n  " + "\n  ".join(disagreed)
            )

        _advance_sequences(conn, schema)

    return restored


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
