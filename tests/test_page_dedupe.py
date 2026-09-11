"""
A repeating fault pages once; a NEW fault always pages.

WHY THIS EXISTS. On 2026-09-11 `claude.exe` was missing from LocalSystem's PATH
and the generation stage paged Telegram every thirty minutes for hours with a
byte-identical error. The operator: "please fix these generation problems so
they don't keep happening all the time."

WHAT THESE TESTS ARE REALLY GUARDING is the other direction. Suppression is the
dangerous half of this feature: a bug here does not produce noise, it produces
SILENCE during an incident, and nobody notices a page that never arrived. So
most of this file is about pages that must still get through.
"""

from __future__ import annotations

import datetime as dt

import pytest

from orchestrator import state_machine as sm


class Pager:
    """Records what would have reached the operator."""

    def __init__(self) -> None:
        self.pages: list[tuple[str, str, dict]] = []

    def page(self, title: str, body: str, **meta) -> None:
        self.pages.append((title, body, meta))


@pytest.fixture()
def pager(clean_ops_tables, db_conn):
    db_conn.execute("DELETE FROM operator_pages")
    db_conn.commit()
    return Pager()


def test_the_first_page_always_goes_out(pager, db_conn):
    sm.page_operator(pager, db_conn, "Pipeline stage failed: generate",
                     "CLINotFoundError: ...", stage="generate",
                     category="CLINotFoundError")
    assert len(pager.pages) == 1


def test_an_identical_repeat_is_suppressed(pager, db_conn):
    """The actual complaint: six identical messages, thirty minutes apart."""
    for _ in range(6):
        sm.page_operator(pager, db_conn, "Pipeline stage failed: generate",
                         "CLINotFoundError: ...", stage="generate",
                         category="CLINotFoundError")
    assert len(pager.pages) == 1


def test_the_ids_in_the_body_do_not_defeat_the_dedupe(pager, db_conn):
    """
    THE BUG A NAIVE IMPLEMENTATION HAS. Every repeat carries a different
    run_id and stage_id, so a key built from the message text would dedupe
    nothing at all -- which is the behaviour being fixed, reimplemented.
    """
    for run_id in range(1364, 1370):
        sm.page_operator(pager, db_conn, "Pipeline stage failed: generate",
                         f"CLINotFoundError: ... run_id={run_id}",
                         run_id=run_id, stage="generate",
                         category="CLINotFoundError")
    assert len(pager.pages) == 1


def test_a_different_error_class_on_the_same_stage_still_pages(pager, db_conn):
    """
    The dangerous case. The stage was failing on CLINotFoundError for hours;
    if it starts failing on something else, that is NEW information and
    swallowing it would hide a second fault behind the first.
    """
    sm.page_operator(pager, db_conn, "Pipeline stage failed: generate",
                     "CLINotFoundError: ...", stage="generate",
                     category="CLINotFoundError")
    sm.page_operator(pager, db_conn, "Pipeline stage failed: generate",
                     "ResultError: budget", stage="generate",
                     category="ResultError")
    assert len(pager.pages) == 2


def test_a_different_stage_with_the_same_error_still_pages(pager, db_conn):
    sm.page_operator(pager, db_conn, "Pipeline stage failed: generate",
                     "CLINotFoundError", stage="generate",
                     category="CLINotFoundError")
    sm.page_operator(pager, db_conn, "Pipeline stage failed: research",
                     "CLINotFoundError", stage="research",
                     category="CLINotFoundError")
    assert len(pager.pages) == 2


def test_the_cooldown_expiring_pages_again_with_the_suppressed_count(
    pager, db_conn
):
    """
    Silence has to turn back into information, or a still-broken system is
    simply forgotten. The re-page carries what it stands for.
    """
    for _ in range(4):
        sm.page_operator(pager, db_conn, "Pipeline stage failed: generate",
                         "CLINotFoundError", stage="generate",
                         category="CLINotFoundError")
    assert len(pager.pages) == 1

    db_conn.execute(
        "UPDATE operator_pages SET last_paged_at = now() - INTERVAL '7 hours'"
    )
    db_conn.commit()

    sm.page_operator(pager, db_conn, "Pipeline stage failed: generate",
                     "CLINotFoundError", stage="generate",
                     category="CLINotFoundError")
    assert len(pager.pages) == 2
    assert "3 more like this" in pager.pages[1][1]


def test_an_explicit_none_key_never_dedupes(pager, db_conn):
    """An escape hatch for a caller who knows every occurrence matters."""
    for _ in range(3):
        sm.page_operator(pager, db_conn, "unique", "body",
                         stage="generate", category="X", dedupe_key=None)
    assert len(pager.pages) == 3


def test_the_dedupe_key_never_reaches_the_notifier(pager, db_conn):
    """Bookkeeping, not content. It must not appear in the operator's message."""
    sm.page_operator(pager, db_conn, "t", "b", stage="generate",
                     category="X", dedupe_key="generate:X")
    assert "dedupe_key" not in pager.pages[0][2]


def test_it_fails_OPEN_when_the_bookkeeping_breaks(pager, monkeypatch, db_conn):
    """
    THE MOST IMPORTANT TEST HERE. A suppressor that swallows alerts when the
    database is unhappy is exactly the wrong thing to own during an incident --
    the database being unhappy is when you most need to be told.
    """
    def explode(*_a, **_k):
        raise RuntimeError("operator_pages is on fire")

    monkeypatch.setattr(sm, "_claim_page_slot", explode)
    sm.page_operator(pager, db_conn, "Pipeline stage failed: generate",
                     "something", stage="generate", category="X")
    assert len(pager.pages) == 1


def test_a_page_that_cannot_be_delivered_is_still_recorded(pager, db_conn):
    """
    The pre-existing guarantee, re-checked because dedupe now runs before the
    send: "the operator was never told" must stay answerable by query.
    """
    class Broken:
        def page(self, *_a, **_k):
            raise RuntimeError("telegram down")

    sm.page_operator(Broken(), db_conn, "t", "b", stage="generate", category="X")
    count = db_conn.execute(
        "SELECT count(*) FROM events WHERE category = 'page.failed'"
    ).fetchone()[0]
    assert count >= 1


def test_the_cooldown_is_longer_than_the_generation_tick():
    """
    Non-vacuity. A cooldown shorter than the tick interval would suppress
    nothing -- every tick would clear it -- and this whole file would pass
    while the operator kept getting paged every thirty minutes.
    """
    from orchestrator.scheduler import GENERATION_INTERVAL_MINUTES

    assert sm.PAGE_COOLDOWN > dt.timedelta(minutes=GENERATION_INTERVAL_MINUTES)
