"""
The trigger-path failure backoff (2026-09-11).

The hole it closes: `ACTIVE_RUN_STATUSES` rightly excludes 'failed', so every
scheduled tick after a failure found no active run, created a FRESH one, and
re-ran the same doomed stage with fresh spend -- every thirty minutes,
indefinitely. `retry_count` was written and read by nothing. The gate in
`orchestrator/main._create_or_resume_with_backoff` is the reader: while
FAILURE_BACKOFF_THRESHOLD unresolved dead letters stand for one
(asset, pipeline) inside FAILURE_BACKOFF_WINDOW_HOURS, no fresh run opens.
"""

from __future__ import annotations

import pytest

from connectors.fakes.fake_notification import FakeNotificationPort
from orchestrator import main as orchestrator_main
from orchestrator.state_machine import (
    claim_stage,
    complete_stage,
    create_run,
    fail_stage,
    find_active_run,
    load_stages,
    sync_run_status,
)

PIPELINE = "tracer"  # any registered pipeline shape works; tracer has no asset


def _one_failed_run(conn) -> int:
    """Create a run, fail its first stage properly, and derive run status."""
    run_id = create_run(conn, None, PIPELINE, ["collect"])
    stage_id = int(load_stages(conn, run_id)[0]["id"])
    assert claim_stage(conn, stage_id)
    fail_stage(conn, stage_id, {"error": "RuntimeError: same crash again"})
    sync_run_status(conn, run_id)
    return run_id


@pytest.fixture()
def clean_pages(clean_ops_tables):
    """clean_ops_tables plus the page-dedupe table these assertions rely on."""
    clean_ops_tables.execute("TRUNCATE operator_pages")
    return clean_ops_tables


@pytest.mark.slow
def test_below_the_threshold_a_fresh_run_is_created(clean_pages):
    conn = clean_pages
    for _ in range(orchestrator_main.FAILURE_BACKOFF_THRESHOLD - 1):
        _one_failed_run(conn)
    notifier = FakeNotificationPort()

    run_id = orchestrator_main._create_or_resume_with_backoff(
        conn, notifier, None, "tracer", PIPELINE
    )

    assert run_id is not None
    assert notifier.pages == []


@pytest.mark.slow
def test_at_the_threshold_no_fresh_run_is_created_and_one_page_goes_out(
    clean_pages,
):
    conn = clean_pages
    for _ in range(orchestrator_main.FAILURE_BACKOFF_THRESHOLD):
        _one_failed_run(conn)
    runs_before = conn.execute("SELECT count(*) FROM pipeline_runs").fetchone()[0]
    notifier = FakeNotificationPort()

    refused = orchestrator_main._create_or_resume_with_backoff(
        conn, notifier, None, "tracer", PIPELINE
    )
    refused_again = orchestrator_main._create_or_resume_with_backoff(
        conn, notifier, None, "tracer", PIPELINE
    )

    assert refused is None and refused_again is None
    runs_after = conn.execute("SELECT count(*) FROM pipeline_runs").fetchone()[0]
    assert runs_after == runs_before, "no fresh run may open while the gate holds"
    # One page, not one per tick: the second refusal is deduped.
    assert len(notifier.pages) == 1
    # And a forensic event per refused tick, so 'why did nothing run' stays
    # answerable by query.
    skips = conn.execute(
        "SELECT count(*) FROM events WHERE category = %s",
        (f"{PIPELINE}.tick_skipped_backoff",),
    ).fetchone()[0]
    assert skips == 2


@pytest.mark.slow
def test_resolving_the_dead_letters_reopens_the_gate(clean_pages):
    """The operator's documented verb -- resolved_at -- is what resumes ticks."""
    conn = clean_pages
    for _ in range(orchestrator_main.FAILURE_BACKOFF_THRESHOLD):
        _one_failed_run(conn)
    conn.execute("UPDATE dead_letter SET resolved_at = now()")
    notifier = FakeNotificationPort()

    run_id = orchestrator_main._create_or_resume_with_backoff(
        conn, notifier, None, "tracer", PIPELINE
    )

    assert run_id is not None
    assert notifier.pages == []


@pytest.mark.slow
def test_failures_older_than_the_window_do_not_hold_the_gate(clean_pages):
    conn = clean_pages
    for _ in range(orchestrator_main.FAILURE_BACKOFF_THRESHOLD):
        _one_failed_run(conn)
    conn.execute(
        "UPDATE dead_letter SET surfaced_at = now() - make_interval(hours => %s)",
        (orchestrator_main.FAILURE_BACKOFF_WINDOW_HOURS + 1,),
    )
    notifier = FakeNotificationPort()

    run_id = orchestrator_main._create_or_resume_with_backoff(
        conn, notifier, None, "tracer", PIPELINE
    )

    assert run_id is not None


@pytest.mark.slow
def test_an_active_run_is_resumed_even_while_the_gate_holds(clean_pages):
    """
    The backoff gates CREATION only. An interrupted run is owed work already
    paid for, and refusing to resume it would abandon that work while looking
    like prudence.
    """
    conn = clean_pages
    for _ in range(orchestrator_main.FAILURE_BACKOFF_THRESHOLD):
        _one_failed_run(conn)
    interrupted = create_run(conn, None, PIPELINE, ["collect"])
    conn.execute(
        "UPDATE pipeline_runs SET status = 'interrupted' WHERE id = %s",
        (interrupted,),
    )
    conn.execute(
        "UPDATE pipeline_stages SET status = 'interrupted' WHERE run_id = %s",
        (interrupted,),
    )
    assert find_active_run(conn, None, PIPELINE) == interrupted
    notifier = FakeNotificationPort()

    run_id = orchestrator_main._create_or_resume_with_backoff(
        conn, notifier, None, "tracer", PIPELINE
    )

    assert run_id == interrupted
    assert notifier.pages == []


def _one_completed_run_with_item_dead_letters(conn, *, count: int = 1) -> int:
    """
    A run that SUCCEEDED while dead-lettering per-ITEM outcomes.

    The generation stage's real shape, not an invention: a gate refusal with no
    stochastic attempt left (`generation.gates_refused_the_variant`) and a
    parked unresumable variant both insert a `dead_letter` row against the
    stage they are standing in and then `continue`, so the stage completes and
    `sync_run_status` derives 'completed'. Compare `_one_failed_run`, where
    `fail_stage` writes the row AND sets the stage 'failed'.
    """
    run_id = create_run(conn, None, PIPELINE, ["collect"])
    stage_id = int(load_stages(conn, run_id)[0]["id"])
    assert claim_stage(conn, stage_id)
    for _ in range(count):
        conn.execute(
            "INSERT INTO dead_letter (stage_id, error_payload) VALUES "
            "(%s, '{\"error\": \"generation.gates_refused_the_variant\"}')",
            (stage_id,),
        )
    complete_stage(conn, stage_id, {"gate_failed": [1]})
    sync_run_status(conn, run_id)
    return run_id


@pytest.mark.slow
def test_item_dead_letters_from_completed_stages_do_not_hold_the_gate(clean_pages):
    """
    A refused render is a handled outcome, not a failing pipeline.

    Three stochastic gate refusals in six hours is a normal afternoon for an
    image model, and each one leaves an unresolved dead letter on a stage that
    COMPLETED. Counting those benched ginrummysuper's generation for six hours
    with 22 items queued -- every tick 'skipped: failure_backoff', `cadence.gap`
    quiet because a skip is not a gap, and a page saying the pipeline was
    failing repeatedly when nothing had failed.
    """
    conn = clean_pages
    for _ in range(orchestrator_main.FAILURE_BACKOFF_THRESHOLD):
        _one_completed_run_with_item_dead_letters(conn)
    notifier = FakeNotificationPort()

    run_id = orchestrator_main._create_or_resume_with_backoff(
        conn, notifier, None, "tracer", PIPELINE
    )

    assert run_id is not None, (
        "dead letters recorded by stages that COMPLETED are handled per-item "
        "outcomes; they must not stop a fresh run from opening"
    )
    assert notifier.pages == []


@pytest.mark.slow
def test_a_failed_stage_still_holds_the_gate_alongside_item_dead_letters(clean_pages):
    """
    The narrowing must not weaken the case the gate was built for: the
    2026-09-23 `ScreenNotFound` ESCAPED the stage, so it went through
    `fail_stage` and is still counted, however many handled per-item rows sit
    beside it.
    """
    conn = clean_pages
    _one_completed_run_with_item_dead_letters(conn, count=5)
    for _ in range(orchestrator_main.FAILURE_BACKOFF_THRESHOLD):
        _one_failed_run(conn)
    notifier = FakeNotificationPort()

    assert (
        orchestrator_main._create_or_resume_with_backoff(
            conn, notifier, None, "tracer", PIPELINE
        )
        is None
    )
