"""
The reaping-race CAS on terminal stage transitions, and the durable failure path.

Two 2026-09-11 review findings live here:

* A spurious reap could DOUBLE-EXECUTE a stage: the heartbeater swallowed
  every error bare, the reaper flipped the silent stage to 'interrupted', a
  second resume re-ran it -- and the slow original's terminal UPDATE had no
  status predicate, so it overwrote whatever the second execution had
  written. `complete_stage`/`fail_stage` now carry `AND status = 'running'`
  and refuse (loudly, `StaleStageTransition`) on zero rows.

* If the FAILURE path itself failed -- the classic case being the pooled
  connection under the stage dying, which kills the stage AND the
  `fail_stage` after it -- the dead letter and the page were both lost, and
  the run looped with fresh spend. `_record_stage_failure_durably` retries
  both on a FRESH connection.
"""

from __future__ import annotations

import logging

import pytest

from connectors.fakes.fake_notification import FakeNotificationPort
from orchestrator import state_machine
from orchestrator.state_machine import (
    StaleStageTransition,
    claim_stage,
    complete_stage,
    create_run,
    fail_stage,
    load_stages,
)


def _one_stage(conn) -> int:
    run_id = create_run(conn, None, "tracer", ["collect"])
    return int(load_stages(conn, run_id)[0]["id"])


# ---------------------------------------------------------------------------
# The CAS predicate on terminal transitions
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_a_claimed_stage_completes_normally(clean_ops_tables):
    conn = clean_ops_tables
    stage_id = _one_stage(conn)
    assert claim_stage(conn, stage_id)

    complete_stage(conn, stage_id, {"ok": True})

    status = conn.execute(
        "SELECT status FROM pipeline_stages WHERE id = %s", (stage_id,)
    ).fetchone()[0]
    assert status == "completed"


@pytest.mark.slow
def test_completing_an_unclaimed_stage_is_refused(clean_ops_tables):
    """A 'pending' stage was never claimed; completing it skips the protocol."""
    conn = clean_ops_tables
    stage_id = _one_stage(conn)

    with pytest.raises(StaleStageTransition):
        complete_stage(conn, stage_id, {"ok": True})

    status = conn.execute(
        "SELECT status FROM pipeline_stages WHERE id = %s", (stage_id,)
    ).fetchone()[0]
    assert status == "pending", "the refusal must not have written anything"


@pytest.mark.slow
def test_the_slow_loser_cannot_complete_a_reaped_stage(clean_ops_tables):
    """
    THE RACE ITSELF. Process A claims; the reaper flips the stage to
    'interrupted' (A's heartbeats stopped); A then finishes its body and
    tries to complete. Before the predicate, that write landed and marked a
    stage another resume may be re-executing 'completed'.
    """
    conn = clean_ops_tables
    stage_id = _one_stage(conn)
    assert claim_stage(conn, stage_id)
    # The reaper's write, verbatim in effect.
    conn.execute(
        "UPDATE pipeline_stages SET status = 'interrupted' WHERE id = %s",
        (stage_id,),
    )

    with pytest.raises(StaleStageTransition):
        complete_stage(conn, stage_id, {"ok": True})

    status = conn.execute(
        "SELECT status FROM pipeline_stages WHERE id = %s", (stage_id,)
    ).fetchone()[0]
    assert status == "interrupted", "the loser's write must not have landed"


@pytest.mark.slow
def test_the_slow_loser_cannot_fail_a_stage_someone_else_finished(clean_ops_tables):
    """
    The other direction: the second execution already COMPLETED the stage,
    and the slow original's failure must not stamp 'failed' (and a dead
    letter, and retry_count) over finished work.
    """
    conn = clean_ops_tables
    stage_id = _one_stage(conn)
    assert claim_stage(conn, stage_id)
    complete_stage(conn, stage_id, {"ok": True})

    with pytest.raises(StaleStageTransition):
        fail_stage(conn, stage_id, {"error": "the slow loser's verdict"})

    status, retries = conn.execute(
        "SELECT status, retry_count FROM pipeline_stages WHERE id = %s",
        (stage_id,),
    ).fetchone()
    assert status == "completed"
    assert retries == 0
    dead = conn.execute(
        "SELECT count(*) FROM dead_letter WHERE stage_id = %s", (stage_id,)
    ).fetchone()[0]
    assert dead == 0, "a refused failure must not write a dead letter"


@pytest.mark.slow
def test_a_missing_stage_is_still_a_lookup_error(clean_ops_tables):
    """The old contract survives: a bogus id is a caller bug, named as one."""
    conn = clean_ops_tables
    with pytest.raises(LookupError):
        complete_stage(conn, 999_999_999, {})
    with pytest.raises(LookupError):
        fail_stage(conn, 999_999_999, {"error": "x"})


# ---------------------------------------------------------------------------
# The heartbeater says so before the reaper acts
# ---------------------------------------------------------------------------


def test_the_heartbeater_logs_after_consecutive_failures(monkeypatch, caplog):
    """
    The bare `except: pass` this replaces meant a heartbeater that had been
    dead for a stage's whole life left no trace before the spurious reap.
    Three consecutive failures now log, with the cause, at WARNING+.
    """
    beats = {"n": 0}

    def _always_broken():
        beats["n"] += 1
        raise ConnectionError("the pool is a corpse")

    monkeypatch.setattr(state_machine, "get_conn", _always_broken)
    monkeypatch.setattr(state_machine, "HEARTBEAT_INTERVAL_SECONDS", 0.01)

    hb = state_machine._Heartbeater(run_id=1, stage_id=2)
    with caplog.at_level(logging.ERROR, logger="orchestrator.state_machine"):
        with hb:
            # Enough wall time for well over FAILURE_LOG_THRESHOLD beats.
            import time

            deadline = time.monotonic() + 2.0
            while (
                beats["n"] < state_machine._Heartbeater.FAILURE_LOG_THRESHOLD + 1
                and time.monotonic() < deadline
            ):
                time.sleep(0.01)
    hb._thread.join(timeout=2.0)

    assert beats["n"] >= state_machine._Heartbeater.FAILURE_LOG_THRESHOLD
    assert any(
        "heartbeat for run 1 stage 2 has failed" in record.message
        for record in caplog.records
    ), caplog.text


# ---------------------------------------------------------------------------
# The failure path survives the failing connection
# ---------------------------------------------------------------------------


class _DeadConnection:
    """Everything raises, the way a pooled corpse does."""

    def transaction(self):
        raise ConnectionError("consuming input failed: server closed the connection")

    def execute(self, *a, **k):
        raise ConnectionError("consuming input failed: server closed the connection")

    def commit(self):
        raise ConnectionError("consuming input failed: server closed the connection")


@pytest.mark.slow
def test_a_dead_connection_does_not_lose_the_dead_letter_or_the_page(
    clean_ops_tables,
):
    """
    fail_stage on the run's own (dead) connection raises; the helper must
    write the dead letter AND deliver the page on a fresh connection, so the
    one failure the state machine exists to make durable is not the one it
    records nothing for.
    """
    conn = clean_ops_tables
    # clean_ops_tables does not cover the page-dedupe table, and a slot left
    # by an earlier test would suppress this test's page for the wrong reason.
    conn.execute("TRUNCATE operator_pages")
    stage_id = _one_stage(conn)
    assert claim_stage(conn, stage_id)
    notifier = FakeNotificationPort()

    state_machine._record_stage_failure_durably(
        notifier,
        _DeadConnection(),
        stage_id,
        {"error": "ValueError: boom", "stage": "collect"},
        title="Pipeline stage failed: collect",
        body_text="ValueError: boom",
        run_id=1,
        stage="collect",
        category="ValueError",
    )

    status = conn.execute(
        "SELECT status FROM pipeline_stages WHERE id = %s", (stage_id,)
    ).fetchone()[0]
    assert status == "failed"
    dead = conn.execute(
        "SELECT count(*) FROM dead_letter WHERE stage_id = %s", (stage_id,)
    ).fetchone()[0]
    assert dead == 1
    assert len(notifier.pages) == 1
    assert "collect" in notifier.pages[0]["title"]


@pytest.mark.slow
def test_a_stage_no_longer_ours_is_left_alone_by_the_failure_path(
    clean_ops_tables,
):
    """
    StaleStageTransition is a semantic refusal, not a transport failure: no
    fresh-connection retry, no dead letter, no page -- the other execution's
    record stands.
    """
    conn = clean_ops_tables
    stage_id = _one_stage(conn)
    assert claim_stage(conn, stage_id)
    complete_stage(conn, stage_id, {"ok": True})
    notifier = FakeNotificationPort()

    state_machine._record_stage_failure_durably(
        notifier,
        conn,
        stage_id,
        {"error": "ValueError: late", "stage": "collect"},
        title="Pipeline stage failed: collect",
        body_text="ValueError: late",
        run_id=1,
        stage="collect",
        category="ValueError",
    )

    assert notifier.pages == []
    dead = conn.execute(
        "SELECT count(*) FROM dead_letter WHERE stage_id = %s", (stage_id,)
    ).fetchone()[0]
    assert dead == 0
