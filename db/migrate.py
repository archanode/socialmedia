"""
Migration runner: plain numbered .sql files, applied in lexical order.

Deliberately not Alembic. Alembic is SQLAlchemy-ORM tooling and this project has
no ORM (Brief §B4 chose psycopg direct), so Alembic's main selling point --
autogenerating diffs against ORM models -- has nothing to diff against. What is
left is ceremony. A runner this small is cheaper to own than to configure.

Each file is applied inside its own transaction, so a migration that fails
halfway leaves nothing half-applied.

    .venv\\Scripts\\python.exe -m db.migrate
"""

from __future__ import annotations

import pathlib
import sys

import psycopg

from db.client import get_conn

MIGRATIONS_DIR = pathlib.Path(__file__).resolve().parent / "migrations"


def ensure_migrations_table(conn: psycopg.Connection) -> None:
    with conn.transaction():
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                filename   TEXT PRIMARY KEY,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )


def applied_migrations(conn: psycopg.Connection) -> set[str]:
    ensure_migrations_table(conn)
    rows = conn.execute("SELECT filename FROM schema_migrations").fetchall()
    return {r[0] for r in rows}


def pending_migrations(conn: psycopg.Connection) -> list[pathlib.Path]:
    applied = applied_migrations(conn)
    return sorted(
        (p for p in MIGRATIONS_DIR.glob("*.sql") if p.name not in applied),
        key=lambda p: p.name,
    )


# Arbitrary but fixed: every process that migrates this database must use the same
# key or the lock protects nothing.
MIGRATION_LOCK_KEY = 0x6D6564_69610001


def apply_pending(conn: psycopg.Connection) -> list[str]:
    """Apply every unapplied migration. Returns the filenames that ran.

    Serialised with a session-level advisory lock. Without it, two processes can both
    read the same unapplied set and race: the DDL is not universally idempotent, and
    even where the duplicate `schema_migrations` insert saves us, the loser fails with
    a confusing constraint error rather than simply waiting. `pg_advisory_lock` blocks
    instead, so a concurrent migrate is a short pause and not an error.

    This is a session-level lock, which is why the Session Pooler is required and the
    Transaction Pooler is not usable: under transaction pooling the lock would be
    released at the end of each statement's transaction and would protect nothing.

    Note the lock is taken BEFORE `pending_migrations` reads the ledger -- computing the
    pending set outside the lock would reintroduce the race it exists to close.
    """
    ran: list[str] = []
    conn.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_LOCK_KEY,))
    try:
        for path in pending_migrations(conn):
            with conn.transaction():
                conn.execute(path.read_text(encoding="utf-8"))
                conn.execute(
                    "INSERT INTO schema_migrations (filename) VALUES (%s)",
                    (path.name,),
                )
            ran.append(path.name)
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK_KEY,))
    return ran


def _main() -> int:
    with get_conn() as conn:
        version = conn.execute("SELECT version()").fetchone()[0]
        print(version)

        # gen_random_uuid() is core Postgres since 13, so no extension is needed
        # on any version Supabase currently provisions. Check rather than assume
        # -- it is one query, and the fallback is one line.
        major = conn.execute("SHOW server_version_num").fetchone()[0]
        if int(major) < 130000:
            print("server < 13: enabling pgcrypto for gen_random_uuid()")
            with conn.transaction():
                conn.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")

        ran = apply_pending(conn)

    if ran:
        print(f"applied {len(ran)} migration(s):")
        for name in ran:
            print(f"  + {name}")
    else:
        print("no pending migrations")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
