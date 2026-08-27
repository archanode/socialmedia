"""
Regression: a connection the SERVER closed must never reach a caller.

The production failure this exists to prevent
---------------------------------------------
Between 2026-08-25 and 2026-08-27 the running service logged 43 job failures in
three bursts, each after a long idle gap. Every one of them was the same:

    psycopg.OperationalError: consuming input failed: server closed the
    connection unexpectedly

and every one was followed -- AFTERWARDS -- by:

    WARNING psycopg.pool discarding closed connection: <Connection [BAD]>

The pool did notice. It noticed too late. A reaper sweep, a health check and a
tracer trigger died per burst on nothing but a stale socket, in a system whose
entire point is running unattended without crying wolf.

Why the server-side kill matters
--------------------------------
`conn.close()` does NOT reproduce this. A client-closed connection reports
`conn.closed` truthfully, and psycopg_pool has always discarded those on return.
The bug needs a connection the client still believes is alive: the server (or a
laptop sleep, or the Supabase pooler's idle timeout) hangs up, and the socket
does not report it until something writes to it. `pg_terminate_backend` produces
exactly that state, which is why the kill is issued from a different connection.

Both tests build their pool through `db.client.new_pool`, so they run against the
real production kwargs. A fixture that hand-copied those values could drift away
from what the service runs with and still pass.
"""

from __future__ import annotations

import pytest

import psycopg
from db.client import (
    POOL_MAX_IDLE_SECONDS,
    POOL_MAX_LIFETIME_SECONDS,
    get_conn,
    new_pool,
)
from psycopg_pool import ConnectionPool


def _kill_from_elsewhere(pid: int) -> None:
    """Terminate a backend from a connection that is not the victim."""
    with get_conn() as killer:
        killer.execute("SELECT pg_terminate_backend(%s)", (pid,))


def _seed_a_doomed_connection(pool: ConnectionPool) -> int:
    """
    Put one connection in `pool`, kill it server-side, leave the corpse pooled.

    The pool is size 1 so there is no healthy connection for it to hand out
    instead -- with more than one, which connection a caller gets would decide
    whether the test passes, and the test would be measuring deque order.
    """
    with pool.connection() as conn:
        pid = conn.execute("SELECT pg_backend_pid()").fetchone()[0]
    # Killed only after the connection is back in the pool: a caller must be
    # able to find a corpse waiting for it, which is the production ordering.
    _kill_from_elsewhere(pid)
    return pid


@pytest.mark.slow
def test_a_server_killed_connection_never_reaches_the_caller(_migrated_database):
    """With the production `check`, the caller gets a working connection."""
    pool = new_pool(min_size=1, max_size=1)
    try:
        dead_pid = _seed_a_doomed_connection(pool)

        with pool.connection() as conn:
            assert conn.execute("SELECT 1").fetchone()[0] == 1
            # Not merely "a query worked" -- the pool must have replaced the
            # corpse rather than resurrected it.
            live_pid = conn.execute("SELECT pg_backend_pid()").fetchone()[0]
            assert live_pid != dead_pid
    finally:
        pool.close()


@pytest.mark.slow
def test_without_check_the_dead_connection_reaches_the_caller(_migrated_database):
    """
    Negative control: the same setup, `check` removed, and the caller dies.

    This is what makes the test above worth having. A regression test that has
    never failed is a guess -- this one shows the failure it prevents, on the
    same fixture, in the same file, so removing `check` from `new_pool` can
    never look like a harmless cleanup.
    """
    pool = new_pool(min_size=1, max_size=1, check=None)
    try:
        _seed_a_doomed_connection(pool)

        with pytest.raises(psycopg.OperationalError):
            with pool.connection() as conn:
                conn.execute("SELECT 1").fetchone()
    finally:
        pool.close()


def test_pool_policy_recycles_idle_connections_before_the_pooler_does():
    """
    A tripwire on the two numbers, so they cannot be widened without a decision.

    `check` catches a stale connection at acquisition; these bound how long one
    is allowed to sit there going stale in the first place. Both must stay well
    under the idle gaps that produced the production bursts -- hours, not
    minutes -- or the belt is decorative and only the braces are working.
    """
    assert POOL_MAX_IDLE_SECONDS <= 600.0
    assert POOL_MAX_LIFETIME_SECONDS <= 3600.0


def test_get_pool_uses_the_checked_policy():
    """
    The live pool -- the one the service runs on -- carries the check.

    Introspects the constructed object rather than re-reading the source, so
    deleting the kwarg fails here even if the constant survives.
    """
    import db.client as client

    pool = client.get_pool()
    assert pool._check is ConnectionPool.check_connection
    assert pool.max_idle == POOL_MAX_IDLE_SECONDS
    assert pool.max_lifetime == POOL_MAX_LIFETIME_SECONDS
