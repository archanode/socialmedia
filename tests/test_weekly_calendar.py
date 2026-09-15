"""
The weekly calendar tick: the throughput fix, proven on constructed strategies.

WHAT WAS BROKEN, in one sentence: the strategy pipeline fires MONTHLY and its
calendar stage plans exactly ONE week, so weeks two through four of every
month had no `content_items` at all -- the calendar was dark ~75% of the time,
quartering both output and the observation rate REQ-005's evidence thresholds
need. `run_weekly_calendar_tick` closes that; these tests prove it plans
consecutive weeks, never doubles a week, keeps REQ-012's exploration slots in
every week, and reads the strategy IN FORCE rather than whatever was written
last.

The exploration floor is supplied by monkeypatching the SAME resolver the
monthly stage uses -- `exploration_floor` is null on disk, and per the
collective disclosure `tests/test_strategy_cycle.py` counts across the suite:
NO CALENDAR HERE HAS EVER BEEN BUILT BY CODE THAT READ THE INVARIANT. The
patch-site census in that file names this one.
"""

from __future__ import annotations

import datetime as dt

import pytest

from agents.hypotheses import ChannelStrategyOutput
from orchestrator.stages import strategy_stage
from orchestrator.stages.strategy_stage import run_weekly_calendar_tick
from strategy import insert_strategy
from strategy.allocator import allocate_exploration_slots
from tests.seeded_strategy import channel_payload, seed_strategy_inputs

TEST_FLOOR = 0.20

#: A Wednesday, so `_next_week_start` lands on the following Monday.
WEDNESDAY = dt.datetime(2026, 9, 9, 12, 0, tzinfo=dt.timezone.utc)


@pytest.fixture()
def floor(monkeypatch):
    monkeypatch.setattr(
        strategy_stage, "resolve_exploration_floor", lambda: TEST_FLOOR
    )
    return TEST_FLOOR


def seed_channel_strategy(
    conn, *, posts_per_week: int = 4, status: str = "draft", seed=None
):
    """One cascade-shaped channel strategy with its copywriter tactic."""
    seed = seed or seed_strategy_inputs(conn, with_findings=False)
    strategy = insert_strategy(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        level="channel",
        output=ChannelStrategyOutput.model_validate(
            channel_payload(posts_per_week)
        ),
        created_by_agent="smm",
        evidence_refs=[1],
    )
    if status != "draft":
        conn.execute(
            "UPDATE strategies SET status = %s WHERE id = %s",
            (status, strategy.id),
        )
    conn.execute(
        "INSERT INTO tactics (strategy_id, owner_agent, target_kpi, "
        "mechanism, eval_window_days, status) "
        "VALUES (%s, 'copywriter', 'percentile_rank', "
        "'open on a question', 30, 'draft')",
        (strategy.id,),
    )
    return seed, strategy


def week_items(conn, asset_id: int, week_start: dt.datetime):
    return conn.execute(
        "SELECT id, is_exploration FROM content_items "
        " WHERE asset_id = %s AND planned_for >= %s AND planned_for < %s "
        " ORDER BY planned_for",
        (asset_id, week_start, week_start + dt.timedelta(days=7)),
    ).fetchall()


def test_two_consecutive_weeks_each_planned_once_with_exploration_slots(
    clean_b5_tables, floor
):
    """
    The core throughput claim: tick in week N plans week N+1, the tick in
    week N+1 plans week N+2, a re-run of either is a no-op reuse, and EVERY
    planned week carries its REQ-012 exploration slots -- the floor is a
    weekly quota, not a monthly one.
    """
    conn = clean_b5_tables
    seed, _ = seed_channel_strategy(conn, posts_per_week=4)

    first = run_weekly_calendar_tick(conn, now=WEDNESDAY)
    assert first["weeks_written"] == 1
    assert first["weeks_reused"] == 0
    week1 = dt.datetime.fromisoformat(first["week_start"])
    items1 = week_items(conn, seed.asset_id, week1)
    assert len(items1) == 4
    expected_exploring = allocate_exploration_slots(4, TEST_FLOOR)
    assert sum(1 for _, e in items1 if e) == expected_exploring >= 1

    # Same week again: reused, nothing doubled.
    again = run_weekly_calendar_tick(conn, now=WEDNESDAY)
    assert again["weeks_written"] == 0
    assert again["weeks_reused"] == 1
    assert len(week_items(conn, seed.asset_id, week1)) == 4

    # A week later: the NEXT week is planned, first week untouched.
    second = run_weekly_calendar_tick(
        conn, now=WEDNESDAY + dt.timedelta(days=7)
    )
    assert second["weeks_written"] == 1
    week2 = dt.datetime.fromisoformat(second["week_start"])
    assert week2 == week1 + dt.timedelta(days=7)
    items2 = week_items(conn, seed.asset_id, week2)
    assert len(items2) == 4
    assert sum(1 for _, e in items2 if e) == expected_exploring
    assert len(week_items(conn, seed.asset_id, week1)) == 4


def test_the_tick_reads_the_strategy_in_force_not_the_newest_draft(
    clean_b5_tables, floor
):
    """
    Task-3's contract on the tick path: an ACTIVE strategy governs even when
    a newer draft exists -- which is precisely what makes promotion a real
    actuator. The newest-draft fallback is bootstrap only.
    """
    conn = clean_b5_tables
    seed, active = seed_channel_strategy(conn, posts_per_week=3, status="active")
    _, draft = seed_channel_strategy(conn, posts_per_week=5, seed=seed)
    assert draft.id > active.id  # the draft is newer, and must NOT govern

    output = run_weekly_calendar_tick(conn, now=WEDNESDAY)
    record = output["by_channel"][str(seed.channel_id)]
    assert record["strategy_id"] == active.id
    assert record["strategy_status"] == "active"
    week = dt.datetime.fromisoformat(output["week_start"])
    assert len(week_items(conn, seed.asset_id, week)) == 3


def test_the_tick_falls_back_to_the_newest_draft_at_bootstrap(
    clean_b5_tables, floor
):
    conn = clean_b5_tables
    seed, draft = seed_channel_strategy(conn, posts_per_week=5, status="draft")
    output = run_weekly_calendar_tick(conn, now=WEDNESDAY)
    record = output["by_channel"][str(seed.channel_id)]
    assert record["strategy_id"] == draft.id
    assert record["strategy_status"] == "draft"
    week = dt.datetime.fromisoformat(output["week_start"])
    assert len(week_items(conn, seed.asset_id, week)) == 5


def test_a_channel_with_no_strategy_is_skipped_by_name_not_fatally(
    clean_b5_tables, floor
):
    """
    The tick's per-channel fail-open: one unconfigured channel is recorded
    and skipped; it must never keep every other channel dark for a week.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn, with_findings=False)
    output = run_weekly_calendar_tick(conn, now=WEDNESDAY)
    assert output["weeks_written"] == 0
    assert {
        "asset_id": seed.asset_id,
        "channel_id": seed.channel_id,
        "reason": "no_channel_strategy",
    } in output["skipped_channels"]


def test_a_channel_strategy_without_a_tactic_is_recorded_and_skipped(
    clean_b5_tables, floor
):
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn, with_findings=False)
    insert_strategy(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        level="channel",
        output=ChannelStrategyOutput.model_validate(channel_payload(4)),
        created_by_agent="smm",
        evidence_refs=[1],
    )
    output = run_weekly_calendar_tick(conn, now=WEDNESDAY)
    assert output["weeks_written"] == 0
    skipped = output["skipped_channels"]
    assert len(skipped) == 1
    assert skipped[0]["reason"] == "StrategyStageInputMissing"
    events = conn.execute(
        "SELECT count(*) FROM events "
        " WHERE category = 'strategy.weekly_calendar_channel_skipped'"
    ).fetchone()[0]
    assert events == 1


def test_the_frequency_override_binds_the_tick_exactly_as_it_binds_the_stage(
    clean_b5_tables, floor
):
    """
    Criterion 5's seam, on the shared machinery: the tick resolves the same
    override the monthly stage does, so an operator's weekly volume governs
    every planned week, not only the one the monthly run happened to plan.
    """
    from strategy.frequency import set_frequency_override

    conn = clean_b5_tables
    seed, strategy = seed_channel_strategy(conn, posts_per_week=10)
    set_frequency_override(
        conn,
        seed.channel_id,
        posts_per_week=4,
        reason="operator sized this channel down for launch",
        author="operator",
    )
    output = run_weekly_calendar_tick(conn, now=WEDNESDAY)
    record = output["by_channel"][str(seed.channel_id)]
    assert record["slots"] == 4
    assert record["cascade_posts_per_week"] == 10
    assert record["override_id"] is not None
    week = dt.datetime.fromisoformat(output["week_start"])
    assert len(week_items(conn, seed.asset_id, week)) == 4


# ---------------------------------------------------------------------------
# A retired strategy neither governs a week nor occupies one
# ---------------------------------------------------------------------------


def test_a_retired_strategy_does_not_govern_the_week(clean_b5_tables, floor):
    """
    REQ-023's `rolled_back` means "this must never take effect", and a whole
    week of posts planned from a retired strategy is the most literal way for
    it to take effect. The fallback read "the newest channel row of ANY
    status", so retiring word-match's gin-rummy strategies and leaving this
    alone would have had the tick plan a week of card-game posts for a word
    game days after the strategy saying so was pulled.
    """
    conn = clean_b5_tables
    seed, retired = seed_channel_strategy(conn, posts_per_week=4)
    conn.execute(
        "UPDATE strategies SET status = 'rolled_back' WHERE id = %s",
        (retired.id,),
    )

    out = run_weekly_calendar_tick(conn, now=WEDNESDAY)

    assert out["weeks_written"] == 0, (
        "a week was planned from a strategy somebody explicitly retired"
    )


def test_items_of_a_retired_strategy_do_not_occupy_the_week(
    clean_b5_tables, floor
):
    """
    THE DEADLOCK THIS BREAKS, found 2026-09-15. Word-match's contaminated
    strategies were retired and the cascade re-run clean -- and the calendar
    stage then reported `weeks_reused: 2, weeks_written: 0`, because six items
    built from the RETIRED strategies still filled the week. The corrected
    strategies got no calendar at all: a channel with nothing to publish,
    produced by the guard that exists to stop a channel publishing twice.
    """
    conn = clean_b5_tables
    seed, old = seed_channel_strategy(conn, posts_per_week=4)

    first = run_weekly_calendar_tick(conn, now=WEDNESDAY)
    assert first["weeks_written"] == 1

    # Re-running with the strategy still standing is a no-op -- the control,
    # without which the assertion below proves nothing about retirement.
    assert run_weekly_calendar_tick(conn, now=WEDNESDAY)["weeks_written"] == 0

    conn.execute(
        "UPDATE strategies SET status = 'rolled_back' WHERE id = %s",
        (old.id,),
    )
    seed_channel_strategy(conn, posts_per_week=4, seed=seed)

    out = run_weekly_calendar_tick(conn, now=WEDNESDAY)

    assert out["weeks_written"] == 1, (
        "the replacement strategy got no calendar: the retired strategy's "
        "items are still holding the week"
    )


def test_an_ordinary_failed_item_DOES_still_occupy_the_week(
    clean_b5_tables, floor
):
    """
    The guard is not weakened -- only narrowed to the deliberate human act of
    retirement. An item that merely failed still counts, because its strategy
    still stands and the week it belongs to was still designed; re-planning
    over it is exactly the doubling this function exists to prevent.
    """
    conn = clean_b5_tables
    seed, strategy = seed_channel_strategy(conn, posts_per_week=4)
    assert run_weekly_calendar_tick(conn, now=WEDNESDAY)["weeks_written"] == 1

    conn.execute(
        "UPDATE content_items SET status = 'gate_failed' WHERE asset_id = %s",
        (seed.asset_id,),
    )

    out = run_weekly_calendar_tick(conn, now=WEDNESDAY)

    assert out["weeks_written"] == 0
