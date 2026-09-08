"""
`strategy.frequency`'s business logic (D-64, D-63.2, Criterion 4, Criterion 6,
F-2), independent of any dashboard wiring -- Plan 09-05.

F-2's arithmetic, proven live rather than assumed: `REFUSED_VOLUMES` and
`SATISFIABLE_VOLUMES` below are COMPUTED at collection time from
`strategy.allocator.exploration_share` against `resolve_exploration_floor()`'s
live value, never read off a `{1, 2, 3, 7}` literal. If the operator ever
changes `exploration_floor` in `config/invariants.yaml`, this module's own
expectations move with it -- a test that hardcoded the set would go on
"passing" against a floor it was never checking.

Every parametrized assertion below has a non-vacuity floor in front of it,
per this phase's own established discipline (`tests/test_dashboard_
performance.py`'s module docstring): the seeded channel and the live floor
are confirmed to be what the test assumes before anything is asserted about a
refusal or an acceptance.
"""

from __future__ import annotations

import pytest

from orchestrator.stages.strategy_stage import resolve_exploration_floor
from strategy.allocator import EXPLORATION_FLOOR_BAND, exploration_share
from strategy.cascade import MAX_POSTS_PER_WEEK
from strategy.frequency import (
    FREQUENCY_OVERRIDE_TABLE,
    HUMAN_DIRECTED,
    FrequencyOverride,
    FrequencyOverrideReasonRequired,
    FrequencyOverrideUnsatisfiable,
    resolve_effective_frequency,
    set_frequency_override,
)

# ---------------------------------------------------------------------------
# The live computation F-2 requires -- never a {1, 2, 3, 7} literal.
# ---------------------------------------------------------------------------

FLOOR = resolve_exploration_floor()
_ALL_VOLUMES = tuple(range(1, MAX_POSTS_PER_WEEK + 1))
REFUSED_VOLUMES = tuple(
    n for n in _ALL_VOLUMES if exploration_share(n, FLOOR) > EXPLORATION_FLOOR_BAND[1]
)
SATISFIABLE_VOLUMES = tuple(n for n in _ALL_VOLUMES if n not in REFUSED_VOLUMES)


def test_the_live_floor_is_what_this_module_assumes_it_is():
    """
    Non-vacuity floor for every parametrized test below: if the operator has
    changed `exploration_floor` since 09-CONTEXT was written, this fails LOUD
    here rather than every other test in this module silently checking
    against a different set than the one F-2 documents.
    """
    assert FLOOR == 0.15, (
        f"config/invariants.yaml's exploration_floor is {FLOOR!r}, not the "
        f"0.15 09-CONTEXT.md's F-2 was measured against. REFUSED_VOLUMES "
        f"below is still computed live and still correct for whatever the "
        f"floor actually is -- but this module's own docstring claims about "
        f"F-2's specific numbers (1, 2, 3, 7) need re-checking against the "
        f"new floor."
    )


def test_the_refused_set_is_computed_live_and_equals_f2s_set_at_todays_floor():
    """
    The set this module will parametrize over, checked against F-2's own
    claim -- a live computation that happened to match {1, 2, 3, 7} by
    coincidence would be indistinguishable from a hardcoded one without this.
    """
    assert REFUSED_VOLUMES == (1, 2, 3, 7)
    assert SATISFIABLE_VOLUMES == tuple(
        n for n in _ALL_VOLUMES if n not in (1, 2, 3, 7)
    )
    # Every refused volume's share really is above the band -- the fact
    # `set_frequency_override` is refusing on, not merely membership in a set.
    for n in REFUSED_VOLUMES:
        assert exploration_share(n, FLOOR) > EXPLORATION_FLOOR_BAND[1]
    for n in SATISFIABLE_VOLUMES:
        assert exploration_share(n, FLOOR) <= EXPLORATION_FLOOR_BAND[1]


# ---------------------------------------------------------------------------
# Seeding -- copied from tests/test_dashboard_graduation.py's convention.
# ---------------------------------------------------------------------------


def _seed_asset(conn, slug="freq-plan-asset"):
    return conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) RETURNING id",
        (slug, "Frequency Plan Asset", "active"),
    ).fetchone()[0]


def _seed_channel(conn, asset_id, *, handle="@freq_plan_test", platform="instagram"):
    return conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (asset_id, platform, handle, "active"),
    ).fetchone()[0]


@pytest.fixture()
def channel(clean_b5_tables):
    """A fresh asset and channel, no override rows, per test."""
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    channel_id = _seed_channel(conn, asset_id)
    return conn, channel_id


def _override_count(conn, channel_id) -> int:
    return conn.execute(
        f"SELECT count(*) FROM {FREQUENCY_OVERRIDE_TABLE} "  # noqa: S608
        "WHERE channel_id = %s",
        (channel_id,),
    ).fetchone()[0]


# ---------------------------------------------------------------------------
# Criterion 6 -- unsatisfiable volumes refused at entry, naming the arithmetic
# (-k unsatisfiable_volumes)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("posts_per_week", REFUSED_VOLUMES)
def test_unsatisfiable_volumes_are_refused_before_any_write(channel, posts_per_week):
    conn, channel_id = channel
    share = exploration_share(posts_per_week, FLOOR)
    # Non-vacuity floor: prove the refusal is about to fire for the right
    # reason before asserting it fired at all.
    assert share > EXPLORATION_FLOOR_BAND[1]
    assert _override_count(conn, channel_id) == 0

    with pytest.raises(FrequencyOverrideUnsatisfiable) as caught:
        set_frequency_override(
            conn,
            channel_id,
            posts_per_week=posts_per_week,
            reason="testing the unsatisfiable-volume refusal",
            author="test",
        )

    message = str(caught.value)
    assert f"{share:.1%}" in message, message
    assert "15%" in message and "25%" in message, message
    assert _override_count(conn, channel_id) == 0, (
        "a refused request must not write a row"
    )


def test_unsatisfiable_volumes_refusal_for_seven_names_a_req_012_decision_never_unsupported(
    channel,
):
    """
    F-2's exact instruction: 7 posts/week is daily posting, and the refusal
    must read as a REQ-012 band decision nobody has made -- NOT as "daily
    posting is unsupported". 09-06 asserts the string "unsupported" never
    appears in the dashboard's rendering of this refusal; this is the source
    text that assertion depends on.
    """
    conn, channel_id = channel
    assert 7 in REFUSED_VOLUMES, "the live computation no longer refuses 7 -- the floor moved"

    with pytest.raises(FrequencyOverrideUnsatisfiable) as caught:
        set_frequency_override(
            conn, channel_id, posts_per_week=7, reason="testing the daily-posting refusal",
            author="test",
        )

    message = str(caught.value)
    assert "unsupported" not in message.lower(), message
    assert "daily posting" in message.lower(), message
    assert "REQ-012" in message, message
    assert "14.3%" in message and "28.6%" in message, message


@pytest.mark.parametrize("posts_per_week", SATISFIABLE_VOLUMES)
def test_unsatisfiable_volumes_check_leaves_satisfiable_volumes_accepted(
    channel, posts_per_week
):
    conn, channel_id = channel
    share = exploration_share(posts_per_week, FLOOR)
    # Non-vacuity floor: this volume really is inside the band before we
    # assert the call that depends on that fact succeeded.
    assert share <= EXPLORATION_FLOOR_BAND[1]
    assert _override_count(conn, channel_id) == 0

    override_id = set_frequency_override(
        conn,
        channel_id,
        posts_per_week=posts_per_week,
        reason="testing satisfiable-volume acceptance",
        author="test",
    )

    assert _override_count(conn, channel_id) == 1
    row = conn.execute(
        f"SELECT posts_per_week, provenance, channel_id "  # noqa: S608
        f"FROM {FREQUENCY_OVERRIDE_TABLE} WHERE id = %s",
        (override_id,),
    ).fetchone()
    assert row == (posts_per_week, HUMAN_DIRECTED, channel_id)


def test_out_of_range_posts_per_week_is_a_plain_value_error_not_the_other_two(channel):
    """
    Range violations are distinguishable from the arithmetic refusal and the
    reason refusal (the plan's own instruction for Task 1) -- neither of the
    two named exceptions fires for a value that is not even in 1..21.
    """
    conn, channel_id = channel
    for bad_value in (0, -1, MAX_POSTS_PER_WEEK + 1):
        with pytest.raises(ValueError) as caught:
            set_frequency_override(
                conn, channel_id, posts_per_week=bad_value,
                reason="testing range refusal", author="test",
            )
        assert not isinstance(caught.value, FrequencyOverrideUnsatisfiable)
        assert not isinstance(caught.value, FrequencyOverrideReasonRequired)
    assert _override_count(conn, channel_id) == 0


# ---------------------------------------------------------------------------
# Criterion 4 -- a missing or blank reason is refused (-k requires_reason)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_reason", [None, "", "   ", "\t\n "])
@pytest.mark.parametrize("posts_per_week", (SATISFIABLE_VOLUMES[0], SATISFIABLE_VOLUMES[-1], 7))
def test_requires_reason_refuses_missing_or_blank(channel, posts_per_week, bad_reason):
    """
    The reason refusal fires for EVERY posts_per_week value, including the
    satisfiable ones -- a caller cannot skip stating why by picking a volume
    that would otherwise succeed.
    """
    conn, channel_id = channel
    assert _override_count(conn, channel_id) == 0

    with pytest.raises(FrequencyOverrideReasonRequired):
        set_frequency_override(
            conn, channel_id, posts_per_week=posts_per_week, reason=bad_reason,
            author="test",
        )

    assert _override_count(conn, channel_id) == 0, (
        "a reasonless request must not write a row, satisfiable volume or not"
    )


def test_a_real_reason_at_a_satisfiable_volume_is_accepted(channel):
    """The positive control the refusal tests above assume exists."""
    conn, channel_id = channel
    posts_per_week = SATISFIABLE_VOLUMES[0]
    override_id = set_frequency_override(
        conn, channel_id, posts_per_week=posts_per_week,
        reason="operator requested a slower cadence while testing", author="test",
    )
    assert override_id is not None
    assert _override_count(conn, channel_id) == 1


# ---------------------------------------------------------------------------
# resolve_effective_frequency -- most recent override, or None
# (-k resolve_effective)
# ---------------------------------------------------------------------------


def test_resolve_effective_frequency_returns_none_when_unoverridden(channel):
    conn, channel_id = channel
    assert _override_count(conn, channel_id) == 0
    assert resolve_effective_frequency(conn, channel_id=channel_id) is None


def test_resolve_effective_frequency_returns_the_single_override(channel):
    conn, channel_id = channel
    posts_per_week = SATISFIABLE_VOLUMES[0]
    override_id = set_frequency_override(
        conn, channel_id, posts_per_week=posts_per_week,
        reason="the one override this test sets", author="test",
    )

    result = resolve_effective_frequency(conn, channel_id=channel_id)

    assert isinstance(result, FrequencyOverride)
    assert result.id == override_id
    assert result.channel_id == channel_id
    assert result.posts_per_week == posts_per_week
    assert result.reason == "the one override this test sets"
    assert result.author == "test"
    assert result.created_at is not None


# ---------------------------------------------------------------------------
# D-64 -- supersession is kept, never overwritten (-k supersession)
# ---------------------------------------------------------------------------


def test_resolve_effective_frequency_returns_the_second_override_after_a_supersession(
    channel,
):
    conn, channel_id = channel
    first_volume, second_volume = SATISFIABLE_VOLUMES[0], SATISFIABLE_VOLUMES[-1]
    assert first_volume != second_volume, "need two distinct volumes to prove supersession"

    first_id = set_frequency_override(
        conn, channel_id, posts_per_week=first_volume,
        reason="the first override, later superseded", author="test",
    )
    second_id = set_frequency_override(
        conn, channel_id, posts_per_week=second_volume,
        reason="the second override, superseding the first", author="test",
    )
    assert second_id != first_id

    result = resolve_effective_frequency(conn, channel_id=channel_id)

    assert result.id == second_id
    assert result.posts_per_week == second_volume
    assert result.reason == "the second override, superseding the first"


def test_supersession_is_kept_not_overwritten_both_rows_remain(channel):
    """
    D-64's own words: "why is this channel at N" stays answerable after the
    third change. Proven directly against the table, independent of
    `resolve_effective_frequency`'s own read -- a bug in the read must not be
    able to hide a bug in the write, or vice versa.
    """
    conn, channel_id = channel
    first_volume, second_volume = SATISFIABLE_VOLUMES[0], SATISFIABLE_VOLUMES[-1]

    first_id = set_frequency_override(
        conn, channel_id, posts_per_week=first_volume,
        reason="first reason, must survive the second write", author="test",
    )
    second_id = set_frequency_override(
        conn, channel_id, posts_per_week=second_volume,
        reason="second reason", author="test",
    )

    assert _override_count(conn, channel_id) == 2, (
        "a second override must ADD a row, never UPDATE the first"
    )
    rows = {
        row[0]: (row[1], row[2])
        for row in conn.execute(
            f"SELECT id, posts_per_week, reason "  # noqa: S608
            f"FROM {FREQUENCY_OVERRIDE_TABLE} WHERE channel_id = %s ORDER BY id",
            (channel_id,),
        ).fetchall()
    }
    assert rows[first_id] == (
        first_volume, "first reason, must survive the second write",
    )
    assert rows[second_id] == (second_volume, "second reason")
