"""
The daily backup job.

Scope, stated up front because the omission is deliberate: this proves a backup
was WRITTEN and that what it contains matches what was in the database. It does
NOT prove the backup can be restored. Restore-and-verify is Phase 7 (CONTEXT
"Deferred Ideas", ROADMAP), and an untested restore path is a well-known way to
discover at recovery time that years of backups were unusable -- so nothing in
this file, and nothing in ops/backup.py, may be read as a claim that these
backups have been verified. They have been written.

Row counts are read back out of the CSV with the `csv` module rather than by
counting newlines. `events.detail` is JSONB and `pipeline_stages.error` is free
text; either can contain an embedded newline, which CSV quotes rather than
escapes. A line count would silently over-report on exactly the rows most worth
having.
"""

from __future__ import annotations

import csv
import pathlib
import re

import pytest

from ops import backup
from tests.conftest import B5_TABLES, REPO_ROOT


def csv_rows(path: pathlib.Path) -> list[list[str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.reader(handle))


def live_count(conn, table: str) -> int:
    from psycopg import sql

    return conn.execute(
        sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))
    ).fetchone()[0]


# ---------------------------------------------------------------------------
# The table list is discovered, not written down
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_the_table_list_is_read_from_information_schema(db_conn):
    tables = backup.list_tables(db_conn)

    # Every §B5 table plus the ops tables, discovered without being enumerated.
    missing = sorted(set(B5_TABLES) - set(tables))
    assert not missing, f"backup would silently skip: {missing}"

    # And the migration bookkeeping table, so a restored snapshot knows which
    # migrations it was taken at.
    assert "schema_migrations" in tables


def test_no_table_name_is_hardcoded_in_the_backup_module():
    """
    The tripwire behind the test above.

    A hardcoded list passes `test_the_table_list_is_read_from_information_schema`
    on the day it is written and silently stops covering every table added
    after it -- which is the failure mode that matters, because a table nobody
    remembered to add to the list is exactly the table nobody remembers to
    check the backup for.
    """
    source = (REPO_ROOT / "ops" / "backup.py").read_text(encoding="utf-8")
    named = [table for table in B5_TABLES if f'"{table}"' in source or f"'{table}'" in source]
    assert named == [], f"table names hardcoded in ops/backup.py: {named}"


# ---------------------------------------------------------------------------
# The export itself
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_run_backup_exports_every_table_and_the_counts_match_the_database(
    clean_ops_tables, tmp_path
):
    conn = clean_ops_tables
    from db.client import log_event
    from orchestrator.state_machine import create_run

    for index in range(3):
        log_event(conn, "backup.test_marker", index=index)

    # A REAL embedded newline in a TEXT column, which is what a Python traceback
    # in `pipeline_stages.error` actually looks like. (A newline inside JSONB
    # does NOT reproduce this -- Postgres renders it back as the two characters
    # \n, so it never reaches the CSV as a line break. This column does.)
    # CSV quotes it rather than escaping it, so a newline-counting implementation
    # would report this one row as three.
    run_id = create_run(conn, None, "tracer", ["collect"])
    conn.execute(
        "UPDATE pipeline_stages SET error = %s WHERE run_id = %s",
        ("Traceback (most recent call last):\n  File \"x.py\", line 1\nBoom", run_id),
    )

    # Captured BEFORE the run. `run_backup` writes its own `backup.completed`
    # event once the snapshot is finished, so the live count of the event table
    # is one higher afterwards -- correctly: a backup cannot contain the record
    # of its own completion, and a version that could would be recording a
    # completion it had not reached yet.
    before = {table: live_count(conn, table) for table in backup.list_tables(conn)}

    result = backup.run_backup(conn, root=tmp_path)

    directory = pathlib.Path(result["directory"])
    assert directory.parent == tmp_path
    assert re.fullmatch(r"\d{8}T\d{6}Z", directory.name), directory.name

    for table, expected in before.items():
        exported = directory / f"{table}.csv"
        assert exported.exists(), f"{table} was not exported"
        assert result["rows"][table] == expected, table

    assert live_count(conn, "events") == before["events"] + 1

    # Content, not just counts: the rows in the file are the rows from the table.
    event_rows = csv_rows(directory / "events.csv")
    assert sum(1 for row in event_rows[1:] if "backup.test_marker" in row) == 3

    # The embedded newline survived as ONE row, not three.
    assert result["rows"]["pipeline_stages"] == 1
    stage_rows = csv_rows(directory / "pipeline_stages.csv")
    assert len(stage_rows) == 2, "header plus exactly one data row"
    assert "\n" in "".join(stage_rows[1]), "the newline did not survive the export"

    raw_lines = (directory / "pipeline_stages.csv").read_text("utf-8").count("\n")
    assert raw_lines > 2, (
        "the premise of this test is that a newline COUNT would over-report; "
        "if the file has no embedded line breaks the assertion above is vacuous"
    )


@pytest.mark.slow
def test_an_empty_table_produces_a_header_only_file_not_an_error(
    clean_ops_tables, tmp_path
):
    conn = clean_ops_tables
    assert live_count(conn, "dead_letter") == 0

    result = backup.run_backup(conn, root=tmp_path)

    exported = pathlib.Path(result["directory"]) / "dead_letter.csv"
    rows = csv_rows(exported)
    assert len(rows) == 1, "an empty table exports its header and nothing else"
    assert "error_payload" in rows[0]
    assert result["rows"]["dead_letter"] == 0


@pytest.mark.slow
def test_a_schema_snapshot_is_written_alongside_the_data(clean_ops_tables, tmp_path):
    """
    Column types are not recoverable from a CSV. Without this, a restore in
    Phase 7 would have to guess at every column's type from its rendered text.
    """
    result = backup.run_backup(clean_ops_tables, root=tmp_path)
    snapshot = pathlib.Path(result["directory"]) / backup.SCHEMA_SNAPSHOT_NAME
    assert snapshot.exists()

    rows = csv_rows(snapshot)
    header = rows[0]
    assert {"table_name", "column_name", "data_type"} <= set(header)
    body = [dict(zip(header, row)) for row in rows[1:]]
    heartbeat = [
        row
        for row in body
        if row["table_name"] == "pipeline_stages" and row["column_name"] == "heartbeat_at"
    ]
    assert heartbeat and "timestamp with time zone" in heartbeat[0]["data_type"]


@pytest.mark.slow
def test_the_manifest_records_what_was_taken_and_when(clean_ops_tables, tmp_path):
    import json

    result = backup.run_backup(clean_ops_tables, root=tmp_path)
    manifest = json.loads(
        (pathlib.Path(result["directory"]) / backup.MANIFEST_NAME).read_text("utf-8")
    )
    assert manifest["rows"] == result["rows"]
    assert manifest["taken_at"].endswith("Z")
    assert manifest["restore_verified"] is False, (
        "a backup this phase writes has NEVER been restore-tested (Phase 7); "
        "the manifest must say so rather than let a future reader assume"
    )


@pytest.mark.slow
def test_a_backup_writes_an_event_so_a_missed_run_is_visible(
    clean_ops_tables, tmp_path
):
    conn = clean_ops_tables
    backup.run_backup(conn, root=tmp_path)
    categories = [
        r[0] for r in conn.execute("SELECT category FROM events").fetchall()
    ]
    assert categories.count("backup.completed") == 1


# ---------------------------------------------------------------------------
# Retention
# ---------------------------------------------------------------------------


def make_backup_dir(root: pathlib.Path, name: str) -> pathlib.Path:
    directory = root / name
    directory.mkdir(parents=True)
    (directory / "events.csv").write_text("id\n", encoding="utf-8")
    return directory


def test_retention_keeps_only_the_newest_n_directories(tmp_path):
    for day in range(1, 21):
        make_backup_dir(tmp_path, f"202608{day:02d}T030000Z")

    removed = backup.sweep_retention(tmp_path, keep=14)

    surviving = sorted(p.name for p in tmp_path.iterdir())
    assert len(surviving) == 14
    assert surviving[0] == "20260807T030000Z"
    assert surviving[-1] == "20260820T030000Z"
    assert len(removed) == 6


def test_retention_never_touches_a_directory_it_did_not_create(tmp_path):
    """
    The sweep deletes directories. It therefore matches the timestamp format
    STRICTLY, because "delete the oldest entries in this folder" applied to a
    folder somebody has also put something else in is a data-loss bug wearing a
    housekeeping costume.
    """
    for day in range(1, 4):
        make_backup_dir(tmp_path, f"202608{day:02d}T030000Z")
    stranger = tmp_path / "keep-me-notes"
    stranger.mkdir()
    (stranger / "important.txt").write_text("do not delete", encoding="utf-8")
    loose_file = tmp_path / "20260801T030000Z.zip"
    loose_file.write_text("archive", encoding="utf-8")

    backup.sweep_retention(tmp_path, keep=1)

    assert stranger.exists() and (stranger / "important.txt").exists()
    assert loose_file.exists()
    assert (tmp_path / "20260803T030000Z").exists()
    assert not (tmp_path / "20260801T030000Z").exists()


def test_retention_is_a_no_op_when_there_is_nothing_to_sweep(tmp_path):
    assert backup.sweep_retention(tmp_path, keep=14) == []


@pytest.mark.slow
def test_run_backup_applies_retention(clean_ops_tables, tmp_path):
    for day in range(1, 4):
        make_backup_dir(tmp_path, f"202601{day:02d}T030000Z")

    backup.run_backup(clean_ops_tables, root=tmp_path, keep=2)

    remaining = sorted(p.name for p in tmp_path.iterdir() if p.is_dir())
    assert len(remaining) == 2
    # The one just taken is newest, so it survives along with exactly one other.
    assert remaining[0] == "20260103T030000Z"


# ---------------------------------------------------------------------------
# The data is business data, and it stays out of git
# ---------------------------------------------------------------------------


def test_the_backups_directory_is_gitignored():
    """T-01-25. These CSVs are the whole database in plaintext on the desktop."""
    ignored = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "backups/" in ignored
    assert backup.BACKUP_ROOT.name == "backups"


def test_a_field_larger_than_the_csv_default_limit_is_counted_not_refused(tmp_path):
    """
    2026-11-24..30: every nightly backup died in the row count with "field
    larger than field limit (131072)" -- one JSONB value had grown past
    Python's 128 KiB csv default. A row that big must count as one row.
    """
    from ops import backup

    path = tmp_path / "big.csv"
    big = "x" * 300_000
    path.write_text(f'id,detail\n1,"{big}"\n2,small\n', encoding="utf-8")
    assert backup._count_csv_rows(path) == 2
