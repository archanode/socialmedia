"""
Stopping an item whose generation is still in flight.

Operator, 2026-09-14: four videos were mid-render against briefs already known
to carry the back-to-back card defect, each spending ten credits a clip every
thirty minutes to finish something certain to be rejected. Neither existing
operator tool covers that case -- `decline_item` judges FINISHED work and
`regenerate_item` clones a TERMINAL parent.
"""

from __future__ import annotations

import pytest

from generation.pipeline import pending_variants
from ops.cancel_item import (
    CANCELLED,
    CancelReasonRequired,
    NotCancellable,
    cancel_item,
)
from ops.regenerate import TERMINAL_STATUSES

REASON = "brief carries the back-to-back card defect"


@pytest.fixture()
def in_flight(clean_b5_tables, db_conn):
    """An item mid-render: some clips completed, some still running."""
    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('cancel-test', 'Cancel Test', 'hobby', 'active') "
        "ON CONFLICT (slug) DO UPDATE SET status = 'active' RETURNING id"
    ).fetchone()[0]
    item_id = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, is_exploration, status) "
        "VALUES (%s, 'video', false, 'planned') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    variant_id = db_conn.execute(
        "INSERT INTO content_variants (content_item_id, label) "
        "VALUES (%s, 'v1') RETURNING id",
        (item_id,),
    ).fetchone()[0]
    for status in ("completed", "completed", "running"):
        db_conn.execute(
            "INSERT INTO generation_jobs (variant_id, provider, model, "
            "request_json, status) VALUES (%s, 'higgsfield', "
            "'kling3_0_turbo', '{}'::jsonb, %s)",
            (variant_id, status),
        )
    db_conn.commit()
    return {"asset_id": asset_id, "item_id": item_id, "variant_id": variant_id}


def test_the_variant_leaves_the_resume_set(in_flight, db_conn):
    """
    The whole point. `pending_variants` keys on the VARIANT -- `asset_path IS
    NULL` plus any job in ('submitted','running','completed') -- and never
    reads `content_items.status`. Marking the item terminal without moving the
    job rows leaves it resuming on every tick, still spending.
    """
    assert in_flight["variant_id"] in pending_variants(
        db_conn, in_flight["asset_id"]
    )

    cancel_item(db_conn, in_flight["item_id"], reason=REASON, author="operator")
    db_conn.commit()

    assert in_flight["variant_id"] not in pending_variants(
        db_conn, in_flight["asset_id"]
    )


def test_COMPLETED_jobs_are_cancelled_too_not_only_the_running_ones(
    in_flight, db_conn
):
    """
    The trap this function exists to avoid. `_abandon_variant` scopes its
    update to ('submitted','running') because that is the right set for its own
    case -- but `pending_variants`' allowlist also contains 'completed', so
    leaving the finished clips alone would keep the variant resuming with its
    already-rendered work.
    """
    result = cancel_item(
        db_conn, in_flight["item_id"], reason=REASON, author="operator"
    )
    db_conn.commit()
    assert len(result["jobs_cancelled"]) == 3

    rows = db_conn.execute(
        "SELECT DISTINCT status FROM generation_jobs WHERE variant_id = %s",
        (in_flight["variant_id"],),
    ).fetchall()
    assert [r[0] for r in rows] == [CANCELLED]


def test_the_item_ends_terminal_and_regeneratable(in_flight, db_conn):
    """
    Cancelling is usually followed by regenerating -- the reason for stopping
    is normally that the BRIEF was wrong, and a clone gets a fresh one. So the
    status it lands on has to be one `regenerate_item` accepts.
    """
    cancel_item(db_conn, in_flight["item_id"], reason=REASON, author="operator")
    db_conn.commit()
    status = db_conn.execute(
        "SELECT status FROM content_items WHERE id = %s", (in_flight["item_id"],)
    ).fetchone()[0]
    assert status == CANCELLED
    assert CANCELLED in TERMINAL_STATUSES


def test_a_reason_is_required(in_flight, db_conn):
    """It forfeits credits already spent; the row must say why."""
    with pytest.raises(CancelReasonRequired):
        cancel_item(db_conn, in_flight["item_id"], reason="   ", author="op")


def test_cancelling_twice_refuses_rather_than_logging_it_again(
    in_flight, db_conn
):
    cancel_item(db_conn, in_flight["item_id"], reason=REASON, author="operator")
    db_conn.commit()
    with pytest.raises(NotCancellable):
        cancel_item(db_conn, in_flight["item_id"], reason=REASON, author="op")


def test_finished_work_is_declines_business_not_this(in_flight, db_conn):
    """
    `generated` and `approved` are deliberately outside the cancellable set.
    Routing them here would lose the distinction between "we stopped paying for
    this" and "we paid, looked at it, and said no".
    """
    db_conn.execute(
        "UPDATE content_items SET status = 'generated' WHERE id = %s",
        (in_flight["item_id"],),
    )
    db_conn.commit()
    with pytest.raises(NotCancellable, match="decline_item"):
        cancel_item(db_conn, in_flight["item_id"], reason=REASON, author="op")


def test_the_reason_is_recorded_on_the_job_rows_and_as_an_event(
    in_flight, db_conn
):
    cancel_item(db_conn, in_flight["item_id"], reason=REASON, author="operator")
    db_conn.commit()

    err = db_conn.execute(
        "SELECT error FROM generation_jobs WHERE variant_id = %s LIMIT 1",
        (in_flight["variant_id"],),
    ).fetchone()[0]
    assert REASON in err

    detail = db_conn.execute(
        "SELECT detail FROM events WHERE category = 'generation.item_cancelled' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    assert detail["content_item_id"] == in_flight["item_id"]
    assert detail["reason"] == REASON
    assert detail["previous_status"] == "planned"
