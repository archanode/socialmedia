"""
Foundation checks: the migration ran, the server is what we think it is, and the
forensic log round-trips.

These are deliberately thin. Their job is to fail loudly and early when the
plumbing is wrong, so that a failure in the tracer or crash-resume tests can be
read as a failure of the state machine rather than of the connection.
"""

from __future__ import annotations

import json

from config import settings
from db.client import log_event


def test_server_version_is_postgres_13_or_newer(db_conn):
    """
    gen_random_uuid() is core Postgres from 13 onward, with no extension needed.

    Later migrations rely on that. Checking it here converts a research
    assumption into a verified fact for one query's worth of cost.
    """
    version = db_conn.execute("SELECT version()").fetchone()[0]
    assert "PostgreSQL" in version, version

    version_num = int(db_conn.execute("SHOW server_version_num").fetchone()[0])
    assert version_num >= 130000, f"server too old for gen_random_uuid(): {version}"

    uuid_value = db_conn.execute("SELECT gen_random_uuid()").fetchone()[0]
    assert uuid_value is not None


def test_migration_001_is_recorded(db_conn):
    applied = {
        r[0]
        for r in db_conn.execute("SELECT filename FROM schema_migrations").fetchall()
    }
    assert "001_ops_core.sql" in applied, applied


def test_ops_core_tables_exist(db_conn):
    rows = db_conn.execute(
        """
        SELECT table_name FROM information_schema.tables
         WHERE table_schema = 'public'
           AND table_name = ANY(%s)
        """,
        (["pipeline_runs", "pipeline_stages", "dead_letter", "events"],),
    ).fetchall()
    assert {r[0] for r in rows} == {
        "pipeline_runs",
        "pipeline_stages",
        "dead_letter",
        "events",
    }


def test_log_event_round_trips(clean_ops_tables):
    conn = clean_ops_tables
    log_event(conn, "test.foundation", answer=42, note="round trip")

    row = conn.execute(
        "SELECT category, detail FROM events WHERE category = %s",
        ("test.foundation",),
    ).fetchone()

    assert row is not None, "log_event wrote nothing"
    category, detail = row
    assert category == "test.foundation"
    # psycopg returns JSONB as a parsed dict; be tolerant of a str either way.
    if isinstance(detail, str):
        detail = json.loads(detail)
    assert detail == {"answer": 42, "note": "round trip"}


def test_invariants_spend_cap_is_readable_with_its_window():
    """
    The cap and its window must come back together -- an amount without a period
    is not a cap. See the comment in config/invariants.yaml.
    """
    cap, window = settings.get_spend_cap()
    assert cap > 0
    assert window > 0


def test_process_caps_are_defined():
    """REQ-009's subagent fan-out ceiling exists as config, not as a magic number."""
    assert settings.SUBAGENT_SPAWN_DEPTH >= 1
    assert settings.MAX_CONCURRENT_SUBAGENTS >= 1
