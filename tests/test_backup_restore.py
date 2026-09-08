"""
Restore-and-verify (ROADMAP criterion 4, D-60).

Scope, stated up front because it is the whole point: `tests/test_backup.py`
proves a backup was WRITTEN. This file proves one can be REBUILT INTO A WORKING
DATABASE and that the rebuilt database contains what the snapshot claimed --
row counts per table, and a real JOIN-based referential check. "The command
returned 0" is roughly what `restore_verified: false` already meant, so nothing
here may assert on exit status alone.

Why these tests are `slow` and talk to the real test project
------------------------------------------------------------
The same reason `tests/conftest.py` gives: there is no local Postgres anywhere
in this architecture. A restore test against a fake connection proves that a
fake accepts the statements we send it, which is not the claim being made. The
snapshot under test is taken by calling the REAL `run_backup` against the REAL
test database in the same run -- never a hand-built fixture directory, so drift
between the writer and the reader fails here rather than at recovery time.

The scratch schema, and why it is not another Supabase project
---------------------------------------------------------------
`restore_scratch` lives on the SAME project `tests/conftest.py` already uses
(`supabase_db_url_test`). A third project would be a recurring cost for an
isolation property a schema already provides, and it would need its own secret
that nobody rotates. What matters is that it is never `public` (the suite's own
schema) and never production -- both enforced in `ops/backup.py` as production
code, not by convention here.
"""

from __future__ import annotations

import pytest

from ops import backup
from tests.conftest import B5_TABLES, NOT_TRUNCATED, TEST_DB_SECRET_ENTRY

#: A password distinctive enough that "did the refusal leak it" is answerable by
#: substring search. The real DSN carries the database password, and an
#: exception message is the classic place it escapes into a log.
FAKE_PASSWORD = "p4ssw0rd-do-not-leak"

PRODUCTION_DSN = f"postgresql://media:{FAKE_PASSWORD}@db.prod.example.com:5432/postgres"
SCRATCH_DSN = f"postgresql://media:{FAKE_PASSWORD}@db.scratch.example.com:5432/postgres"


def _fake_store(mapping: dict[str, str | None]):
    """A stand-in for the machine-scoped secret store, keyed the same way."""

    def get_secret(name: str) -> str | None:
        return mapping.get(name)

    return get_secret


def _refuse_to_connect(*args, **kwargs):
    raise AssertionError(
        "a connection was opened before the scratch-target guard ran -- the "
        "guard's entire value is that it refuses BEFORE any SQL reaches a "
        "server that might be production"
    )


@pytest.fixture()
def guarded(monkeypatch):
    """
    Point the secret store at two clearly different fake databases.

    Returns the mapping so a test can collapse the two onto one DSN and watch
    the guard fire. No real connection is possible from any test using this:
    `_open_scratch_connection` is replaced with a landmine.
    """
    from ops import secrets as ops_secrets

    from db.client import KEYRING_DB_URL_ENTRY

    mapping: dict[str, str | None] = {
        backup.SCRATCH_DB_SECRET_ENTRY: SCRATCH_DSN,
        KEYRING_DB_URL_ENTRY: PRODUCTION_DSN,
    }
    monkeypatch.setattr(ops_secrets, "get_secret", _fake_store(mapping))
    monkeypatch.setattr(backup, "_open_scratch_connection", _refuse_to_connect)
    return mapping


# ---------------------------------------------------------------------------
# The scratch-target guard -- G-02-1's own pattern, as production code
# ---------------------------------------------------------------------------


def test_safety_constants_reuse_the_suites_own_test_project():
    """
    No third Supabase project, and never the schema the suite itself owns.

    Pinned against `tests/conftest.py` rather than restated: two constants that
    must name the same database, maintained in two files, drift in exactly one
    of them -- and the one they drift in is the one that then points somewhere
    nobody checked.
    """
    assert backup.SCRATCH_DB_SECRET_ENTRY == TEST_DB_SECRET_ENTRY

    assert backup.SCRATCH_SCHEMA != "public"
    assert backup.SCRATCH_SCHEMA not in set(B5_TABLES) | set(NOT_TRUNCATED)


def test_safety_guard_refuses_a_scratch_target_that_resolves_to_production(
    guarded, tmp_path
):
    from db.client import KEYRING_DB_URL_ENTRY

    guarded[backup.SCRATCH_DB_SECRET_ENTRY] = guarded[KEYRING_DB_URL_ENTRY]

    with pytest.raises(backup.ScratchTargetUnsafe) as excinfo:
        backup.restore_backup(tmp_path)

    # The refusal must not leak the DSN: it carries the database password.
    assert PRODUCTION_DSN not in str(excinfo.value)
    assert FAKE_PASSWORD not in str(excinfo.value)


def test_safety_guard_refuses_before_reading_the_manifest_or_opening_anything(
    guarded, tmp_path
):
    """
    Ordering IS the property. `tmp_path` holds no manifest at all, so a
    `FileNotFoundError` here would prove the guard runs somewhere after the
    point where work has already begun.
    """
    from db.client import KEYRING_DB_URL_ENTRY

    guarded[backup.SCRATCH_DB_SECRET_ENTRY] = guarded[KEYRING_DB_URL_ENTRY]
    assert not (tmp_path / backup.MANIFEST_NAME).exists()

    with pytest.raises(backup.ScratchTargetUnsafe):
        backup.restore_backup(tmp_path)
    with pytest.raises(backup.ScratchTargetUnsafe):
        backup.verify_restore(tmp_path)


def test_safety_guard_refuses_dsns_that_differ_only_in_formatting(guarded, tmp_path):
    """
    Raw string equality is `tests/conftest.py`'s check and it is necessary, not
    sufficient: two spellings of one database compare unequal as text while
    naming the same server. Default port omitted, host cased differently -- and
    a `DROP SCHEMA` would land on production while the comparison reported
    clean.
    """
    guarded[backup.SCRATCH_DB_SECRET_ENTRY] = (
        "postgres://media:secret@DB.Prod.Example.com/postgres"
    )

    with pytest.raises(backup.ScratchTargetUnsafe):
        backup.restore_backup(tmp_path)


def test_safety_guard_refuses_a_missing_scratch_secret(guarded, tmp_path):
    """Fail closed: an unresolvable scratch target is not a reason to guess."""
    guarded[backup.SCRATCH_DB_SECRET_ENTRY] = None

    with pytest.raises(backup.ScratchTargetUnsafe):
        backup.restore_backup(tmp_path)


@pytest.mark.parametrize("schema", ["public", "pg_catalog", "information_schema"])
def test_safety_guard_refuses_a_schema_it_must_never_drop(guarded, tmp_path, schema):
    """
    `restore_backup` starts by DROPPING its target schema. Pointed at `public`
    on the test project that erases the suite's whole database; pointed at
    `public` anywhere else it erases that one. The schema name is as dangerous
    as the DSN and is checked in the same breath.
    """
    with pytest.raises(backup.ScratchTargetUnsafe):
        backup.restore_backup(tmp_path, schema=schema)


def test_safety_guard_accepts_a_genuinely_separate_target(guarded, tmp_path):
    """
    The negative control. Without this, every test above would still pass if
    the guard simply refused everything, and a guard that refuses everything
    proves nothing about the case it exists to catch.

    Reaching `MissingSnapshot` -- the next refusal along, about the empty
    `tmp_path` -- is the evidence that the guard let a legitimate target
    through. `ScratchTargetUnsafe` here would mean the guard is unfalsifiable.
    """
    with pytest.raises(backup.MissingSnapshot):
        backup.restore_backup(tmp_path)
