"""
Shared fixtures.

These tests talk to the REAL Supabase database over the Session Pooler. That is
not laziness about mocking -- it is forced by what the phase is proving. There
is no local Postgres anywhere in this architecture (Docker is rejected by D-19,
Supabase is the only Postgres by D-01/D-04), and the crash-resume proof's entire
premise is that state survives process death, which requires the state to be
genuinely COMMITTED. The usual "wrap each test in a transaction and roll back"
isolation trick would make that test vacuous: a child process cannot see rows
inside another process's uncommitted transaction, so there would be nothing to
resume from.

Isolation is therefore by truncation, not by rollback.
"""

from __future__ import annotations

import os
import pathlib
import sys

import pytest
from psycopg import sql

# Repo root on sys.path. pyproject.toml sets pythonpath too, but a subprocess
# spawned by a test does not inherit pytest's sys.path manipulation -- it needs
# PYTHONPATH in its environment, which this makes available consistently.
REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# The venv interpreter, used for every subprocess a test launches. sys.executable
# is already this when pytest runs under the venv, but being explicit means a
# test cannot accidentally launch a system Python that has none of the pins.
VENV_PYTHON = REPO_ROOT / ".venv" / "Scripts" / "python.exe"

# Every table this plan's tests own. Truncated together with CASCADE because
# pipeline_stages -> pipeline_runs and dead_letter -> pipeline_stages are real
# FKs; truncating them separately in the wrong order fails.
# `write_ahead_intents` is here rather than in B5_TABLES because it is ops
# infrastructure (migration 003, D-12), not a §B5 table -- and it MUST be
# truncated between tests: an uncleared marker left behind by a crash-scenario
# test is, by design, indistinguishable from a real crash, so the next test to
# call begin_intent for the same key would fail with AlreadyInFlight for reasons
# that have nothing to do with what it was testing.
OPS_TABLES = (
    "dead_letter",
    "pipeline_stages",
    "pipeline_runs",
    "write_ahead_intents",
    "events",
)

# Every table migration 002 ported from Brief §B5, plus the ops tables, because
# pipeline_runs.asset_id now references assets(id) and a TRUNCATE of `assets`
# cannot leave that dangling.
#
# One TRUNCATE ... CASCADE over the whole set rather than per-table DELETEs in
# dependency order: the FK graph here is genuinely tangled (content_variants and
# generation_jobs reference each other), and CASCADE is the only ordering that
# is correct without being maintained by hand every time a table is added.
#
# RESTART IDENTITY matters more than it looks: without it, ids climb across test
# runs and a test that accidentally depends on "the first asset has id 1" passes
# once and then never again.
B5_TABLES = (
    "cost_ledger",
    "agent_runs",
    "agent_scorecards",
    "experiments",
    "playbook",
    "posteriors",
    "post_scores",
    "metrics_timeseries",
    "publications",
    "approvals",
    "generation_jobs",
    "content_variants",
    "content_attributes",
    "content_items",
    "tactics",
    "strategies",
    "trend_signals",
    "research_findings",
    "competitor_posts",
    "competitors",
    "accounts",
    "channels",
    "assets",
) + OPS_TABLES


# Distinct from db/migrate.py's MIGRATION_LOCK_KEY: migrating and running the
# suite are different exclusivities, and sharing one key would make a migration
# block a test run for no reason.
TEST_SUITE_LOCK_KEY = 0x6D6564_69610002


@pytest.fixture(scope="session", autouse=True)
def _migrated_database():
    """
    Assert credentials exist, then bring the schema up to date -- once per run.

    Autouse and session-scoped: no DB-touching test in this suite is meaningful
    against an unmigrated database, so making it opt-out rather than opt-in
    removes a whole class of confusing failure.
    """
    # D-22 as amended: the store is ops.secrets (machine-scoped DPAPI), not
    # keyring. The DPAPI migration repointed every source call site but left
    # these two test call sites on `import keyring` while uninstalling the
    # package -- which took the whole suite from 502 passing to 502 collection
    # errors, silently, because nothing re-ran it. Read through the same
    # accessor db/client.py uses so the two cannot diverge again.
    from ops.secrets import get_secret, store_location

    from db.client import KEYRING_DB_URL_ENTRY, KEYRING_SERVICE, close_pool

    if not get_secret(KEYRING_DB_URL_ENTRY):
        pytest.exit(
            f"Missing secret {KEYRING_DB_URL_ENTRY!r} in the machine-scoped "
            f"secret store (service {KEYRING_SERVICE!r}, {store_location()}).\n"
            f"This is the user_setup step for plan 01-01. Store the Supabase "
            f"SESSION POOLER URI (port 5432) with:\n"
            f"    .venv\\Scripts\\python.exe ops/store_secret.py "
            f"{KEYRING_DB_URL_ENTRY}",
            returncode=1,
        )

    import os

    import psycopg

    from db.client import get_conn
    from db.migrate import apply_pending

    # --- Exclusivity across concurrent pytest processes -----------------------
    #
    # Every DB-touching test in this suite runs against ONE shared live Supabase
    # database, and the cleanup fixtures below `TRUNCATE ... CASCADE` whole table
    # sets. Two pytest processes therefore delete each other's rows mid-test.
    #
    # This is not hypothetical: during wave 2 two executors ran the suite
    # concurrently and produced `LookupError: no pipeline_runs row with id 2` and
    # `DeadlockDetected` in tests that passed cleanly on an exclusive re-run. Both
    # reported it independently. The real cost is not the failure -- it is that a
    # red run stops being evidence of a defect, so every failure has to be
    # re-checked for exclusivity before it can be believed. A test suite you have
    # to interrogate before trusting is barely a test suite.
    #
    # A session-level advisory lock makes concurrent runs QUEUE instead of
    # interleave. Same mechanism `db/migrate.py` uses, different key. Held on a
    # dedicated connection for the whole session: the pooled connections come and
    # go, and a session-level lock dies with the session that took it.
    #
    # Set GSD_TEST_NO_DB_LOCK=1 to opt out (e.g. to reproduce the race deliberately).
    lock_conn = None
    if not os.environ.get("GSD_TEST_NO_DB_LOCK"):
        from db.client import _fetch_db_url  # D-05 chokepoint owns DSN resolution

        lock_conn = psycopg.connect(_fetch_db_url(), connect_timeout=30)
        lock_conn.autocommit = True
        got = lock_conn.execute(
            "SELECT pg_try_advisory_lock(%s)", (TEST_SUITE_LOCK_KEY,)
        ).fetchone()[0]
        if not got:
            print(
                "\n[conftest] another pytest run holds the database; waiting for it "
                "to finish rather than corrupting both runs...",
                flush=True,
            )
            lock_conn.execute("SELECT pg_advisory_lock(%s)", (TEST_SUITE_LOCK_KEY,))

    try:
        with get_conn() as conn:
            apply_pending(conn)
        yield
    finally:
        close_pool()
        if lock_conn is not None:
            try:
                lock_conn.execute(
                    "SELECT pg_advisory_unlock(%s)", (TEST_SUITE_LOCK_KEY,)
                )
            finally:
                lock_conn.close()


@pytest.fixture()
def db_conn(_migrated_database):
    """A pooled connection (autocommit) for a single test."""
    from db.client import get_conn

    with get_conn() as conn:
        yield conn


@pytest.fixture()
def clean_ops_tables(db_conn):
    """
    Truncate the ops tables before the test body runs.

    Before, not after, on purpose: when a test fails, the rows it left behind
    are the evidence of why. Cleaning up afterwards would delete exactly the
    state worth inspecting.
    """
    # Table names cannot be bound as query parameters, so this composes them as
    # SQL identifiers rather than interpolating them into a string. OPS_TABLES is
    # a hardcoded constant so an f-string would be safe in fact -- but "safe
    # because of where the value happens to come from" is exactly the reasoning
    # that stops being true after someone edits it, and it would also trip the
    # static no-f-string-SQL check landing in plan 01-05.
    db_conn.execute(
        sql.SQL("TRUNCATE {} RESTART IDENTITY CASCADE").format(
            sql.SQL(", ").join(sql.Identifier(t) for t in OPS_TABLES)
        )
    )
    return db_conn


@pytest.fixture()
def clean_b5_tables(db_conn):
    """
    Truncate the full §B5 table set before the test body runs.

    Same before-not-after rule as `clean_ops_tables`: a failed test's leftover
    rows are the evidence of why it failed.

    ONE exception to that rule is enforced by `cost_ledger` specifically -- see
    tests/test_spend_guard.py. Over-cap ledger rows left behind by a test are
    not evidence, they are a landmine: the next unrelated pipeline run reads
    them, trips the real spend cap, and refuses to launch for reasons that have
    nothing to do with the code under test. The spend tests keep their seeded
    amounts far below the operator's configured cap for that reason, and inject
    their own cap rather than relying on the real one.
    """
    db_conn.execute(
        sql.SQL("TRUNCATE {} RESTART IDENTITY CASCADE").format(
            sql.SQL(", ").join(sql.Identifier(t) for t in B5_TABLES)
        )
    )
    return db_conn


@pytest.fixture()
def clean_capability_probes(db_conn):
    """
    A test needs a known probe state; the operator needs their evidence back.

    `capability_probes` (migration 004) is deliberately NOT in `OPS_TABLES` or
    `B5_TABLES`, so it is never truncated by the fixtures above -- and the
    reason is specific rather than stylistic. Every table in those lists holds
    state the system PRODUCED. This one holds observations a HUMAN made: a
    logged-out browser check of a live post, a disclosure seen working on the
    wire. The suite runs against the same Supabase project the operator uses
    (`tests/conftest.py` truncates real tables by design), so adding this table
    to the truncate list would mean a test run silently destroys evidence that
    can only be recreated by publishing another live post and looking at it.

    The gate would re-arm, which is the safe direction -- but "safe direction"
    is not the standard here. `db/migrations/004_capability_probes.sql` states
    the whole point of the `evidence` column: an unevidenced flag is the
    `[M]`-laundered-into-fact failure this project is most likely to die of, and
    destroying the evidence while leaving the operator to re-record from memory
    is a way of arriving there.

    So: snapshot, clear, yield, restore. This is the one place in the suite that
    restores AFTER rather than only cleaning before, and it is the exception
    that proves the rule -- the rows being put back are not this test's leftover
    evidence, they are somebody else's.
    """
    saved = db_conn.execute(
        "SELECT platform, capability, media_type, verified_at, evidence "
        "FROM capability_probes"
    ).fetchall()
    db_conn.execute("DELETE FROM capability_probes")
    try:
        yield db_conn
    finally:
        db_conn.execute("DELETE FROM capability_probes")
        for row in saved:
            db_conn.execute(
                "INSERT INTO capability_probes "
                "(platform, capability, media_type, verified_at, evidence) "
                "VALUES (%s, %s, %s, %s, %s)",
                row,
            )


@pytest.fixture()
def child_env():
    """
    Base environment for a subprocess-launched orchestrator.

    PYTHONPATH is set explicitly because `python -m orchestrator.main` in a child
    process does not inherit pytest's sys.path edits, and PYTHONUNBUFFERED so a
    child that gets killed mid-write does not lose its output to a stdio buffer.
    """
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT)
    env["PYTHONUNBUFFERED"] = "1"
    # Telegram is LIVE from plan 01-06 onward, and `orchestrator.main` builds a
    # real notifier at startup. Without this, any subprocess test that drives a
    # failing stage would send a real page to the operator's phone on every
    # suite run -- and the predictable response to that is to mute the channel,
    # which breaks the alert path in the only way that matters while every test
    # still passes. Live delivery is a deliberate human check
    # (`python -m notify.telegram --test`), never an automated one.
    env["MEDIA_LIVE_PAGING"] = "0"
    # Ensure a stale pause seam from a previous test can never leak in.
    env.pop("PIPELINE_TEST_PAUSE_AT_STAGE", None)
    env.pop("PIPELINE_TEST_PAUSE_MARKER", None)
    return env
