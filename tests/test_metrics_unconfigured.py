"""
Migration 026's third `metrics_state` -- 'unconfigured' -- and the alert-fatigue
path it closes.

THE DEFECT, in the collector's own words (the "RECORDED, NOT FIXED" comment
this pass finally fixes): `MetricsAccountNotConfigured` and
`ZernioNotConfigured` landed in `metrics.fetch_failed` with no state
transition, so `terminal_reported` stayed false and `check_metric_gaps`
re-derived `metrics.terminal_loss` from the row EVERY cycle -- up to ~94 days
of daily terminal-loss pages from one unset `credential_ref`.

The semantics under test mirror `sync_stalled`, not `unreadable`:
  * the operator is told ONCE, at the transition (`metrics.unconfigured`,
    subject'd on the CHANNEL -- the broken thing is the account, not a post);
  * the gap detector skips the row from the first report onward;
  * POLLING NEVER STOPS, and the state clears itself on the first fetch that
    gets through -- fixing the configuration is the entire repair.

Every publication is constructed; the failing "provider" is the contract fake
or the real `production_client_factory` refusing a channel with no account.
"""

from __future__ import annotations

import datetime as dt

from metrics import collector
from tests.test_metrics_collector import (
    NOW,
    NumericZernio,
    TransientlyBrokenZernio,
    metrics_state,
    seed_publication,
)


def test_a_missing_credential_ref_is_marked_once_not_paged_daily(clean_b5_tables):
    """
    The transition fires on the FIRST cycle and never again: the state guards
    it, exactly `_stall_pending`'s once-only shape. Before this fix the same
    configuration fact produced a `metrics.fetch_failed` event AND left the
    row eligible for a fresh terminal-loss derivation every single day.
    """
    conn = clean_b5_tables
    pub = seed_publication(
        conn,
        platform="instagram",
        credential_ref=None,  # no account row at all -> the factory refuses
        post_id="alive-but-unreadable-by-us",
        published_days_ago=1.0,
    )

    first = collector.collect_metrics(
        conn, collector.production_client_factory, now=NOW
    )
    assert first.unconfigured == 1
    assert first.failed == 1, "the reading was still not taken; failed counts it"
    kinds = [(f.kind, f.subject) for f in first.findings]
    assert len(first.findings) == 1 and kinds[0][0] == "metrics.unconfigured"

    state, reason, at, status = metrics_state(conn, pub)
    assert state == collector.METRICS_STATE_UNCONFIGURED
    assert "credential_ref" in reason, "the remedy must be quoted on the row"
    assert at is not None
    assert status == "published", "REQ-001: a metrics fact never edits status"

    # Days two and three: still asked (polling continues), never re-marked,
    # never re-paged.
    for day in (1, 2):
        cycle = collector.collect_metrics(
            conn,
            collector.production_client_factory,
            now=NOW + dt.timedelta(days=day),
        )
        assert cycle.unconfigured == 0
        assert cycle.findings == ()
        assert cycle.failed == 1, (
            "the publication must STILL be polled -- 'unconfigured' is not in "
            "COLLECTION_ENDING_STATES, because the fix is one operator UPDATE "
            "and polling is what notices it"
        )


def test_the_finding_names_the_channel_and_two_posts_share_one_page(
    clean_b5_tables,
):
    """
    The broken thing is the CHANNEL's account configuration; twenty posts on
    it are one fact. Each row still gets its own state (that is what silences
    the gap detector per publication) but the cycle raises ONE finding,
    subject'd on the channel id.
    """
    conn = clean_b5_tables
    first = seed_publication(
        conn,
        platform="instagram",
        credential_ref=None,
        post_id="post-one",
        published_days_ago=1.0,
    )
    channel_id = conn.execute(
        "SELECT channel_id FROM publications WHERE id = %s", (first,)
    ).fetchone()[0]
    item = conn.execute(
        "SELECT content_item_id FROM publications WHERE id = %s", (first,)
    ).fetchone()[0]
    asset_id = conn.execute(
        "SELECT asset_id FROM content_items WHERE id = %s", (item,)
    ).fetchone()[0]
    second_item = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'video', 'published') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    second = conn.execute(
        "INSERT INTO publications (content_item_id, channel_id, "
        "idempotency_key, platform_post_id, ai_disclosed, status, published_at) "
        "VALUES (%s, %s, %s, 'post-two', true, 'published', %s) RETURNING id",
        (second_item, channel_id, f"{second_item}:{channel_id}",
         NOW - dt.timedelta(days=1)),
    ).fetchone()[0]

    result = collector.collect_metrics(
        conn, collector.production_client_factory, now=NOW
    )
    assert result.unconfigured == 2, "both rows get the state"
    assert metrics_state(conn, first)[0] == collector.METRICS_STATE_UNCONFIGURED
    assert metrics_state(conn, second)[0] == collector.METRICS_STATE_UNCONFIGURED
    assert len(result.findings) == 1, "one channel, one page"
    assert result.findings[0].subject == str(channel_id)


def test_the_gap_detector_stops_deriving_terminal_loss_after_the_mark(
    clean_b5_tables,
):
    """
    THE ~94-DAYS-OF-PAGES PATH, closed. A matured publication with zero
    readings derives `metrics.terminal_loss` daily -- unless a state on the
    row says the operator has already been told why. `terminal_reported` is
    deliberately ANY-state (the migration-013 split), so 'unconfigured'
    inherits the skip with no gap-detector edit; this test is what notices if
    that coupling is ever narrowed to `collection_stopped`.
    """
    conn = clean_b5_tables
    pub = seed_publication(
        conn,
        platform="instagram",
        credential_ref=None,
        post_id="matured-no-metrics",
        published_days_ago=5.0,  # past instagram's 3-day window, 0 readings
    )

    before = collector.check_metric_gaps(conn, now=NOW)
    assert any(f.subject == str(pub) for f in before), (
        "control: without the mark, this row IS a terminal-loss derivation "
        "every cycle -- if it is not, the test is examining nothing"
    )

    collector.collect_metrics(conn, collector.production_client_factory, now=NOW)
    assert metrics_state(conn, pub)[0] == collector.METRICS_STATE_UNCONFIGURED

    after = collector.check_metric_gaps(conn, now=NOW + dt.timedelta(days=1))
    assert not any(f.subject == str(pub) for f in after), (
        "the gap detector re-derived a finding for a row whose state already "
        "says the operator was told -- the daily-page defect, back again"
    )


def test_the_state_clears_itself_when_the_configuration_returns(clean_b5_tables):
    """
    Self-clearing is what makes marking safe (the `_clear_sync_stalled`
    argument, one state over): the premise is "our configuration cannot reach
    the account", one answered call falsifies it, and a cleared row puts the
    gap detector straight back on watch. The repair is the operator's UPDATE;
    nothing here needed a human to also remember a re-arm.
    """
    conn = clean_b5_tables
    pub = seed_publication(
        conn,
        platform="instagram",
        credential_ref=None,
        post_id="soon-repaired",
        published_days_ago=1.0,
    )
    collector.collect_metrics(conn, collector.production_client_factory, now=NOW)
    assert metrics_state(conn, pub)[0] == collector.METRICS_STATE_UNCONFIGURED

    # The operator fixes the account; the next cycle's fetch gets through.
    channel_id = conn.execute(
        "SELECT channel_id FROM publications WHERE id = %s", (pub,)
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO accounts (channel_id, credential_ref, status) "
        "VALUES (%s, 'zernio-acct-repaired', 'active')",
        (channel_id,),
    )
    working = NumericZernio(platform="instagram")
    result = collector.collect_metrics(
        conn, lambda pub_: working, now=NOW + dt.timedelta(days=1)
    )
    assert result.collected == 1
    assert result.rows_written > 0
    assert metrics_state(conn, pub)[0] is None, (
        "a repaired configuration must clear the state on its own; a kept "
        "state hides this publication from gap detection for 90 days"
    )


def test_a_transient_platform_error_still_marks_nothing(clean_b5_tables):
    """
    The sibling guard, kept: a 502 is the provider having a minute, not a
    configuration fact, and typing it 'unconfigured' would silence the gap
    detector for a row whose collection is merely unlucky today. Every
    terminal-vs-transient fix in this module ships with this test shape
    (module comment's rule), and this one is no exception.
    """
    conn = clean_b5_tables
    pub = seed_publication(
        conn,
        platform="instagram",
        credential_ref="acct-fine",
        post_id="provider-having-a-minute",
        published_days_ago=1.0,
    )
    broken = TransientlyBrokenZernio(platform="instagram")
    result = collector.collect_metrics(conn, lambda pub_: broken, now=NOW)
    assert result.failed == 1
    assert result.unconfigured == 0
    assert result.findings == ()
    assert metrics_state(conn, pub)[0] is None


def test_unconfigured_is_not_a_collection_ending_state():
    """
    The vocabulary split, pinned the way `test_learning_maturation` pins it
    for `sync_stalled`: every state ends REPORTING, only the states where no
    future fetch can succeed end POLLING. Putting 'unconfigured' in the frozenset
    would turn a five-minute credential fix into permanent silence (REQ-016 makes
    the missed readings unrecoverable), because nothing would ever poll to notice
    the repair. 'withdrawn' (migration 030) IS collection-ending: the operator
    has asserted the post is deleted, so a fetch cannot land -- the opposite
    premise from 'unconfigured', where the post is alive and the fetch is what
    notices the fix.
    """
    assert (
        collector.METRICS_STATE_UNCONFIGURED
        not in collector.COLLECTION_ENDING_STATES
    )
    assert (
        collector.METRICS_STATE_SYNC_STALLED
        not in collector.COLLECTION_ENDING_STATES
    )
    assert collector.COLLECTION_ENDING_STATES == frozenset(
        {collector.METRICS_STATE_UNREADABLE, collector.METRICS_STATE_WITHDRAWN}
    )
