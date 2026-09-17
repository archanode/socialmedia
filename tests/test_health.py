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

import ast
import json
import pathlib
import re

import pytest

from connectors.fakes.fake_notification import FakeNotificationPort
from ops import health
from orchestrator.reaper import DEFAULT_STALE_AFTER_MINUTES
from orchestrator.state_machine import create_run

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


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
# Module-level isolation for the two tables the new checks read
# ---------------------------------------------------------------------------
#
# `clean_ops_tables` truncates the five ops tables and deliberately not
# `accounts` -- which was fine while no check read it. `_stale_credentials`
# now does, and conftest's clean-BEFORE-not-after policy means a row seeded by
# `tests/test_outbox.py` or `tests/test_tiktok_oauth.py` (both insert an
# `active` account with a past `token_expires_at`) is still sitting there when
# this module runs afterwards in the same suite. Without this fixture the
# "healthy system produces no findings" test would pass alone and fail in a
# full run -- the worst failure mode a suite can have, because the order that
# reproduces it is the one nobody runs while debugging.
#
# Scoped to this module rather than added to conftest's OPS_TABLES: widening a
# shared fixture to CASCADE-truncate `accounts` would silently change table
# state for every other module that uses it.


@pytest.fixture(autouse=True)
def isolate_credential_sources(request, monkeypatch, tmp_path):
    """
    Truncate `accounts`, and point the Higgsfield read at a healthy fake file.

    The second half matters as much as the first: the REAL credential file on
    the operator's machine holds a 24-hour access token, so its `expires_at` is
    lapsed most of the time. Every test in this module that asserts an exact
    `kinds(findings)` list would otherwise be measuring the operator's login
    history rather than the code under test.

    A test that wants a DIFFERENT credential state calls
    `write_higgsfield_credential` itself; monkeypatch applies in call order, so
    the later setattr wins.
    """
    write_higgsfield_credential(monkeypatch, tmp_path)

    wanted = {"clean_ops_tables", "clean_b5_tables", "db_conn"}
    if not wanted & set(request.fixturenames):
        return
    conn = request.getfixturevalue("db_conn")
    conn.execute("TRUNCATE accounts CASCADE")
    # The 2026-09-11 checks read the publish/measure tables the same way
    # `_stale_credentials` reads `accounts`, and inherit the same suite-order
    # hazard: a publication seeded hours-old by another module would make
    # `_metrics_stream` or `_publish_stuck` fire inside this module's exact
    # `kinds(findings)` assertions. Same remedy, same scope. `content_items
    # CASCADE` reaches variants, approvals, publications and
    # metrics_timeseries in one statement; `link_clicks` cascades from
    # nothing (no FK, by design) and is named explicitly.
    conn.execute("TRUNCATE content_items, link_clicks CASCADE")


def write_higgsfield_credential(
    monkeypatch,
    tmp_path,
    *,
    access_token: str = "a0",
    refresh_token: str | None = "r0",
    expires_at: int | None = 1_788_000_000,
    raw: str | None = None,
) -> pathlib.Path:
    """
    Write a FAKE credential file and point the module at it.

    Token values here are literals invented by this test file. Nothing reads
    the operator's real `credentials.json` in this module, and nothing may:
    the check needs the expiry and whether a refresh token exists, never a
    token value.
    """
    path = tmp_path / "credentials.json"
    if raw is not None:
        path.write_text(raw, encoding="utf-8")
    else:
        payload: dict[str, object] = {"access_token": access_token}
        if refresh_token is not None:
            payload["refresh_token"] = refresh_token
        if expires_at is not None:
            payload["expires_at"] = expires_at
        path.write_text(json.dumps(payload), encoding="utf-8")

    from generation import higgsfield_cli

    monkeypatch.setattr(higgsfield_cli, "CRED_PATH", path)
    return path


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
# 6. A stale credential -- ROADMAP criterion 5's "stale token", both sources
# ---------------------------------------------------------------------------
#
# Every test here carries `stale_token` in its name so `-k stale_token` selects
# the set. The plan's verification command is that filter, and a `-k` that
# matches nothing exits 0 and looks exactly like a pass.


def seed_account(conn, *, expires_at_sql: str, status: str = "active") -> int:
    """One asset -> channel -> account chain, with a controlled token expiry."""
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) RETURNING id",
        ("health-stale-token", "Health Stale Token Asset", "active"),
    ).fetchone()[0]
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (asset_id, "tiktok", "@health_stale_token", "active"),
    ).fetchone()[0]
    return conn.execute(
        "INSERT INTO accounts (channel_id, credential_ref, token_expires_at, status) "
        f"VALUES (%s, %s, {expires_at_sql}, %s) RETURNING id",  # noqa: S608
        (channel_id, "health-test-credential", status),
    ).fetchone()[0]


@pytest.mark.slow
def test_stale_token_an_absent_higgsfield_credential_is_a_finding(
    clean_ops_tables, monkeypatch, tmp_path
):
    """
    No credential file at all means generation cannot run and no code path can
    fix it -- only a human at a browser can.
    """
    from generation import higgsfield_cli

    monkeypatch.setattr(higgsfield_cli, "CRED_PATH", tmp_path / "gone.json")

    findings = health.check_health(clean_ops_tables, FakeNotificationPort())

    assert "credential.stale" in kinds(findings)
    stale = [f for f in findings if f.kind == "credential.stale"][0]
    assert stale.subject == health.HIGGSFIELD_SUBJECT


@pytest.mark.slow
def test_stale_token_a_torn_higgsfield_credential_is_a_finding(
    clean_ops_tables, monkeypatch, tmp_path
):
    """
    T-03-01's signature: the CLI rewrites this file IN PLACE with no
    transactional guarantee, so an unparseable read is a crash inside the
    rotation window, not a formatting quirk.
    """
    write_higgsfield_credential(monkeypatch, tmp_path, raw="{not json")

    findings = health.check_health(clean_ops_tables, FakeNotificationPort())

    assert "credential.stale" in kinds(findings)


@pytest.mark.slow
def test_stale_token_a_higgsfield_credential_with_no_refresh_token_is_a_finding(
    clean_ops_tables, monkeypatch, tmp_path
):
    """
    An access token with nothing behind it is the state CLAUDE.md deviation 5
    calls out: a crash mid-rotation that loses the refresh token costs the
    account until somebody re-authenticates in a browser.
    """
    write_higgsfield_credential(monkeypatch, tmp_path, refresh_token=None)

    findings = health.check_health(clean_ops_tables, FakeNotificationPort())

    assert "credential.stale" in kinds(findings)


@pytest.mark.slow
def test_stale_token_a_lapsed_but_renewable_higgsfield_access_token_is_not_a_finding(
    clean_ops_tables, monkeypatch, tmp_path
):
    """
    THE negative control, and the reason this check is not the plan's literal
    "expires_at in the past" predicate.

    The Higgsfield access token lives 24 HOURS and the CLI renews it on use
    (03-RESEARCH measured a read-only `workspace list` rotating it silently).
    A finding on every lapsed access token would fire every single day on a
    perfectly healthy machine -- the "alert that fires on healthy behaviour
    gets muted" failure this module's own docstring is built around. What is
    reported is the state no code path can recover from: absent, torn, or with
    no refresh token behind it.
    """
    write_higgsfield_credential(
        monkeypatch, tmp_path, expires_at=1, refresh_token="still-here"
    )

    findings = health.check_health(clean_ops_tables, FakeNotificationPort())

    assert "credential.stale" not in kinds(findings)


@pytest.mark.slow
def test_stale_token_an_account_token_lapsed_past_the_grace_is_a_finding(
    clean_b5_tables,
):
    """
    The SECOND source. `accounts.token_expires_at` is written by
    `connectors/tiktok_oauth.py`'s refresh, so an expiry this far in the past
    means no refresh has run in a full publishing cadence.
    """
    conn = clean_b5_tables
    account_id = seed_account(
        conn,
        expires_at_sql=(
            f"now() - make_interval(hours => "
            f"{health.ACCOUNT_TOKEN_LAPSED_GRACE_HOURS + 1})"
        ),
    )

    findings = health.check_health(conn, FakeNotificationPort())

    assert "credential.stale" in kinds(findings)
    stale = [f for f in findings if f.kind == "credential.stale"][0]
    assert stale.subject == f"account:{account_id}"


@pytest.mark.slow
def test_stale_token_the_two_sources_do_not_collide_on_the_suppression_key(
    clean_b5_tables, monkeypatch, tmp_path
):
    """
    Same `kind`, disjoint `subject` -- so a dead Higgsfield credential and a
    dead TikTok account page independently instead of one silently suppressing
    the other for an hour.
    """
    conn = clean_b5_tables
    monkeypatch.setattr(
        __import__("generation.higgsfield_cli", fromlist=["x"]),
        "CRED_PATH",
        tmp_path / "gone.json",
    )
    account_id = seed_account(
        conn,
        expires_at_sql=(
            f"now() - make_interval(hours => "
            f"{health.ACCOUNT_TOKEN_LAPSED_GRACE_HOURS + 1})"
        ),
    )

    findings = health.check_health(conn, FakeNotificationPort())
    subjects = sorted(f.subject for f in findings if f.kind == "credential.stale")

    assert subjects == sorted([health.HIGGSFIELD_SUBJECT, f"account:{account_id}"])
    assert len({f.key for f in findings if f.kind == "credential.stale"}) == 2


@pytest.mark.slow
def test_stale_token_an_account_merely_between_posts_is_not_a_finding(
    clean_b5_tables,
):
    """
    Negative control for the check above. TikTok access tokens live 24h and
    `TokenLifecycle.preflight` renews them LAZILY, at publish time -- so
    between two posts a healthy account's token is lapsed by design. Paging on
    that would page on the ordinary resting state of a working system.
    """
    conn = clean_b5_tables
    seed_account(conn, expires_at_sql="now() - make_interval(hours => 2)")

    findings = health.check_health(conn, FakeNotificationPort())

    assert "credential.stale" not in kinds(findings)


@pytest.mark.slow
def test_stale_token_an_account_that_was_never_authorised_is_not_paged_about(
    clean_b5_tables,
):
    """
    A `pending` account has never completed OAuth. It is a setup step nobody
    has done, not a credential that went stale, and it would page forever.
    """
    conn = clean_b5_tables
    seed_account(
        conn,
        expires_at_sql=(
            f"now() - make_interval(hours => "
            f"{health.ACCOUNT_TOKEN_LAPSED_GRACE_HOURS + 1})"
        ),
        status="pending",
    )

    assert "credential.stale" not in kinds(
        health.check_health(conn, FakeNotificationPort())
    )


def test_stale_token_the_check_uses_the_public_wrapper_never_the_private_snapshot():
    """
    Static, not behavioural. `_snapshot` is private to
    `generation/higgsfield_cli.py`; reaching into it from `ops/health.py` would
    work perfectly and be exactly the convention `connectors/ports.py`'s
    `extract_post_id` collapse (WINDOWS #21 / WR-09) exists to stop. A
    behavioural test cannot tell the two spellings apart -- this one can.
    """
    source = (REPO_ROOT / "ops" / "health.py").read_text(encoding="utf-8")
    tree = ast.parse(source)

    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "generation.higgsfield_cli":
            imported.update(alias.name for alias in node.names)

    assert "credential_snapshot" in imported, (
        "ops/health.py must read the credential through the public wrapper"
    )
    assert "_snapshot" not in imported

    # Word-boundaried on the LEFT as well, or the assertion matches the tail of
    # `credential_snapshot` and fails on the very code it is supposed to bless.
    bare = re.findall(r"(?<![A-Za-z0-9_])_snapshot\b", source)
    assert not bare, "no reach into the private name, in any form"


def test_stale_token_the_public_wrapper_exposes_no_more_than_the_private_one(
    monkeypatch, tmp_path
):
    """
    T-07-14. The wrapper is a rename, not a widening: same keys, same
    fingerprints, and no raw token in either.
    """
    from generation import higgsfield_cli

    write_higgsfield_credential(
        monkeypatch, tmp_path, access_token="ACCESS-SECRET", refresh_token="REFRESH-SECRET"
    )

    public = higgsfield_cli.credential_snapshot()

    assert public == higgsfield_cli._snapshot()
    assert "ACCESS-SECRET" not in json.dumps(public)
    assert "REFRESH-SECRET" not in json.dumps(public)


@pytest.mark.slow
def test_stale_token_no_raw_token_value_reaches_a_finding_or_the_event_log(
    clean_ops_tables, monkeypatch, tmp_path
):
    """
    The finding body goes to Telegram and the detail goes to `events`. Neither
    may carry a token -- which is why the finding is built from the SNAPSHOT
    (fingerprints and an expiry) and never from the file's contents.
    """
    conn = clean_ops_tables
    write_higgsfield_credential(
        monkeypatch,
        tmp_path,
        access_token="ACCESS-SECRET",
        refresh_token=None,
    )
    notifier = FakeNotificationPort()

    findings = health.check_health(conn, notifier)
    assert "credential.stale" in kinds(findings)

    haystack = json.dumps(
        [
            [f.title, f.body, f.detail]
            for f in findings
            if f.kind == "credential.stale"
        ]
        + notifier.pages,
        default=str,
    )
    assert "ACCESS-SECRET" not in haystack

    logged = conn.execute(
        "SELECT detail FROM events WHERE category = 'health.finding'"
    ).fetchall()
    assert "ACCESS-SECRET" not in json.dumps(logged, default=str)


# ---------------------------------------------------------------------------
# 7. Scraper block rate -- D-59's REAL counter, not the heal-rejected proxy
# ---------------------------------------------------------------------------
#
# Every test here carries `block_rate` in its name, for the plan's `-k` filter.


def log_blocks(conn, *, platform: str, count: int, reason: str = "http_status") -> None:
    from db.client import log_event

    for index in range(count):
        log_event(
            conn,
            "scrape.blocked",
            platform=platform,
            url=f"https://example.invalid/{platform}/{index}",
            status=429,
            reason=reason,
            excerpt="Too Many Requests",
        )


def test_block_rate_a_403_is_classified_as_a_block():
    from worker_scraper import browser

    signal = browser.classify_block("<html>nope</html>", status=403)

    assert signal is not None
    assert signal["reason"] == "http_status"
    assert signal["status"] == 403


def test_block_rate_a_429_is_classified_as_a_block():
    from worker_scraper import browser

    assert browser.classify_block("<html>slow down</html>", status=429) is not None


def test_block_rate_a_captcha_interstitial_is_classified_without_any_status():
    """
    Neither driver hands us an HTTP status on the nodriver path -- `get_content()`
    returns rendered HTML and nothing else -- so content classification is not a
    nicety, it is the only signal available there.
    """
    from worker_scraper import browser

    page = "<html><title>Just a moment...</title><body>Verify you are human</body></html>"
    signal = browser.classify_block(page, status=None)

    assert signal is not None
    assert signal["reason"] == "challenge_page"
    assert signal["marker"] in browser.CHALLENGE_MARKERS


def test_block_rate_an_ordinary_page_is_not_a_block():
    """Negative control. A 200 with real content classifies as nothing."""
    from worker_scraper import browser

    assert browser.classify_block("<html><body>a profile page</body></html>", status=200) is None
    assert browser.classify_block("<html><body>a profile page</body></html>") is None


def test_block_rate_the_logged_excerpt_is_truncated_and_carries_no_full_page():
    """
    The excerpt exists so an operator can tell a Cloudflare page from a rate
    limit without a full page body landing in `events`. 500 chars, the same
    discipline `connectors/zernio_client.py` already applies to logged bodies.
    """
    from worker_scraper import browser

    signal = browser.classify_block("<html>" + "x" * 5000 + "</html>", status=403)

    assert signal is not None
    assert len(signal["excerpt"]) <= browser.BLOCK_EXCERPT_CHARS


def test_block_rate_the_counter_never_reuses_the_media_blocking_vocabulary():
    """
    Pitfall 2, and it is a naming test on purpose. `set_blocked_ur_ls` already
    means something entirely different in this module -- ad/media request
    filtering to keep bytes off a metered proxy -- and a bare `blocked` event
    name would collide with it for every future reader and every grep.
    """
    from worker_scraper import browser

    assert browser.BLOCK_EVENT_CATEGORY == "scrape.blocked"
    assert "blocked" not in {browser.BLOCK_EVENT_CATEGORY.split(".")[0]}


def test_block_rate_the_worker_reports_blocks_without_importing_the_database():
    """
    The counter is collected in the worker and WRITTEN orchestrator-side.

    `worker_scraper/__init__.py` forbids a database connection in this package
    and `tests/test_worker_launch.py` enforces it with an AST scan over every
    import at any nesting depth. So the block signal travels out in the result
    envelope like every other worker output, and `research/scrape_ingest.py`
    turns it into the event. This test states the constraint locally so that
    the reason is visible from the block-rate code rather than only from a
    failure in another module.
    """
    source = (REPO_ROOT / "worker_scraper" / "browser.py").read_text(encoding="utf-8")
    tree = ast.parse(source)

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("db"), node.module
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(("db", "psycopg")), alias.name


def test_block_rate_a_blocked_fetch_reaches_the_sink_through_fetch_page(tmp_path):
    """The wiring, end to end inside the worker: classify at the fetch boundary
    and hand the signal to whatever the caller passed in."""
    from worker_scraper import browser

    collected: list[dict] = []

    def fake_fetch(url, *, spec, profile):
        return "<html><title>Just a moment...</title></html>"

    html = browser.fetch_page(
        "https://www.tiktok.com/@someone",
        spec={"proxy_url": "http://user:pw@proxy.invalid:8080", "platform": "tiktok"},
        profile=tmp_path,
        fetch=fake_fetch,
        on_blocked=collected.append,
    )

    assert html.startswith("<html>"), "the return contract is unchanged"
    assert len(collected) == 1
    assert collected[0]["platform"] == "tiktok"
    assert collected[0]["url"] == "https://www.tiktok.com/@someone"


@pytest.mark.slow
def test_block_rate_a_spike_crosses_the_threshold_and_fires(clean_ops_tables):
    conn = clean_ops_tables
    log_blocks(conn, platform="tiktok", count=health.BLOCK_RATE_THRESHOLD)

    findings = health.check_health(conn, FakeNotificationPort())

    assert "scrape.block_rate" in kinds(findings)
    block = [f for f in findings if f.kind == "scrape.block_rate"][0]
    assert block.subject == "tiktok"


@pytest.mark.slow
def test_block_rate_a_handful_of_blocks_below_the_threshold_does_not_fire(
    clean_ops_tables,
):
    """Negative control. The occasional 429 is the internet, not a block-out."""
    conn = clean_ops_tables
    log_blocks(conn, platform="tiktok", count=health.BLOCK_RATE_THRESHOLD - 1)

    assert "scrape.block_rate" not in kinds(
        health.check_health(conn, FakeNotificationPort())
    )


@pytest.mark.slow
def test_block_rate_blocks_older_than_the_window_do_not_count(clean_ops_tables):
    conn = clean_ops_tables
    log_blocks(conn, platform="tiktok", count=health.BLOCK_RATE_THRESHOLD + 5)
    age_events(conn, hours=health.BLOCK_RATE_WINDOW_HOURS + 1)

    assert "scrape.block_rate" not in kinds(
        health.check_health(conn, FakeNotificationPort())
    )


@pytest.mark.slow
def test_block_rate_each_platform_is_its_own_alert(clean_ops_tables):
    """
    Instagram blocking us and TikTok blocking us are two different incidents
    with two different responses. One shared subject would suppress the second
    for an hour behind the first.
    """
    conn = clean_ops_tables
    log_blocks(conn, platform="tiktok", count=health.BLOCK_RATE_THRESHOLD)
    log_blocks(conn, platform="instagram", count=health.BLOCK_RATE_THRESHOLD)

    findings = health.check_health(conn, FakeNotificationPort())
    subjects = sorted(f.subject for f in findings if f.kind == "scrape.block_rate")

    assert subjects == ["instagram", "tiktok"]


@pytest.mark.slow
def test_block_rate_selector_drift_alone_never_fires_the_block_rate_check(
    clean_ops_tables,
):
    """
    THE test for D-59, and the one worth breaking the build over.

    `research.heal_rejected` and `research.canary_failed` measure SELECTOR
    DRIFT and in-band refusals -- a page that loaded fine and parsed wrong.
    Reading that number as a blocking number is an [M]-into-fact laundering
    with a graph attached, which is exactly what CLAUDE.md's evidence
    discipline forbids. The two signals must stay disjoint, and a hundred of
    the wrong one must move this check by nothing at all.
    """
    conn = clean_ops_tables
    from db.client import log_event

    for _ in range(health.BLOCK_RATE_THRESHOLD * 10):
        log_event(conn, "research.heal_rejected", template_id="tiktok_profile")
        log_event(conn, "research.canary_failed", reason="selector_missing")

    assert "scrape.block_rate" not in kinds(
        health.check_health(conn, FakeNotificationPort())
    )


@pytest.mark.slow
def test_block_rate_the_finding_says_what_it_measured_and_what_it_did_not(
    clean_ops_tables,
):
    """
    D-59 rejects an unlabelled proxy. The inverse obligation applies to the
    real counter: the page an operator reads at 3am has to say which of the two
    numbers it is, or the distinction that made this check worth building is
    lost at the only moment it matters.
    """
    conn = clean_ops_tables
    log_blocks(conn, platform="tiktok", count=health.BLOCK_RATE_THRESHOLD)

    block = [
        f
        for f in health.check_health(conn, FakeNotificationPort())
        if f.kind == "scrape.block_rate"
    ][0]

    assert "heal_rejected" in block.body, "name the signal this is NOT"
    assert "403" in block.body or "429" in block.body or "challenge" in block.body


def test_block_rate_the_ingest_seam_writes_the_event_the_health_check_reads():
    """
    The one join that makes the counter real. The worker classifies and the
    ORCHESTRATOR writes, because the worker holds no database privilege --
    so the category spelled in `worker_scraper/browser.py` and the category
    queried by `ops/health.py` have to be the same string, and nothing else
    checks that.
    """
    from worker_scraper import browser

    ingest = (REPO_ROOT / "research" / "scrape_ingest.py").read_text(encoding="utf-8")

    assert browser.BLOCK_EVENT_CATEGORY == health.BLOCK_EVENT_CATEGORY
    assert f'"{browser.BLOCK_EVENT_CATEGORY}"' in ingest


# ---------------------------------------------------------------------------
# 8. Build identity (D-56) -- the orchestrator's build, never the reporter's
# ---------------------------------------------------------------------------


def log_started(conn, *, git_sha: str) -> None:
    from db.client import log_event

    log_event(conn, "orchestrator.started", git_sha=git_sha, pid=4242)


@pytest.mark.slow
def test_build_identity_the_orchestrator_records_its_sha_at_startup(clean_ops_tables):
    """
    The marker half. Without something written at startup there is nothing to
    compare a fresh checkout against, and the check is decorative.
    """
    from orchestrator.main import record_build_identity

    conn = clean_ops_tables
    recorded = record_build_identity(conn)

    row = conn.execute(
        "SELECT detail FROM events WHERE category = 'orchestrator.started'"
    ).fetchone()
    assert row is not None, "startup wrote no build marker"
    detail = row[0]
    if isinstance(detail, str):
        detail = json.loads(detail)
    assert detail["git_sha"] == recorded
    assert isinstance(detail["pid"], int)


@pytest.mark.slow
def test_build_identity_a_running_orchestrator_older_than_the_checkout_fires(
    clean_ops_tables, monkeypatch
):
    """
    The 2026-09-08 incident, made visible.

    The orchestrator ran an 80-minute-old build while every panel showed green.
    D-56's split into two services makes that confusion EASIER, not harder, so
    the defect it introduces has to be closed by design rather than by
    remembering to check.
    """
    conn = clean_ops_tables
    log_started(conn, git_sha="a" * 40)
    monkeypatch.setattr(health, "_current_git_sha", lambda: "b" * 40)

    findings = health.check_health(conn, FakeNotificationPort())

    assert "orchestrator.stale_build" in kinds(findings)
    stale = [f for f in findings if f.kind == "orchestrator.stale_build"][0]
    assert "restart" in stale.body.lower(), "a page that names no action gets scrolled past"
    assert stale.detail["running_sha"].startswith("a")
    assert stale.detail["checkout_sha"].startswith("b")


@pytest.mark.slow
def test_build_identity_an_orchestrator_on_the_current_checkout_is_not_a_finding(
    clean_ops_tables, monkeypatch
):
    conn = clean_ops_tables
    log_started(conn, git_sha="c" * 40)
    monkeypatch.setattr(health, "_current_git_sha", lambda: "c" * 40)

    assert "orchestrator.stale_build" not in kinds(
        health.check_health(conn, FakeNotificationPort())
    )


@pytest.mark.slow
def test_build_identity_the_latest_startup_wins_not_the_first(
    clean_ops_tables, monkeypatch
):
    """
    A restart onto the new build must CLEAR the finding. Reading the earliest
    marker would leave the alert firing forever after the operator did exactly
    what it asked for -- which teaches them the alert is broken.
    """
    conn = clean_ops_tables
    log_started(conn, git_sha="a" * 40)
    log_started(conn, git_sha="d" * 40)
    monkeypatch.setattr(health, "_current_git_sha", lambda: "d" * 40)

    assert "orchestrator.stale_build" not in kinds(
        health.check_health(conn, FakeNotificationPort())
    )


@pytest.mark.slow
def test_build_identity_a_machine_with_no_git_never_false_positives(
    clean_ops_tables, monkeypatch
):
    """
    `git rev-parse` can fail -- no git on PATH, a deployment from an archive,
    a permissions problem. An unreadable checkout is not evidence that the
    orchestrator is stale, and reporting it as one would page about the health
    check's own environment.
    """
    conn = clean_ops_tables
    log_started(conn, git_sha="a" * 40)
    monkeypatch.setattr(health, "_current_git_sha", lambda: None)

    assert "orchestrator.stale_build" not in kinds(
        health.check_health(conn, FakeNotificationPort())
    )


@pytest.mark.slow
def test_build_identity_an_orchestrator_that_never_started_is_not_a_stale_build(
    clean_ops_tables, monkeypatch
):
    """
    No startup marker means the orchestrator has not run since this check
    shipped -- or is not running at all, which `events.silent` already covers
    and covers better. Firing here would double-page one condition under two
    names.
    """
    conn = clean_ops_tables
    monkeypatch.setattr(health, "_current_git_sha", lambda: "e" * 40)

    assert "orchestrator.stale_build" not in kinds(
        health.check_health(conn, FakeNotificationPort())
    )


def test_build_identity_never_reads_the_reporting_processs_own_version():
    """
    D-56's actual property, and the one a behavioural test cannot see.

    The defect the split introduces is a health panel reporting the version of
    whatever process is ASKING. This check is immune by construction -- it
    compares a SHA the orchestrator wrote at its own startup against a fresh
    read of the checkout on disk, and never reads the calling process's
    identity at all -- but "immune by construction" is worth asserting, because
    the tempting one-line change (report our own SHA when there is no marker)
    would look like a robustness improvement and would silently reintroduce
    exactly the 2026-09-08 failure.
    """
    source = (REPO_ROOT / "ops" / "health.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    func = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "_build_identity"
    )
    body = ast.dump(func)

    for forbidden in ("__version__", "sys.executable", "sys.argv", "getpid"):
        assert forbidden not in body, forbidden


def test_build_identity_is_not_reachable_from_the_dashboard_process():
    """
    The structural half of D-56. The dashboard is a SEPARATE service; a route
    that ran this check would be computing "the current build" in the wrong
    process, which is the confusion the split is supposed to make impossible.
    The dashboard reads `health.finding` rows the orchestrator wrote.
    """
    dashboard = REPO_ROOT / "dashboard"
    if not dashboard.is_dir():
        pytest.skip("no dashboard package in this checkout")

    offenders = []
    for path in sorted(dashboard.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(
                "ops.health"
            ):
                offenders.append(f"{path.name}: from {node.module}")
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("ops.health"):
                        offenders.append(f"{path.name}: import {alias.name}")

    assert not offenders, (
        f"the dashboard must not run health checks in its own process: {offenders}"
    )


# ---------------------------------------------------------------------------
# Severity, and the marker that tells "0 findings" from "never ran"
# ---------------------------------------------------------------------------


def test_severity_every_kind_any_check_can_emit_has_one():
    expected = {
        "pipeline.stalled",
        "spend.refused",
        "events.silent",
        "dead_letter.unresolved",
        "intent.stale",
        "asset_bucket",
        "ffmpeg_toolchain",
        "credential.stale",
        "scrape.block_rate",
        "orchestrator.stale_build",
    }
    # The 2026-09-11 additions, written down here as the roster demands.
    expected |= {
        "backup.stale",
        "metrics.stream_silent",
        "publish.stuck",
        "approval.unanswered",
        "link_clicks.quiet",
        "link_clicks.unreadable",
        "pipeline.cadence_gap",
    }
    assert expected <= set(health.SEVERITY_BY_KIND)
    # `info` joined the vocabulary 2026-09-11 for readings-not-problems (the
    # link-click sensor's honest zero); check_health records info findings
    # and never pages them.
    assert set(health.SEVERITY_BY_KIND.values()) <= {"critical", "warning", "info"}


def test_severity_an_unmapped_kind_is_loud_by_default():
    """
    Loud by default, never silently downgraded. A finding kind added later
    without a severity entry has to page like the worst case, or the safe
    direction becomes the one you have to remember.
    """
    assert health.severity_for("something.nobody.mapped") == "critical"
    assert health.severity_for("pipeline.stalled") == "critical"


@pytest.mark.slow
def test_severity_the_health_checked_marker_is_written_even_with_zero_findings(
    clean_ops_tables,
):
    """
    07-06's health view has to tell "0 findings" from "the check never ran",
    and those look identical if the only evidence is an absence of
    `health.finding` rows.
    """
    conn = clean_ops_tables

    assert health.check_health(conn, FakeNotificationPort()) == []

    row = conn.execute(
        "SELECT detail FROM events WHERE category = 'health.checked' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert row is not None, "a run with nothing wrong still has to leave a marker"
    detail = row[0]
    if isinstance(detail, str):
        detail = json.loads(detail)
    assert detail["findings"] == 0
    assert detail["kinds"] == []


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


# ---------------------------------------------------------------------------
# 8b. The build marker actually resolves git (2026-09-17)
# ---------------------------------------------------------------------------
#
# EVERY TEST IN SECTION 8 MONKEYPATCHES `_current_git_sha`, which is exactly
# why this went unseen: they prove the COMPARISON and stub out the only part
# that was broken. In production `_current_git_sha` returned None on every
# call, so `git_sha` was null in every `orchestrator.started` event and
# `check_build_identity` -- which returns [] on a null sha -- has never been
# able to fire. The tests were green the whole time.


@pytest.mark.slow
def test_the_build_marker_resolves_a_real_sha_rather_than_returning_none():
    """
    The half section 8 stubs. If this returns None the stale-build check is
    decorative no matter how correct its comparison is.
    """
    sha = health._current_git_sha()
    assert sha is not None, (
        "git did not answer; the stale-build check cannot fire without a sha"
    )
    assert len(sha) == 40 and all(c in "0123456789abcdef" for c in sha)


def test_git_is_never_invoked_by_bare_name():
    """
    TRIPWIRE, and it is the defect's exact spelling.

    `subprocess.run(["git", ...], env=os_utility_env())` looks correct and
    works from an interactive shell, because Windows resolves a bare
    executable name against the CALLING process's PATH -- not the one handed
    to the child. `os_utility_env()`'s PATH is System32/Windows/Wbem, which has
    no git. So it answered for the operator and never for LocalSystem, which is
    the one caller that matters here.
    """
    source = (REPO_ROOT / "ops" / "health.py").read_text(encoding="utf-8")
    # Comments are stripped: the module DOCUMENTS the bare-name form as the
    # bug it fixed, and a tripwire that trips on its own explanation would be
    # removed by whoever hit it next.
    code = chr(10).join(
        line for line in source.splitlines() if not line.lstrip().startswith("#")
    )
    assert '["git", "rev-parse"' not in code
    assert '["git",' not in code, "git must never be argv[0] as a bare name"
    # The absolute path resolved by _resolve_git is argv[0]. The rest of the
    # argv is free to change -- `-c safe.directory=...` was added on
    # 2026-09-17 -- so this pins the RESOLUTION, which is the defect, and not
    # the whole command, which is not.
    assert "[git," in code, (
        "git must be invoked through an absolute path resolved by _resolve_git"
    )


def test_a_machine_wide_git_is_preferred_over_whatever_is_on_PATH(monkeypatch):
    """
    PATH is checked LAST. It answers for the operator and not for the service,
    so a hit there must never mask the machine-wide install that both can run.
    """
    monkeypatch.delenv(health.GIT_PATH_ENV, raising=False)
    monkeypatch.setattr(health.shutil, "which", lambda _: r"C:\Users\someone\git.exe")

    resolved = health._resolve_git()
    assert resolved is not None
    assert resolved in health._GIT_PATHS, (
        f"fell through to PATH ({resolved}) with a machine-wide git installed"
    )


def test_an_operator_override_wins_when_it_points_at_a_real_file(monkeypatch, tmp_path):
    """The escape hatch for an install this module cannot guess."""
    stand_in = tmp_path / "git.exe"
    stand_in.write_text("", encoding="utf-8")
    monkeypatch.setenv(health.GIT_PATH_ENV, str(stand_in))

    assert health._resolve_git() == str(stand_in)


def test_an_override_pointing_at_nothing_falls_through_rather_than_breaking(monkeypatch):
    """
    A stale override is a typo, not an instruction to give up -- the same
    posture `ops/cli_path.py` takes on its own env var.
    """
    monkeypatch.setenv(health.GIT_PATH_ENV, r"C:\nope\git.exe")
    assert health._resolve_git() in health._GIT_PATHS

# ---------------------------------------------------------------------------
# 8c. When git fails, the reason survives (2026-09-17, second attempt)
# ---------------------------------------------------------------------------
#
# THE FIRST FIX WAS NOT ENOUGH AND THE RESTART PROVED IT. Handing git an
# absolute path made it resolvable, and `orchestrator.started` STILL recorded
# `git_sha: null` after the 14:25 restart -- because the repo is owned by
# MOBILEDESK\dangh, the service runs as LocalSystem, and git refuses a repo
# owned by another user ("detected dubious ownership", exit 128).
#
# The deeper defect was not the ownership check. It was that a non-zero exit
# returned None with NO LOG LINE, so the only thing a restart could teach us
# was "still null". These tests exist because the previous round had no test
# that ran the failure path at all.


def test_a_failing_git_records_why_instead_of_returning_a_bare_none(monkeypatch):
    """
    A sensor that cannot say why it failed gets fixed by guessing, which is
    how this one stayed inert for its entire life while the suite was green.
    """
    import subprocess

    class Failed:
        returncode = 128
        stdout = ""
        stderr = (
            "fatal: detected dubious ownership in repository at "
            "'C:/Users/dangh/Projects/media'"
        )

    monkeypatch.setattr(health, "_resolve_git", lambda: r"C:\git.exe")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: Failed())

    assert health._current_git_sha() is None
    reason = health.last_git_failure()
    assert reason is not None
    assert "128" in reason
    assert "dubious ownership" in reason


def test_a_missing_git_is_a_different_reason_from_a_failing_one(monkeypatch):
    """
    "Not installed" and "installed and refused" need different fixes, so they
    must not collapse into the same null.
    """
    monkeypatch.setattr(health, "_resolve_git", lambda: None)
    assert health._current_git_sha() is None
    assert health.last_git_failure() == "git-not-found"


def test_a_successful_read_clears_the_previous_reason(monkeypatch):
    """
    A stale reason left behind a later success would report a healthy service
    as broken -- the mirror of the bug being fixed.
    """
    monkeypatch.setattr(health, "_resolve_git", lambda: None)
    health._current_git_sha()
    assert health.last_git_failure() is not None

    monkeypatch.undo()
    assert health._current_git_sha() is not None
    assert health.last_git_failure() is None


def test_the_ownership_exemption_is_scoped_to_this_repo_and_not_global():
    """
    TRIPWIRE. `safe.directory=*` would exempt every repository on the machine,
    and writing the exemption into a global gitconfig would widen it for every
    git command the machine ever runs -- both to fix one `rev-parse`. The flag
    is passed on the command line, scoped to REPO_ROOT.
    """
    source = (REPO_ROOT / "ops" / "health.py").read_text(encoding="utf-8")
    code = chr(10).join(
        line for line in source.splitlines() if not line.lstrip().startswith("#")
    )
    assert 'f"safe.directory={REPO_ROOT}"' in code
    assert "safe.directory=*" not in code
    assert "--global" not in code


def test_the_startup_marker_carries_the_reason_when_the_sha_is_absent():
    """
    `check_build_identity` returns [] on a null sha, so a null with no
    explanation is a check that is off with nothing saying so. The marker now
    records `git_sha_unavailable` alongside.
    """
    source = (REPO_ROOT / "orchestrator" / "main.py").read_text(encoding="utf-8")
    assert "git_sha_unavailable" in source
    assert "last_git_failure" in source
