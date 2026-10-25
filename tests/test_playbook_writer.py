"""
Migration 014's schema truth, and Phase 6's fail-closed governance numbers.

Section 1 -- the migrated schema, proven by EXECUTED statements
----------------------------------------------------------------
Nothing in this section asserts anything about the text of
`db/migrations/014_learning_provenance.sql` alone, and the reason is a trap this
repository has already fallen into once. `tests/conftest.py::_migrated_database`
calls `db.migrate.apply_pending`, which applies only UNAPPLIED files, and the
suite's database PERSISTS between sessions. So once 014 has run, its file could
be edited to say anything at all and every assertion about the database would
still pass -- the migration file is not under test; the residue of an old run
is. `tests/test_metrics_collector.py` closed that hole for migration 013 only,
by asserting a THREE-WAY agreement between the vocabulary the file declares, the
vocabulary the live constraint enforces, and the constants the code writes.

014 owns the same proof for its own two vocabularies, below. Everything else in
this section is real DDL/DML executed against the migrated schema inside a
rolled-back transaction -- a NOT NULL that is never violated proves nothing
about what happens when one is.

Section 2 -- the eight keys, all fail-closed, none defaulted
--------------------------------------------------------------
Six ship null, one ships `{}` with a per-entry refusal, one ships `false`. No
test in this file supplies a value by omission: where a set value is exercised
it is injected into the parsed cache explicitly, following
`tests/test_correlation_audit.py`'s precedent, and the governance file on disk
is never written by a test.

Section 3 (added by task 3 of plan 06-01) -- the single-ACCESSOR scans.
"""

from __future__ import annotations

import pathlib
import re

import psycopg
import pytest

from config import settings
from config.settings import (
    CompetitorPriorWeightNotSet,
    EvidencePrecisionNotSet,
    FreezeWindowNotSet,
    InvariantNotSet,
    PlaybookRuleThresholdNotSet,
    ShrinkageStrengthNotSet,
    StepChangeSensitivityNotSet,
    TierBoundariesNotSet,
)
from db import migrate
from learning import playbook as playbook_module
from learning import posteriors as posteriors_module

MIGRATION_014 = (
    pathlib.Path(migrate.MIGRATIONS_DIR) / "014_learning_provenance.sql"
)


def _declaring_migration(constraint: str) -> pathlib.Path:
    """
    The NEWEST migration file that adds `constraint` -- the text the live CHECK
    should match. 014 declared both vocabularies; 037 re-declares them (adding
    'own_pooled' and 'portfolio'), and a later file may again. Reading 014
    forever would compare the database against a superseded declaration.
    """
    pattern = re.compile(rf"ADD CONSTRAINT\s+{constraint}\b")
    declaring = [
        path
        for path in sorted(pathlib.Path(migrate.MIGRATIONS_DIR).glob("*.sql"))
        if pattern.search(path.read_text(encoding="utf-8"))
    ]
    assert declaring, f"no migration adds {constraint}"
    return declaring[-1]


# ---------------------------------------------------------------------------
# 1. The migrated schema
# ---------------------------------------------------------------------------


def _column(conn, table: str, column: str) -> dict[str, object] | None:
    row = conn.execute(
        "SELECT is_nullable, data_type, column_default "
        "  FROM information_schema.columns "
        " WHERE table_schema = current_schema() "
        "   AND table_name = %s AND column_name = %s",
        (table, column),
    ).fetchone()
    if row is None:
        return None
    return {"is_nullable": row[0], "data_type": row[1], "default": row[2]}


def _checks(conn, table: str, mentioning: str) -> list[tuple[str, str]]:
    return [
        (row[0], row[1])
        for row in conn.execute(
            "SELECT c.conname, pg_get_constraintdef(c.oid) "
            "  FROM pg_constraint c "
            "  JOIN pg_class t ON t.oid = c.conrelid "
            "  JOIN pg_namespace n ON n.oid = t.relnamespace "
            " WHERE t.relname = %s AND n.nspname = current_schema() "
            "   AND c.contype = 'c' "
            "   AND pg_get_constraintdef(c.oid) LIKE %s",
            (table, f"%{mentioning}%"),
        ).fetchall()
    ]


@pytest.mark.parametrize("column", ["posterior_prob", "ci_low", "ci_high"])
def test_req_006s_three_statistical_columns_are_not_null(db_conn, column):
    """
    REQUIREMENTS.md's REQ-006 verification text says a playbook entry always
    carries a posterior, an interval and an n. Migration 002 shipped the first
    three NULLABLE, so the requirement was held by intention alone.
    """
    found = _column(db_conn, "playbook", column)
    assert found is not None, f"playbook.{column} does not exist"
    assert found["is_nullable"] == "NO", (
        f"playbook.{column} is nullable. `learning.playbook.PlaybookEntry` "
        f"annotates it as a non-optional float, and a non-optional field over a "
        f"nullable column is a crash deferred to the first NULL row."
    )


def test_the_database_refuses_a_playbook_row_with_no_belief_in_it(db_conn):
    """
    The NOT NULLs above, proven by VIOLATING them rather than by reading them.

    Real DML inside a transaction that unwinds -- the idiom REQ-021's guard test
    established. A constraint that is never violated in the suite is a
    constraint nobody has evidence the database is enforcing.
    """
    with db_conn.transaction(force_rollback=True):
        with pytest.raises(Exception) as caught:
            db_conn.execute(
                "INSERT INTO playbook (scope, hypothesis, ci_low, ci_high, "
                "n_obs, status) VALUES ('global', 'omits posterior_prob', "
                "0.1, 0.9, 3, 'hypothesis')"
            )
        assert "posterior_prob" in str(caught.value), (
            f"the refusal must name the missing column; got {caught.value!r}"
        )


def test_playbooks_evidence_source_admits_exactly_three_words(db_conn):
    found = _column(db_conn, "playbook", "evidence_source")
    assert found is not None, "playbook.evidence_source does not exist"
    assert found["is_nullable"] == "NO"
    assert "'own'" in str(found["default"])

    checks = _checks(db_conn, "playbook", "evidence_source")
    assert len(checks) == 1, f"expected exactly one CHECK, found {checks}"
    values = set(re.findall(r"'([^']*)'", checks[0][1]))
    assert values == set(playbook_module.EVIDENCE_SOURCES)


def test_the_database_refuses_a_fourth_evidence_source(db_conn):
    with db_conn.transaction(force_rollback=True):
        with pytest.raises(Exception) as caught:
            db_conn.execute(
                "INSERT INTO playbook (scope, hypothesis, posterior_prob, "
                "ci_low, ci_high, n_obs, status, evidence_source) "
                "VALUES ('global', 'x', 0.5, 0.1, 0.9, 3, 'hypothesis', "
                "'vibes')"
            )
    assert "evidence_source" in str(caught.value) or "check" in str(
        caught.value
    ).lower()


def test_migration_014s_declared_playbook_vocabulary_matches_the_live_check(
    db_conn,
):
    """
    THE THREE-WAY AGREEMENT. The proof that the FILE is under test.

    `apply_pending` applies only unapplied files and the suite's database
    persists between sessions, so once 014 has run its text and the database
    have no remaining connection to each other. A wrong or reverted migration
    ships green under every other assertion in this file. Only comparing the
    file, the live constraint AND the Python constants catches it, and any two
    of the three drifting apart is red whichever one moved.

    `tests/test_metrics_collector.py` established this for 013 after a mutation
    survived; 014 owns it for itself rather than inheriting the lesson as a
    comment.
    """
    declared = re.search(
        r"ADD CONSTRAINT\s+playbook_evidence_source_vocabulary\s+CHECK\s*\("
        r"(.*?)\);",
        _declaring_migration("playbook_evidence_source_vocabulary").read_text(
            encoding="utf-8"
        ),
        re.S,
    )
    assert declared is not None, (
        f"no migration adds a constraint named "
        f"playbook_evidence_source_vocabulary; the live CHECK is then the "
        f"residue of a migration this repository no longer contains"
    )
    file_values = set(re.findall(r"'([^']*)'", declared.group(1)))

    live = _checks(db_conn, "playbook", "evidence_source")
    assert len(live) == 1
    assert live[0][0] == "playbook_evidence_source_vocabulary", (
        f"the live constraint is named {live[0][0]!r}, not the name migration "
        f"014 gives it -- 014 has not been applied to this database"
    )
    db_values = set(re.findall(r"'([^']*)'", live[0][1]))
    constants = set(playbook_module.EVIDENCE_SOURCES)

    assert file_values == constants, (
        f"migration 014 declares {sorted(file_values)} and "
        f"learning.playbook writes {sorted(constants)}; the suite's database "
        f"cannot notice, because apply_pending never re-runs an applied file"
    )
    assert db_values == constants, (
        f"the live CHECK enforces {sorted(db_values)} and learning.playbook "
        f"writes {sorted(constants)}"
    )


def test_migration_014s_declared_prior_source_vocabulary_matches_the_live_check(
    db_conn,
):
    """The same three-way proof for `posteriors.prior_source`."""
    declared = re.search(
        r"ADD CONSTRAINT\s+posteriors_prior_source_vocabulary\s+CHECK\s*\("
        r"(.*?)\);",
        _declaring_migration("posteriors_prior_source_vocabulary").read_text(
            encoding="utf-8"
        ),
        re.S,
    )
    assert declared is not None, (
        f"no migration adds "
        f"posteriors_prior_source_vocabulary"
    )
    file_values = set(re.findall(r"'([^']*)'", declared.group(1)))

    # By NAME since 037: `posteriors_asset_rows_uninformative` also mentions
    # prior_source, and it is a rule about brand rows, not the vocabulary.
    live = [
        check
        for check in _checks(db_conn, "posteriors", "prior_source")
        if check[0] == "posteriors_prior_source_vocabulary"
    ]
    assert len(live) == 1
    db_values = set(re.findall(r"'([^']*)'", live[0][1]))
    constants = set(posteriors_module.PRIOR_SOURCES)

    assert file_values == constants
    assert db_values == constants


def test_posteriors_carries_its_provenance_as_columns(db_conn):
    source = _column(db_conn, "posteriors", "prior_source")
    assert source is not None and source["is_nullable"] == "NO"
    assert "'uninformative'" in str(source["default"])

    for column in ("prior_alpha", "prior_beta"):
        found = _column(db_conn, "posteriors", column)
        assert found is not None, f"posteriors.{column} does not exist"
        assert found["is_nullable"] == "NO"
        assert "1" in str(found["default"])


def test_a_competitor_seed_is_stored_separately_from_the_live_parameters(
    clean_b5_tables,
):
    """
    The row answers "how much of this belief is ours" by being read.

    `prior_alpha` = 8 with `alpha` moved on to 11 is the shape that makes the
    question a SELECT rather than a reconstruction from `events` -- D-43/CR-01's
    rule (the detector never reads its own bookkeeping) applied to provenance.

    CONSTRUCTED ROW. No competitor pattern produced these numbers; production
    holds zero `posteriors` rows.
    """
    conn = clean_b5_tables
    conn.execute(
        "INSERT INTO posteriors (scope, attribute, value, alpha, beta, n_obs, "
        "prior_source, prior_alpha, prior_beta) "
        "VALUES ('global', 'hook_type', 'question', 11, 5, 0, 'competitor', "
        "8, 4)"
    )
    row = conn.execute(
        "SELECT alpha, beta, n_obs, prior_source, prior_alpha, prior_beta "
        "  FROM posteriors WHERE attribute = 'hook_type'"
    ).fetchone()
    assert (row[0], row[1]) == (11.0, 5.0)
    assert (row[4], row[5]) == (8.0, 4.0), "the seed must survive the update"
    assert row[2] == 0, (
        "n_obs counts OUR OWN matured observations. A competitor-seeded row has "
        "seen none of our posts, however much competitor evidence shaped the "
        "prior -- REQ-005 gates on this counter for exactly that reason."
    )
    assert row[3] == "competitor"


def test_post_scores_can_say_the_negative_signal_was_unmeasurable(db_conn):
    found = _column(db_conn, "post_scores", "negative_signal_unmeasurable")
    assert found is not None, "post_scores.negative_signal_unmeasurable missing"
    assert found["is_nullable"] == "NO"
    assert found["data_type"] == "boolean"
    assert "false" in str(found["default"]).lower()


def test_strategy_freezes_records_a_freeze_as_durable_state(db_conn):
    for column, nullable in (
        ("channel_id", "NO"),
        ("platform", "NO"),
        ("detected_at", "NO"),
        ("freeze_cycles", "NO"),
        ("classification", "NO"),
        # NULL is the ACTIVE-freeze predicate, so it must be nullable.
        ("released_at", "YES"),
    ):
        found = _column(db_conn, "strategy_freezes", column)
        assert found is not None, f"strategy_freezes.{column} does not exist"
        assert found["is_nullable"] == nullable, (
            f"strategy_freezes.{column} nullability is {found['is_nullable']}, "
            f"expected {nullable}"
        )

    checks = _checks(db_conn, "strategy_freezes", "classification")
    assert len(checks) == 1
    assert set(re.findall(r"'([^']*)'", checks[0][1])) == {
        "channel",
        "platform_wide",
    }

    indexes = {
        row[0]
        for row in db_conn.execute(
            "SELECT indexname FROM pg_indexes "
            " WHERE schemaname = current_schema() "
            "   AND tablename = 'strategy_freezes'"
        ).fetchall()
    }
    assert "idx_strategy_freezes_active" in indexes, (
        f"the only question anything asks this table is 'is this channel "
        f"frozen', and it has no index; found {sorted(indexes)}"
    )


def test_the_pending_migrations_apply_cleanly_in_one_run_from_011(db_conn):
    """
    THE PRODUCTION SCENARIO: every pending migration applied in one run.

    Proven against a scratch schema built to 011 and then driven forward by ONE
    `apply_pending` call, because that is the only way to observe the pending
    files interacting -- on the suite's own database they were applied in
    different sessions, and an already-applied file is never re-run.

    013's DO block drops every CHECK on `publications` mentioning
    `metrics_state` before adding its own, so it is correct whether it runs one
    second or one year after 012. Nothing after it may depend on a side effect
    of either beyond the columns their files create, and this is what shows it
    does not.

    THE EXPECTED LIST IS DERIVED FROM DISK, NOT WRITTEN OUT (06-REVIEW fix
    pass). It used to be the literal `["012", "013", "014"]`, which went red the
    moment 015 and 016 were added -- for no defect, and in a way that invites
    the next person to just append two strings. Deriving it asserts something
    STRONGER than the literal did: that `apply_pending` runs EVERY unapplied
    file, in lexical order, with none skipped and none re-ordered. The count
    below still pins the 011 boundary, so this cannot pass vacuously against an
    empty pending set.

    PRODUCTION IS AT 013 (checked read-only 2026-09-07): its
    `schema_migrations` ledger stops at
    `013_publications_metrics_state_sync_stalled.sql` and `strategy_freezes`
    does not exist there. 014, 015 and 016 have only ever been applied to the
    suite's database, so this test IS the production scenario for all three.
    """
    schema = "learning014_scratch"
    original = db_conn.execute("SHOW search_path").fetchone()[0]
    db_conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
    db_conn.execute(f'CREATE SCHEMA "{schema}"')
    try:
        db_conn.execute(f'SET search_path TO "{schema}"')
        migrate.ensure_migrations_table(db_conn)

        files = sorted(pathlib.Path(migrate.MIGRATIONS_DIR).glob("*.sql"))
        upto_011 = [p for p in files if p.name < "012"]
        assert len(upto_011) == 11, (
            f"expected 001-011 before the three pending files; got "
            f"{[p.name for p in upto_011]}"
        )
        for path in upto_011:
            db_conn.execute(path.read_text(encoding="utf-8"))
            db_conn.execute(
                "INSERT INTO schema_migrations (filename) VALUES (%s)",
                (path.name,),
            )

        pending = [p.name for p in files if p.name >= "012"]
        assert len(pending) >= 3, (
            f"the 011 boundary moved; this test's premise is that 012 onward "
            f"are unapplied in production, and it found {pending}"
        )

        ran = migrate.apply_pending(db_conn)
        assert ran == pending, (
            f"one apply_pending call must run EVERY pending file, in lexical "
            f"order, with none skipped; it ran {ran} against {pending}"
        )

        recorded = {
            row[0]
            for row in db_conn.execute(
                "SELECT filename FROM schema_migrations"
            ).fetchall()
        }
        assert {p for p in ran} <= recorded

        # And each file's own effects are present in the freshly-built schema,
        # so this is a proof about the FILES and not about the suite database's
        # residue.
        #
        # 014:
        assert _column(db_conn, "playbook", "posterior_prob")["is_nullable"] == "NO"
        assert _column(db_conn, "posteriors", "prior_source") is not None
        assert _column(db_conn, "strategy_freezes", "released_at") is not None
        # 015 (06-REVIEW CR-05): the belief key is unique, and the redundant
        # lookup index it supersedes is gone. Asserted on BEHAVIOUR rather than
        # on `pg_indexes` -- an index can exist and not be unique, and it is
        # uniqueness the fix is about.
        db_conn.execute(
            "INSERT INTO posteriors (scope, attribute, value) "
            "VALUES ('global', 'hook_type', 'question')"
        )
        with pytest.raises(psycopg.errors.UniqueViolation):
            db_conn.execute(
                "INSERT INTO posteriors (scope, attribute, value) "
                "VALUES ('global', 'hook_type', 'question')"
            )
        # 016 (06-REVIEW CR-01): the fold ledger, keyed on publication_id alone.
        assert _column(db_conn, "posterior_folds", "publication_id") is not None
        assert _column(db_conn, "posterior_folds", "run_id") is not None
    finally:
        db_conn.execute(f'SET search_path TO {original}')
        db_conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')


# ---------------------------------------------------------------------------
# 2. The governance numbers: eight keys, none of them DEFAULTED
#
# 'None of them defaulted' is the claim, and it outlived the null. The
# operator ratified every key on 2026-09-19, so these tests no longer reach
# the refusals by reading an unset file -- they INJECT the unset state,
# which is what proves the fail-closed direction is a property of the code
# rather than a leftover of the file. A defaulted getter would still be
# caught: it would return a number where these expect an exception.
# ---------------------------------------------------------------------------

#: key -> (getter name, named exception). Restated here rather than derived from
#: `config.settings`, for `tests/test_scorecard_writer.py`'s reason: a check
#: that takes its expectations FROM the thing it checks is disarmed by editing
#: the thing it checks.
PHASE_6_NULL_KEYS = {
    "pooling_shrinkage_k": ("get_pooling_shrinkage_k", ShrinkageStrengthNotSet),
    "step_change_freeze_cycles": (
        "get_step_change_freeze_cycles",
        FreezeWindowNotSet,
    ),
    "step_change_sensitivity": (
        "get_step_change_sensitivity",
        StepChangeSensitivityNotSet,
    ),
    "competitor_prior_weight": (
        "get_competitor_prior_weight",
        CompetitorPriorWeightNotSet,
    ),
    "account_tier_boundaries": (
        "get_account_tier_boundaries",
        TierBoundariesNotSet,
    ),
    "playbook_rule_threshold": (
        "get_playbook_rule_threshold",
        PlaybookRuleThresholdNotSet,
    ),
}


@pytest.mark.parametrize("key", sorted(PHASE_6_NULL_KEYS))
def test_the_key_exists_on_disk_and_its_getter_resolves(key):
    """
    The key EXISTS, and whatever the operator wrote there is READABLE.

    It used to assert the value was null, which was the honest state until
    2026-09-19: an absent key reads as an oversight, a null one as a decision
    nobody had made. The decisions are made now, so what is left to check is the
    half that never depended on them being open -- the key is present, and the
    getter turns what is on disk into a usable value rather than raising.

    That second half is new and is worth more than the null assertion was. A
    ratified number nothing can read is the same outage as an unset one, arriving
    later and with a more confusing message; the validity tests below say what
    the getter REJECTS, and this says it accepts what is actually there.

    The VALUE is deliberately not asserted. Restating the operator's numbers
    here would make this file a shadow copy of the governance file, so their next
    edit would read as a test failure and get argued with instead of applied.
    """
    getter_name, _ = PHASE_6_NULL_KEYS[key]
    settings.load_invariants(refresh=True)
    invariants = settings.load_invariants()
    assert key in invariants, f"{key} is absent from config/invariants.yaml"
    if invariants[key] is None:
        # Still unset, which is legitimate and fail-closed. The refusal tests
        # below cover that state on purpose rather than by accident.
        return
    assert getattr(settings, getter_name)() is not None


@pytest.mark.parametrize("key", sorted(PHASE_6_NULL_KEYS))
def test_each_getter_refuses_and_says_what_is_refused(monkeypatch, key):
    """
    The refusal has to be actionable on its own. An operator reading a dead
    letter needs the KEY (which number), the FILE (where to write it) and the
    CONSEQUENCE (what is refused meanwhile) -- "an invariant is unset" sends
    somebody to read all twelve.

    The unset state is INJECTED, not borrowed from the file. It used to be read
    off disk, which made every one of these tests depend on the operator never
    deciding anything -- and they all went red on the day they did. The property
    has not changed and has not stopped mattering: a number can be cleared, and
    a new deployment starts with none of them set.
    """
    getter_name, exception = PHASE_6_NULL_KEYS[key]
    _with_value(monkeypatch, key, None)
    with pytest.raises(exception) as caught:
        getattr(settings, getter_name)()
    message = str(caught.value)
    assert key in message
    assert "config/invariants.yaml" in message
    assert "refused" in message.lower(), (
        f"the message for {key} does not say what is refused: {message!r}"
    )


@pytest.mark.parametrize("key", sorted(PHASE_6_NULL_KEYS))
def test_every_refusal_is_an_invariant_not_set(monkeypatch, key):
    """
    Subclassing is the whole point: every `except InvariantNotSet` already
    written keeps catching these without being told they exist.
    """
    _, exception = PHASE_6_NULL_KEYS[key]
    assert issubclass(exception, InvariantNotSet)
    _with_value(monkeypatch, key, None)
    with pytest.raises(InvariantNotSet):
        getattr(settings, PHASE_6_NULL_KEYS[key][0])()


def _with_value(monkeypatch, key, value):
    """
    Inject a value into the PARSED CACHE, never into the file.

    `tests/test_correlation_audit.py`'s precedent, and the rule it encodes: no
    test in this repository writes `config/invariants.yaml`. A test that set a
    governance number on disk would be an agent editing the governance layer,
    which REQ-008 exists to prevent -- and it would leave the number set for
    every later test.
    """
    settings.load_invariants(refresh=True)
    patched = dict(settings.load_invariants())
    patched[key] = value
    monkeypatch.setattr(settings, "_cache", patched)


@pytest.mark.parametrize(
    "key,bad",
    [
        # A shrinkage below one weights the parent less than a single
        # observation of our own: shrinkage that does not shrink.
        ("pooling_shrinkage_k", 0.5),
        ("pooling_shrinkage_k", 0),
        ("pooling_shrinkage_k", float("nan")),
        # A freeze of zero cycles freezes nothing.
        ("step_change_freeze_cycles", 0),
        ("step_change_freeze_cycles", -3),
        # A non-positive sigma fires on every observation at or below the mean.
        ("step_change_sensitivity", 0.0),
        ("step_change_sensitivity", -1.0),
        # A zero-weight competitor prior shifts nothing, which is
        # indistinguishable from not seeding -- express that by not seeding.
        ("competitor_prior_weight", 0.0),
        ("competitor_prior_weight", -2.0),
        # A rule threshold outside (0, 1] is unpassable or unfailable.
        ("playbook_rule_threshold", 0.0),
        ("playbook_rule_threshold", 1.5),
        ("playbook_rule_threshold", -0.1),
    ],
)
def test_a_set_value_is_still_range_checked(monkeypatch, key, bad):
    """
    Fail-closed is not only about null. A number that cannot do the job it is
    named for is the same absent circuit breaker wearing a value.
    """
    getter_name, exception = PHASE_6_NULL_KEYS[key]
    _with_value(monkeypatch, key, bad)
    with pytest.raises(exception):
        getattr(settings, getter_name)()


@pytest.mark.parametrize(
    "bad",
    [
        # Not five tiers.
        {"nano": 0, "micro": 1000},
        # Not increasing.
        {"nano": 0, "micro": 1000, "mid": 1000, "macro": 5000, "mega": 10000},
        {"nano": 100, "micro": 50, "mid": 5000, "macro": 50000, "mega": 100000},
        # Negative follower count.
        {"nano": -1, "micro": 1000, "mid": 5000, "macro": 50000, "mega": 100000},
        # A different taxonomy wearing REQ-020's name.
        {"small": 0, "medium": 1000, "large": 5000, "huge": 50000, "vast": 100000},
        "not a mapping",
    ],
)
def test_tier_boundaries_must_partition_the_follower_range(monkeypatch, bad):
    _with_value(monkeypatch, "account_tier_boundaries", bad)
    with pytest.raises(TierBoundariesNotSet):
        settings.get_account_tier_boundaries()


def test_tier_boundaries_are_read_when_an_operator_sets_them(monkeypatch):
    """The getter WORKS -- it just has nothing to read."""
    _with_value(
        monkeypatch,
        "account_tier_boundaries",
        {"nano": 0, "micro": 1000, "mid": 50000, "macro": 500000, "mega": 1000000},
    )
    assert settings.get_account_tier_boundaries() == {
        "nano": 0,
        "micro": 1000,
        "mid": 50000,
        "macro": 500000,
        "mega": 1000000,
    }
    # ...and clearing it restores the refusal. This used to re-read the file to
    # make that point, which worked only while the file was unset; injecting the
    # null asserts the getter's behaviour instead of the operator's state.
    _with_value(monkeypatch, "account_tier_boundaries", None)
    with pytest.raises(TierBoundariesNotSet):
        settings.get_account_tier_boundaries()


def test_an_empty_evidence_thresholds_map_is_a_legitimate_value():
    """
    `evidence_thresholds` ships `{}` and NOT null, deliberately, so it does not
    join the null-key inventory: `get_evidence_thresholds` returning an empty
    dict is an unchanged and correct contract. What fails closed is asking for a
    KPI's target that is not there.

    So the EMPTY case is injected rather than read off disk -- the operator
    populated all three KPIs on 2026-09-19, and a test that asserted the file
    was still `{}` was asserting that nobody had got round to it. Both states
    are checked here: whatever is on disk round-trips through the getter, and an
    empty map stays an empty map rather than becoming a refusal.
    """
    settings.load_invariants(refresh=True)
    on_disk = settings.load_invariants()["evidence_thresholds"]
    assert isinstance(on_disk, dict)
    assert settings.get_evidence_thresholds() == on_disk


@pytest.mark.parametrize(
    "kpi", ["percentile_rank", "composite_score", "breakout_rate"]
)
def test_every_kpis_precision_target_refuses_when_it_is_absent(monkeypatch, kpi):
    """
    Absent is not "any precision will do". Parameterised over
    `agents.hypotheses.KPI_VOCABULARY`'s three values, spelled out here rather
    than imported so the test states its own expectation.

    The empty map is injected: the operator set all three targets on 2026-09-19
    and this test used to reach the refusal by reading a file nobody had filled
    in. What it guards is the ENTRY failing closed, which is unchanged -- and it
    is still the live case, because a KPI added to the vocabulary tomorrow has
    no entry until somebody writes one.
    """
    _with_value(monkeypatch, "evidence_thresholds", {})
    with pytest.raises(EvidencePrecisionNotSet) as caught:
        settings.get_evidence_precision(kpi)
    assert kpi in str(caught.value)
    assert "config/invariants.yaml" in str(caught.value)


@pytest.mark.parametrize(
    "kpi", ["percentile_rank", "composite_score", "breakout_rate"]
)
def test_every_kpis_precision_target_resolves_as_the_operator_set_it(kpi):
    """
    The other direction, which only became checkable once they were set: every
    KPI the vocabulary names has a target the getter can return. A ratified
    number nothing can read is the same outage as an unset one.
    """
    settings.load_invariants(refresh=True)
    if not settings.get_evidence_thresholds():
        pytest.skip("no evidence_thresholds configured; the refusal test covers it")
    precision = settings.get_evidence_precision(kpi)
    assert precision is not None


@pytest.mark.parametrize(
    "entry",
    [
        # REQ-005's forbidden shape: a raw count where a precision target
        # belongs. This is the repurposing the key's comment records.
        25,
        {"credible_level": 0.9},
        {"target_halfwidth": 0.1},
        {"credible_level": 1.0, "target_halfwidth": 0.1},
        {"credible_level": 0.0, "target_halfwidth": 0.1},
        {"credible_level": 0.9, "target_halfwidth": 0.6},
        {"credible_level": 0.9, "target_halfwidth": 0.0},
    ],
)
def test_a_malformed_precision_target_is_refused(monkeypatch, entry):
    _with_value(monkeypatch, "evidence_thresholds", {"percentile_rank": entry})
    with pytest.raises(EvidencePrecisionNotSet):
        settings.get_evidence_precision("percentile_rank")


def test_a_well_formed_precision_target_is_read(monkeypatch):
    _with_value(
        monkeypatch,
        "evidence_thresholds",
        {"percentile_rank": {"credible_level": 0.9, "target_halfwidth": 0.1}},
    )
    assert settings.get_evidence_precision("percentile_rank") == (0.9, 0.1)
    # A DIFFERENT KPI in the same populated dict still refuses -- the entry is
    # what fails closed, not the dict.
    with pytest.raises(EvidencePrecisionNotSet):
        settings.get_evidence_precision("composite_score")


def test_the_learning_trigger_reads_absent_and_null_as_false(monkeypatch):
    """
    The one reader family where the missing value and the safe value coincide,
    matching `strategy_trigger_enabled` exactly. Raising here would buy nothing
    except a scheduler that cannot start.
    """
    # WHAT THE FILE SAYS IS THE OPERATOR'S BUSINESS. This used to assert the key
    # was False on disk, which was true while the trigger shipped off and became
    # false when the operator turned learning on (2026-09-19, weekly). The
    # property here is about how ABSENT and NULL are read, and neither of those
    # is the state of a file somebody has configured.
    settings.load_invariants(refresh=True)
    assert isinstance(settings.load_invariants()["learning_trigger_enabled"], bool)
    assert isinstance(settings.learning_trigger_enabled(), bool)

    for absent_or_null in ({}, {"learning_trigger_enabled": None}):
        monkeypatch.setattr(settings, "_cache", dict(absent_or_null))
        assert settings.learning_trigger_enabled() is False

    monkeypatch.setattr(settings, "_cache", {"learning_trigger_enabled": True})
    assert settings.learning_trigger_enabled() is True


# ---------------------------------------------------------------------------
# 3. The single-ACCESSOR scans: writes AND statistical reads
#
# WHY THIS SECTION IS STRONGER THAN tests/test_scorecard_writer.py's
# --------------------------------------------------------------------
# The next reader's instinct will be to "simplify" Rule R back to the
# precedent, because the precedent says the opposite in as many words:
#
#     Reading either table is legal everywhere; Phase 6's consumers do it
#     constantly, and a rule that forbade reading is a rule that gets routed
#     around.                       -- learning/scorecards.py, on REQ-007
#
# THAT SENTENCE IS CORRECT FOR REQ-007 AND MUST NOT BE CARRIED OVER HERE.
#
# REQ-007 restricts WHO WRITES. "No AgentDefinition other than Growth &
# Analytics has write access" is a claim about writers, so open reads cost it
# nothing and a read ban would have been pure friction routed around in a week.
#
# REQ-006 restricts HOW A BELIEF MAY BE READ. Its text is "no code path may
# read a playbook entry as a boolean", and a guarantee that binds only the
# sanctioned reader is not a guarantee.
#
# The concrete unguarded path, which is not hypothetical -- it is what a
# reasonable person builds next: a later agent-context builder runs its own
# `SELECT posterior_prob, status FROM playbook`, gets a bare float, and writes
# `if row.posterior_prob:`. A posterior of exactly 0.0 -- a real, valid,
# strongly held belief that the attribute does NOT work -- is falsy in Python
# and reads as "no belief at all". The belief inverts silently, and every test
# of `learning.playbook` stays green, because the accessor was never involved.
#
# `PlaybookEntry` prevents that only for callers who go through it. Rule R is
# what makes going through it the only option. This project has hit the
# second-access-path class of failure twice already (Phase 5's agent_scorecards
# near-miss; the `publish/` package no scan covered), and 06-RESEARCH asked for
# "one enforced writer, ONE ENFORCED READER, both scanned" from the start.
#
# WHAT RULE R DELIBERATELY DOES NOT COVER
# -----------------------------------------
# `SELECT count(*) FROM playbook` and `SELECT id FROM posteriors`. Existence
# and cardinality cannot misread a belief, and 06-04's rollback proof counts
# both tables. The rule targets the HAZARD REQ-006 names, not the table's name
# -- a rule that flags everything is not a rule, it is a thing people turn off.
# `test_rule_r_leaves_counts_and_ids_alone` pins that limit so nobody widens it
# by accident while "tightening" the scan.
# ---------------------------------------------------------------------------

import ast  # noqa: E402

from tests.test_permission_discipline import (  # noqa: E402
    NON_PRODUCTION_DIRS,
    PRODUCTION_PACKAGES,
    REPO_ROOT,
    production_files,
    top_level_python_dirs,
)
from tests.test_scorecard_writer import (  # noqa: E402
    _call_name,
    _normalize,
    _prose_ids,
)

#: The two tables Phase 6 governs. RESTATED here, never imported from the
#: modules under test: a scan that takes its list of forbidden things FROM the
#: thing it is scanning can be disarmed by editing the thing it is scanning
#: (tests/test_scorecard_writer.py:88-95, this project's own reasoning).
GOVERNED_TABLES = ("playbook", "posteriors")

#: table -> the ONE module allowed to write it and to read its statistics.
ACCESSORS = {
    "playbook": "learning/playbook.py",
    "posteriors": "learning/posteriors.py",
}

#: The columns that ARE a belief. Reading any of them outside an accessor is how
#: a bare float reaches a caller who can misread it. Restated, not imported.
STATISTICAL_COLUMNS = (
    "posterior_prob",
    "ci_low",
    "ci_high",
    "n_obs",
    "alpha",
    "beta",
    "prior_source",
    "prior_alpha",
    "prior_beta",
    "evidence_source",
)

_TABLE_ALTERNATION = "|".join(GOVERNED_TABLES)

_WRITE_RE = re.compile(
    rf"\b(?:insert\s+into|update|delete\s+from|truncate(?:\s+table)?)\s+"
    rf"(?:only\s+)?(?:public\.)?[\"']?(?:{_TABLE_ALTERNATION})\b"
)

#: A governed table in a FROM or JOIN position -- i.e. actually being READ, as
#: opposed to being named in passing.
_FROM_RE = re.compile(
    rf"\b(?:from|join)\s+(?:only\s+)?(?:public\.)?[\"']?"
    rf"(?:{_TABLE_ALTERNATION})\b"
)

_COLUMN_RE = re.compile(rf"\b(?:{'|'.join(STATISTICAL_COLUMNS)})\b")

#: `SELECT *` -- which returns every statistical column without naming any.
#: Written so `select count(*)` does NOT match: what follows `select ` is the
#: only thing distinguishing a star-select from an aggregate.
_STAR_RE = re.compile(r"\bselect\s+(?:[a-z_]+\.)?\*")


def guarded_table_access(tree, source: str) -> list[tuple[str, str]]:
    """
    Every governed ACCESS this module contains, as (rule, evidence).

    Three rules. W and D are `tests/test_scorecard_writer.py`'s, unchanged in
    shape; R is the REQ-006 addition the precedent deliberately does not have.

      Rule W  a non-prose string constant matching
              `(insert into|update|delete from|truncate) <governed table>`.

      Rule D  an `execute`/`executemany` call whose SQL argument is not a single
              plain string literal, in a module that mentions a governed table.
              Composed SQL cannot be read by W or R at all, and "cannot be
              scanned" has to land in the same branch as "violates" -- the
              fail-closed-by-inheritance argument `publish/guard.PlatformUnknown`
              already makes.

      Rule R  a non-prose string constant that puts a governed table in a
              FROM/JOIN position AND either names a statistical column or
              selects `*`.

    Prose -- docstrings plus `raise`/`assert` text -- is exempt under W and R via
    `_prose_ids`, IMPORTED UNCHANGED from the precedent, so a module may NAME
    these tables and columns in order to explain the rule. A scan whose only fix
    is "stop explaining the rule" is a scan that deletes the rule.

    Takes the source text as well as the tree so the synthetic-module tests
    below can run the REAL function over a string that was never on disk.
    """
    found: list[tuple[str, str]] = []
    prose = _prose_ids(tree)

    for node in ast.walk(tree):
        if (
            not isinstance(node, ast.Constant)
            or not isinstance(node.value, str)
            or id(node) in prose
        ):
            continue
        text = _normalize(node.value)
        if _WRITE_RE.search(text):
            found.append(("W", f"line {node.lineno}: {text[:120]}"))
        if _FROM_RE.search(text) and (
            _COLUMN_RE.search(text) or _STAR_RE.search(text)
        ):
            found.append(("R", f"line {node.lineno}: {text[:120]}"))

    if any(table in source for table in GOVERNED_TABLES):
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if _call_name(node) not in ("execute", "executemany"):
                continue
            if not node.args:
                continue
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                continue
            found.append(
                ("D", f"line {node.lineno}: composed SQL ({type(first).__name__})")
            )

    return found


def _relative(path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def test_only_the_two_accessors_touch_the_governed_tables():
    """
    The claim no functional test can make: something about code nobody has
    written yet. 06-02 through 06-05 are four plausible homes for a second
    `INSERT INTO posteriors` or a raw `SELECT posterior_prob`.
    """
    offenders: list[str] = []
    for path in production_files():
        relative = _relative(path)
        if relative in ACCESSORS.values():
            continue
        source = path.read_text(encoding="utf-8")
        for rule, evidence in guarded_table_access(
            ast.parse(source, filename=str(path)), source
        ):
            offenders.append(f"{relative}: [rule {rule}] {evidence}")

    assert not offenders, (
        "governed access to playbook/posteriors outside "
        + ", ".join(sorted(ACCESSORS.values()))
        + ": "
        + "; ".join(offenders)
        + ". REQ-006 binds READS as well as writes -- 'no code path may read a "
        "playbook entry as a boolean' -- so a bare posterior_prob reaching a "
        "caller is the violation, not merely a second writer. If a later plan "
        "genuinely needs a new statistical read, the fix is a new function in "
        "the accessor module, never an exclusion added here."
    )


def test_the_accessors_themselves_would_be_flagged_if_they_were_scanned():
    """
    Non-vacuity for the exclusion above, which is the whole scan's load-bearing
    line -- and it must hold for BOTH rules, not just for writes.

    If the statistical reads ever moved out of `learning/playbook.py` (behind a
    helper, into a sibling, through an ORM), the exclusion would go on shielding
    a module that is no longer the accessor while the scan stayed green. That
    failure is silent in every other test in this section.
    """
    for table, relative in ACCESSORS.items():
        path = REPO_ROOT / relative
        source = path.read_text(encoding="utf-8")
        hits = guarded_table_access(ast.parse(source, filename=str(path)), source)
        rules = {rule for rule, _ in hits}
        assert "W" in rules, (
            f"{relative} contains no scannable WRITE to {table}; either the "
            f"writes moved -- in which case the exclusion shields a module that "
            f"is not the chokepoint -- or the SQL is composed. Found: {hits}"
        )
        assert "R" in rules, (
            f"{relative} contains no scannable STATISTICAL READ of {table}. "
            f"Rule R's exclusion for this module then protects nothing, and a "
            f"second reader elsewhere would be the only one the scan sees. "
            f"Found: {hits}"
        )
        assert any(
            table in evidence for rule, evidence in hits if rule in ("W", "R")
        ), f"{relative} is excluded for {table} but never names it in SQL"


@pytest.mark.parametrize(
    "source",
    [
        'conn.execute("INSERT INTO playbook (scope) VALUES (%s)", (s,))',
        'conn.execute("UPDATE posteriors SET alpha = %s WHERE id = %s", (a, i))',
        'conn.execute("DELETE FROM playbook WHERE id = %s", (i,))',
        'conn.execute("TRUNCATE posteriors")',
        '_SQL = """insert into\n    posteriors\n    (scope)\n    values (%s)"""',
        'conn.execute(\'INSERT INTO public."playbook" (scope) VALUES (%s)\', (s,))',
        'conn.execute(\n    "INSERT INTO playbook "\n'
        '    "(scope, hypothesis) VALUES (%s, %s)",\n    (s, h),\n)',
    ],
)
def test_rule_w_catches_a_real_write(source: str):
    """
    A scanner that has never caught anything is the most convincing kind of
    vacuous test: green, fast, and proving nothing. Every case runs the REAL
    function over a synthetic in-memory module.
    """
    hits = guarded_table_access(ast.parse(source), source)
    assert any(rule == "W" for rule, _ in hits), f"the scan missed {source!r}"


def test_rule_d_catches_a_write_it_cannot_read():
    source = (
        'TABLE = "posteriors"\n'
        "def go(conn, s):\n"
        '    conn.execute("INSERT INTO " + TABLE + " (scope) VALUES (%s)", (s,))\n'
    )
    hits = guarded_table_access(ast.parse(source), source)
    assert [rule for rule, _ in hits] == ["D"], hits


@pytest.mark.parametrize(
    "source",
    [
        # An explicit column list -- the exact shape the docstring warns about.
        'conn.execute("SELECT posterior_prob, status FROM playbook WHERE id = %s", (i,))',
        # SELECT *, which returns every statistical column without naming one.
        'conn.execute("SELECT * FROM posteriors WHERE scope = %s", (s,))',
        'conn.execute("SELECT p.* FROM playbook p WHERE p.scope = %s", (s,))',
        # A JOIN that pulls a belief out sideways.
        'conn.execute("SELECT s.id, b.posterior_prob FROM strategies s '
        'JOIN playbook b ON b.scope = s.level")',
        # Schema-qualified and quoted, which a psql copy-paste produces.
        'conn.execute(\'SELECT n_obs FROM public."posteriors"\')',
        # Beta parameters: the belief in its rawest form.
        'conn.execute("SELECT alpha, beta FROM posteriors WHERE attribute = %s", (a,))',
        # Provenance is guarded too -- reading it away from the belief is how a
        # competitor-seeded row gets re-labelled somewhere else.
        'conn.execute("SELECT prior_source FROM posteriors")',
        'conn.execute("SELECT evidence_source, ci_low, ci_high FROM playbook")',
        # Adjacent-literal concatenation, folded by Python into one Constant.
        'conn.execute(\n    "SELECT posterior_prob "\n    "FROM playbook",\n)',
    ],
)
def test_rule_r_catches_a_statistical_read(source: str):
    hits = guarded_table_access(ast.parse(source), source)
    assert any(rule == "R" for rule, _ in hits), f"Rule R missed {source!r}"


@pytest.mark.parametrize(
    "source",
    [
        # THE DELIBERATE LIMIT. 06-04's rollback proof counts both tables.
        'conn.execute("SELECT count(*) FROM playbook")',
        'conn.execute("SELECT count(*) FROM posteriors WHERE scope = %s", (s,))',
        'conn.execute("SELECT id FROM posteriors WHERE attribute = %s", (a,))',
        'conn.execute("SELECT id, scope, hypothesis FROM playbook ORDER BY id")',
        'conn.execute("SELECT count(*) FROM playbook WHERE status = \'validated\'")',
        # A statistical column name on a table that is not governed.
        'conn.execute("SELECT alpha, beta FROM experiments")',
        # The table named in passing, not read.
        'LABEL = "the playbook is where beliefs live"',
    ],
)
def test_rule_r_leaves_counts_and_ids_alone(source: str):
    """
    The other direction, and it matters as much. A cardinality or an id cannot
    misread a belief; the hazard REQ-006 names is a bare float reaching a caller
    who writes `if row.posterior_prob:`. A rule that flagged every mention would
    be a rule the next plan routes around, and then nothing is enforced at all.
    """
    hits = [rule for rule, _ in guarded_table_access(ast.parse(source), source)]
    assert "R" not in hits, f"Rule R over-fired on {source!r}: {hits}"


def test_prose_that_names_a_read_in_order_to_forbid_it_is_not_a_read():
    """
    The prose delimitation as a direct assertion over a synthetic module, so it
    fails on its PRIMARY assertion when `_prose_ids` is removed rather than only
    via a non-vacuity guard.
    """
    source = (
        '"""Nothing outside this module may SELECT posterior_prob FROM '
        'playbook."""\n'
        "def refuse():\n"
        '    raise RuntimeError("an INSERT INTO posteriors here would be a '
        'second writer")\n'
    )
    assert _FROM_RE.search(_normalize(source)) and _COLUMN_RE.search(
        _normalize(source)
    ), "the fixture no longer contains a read-shaped mention"
    assert guarded_table_access(ast.parse(source), source) == []


def test_the_scan_states_its_own_expectations_rather_than_importing_them():
    """
    A scan that takes its forbidden list FROM the thing it scans is disarmed by
    editing the thing it scans -- the precedent's own reasoning, made structural
    here rather than left as a comment.

    Asserted over this file's AST: the three scan constants must be assigned
    from LITERALS only. An `ACCESSORS = learning.playbook.WHATEVER` or a
    `STATISTICAL_COLUMNS = tuple(PlaybookEntry.__annotations__)` would be a scan
    whose teeth are filed down by the next edit to the module under test.
    """
    tree = ast.parse(pathlib.Path(__file__).read_text(encoding="utf-8"))
    checked = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if not isinstance(target, ast.Name):
                continue
            if target.id not in (
                "GOVERNED_TABLES",
                "ACCESSORS",
                "STATISTICAL_COLUMNS",
            ):
                continue
            checked.add(target.id)
            for child in ast.walk(node.value):
                assert not isinstance(child, (ast.Name, ast.Attribute, ast.Call)), (
                    f"{target.id} is built from {ast.dump(child)[:60]}; it must "
                    f"be a literal, or the scan can be disarmed by editing the "
                    f"module it scans"
                )
    assert checked == {"GOVERNED_TABLES", "ACCESSORS", "STATISTICAL_COLUMNS"}


def test_the_scan_scope_is_derived_from_disk_and_drift_checked():
    """
    Scope from `PRODUCTION_PACKAGES`, which is itself checked against the disk.

    A hand-maintained file list has silently stopped covering a package twice in
    this project (`publish/`, then `metrics/`), so this section walks the same
    discovery every other scan does AND re-asserts the disk equality from its
    own file -- a scan whose scope guard lives only somewhere else is a scan
    whose scope can be narrowed by editing somewhere else.
    """
    discovered = top_level_python_dirs(REPO_ROOT)
    assert discovered - (
        set(PRODUCTION_PACKAGES) | {"tests"} | set(NON_PRODUCTION_DIRS)
    ) == set(), (
        "a Python package on disk is outside every scan in this repository"
    )
    scanned = {_relative(path) for path in production_files()}
    for relative in ACCESSORS.values():
        assert relative in scanned, (
            f"{relative} is excluded from the scan but is not even in its "
            f"scope; the exclusion would then shield nothing and the "
            f"non-vacuity test above would be checking a file nobody walks"
        )
    assert "orchestrator/stages/learning_stage.py" in scanned, (
        "the learning pipeline's stage bodies are the most plausible home for "
        "a second read path and must be inside the scan"
    )
