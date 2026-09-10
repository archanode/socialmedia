"""
REQ-033's (D-65) third provenance class, proved where it can actually drift.

Same discipline `tests/test_sandbox_provenance.py` established for 018,
applied to migration 019's `frequency_overrides` table: the module constant
the writer will actually pass (`strategy.frequency.HUMAN_DIRECTED`), the text
migration 019 declares, and the definition Postgres is really enforcing are
compared THREE ways. `db.migrate.apply_pending` applies only UNAPPLIED files
and the suite's database persists between sessions, so once migration 019 has
run once, its file and the live constraint have no remaining connection to
each other -- the file could be edited to say anything, or reverted entirely,
and every assertion made against the database would still pass. Only the
three-way comparison catches that.

D-64's second schema-level floor -- "an override with no reason is refused" --
is proven here too, by violating it rather than by reading a catalogue.
"""

from __future__ import annotations

import pathlib
import re

import psycopg
import pytest

from db import migrate
from strategy.frequency import FREQUENCY_OVERRIDE_TABLE, HUMAN_DIRECTED

MIGRATION_019 = pathlib.Path(migrate.MIGRATIONS_DIR) / "019_frequency_override.sql"

TABLE = FREQUENCY_OVERRIDE_TABLE
CONSTRAINT_NAME = "frequency_overrides_provenance_vocabulary"


# ---------------------------------------------------------------------------
# Helpers -- the three tiers (copied from tests/test_sandbox_provenance.py)
# ---------------------------------------------------------------------------


def _live_constraint(conn, name: str) -> str | None:
    """The definition Postgres is really enforcing, looked up BY NAME."""
    row = conn.execute(
        "SELECT pg_get_constraintdef(c.oid) "
        "  FROM pg_constraint c "
        "  JOIN pg_class t ON t.oid = c.conrelid "
        "  JOIN pg_namespace n ON n.oid = t.relnamespace "
        " WHERE t.relname = %s AND n.nspname = current_schema() "
        "   AND c.contype = 'c' AND c.conname = %s",
        (TABLE, name),
    ).fetchone()
    return None if row is None else row[0]


def _declared_constraint(name: str, text: str | None = None) -> str | None:
    """
    What migration 019's own text says that constraint is.

    `text` is injectable so the negative controls below can run this EXACT
    parser against a mutated copy of the migration -- the proof lives in the
    suite permanently rather than being demonstrated once, off the record, by
    editing the real file and reverting.
    """
    found = re.search(
        rf"ADD CONSTRAINT\s+{name}\s+CHECK\s*\((.*?)\);",
        MIGRATION_019.read_text(encoding="utf-8") if text is None else text,
        re.S,
    )
    return None if found is None else found.group(1)


def _quoted(text: str) -> set[str]:
    return set(re.findall(r"'([^']*)'", text))


def _column(conn, column: str) -> dict[str, object] | None:
    row = conn.execute(
        "SELECT is_nullable, data_type, column_default "
        "  FROM information_schema.columns "
        " WHERE table_schema = current_schema() "
        "   AND table_name = %s AND column_name = %s",
        (TABLE, column),
    ).fetchone()
    if row is None:
        return None
    return {"is_nullable": row[0], "data_type": row[1], "default": row[2]}


@pytest.fixture()
def channel(clean_b5_tables):
    """An asset and the channel an override row will target."""
    conn = clean_b5_tables
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) RETURNING id",
        ("freq-override-asset", "Frequency Override Asset", "active"),
    ).fetchone()[0]
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (asset_id, "instagram", "@freq_override_test", "active"),
    ).fetchone()[0]
    return conn, channel_id


# ---------------------------------------------------------------------------
# 1. The three-way agreement
# ---------------------------------------------------------------------------


def test_the_module_side_vocabulary_is_not_empty():
    """
    The floor under every set comparison below.

    Two empty sets are equal. A blanked-out `HUMAN_DIRECTED` beside a
    migration that had lost its CHECK would satisfy `file == constants == db`
    and assert nothing at all -- the exact shape of check this codebase has
    now watched pass while examining nothing eight times (09-CONTEXT, D-67).
    """
    assert HUMAN_DIRECTED == "human-directed"
    assert FREQUENCY_OVERRIDE_TABLE == "frequency_overrides"


def test_migration_019s_declared_provenance_vocabulary_matches_the_live_check(
    db_conn,
):
    """THE THREE-WAY AGREEMENT for `frequency_overrides_provenance_vocabulary`."""
    declared = _declared_constraint(CONSTRAINT_NAME)
    assert declared is not None, (
        f"{MIGRATION_019.name} no longer adds a constraint named "
        f"{CONSTRAINT_NAME}; the live CHECK is then the residue of a migration "
        f"this repository no longer contains, and nothing could rebuild this "
        f"schema from source"
    )
    file_values = _quoted(declared)

    live = _live_constraint(db_conn, CONSTRAINT_NAME)
    assert live is not None, (
        f"no live constraint named {CONSTRAINT_NAME} on {TABLE} -- migration "
        f"019 has not been applied to this database, so every comparison "
        f"below would be between the file and itself"
    )
    db_values = _quoted(live)

    constants = {HUMAN_DIRECTED}

    assert file_values == constants, (
        f"migration 019 declares {sorted(file_values)} and strategy.frequency "
        f"writes {sorted(constants)}; the database cannot notice, because "
        f"apply_pending never re-runs an applied file"
    )
    assert db_values == constants, (
        f"the live CHECK enforces {sorted(db_values)} and strategy.frequency "
        f"writes {sorted(constants)}"
    )


def test_the_three_way_comparison_catches_a_migration_file_edited_after_it_ran(
    db_conn,
):
    """
    THE FLOOR under the agreement above. A comparison that has never
    disagreed is a comparison nobody has evidence is looking.

    Staged end to end: the file is edited AFTER it has been applied, so the
    database and the module constant still agree with each other perfectly
    and only the file has moved. Every other assertion in this module stays
    green through it.
    """
    real = MIGRATION_019.read_text(encoding="utf-8")

    laundered = real.replace(
        "CHECK (provenance IN ('human-directed'))",
        "CHECK (provenance IN ('human-directed', 'measured'))",
    )
    assert laundered != real, "the mutation did not apply; this control is vacuous"

    opened = _quoted(_declared_constraint(CONSTRAINT_NAME, laundered))
    assert opened == {"human-directed", "measured"}
    assert opened != {HUMAN_DIRECTED}, (
        "a second admitted provenance value is a laundering channel; the "
        "comparison must be what notices it"
    )

    live = _quoted(_live_constraint(db_conn, CONSTRAINT_NAME))
    assert opened != live, "and with the live constraint, which did not move"


def test_the_declared_constraint_reader_returns_nothing_when_the_name_is_gone():
    """
    The other way the file can move: the constraint is not widened, it is
    DELETED. `_declared_constraint` must return None so the `is not None`
    guard above fires, rather than silently comparing an empty set.
    """
    real = MIGRATION_019.read_text(encoding="utf-8")
    without = real.replace(CONSTRAINT_NAME, "renamed_away")
    assert without != real
    assert _declared_constraint(CONSTRAINT_NAME, without) is None


# ---------------------------------------------------------------------------
# 2. No DEFAULT -- 018's deliberate deviation from 014, at all three tiers
# ---------------------------------------------------------------------------


def test_provenance_has_no_default_in_the_live_schema(db_conn):
    found = _column(db_conn, "provenance")
    assert found is not None, f"{TABLE}.provenance does not exist"
    assert found["is_nullable"] == "NO"
    assert found["default"] is None, (
        f"provenance has a default of {found['default']!r}. A default exists "
        f"only to spare a writer from stating that this row is human-"
        f"directed, and the writer that forgets is the one whose row must "
        f"not pass."
    )


def test_migration_019_declares_no_default_for_provenance():
    """
    The file tier of the same absence. The live schema tier above cannot see
    a file that was edited after it was applied, and an ABSENCE is the
    property that decays without anything going red.
    """
    text = MIGRATION_019.read_text(encoding="utf-8")
    declaration = re.search(r"^\s*provenance\s+([^\n,]*)", text, re.M)
    assert declaration is not None, "migration 019 no longer declares provenance"
    line = declaration.group(1)
    assert "NOT NULL" in line.upper(), line
    assert "DEFAULT" not in line.upper(), (
        f"migration 019 now gives provenance a default: {line!r}. Copy 018's "
        f"CHECK, drop its DEFAULT -- there is no safe direction to lean here."
    )


def test_the_no_default_file_check_catches_a_default_being_added():
    """The floor under the file-tier check above."""
    real = MIGRATION_019.read_text(encoding="utf-8")
    with_default = real.replace(
        "provenance      TEXT NOT NULL,",
        "provenance      TEXT NOT NULL DEFAULT 'human-directed',",
    )
    assert with_default != real, "the mutation did not apply; this control is vacuous"
    declaration = re.search(r"^\s*provenance\s+([^\n,]*)", with_default, re.M)
    assert declaration is not None
    assert "DEFAULT" in declaration.group(1).upper(), declaration.group(1)


def test_an_insert_omitting_provenance_is_refused_by_the_database(channel):
    """
    The claim above, proven by VIOLATING it rather than by reading a
    catalogue. Real DML inside a rolled-back transaction.
    """
    conn, channel_id = channel
    with pytest.raises(psycopg.errors.NotNullViolation) as caught:
        conn.execute(
            f"INSERT INTO {TABLE} "  # noqa: S608 - TABLE is a module constant
            "(channel_id, posts_per_week, reason, author) VALUES (%s, %s, %s, %s)",
            (channel_id, 5, "operator requested a slower cadence", "operator"),
        )
    assert "provenance" in str(caught.value), caught.value


@pytest.mark.parametrize("claimed", ["measured", "synthetic", "sandbox", ""])
def test_a_row_cannot_claim_a_provenance_it_does_not_have(channel, claimed):
    """
    A NOT NULL column a writer fills with 'measured' is WORSE than an empty
    one: it is a system-observed fact as far as every later reader is
    concerned -- CLAUDE.md's named most-likely death, an operator's own
    decision laundered into something that looks measured.
    """
    conn, channel_id = channel
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            f"INSERT INTO {TABLE} "  # noqa: S608 - TABLE is a module constant
            "(channel_id, posts_per_week, reason, author, provenance) "
            "VALUES (%s, %s, %s, %s, %s)",
            (channel_id, 5, "operator requested a slower cadence", "operator", claimed),
        )


# ---------------------------------------------------------------------------
# 3. D-64's "an override with no reason is refused" -- the schema-level floor
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("blank_reason", ["", "   ", "\t\n "])
def test_an_insert_with_a_blank_reason_is_refused_by_the_database(
    channel, blank_reason
):
    """
    Plan 09-05's application-layer refusal is the primary control; this
    proves the schema does not silently accept what the application layer is
    trusted to reject -- a table that ALLOWS a reasonless row is one bad
    script away from having one.
    """
    conn, channel_id = channel
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            f"INSERT INTO {TABLE} "  # noqa: S608 - TABLE is a module constant
            "(channel_id, posts_per_week, reason, author, provenance) "
            "VALUES (%s, %s, %s, %s, %s)",
            (channel_id, 5, blank_reason, "operator", HUMAN_DIRECTED),
        )


def test_a_fully_valid_row_is_accepted(channel):
    """The positive control every negative test above assumes exists."""
    conn, channel_id = channel
    override_id = conn.execute(
        f"INSERT INTO {TABLE} "  # noqa: S608 - TABLE is a module constant
        "(channel_id, posts_per_week, reason, author, provenance) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (
            channel_id,
            4,
            "operator requested a slower cadence while testing",
            "operator",
            HUMAN_DIRECTED,
        ),
    ).fetchone()[0]
    assert override_id is not None
