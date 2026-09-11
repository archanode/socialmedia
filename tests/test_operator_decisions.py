"""
Late taps, rejections that stick, and one pending question per item.

Three failures from the 2026-09-11 review, all in the same small machine:

* A REJECTED item stayed `generated`. The approvals row said no, the item's
  status did not, and `due_for_publication` reads the status -- so the operator
  was re-asked about the same rejected post every ten minutes, forever.
* A LATE TAP was consumed and destroyed. `_await_operator_decision` is the only
  getUpdates consumer and advances the offset past every update it reads, so a
  valid approve/reject for any OTHER item vanished: acknowledged to Telegram,
  applied nowhere, and the item's pending row then suppressed every future ask.
* TWO askers could open two pending rows for one item -- check-then-insert has
  a TOCTOU window -- giving the operator two live button sets for one decision.

The fixes under test: rejection writes `status='declined'` with the decision;
stray callbacks are recorded on their own approvals row (and the button
answered); each tick DRAINS the queue before asking; migration 027's partial
unique index makes the double-ask unrepresentable and `request_approval`
handles the conflict by reusing the pending row without paging again.
"""

from __future__ import annotations

import pytest

from ops.publish_tick import decided_awaiting_publish, due_for_publication
from publish.orchestrator import (
    ChannelTarget,
    NotApproved,
    approve_and_begin,
    drain_operator_decisions,
    request_approval,
)
from ops.submit import build_post_info
from tests.conftest import seed_content_attributes
from tests.test_publish_idempotency import (  # 02-01's proven doubles
    OPERATOR_CHAT,
    STRANGER_CHAT,
    ApprovalNotifier,
    _seed_asset,
    _seed_channel,
)

CAPTION = "A quiet hand of gin rummy. Made with AI."


@pytest.fixture()
def board(clean_b5_tables):
    """One asset, one active gated Instagram channel."""
    conn = clean_b5_tables
    asset_id = _seed_asset(conn, slug="decisions-asset")
    channel_id = _seed_channel(conn, asset_id, "@dec_ig")
    return conn, asset_id, channel_id


def _item(conn, asset_id, status="generated"):
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image', %s) RETURNING id",
        (asset_id, status),
    ).fetchone()[0]
    seed_content_attributes(conn, item_id)
    return item_id


def _queue_callback(notifier, verb, item_id, chat=OPERATOR_CHAT):
    """Put a button press in the fake's queue without a request_approval."""
    update_id = notifier._next_update_id
    notifier._next_update_id += 1
    notifier._pending.append(
        {
            "update_id": update_id,
            "callback_query": {
                "id": f"cb-{update_id}",
                "data": f"{verb}:{item_id}",
                "message": {"chat": {"id": chat}},
            },
        }
    )


def _target(channel_id):
    return ChannelTarget(
        channel_id=channel_id,
        platform="instagram",
        post_info=build_post_info("instagram", CAPTION),
    )


# ---------------------------------------------------------------------------
# Rejection actually ends the conversation
# ---------------------------------------------------------------------------


def test_a_rejection_declines_the_item_and_stops_the_re_ask(board):
    """
    THE NAG LOOP. decision='rejected' alone left status='generated', and
    `due_for_publication` selects on status -- so the fix must land in BOTH
    places, and the query must go quiet.
    """
    conn, asset_id, channel_id = board
    item_id = _item(conn, asset_id)

    with pytest.raises(NotApproved):
        approve_and_begin(
            conn, item_id, [_target(channel_id)], ApprovalNotifier(decision="reject")
        )

    status, decision = conn.execute(
        "SELECT i.status, a.decision FROM content_items i "
        "JOIN approvals a ON a.content_item_id = i.id WHERE i.id = %s",
        (item_id,),
    ).fetchone()
    assert status == "declined"
    assert decision == "rejected"
    assert due_for_publication(conn, asset_id, limit=10) == []


def test_an_old_style_rejected_row_is_excluded_belt_and_braces(board):
    """
    Rows rejected BEFORE the status fix existed: decision='rejected', item
    still 'generated'. The new NOT EXISTS clause is what protects them.
    """
    conn, asset_id, _channel = board
    item_id = _item(conn, asset_id)
    conn.execute(
        "INSERT INTO approvals (content_item_id, decision, decided_at, decided_via) "
        "VALUES (%s, 'rejected', now(), 'telegram')",
        (item_id,),
    )
    assert due_for_publication(conn, asset_id, limit=10) == []


# ---------------------------------------------------------------------------
# Stray taps: recorded, answered, acted on
# ---------------------------------------------------------------------------


def test_a_late_approve_for_another_item_is_recorded_not_destroyed(board):
    """
    The tap that used to vanish. While item A's approval is being polled, an
    operator-verified approve for item B (whose ask timed out earlier, leaving
    a pending row) arrives in the same queue. It must land on B's row, B's
    button must stop spinning, and the next tick must see B as publishable
    WITHOUT re-asking.
    """
    conn, asset_id, channel_id = board
    item_a = _item(conn, asset_id)
    item_b = _item(conn, asset_id)
    approval_b = request_approval(conn, item_b, None)  # the timed-out ask's row

    notifier = ApprovalNotifier(decision="approve")
    _queue_callback(notifier, "approve", item_b)  # arrives BEFORE A's answer

    outcome = approve_and_begin(conn, item_a, [_target(channel_id)], notifier)
    assert outcome.decision == "approved"

    decision = conn.execute(
        "SELECT decision FROM approvals WHERE id = %s", (approval_b,)
    ).fetchone()[0]
    assert decision == "approved"
    # Both buttons answered: the stray one and item A's own.
    assert len(notifier.answered) == 2
    # The pickup read finds B; the re-ask read must NOT. (A is in the pickup
    # read too, legitimately: this test drives `approve_and_begin` directly,
    # and the status flip to 'approved' belongs to the submit paths above it.)
    assert item_b in decided_awaiting_publish(conn, asset_id, limit=10)
    assert item_b not in due_for_publication(conn, asset_id, limit=10)


def test_a_late_reject_for_another_item_declines_it(board):
    conn, asset_id, channel_id = board
    item_a = _item(conn, asset_id)
    item_b = _item(conn, asset_id)
    request_approval(conn, item_b, None)

    notifier = ApprovalNotifier(decision="approve")
    _queue_callback(notifier, "reject", item_b)

    approve_and_begin(conn, item_a, [_target(channel_id)], notifier)

    status, decision = conn.execute(
        "SELECT i.status, a.decision FROM content_items i "
        "JOIN approvals a ON a.content_item_id = i.id WHERE i.id = %s",
        (item_b,),
    ).fetchone()
    assert status == "declined"
    assert decision == "rejected"
    assert item_b not in decided_awaiting_publish(conn, asset_id, limit=10)


def test_a_stray_tap_from_a_stranger_is_ignored(board):
    """T-01-23 holds on the stray path too: the gate runs before any write."""
    conn, asset_id, channel_id = board
    item_a = _item(conn, asset_id)
    item_b = _item(conn, asset_id)
    approval_b = request_approval(conn, item_b, None)

    notifier = ApprovalNotifier(decision="approve")
    _queue_callback(notifier, "approve", item_b, chat=STRANGER_CHAT)

    approve_and_begin(conn, item_a, [_target(channel_id)], notifier)

    decision = conn.execute(
        "SELECT decision FROM approvals WHERE id = %s", (approval_b,)
    ).fetchone()[0]
    assert decision is None, "a stranger's tap decided a publication"


def test_a_stray_tap_with_nothing_pending_is_answered_and_logged(board):
    conn, asset_id, channel_id = board
    item_a = _item(conn, asset_id)
    ghost_item = _item(conn, asset_id)  # exists, but nobody asked about it

    notifier = ApprovalNotifier(decision="approve")
    _queue_callback(notifier, "approve", ghost_item)

    approve_and_begin(conn, item_a, [_target(channel_id)], notifier)

    assert len(notifier.answered) == 2  # the ghost tap's button stopped spinning
    count = conn.execute(
        "SELECT count(*) FROM events WHERE category = 'publish.stray_callback_ignored'"
    ).fetchone()[0]
    assert count == 1


def test_a_stray_reject_never_overwrites_a_decided_row(board):
    """
    Fix 8's allowlist, exercised where it can actually be reached: the reject
    write carries `AND decision IS NULL`, so a replayed tap against a row a
    human already approved changes nothing and is reported as already-decided.
    """
    conn, asset_id, channel_id = board
    item_a = _item(conn, asset_id)
    item_b = _item(conn, asset_id)
    approval_b = request_approval(conn, item_b, None)
    conn.execute(
        "UPDATE approvals SET decision = 'approved', decided_at = now(), "
        "decided_via = 'dashboard' WHERE id = %s",
        (approval_b,),
    )

    notifier = ApprovalNotifier(decision="approve")
    _queue_callback(notifier, "reject", item_b)

    approve_and_begin(conn, item_a, [_target(channel_id)], notifier)

    decision, via = conn.execute(
        "SELECT decision, decided_via FROM approvals WHERE id = %s", (approval_b,)
    ).fetchone()
    assert (decision, via) == ("approved", "dashboard"), "the audit trail moved"
    status = conn.execute(
        "SELECT status FROM content_items WHERE id = %s", (item_b,)
    ).fetchone()[0]
    assert status == "generated", "a decided row's item was declined anyway"


# ---------------------------------------------------------------------------
# The drain: taps between ticks are applied before anyone is asked
# ---------------------------------------------------------------------------


def test_drain_applies_queued_decisions(board):
    conn, asset_id, _channel = board
    item_id = _item(conn, asset_id)
    approval_id = request_approval(conn, item_id, None)

    notifier = ApprovalNotifier(decision=None)  # nobody is being asked
    _queue_callback(notifier, "approve", item_id)

    summary = drain_operator_decisions(conn, notifier)
    assert summary["applied"] == [
        {"content_item_id": item_id, "decision": "approved"}
    ]
    decision = conn.execute(
        "SELECT decision FROM approvals WHERE id = %s", (approval_id,)
    ).fetchone()[0]
    assert decision == "approved"


def test_drain_is_bounded_and_survives_an_empty_queue(board):
    conn, _asset_id, _channel = board
    assert drain_operator_decisions(conn, ApprovalNotifier(decision=None)) == {
        "applied": []
    }


# ---------------------------------------------------------------------------
# One pending question per item (migration 027)
# ---------------------------------------------------------------------------


def test_a_second_ask_reuses_the_pending_row_and_does_not_page_again(board):
    """
    The double-ask race, closed at the database. The second asker gets the
    FIRST row's id back and sends nothing: a second identical push per race is
    the alert-fatigue failure the no-re-ask design exists to avoid.
    """
    conn, asset_id, _channel = board
    item_id = _item(conn, asset_id)

    first_notifier = ApprovalNotifier(decision=None)
    second_notifier = ApprovalNotifier(decision=None)
    first = request_approval(conn, item_id, first_notifier)
    second = request_approval(conn, item_id, second_notifier)

    assert first == second
    assert len(first_notifier.requests) == 1
    assert second_notifier.requests == [], "the losing asker paged anyway"
    count = conn.execute(
        "SELECT count(*) FROM approvals WHERE content_item_id = %s "
        "AND decision IS NULL",
        (item_id,),
    ).fetchone()[0]
    assert count == 1


def test_a_decided_row_does_not_block_a_fresh_ask(board):
    """Uniqueness holds over the OPEN question only -- history may repeat."""
    conn, asset_id, _channel = board
    item_id = _item(conn, asset_id)
    conn.execute(
        "INSERT INTO approvals (content_item_id, decision, decided_at, decided_via) "
        "VALUES (%s, 'rejected', now(), 'telegram')",
        (item_id,),
    )
    fresh = request_approval(conn, item_id, None)
    assert fresh is not None
