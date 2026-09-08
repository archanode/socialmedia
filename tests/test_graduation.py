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

import pytest

from ops.graduation import GATED, UNATTENDED, autonomy_level_for


def _seed_channel(conn, autonomy_level, *, status="active"):
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) RETURNING id",
        ("graduation-asset", "Graduation Asset", "active"),
    ).fetchone()[0]
    return conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status, autonomy_level) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (asset_id, "instagram", "@grad_ig", status, autonomy_level),
    ).fetchone()[0]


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
    """
    conn = clean_b5_tables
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
