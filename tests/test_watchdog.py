"""
The external dead-man's switch (ops/watchdog.py, 2026-09-11).

What can be tested without killing the service: the two checks' verdict
logic, the token scrubbing, the fail-open cooldown file, and the drift check
on the secret-entry spellings this module deliberately restates instead of
importing (NOT importing the notifier stack is its design -- a deploy that
broke `notify` must not break the page about it).
"""

from __future__ import annotations

import datetime as dt

import pytest

from ops import watchdog


# ---------------------------------------------------------------------------
# Drift checks on the deliberate duplications
# ---------------------------------------------------------------------------


def test_the_secret_entry_spellings_match_the_notifier_stack():
    """
    Restated on purpose, drift-checked here: the watchdog must read the SAME
    stored secrets `notify/telegram.py` writes its config against, without
    importing it at runtime.
    """
    from notify import telegram

    assert watchdog.TOKEN_ENTRY == telegram.TOKEN_ENTRY
    assert watchdog.CHAT_ID_ENTRY == telegram.CHAT_ID_ENTRY


def test_the_service_name_matches_the_restart_command_health_pages_quote():
    import ops.health as health_module
    import pathlib

    source = pathlib.Path(health_module.__file__).read_text(encoding="utf-8")
    assert watchdog.SERVICE_NAME in source


# ---------------------------------------------------------------------------
# Scrubbing -- T-01-22, re-implemented because telegram.py is not imported
# ---------------------------------------------------------------------------


def test_token_shaped_text_is_scrubbed():
    dirty = (
        "HTTP Error 401: https://api.telegram.org/bot1234567:AAE-abc_DEF/sendMessage"
    )
    clean = watchdog._scrub(dirty)
    assert "1234567:AAE" not in clean
    assert "bot<REDACTED>" in clean


# ---------------------------------------------------------------------------
# The checks' verdicts
# ---------------------------------------------------------------------------


def test_a_running_service_is_quiet(monkeypatch):
    class _Done:
        returncode = 0
        stdout = "SERVICE_NAME: MediaSystemOrchestrator\n  STATE : 4  RUNNING\n"
        stderr = ""

    monkeypatch.setattr(
        watchdog.subprocess, "run", lambda *a, **k: _Done()
    )
    assert watchdog.check_service_running() is None


def test_a_stopped_service_is_a_problem(monkeypatch):
    class _Done:
        returncode = 0
        stdout = "SERVICE_NAME: MediaSystemOrchestrator\n  STATE : 1  STOPPED\n"
        stderr = ""

    monkeypatch.setattr(watchdog.subprocess, "run", lambda *a, **k: _Done())
    problem = watchdog.check_service_running()
    assert problem is not None and "STOPPED" in problem


@pytest.mark.slow
def test_a_fresh_health_marker_is_quiet(clean_ops_tables):
    conn = clean_ops_tables
    conn.execute(
        "INSERT INTO events (category, detail) VALUES ('health.checked', '{}')"
    )
    assert watchdog.check_health_marker_age() is None


@pytest.mark.slow
def test_a_stale_health_marker_is_a_problem(clean_ops_tables):
    conn = clean_ops_tables
    conn.execute(
        "INSERT INTO events (category, detail, ts) VALUES "
        "('health.checked', '{}', now() - make_interval(mins => %s))",
        (watchdog.HEALTH_CHECKED_STALE_MINUTES + 5,),
    )
    problem = watchdog.check_health_marker_age()
    assert problem is not None and "health.checked" in problem


@pytest.mark.slow
def test_no_marker_ever_is_the_day_zero_state_and_stays_quiet(clean_ops_tables):
    assert watchdog.check_health_marker_age() is None


def test_an_unreachable_database_is_itself_the_problem(monkeypatch):
    import db.client as db_client

    def _no_db():
        raise ConnectionError("pooler gone")

    monkeypatch.setattr(db_client, "get_conn", _no_db)
    problem = watchdog.check_health_marker_age()
    assert problem is not None and "database" in problem


# ---------------------------------------------------------------------------
# The page, the cooldown file, and fail-open
# ---------------------------------------------------------------------------


def test_problems_page_once_per_cooldown(monkeypatch, tmp_path):
    monkeypatch.setattr(watchdog, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(watchdog, "check_service_running", lambda: "it is down")
    monkeypatch.setattr(watchdog, "check_health_marker_age", lambda: None)
    sent = []
    monkeypatch.setattr(watchdog, "send_page", lambda text: sent.append(text) or True)

    first = watchdog.run_watchdog()
    second = watchdog.run_watchdog()

    assert first == ["it is down"] and second == ["it is down"]
    assert len(sent) == 1, "the second run is inside the cooldown"
    assert watchdog.SERVICE_NAME in sent[0]


def test_an_unreadable_state_file_fails_open(monkeypatch, tmp_path):
    state = tmp_path / "state.json"
    state.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(watchdog, "STATE_FILE", state)

    assert watchdog._cooldown_active(dt.datetime.now(dt.UTC)) is False


def test_a_recent_page_holds_the_cooldown(monkeypatch, tmp_path):
    monkeypatch.setattr(watchdog, "STATE_FILE", tmp_path / "state.json")
    now = dt.datetime.now(dt.UTC)
    watchdog._record_page(now)
    assert watchdog._cooldown_active(now + dt.timedelta(hours=1)) is True
    assert (
        watchdog._cooldown_active(
            now + dt.timedelta(hours=watchdog.PAGE_COOLDOWN_HOURS + 1)
        )
        is False
    )


def test_dry_run_reports_and_pages_nobody(monkeypatch, tmp_path):
    monkeypatch.setattr(watchdog, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(watchdog, "check_service_running", lambda: "down")
    monkeypatch.setattr(watchdog, "check_health_marker_age", lambda: "stale")
    monkeypatch.setattr(
        watchdog, "send_page", lambda text: pytest.fail("dry run must not page")
    )

    problems = watchdog.run_watchdog(dry_run=True)

    assert problems == ["down", "stale"]


def test_healthy_checks_page_nobody(monkeypatch):
    monkeypatch.setattr(watchdog, "check_service_running", lambda: None)
    monkeypatch.setattr(watchdog, "check_health_marker_age", lambda: None)
    monkeypatch.setattr(
        watchdog, "send_page", lambda text: pytest.fail("healthy must not page")
    )

    assert watchdog.run_watchdog() == []
