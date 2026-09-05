"""
The test suite's own cross-process lock, and how it FAILS.

Why this file exists
---------------------
This is the one piece of infrastructure in the repo whose failure mode misleads
the person reading it. Both the Phase 3 and the Phase 4 verifier hit it
independently, on the same day, while running the suite concurrently against the
one shared Supabase project.

`tests/conftest.py` takes a session-level advisory lock so concurrent runs QUEUE
instead of truncating each other's rows mid-test. That part was right. What was
wrong was that the wait was UNBOUNDED while the server's `statement_timeout` was
not: `SELECT pg_advisory_lock(...)` blocks inside a single statement, the server
cancelled it, and `psycopg.errors.QueryCanceled` escaped a session-scoped autouse
fixture -- so pytest attached the same traceback to every test that requested it.
One verifier's run reported **614 `QueryCanceled` errors**, all in fixture setup.
Anyone reading that output concludes the phase is catastrophically broken. It was
two runs politely queueing.

So the property under test here is not "the lock works" -- it is "a queued run
says ONE true thing about why it stopped". A test-infrastructure failure that
impersonates a product failure costs more than the failure it was preventing,
because it makes every red run unbelievable until somebody re-runs it serially.

The suggested one-line fix was `SET LOCAL statement_timeout = 0`, and it would
NOT have worked: `SET LOCAL` is transaction-scoped and the lock connection is
`autocommit`, so the setting would have been discarded before the very statement
it was meant to protect. `test_the_lock_connections_timeout_is_lifted_for_the_
whole_session` is written to fail if anyone reintroduces that form.

These tests use their OWN advisory key. The suite process running them is
already holding `TEST_SUITE_LOCK_KEY`, so testing against that key would
deadlock against itself.
"""

from __future__ import annotations

import psycopg
import pytest

from tests.conftest import SuiteLockUnavailable, acquire_suite_lock

#: A key this suite never takes for real. Adjacent to `TEST_SUITE_LOCK_KEY`
#: (`...0002`) and `MIGRATION_LOCK_KEY`, deliberately distinct from both: a test
#: that borrowed the real key would block on the run that is executing it.
FIXTURE_LOCK_KEY = 0x6D6564_696100FF


def _raw_conn():
    from db.client import _fetch_db_url

    conn = psycopg.connect(_fetch_db_url(), connect_timeout=30)
    conn.autocommit = True
    return conn


@pytest.fixture()
def holder(_migrated_database):
    """A second session that already owns `FIXTURE_LOCK_KEY`."""
    conn = _raw_conn()
    got = conn.execute(
        "SELECT pg_try_advisory_lock(%s)", (FIXTURE_LOCK_KEY,)
    ).fetchone()[0]
    assert got, "the fixture key was already held -- a previous run leaked it"
    try:
        yield conn
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (FIXTURE_LOCK_KEY,))
        conn.close()


@pytest.fixture()
def waiter(_migrated_database):
    conn = _raw_conn()
    try:
        yield conn
    finally:
        # One test closes this connection deliberately, to prove a transport
        # failure produces the same single refusal. Teardown must survive that
        # rather than turning the assertion into an error.
        if not conn.closed:
            conn.execute("SELECT pg_advisory_unlock_all()")
            conn.close()


def test_the_lock_is_genuinely_exclusive(holder, waiter):
    """
    Non-vacuity for everything below: the contended tests must really be
    contended. If the key were free, a "queued run refuses" test would be
    asserting nothing.
    """
    assert (
        waiter.execute(
            "SELECT pg_try_advisory_lock(%s)", (FIXTURE_LOCK_KEY,)
        ).fetchone()[0]
        is False
    )


def test_an_uncontended_lock_is_taken_immediately(waiter):
    acquire_suite_lock(waiter, FIXTURE_LOCK_KEY, timeout_s=1.0, poll_s=0.05)
    other = _raw_conn()
    try:
        assert (
            other.execute(
                "SELECT pg_try_advisory_lock(%s)", (FIXTURE_LOCK_KEY,)
            ).fetchone()[0]
            is False
        ), "acquire_suite_lock returned without holding anything"
    finally:
        other.close()


def test_a_queued_run_is_refused_once_and_legibly_not_cancelled_mid_statement(
    holder, waiter
):
    """
    The regression this file exists for.

    The waiter's `statement_timeout` is set to a fifth of a second, which is
    more aggressive than anything Supabase imposes -- so under the OLD blocking
    `pg_advisory_lock` this would raise `psycopg.errors.QueryCanceled`, which is
    exactly what produced 614 tracebacks out of one queued run.

    Two assertions carry the fix:

      * the type is `SuiteLockUnavailable`, so the fixture can turn it into a
        single `pytest.exit` instead of a per-test setup error, and
      * `__cause__ is None`, which is how "we waited and gave up" is told apart
        from "the server killed our statement". A polling implementation reaches
        its own deadline; a blocking one gets cancelled. Only the first has no
        cause.
    """
    waiter.execute("SET statement_timeout = '200ms'")

    with pytest.raises(SuiteLockUnavailable) as caught:
        acquire_suite_lock(waiter, FIXTURE_LOCK_KEY, timeout_s=0.4, poll_s=0.05)

    assert caught.value.__cause__ is None, (
        "the wait was cancelled by the server rather than bounded by us -- "
        f"the QueryCanceled trap is back: {caught.value.__cause__!r}"
    )
    assert not isinstance(caught.value.__cause__, psycopg.errors.QueryCanceled)

    message = str(caught.value)
    # The message has one job: stop the reader concluding the product is broken.
    assert "NOT a defect in the code under test" in message
    assert hex(FIXTURE_LOCK_KEY) in message
    assert "GSD_TEST_NO_DB_LOCK" in message
    assert "pg_locks" in message, "no way to find the holder is half a message"


def test_the_lock_connections_timeout_is_lifted_for_the_whole_session(waiter):
    """
    `SET`, not `SET LOCAL`. This is the assertion that catches the fix that
    looks right and does nothing.

    The lock connection is `autocommit`, so every statement is its own
    transaction and a `SET LOCAL` would be discarded the instant it committed.
    `SHOW statement_timeout` below runs as a SEPARATE statement, after the
    acquisition -- so a transaction-scoped setting cannot survive to be read
    here, and this test is red for it.

    Scoped to this connection only, and that is safe rather than lax: it holds
    the lock and runs no test queries, so lifting its timeout cannot mask a
    slow query anywhere that matters.
    """
    waiter.execute("SET statement_timeout = '250ms'")
    acquire_suite_lock(waiter, FIXTURE_LOCK_KEY, timeout_s=1.0, poll_s=0.05)
    assert waiter.execute("SHOW statement_timeout").fetchone()[0] == "0"


def test_a_database_error_while_queueing_is_also_one_legible_refusal(waiter):
    """
    Not only the timeout path. A dropped connection, a pooler reset, anything
    psycopg raises while waiting becomes the SAME single message -- because the
    defect was never specifically about `QueryCanceled`, it was about raw
    database exceptions escaping a session-scoped autouse fixture.

    Proven by closing the connection out from under the wait.
    """
    waiter.close()

    with pytest.raises(SuiteLockUnavailable) as caught:
        acquire_suite_lock(waiter, FIXTURE_LOCK_KEY, timeout_s=5.0, poll_s=0.05)

    assert caught.value.__cause__ is not None, (
        "a real database failure must keep its cause -- only the deadline path "
        "is causeless"
    )
    assert "NOT a failure of the code under test" in str(caught.value)


def test_the_conftest_fixture_turns_the_refusal_into_one_pytest_exit():
    """
    The last link, checked in the source rather than by killing this run.

    Raising `SuiteLockUnavailable` is only half the fix: if the session-scoped
    autouse fixture let it propagate, pytest would still attach it to every test
    that requested the fixture -- which is the 614-errors shape, with a nicer
    exception class. `pytest.exit` stops the session outright and prints once.

    Asserted structurally because the alternative is a test that terminates the
    suite it is running in.
    """
    import ast
    import inspect

    from tests import conftest

    source = inspect.getsource(conftest)
    tree = ast.parse(source)

    handlers = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ExceptHandler)
        and isinstance(node.type, ast.Name)
        and node.type.id == "SuiteLockUnavailable"
    ]
    assert handlers, "conftest no longer handles SuiteLockUnavailable at all"
    assert any(
        isinstance(call.func, ast.Attribute)
        and call.func.attr == "exit"
        and isinstance(call.func.value, ast.Name)
        and call.func.value.id == "pytest"
        for handler in handlers
        for call in ast.walk(handler)
        if isinstance(call, ast.Call)
    ), (
        "the refusal is raised but not converted to a single pytest.exit -- "
        "it would surface as one setup error per test again"
    )
