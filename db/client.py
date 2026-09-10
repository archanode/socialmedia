"""
D-05 single chokepoint: the ONLY legal place in this codebase where a Postgres
connection is constructed.

Why a chokepoint at all
-----------------------
Supabase's service-role credential carries the BYPASSRLS attribute, so Row Level
Security policies are *never evaluated* for this connection -- not evaluated and
passed, not evaluated at all. The database therefore provides zero access-control
safety net for this project's own code. The invariants guard, the spend guard and
the outbox primitive can only be enforced in one place, and this module is that
place. Any stage that constructs its own psycopg connection silently skips every
one of those guards at the SQL level. A grep-based tripwire test enforcing this
lands in plan 01-05.

Why the SESSION POOLER, port 5432 -- load-bearing, not incidental
-----------------------------------------------------------------
Supabase offers three connection modes. Two of them break this system:

  * Direct connection (5432) is IPv6-only unless you pay for the IPv4 add-on,
    and THIS MACHINE HAS NO OUTBOUND IPv6 ROUTE (verified: `curl -6` to a known
    IPv6 host never establishes a connection). It fails as a silent timeout with
    no error that points at "you need IPv4", which is the worst possible way for
    it to fail.

  * Transaction pooler (6543) breaks two things this design depends on.
    (1) psycopg3 automatically promotes repeated queries to server-side prepared
    statements after a few uses; under transaction-mode pooling a statement
    prepared on one physical backend gets routed to a different backend on the
    next transaction, producing `prepared statement "..." does not exist`.
    (2) It does not support advisory locks or LISTEN/NOTIFY.

  * Session pooler (5432) is IPv4 on every tier, supports prepared statements,
    advisory locks and LISTEN/NOTIFY. It is the only mode that supports
    everything this phase touches.

The trap is that development on the session pooler passes every test, and the
code only starts failing intermittently if someone later "optimizes" the
connection string to the transaction pooler for more connection headroom. That
is why this is documented here, in the module, rather than in a wiki page
nobody reads at the moment they edit the URL.

Secrets
-------
The connection URI is fetched from the machine-scoped secret store at
pool-construction time (D-22). It is never written to a file, never printed,
never logged, and never interpolated into an exception message. Every query in
this codebase uses `%s` parameter binding -- never f-strings, never .format().
"""

from __future__ import annotations

import atexit
import contextlib
import json
import threading
from typing import Any, Iterator

from ops.secrets import get_secret, store_location
import psycopg
from psycopg_pool import ConnectionPool

KEYRING_SERVICE = "media-system"
KEYRING_DB_URL_ENTRY = "supabase_db_url"

#: Env var naming WHICH secret entry holds the DSN. The NAME, never the URL --
#: the connection string carries the database password, and putting it in the
#: environment would hand it to every child process and every crash dump.
#:
#: Exists because the suite and the live orchestrator shared one Supabase project
#: (G-02-1), and `tests/conftest.py` TRUNCATEs `publications` -- REQ-001's
#: anti-double-post ledger -- along with `assets`, `channels` and `accounts`.
#: Once a real post existed, a `pytest` run could erase the only record saying
#: "this was already published", and the next submit would have nothing to refuse.
#:
#: This is configuration, not a test-only branch: production sets nothing and
#: gets the default. Nothing in the flow asks "am I under test".
DB_SECRET_ENTRY_ENV = "MEDIA_DB_SECRET_ENTRY"


def db_secret_entry() -> str:
    """Which secret entry the DSN comes from. Default is production."""
    import os

    return (os.environ.get(DB_SECRET_ENTRY_ENV) or "").strip() or KEYRING_DB_URL_ENTRY

# Single-operator scale. The Supabase free-tier pooler allows 200 connections,
# so 5 is not close to any ceiling -- it is small because a small pool makes a
# connection leak show up immediately as pool exhaustion instead of quietly
# consuming headroom for months.
POOL_MIN_SIZE = 1
POOL_MAX_SIZE = 5

# A bug that leaves a transaction open over a networked pooler holds row locks
# indefinitely. This makes that fail fast and loudly instead.
IDLE_IN_TRANSACTION_TIMEOUT_MS = 30_000

# Connection staleness -- observed in production, not theoretical.
#
# Between 2026-08-25 and 2026-08-27 the running service logged 43 job failures in
# three bursts, each after a long idle gap, all of them:
#
#     psycopg.OperationalError: consuming input failed: server closed the
#     connection unexpectedly
#
# followed -- AFTERWARDS, never before -- by:
#
#     WARNING psycopg.pool discarding closed connection: <Connection [BAD]>
#
# The ordering is the whole bug. Supabase's Session Pooler (and any laptop sleep
# or network drop) closes idle server-side connections, but a pooled connection
# does not learn it is dead until something tries to use it. Without a check the
# pool hands the corpse to the caller, the caller's query raises, and only then
# does the pool notice and discard it. One reaper sweep, one health check and one
# tracer trigger died per burst -- an unattended system reporting failures that
# were nothing but a stale socket.
#
# `check` fixes the ordering: psycopg_pool validates before handing out, and
# `_getconn_with_check_loop` transparently discards and retries within `timeout`,
# so the caller never sees the dead connection at all. Cost is one empty-query
# round trip per acquisition (`check_connection` issues `conn.execute("")` on an
# autocommit connection, the cheapest round trip the protocol has). At this
# workload -- jobs every 2 minutes, not thousands of acquisitions per second --
# that is not a budget worth defending against unattended false alarms.
#
# MAX_IDLE and MAX_LIFETIME are the belt to check's braces: recycle connections
# on our schedule while they are idle in the pool, rather than discovering the
# pooler recycled them at the moment a stage needed one. Both are below the
# observed idle gaps that produced the failures above.
POOL_MAX_IDLE_SECONDS = 300.0
POOL_MAX_LIFETIME_SECONDS = 1800.0

_pool: ConnectionPool | None = None
_pool_lock = threading.Lock()


class SecretMissing(Exception):
    """The Supabase connection URI is not in the machine-scoped secret store."""


def _fetch_db_url() -> str:
    """
    Read the Session Pooler URI from the machine-scoped secret store.

    Never returns it to anywhere but the pool constructor, and never includes
    the value in an exception -- the value contains the database password.
    """
    entry = db_secret_entry()
    url = get_secret(entry)
    if not url:
        raise SecretMissing(
            f"No {entry!r} found in the machine-scoped secret store "
            f"under service {KEYRING_SERVICE!r} ({store_location()}).\n"
            f"Store it with:  .venv\\Scripts\\python.exe ops/store_secret.py "
            f"{entry}\n"
            f"Use the Supabase SESSION POOLER URI (port 5432) -- not the Direct "
            f"Connection (IPv6-only, unreachable here) and not the Transaction "
            f"Pooler (port 6543, breaks prepared statements and advisory locks)."
        )
    return url


class IsolatedTargetUnsafe(Exception):
    """A secret entry that must name a SEPARATE database resolves to production."""


def _dsn_identity(dsn: str) -> tuple | None:
    """
    The (host, port, database, user) a DSN actually names, or None if unparsable.

    Raw string equality is necessary and not sufficient. Two spellings of one
    database compare unequal as text -- the default port omitted, the host cased
    differently, the scheme written as `postgres` rather than `postgresql` --
    while naming the same server. A caller about to TRUNCATE or DROP would then
    do it to the database the comparison had just reported clean.
    """
    import urllib.parse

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


def assert_entry_is_not_production(entry: str) -> None:
    """
    Refuse, WITHOUT connecting, if `entry` resolves to the production database.

    `tests/conftest.py`'s fail-closed G-02-1 guard, promoted out of the test
    tree. That incident is this project's own: the suite and the live
    orchestrator shared one Supabase project, and the cleanup fixtures TRUNCATE
    REQ-001's anti-double-post ledger. Anything that rebuilds a database from a
    file is strictly worse, because it DROPs before it writes.

    The comparison is on RESOLVED connection strings, never on entry names: two
    entries can hold the same string, and it is the string that decides which
    database gets destroyed. Separated from `connect_isolated` so a caller can
    refuse before it has done anything at all -- refusing after work has begun
    is a much weaker property.

    Never puts a DSN in its message: the value carries the database password.
    """
    from ops import secrets as _ops_secrets

    target = _ops_secrets.get_secret(entry)
    if not target:
        raise IsolatedTargetUnsafe(
            f"REFUSING: no {entry!r} in the machine-scoped secret store "
            f"(service {KEYRING_SERVICE!r}, {store_location()}).\n"
            f"An unresolvable target is not a reason to fall back to the default "
            f"entry -- the default entry is production. Store the separate "
            f"project's SESSION POOLER URI (port 5432) with:\n"
            f"    .venv\\Scripts\\python.exe ops/store_secret.py {entry}"
        )

    production = _ops_secrets.get_secret(KEYRING_DB_URL_ENTRY)
    if not production:
        # Nothing to compare against means there is no production connection
        # string on this machine to collide with, so proceeding is safe -- but
        # say so, because a silently skipped check reads exactly like a passed
        # one and this check is the whole safety argument.
        import logging as _logging

        _logging.getLogger(__name__).warning(
            "no %r in the secret store, so %r could not be compared against "
            "production; proceeding because there is no production connection "
            "string here to collide with",
            KEYRING_DB_URL_ENTRY,
            entry,
        )
        return

    same_text = target == production
    target_identity = _dsn_identity(target)
    same_server = (
        target_identity is not None and target_identity == _dsn_identity(production)
    )
    if same_text or same_server:
        raise IsolatedTargetUnsafe(
            f"REFUSING: {entry!r} resolves to the SAME database as "
            f"{KEYRING_DB_URL_ENTRY!r} "
            f"({'identical connection string' if same_text else 'same host, port, database and user'}).\n"
            f"This entry exists to name a database that is NOT production, "
            f"because its callers truncate, drop and rebuild. Against production "
            f"that destroys live data and REQ-001's record of what has already "
            f"been published, after which a resubmit has nothing telling it to "
            f"refuse.\n"
            f"Point {entry!r} at a separate Supabase project."
        )


def connect_isolated(entry: str, *, connect_timeout: int = 15) -> psycopg.Connection:
    """
    A standalone connection to a NON-PRODUCTION database named by `entry`.

    Here rather than at the call site because of what this module's own
    docstring says: this is the only legal place a connection is constructed,
    and the reason is that Supabase's service-role credential carries BYPASSRLS,
    so the database enforces nothing for this system's own code. A guard that
    decides WHICH database gets dropped has to live where connections are made,
    or it is one refactor away from being skipped.

    Deliberately NOT pooled and NOT `get_conn()`. That pool is built once per
    process from whatever `MEDIA_DB_SECRET_ENTRY` resolved to at first use and
    is pinned for the process's whole life, so borrowing from it would hand the
    caller a connection to the database it is specifically trying to stay away
    from. The caller owns this one and closes it.
    """
    from ops import secrets as _ops_secrets

    assert_entry_is_not_production(entry)
    return psycopg.connect(
        _ops_secrets.get_secret(entry),
        connect_timeout=connect_timeout,
        autocommit=True,
    )


def _configure(conn: psycopg.Connection) -> None:
    """Per-connection setup applied by the pool to every new connection."""
    # set_config(), not `SET ... = %s`. Postgres's SET statement takes a literal
    # and cannot be parameterized -- `SET foo = $1` is a syntax error. set_config
    # is the function form that does accept a bind parameter, which keeps this
    # module's "parameterized queries only, never string interpolation into SQL"
    # rule intact instead of carving out an exception for it.
    conn.execute(
        "SELECT set_config('idle_in_transaction_session_timeout', %s, false)",
        (str(IDLE_IN_TRANSACTION_TIMEOUT_MS),),
    )
    # Autocommit itself is NOT set here. psycopg refuses to change autocommit on
    # a connection that is already in a transaction ("can't change 'autocommit'
    # now: connection in transaction status INTRANS"), and the set_config call
    # above has already opened one. It is set at connect time instead -- see the
    # kwargs in new_pool().


def new_pool(
    *,
    min_size: int = POOL_MIN_SIZE,
    max_size: int = POOL_MAX_SIZE,
    check: Any = ConnectionPool.check_connection,
) -> ConnectionPool:
    """
    Construct a pool with this system's connection policy.

    Extracted from `get_pool()` so that a test can exercise the REAL production
    configuration at a size it can reason about, instead of hand-copying these
    kwargs into a test fixture where they would silently drift from the values
    the service actually runs with.

    `check` is a parameter for exactly one reason: the staleness regression test
    needs a negative control. A test proving `check` saves a caller from a dead
    connection proves nothing unless the same test can show the caller dies
    without it. Production never passes this -- the default is the policy.
    """
    pool = ConnectionPool(
        conninfo=_fetch_db_url(),
        min_size=min_size,
        max_size=max_size,
        configure=_configure,
        # Validate before handing out, not after the caller crashes.
        # See POOL_MAX_IDLE_SECONDS above for what this cost buys.
        check=check,
        max_idle=POOL_MAX_IDLE_SECONDS,
        max_lifetime=POOL_MAX_LIFETIME_SECONDS,
        open=True,
        # Fail fast on a dead network rather than blocking a stage for minutes
        # with no explanation.
        timeout=30.0,
        # autocommit at connect time, not in configure(): a connection idling
        # inside an implicit open transaction holds locks over a networked
        # pooler for no reason. Explicit `with conn.transaction():` blocks are
        # how this codebase delimits atomicity.
        kwargs={"connect_timeout": 15, "autocommit": True},
    )
    pool.wait(timeout=30.0)
    return pool


def get_pool() -> ConnectionPool:
    """
    Lazily construct and return the process-wide connection pool.

    Lazy because importing this module must not require the network or a stored
    secret -- tests that only import it should not fail on a machine without
    credentials.
    """
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                _pool = new_pool()
    return _pool


@contextlib.contextmanager
def get_conn() -> Iterator[psycopg.Connection]:
    """
    Yield a pooled connection, returning it to the pool on exit.

    Connections are in autocommit; open an explicit `with conn.transaction():`
    block for anything that must be atomic. Never hold a transaction open across
    an external HTTP call -- that is what the outbox primitive exists to avoid.
    """
    with get_pool().connection() as conn:
        yield conn


def close_pool() -> None:
    """Close the pool. Called at orchestrator shutdown and by test teardown."""
    global _pool
    with _pool_lock:
        if _pool is not None:
            _pool.close()
            _pool = None


# Registered at import, not left to garbage collection. ConnectionPool.__del__
# joins its worker threads, and on Python 3.14 a thread join during interpreter
# finalization raises PythonFinalizationError -- noisy on every single process
# exit, and worse, it means the pool's connections were never closed cleanly.
# atexit runs early enough that the join still succeeds.
atexit.register(close_pool)


def log_event(conn: psycopg.Connection, category: str, **detail: Any) -> None:
    """
    Append a row to the forensic event log.

    The spike's pattern, promoted to the real tree: every meaningful transition
    writes a categorized, structured row, so "what actually happened at 3am" is
    answerable by query rather than by log-file archaeology. This is also the
    Repudiation mitigation in the threat model -- an automated action that left
    no trace is an action nobody can be held to.

    Detail values are JSON-serialized with a str() fallback so that a stray
    Decimal or datetime in a caller's kwargs logs a useful value instead of
    raising and destroying the very forensic trail it was trying to write.
    """
    conn.execute(
        "INSERT INTO events (category, detail) VALUES (%s, %s)",
        (category, json.dumps(detail, default=str)),
    )
