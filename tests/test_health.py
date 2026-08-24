"""
The health job: what pages when nothing has crashed loudly.

The failure this exists to catch is not a crash. A crash dead-letters, and the
dead-letter path already pages (plan 01-06 task 1). What this catches is the
system going QUIET -- a run wedged in 'running' that the reaper could not
recover, a circuit breaker that tripped and stopped everything, an event stream
that stopped advancing, a write-ahead marker nobody cleared. Every one of those
looks, from the outside, exactly like a system with nothing to report.

That is the generalization CONTEXT "Specific Ideas" asks for: SPIKE-002 put a
monotonic `generation` counter on mutable state so a health check could spot
state that silently stopped advancing. Applied to the event stream, the stream
IS the counter.

One subtlety has a test of its own, because getting it wrong makes the check
useless while leaving it green: the health job writes its own events. If the
silent-stream query counted them, the job would keep the stream fresh by
running, and could never observe a stop. `test_the_health_jobs_own_events_...`
is that test.
"""

from __future__ import annotations

import json

import pytest

from connectors.fakes.fake_notification import FakeNotificationPort
from ops import health
from orchestrator.reaper import DEFAULT_STALE_AFTER_MINUTES
from orchestrator.state_machine import create_run


def kinds(findings) -> list[str]:
    return sorted(finding.kind for finding in findings)


def age_run(conn, run_id: int, minutes: int) -> None:
    conn.execute(
        "UPDATE pipeline_runs SET status='running', "
        "heartbeat_at = now() - make_interval(mins => %s) WHERE id = %s",
        (minutes, run_id),
    )


def age_events(conn, hours: int) -> None:
    conn.execute("UPDATE events SET ts = now() - make_interval(hours => %s)", (hours,))


# ---------------------------------------------------------------------------
# The quiet case
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_a_healthy_system_produces_no_findings_and_pages_nobody(clean_ops_tables):
    conn = clean_ops_tables
    notifier = FakeNotificationPort()
    run_id = create_run(conn, None, "tracer", ["collect"])
    conn.execute(
        "UPDATE pipeline_runs SET status='running', heartbeat_at=now() WHERE id=%s",
        (run_id,),
    )

    findings = health.check_health(conn, notifier)

    assert findings == []
    assert notifier.pages == []


# ---------------------------------------------------------------------------
# 1. A stalled pipeline -- stale beyond what the reaper should have recovered
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_a_run_stalled_past_three_reaper_thresholds_pages(clean_ops_tables):
    """
    Three times the reaper's threshold, not one. At one threshold a stale run is
    normal: the reaper sweeps every two minutes and is expected to recover it.
    Paging there would page on ordinary recovery, and an alert that fires on
    healthy behaviour gets muted. Still stale at 3x means the reaper itself is
    not running, which no other check would notice.
    """
    conn = clean_ops_tables
    notifier = FakeNotificationPort()
    run_id = create_run(conn, None, "tracer", ["collect"])
    age_run(conn, run_id, minutes=3 * DEFAULT_STALE_AFTER_MINUTES + 1)

    findings = health.check_health(conn, notifier)

    assert kinds(findings) == ["pipeline.stalled"]
    assert findings[0].subject == str(run_id)
    assert len(notifier.pages) == 1
    assert str(run_id) in json.dumps(notifier.pages[0], default=str)


@pytest.mark.slow
def test_a_run_the_reaper_is_about_to_handle_does_not_page(clean_ops_tables):
    """Negative control for the test above."""
    conn = clean_ops_tables
    notifier = FakeNotificationPort()
    run_id = create_run(conn, None, "tracer", ["collect"])
    age_run(conn, run_id, minutes=DEFAULT_STALE_AFTER_MINUTES + 1)

    assert health.check_health(conn, notifier) == []
    assert notifier.pages == []


@pytest.mark.slow
def test_a_completed_run_is_never_stalled_however_old(clean_ops_tables):
    conn = clean_ops_tables
    notifier = FakeNotificationPort()
    run_id = create_run(conn, None, "tracer", ["collect"])
    conn.execute(
        "UPDATE pipeline_runs SET status='completed', "
        "heartbeat_at = now() - make_interval(days => 30) WHERE id = %s",
        (run_id,),
    )
    assert health.check_health(conn, notifier) == []


# ---------------------------------------------------------------------------
# 2. spend.refused since the last check
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_a_spend_refusal_pages(clean_ops_tables):
    conn = clean_ops_tables
    notifier = FakeNotificationPort()
    from db.client import log_event

    log_event(conn, "spend.refused", reason="cap_exceeded", spent="412.5000")

    findings = health.check_health(conn, notifier)

    assert kinds(findings) == ["spend.refused"]
    assert "cap_exceeded" in json.dumps(notifier.pages, default=str)


@pytest.mark.slow
def test_a_refusal_already_reported_is_not_reported_again(clean_ops_tables):
    """
    The cursor is durable -- it lives in the events table, not in the process --
    because the health job runs under a service that restarts, and an in-memory
    cursor would re-page every historical refusal after every reboot.
    """
    conn = clean_ops_tables
    from db.client import log_event

    log_event(conn, "spend.refused", reason="cap_exceeded")
    first = health.check_health(conn, FakeNotificationPort())
    assert kinds(first) == ["spend.refused"]

    second_notifier = FakeNotificationPort()
    second = health.check_health(conn, second_notifier)
    assert "spend.refused" not in kinds(second)
    assert second_notifier.pages == []

    # A NEW refusal after the cursor advanced is reported again.
    log_event(conn, "spend.refused", reason="cap_not_configured")
    third_notifier = FakeNotificationPort()
    assert "spend.refused" in kinds(health.check_health(conn, third_notifier))


# ---------------------------------------------------------------------------
# 3. Silent stop -- the event stream stopped advancing
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_an_event_stream_that_stopped_advancing_pages(clean_ops_tables):
    conn = clean_ops_tables
    from db.client import log_event

    log_event(conn, "run.created", run_id=1)
    age_events(conn, hours=health.SILENT_STOP_HOURS + 1)

    findings = health.check_health(conn, FakeNotificationPort())
    assert "events.silent" in kinds(findings)


@pytest.mark.slow
def test_the_health_jobs_own_events_cannot_mask_a_silent_stream(clean_ops_tables):
    """
    THE test for this check.

    `check_health` writes a `health.checked` event on every run. If the
    silent-stream query counted it, the health job would refresh the very
    timestamp it is watching, the check could never fire, and the failure it
    exists to catch -- everything except the health job has stopped -- would be
    exactly the failure it is blind to. A green suite either way.
    """
    conn = clean_ops_tables
    from db.client import log_event

    log_event(conn, "run.created", run_id=1)
    age_events(conn, hours=health.SILENT_STOP_HOURS + 1)

    # First pass fires, and writes fresh health.* events of its own.
    assert "events.silent" in kinds(health.check_health(conn, FakeNotificationPort()))

    fresh_health_events = conn.execute(
        "SELECT count(*) FROM events WHERE category LIKE 'health.%' "
        "AND ts > now() - make_interval(mins => 5)"
    ).fetchone()[0]
    assert fresh_health_events > 0, "the test's premise is gone"

    # Second pass must STILL see the stream as silent.
    assert "events.silent" in kinds(health.check_health(conn, FakeNotificationPort()))


@pytest.mark.slow
def test_an_empty_event_stream_is_not_a_silent_stop(clean_ops_tables):
    """
    A system that has never written an event has not stopped advancing -- it has
    not started. Firing here would page on every fresh install and on every
    truncated test database, which is how an alert earns its mute.
    """
    conn = clean_ops_tables
    assert "events.silent" not in kinds(health.check_health(conn, FakeNotificationPort()))


# ---------------------------------------------------------------------------
# 4. An unresolved dead letter nobody has looked at
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_an_unresolved_dead_letter_that_has_been_sitting_there_pages(
    clean_ops_tables,
):
    conn = clean_ops_tables
    run_id = create_run(conn, None, "tracer", ["collect"])
    stage_id = conn.execute(
        "SELECT id FROM pipeline_stages WHERE run_id = %s", (run_id,)
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO dead_letter (stage_id, error_payload, surfaced_at) "
        "VALUES (%s, %s, now() - make_interval(hours => %s))",
        (stage_id, json.dumps({"error": "old failure"}), health.DEAD_LETTER_AGE_HOURS + 1),
    )

    findings = health.check_health(conn, FakeNotificationPort())
    assert "dead_letter.unresolved" in kinds(findings)


@pytest.mark.slow
def test_a_resolved_dead_letter_is_not_a_finding(clean_ops_tables):
    conn = clean_ops_tables
    run_id = create_run(conn, None, "tracer", ["collect"])
    stage_id = conn.execute(
        "SELECT id FROM pipeline_stages WHERE run_id = %s", (run_id,)
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO dead_letter (stage_id, error_payload, surfaced_at, resolved_at) "
        "VALUES (%s, %s, now() - make_interval(days => 3), now())",
        (stage_id, json.dumps({"error": "handled"})),
    )
    findings = health.check_health(conn, FakeNotificationPort())
    assert "dead_letter.unresolved" not in kinds(findings)


# ---------------------------------------------------------------------------
# 5. A write-ahead marker that stopped advancing
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_a_stale_write_ahead_intent_pages(clean_ops_tables):
    """
    D-13's contract is that a crash in the side-effect window leaves a marker
    that is DETECTED on restart, never silent. Detection is only real if
    something is looking -- this is the something.

    It is also the Phase 1 shape of the stale-credential check REQ-015 needs in
    Phase 2: D-12 says token rotation and idempotent publishing share this one
    primitive, so a rotation abandoned mid-flight will surface here as an
    `intent.stale` finding without a second mechanism being built.
    """
    conn = clean_ops_tables
    conn.execute(
        "INSERT INTO write_ahead_intents (kind, intent_key, started_at) "
        "VALUES (%s, %s, now() - make_interval(hours => %s))",
        ("token_refresh", "channel:1", health.INTENT_STALE_HOURS + 1),
    )

    findings = health.check_health(conn, FakeNotificationPort())
    assert "intent.stale" in kinds(findings)
    stale = [f for f in findings if f.kind == "intent.stale"][0]
    assert "token_refresh" in stale.subject


@pytest.mark.slow
def test_an_intent_that_is_merely_in_flight_does_not_page(clean_ops_tables):
    conn = clean_ops_tables
    conn.execute(
        "INSERT INTO write_ahead_intents (kind, intent_key) VALUES (%s, %s)",
        ("publish", "content:1"),
    )
    findings = health.check_health(conn, FakeNotificationPort())
    assert "intent.stale" not in kinds(findings)


# ---------------------------------------------------------------------------
# Alert hygiene
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_the_same_finding_is_not_paged_every_ten_minutes(clean_ops_tables):
    """
    The health job runs every 10 minutes. A stall that persists for a day would
    otherwise send 144 identical pages, and the operator's rational response to
    that is to mute the channel -- which disables the alert path for everything,
    including the next real failure. The finding is still REPORTED every run;
    only the page is suppressed.
    """
    conn = clean_ops_tables
    run_id = create_run(conn, None, "tracer", ["collect"])
    age_run(conn, run_id, minutes=3 * DEFAULT_STALE_AFTER_MINUTES + 1)

    first = FakeNotificationPort()
    assert len(health.check_health(conn, first)) == 1
    assert len(first.pages) == 1

    second = FakeNotificationPort()
    findings = health.check_health(conn, second)
    assert kinds(findings) == ["pipeline.stalled"], "still a finding"
    assert second.pages == [], "but not paged again inside the cooldown"


@pytest.mark.slow
def test_every_finding_is_written_to_the_forensic_log(clean_ops_tables):
    conn = clean_ops_tables
    run_id = create_run(conn, None, "tracer", ["collect"])
    age_run(conn, run_id, minutes=3 * DEFAULT_STALE_AFTER_MINUTES + 1)

    health.check_health(conn, FakeNotificationPort())

    rows = conn.execute(
        "SELECT detail FROM events WHERE category = 'health.finding'"
    ).fetchall()
    assert len(rows) == 1
    detail = rows[0][0]
    if isinstance(detail, str):
        detail = json.loads(detail)
    assert detail["kind"] == "pipeline.stalled"


@pytest.mark.slow
def test_a_notifier_that_is_down_does_not_stop_the_remaining_checks(
    clean_ops_tables,
):
    """
    check_health runs several independent checks. A pager that raises on the
    first finding must not prevent the second from being found and recorded --
    otherwise one unreachable channel turns a multi-signal health check into a
    single-signal one.
    """
    conn = clean_ops_tables
    from db.client import log_event

    run_id = create_run(conn, None, "tracer", ["collect"])
    age_run(conn, run_id, minutes=3 * DEFAULT_STALE_AFTER_MINUTES + 1)
    log_event(conn, "spend.refused", reason="cap_exceeded")

    findings = health.check_health(conn, FakeNotificationPort(fail_mode="timeout"))

    assert kinds(findings) == ["pipeline.stalled", "spend.refused"]
    failed = conn.execute(
        "SELECT count(*) FROM events WHERE category = 'page.failed'"
    ).fetchone()[0]
    assert failed == 2


@pytest.mark.slow
def test_check_health_works_without_a_notifier_at_all(clean_ops_tables):
    conn = clean_ops_tables
    run_id = create_run(conn, None, "tracer", ["collect"])
    age_run(conn, run_id, minutes=3 * DEFAULT_STALE_AFTER_MINUTES + 1)
    assert kinds(health.check_health(conn)) == ["pipeline.stalled"]


# ---------------------------------------------------------------------------
# Scheduling
# ---------------------------------------------------------------------------


def test_the_scheduler_registers_the_backup_and_health_jobs():
    from orchestrator.scheduler import build_scheduler

    scheduler = build_scheduler()
    try:
        jobs = {job.id: job for job in scheduler.get_jobs()}
    finally:
        scheduler.remove_all_jobs()

    assert {"trigger:tracer", "job:reaper", "job:backup", "job:health"} <= set(jobs)
    assert "interval[0:10:00]" in str(jobs["job:health"].trigger)
    assert jobs["job:backup"].trigger.__class__.__name__ == "CronTrigger"
