"""
The daily backup job: one CSV per table, plus a schema snapshot.

    .venv\\Scripts\\python.exe -m ops.backup                   # take one now
    .venv\\Scripts\\python.exe -m ops.backup --list            # show what exists
    .venv\\Scripts\\python.exe -m ops.backup --verify-restore  # rebuild the newest

WHAT "VERIFIED" MEANS HERE -- read this before trusting it
-----------------------------------------------------------
Writing files and being able to rebuild a database from them are different
claims, and the gap between them is where organisations discover at recovery
time that years of backups were unusable. Every manifest still carries
`restore_verified` as a literal field, and it is written FALSE by the backup and
flipped to true only by `verify_restore`, which rebuilds the snapshot into an
isolated scratch schema and then checks the RESULT: every table's row count
against the manifest, plus a JOIN across every foreign key in the restored
schema, plus a refusal if none of those JOINs ran over a single row. An exit
status proves none of that, which is why none of it is inferred from one.

A snapshot whose manifest still says `restore_verified: false` has not been
tested. That is a statement of fact about that directory, not a disclaimer.

Why COPY and not pg_dump
------------------------
`pg_dump` is not installed on this machine and installing it adds a versioned
client-tools dependency that has to track the server (17.6). `COPY ... TO
STDOUT` needs nothing beyond the psycopg connection this system already has, and
works unchanged over the Supabase Session Pooler. The cost is real: CSV carries
no constraints, no indexes, no sequence positions and no foreign-key ordering.
The restore path below therefore DERIVES each of those rather than pretending
the file carried it -- see `restore_backup` for where each missing piece is
recovered from.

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
from db.client import (
    IsolatedTargetUnsafe,
    assert_entry_is_not_production,
    connect_isolated,
    log_event,
)
from db.migrate import MIGRATIONS_DIR

logger = logging.getLogger(__name__)

__all__ = [
    "BACKUP_ROOT",
    "EVENT_RETENTION_DAYS",
    "KEPT_EVENT_CATEGORY_PATTERNS",
    "MANIFEST_NAME",
    "MEDIA_FILE_RETENTION_DAYS",
    "RETENTION_DIRECTORIES",
    "TRACER_RUN_RETENTION_DAYS",
    "SCHEMA_SNAPSHOT_NAME",
    "SCRATCH_DB_SECRET_ENTRY",
    "SCRATCH_SCHEMA",
    "MissingSnapshot",
    "RestoreError",
    "RestoreSchemaDrift",
    "RestoreVerificationFailed",
    "ScratchTargetUnsafe",
    "compare_restored_counts",
    "connect_scratch",
    "drop_scratch_schema",
    "latest_snapshot",
    "list_tables",
    "restore_backup",
    "restore_verify_job",
    "retention_sweep_job",
    "run_backup",
    "sweep_events",
    "sweep_retention",
    "sweep_tracer_runs",
    "sweep_variant_media",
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


#: Python's csv module refuses any field over 128 KiB by default ("field larger
#: than field limit (131072)"). Postgres writes JSONB and text columns of any
#: size, and from 2026-11-24 one row exceeded it: every nightly backup aborted
#: in the row count, after exporting, with no manifest written -- a week with no
#: restorable snapshot (found 2026-11-30). The data was fine; the reader was the
#: limit. 2**31 - 1 because the limit is a C long, 32-bit on Windows, so
#: sys.maxsize overflows there.
CSV_FIELD_SIZE_LIMIT = 2**31 - 1
csv.field_size_limit(CSV_FIELD_SIZE_LIMIT)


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


def _assert_scratch_target_is_safe(schema: str) -> None:
    """
    Refuse, before any SQL, if the restore target could destroy something.

    Two separate dangers, and both are checked here because both are decided
    before a connection exists:

    * **The DATABASE.** Delegated to `db.client.assert_entry_is_not_production`,
      which is `tests/conftest.py`'s fail-closed G-02-1 guard living where D-05
      says such guarantees have to live -- next to the only place a connection
      is constructed. This module never sees or handles a DSN at all, which is
      also why it cannot leak one into a log.
    * **The SCHEMA.** The first thing a restore does to its target is DROP it,
      so the schema name is exactly as dangerous as the DSN, and pointing a
      correctly-isolated restore at the wrong schema on the right database still
      destroys whatever was there.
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

    try:
        assert_entry_is_not_production(SCRATCH_DB_SECRET_ENTRY)
    except IsolatedTargetUnsafe as exc:
        raise ScratchTargetUnsafe(
            f"{exc}\n"
            f"(refused while preparing to DROP and rebuild schema {schema!r})"
        ) from exc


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


def _open_scratch_connection() -> psycopg.Connection:
    """
    A connection to the scratch target, owned by the caller and never cached.

    Constructed by `db.client`, never here: D-05 makes that module the only
    legal place a connection is built, precisely so a guard deciding WHICH
    database is about to be dropped cannot be one refactor away from being
    skipped. `connect_isolated` re-runs the production check itself, so even a
    direct call to this function cannot reach production.
    """
    return connect_isolated(SCRATCH_DB_SECRET_ENTRY)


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
    _assert_scratch_target_is_safe(schema)
    conn = _open_scratch_connection()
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
    _assert_scratch_target_is_safe(schema)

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


def compare_restored_counts(
    expected: dict[str, int], restored: dict[str, int]
) -> list[str]:
    """
    Every table whose restored count disagrees with the manifest, named.

    Pure, so the comparison can be tested without a database and so a caller
    cannot get a bare True back from it. One mismatched table fails the whole
    verification -- a partially correct restore is not a restore, and reporting
    "failed" without naming the table sends the operator into a 40-table diff at
    the exact moment they are recovering from something.
    """
    problems: list[str] = []
    for table in sorted(set(expected) | set(restored)):
        want = expected.get(table)
        got = restored.get(table)
        if want == got:
            continue
        if want is None:
            problems.append(f"{table}: restored {got} rows, but the manifest does "
                            f"not list it")
        elif got is None:
            problems.append(f"{table}: the manifest lists {want} rows, and it was "
                            f"not restored at all")
        else:
            problems.append(f"{table}: backed up {want} rows, restored {got}")
    return problems


def _qualified(alias: str, column: str):
    return sql.SQL("{}.{}").format(sql.Identifier(alias), sql.Identifier(column))


def _referential_checks(
    conn: psycopg.Connection, schema: str, tables: set[str]
) -> list[dict]:
    """
    Follow every foreign key in the restored schema with an actual JOIN.

    This is D-60's floor and the reason "the command returned 0" does not meet
    it. Row counts alone cannot see a restore that loaded the right NUMBER of
    rows into every table while breaking what points at what -- which is the
    exact failure a CSV snapshot invites, since CSV carries no foreign-key
    ordering at all.

    `checked_rows` is reported per relationship on purpose. A LEFT JOIN over an
    empty table finds zero orphans, so an unreported zero here would be a pass
    that asserted nothing; the caller refuses on it.
    """
    relationships = [
        (child, parent, name, child_cols, parent_cols)
        for child, parent, name, child_cols, parent_cols in _foreign_keys(conn, schema)
        if child in tables and parent in tables
    ]
    if not relationships:
        return []

    parts = []
    for child, parent, name, child_cols, parent_cols in relationships:
        present = sql.SQL(" AND ").join(
            sql.SQL("{} IS NOT NULL").format(_qualified("c", column))
            for column in child_cols
        )
        joined = sql.SQL(" AND ").join(
            sql.SQL("{} = {}").format(_qualified("c", child_col), _qualified("p", parent_col))
            for child_col, parent_col in zip(child_cols, parent_cols)
        )
        dangling = sql.SQL("{} IS NULL").format(_qualified("p", parent_cols[0]))
        parts.append(
            sql.SQL(
                "SELECT {name} AS fk, "
                "count(*) FILTER (WHERE {present}) AS checked, "
                "count(*) FILTER (WHERE {present} AND {dangling}) AS orphans "
                "FROM {sch}.{child} AS c "
                "LEFT JOIN {sch}.{parent} AS p ON {joined}"
            ).format(
                name=sql.Literal(name),
                present=present,
                dangling=dangling,
                sch=sql.Identifier(schema),
                child=sql.Identifier(child),
                parent=sql.Identifier(parent),
                joined=joined,
            )
        )

    measured = {
        name: (checked, orphans)
        for name, checked, orphans in conn.execute(
            sql.SQL(" UNION ALL ").join(parts)
        ).fetchall()
    }
    return [
        {
            "constraint": name,
            "child": child,
            "parent": parent,
            "columns": list(child_cols),
            "checked_rows": measured[name][0],
            "orphans": measured[name][1],
        }
        for child, parent, name, child_cols, _ in relationships
    ]


def verify_restore(
    manifest_dir: pathlib.Path | str, *, schema: str = SCRATCH_SCHEMA
) -> dict:
    """
    Restore a snapshot and check the RESULT, then record the check on the
    manifest that was checked.

    What "verified" means here, and what it deliberately does not
    -------------------------------------------------------------
    D-60 names the floor: row counts per table against the manifest, plus at
    least one referential spot-check. Exit status is explicitly insufficient --
    a restore command that returns 0 is roughly what `restore_verified: false`
    already meant, so flipping the flag on one would be theatre.

    Three things must therefore all hold, and any one of them failing leaves the
    flag false:

      1. Every table the manifest names came back at exactly the count the
         manifest recorded -- counted from the database, against a number
         counted from the files.
      2. Every foreign key in the restored schema resolves. Checked by JOIN, in
         the restored schema, against the data that was actually loaded.
      3. At least one of those JOINs ran over rows that exist. A referential
         check over an empty table finds nothing wrong and proves nothing; a
         `restore_verified: true` earned that way is worse than a false one,
         because somebody will believe it.

    The flag lands on the snapshot's own manifest.json rather than in a log,
    because the directory is what an operator will be looking at during a
    recovery, and it is the thing that outlives this process.

    The scratch schema is dropped in a `finally` on every path (T-07-13): it
    holds a second copy of the real data and nothing needs it after this
    returns, including -- especially -- after a failure.
    """
    _assert_scratch_target_is_safe(schema)

    manifest_dir = pathlib.Path(manifest_dir)
    manifest = _load_manifest(manifest_dir)
    manifest_path = manifest_dir / MANIFEST_NAME

    try:
        restored = restore_backup(manifest_dir, schema=schema)

        mismatched = compare_restored_counts(manifest.get("rows") or {}, restored)
        if mismatched:
            raise RestoreVerificationFailed(
                f"{manifest_dir.name} restored with the wrong contents:\n  "
                + "\n  ".join(mismatched)
            )

        with connect_scratch(schema=schema) as conn:
            checks = _referential_checks(conn, schema, set(restored))

        broken = [
            f"{check['child']}.{'/'.join(check['columns'])} -> {check['parent']}: "
            f"{check['orphans']} of {check['checked_rows']} rows point at nothing"
            for check in checks
            if check["orphans"]
        ]
        if broken:
            raise RestoreVerificationFailed(
                f"{manifest_dir.name} restored with broken referential "
                f"integrity:\n  " + "\n  ".join(broken)
            )

        checked_rows = sum(check["checked_rows"] for check in checks)
        if checked_rows == 0:
            raise RestoreVerificationFailed(
                f"{manifest_dir.name} restored, but not one referential check "
                f"ran over a single row, so nothing about its integrity was "
                f"actually tested ({len(checks)} relationships followed, all of "
                f"them empty).\n"
                f"A JOIN over an empty table finds no orphans and means nothing. "
                f"D-60 requires a referential spot-check that actually checks, "
                f"so this snapshot does not meet the bar -- verify one taken "
                f"against a database with data in it."
            )

        verified_at = datetime.datetime.now(datetime.UTC).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        manifest["restore_verified"] = True
        manifest["restore_verified_at"] = verified_at
        manifest["restore_verified_rows"] = restored
        manifest["restore_referential_checks"] = checks
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

        logger.info(
            "restore verified %s: %d tables, %d rows, %d referential "
            "relationships over %d rows",
            manifest_dir.name,
            len(restored),
            sum(restored.values()),
            len(checks),
            checked_rows,
        )
        return {
            "directory": str(manifest_dir),
            "verified": True,
            "verified_at": verified_at,
            "rows": restored,
            "referential_checks": checks,
            "checked_rows": checked_rows,
        }
    finally:
        try:
            drop_scratch_schema(schema)
        except Exception:
            # Never mask the real failure with a cleanup failure. The schema
            # surviving is a disclosure problem worth logging; it is not worth
            # replacing the diagnosis of why verification failed.
            logger.exception("could not drop the scratch schema %r", schema)


def latest_snapshot(root: pathlib.Path | str | None = None) -> pathlib.Path | None:
    """The newest snapshot directory, or None. Matches DIRECTORY_PATTERN strictly."""
    root = pathlib.Path(root) if root is not None else BACKUP_ROOT
    if not root.exists():
        return None
    snapshots = sorted(
        (p for p in root.iterdir() if p.is_dir() and DIRECTORY_PATTERN.match(p.name)),
        key=lambda p: p.name,
    )
    return snapshots[-1] if snapshots else None


def restore_verify_job(root: pathlib.Path | str | None = None) -> dict | None:
    """
    Scheduler entrypoint for restore-and-verify. Never raises into APScheduler.

    Same swallow-and-log shape as `backup_job`, for the same reason: a job that
    raises into the scheduler kills itself and every later run of itself, which
    converts one failed verification into no verifications at all. The failure
    is logged AND written to the event stream, so a verification that quietly
    stopped happening shows up as a gap the health job can see rather than as
    silence.

    Wired into the scheduler as `job:restore_verify` (weekly, Sunday 05:00)
    on 2026-09-11 -- the earlier "operator decision" framing had converged on
    the verification never running at all, which left every manifest saying
    `restore_verified: false` and nobody ever proving the backups restorable.
    """
    from db.client import get_conn

    try:
        directory = latest_snapshot(root)
        if directory is None:
            raise MissingSnapshot(
                f"no snapshot to verify under "
                f"{pathlib.Path(root) if root is not None else BACKUP_ROOT}"
            )
        result = verify_restore(directory)
        with get_conn() as conn:
            log_event(
                conn,
                "restore.verified",
                directory=directory.name,
                tables=len(result["rows"]),
                total_rows=sum(result["rows"].values()),
                referential_rows_checked=result["checked_rows"],
            )
        return result
    except Exception as exc:
        logger.exception("restore verification failed")
        try:
            with get_conn() as conn:
                log_event(
                    conn,
                    "restore.verify_failed",
                    error=f"{type(exc).__name__}: {exc}",
                )
        except Exception:
            logger.exception("could not record the restore-verification failure")
        return None


# ---------------------------------------------------------------------------
# The monthly retention sweep -- growth is a slow outage
# ---------------------------------------------------------------------------
#
# Nothing in this system deleted anything before 2026-09-11. The tracer alone
# wrote runs and events around the clock, every variant kept its rendered
# media on disk forever, and the only ceiling on any of it was the disk. This
# sweep is the ceiling. It runs monthly (`job:retention` in the scheduler),
# fails SOFT -- each of its three sweeps is independently wrapped, because a
# failed media unlink must not stop the event sweep -- and writes one
# `retention.swept` event so its own activity is visible on the same forensic
# stream it prunes.

#: How long an ordinary forensic event is kept. Ninety days matches the
#: longest horizon anything in this system reads: platform metrics retention
#: (Instagram deletes Insights at 90 days [V], `metrics/collector.py`'s
#: RETENTION_DAYS), which bounds every learning-loop lookback. An engineering
#: constant, not governance -- it tunes disk and query cost, never behaviour.
EVENT_RETENTION_DAYS = 90

#: Event categories the sweep NEVER deletes, at any age. What is kept and why:
#:
#:   spend.%          REQ-009's refusal-and-reconciliation trail. cost_ledger
#:                    is the authoritative spend record, but WHY a stage was
#:                    refused -- cap, floor, unreadable balance -- lives only
#:                    here, and a spend dispute is exactly the kind of
#:                    question that arrives months late.
#:   publish.%        REQ-001/REQ-002 forensics: what went to the wire, what
#:                    was refused, what a recovery reconciled. "Was this
#:                    double-posted / was AI disclosure set" must stay
#:                    answerable for the life of the post, which is unbounded.
#:   intent.%         The write-ahead marker trail (D-13). An intent event is
#:                    the only narrative record of a side-effect window; the
#:                    table row clears, the event is the history.
#:   token_refresh.%  REQ-015's rotation forensics -- the publish account's
#:                    credential history, publish-adjacent by D-12's own
#:                    framing (rotation and idempotent publishing share one
#:                    primitive).
#:   sandbox.blocked_publication
#:                    A publication that was STOPPED. The negative space of
#:                    the publish record is part of the publish record.
KEPT_EVENT_CATEGORY_PATTERNS = (
    "spend.%",
    "publish.%",
    "intent.%",
    "token_refresh.%",
    "sandbox.blocked_publication",
)

#: How long tracer runs and their stages are kept. The tracer is a liveness
#: canary -- its runs prove the scheduler was alive, and nothing reads them
#: past the health job's 24-hour silent-stream window. Two weeks matches
#: RETENTION_DIRECTORIES' reasoning: a fortnight's holiday is the realistic
#: gap between "something odd happened" and "somebody looked".
TRACER_RUN_RETENTION_DAYS = 14

#: How long a variant's rendered media files stay on local disk. REQ-004's
#: maturation windows are 10 days (TikTok) and 3 days (Instagram); 45 days is
#: the longest of those plus a month of margin for the human cases -- an
#: operator re-inspecting a post that underperformed, a regeneration lineage
#: dispute. The DURABLE copy of every published asset lives in Supabase
#: storage (the publish path uploads it, D-34); what this sweeps is the local
#: working copy whose stated lifetime obligation -- "still on disk when the
#: operator approves" (generation/pipeline.py) -- expired long ago.
MEDIA_FILE_RETENTION_DAYS = 45


def sweep_events(conn: psycopg.Connection) -> int:
    """DELETE ordinary events past retention. Returns rows removed."""
    not_kept = sql.SQL(" AND ").join(
        sql.SQL("category NOT LIKE {}").format(sql.Literal(pattern))
        for pattern in KEPT_EVENT_CATEGORY_PATTERNS
    )
    cur = conn.execute(
        sql.SQL(
            "DELETE FROM events WHERE ts < now() - make_interval(days => {days}) "
            "AND {not_kept}"
        ).format(days=sql.Literal(EVENT_RETENTION_DAYS), not_kept=not_kept)
    )
    return cur.rowcount


def sweep_tracer_runs(conn: psycopg.Connection) -> dict[str, int]:
    """
    DELETE old tracer runs and their stages. Returns {'stages': n, 'runs': n}.

    Tracer ONLY -- every other pipeline's runs are real work with real
    forensic value and are not this sweep's to judge. Two guards on top of
    the age cutoff, both deliberate:

      * terminal statuses only ('completed'/'failed'): an active or
        interrupted run, however old, is owed work and the resume machinery's
        to deal with, not the janitor's.
      * a stage with a dead_letter row survives (and keeps its run alive),
        because dead_letter.stage_id is an FK the delete would break -- and
        because an unresolved failure's forensics are precisely what must
        outlive housekeeping.
    """
    with conn.transaction():
        stages = conn.execute(
            """
            DELETE FROM pipeline_stages ps
             USING pipeline_runs pr
             WHERE pr.id = ps.run_id
               AND pr.pipeline_type = 'tracer'
               AND pr.status IN ('completed', 'failed')
               AND pr.started_at < now() - make_interval(days => %s)
               AND NOT EXISTS (
                   SELECT 1 FROM dead_letter dl WHERE dl.stage_id = ps.id
               )
            """,
            (TRACER_RUN_RETENTION_DAYS,),
        ).rowcount
        runs = conn.execute(
            """
            DELETE FROM pipeline_runs pr
             WHERE pr.pipeline_type = 'tracer'
               AND pr.status IN ('completed', 'failed')
               AND pr.started_at < now() - make_interval(days => %s)
               AND NOT EXISTS (
                   SELECT 1 FROM pipeline_stages ps WHERE ps.run_id = pr.id
               )
            """,
            (TRACER_RUN_RETENTION_DAYS,),
        ).rowcount
    return {"stages": stages, "runs": runs}


def sweep_variant_media(conn: psycopg.Connection) -> dict[str, int]:
    """
    Unlink rendered media FILES for variants past the retention window.

    FILES, never rows: `content_variants` keeps its full record -- caption,
    QA verdicts, attribution URL, and the (now dangling) paths, which is the
    honest state: "this was rendered, and its working copy was swept". A
    reader that needs the bytes of a published post fetches the storage copy.

    Fail-soft per file: one locked or vanished file must not stop the sweep,
    and a path that no longer exists is counted as already gone rather than
    an error -- the sweep is idempotent across months by construction.
    """
    rows = conn.execute(
        """
        SELECT v.id, v.asset_path, v.cover_path, v.media_paths
          FROM content_variants v
          JOIN content_items i ON i.id = v.content_item_id
         WHERE i.created_at < now() - make_interval(days => %s)
           AND (v.asset_path IS NOT NULL OR v.cover_path IS NOT NULL
                OR v.media_paths IS NOT NULL)
        """,
        (MEDIA_FILE_RETENTION_DAYS,),
    ).fetchall()

    removed = 0
    failed = 0
    for _variant_id, asset_path, cover_path, media_paths in rows:
        # A carousel's slides too (migration 036, 2026-10-06). Slide 1 IS
        # asset_path, so the set dedupes it -- the second unlink would only
        # count as already gone, but a counted no-op is noise in the report.
        slides = media_paths if isinstance(media_paths, list) else []
        seen: set[str] = set()
        for raw in (asset_path, cover_path, *slides):
            if not raw or str(raw) in seen:
                continue
            seen.add(str(raw))
            try:
                path = pathlib.Path(raw)
                # is_file(), not exists(): a directory sitting at a recorded
                # path is a corruption to leave alone, never something to
                # rmtree from a janitor job.
                if path.is_file():
                    path.unlink()
                    removed += 1
            except Exception:
                failed += 1
                logger.warning("could not sweep media file %r", raw, exc_info=True)
    return {"variants": len(rows), "files_removed": removed, "files_failed": failed}


def retention_sweep_job() -> dict | None:
    """
    Scheduler entrypoint for the monthly sweep. Never raises into APScheduler.

    Three independent sweeps, each wrapped: a failure in one is logged and
    recorded, and the others still run. The summary event is written even on
    partial failure -- a sweep whose own record can be silenced by one bad
    file is a sweep nobody can audit.
    """
    from db.client import get_conn

    summary: dict[str, object] = {}
    try:
        with get_conn() as conn:
            for name, sweep in (
                ("events_removed", sweep_events),
                ("tracer", sweep_tracer_runs),
                ("media", sweep_variant_media),
            ):
                try:
                    summary[name] = sweep(conn)
                except Exception as exc:
                    logger.exception("retention sweep %r failed", name)
                    summary[name] = f"failed: {type(exc).__name__}: {exc}"
            log_event(conn, "retention.swept", **summary)
            logger.info("retention sweep: %s", summary)
            return summary
    except Exception:
        logger.exception("retention sweep could not run at all")
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ops.backup")
    parser.add_argument("--list", action="store_true", help="show existing snapshots")
    parser.add_argument(
        "--keep", type=int, default=RETENTION_DIRECTORIES, help="snapshots to retain"
    )
    parser.add_argument(
        "--verify-restore",
        action="store_true",
        help="rebuild the newest snapshot into the scratch schema and check it",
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

    if args.verify_restore:
        directory = latest_snapshot()
        if directory is None:
            print(f"No snapshot to verify ({BACKUP_ROOT}).")
            return 1
        try:
            result = verify_restore(directory)
        except RestoreError as exc:
            print(f"NOT VERIFIED: {directory.name}\n{exc}")
            return 1
        print(
            f"Verified {directory.name}: {len(result['rows'])} tables, "
            f"{sum(result['rows'].values())} rows, "
            f"{len(result['referential_checks'])} referential relationships "
            f"followed over {result['checked_rows']} rows."
        )
        return 0

    from db.client import get_conn

    with get_conn() as conn:
        result = run_backup(conn, keep=args.keep)
    print(f"Wrote {result['directory']}")
    print(
        "NOTE: this snapshot has NOT been restore-tested yet. Prove it with:\n"
        "    .venv\\Scripts\\python.exe -m ops.backup --verify-restore"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
