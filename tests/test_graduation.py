"""
REQ-028's autonomy gate, and the one rule the schema states in its own comment.

`channels.autonomy_level` has existed since migration 002, unpopulated, with a
comment naming Phase 7 as the owner of its vocabulary and its transitions. That
comment also states the rule these tests exist to pin:

    Whatever reads it must treat an unrecognised value as the GATED state,
    never as unattended -- the unsafe direction must not be the default.

That is a fail-closed requirement, and this project has already paid once for a
permissive default (T-06-15, where a missing key read as a pass). So the tests
below are deliberately weighted toward the ABSENT and MALFORMED inputs rather
than the happy path: `'unattended'` returning `"unattended"` is one test, and
everything else is about the six ways a column can fail to say that.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import pathlib

import psycopg
import pytest

from config import settings
from config.settings import (
    AutonomyGraduationThresholds,
    AutonomyGraduationThresholdsNotSet,
    get_autonomy_graduation_thresholds,
)
from ops.graduation import (
    DEMOTED_BY_REJECTION,
    DEMOTED_BY_SAFETY_GATE,
    GATED,
    LEVELS,
    UNATTENDED,
    autonomy_level_for,
    channel_cycle_history,
    demote,
    evaluate_promotion,
    promote,
    review_channel,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
MIGRATION_017 = REPO_ROOT / "db" / "migrations" / "017_autonomy_level.sql"

#: The constraint migration 017 adds. Named here so the tests that lift it and
#: the tests that assert it exists cannot drift apart.
CHECK_CONSTRAINT = "channels_autonomy_level_check"


def _seed_asset(conn, slug="graduation-asset", name="Graduation Asset"):
    return conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) RETURNING id",
        (slug, name, "active"),
    ).fetchone()[0]


def _seed_channel(conn, autonomy_level, *, status="active"):
    asset_id = _seed_asset(conn)
    return conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status, autonomy_level) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (asset_id, "instagram", "@grad_ig", status, autonomy_level),
    ).fetchone()[0]


@contextlib.contextmanager
def _without_the_check_constraint(conn):
    """
    Run the body with migration 017's CHECK lifted, then roll it back.

    THIS IS NOT A WORKAROUND FOR AN INCONVENIENT CONSTRAINT -- it is how the
    reader gets tested against the configuration PRODUCTION IS ACTUALLY IN.
    Production sits at migration 013 (CLAUDE.md), so `channels_autonomy_level_
    check` does not exist there and `autonomy_level_for` is the only thing
    standing between a malformed value and an unattended publish. Asserting the
    reader's fail-closed behaviour therefore REQUIRES a table that can hold a
    malformed value; a test that could only insert legal values would be
    testing the constraint twice and the reader never.

    Postgres DDL is transactional, so the rollback restores the constraint
    exactly. `psycopg.Rollback` is caught by the `conn.transaction()` block it
    targets and does not propagate; an assertion failure inside the body rolls
    back the same way and DOES propagate, which is what keeps a failing test
    visible.
    """
    with conn.transaction():
        # Spelled out rather than interpolated from `CHECK_CONSTRAINT`: an
        # f-string in a query is the habit `test_permission_discipline.py`
        # forbids in `db/`, and a test file is a poor place to teach the
        # exception. `test_the_constraint_is_the_one_the_migration_names` is
        # what keeps this literal and the constant in step.
        conn.execute(
            "ALTER TABLE channels DROP CONSTRAINT IF EXISTS "
            "channels_autonomy_level_check"
        )
        yield
        raise psycopg.Rollback


def test_null_reads_as_gated(clean_b5_tables):
    """
    The state every channel ships in today.

    Every row in production is NULL right now, so this is not an edge case --
    it is the ONLY case until an operator raises one deliberately. Reading NULL
    as unattended would auto-publish every channel in the system on the first
    run after this module lands.
    """
    conn = clean_b5_tables
    channel_id = _seed_channel(conn, None)
    assert autonomy_level_for(conn, channel_id) == GATED


def test_unattended_is_the_only_value_that_unlocks(clean_b5_tables):
    """The one input that may skip the operator. Exact match, nothing else."""
    conn = clean_b5_tables
    channel_id = _seed_channel(conn, "unattended")
    assert autonomy_level_for(conn, channel_id) == UNATTENDED


def test_gated_reads_as_gated(clean_b5_tables):
    conn = clean_b5_tables
    channel_id = _seed_channel(conn, "gated")
    assert autonomy_level_for(conn, channel_id) == GATED


@pytest.mark.parametrize(
    "stored",
    [
        "",
        "   ",
        "UNATTENDED",
        "Unattended",
        " unattended",
        "unattended ",
        "unattended;",
        "semi-auto",
        "auto",
        "full",
        "true",
        "1",
        "unatended",
        "gated_but_not_really",
    ],
)
def test_every_unrecognised_value_reads_as_gated(clean_b5_tables, stored):
    """
    The schema comment's rule, enumerated rather than asserted once.

    Case variants and whitespace-padded forms are in this list on purpose. A
    reader written as `value != "gated"` would pass a happy-path test and then
    treat `'UNATTENDED'` as unrecognised-therefore-gated (correct by accident)
    while treating `'Gated'` as unrecognised-therefore-gated (correct), but a
    reader written as `value.lower().strip() == "unattended"` would treat
    `' unattended '` as UNLOCKED -- which is the direction that publishes
    without asking. Exact match against the canonical vocabulary is the only
    form that is safe in both directions, so the near-misses are what pin it.

    Migration 017's CHECK now refuses to STORE any of these, which is a second
    layer rather than a replacement for this one -- and the constraint is lifted
    for the body below precisely so this test keeps measuring the READER. See
    `_without_the_check_constraint`: production is at migration 013, so on the
    live database the reader is still the only enforcement there is.
    """
    conn = clean_b5_tables
    with _without_the_check_constraint(conn):
        channel_id = _seed_channel(conn, stored)
        assert autonomy_level_for(conn, channel_id) == GATED


def test_a_missing_channel_reads_as_gated_and_does_not_raise(clean_b5_tables):
    """
    Never raises -- the plan's word, and the safe direction.

    A channel id with no row is a programming error somewhere upstream, but the
    answer to "may this publish without asking?" for a channel that does not
    exist is still no. Raising here would turn a lookup miss into a 500 on the
    dashboard's queue render, where the honest rendering is "this one is gated".
    """
    conn = clean_b5_tables
    assert autonomy_level_for(conn, 987654321) == GATED


def test_the_gate_is_read_per_channel_not_per_asset(clean_b5_tables):
    """
    D-58: graduation is PER-CHANNEL.

    Two channels on one asset, one raised and one not. If this function ever
    resolved through the asset, the gated channel would inherit its sibling's
    autonomy -- which is exactly the blast-radius mistake D-58's per-channel
    wording exists to prevent (raise Instagram at 1,885 followers before
    Facebook at 35,000).
    """
    conn = clean_b5_tables
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) RETURNING id",
        ("two-channel", "Two Channel", "active"),
    ).fetchone()[0]
    raised = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status, autonomy_level) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (asset_id, "instagram", "@small", "active", "unattended"),
    ).fetchone()[0]
    still_gated = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status, autonomy_level) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (asset_id, "facebook", "@big", "active", None),
    ).fetchone()[0]

    assert autonomy_level_for(conn, raised) == UNATTENDED
    assert autonomy_level_for(conn, still_gated) == GATED


def test_the_vocabulary_constants_are_the_two_the_schema_names(clean_b5_tables):
    """
    Pins the vocabulary itself, so a later plan widening it has to come here.

    07-02 owns promotion/demotion and may add levels. This assertion is what
    makes that an explicit edit rather than a silent widening -- and it is the
    place to re-read the fail-closed rule while doing it.
    """
    assert GATED == "gated"
    assert UNATTENDED == "unattended"
    assert LEVELS == (GATED, UNATTENDED)


# ---------------------------------------------------------------------------
# Migration 017 -- the database now refuses what the reader already distrusted
# ---------------------------------------------------------------------------


def test_the_constraint_is_the_one_the_migration_names():
    """
    Pins the constraint name this module lifts to the one 017 actually creates.

    Without this, `_without_the_check_constraint` could silently become a no-op
    the day the migration renames it -- `DROP CONSTRAINT IF EXISTS` on a name
    that does not exist succeeds quietly, and every malformed-value test above
    would then start failing for a reason that has nothing to do with the
    reader.
    """
    sql = MIGRATION_017.read_text(encoding="utf-8")
    assert CHECK_CONSTRAINT in sql
    assert "channels_autonomy_level_check" == CHECK_CONSTRAINT


@pytest.mark.parametrize(
    "stored",
    ["", "   ", "UNATTENDED", "Unattended", " unattended", "auto", "full", "1"],
)
def test_the_check_constraint_rejects_every_value_outside_the_vocabulary(
    clean_b5_tables, stored
):
    """
    The storage half of the two-layer rule.

    The reader already resolves all of these to `gated`, so nothing here
    publishes without asking either way. What the constraint adds is that the
    typo becomes VISIBLE: fail-closed reading means a hand-typed
    `'Unattended'` produces no error and no publish, and the operator concludes
    the graduation machinery is broken rather than that they mistyped.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "INSERT INTO channels (asset_id, platform, handle, status, "
            "autonomy_level) VALUES (%s, %s, %s, %s, %s)",
            (asset_id, "instagram", "@bad", "active", stored),
        )


def test_the_check_constraint_still_permits_null(clean_b5_tables):
    """
    NOT NULL was deliberately not added -- see 017's header.

    Every row in production is NULL today, and the reader's NULL branch is the
    fail-closed default that matters most. A constraint that made NULL
    impossible would leave that branch with nothing real to test against.
    """
    conn = clean_b5_tables
    channel_id = _seed_channel(conn, None)
    stored = conn.execute(
        "SELECT autonomy_level FROM channels WHERE id = %s", (channel_id,)
    ).fetchone()[0]
    assert stored is None
    assert autonomy_level_for(conn, channel_id) == GATED


@pytest.mark.parametrize("stored", [GATED, UNATTENDED])
def test_the_check_constraint_permits_both_vocabulary_values(clean_b5_tables, stored):
    """Over-blocking is its own failure: the legal values must still store."""
    conn = clean_b5_tables
    channel_id = _seed_channel(conn, stored)
    assert (
        conn.execute(
            "SELECT autonomy_level FROM channels WHERE id = %s", (channel_id,)
        ).fetchone()[0]
        == stored
    )


def test_a_channel_inserted_without_naming_the_column_lands_gated(clean_b5_tables):
    """
    017's DEFAULT. Not a behaviour change -- NULL and 'gated' both read as
    gated -- but the most common way to create a channel now RECORDS the safe
    state instead of leaving a reader to infer it. The unsafe direction has to
    be typed out by hand.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (asset_id, "facebook", "@defaulted", "active"),
    ).fetchone()[0]
    assert (
        conn.execute(
            "SELECT autonomy_level FROM channels WHERE id = %s", (channel_id,)
        ).fetchone()[0]
        == GATED
    )


def test_the_migrations_backfill_statement_fills_a_null_row(clean_b5_tables):
    """
    017's UPDATE, run against a real NULL row rather than read as prose.

    The statement is extracted from the migration FILE, so a future edit that
    changes what it backfills to fails here. Asserting on the file's text alone
    would prove only that a string is present.
    """
    conn = clean_b5_tables
    channel_id = _seed_channel(conn, None)

    backfill = [
        line.strip()
        for line in MIGRATION_017.read_text(encoding="utf-8").splitlines()
        if line.strip().startswith("UPDATE channels SET autonomy_level")
    ]
    assert len(backfill) == 1, (
        f"expected exactly one backfill statement in 017, found {backfill}"
    )
    conn.execute(backfill[0])

    assert (
        conn.execute(
            "SELECT autonomy_level FROM channels WHERE id = %s", (channel_id,)
        ).fetchone()[0]
        == GATED
    )


# ---------------------------------------------------------------------------
# REQ-008 -- the bar lives in invariants.yaml and ships unset
# ---------------------------------------------------------------------------


@pytest.fixture()
def thresholds(monkeypatch):
    """
    Inject a graduation bar for one test, without touching invariants.yaml.

    The real file ships all three keys null and MUST keep shipping them null
    (`test_the_shipped_file_sets_no_graduation_bar` is the guard on that), so
    every promotion test needs an injected bar. Patching the parsed cache rather
    than the file on disk is deliberate: a test that wrote to
    `config/invariants.yaml` would be doing the exact thing REQ-008 denies, and
    it would leave the repository's governance file dirty if it failed midway.
    """

    def _set(min_cycles=3, pass_rate_threshold=0.8, approval_rate_threshold=0.8):
        parsed = dict(settings.load_invariants())
        parsed["autonomy_graduation"] = {
            "min_cycles": min_cycles,
            "pass_rate_threshold": pass_rate_threshold,
            "approval_rate_threshold": approval_rate_threshold,
        }
        monkeypatch.setattr(settings, "_cache", parsed)
        return get_autonomy_graduation_thresholds()

    return _set


def test_the_graduation_bar_is_set_whole_or_not_at_all():
    """
    THE OPERATOR SET THE BAR, which the test this replaces said they would.

    It used to assert every value was null, and the reasoning was sound at the
    time: the system had published ONE post, there was no cohort to calibrate a
    pass rate against, and writing a plausible 0.9/0.9/10 would have invented a
    governance constant from nothing for later work to cite as settled. Its own
    docstring named the exit: "if a future operator sets these deliberately they
    will also delete this test, which is the point: it has to be an explicit
    act." That act happened on 2026-09-19.

    WHAT IS STILL WORTH GUARDING is the block's SHAPE, and it is the sharper
    half. `get_autonomy_graduation_thresholds` fails closed on a wholly-null
    block, and the tests below prove it fails closed when any ONE value is null
    too -- so a half-filled block is refused rather than half-applied. This
    asserts the file is on one side of that line or the other, never straddling
    it, and that each number is in a range where it can actually be met: a
    rate outside 0..1 is unreachable, and `min_cycles` below 1 is no bar at all.

    The VALUES are deliberately not pinned. Restating 40/0.85/0.9 here would
    make the test a shadow copy of the governance file, so the next operator
    edit would read as a test failure and get argued with instead of applied --
    and REQ-028's bar is exactly the number an operator should be free to raise
    after watching a cohort.
    """
    block = settings.load_invariants(refresh=True).get("autonomy_graduation")
    assert isinstance(block, dict), "the autonomy_graduation block must exist"
    assert set(block) == {
        "min_cycles",
        "pass_rate_threshold",
        "approval_rate_threshold",
    }

    values = list(block.values())
    assert all(v is None for v in values) or all(v is not None for v in values), (
        f"the graduation bar is half-set, which the getter refuses rather than "
        f"half-applies: {block}"
    )
    if block["min_cycles"] is None:
        return

    assert int(block["min_cycles"]) >= 1, "a bar of zero cycles is not a bar"
    for key in ("pass_rate_threshold", "approval_rate_threshold"):
        rate = float(block[key])
        assert 0.0 < rate <= 1.0, f"{key} outside (0, 1] can never be met: {rate}"


def test_the_getter_raises_when_the_whole_block_is_null(monkeypatch):
    """Fail-closed: an unset bar is not a bar of zero."""
    parsed = dict(settings.load_invariants())
    parsed["autonomy_graduation"] = None
    monkeypatch.setattr(settings, "_cache", parsed)

    with pytest.raises(AutonomyGraduationThresholdsNotSet) as excinfo:
        get_autonomy_graduation_thresholds()
    assert "fail-closed" in str(excinfo.value)


@pytest.mark.parametrize(
    "absent",
    ["min_cycles", "pass_rate_threshold", "approval_rate_threshold"],
)
def test_the_getter_raises_when_any_single_key_is_null(monkeypatch, absent):
    """
    Each key alone, because a partial block is the dangerous shape.

    A cycle count with no rate floors promotes on volume alone; a rate floor
    with no cycle count promotes on a single lucky post. Neither is REQ-028, and
    a getter that filled in the missing one with a default would ship exactly
    the invented constant this project forbids.
    """
    parsed = dict(settings.load_invariants())
    parsed["autonomy_graduation"] = {
        "min_cycles": 5,
        "pass_rate_threshold": 0.9,
        "approval_rate_threshold": 0.9,
    }
    parsed["autonomy_graduation"][absent] = None
    monkeypatch.setattr(settings, "_cache", parsed)

    with pytest.raises(AutonomyGraduationThresholdsNotSet) as excinfo:
        get_autonomy_graduation_thresholds()
    assert absent in str(excinfo.value)


@pytest.mark.parametrize(
    "block",
    [
        {"min_cycles": 0, "pass_rate_threshold": 0.9, "approval_rate_threshold": 0.9},
        {"min_cycles": -3, "pass_rate_threshold": 0.9, "approval_rate_threshold": 0.9},
        {"min_cycles": 5, "pass_rate_threshold": 0.0, "approval_rate_threshold": 0.9},
        {"min_cycles": 5, "pass_rate_threshold": 1.5, "approval_rate_threshold": 0.9},
        {"min_cycles": 5, "pass_rate_threshold": 0.9, "approval_rate_threshold": -0.1},
        {"min_cycles": 5, "pass_rate_threshold": 0.9, "approval_rate_threshold": 2.0},
    ],
)
def test_the_getter_refuses_a_bar_nothing_can_fail_or_nothing_can_pass(
    monkeypatch, block
):
    """
    A window of zero cycles, or a rate floor outside (0, 1].

    Both are ways of writing a threshold that is not a threshold, and the zero
    cases are the ones that matter: `min_cycles: 0` promotes on no evidence at
    all and `pass_rate_threshold: 0.0` is cleared by a channel that failed every
    gate it ever ran.
    """
    parsed = dict(settings.load_invariants())
    parsed["autonomy_graduation"] = block
    monkeypatch.setattr(settings, "_cache", parsed)

    with pytest.raises(AutonomyGraduationThresholdsNotSet):
        get_autonomy_graduation_thresholds()


def test_the_getter_returns_the_three_numbers_together(thresholds):
    """One frozen object, on `get_spend_cap`'s precedent -- read as a set."""
    bar = thresholds(min_cycles=7, pass_rate_threshold=0.9, approval_rate_threshold=0.75)
    assert bar == AutonomyGraduationThresholds(
        min_cycles=7, pass_rate_threshold=0.9, approval_rate_threshold=0.75
    )
    # Frozen, so nothing downstream can adjust a governance number in place on
    # its way to the comparison.
    with pytest.raises(dataclasses.FrozenInstanceError):
        bar.min_cycles = 1  # type: ignore[misc]


# ---------------------------------------------------------------------------
# REQ-028's slow direction -- a channel earning autonomy
# ---------------------------------------------------------------------------


def _seed_cycle(
    conn,
    asset_id,
    channel_id,
    *,
    gates_passed=True,
    approved=True,
    reached=True,
):
    """
    One cycle: a decided approval, a selected variant with gate verdicts, and
    (when it published) a `publications` row on this channel.

    `reached=False` models a channel the item never landed on -- the payload was
    refused for it, or the account was unconfigured. Those cycles belong to the
    OTHER channel's history, not this one, which is what makes two siblings on
    one asset genuinely distinguishable.
    """
    from tests.conftest import passing_qa_verdicts

    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, %s, %s) RETURNING id",
        (asset_id, "image", "published"),
    ).fetchone()[0]

    verdicts = (
        passing_qa_verdicts()
        if gates_passed
        else passing_qa_verdicts(safety={"passed": False, "skipped": False, "detail": {}})
    )
    conn.execute(
        "INSERT INTO content_variants "
        "(content_item_id, label, asset_path, caption_text, qa_json, is_selected) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (item_id, "v1", "/tmp/x.jpg", "caption", json.dumps(verdicts), True),
    )
    conn.execute(
        "INSERT INTO approvals (content_item_id, decision, decided_at, decided_via) "
        "VALUES (%s, %s, now(), %s)",
        (item_id, "approved" if approved else "rejected", "telegram"),
    )
    if approved and reached:
        conn.execute(
            "INSERT INTO publications "
            "(content_item_id, channel_id, idempotency_key, status, published_at) "
            "VALUES (%s, %s, %s, %s, now())",
            (item_id, channel_id, f"{item_id}:{channel_id}", "published"),
        )
    return item_id


@pytest.fixture()
def channel(clean_b5_tables):
    """One gated channel with an asset behind it, and no history."""
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status, autonomy_level) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (asset_id, "instagram", "@grad_ig", "active", GATED),
    ).fetchone()[0]
    return conn, asset_id, channel_id


def test_a_channel_that_clears_both_floors_for_the_full_window_is_promoted(
    channel, thresholds
):
    """REQ-028's promotion clause, driven through the threshold as written."""
    conn, asset_id, channel_id = channel
    thresholds(min_cycles=5, pass_rate_threshold=0.8, approval_rate_threshold=0.8)
    for _ in range(5):
        _seed_cycle(conn, asset_id, channel_id)

    assert evaluate_promotion(conn, channel_id) is True
    assert review_channel(conn, channel_id) is True
    assert autonomy_level_for(conn, channel_id) == UNATTENDED


def test_a_channel_one_cycle_short_of_the_window_is_not_promoted(channel, thresholds):
    """
    Four perfect cycles against a five-cycle bar.

    Not "nearly enough". REQ-005's discipline, applied to a governance decision:
    below the window there is not enough evidence to have an opinion, and the
    opinion this would be forming is "publish to a live brand page without
    asking".
    """
    conn, asset_id, channel_id = channel
    thresholds(min_cycles=5, pass_rate_threshold=0.8, approval_rate_threshold=0.8)
    for _ in range(4):
        _seed_cycle(conn, asset_id, channel_id)

    assert evaluate_promotion(conn, channel_id) is False
    assert review_channel(conn, channel_id) is False
    assert autonomy_level_for(conn, channel_id) == GATED


def test_a_channel_with_no_history_at_all_is_not_promoted(channel, thresholds):
    """The state every channel is in today. Zero cycles is zero evidence."""
    conn, _asset_id, channel_id = channel
    thresholds(min_cycles=3, pass_rate_threshold=0.8, approval_rate_threshold=0.8)
    assert channel_cycle_history(conn, channel_id, limit=3) == []
    assert evaluate_promotion(conn, channel_id) is False


def test_clearing_only_the_pass_rate_floor_does_not_promote(channel, thresholds):
    """
    Every gate passed; the operator kept saying no.

    A channel producing technically-valid posts nobody wants. `and`, not `or` --
    and this is the half a promotion rule is most likely to lose, because the
    gate verdicts are the number that is easy to query.
    """
    conn, asset_id, channel_id = channel
    thresholds(min_cycles=4, pass_rate_threshold=0.75, approval_rate_threshold=0.75)
    for _ in range(2):
        _seed_cycle(conn, asset_id, channel_id, approved=True)
    for _ in range(2):
        _seed_cycle(conn, asset_id, channel_id, approved=False)

    history = channel_cycle_history(conn, channel_id, limit=4)
    assert all(cycle["gates_passed"] for cycle in history)
    assert sum(1 for cycle in history if cycle["approved"]) == 2

    assert evaluate_promotion(conn, channel_id) is False
    assert autonomy_level_for(conn, channel_id) == GATED


def test_clearing_only_the_approval_rate_floor_does_not_promote(channel, thresholds):
    """The operator approved everything; half of it failed its gates."""
    conn, asset_id, channel_id = channel
    thresholds(min_cycles=4, pass_rate_threshold=0.75, approval_rate_threshold=0.75)
    for _ in range(2):
        _seed_cycle(conn, asset_id, channel_id, gates_passed=True)
    for _ in range(2):
        _seed_cycle(conn, asset_id, channel_id, gates_passed=False)

    history = channel_cycle_history(conn, channel_id, limit=4)
    assert all(cycle["approved"] for cycle in history)
    assert sum(1 for cycle in history if cycle["gates_passed"]) == 2

    assert evaluate_promotion(conn, channel_id) is False
    assert autonomy_level_for(conn, channel_id) == GATED


def test_the_approval_rate_floor_is_not_vacuous(channel, thresholds):
    """
    The one that proves the second floor can actually fail.

    Every `publications` row exists because a human approved the item, so a
    history built from publications ALONE would report an approval rate of 1.0
    forever and this floor would be a gate nothing can fail -- green, and
    asserting nothing. Rejections are what make it real, so this test asserts a
    rejection is IN the window and that it is what blocks promotion.
    """
    conn, asset_id, channel_id = channel
    thresholds(min_cycles=3, pass_rate_threshold=0.5, approval_rate_threshold=0.9)
    _seed_cycle(conn, asset_id, channel_id, approved=True)
    _seed_cycle(conn, asset_id, channel_id, approved=True)
    _seed_cycle(conn, asset_id, channel_id, approved=False)

    history = channel_cycle_history(conn, channel_id, limit=3)
    assert len(history) == 3, "a rejection must appear in the window"
    assert [cycle["approved"] for cycle in history] == [False, True, True]
    assert evaluate_promotion(conn, channel_id) is False

    # ...and the same window WITHOUT the rejection clears, which is what makes
    # the assertion above a statement about the rejection rather than about the
    # window being short.
    thresholds(min_cycles=2, pass_rate_threshold=0.5, approval_rate_threshold=0.9)
    conn.execute(
        "UPDATE approvals SET decision = 'approved' WHERE decision = 'rejected'"
    )
    assert evaluate_promotion(conn, channel_id) is True


def test_the_history_is_trailing_and_most_recent_first(channel, thresholds):
    """
    ROLLING, per REQ-028's own word. Old cycles fall out of the window.

    A channel with a bad early record and a clean recent one must be able to
    promote, or the rule is "has never been bad" rather than "is good now".
    """
    conn, asset_id, channel_id = channel
    thresholds(min_cycles=3, pass_rate_threshold=0.9, approval_rate_threshold=0.9)
    for _ in range(3):
        _seed_cycle(conn, asset_id, channel_id, gates_passed=False, approved=False)
    recent = [_seed_cycle(conn, asset_id, channel_id) for _ in range(3)]

    history = channel_cycle_history(conn, channel_id, limit=3)
    assert [cycle["content_item_id"] for cycle in history] == list(reversed(recent))
    assert evaluate_promotion(conn, channel_id) is True


def test_a_siblings_publications_never_enter_this_channels_history(
    clean_b5_tables, thresholds
):
    """
    D-58, at the level where it actually bites.

    Two channels, one asset. Every post landed on the sibling and none on this
    one, so this channel has NO record of its own and must not inherit the
    sibling's. Promoting the quiet channel on the busy one's history is exactly
    the blast-radius mistake per-channel grain exists to prevent -- and the
    dangerous direction, because the untested channel is the one with 35,000
    followers in the operator's real roster.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    busy = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status, autonomy_level) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (asset_id, "instagram", "@small", "active", GATED),
    ).fetchone()[0]
    quiet = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status, autonomy_level) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (asset_id, "facebook", "@big", "active", GATED),
    ).fetchone()[0]

    thresholds(min_cycles=3, pass_rate_threshold=0.8, approval_rate_threshold=0.8)
    for _ in range(5):
        _seed_cycle(conn, asset_id, busy)

    assert evaluate_promotion(conn, busy) is True
    assert channel_cycle_history(conn, quiet, limit=3) == []
    assert evaluate_promotion(conn, quiet) is False

    review_channel(conn, busy)
    assert autonomy_level_for(conn, busy) == UNATTENDED
    assert autonomy_level_for(conn, quiet) == GATED


def test_a_shared_rejection_reaches_both_siblings(clean_b5_tables, thresholds):
    """
    The other half of the attribution rule, asserted rather than assumed.

    A rejection is per-ITEM -- the operator answers once for a post that was
    going to several channels -- so it counts against every channel on the
    asset. That is the SAME attribution `demote` uses, applied in the rewarding
    direction too. Using a strict rule for punishment and a lenient one for
    reward is how a gate becomes asymmetrically permissive.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    first = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status, autonomy_level) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (asset_id, "instagram", "@one", "active", GATED),
    ).fetchone()[0]
    second = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status, autonomy_level) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (asset_id, "facebook", "@two", "active", GATED),
    ).fetchone()[0]

    thresholds(min_cycles=1, pass_rate_threshold=0.5, approval_rate_threshold=0.9)
    _seed_cycle(conn, asset_id, first, approved=False)

    for channel_id in (first, second):
        history = channel_cycle_history(conn, channel_id, limit=1)
        assert [cycle["approved"] for cycle in history] == [False]
        assert evaluate_promotion(conn, channel_id) is False


def test_promotion_records_the_transition_in_the_event_log(channel, thresholds):
    """
    Repudiation mitigation. A channel that started publishing on its own with
    no trace of when or why is one nobody can be held to.
    """
    conn, asset_id, channel_id = channel
    thresholds(min_cycles=2, pass_rate_threshold=0.8, approval_rate_threshold=0.8)
    for _ in range(2):
        _seed_cycle(conn, asset_id, channel_id)

    review_channel(conn, channel_id)

    row = conn.execute(
        "SELECT detail FROM events WHERE category = 'graduation.promoted' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert row is not None, "a promotion with no event row is unauditable"
    detail = row[0]
    assert detail["channel_id"] == channel_id
    assert detail["from_level"] == GATED
    assert detail["to_level"] == UNATTENDED


def test_promote_against_an_unknown_channel_logs_and_does_not_raise(clean_b5_tables):
    """
    A write aimed at nothing changed nothing.

    Logged rather than raised, matching `autonomy_level_for`: a bookkeeping miss
    must not take down whatever sweep called it. The event is what makes the
    miss findable afterwards.
    """
    conn = clean_b5_tables
    promote(conn, 987654321)
    row = conn.execute(
        "SELECT detail FROM events WHERE category = 'graduation.unknown_channel' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert row is not None
    assert row[0]["attempted"] == "promote"


def test_evaluate_promotion_refuses_loudly_when_no_bar_is_configured(
    channel, monkeypatch
):
    """
    Fail-closed, and the exception is deliberate rather than a quiet False.

    The shipped state. A caller asking the QUESTION deserves to know the bar is
    missing -- silently answering "did not qualify" would make an unconfigured
    system indistinguishable from a configured one nobody has earned yet.
    """
    conn, asset_id, channel_id = channel
    parsed = dict(settings.load_invariants())
    parsed["autonomy_graduation"] = {
        "min_cycles": None,
        "pass_rate_threshold": None,
        "approval_rate_threshold": None,
    }
    monkeypatch.setattr(settings, "_cache", parsed)
    for _ in range(20):
        _seed_cycle(conn, asset_id, channel_id)

    with pytest.raises(AutonomyGraduationThresholdsNotSet):
        evaluate_promotion(conn, channel_id)


def test_review_channel_promotes_nothing_while_the_bar_is_unset(channel, monkeypatch):
    """
    The sweep's half of the same fact, and the one that matters in production.

    Twenty spotless cycles and the channel STILL does not move, because no
    operator has said what "good enough" is. This is the behaviour that ships.
    """
    conn, asset_id, channel_id = channel
    parsed = dict(settings.load_invariants())
    parsed["autonomy_graduation"] = None
    monkeypatch.setattr(settings, "_cache", parsed)
    for _ in range(20):
        _seed_cycle(conn, asset_id, channel_id)

    assert review_channel(conn, channel_id) is False
    assert autonomy_level_for(conn, channel_id) == GATED
    assert (
        conn.execute(
            "SELECT count(*) FROM events WHERE category = 'graduation.promoted'"
        ).fetchone()[0]
        == 0
    )


# ---------------------------------------------------------------------------
# REQ-028's fast direction -- a channel losing autonomy
# ---------------------------------------------------------------------------


def _last_demotion(conn, channel_id):
    """The most recent `graduation.demoted` detail for one channel, or None."""
    row = conn.execute(
        "SELECT detail FROM events WHERE category = 'graduation.demoted' "
        "AND (detail->>'channel_id')::bigint = %s ORDER BY id DESC LIMIT 1",
        (channel_id,),
    ).fetchone()
    return None if row is None else row[0]


def test_demote_pulls_an_unattended_channel_back_and_records_why(clean_b5_tables):
    """The transition REQ-028 exists to make possible."""
    conn = clean_b5_tables
    channel_id = _seed_channel(conn, UNATTENDED)

    demote(conn, channel_id, reason=DEMOTED_BY_SAFETY_GATE)

    assert autonomy_level_for(conn, channel_id) == GATED
    detail = _last_demotion(conn, channel_id)
    assert detail["from_level"] == UNATTENDED
    assert detail["to_level"] == GATED
    assert detail["reason"] == DEMOTED_BY_SAFETY_GATE
    assert detail["changed"] is True


def test_demote_is_idempotent_from_an_already_gated_channel(clean_b5_tables):
    """
    Callers demote whole channel SETS on a refusal path and must not have to
    check first. The event is written anyway: "the safety gate refused a post
    for this channel" is worth recording whether or not the level moved, and
    `changed` is what tells a reader which of the two happened.
    """
    conn = clean_b5_tables
    channel_id = _seed_channel(conn, GATED)

    demote(conn, channel_id, reason=DEMOTED_BY_REJECTION)
    demote(conn, channel_id, reason=DEMOTED_BY_REJECTION)

    assert autonomy_level_for(conn, channel_id) == GATED
    assert _last_demotion(conn, channel_id)["changed"] is False
    assert (
        conn.execute(
            "SELECT count(*) FROM events WHERE category = 'graduation.demoted'"
        ).fetchone()[0]
        == 2
    )


def test_demote_does_not_consult_the_threshold_bar(clean_b5_tables, monkeypatch):
    """
    The asymmetry, pinned.

    `evaluate_promotion` refuses to act when the operator has not set a bar --
    which is every day today. If demotion read the same config it would inherit
    that refusal, and a safety-gate failure would leave an unattended channel
    unattended for exactly as long as the thresholds stayed null. Fail-closed
    for promotion means "do nothing"; for demotion it means "do it anyway".
    """
    conn = clean_b5_tables
    parsed = dict(settings.load_invariants())
    parsed["autonomy_graduation"] = None
    monkeypatch.setattr(settings, "_cache", parsed)
    channel_id = _seed_channel(conn, UNATTENDED)

    demote(conn, channel_id, reason=DEMOTED_BY_SAFETY_GATE)
    assert autonomy_level_for(conn, channel_id) == GATED


@pytest.mark.parametrize("reason", ["", "   ", None])
def test_demote_refuses_an_unexplained_demotion(clean_b5_tables, reason):
    """
    The one input worth refusing. An operator who finds a channel gated with no
    account of why cannot act on it, and automated governance nobody can audit
    is the kind that gets switched off.
    """
    conn = clean_b5_tables
    channel_id = _seed_channel(conn, UNATTENDED)
    with pytest.raises(ValueError):
        demote(conn, channel_id, reason=reason)
    assert autonomy_level_for(conn, channel_id) == UNATTENDED


def test_demote_against_an_unknown_channel_logs_and_does_not_raise(clean_b5_tables):
    """
    Every caller is already on a path that is refusing something. A bookkeeping
    miss must not replace a clear refusal with a stack trace.
    """
    conn = clean_b5_tables
    demote(conn, 987654321, reason=DEMOTED_BY_SAFETY_GATE)
    row = conn.execute(
        "SELECT detail FROM events WHERE category = 'graduation.unknown_channel' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert row is not None
    assert row[0]["attempted"] == "demote"


# --- the safety gate, through the real submit path --------------------------


def _failing_safety_verdicts():
    """`safety` ran and refused. Every other gate passed."""
    from tests.conftest import passing_qa_verdicts

    return passing_qa_verdicts(
        safety={"passed": False, "skipped": False, "reason": "unsafe content"}
    )


def _failing_aesthetic_verdicts():
    """
    An AESTHETIC failure, with `safety` recorded exactly as `run_gates` leaves
    it when an earlier gate stops the chain: `passed: False, skipped: True`.

    This shape is the whole reason `_safety_gate_refused` checks `skipped`. Read
    on `passed` alone it is indistinguishable from a real safety refusal.
    """
    from tests.conftest import passing_qa_verdicts

    return passing_qa_verdicts(
        aesthetic={"passed": False, "skipped": False, "reason": "off-brand"},
        safety={
            "passed": False,
            "skipped": True,
            "reason": "not run: gate 'aesthetic' already failed",
        },
    )


@pytest.fixture()
def two_unattended_channels(clean_b5_tables, tmp_path):
    """
    One asset, TWO unattended channels, and a generated item on it.

    Both channels start unattended so the test can prove BOTH come back down.
    Demoting only the first would leave the second publishing without asking on
    the strength of a post that just failed safety.
    """
    from tests.conftest import seed_generated_item

    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    channel_ids = []
    for platform, handle in (("instagram", "@one"), ("facebook", "@two")):
        channel_id = conn.execute(
            "INSERT INTO channels (asset_id, platform, handle, status, "
            "autonomy_level) VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (asset_id, platform, handle, "active", UNATTENDED),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO accounts (channel_id, credential_ref, status) "
            "VALUES (%s, %s, %s)",
            (channel_id, "zernio-acct", "active"),
        )
        channel_ids.append(channel_id)

    asset_path = tmp_path / "variant.jpg"
    asset_path.write_bytes(b"\xff\xd8\xff\xe0not-really-a-jpeg")

    def _item(qa_json):
        item_id, _variant_id = seed_generated_item(
            conn, asset_id, asset_path=str(asset_path), qa_json=qa_json
        )
        return item_id

    return conn, asset_id, channel_ids, _item


def test_a_safety_gate_failure_demotes_every_targeted_channel(two_unattended_channels):
    """
    REQ-028's criterion-3 demotion direction, driven through the REAL submit
    path rather than by calling `demote` directly.

    Calling `demote` in a test proves the function works; driving
    `submit_variant` proves it is WIRED, which is the half a graduation
    implementation actually loses. The refusal is asserted in the same breath:
    demotion is an added side effect, never a replacement for the refusal.
    """
    from ops.submit import VariantGateFailed, submit_variant

    conn, _asset_id, channel_ids, item = two_unattended_channels
    content_item_id = item(_failing_safety_verdicts())

    with pytest.raises(VariantGateFailed):
        submit_variant(
            conn,
            content_item_id=content_item_id,
            channel_handles=["instagram:@one", "facebook:@two"],
            notifier=None,
        )

    for channel_id in channel_ids:
        assert autonomy_level_for(conn, channel_id) == GATED
        assert _last_demotion(conn, channel_id)["reason"] == DEMOTED_BY_SAFETY_GATE

    # And nothing published, which is the property that was already true and
    # must stay true -- a demotion that came at the cost of the refusal would be
    # a catastrophic trade.
    assert conn.execute("SELECT count(*) FROM publications").fetchone()[0] == 0


def test_a_non_safety_gate_failure_refuses_without_costing_autonomy(
    two_unattended_channels,
):
    """
    REQ-028 names ONE of the five gates. This is what that distinction buys.

    An aesthetic failure still refuses the publish -- `VariantGateFailed`, same
    as always -- but it does not pull the channel back. Counting the
    `skipped: True` safety verdict `run_gates` leaves behind would make every
    gate failure a safety failure and erase the distinction REQ-028 draws, and
    nothing publishes either way, so the cost of reading it narrowly is a
    demotion rather than a post.
    """
    from ops.submit import VariantGateFailed, submit_variant

    conn, _asset_id, channel_ids, item = two_unattended_channels
    content_item_id = item(_failing_aesthetic_verdicts())

    with pytest.raises(VariantGateFailed):
        submit_variant(
            conn,
            content_item_id=content_item_id,
            channel_handles=["instagram:@one", "facebook:@two"],
            notifier=None,
        )

    for channel_id in channel_ids:
        assert autonomy_level_for(conn, channel_id) == UNATTENDED
        assert _last_demotion(conn, channel_id) is None


def test_a_missing_gate_verdict_refuses_without_demoting(two_unattended_channels):
    """
    `VariantNotGated`, not `VariantGateFailed`: the gate never ran at all.

    "We did not get around to checking" is not a safety refusal, and the
    demotion hook must not fire on an exception it was never wired to. This is
    the negative control on the `except VariantGateFailed` clause specifically.
    """
    from ops.submit import VariantNotGated, submit_variant

    conn, _asset_id, channel_ids, item = two_unattended_channels
    verdicts = _failing_safety_verdicts()
    del verdicts["safety"]
    content_item_id = item(verdicts)

    with pytest.raises(VariantNotGated):
        submit_variant(
            conn,
            content_item_id=content_item_id,
            channel_handles=["instagram:@one"],
            notifier=None,
        )

    for channel_id in channel_ids:
        assert autonomy_level_for(conn, channel_id) == UNATTENDED


# --- the manual rejection, through the real approval path -------------------


def test_a_manual_rejection_demotes_every_channel_it_was_asked_about(
    two_unattended_channels,
):
    """
    REQ-028's other demotion trigger, driven through `approve_and_begin`.

    The operator rejected the ITEM, and they were being asked about both
    channels at once -- so both come down. A rejection is the strongest signal
    there is that a channel is not ready to publish unattended, because it is
    the human saying so directly rather than a gate inferring it.
    """
    from publish.orchestrator import ChannelTarget, NotApproved, approve_and_begin
    from tests.test_publish_idempotency import ApprovalNotifier

    conn, _asset_id, channel_ids, item = two_unattended_channels
    from tests.conftest import passing_qa_verdicts

    content_item_id = item(passing_qa_verdicts())
    channels = [
        ChannelTarget(channel_id=cid, platform=p, post_info={})
        for cid, p in zip(channel_ids, ("instagram", "facebook"))
    ]

    with pytest.raises(NotApproved):
        approve_and_begin(
            conn,
            content_item_id,
            channels,
            ApprovalNotifier(decision="reject"),
            max_polls=2,
        )

    for channel_id in channel_ids:
        assert autonomy_level_for(conn, channel_id) == GATED
        assert _last_demotion(conn, channel_id)["reason"] == DEMOTED_BY_REJECTION


def test_silence_is_not_a_rejection_and_demotes_nothing(two_unattended_channels):
    """
    The branch that must NOT demote, and the reason it is a separate test.

    An unanswered page leaves the approvals row PENDING rather than inventing a
    rejection -- that is `approve_and_begin`'s existing rule. Demoting on a
    timeout would let an operator's flat phone battery quietly gate the whole
    portfolio, and it would do so silently, since nothing about a timeout looks
    like a governance decision.
    """
    from publish.orchestrator import ChannelTarget, NotApproved, approve_and_begin
    from tests.conftest import passing_qa_verdicts
    from tests.test_publish_idempotency import ApprovalNotifier

    conn, _asset_id, channel_ids, item = two_unattended_channels
    content_item_id = item(passing_qa_verdicts())
    channels = [
        ChannelTarget(channel_id=cid, platform=p, post_info={})
        for cid, p in zip(channel_ids, ("instagram", "facebook"))
    ]

    with pytest.raises(NotApproved):
        approve_and_begin(
            conn,
            content_item_id,
            channels,
            ApprovalNotifier(decision=None),
            max_polls=1,
        )

    for channel_id in channel_ids:
        assert autonomy_level_for(conn, channel_id) == UNATTENDED
        assert _last_demotion(conn, channel_id) is None
    assert (
        conn.execute(
            "SELECT decision FROM approvals ORDER BY id DESC LIMIT 1"
        ).fetchone()[0]
        is None
    )
