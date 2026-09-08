"""
REQ-033's provenance, proved where it can actually drift.

WHY A DATABASE ASSERTION IS NOT ENOUGH
--------------------------------------
`db.migrate.apply_pending` applies only UNAPPLIED files, and the suite's
database persists between sessions. The moment migration 018 has run once, its
FILE and the live constraint have no remaining connection to each other: the
file could be edited to say anything, or reverted entirely, and every assertion
made against the database would still pass. A repository that no longer contains
the migration that produced its schema is a repository whose schema nobody can
reproduce.

So each vocabulary below is compared THREE ways -- the module constant the
writer actually passes, the text migration 018 declares, and the definition
Postgres is really enforcing. Any two of the three drifting apart is red
whichever one moved. `tests/test_metrics_collector.py` established this for 013
after a mutation survived; `tests/test_playbook_writer.py` owns it for 014.
This file owns it for 018, for BOTH of its named CHECK constraints.

WHAT THE NAMES ARE FOR
----------------------
An anonymous `CHECK` is enforced exactly as hard and is invisible to anybody
auditing the table later -- and the three-way comparison has nothing to look up
without a name. 08-01 pinned the two names; this file is the comparison they
were pinned for.

THE DELIBERATE DEVIATION FROM 014, CHECKED AT ALL THREE TIERS
--------------------------------------------------------------
014 wrote `evidence_source TEXT NOT NULL DEFAULT 'own'`, safe there because
'own' is the direction `n_obs` can contradict. There is no safe direction here:
EVERY row in `sandbox_verdicts` is synthetic, so a default would exist only to
spare a writer from stating it, and the writer that forgets is exactly the one
whose row must not pass.
`tests/test_sandbox_pipeline.py::test_the_provenance_column_refuses_an_omitted_value`
already proves the database refuses such a row. This file proves the same claim
at the two tiers that test cannot see: the live column has no default, and the
migration file declares none. All three, because "no DEFAULT" is an ABSENCE, and
an absence is the one property that decays silently.
"""

from __future__ import annotations

import datetime as dt
import pathlib
import re

import psycopg
import pytest

from db import migrate
from sandbox import gates as sandbox_gates
from sandbox.gates import SANDBOX_PROVENANCE, VERDICT_VOCABULARY
from tests.conftest import seed_generated_item
from tests.test_pipeline_caption_seam import ASSET

MIGRATION_018 = pathlib.Path(migrate.MIGRATIONS_DIR) / "018_sandbox_verdicts.sql"
GATES_SOURCE = pathlib.Path(sandbox_gates.__file__)

TABLE = "sandbox_verdicts"


# ---------------------------------------------------------------------------
# Helpers -- the three tiers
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
    What migration 018's own text says that constraint is.

    `text` is injectable so the negative controls below can run this EXACT
    parser against a mutated copy of the migration. The alternative -- editing
    the real file, observing red and reverting -- proves the same thing once,
    off the record, and leaves the repository one crash away from a corrupted
    migration. This way the proof is in the suite permanently.
    """
    found = re.search(
        rf"ADD CONSTRAINT\s+{name}\s+CHECK\s*\((.*?)\);",
        MIGRATION_018.read_text(encoding="utf-8") if text is None else text,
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
def variant(clean_b5_tables):
    """An asset and the variant a verdict row will be about."""
    conn = clean_b5_tables
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES (%s, 'Gin Rummy Super', 'mobile gaming', 'active') RETURNING id",
        (ASSET,),
    ).fetchone()[0]
    _, variant_id = seed_generated_item(
        conn, asset_id, asset_path="C:/nonexistent/provenance.jpg"
    )
    return conn, variant_id


# ---------------------------------------------------------------------------
# 1. The three-way agreement, both constraints
# ---------------------------------------------------------------------------


def test_the_module_side_vocabularies_are_not_empty():
    """
    The floor under every set comparison below.

    Two empty sets are equal. A `VERDICT_VOCABULARY = ()` beside a migration
    that had lost its CHECK would satisfy `file == constants == db` and assert
    nothing at all -- which is precisely the shape of check this codebase has
    now watched pass while examining nothing seven times.
    """
    assert len(VERDICT_VOCABULARY) == 2, VERDICT_VOCABULARY
    assert set(VERDICT_VOCABULARY) == {"reject", "accept"}
    assert SANDBOX_PROVENANCE == "sandbox"


def test_migration_018s_declared_verdict_vocabulary_matches_the_live_check(db_conn):
    """THE THREE-WAY AGREEMENT for `sandbox_verdicts_verdict_vocabulary`."""
    name = "sandbox_verdicts_verdict_vocabulary"

    declared = _declared_constraint(name)
    assert declared is not None, (
        f"{MIGRATION_018.name} no longer adds a constraint named {name}; the "
        f"live CHECK is then the residue of a migration this repository no "
        f"longer contains, and nothing could rebuild this schema from source"
    )
    file_values = _quoted(declared)

    live = _live_constraint(db_conn, name)
    assert live is not None, (
        f"no live constraint named {name} on {TABLE} -- migration 018 has not "
        f"been applied to this database, so every comparison below would be "
        f"between the file and itself"
    )
    db_values = _quoted(live)

    constants = set(VERDICT_VOCABULARY)

    assert file_values == constants, (
        f"migration 018 declares {sorted(file_values)} and sandbox.gates writes "
        f"{sorted(constants)}; the database cannot notice, because "
        f"apply_pending never re-runs an applied file"
    )
    assert db_values == constants, (
        f"the live CHECK enforces {sorted(db_values)} and sandbox.gates writes "
        f"{sorted(constants)}"
    )


def test_migration_018s_declared_provenance_vocabulary_matches_the_live_check(
    db_conn,
):
    """
    THE THREE-WAY AGREEMENT for `sandbox_verdicts_provenance_vocabulary`.

    The single-value vocabulary is the point rather than a degenerate case:
    every row in this table is synthetic, so the column exists to say the one
    thing that is always true of it, LOUDLY, in a row that may later be read
    far from the table it came from. A second admitted value appearing here --
    'own', 'measured' -- would be a laundering channel opening, and this is
    where it would first be visible.
    """
    name = "sandbox_verdicts_provenance_vocabulary"

    declared = _declared_constraint(name)
    assert declared is not None, (
        f"{MIGRATION_018.name} no longer adds a constraint named {name}"
    )
    file_values = _quoted(declared)

    live = _live_constraint(db_conn, name)
    assert live is not None, (
        f"no live constraint named {name} on {TABLE}; migration 018 is not "
        f"applied to this database"
    )
    db_values = _quoted(live)

    constants = {SANDBOX_PROVENANCE}

    assert file_values == constants, (sorted(file_values), sorted(constants))
    assert db_values == constants, (sorted(db_values), sorted(constants))


def test_the_three_way_comparison_catches_a_migration_file_edited_after_it_ran(
    db_conn,
):
    """
    THE FLOOR under both agreements above. A comparison that has never
    disagreed is a comparison nobody has evidence is looking.

    This is the exact scenario the tests exist for, staged end to end: the file
    is edited AFTER it has been applied, so the database and the module constant
    still agree with each other perfectly and only the file has moved. Every
    other assertion in this module stays green through it.
    """
    real = MIGRATION_018.read_text(encoding="utf-8")

    widened = real.replace(
        "CHECK (verdict IN ('reject', 'accept'))",
        "CHECK (verdict IN ('reject', 'accept', 'maybe'))",
    )
    assert widened != real, "the mutation did not apply; this control is vacuous"
    drifted = _quoted(_declared_constraint("sandbox_verdicts_verdict_vocabulary", widened))
    assert drifted == {"reject", "accept", "maybe"}
    assert drifted != set(VERDICT_VOCABULARY), (
        "the widened file must disagree with the module constant -- this is the "
        "comparison going red"
    )
    live = _quoted(_live_constraint(db_conn, "sandbox_verdicts_verdict_vocabulary"))
    assert drifted != live, "and with the live constraint, which did not move"

    laundered = real.replace(
        "CHECK (provenance IN ('sandbox'))",
        "CHECK (provenance IN ('sandbox', 'own'))",
    )
    assert laundered != real, "the mutation did not apply; this control is vacuous"
    opened = _quoted(
        _declared_constraint("sandbox_verdicts_provenance_vocabulary", laundered)
    )
    assert opened == {"sandbox", "own"}
    assert opened != {SANDBOX_PROVENANCE}, (
        "a second admitted provenance value is a laundering channel; the "
        "comparison must be what notices it"
    )


def test_the_declared_constraint_reader_returns_nothing_when_the_name_is_gone():
    """
    The other way the file can move: the constraint is not widened, it is
    DELETED. `_declared_constraint` must return None so the `is not None`
    guards above fire, rather than silently comparing an empty set.
    """
    real = MIGRATION_018.read_text(encoding="utf-8")
    without = real.replace("sandbox_verdicts_provenance_vocabulary", "renamed_away")
    assert without != real
    assert _declared_constraint("sandbox_verdicts_provenance_vocabulary", without) is None


def test_the_no_default_file_check_catches_a_default_being_added():
    """The floor under `test_migration_018_declares_no_default_for_provenance`.

    An absence is the one property that decays with nothing going red, so the
    check for it has to be shown reacting to its arrival.
    """
    real = MIGRATION_018.read_text(encoding="utf-8")
    with_default = real.replace(
        "provenance          TEXT NOT NULL,",
        "provenance          TEXT NOT NULL DEFAULT 'own',",
    )
    assert with_default != real, "the mutation did not apply; this control is vacuous"
    declaration = re.search(r"^\s*provenance\s+([^\n,]*)", with_default, re.M)
    assert declaration is not None
    assert "DEFAULT" in declaration.group(1).upper(), declaration.group(1)


def test_the_two_named_checks_are_the_only_ones_on_the_table(db_conn):
    """
    A third CHECK nobody named would be enforced just as hard and compared by
    nothing above. This is what stops the three-way agreement from being true
    of the two constraints it knows about while the table quietly grew a third.
    """
    names = {
        row[0]
        for row in db_conn.execute(
            "SELECT c.conname FROM pg_constraint c "
            "  JOIN pg_class t ON t.oid = c.conrelid "
            "  JOIN pg_namespace n ON n.oid = t.relnamespace "
            " WHERE t.relname = %s AND n.nspname = current_schema() "
            "   AND c.contype = 'c'",
            (TABLE,),
        ).fetchall()
    }
    assert names == {
        "sandbox_verdicts_verdict_vocabulary",
        "sandbox_verdicts_provenance_vocabulary",
    }, sorted(names)


# ---------------------------------------------------------------------------
# 2. No DEFAULT -- the deliberate deviation from 014, at all three tiers
# ---------------------------------------------------------------------------


def test_provenance_has_no_default_in_the_live_schema(db_conn):
    found = _column(db_conn, "provenance")
    assert found is not None, f"{TABLE}.provenance does not exist"
    assert found["is_nullable"] == "NO"
    assert found["default"] is None, (
        f"provenance has a default of {found['default']!r}. A default exists "
        f"only to spare a writer from stating where a row came from, and the "
        f"writer that forgets is the one whose row must not pass."
    )


def test_migration_018_declares_no_default_for_provenance():
    """
    The file tier of the same absence. The live schema tier above cannot see a
    file that was edited after it was applied, and an ABSENCE is the property
    that decays without anything going red.
    """
    text = MIGRATION_018.read_text(encoding="utf-8")
    declaration = re.search(r"^\s*provenance\s+([^\n,]*)", text, re.M)
    assert declaration is not None, "migration 018 no longer declares provenance"
    line = declaration.group(1)
    assert "NOT NULL" in line.upper(), line
    assert "DEFAULT" not in line.upper(), (
        f"migration 018 now gives provenance a default: {line!r}. Copy 014's "
        f"CHECK, drop its DEFAULT -- there is no safe direction to lean here."
    )


def test_an_insert_omitting_provenance_is_refused_by_the_database(variant):
    """
    The claim above, proven by VIOLATING it rather than by reading a catalogue.

    A constraint the suite never violates is a constraint nobody has evidence
    the database is enforcing. Real DML inside a rolled-back transaction, the
    idiom REQ-021's guard test established.
    """
    conn, variant_id = variant
    with pytest.raises(psycopg.errors.NotNullViolation) as caught:
        conn.execute(
            f"INSERT INTO {TABLE} "  # noqa: S608 - TABLE is a module constant
            "(content_variant_id, persona_version, verdict) VALUES (%s, %s, %s)",
            (variant_id, "08-03-test", "accept"),
        )
    assert "provenance" in str(caught.value), caught.value


@pytest.mark.parametrize("claimed", ["own", "measured", "competitor_prior", ""])
def test_a_row_cannot_claim_a_provenance_it_does_not_have(variant, claimed):
    """
    The other half. A NOT NULL column a writer fills with 'own' is WORSE than an
    empty one: it is measured evidence as far as every later reader is
    concerned, which is CLAUDE.md's named most-likely death -- an `[M]` or a
    synthetic judgement laundered into a fact.
    """
    conn, variant_id = variant
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            f"INSERT INTO {TABLE} "  # noqa: S608 - TABLE is a module constant
            "(content_variant_id, persona_version, verdict, provenance) "
            "VALUES (%s, %s, %s, %s)",
            (variant_id, "08-03-test", "accept", claimed),
        )


# ---------------------------------------------------------------------------
# 3. predicted_at -- written at write time, never backfilled
# ---------------------------------------------------------------------------


def test_predicted_at_is_not_null_and_defaults_to_the_database_clock(db_conn):
    found = _column(db_conn, "predicted_at")
    assert found is not None, f"{TABLE}.predicted_at does not exist"
    assert found["is_nullable"] == "NO", (
        "a nullable prediction timestamp makes criterion 3's ordering claim "
        "unfalsifiable: a row with no time cannot be shown to precede anything"
    )
    assert "now()" in str(found["default"]).lower(), found["default"]
    assert "time zone" in found["data_type"], found["data_type"]


def test_predicted_at_is_stamped_at_the_moment_of_insertion(variant):
    """
    Criterion 3 in the tense that matters: the sandbox writes its prediction
    BEFORE the post is published, so the stamp has to be the write's own time.

    Bracketed by the database's clock on both sides rather than compared to the
    test process's -- two clocks, and the one that matters is Postgres's.
    """
    conn, variant_id = variant
    before = conn.execute("SELECT now()").fetchone()[0]
    verdict_id = conn.execute(
        f"INSERT INTO {TABLE} "  # noqa: S608 - TABLE is a module constant
        "(content_variant_id, persona_version, verdict, provenance) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (variant_id, "08-03-test", "accept", SANDBOX_PROVENANCE),
    ).fetchone()[0]
    after = conn.execute("SELECT now()").fetchone()[0]

    predicted_at = conn.execute(
        f"SELECT predicted_at FROM {TABLE} WHERE id = %s",  # noqa: S608
        (verdict_id,),
    ).fetchone()[0]

    assert predicted_at is not None
    assert isinstance(predicted_at, dt.datetime)
    assert predicted_at.tzinfo is not None, "a naive prediction stamp is ambiguous"
    assert before <= predicted_at <= after, (before, predicted_at, after)


def test_the_only_writer_of_this_table_cannot_supply_a_prediction_time():
    """
    "Never backfilled" made STRUCTURAL rather than asserted about one row.

    `sandbox/gates.py` is the one module allowed to write this table
    (`tests/test_sandbox_writer.py`'s reverse scan). If the string
    `predicted_at` appears nowhere in it, then no code path in the only writer
    supplies that value, so the stamp is always the database's clock at the
    instant of the INSERT -- and a caller cannot backdate a prediction to before
    something it did not actually precede.

    A row-level assertion cannot see this: it observes one write that happened
    to use the default, not the absence of any way to override it.
    """
    source = GATES_SOURCE.read_text(encoding="utf-8")
    assert TABLE in source, (
        f"{GATES_SOURCE.name} does not mention {TABLE}; this test is reading "
        f"the wrong file, and a file that does not write the table trivially "
        f"does not name predicted_at either"
    )
    assert "predicted_at" not in source, (
        f"{GATES_SOURCE.name} now names predicted_at. The chokepoint could then "
        f"supply a prediction time of its choosing, and criterion 3's ordering "
        f"claim would rest on the caller's honesty rather than on the clock."
    )
