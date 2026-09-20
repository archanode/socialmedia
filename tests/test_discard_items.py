"""
Archiving dead content items, and the statuses that must survive the sweep.

THE RISK THIS FILE IS ABOUT is not that a dead item stays on the calendar. It is
that a LIVE one is swept with it -- and the live one that looks deadest is
`needs_reconciliation`, which means nobody yet knows whether the vendor produced
bytes we already paid for.

That is not hypothetical. On 2026-09-20 two ginrummysuper items sat at
`needs_reconciliation` and read exactly like the rest of the backlog; the
provider was asked and both jobs came back `completed`. Sweeping them would have
discarded two paid renders and left two empty calendar slots that looked
deliberate.
"""

from __future__ import annotations

import pytest

from ops.discard_items import (
    DISCARDABLE_STATUSES,
    DISCARDED,
    DiscardReasonRequired,
    dead_items,
    discard_dead_items,
)

REASON = "calendar clean-up; these reached a terminal status and never ran"
AUTHOR = "tests"


@pytest.fixture()
def asset(clean_b5_tables):
    conn = clean_b5_tables
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('discard-test', 'Discard Test', 'games', 'active') "
        "ON CONFLICT (slug) DO UPDATE SET status = 'active' RETURNING id"
    ).fetchone()[0]
    conn.commit()
    return conn, asset_id


def item(conn, asset_id, status: str) -> int:
    return conn.execute(
        "INSERT INTO content_items (asset_id, kind, status, planned_for) "
        "VALUES (%s, 'image', %s, now()) RETURNING id",
        (asset_id, status),
    ).fetchone()[0]


def status_of(conn, item_id: int) -> str:
    return conn.execute(
        "SELECT status FROM content_items WHERE id = %s", (item_id,)
    ).fetchone()[0]


# ---------------------------------------------------------------------------
# 1. What must NOT be swept
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "status,why",
    [
        ("needs_reconciliation", "nobody knows if we paid for bytes that exist"),
        ("planned", "in flight; ops/cancel_item.py is its path"),
        ("draft", "in flight"),
        ("generated", "waiting to be published"),
        ("approved", "already published"),
    ],
)
def test_a_live_item_is_never_archived(asset, status, why):
    """
    Named one by one rather than expressed as "not terminal", so adding a status
    later is a decision somebody makes rather than one that happens.

    `needs_reconciliation` is the row that matters: it is the only status that
    looks dead and is not, and the cost of getting it wrong is paid work thrown
    away. Two real items were in exactly that state on 2026-09-20 and both
    turned out to have completed renders.
    """
    conn, asset_id = asset
    live = item(conn, asset_id, status)

    assert live not in {row["id"] for row in dead_items(conn)}, why
    # And even asked for BY ID -- a stale list, or somebody pasting ids -- the
    # UPDATE's own status filter refuses it.
    assert discard_dead_items(conn, [live], reason=REASON, author=AUTHOR) == []
    assert status_of(conn, live) == status


# ---------------------------------------------------------------------------
# 2. What is
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", DISCARDABLE_STATUSES)
def test_every_dead_status_is_archived(asset, status):
    conn, asset_id = asset
    dead = item(conn, asset_id, status)

    assert dead in {row["id"] for row in dead_items(conn)}
    assert discard_dead_items(conn, [dead], reason=REASON, author=AUTHOR) == [dead]
    assert status_of(conn, dead) == DISCARDED


def test_the_return_is_what_changed_not_what_was_asked(asset):
    """
    Passing an id that is already archived, or one that is live, is the normal
    way this gets used wrong -- two people clearing the same backlog, or a list
    from a query run ten minutes ago. A caller that believed it archived thirty
    when it archived one would report a cleaner queue than exists.
    """
    conn, asset_id = asset
    dead = item(conn, asset_id, "gate_failed")
    live = item(conn, asset_id, "generated")

    assert discard_dead_items(conn, [dead, live], reason=REASON, author=AUTHOR) == [
        dead
    ]
    # Second time round it changes nothing: already archived is not re-archived.
    assert discard_dead_items(conn, [dead], reason=REASON, author=AUTHOR) == []


def test_archiving_without_a_reason_is_refused(asset):
    """
    `ops/deadletter.py`'s rule, and it bites harder here: a discarded item can
    no longer be regenerated (`ops.regenerate.TERMINAL_STATUSES` excludes
    `discarded`), so this row is all a later reader gets.
    """
    conn, asset_id = asset
    dead = item(conn, asset_id, "gate_failed")
    with pytest.raises(DiscardReasonRequired):
        discard_dead_items(conn, [dead], reason="   ", author=AUTHOR)
    assert status_of(conn, dead) == "gate_failed"


def test_the_sweep_is_recorded_as_an_event(asset):
    """An archive nobody can trace is a deletion with better manners."""
    conn, asset_id = asset
    dead = item(conn, asset_id, "refused")
    discard_dead_items(conn, [dead], reason=REASON, author=AUTHOR)

    detail = conn.execute(
        "SELECT detail FROM events WHERE category = 'content.items_discarded' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    payload = detail if isinstance(detail, dict) else __import__("json").loads(detail)
    assert dead in payload["content_item_ids"]
    assert payload["reason"] == REASON
    assert payload["author"] == AUTHOR


def test_discarded_is_not_regenerable_which_is_why_the_reason_matters():
    """
    Stated as a test because it is the consequence that makes the reason
    load-bearing rather than good manners.
    """
    from ops.regenerate import TERMINAL_STATUSES

    assert DISCARDED not in TERMINAL_STATUSES
