"""
The 2026-09-11 health-roster additions.

Six new checks, one discipline: each reads ROWS (publications, approvals,
link_clicks, metrics_timeseries, events written by OTHER jobs), never the
checked job's own bookkeeping, and each returns [] on an empty database so a
fresh install -- and `test_a_healthy_system_produces_no_findings_and_pages_
nobody` -- stays quiet.
"""

from __future__ import annotations

import pytest

from connectors.fakes.fake_notification import FakeNotificationPort
from db.client import log_event
from ops import health


def kinds(findings):
    return sorted(f.kind for f in findings)


# ---------------------------------------------------------------------------
# Seeding helpers -- the minimum §B5 chain a publication row needs
# ---------------------------------------------------------------------------


def _seed_publication(conn, *, published_hours_ago: float, with_link: bool = True):
    """One published post. Returns (publication_id, content_uuid)."""
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, status) "
        "VALUES ('healthtest', 'Health Test', 'active') RETURNING id"
    ).fetchone()[0]
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, 'facebook', 'healthtest', 'active') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    item_id, item_uuid = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image', 'published') RETURNING id, uuid",
        (asset_id,),
    ).fetchone()
    conn.execute(
        "INSERT INTO content_variants (content_item_id, label, attribution_url) "
        "VALUES (%s, 'A', %s)",
        (item_id, f"https://example.test/g/{item_uuid}" if with_link else None),
    )
    publication_id = conn.execute(
        "INSERT INTO publications (content_item_id, channel_id, idempotency_key, "
        "status, published_at) "
        "VALUES (%s, %s, %s, 'published', now() - make_interval(hours => %s)) "
        "RETURNING id",
        (item_id, channel_id, f"{item_id}:{channel_id}", published_hours_ago),
    ).fetchone()[0]
    return publication_id, str(item_uuid)


# ---------------------------------------------------------------------------
# backup.stale
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_no_backup_history_is_not_a_finding(clean_ops_tables):
    assert health._backup_recency(clean_ops_tables) == []


@pytest.mark.slow
def test_a_backup_older_than_two_cadences_is_a_finding(clean_ops_tables):
    conn = clean_ops_tables
    conn.execute(
        "INSERT INTO events (category, detail, ts) VALUES "
        "('backup.completed', '{}', now() - make_interval(hours => %s))",
        (health.BACKUP_STALE_HOURS + 1,),
    )
    findings = health._backup_recency(conn)
    assert kinds(findings) == ["backup.stale"]
    assert "48" in findings[0].body or str(health.BACKUP_STALE_HOURS) in findings[0].body


@pytest.mark.slow
def test_a_failure_newer_than_the_last_success_is_a_finding(clean_ops_tables):
    conn = clean_ops_tables
    conn.execute(
        "INSERT INTO events (category, detail, ts) VALUES "
        "('backup.completed', '{}', now() - make_interval(hours => 10)), "
        "('backup.failed', '{}', now() - make_interval(hours => 1))"
    )
    findings = health._backup_recency(conn)
    assert kinds(findings) == ["backup.stale"]
    assert "failed" in findings[0].title


@pytest.mark.slow
def test_a_fresh_successful_backup_is_quiet(clean_ops_tables):
    conn = clean_ops_tables
    conn.execute(
        "INSERT INTO events (category, detail, ts) VALUES "
        "('backup.failed', '{}', now() - make_interval(hours => 30)), "
        "('backup.completed', '{}', now() - make_interval(hours => 2))"
    )
    assert health._backup_recency(conn) == []


# ---------------------------------------------------------------------------
# metrics.stream_silent
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_no_publications_expecting_collection_is_quiet(clean_b5_tables):
    assert health._metrics_stream(clean_b5_tables) == []


@pytest.mark.slow
def test_a_live_publication_with_no_readings_at_all_fires(clean_b5_tables):
    conn = clean_b5_tables
    _seed_publication(conn, published_hours_ago=health.METRICS_SILENT_HOURS + 4)
    findings = health._metrics_stream(conn)
    assert kinds(findings) == ["metrics.stream_silent"]


@pytest.mark.slow
def test_a_recent_reading_keeps_the_stream_check_quiet(clean_b5_tables):
    conn = clean_b5_tables
    publication_id, _ = _seed_publication(
        conn, published_hours_ago=health.METRICS_SILENT_HOURS + 4
    )
    conn.execute(
        "INSERT INTO metrics_timeseries (publication_id, metric_name, value, "
        "collected_at) VALUES (%s, 'views', 10, now() - make_interval(hours => 2))",
        (publication_id,),
    )
    assert health._metrics_stream(conn) == []


@pytest.mark.slow
def test_a_brand_new_publication_does_not_expect_readings_yet(clean_b5_tables):
    conn = clean_b5_tables
    _seed_publication(conn, published_hours_ago=1)
    assert health._metrics_stream(conn) == []


@pytest.mark.slow
def test_an_unreadable_marked_publication_stops_expecting(clean_b5_tables):
    """Migration 012's operator verdict must silence the expectation."""
    conn = clean_b5_tables
    publication_id, _ = _seed_publication(
        conn, published_hours_ago=health.METRICS_SILENT_HOURS + 4
    )
    conn.execute(
        "UPDATE publications SET metrics_state = 'unreadable' WHERE id = %s",
        (publication_id,),
    )
    assert health._metrics_stream(conn) == []


# ---------------------------------------------------------------------------
# publish.stuck
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_a_failed_publication_is_a_finding_immediately(clean_b5_tables):
    conn = clean_b5_tables
    publication_id, _ = _seed_publication(conn, published_hours_ago=0)
    conn.execute(
        "UPDATE publications SET status = 'failed', published_at = NULL, "
        "error = 'platform said no' WHERE id = %s",
        (publication_id,),
    )
    findings = health._publish_stuck(conn)
    assert kinds(findings) == ["publish.stuck"]
    assert findings[0].subject == "failed_publications"


def test_a_failed_publication_resolved_by_the_operator_stops_re_alerting(
    clean_b5_tables,
):
    """
    Once an operator has given the verdict on a failed publication, it must stop
    paging. `ops.publish_recover._apply_not_published` records that verdict as
    `error = 'resolved by operator as not published: ...'` while deliberately
    keeping `status='failed'`. Before 2026-09-12 the check counted every
    'failed' row, so publication 1 -- resolved long ago -- paged the operator on
    every health tick. The verdict marker now excludes it.
    """
    conn = clean_b5_tables
    publication_id, _ = _seed_publication(conn, published_hours_ago=0)
    conn.execute(
        "UPDATE publications SET status = 'failed', published_at = NULL, "
        "error = 'resolved by operator as not published: bucket not found' "
        "WHERE id = %s",
        (publication_id,),
    )
    assert health._publish_stuck(conn) == []


@pytest.mark.slow
def test_an_approval_whose_post_never_published_fires_after_the_window(
    clean_b5_tables,
):
    conn = clean_b5_tables
    publication_id, _ = _seed_publication(conn, published_hours_ago=1)
    # The approval said yes long ago; the publication row never reached
    # 'published' (simulate by flipping it to pending).
    conn.execute(
        "UPDATE publications SET status = 'pending', published_at = NULL "
        "WHERE id = %s",
        (publication_id,),
    )
    item_id = conn.execute("SELECT id FROM content_items LIMIT 1").fetchone()[0]
    conn.execute(
        "INSERT INTO approvals (content_item_id, decision, decided_at, decided_via) "
        "VALUES (%s, 'approved', now() - make_interval(hours => %s), 'telegram')",
        (item_id, health.PUBLISH_STUCK_HOURS + 1),
    )
    findings = health._publish_stuck(conn)
    assert [f.subject for f in findings] == ["approved_unpublished"]


@pytest.mark.slow
def test_an_approved_item_resolved_not_published_stops_re_alerting(clean_b5_tables):
    """
    The approved-half twin of the failed-half fix: an item approved long ago
    whose only publication ATTEMPT was operator-resolved as not-published
    (error 'resolved by operator%', status kept 'failed') has had its verdict
    and must go quiet. This is item 3's exact shape -- approved 8/31, its upload
    failed, resolved-not-published -- which re-paged approved_unpublished every
    tick until this exclusion existed.
    """
    conn = clean_b5_tables
    publication_id, _ = _seed_publication(conn, published_hours_ago=1)
    conn.execute(
        "UPDATE publications SET status = 'failed', published_at = NULL, "
        "error = 'resolved by operator as not published: bucket not found' "
        "WHERE id = %s",
        (publication_id,),
    )
    item_id = conn.execute("SELECT id FROM content_items LIMIT 1").fetchone()[0]
    conn.execute(
        "INSERT INTO approvals (content_item_id, decision, decided_at, decided_via) "
        "VALUES (%s, 'approved', now() - make_interval(hours => %s), 'telegram')",
        (item_id, health.PUBLISH_STUCK_HOURS + 1),
    )
    assert health._publish_stuck(conn) == []


@pytest.mark.slow
def test_an_approved_item_later_declined_is_quiet(clean_b5_tables):
    """
    A decline after the approval is the later human verdict. E4's go-live
    seeds were auto-approved, refused (attributes_not_set), then declined and
    replanned -- and paged approved_unpublished for a month afterwards.
    """
    conn = clean_b5_tables
    publication_id, _ = _seed_publication(conn, published_hours_ago=1)
    conn.execute(
        "UPDATE publications SET status = 'pending', published_at = NULL "
        "WHERE id = %s",
        (publication_id,),
    )
    item_id = conn.execute("SELECT id FROM content_items LIMIT 1").fetchone()[0]
    conn.execute("UPDATE content_items SET status = 'declined' WHERE id = %s", (item_id,))
    conn.execute(
        "INSERT INTO approvals (content_item_id, decision, decided_at, decided_via) "
        "VALUES (%s, 'approved', now() - make_interval(hours => %s), 'auto')",
        (item_id, health.PUBLISH_STUCK_HOURS + 1),
    )
    assert health._publish_stuck(conn) == []


@pytest.mark.slow
def test_an_approved_and_published_item_is_quiet(clean_b5_tables):
    conn = clean_b5_tables
    _seed_publication(conn, published_hours_ago=1)
    item_id = conn.execute("SELECT id FROM content_items LIMIT 1").fetchone()[0]
    conn.execute(
        "INSERT INTO approvals (content_item_id, decision, decided_at, decided_via) "
        "VALUES (%s, 'approved', now() - make_interval(hours => %s), 'telegram')",
        (item_id, health.PUBLISH_STUCK_HOURS + 1),
    )
    assert health._publish_stuck(conn) == []


# ---------------------------------------------------------------------------
# approval.unanswered
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_an_old_undecided_approval_fires(clean_b5_tables):
    conn = clean_b5_tables
    _seed_publication(conn, published_hours_ago=1)
    item_id = conn.execute("SELECT id FROM content_items LIMIT 1").fetchone()[0]
    conn.execute(
        "INSERT INTO approvals (content_item_id, requested_at) "
        "VALUES (%s, now() - make_interval(hours => %s))",
        (item_id, health.APPROVAL_UNANSWERED_HOURS + 1),
    )
    findings = health._stale_approvals(conn)
    assert kinds(findings) == ["approval.unanswered"]


@pytest.mark.slow
def test_a_fresh_pending_approval_is_quiet(clean_b5_tables):
    conn = clean_b5_tables
    _seed_publication(conn, published_hours_ago=1)
    item_id = conn.execute("SELECT id FROM content_items LIMIT 1").fetchone()[0]
    conn.execute(
        "INSERT INTO approvals (content_item_id, requested_at) VALUES (%s, now())",
        (item_id,),
    )
    assert health._stale_approvals(conn) == []


# ---------------------------------------------------------------------------
# link_clicks.quiet / link_clicks.unreadable
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_zero_clicks_on_a_tracked_post_is_an_info_finding_and_never_pages(
    clean_b5_tables,
):
    conn = clean_b5_tables
    _seed_publication(conn, published_hours_ago=10)
    notifier = FakeNotificationPort()

    findings = health.check_health(conn, notifier)

    quiet = [f for f in findings if f.kind == "link_clicks.quiet"]
    assert len(quiet) == 1
    assert health.severity_for("link_clicks.quiet") == "info"
    # Recorded as a finding event for the dashboard...
    recorded = conn.execute(
        "SELECT count(*) FROM events WHERE category = 'health.finding' "
        "AND detail->>'kind' = 'link_clicks.quiet'"
    ).fetchone()[0]
    assert recorded == 1
    # ...and NEVER paged: a phone buzzing about a new post's legitimate zero
    # is how the pager earns its mute.
    assert not any("link" in p["title"].lower() for p in notifier.pages)


@pytest.mark.slow
def test_a_recorded_click_keeps_the_sensor_check_quiet(clean_b5_tables):
    conn = clean_b5_tables
    _, item_uuid = _seed_publication(conn, published_hours_ago=10)
    conn.execute(
        "INSERT INTO link_clicks (post_uuid, destination) VALUES (%s, 'android')",
        (item_uuid,),
    )
    assert health._link_click_stream(conn) == []


@pytest.mark.slow
def test_an_untracked_post_is_not_the_sensors_business(clean_b5_tables):
    conn = clean_b5_tables
    _seed_publication(conn, published_hours_ago=10, with_link=False)
    assert health._link_click_stream(conn) == []


# ---------------------------------------------------------------------------
# pipeline.cadence_gap
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_an_enabled_cadence_with_stale_evidence_fires(clean_ops_tables, monkeypatch):
    conn = clean_ops_tables
    from config import settings

    for flag in ("generation", "publish", "research", "strategy", "learning"):
        monkeypatch.setattr(
            settings, f"{flag}_trigger_enabled", lambda: False
        )
    monkeypatch.setattr(settings, "generation_trigger_enabled", lambda: True)
    conn.execute(
        "INSERT INTO pipeline_runs (asset_id, pipeline_type, status, started_at) "
        "VALUES (NULL, 'generation', 'completed', now() - make_interval(hours => 30))"
    )

    findings = health._cadence_gaps(conn)

    assert kinds(findings) == ["pipeline.cadence_gap"]
    assert findings[0].subject == "generation"


@pytest.mark.slow
def test_a_cadence_with_no_history_is_quiet(clean_ops_tables, monkeypatch):
    from config import settings

    monkeypatch.setattr(settings, "generation_trigger_enabled", lambda: True)
    monkeypatch.setattr(settings, "publish_trigger_enabled", lambda: False)
    monkeypatch.setattr(settings, "research_trigger_enabled", lambda: False)
    monkeypatch.setattr(settings, "strategy_trigger_enabled", lambda: False)
    monkeypatch.setattr(settings, "learning_trigger_enabled", lambda: False)

    assert health._cadence_gaps(clean_ops_tables) == []


@pytest.mark.slow
def test_a_deliberate_skip_is_cadence_evidence(clean_ops_tables, monkeypatch):
    conn = clean_ops_tables
    from config import settings

    monkeypatch.setattr(settings, "generation_trigger_enabled", lambda: True)
    monkeypatch.setattr(settings, "publish_trigger_enabled", lambda: False)
    monkeypatch.setattr(settings, "research_trigger_enabled", lambda: False)
    monkeypatch.setattr(settings, "strategy_trigger_enabled", lambda: False)
    monkeypatch.setattr(settings, "learning_trigger_enabled", lambda: False)
    conn.execute(
        "INSERT INTO pipeline_runs (asset_id, pipeline_type, status, started_at) "
        "VALUES (NULL, 'generation', 'completed', now() - make_interval(hours => 30))"
    )
    log_event(conn, "generation.tick_skipped_preflight", problems=[])

    assert health._cadence_gaps(conn) == []


# ---------------------------------------------------------------------------
# The db-unreachable direct page
# ---------------------------------------------------------------------------


def test_health_job_pages_directly_when_the_database_is_gone(monkeypatch):
    import db.client as db_client
    import notify

    def _no_db():
        raise ConnectionError("the pooler is unreachable")

    notifier = FakeNotificationPort()
    monkeypatch.setattr(db_client, "get_conn", _no_db)
    monkeypatch.setattr(notify, "build_notifier", lambda: notifier)
    # Re-arm the in-process cooldown so this test does not depend on order.
    monkeypatch.setattr(health, "_last_db_unreachable_page_monotonic", None)

    assert health.health_job() == []

    assert len(notifier.pages) == 1
    assert "database" in notifier.pages[0]["title"].lower()

    # A second sweep inside the cooldown stays quiet -- one page per outage
    # per window, not one per ten-minute sweep.
    assert health.health_job() == []
    assert len(notifier.pages) == 1


def test_the_db_unreachable_page_survives_a_missing_notifier(monkeypatch):
    """No notifier configured degrades to logging, never to a raise."""
    import db.client as db_client
    import notify

    monkeypatch.setattr(
        db_client, "get_conn", lambda: (_ for _ in ()).throw(ConnectionError("x"))
    )
    monkeypatch.setattr(
        notify,
        "build_notifier",
        lambda: (_ for _ in ()).throw(RuntimeError("no secrets")),
    )
    monkeypatch.setattr(health, "_last_db_unreachable_page_monotonic", None)

    assert health.health_job() == []


# ---------------------------------------------------------------------------
# metrics.channel_dark (2026-11-21: Zernio's Facebook sync stopped for 5 weeks)
# ---------------------------------------------------------------------------


def _seed_channel_posts(conn, n: int, *, days_ago: float) -> tuple[int, list[int]]:
    import uuid

    slug = f"darktest-{uuid.uuid4().hex[:8]}"
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, status) "
        "VALUES (%s, 'Dark Test', 'active') RETURNING id",
        (slug,),
    ).fetchone()[0]
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, 'facebook', 'darktest', 'active') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    pubs = []
    for _ in range(n):
        item_id = conn.execute(
            "INSERT INTO content_items (asset_id, kind, status) "
            "VALUES (%s, 'image', 'published') RETURNING id",
            (asset_id,),
        ).fetchone()[0]
        pubs.append(conn.execute(
            "INSERT INTO publications (content_item_id, channel_id, idempotency_key, "
            "status, published_at) VALUES (%s, %s, %s, 'published', "
            "now() - make_interval(days => %s)) RETURNING id",
            (item_id, channel_id, f"{item_id}:{channel_id}", days_ago),
        ).fetchone()[0])
    return channel_id, pubs


@pytest.mark.slow
def test_a_channel_whose_mature_posts_have_no_metrics_is_dark(clean_ops_tables):
    conn = clean_ops_tables
    channel_id, _ = _seed_channel_posts(conn, health.DARK_METRICS_MIN_POSTS, days_ago=6)
    slug = conn.execute(
        "SELECT a.slug FROM channels ch JOIN assets a ON a.id = ch.asset_id WHERE ch.id = %s",
        (channel_id,),
    ).fetchone()[0]
    findings = [f for f in health._metrics_dark_channels(conn) if f.subject.startswith("darktest")]
    assert [f.key for f in findings] == [f"metrics.channel_dark:{slug}/facebook"]


@pytest.mark.slow
def test_one_reading_on_the_channel_means_it_is_not_dark(clean_ops_tables):
    conn = clean_ops_tables
    _, pubs = _seed_channel_posts(conn, health.DARK_METRICS_MIN_POSTS, days_ago=6)
    conn.execute(
        "INSERT INTO metrics_timeseries (publication_id, metric_name, value) "
        "VALUES (%s, 'facebook.reach', 10)",
        (pubs[0],),
    )
    assert [f for f in health._metrics_dark_channels(conn) if f.subject.startswith("darktest")] == []


@pytest.mark.slow
def test_posts_still_inside_maturation_are_not_dark(clean_ops_tables):
    conn = clean_ops_tables
    _seed_channel_posts(conn, health.DARK_METRICS_MIN_POSTS, days_ago=1)
    assert [f for f in health._metrics_dark_channels(conn) if f.subject.startswith("darktest")] == []


# -- 2026-11-22: bridge account health + unplanned weeks (no DB: stub connection) --

class _StubConn:
    def __init__(self, rows):
        self.rows, self.params = rows, []

    def execute(self, sql, params=None):
        self.params.append(params)
        rows = self.rows

        class _Cur:
            def fetchall(self_inner):
                return rows
        return _Cur()


_REF = "6ad13d01d3c385531d95869c"


def test_a_disconnected_bridge_account_is_critical_and_names_the_channel():
    conn = _StubConn([(_REF, "e4-chess-trainer", "instagram")])
    acc = [{"_id": _REF, "username": "e4", "isActive": False, "needsReconnection": True}]
    (f,) = health._bridge_account_health(conn, fetch=lambda: acc)
    assert f.key == "bridge.account_disconnected:e4-chess-trainer/instagram"
    assert health.severity_for(f.kind) == "critical"


def test_a_token_inside_the_warn_window_warns_and_a_far_one_is_quiet():
    import datetime as dt

    soon = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)).isoformat()
    far = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=30)).isoformat()
    conn = _StubConn([(_REF, "b", "facebook")])
    live = {"_id": _REF, "isActive": True, "needsReconnection": False}
    assert [f.kind for f in health._bridge_account_health(conn, fetch=lambda: [{**live, "tokenExpiresAt": soon}])] == [
        "bridge.token_expiring"]
    assert health._bridge_account_health(conn, fetch=lambda: [{**live, "tokenExpiresAt": far}]) == []


def test_an_unreachable_bridge_or_a_foreign_account_is_not_a_finding():
    conn = _StubConn([(_REF, "b", "facebook")])

    def boom():
        raise RuntimeError("down")
    assert health._bridge_account_health(conn, fetch=boom) == []
    other = [{"_id": "0" * 24, "isActive": False}]
    assert health._bridge_account_health(conn, fetch=lambda: other) == []


def test_fixture_refs_never_reach_the_live_bridge():
    # A non-Zernio credential_ref (test fixtures) means no fetch at all.
    def must_not_run():
        raise AssertionError("fetched")
    assert health._bridge_account_health(_StubConn([("acct-1", "b", "facebook")]), fetch=must_not_run) == []


def test_unplanned_weeks_check_the_right_windows():
    import datetime as dt

    conn = _StubConn([("grs", "instagram")])
    sunday = dt.datetime(2026, 11, 22, 16, tzinfo=dt.timezone.utc)
    (s,) = health._plan_missing(conn, sunday)  # Sunday: only the coming week matters
    assert "next week" in s.title and s.subject == "2026-11-23"
    monday = dt.datetime(2026, 11, 23, 16, tzinfo=dt.timezone.utc)
    quiet = _StubConn([("grs", "instagram")])
    assert health._plan_missing(quiet, monday) == [] and quiet.params == []
    wednesday = dt.datetime(2026, 11, 18, 16, tzinfo=dt.timezone.utc)
    (f,) = health._plan_missing(conn, wednesday)
    assert "this week" in f.title and f.subject == "2026-11-16"
    friday = dt.datetime(2026, 11, 27, 16, tzinfo=dt.timezone.utc)
    (g,) = health._plan_missing(_StubConn([("grs", "instagram")]), friday)
    assert "next week" in g.title and g.subject == "2026-11-30"


def test_a_paused_channel_is_not_reported_as_unplanned():
    """
    2026-11-30: E4 Instagram, paused by the operator on 2026-11-22 (Meta appeal),
    raised a CRITICAL `calendar.next_week_unplanned` every sweep -- 655 in a
    week. A paused channel plans nothing on purpose; only active ones count.
    """
    import datetime as dt

    class _SqlStub(_StubConn):
        def execute(self, sql, params=None):
            self.sql = sql
            return super().execute(sql, params)

    conn = _SqlStub([])
    health._plan_missing(conn, dt.datetime(2026, 11, 29, 16, tzinfo=dt.timezone.utc))
    assert "ch.status = 'active'" in conn.sql
