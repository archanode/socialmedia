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

import json
import pathlib

import pytest
from psycopg import sql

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


# ---------------------------------------------------------------------------
# Restoring the snapshot: FK ordering and sequence positions, both DERIVED
# ---------------------------------------------------------------------------


@pytest.fixture()
def scratch_cleanup():
    """
    Drop the scratch schema after the test, whatever happened.

    T-07-13: a scratch schema left populated with real content data widens that
    data's exposure surface past the one verification run it was created for.
    `verify_restore` does this in its own `finally`; a test that calls
    `restore_backup` directly has no such wrapper, so it gets one here.
    """
    yield
    backup.drop_scratch_schema()


def seed_referential_chain(conn) -> dict[str, int]:
    """
    A real FK chain: asset -> channel -> content item -> publication.

    Four tables deep on purpose. A snapshot of an empty database restores
    trivially and would let every assertion below pass while proving nothing
    about foreign keys -- which is the one thing CSV does not carry.
    """
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('restore-probe', 'Restore Probe', 'cards', 'active') RETURNING id"
    ).fetchone()[0]
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, 'instagram', '@restore_probe', 'active') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image', 'generated') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    publication_id = conn.execute(
        "INSERT INTO publications "
        "(content_item_id, channel_id, idempotency_key, status, ai_disclosed) "
        "VALUES (%s, %s, %s, 'published', true) RETURNING id",
        (item_id, channel_id, f"restore-probe-{item_id}"),
    ).fetchone()[0]
    return {
        "asset_id": asset_id,
        "channel_id": channel_id,
        "content_item_id": item_id,
        "publication_id": publication_id,
    }


def take_snapshot(conn, root: pathlib.Path) -> tuple[pathlib.Path, dict]:
    result = backup.run_backup(conn, root=root)
    directory = pathlib.Path(result["directory"])
    manifest = json.loads(
        (directory / backup.MANIFEST_NAME).read_text(encoding="utf-8")
    )
    return directory, manifest


def test_restore_backup_derives_table_order_from_the_migration_files_on_disk(tmp_path):
    """
    The order is READ, never written down.

    A hardcoded order is correct on the day it is written and silently stops
    covering every table added afterwards -- the same failure `ops/backup.py`'s
    discovered table list already refuses, applied to the other half of the
    problem.
    """
    (tmp_path / "900_probe.sql").write_text(
        "-- CREATE TABLE decoy_hiding_in_a_comment (id BIGINT);\n"
        "CREATE TABLE IF NOT EXISTS probe_parent (id BIGINT PRIMARY KEY);\n"
        "CREATE TABLE probe_child (\n"
        "    id BIGINT PRIMARY KEY,\n"
        "    parent_id BIGINT REFERENCES probe_parent(id)\n"
        ");\n",
        encoding="utf-8",
    )

    order = backup._migration_table_order(["900_probe.sql"], tmp_path)

    assert order == ["probe_parent", "probe_child"]
    assert "decoy_hiding_in_a_comment" not in order


def test_restore_backup_order_puts_every_real_parent_before_its_child():
    """
    Against the real migration files, not a fabricated one.

    Migration 002's own comment says its creation order is dependency-safe and
    that the three backwards-pointing FKs are attached in one marked section at
    the end. This asserts that claim still holds, so the restore can rely on it.
    """
    from db.migrate import MIGRATIONS_DIR

    order = backup._migration_table_order(
        ["001_ops_core.sql", "002_full_schema.sql"], MIGRATIONS_DIR
    )

    assert order.index("assets") < order.index("channels")
    assert order.index("channels") < order.index("accounts")
    assert order.index("content_items") < order.index("publications")
    assert order.index("publications") < order.index("metrics_timeseries")
    assert order.index("pipeline_runs") < order.index("pipeline_stages")


def test_restore_backup_refuses_a_migration_the_tree_no_longer_has(tmp_path):
    """
    A snapshot taken against a migration file that has since been deleted or
    renamed cannot be restored faithfully, and saying so is the only honest
    outcome. Silently skipping it restores a DIFFERENT database than the one
    backed up, while reporting success.
    """
    with pytest.raises(backup.RestoreSchemaDrift, match="099_gone.sql"):
        backup._migration_table_order(["099_gone.sql"], tmp_path)


@pytest.mark.slow
def test_restore_backup_rebuilds_every_table_with_its_foreign_keys_in_force(
    clean_b5_tables, tmp_path, scratch_cleanup
):
    conn = clean_b5_tables
    seeded = seed_referential_chain(conn)
    manifest_dir, manifest = take_snapshot(conn, tmp_path)

    restored = backup.restore_backup(manifest_dir)

    # Every table the manifest names, at exactly the count it recorded.
    assert restored == manifest["rows"]

    with backup.connect_scratch() as scratch:
        rebuilt = {
            row[0]
            for row in scratch.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = %s AND table_type = 'BASE TABLE'",
                (backup.SCRATCH_SCHEMA,),
            ).fetchall()
        }
        assert set(manifest["rows"]) <= rebuilt

        # The foreign keys are REAL in the scratch schema, not omitted to make
        # the load easy. Without this the whole "FK ordering had to be derived"
        # claim is vacuous: a schema with no FKs loads in any order at all.
        scratch_fks, live_fks = scratch.execute(
            "SELECT "
            "  count(*) FILTER (WHERE n.nspname = %s), "
            "  count(*) FILTER (WHERE n.nspname = %s) "
            "FROM pg_constraint c "
            "JOIN pg_class t ON t.oid = c.conrelid "
            "JOIN pg_namespace n ON n.oid = t.relnamespace "
            "WHERE c.contype = 'f'",
            (backup.SCRATCH_SCHEMA, backup.SOURCE_SCHEMA),
        ).fetchone()
        assert scratch_fks == live_fks
        assert scratch_fks > 0

        # And the seeded chain survived as a chain, checked by JOIN rather than
        # by two row counts that would agree by coincidence.
        joined = scratch.execute(
            sql.SQL(
                "SELECT c.handle, a.slug "
                "FROM {p}.publications pub "
                "JOIN {p}.channels c ON c.id = pub.channel_id "
                "JOIN {p}.assets a ON a.id = c.asset_id "
                "WHERE pub.id = {pid}"
            ).format(
                p=sql.Identifier(backup.SCRATCH_SCHEMA),
                pid=sql.Literal(seeded["publication_id"]),
            )
        ).fetchone()
        assert joined == ("@restore_probe", "restore-probe")


@pytest.mark.slow
def test_restore_backup_advances_identity_sequences_past_the_restored_max(
    clean_b5_tables, tmp_path, scratch_cleanup
):
    """
    CSV carries no sequence positions. Without deriving them, every `id`
    generator in the restored database points at 1 and the first insert after a
    recovery collides with a row that was restored from the backup.
    """
    conn = clean_b5_tables
    seeded = seed_referential_chain(conn)
    manifest_dir, _ = take_snapshot(conn, tmp_path)

    backup.restore_backup(manifest_dir)

    with backup.connect_scratch() as scratch:
        fresh_id = scratch.execute(
            sql.SQL(
                "INSERT INTO {}.assets (slug, name, status) "
                "VALUES ('post-restore', 'Post Restore', 'active') RETURNING id"
            ).format(sql.Identifier(backup.SCRATCH_SCHEMA))
        ).fetchone()[0]

    assert fresh_id > seeded["asset_id"], (
        "the identity sequence was left at its default, so a post-recovery "
        "insert collided with a restored row"
    )


@pytest.mark.slow
def test_restore_backup_refuses_a_manifest_naming_a_vanished_table(
    clean_ops_tables, tmp_path, scratch_cleanup
):
    """
    A table dropped or renamed between backup and restore must be NAMED, not
    skipped. A restore that quietly omits a table it could not find reports
    success for a database missing whatever that table held.
    """
    manifest_dir, manifest = take_snapshot(clean_ops_tables, tmp_path)

    manifest["rows"]["table_that_no_longer_exists"] = 7
    (manifest_dir / backup.MANIFEST_NAME).write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )

    with pytest.raises(backup.RestoreSchemaDrift, match="table_that_no_longer_exists"):
        backup.restore_backup(manifest_dir)
