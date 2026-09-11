"""
Operator-initiated regeneration: the one way a terminal item gets another go.

WHAT THESE TESTS GUARD
------------------------
`generation_stage.STATUS_GATE_FAILED` is terminal on purpose -- "an item that is
picked up forever is a credit loop wearing a retry's costume". `ops/regenerate.py`
exists because that left NO path at all, and its whole value is that it reopens
nothing: it clones. Every test here is about a way the clone could quietly become
the retry the terminal status forbids.

* The parent is never touched. Its status, its variant and the sandbox verdicts
  pointing at it are the evidence of what went wrong.
* The child gets its OWN uuid. REQ-001 keys idempotency on the content uuid, so
  a reused one would make a regeneration indistinguishable from a republish of
  the thing that failed.
* A non-terminal parent is refused -- two live items on one slot, paid twice.
* A parent with a live clone is refused. Without this the credit loop returns
  with a human holding the button.
* Only the FORMAT may be overridden. The calendar assigned the rest under
  REQ-012's exploration quota, and re-rolling a topic from a retry button is
  redesigning the week.
"""

from __future__ import annotations

import pytest

from ops.regenerate import (
    LIVE_STATUSES,
    TERMINAL_STATUSES,
    RegenerationAlreadyLive,
    RegenerationParentNotTerminal,
    RegenerationReasonRequired,
    regenerate_item,
)

REASON = "the direction charter now forbids legible card ranks"


@pytest.fixture()
def failed_item(clean_b5_tables, db_conn):
    """One gate_failed video item with a full attributes row."""
    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('regen-test', 'Regen Test', 'hobby', 'active') "
        "ON CONFLICT (slug) DO UPDATE SET status = 'active' RETURNING id"
    ).fetchone()[0]
    item_id = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, is_exploration, status) "
        "VALUES (%s, 'video', false, 'gate_failed') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    db_conn.execute(
        "INSERT INTO content_attributes (content_item_id, hook_type, format, "
        "topic_cluster, cta_type, length_bucket, time_block) "
        "VALUES (%s, 'scenario_setup', 'reel', 'game_trivia', 'share_prompt', "
        "'short', 'midday')",
        (item_id,),
    )
    db_conn.commit()
    return {"asset_id": asset_id, "item_id": item_id}


def test_the_parent_is_left_exactly_as_it_was(failed_item, db_conn):
    """
    The whole design. A regeneration that reopened the parent would BE the
    automatic retry the terminal status exists to forbid, just triggered by
    hand.
    """
    child = regenerate_item(
        db_conn, failed_item["item_id"], reason=REASON, author="operator:test"
    )
    db_conn.commit()
    parent_status = db_conn.execute(
        "SELECT status FROM content_items WHERE id = %s", (failed_item["item_id"],)
    ).fetchone()[0]
    assert parent_status == "gate_failed"
    assert child != failed_item["item_id"]


def test_the_child_gets_its_own_uuid(failed_item, db_conn):
    """
    REQ-001 keys idempotency on the content uuid. A shared one would make the
    publish guard read a regeneration as a republish of the failed item.
    """
    child = regenerate_item(
        db_conn, failed_item["item_id"], reason=REASON, author="operator:test"
    )
    db_conn.commit()
    uuids = db_conn.execute(
        "SELECT uuid::text FROM content_items WHERE id = ANY(%s)",
        ([failed_item["item_id"], child],),
    ).fetchall()
    assert len({u[0] for u in uuids}) == 2


def test_the_calendars_attributes_are_cloned_not_re_rolled(failed_item, db_conn):
    child = regenerate_item(
        db_conn, failed_item["item_id"], reason=REASON, author="operator:test"
    )
    db_conn.commit()
    rows = db_conn.execute(
        "SELECT hook_type, format, topic_cluster, cta_type, length_bucket, "
        "time_block FROM content_attributes WHERE content_item_id = ANY(%s)",
        ([failed_item["item_id"], child],),
    ).fetchall()
    assert len(rows) == 2
    assert rows[0] == rows[1]


def test_only_the_format_may_be_overridden(failed_item, db_conn):
    """
    A reel retried as a story is the point of the parameter. Everything else
    stays: re-rolling a topic from a retry button redesigns the week that
    REQ-012's quota allocated.
    """
    child = regenerate_item(
        db_conn,
        failed_item["item_id"],
        reason=REASON,
        author="operator:test",
        content_format="story_video",
    )
    db_conn.commit()
    row = db_conn.execute(
        "SELECT format, topic_cluster, hook_type FROM content_attributes "
        "WHERE content_item_id = %s",
        (child,),
    ).fetchone()
    assert row[0] == "story_video"
    assert (row[1], row[2]) == ("game_trivia", "scenario_setup")


@pytest.mark.parametrize("status", ("planned", "draft", "approved", "generated"))
def test_a_parent_that_has_not_finished_failing_is_refused(
    failed_item, db_conn, status
):
    """
    The expensive mistake. A waiting item cloned is one calendar slot with two
    live items on it, and both get generated at full price.
    """
    db_conn.execute(
        "UPDATE content_items SET status = %s WHERE id = %s",
        (status, failed_item["item_id"]),
    )
    with pytest.raises(RegenerationParentNotTerminal):
        regenerate_item(
            db_conn, failed_item["item_id"], reason=REASON, author="operator:test"
        )


def test_a_second_live_clone_is_refused(failed_item, db_conn):
    """
    Where the credit loop comes back if nobody checks. The first clone is
    'planned' -- live -- so the second ask must be refused rather than queued.
    """
    regenerate_item(
        db_conn, failed_item["item_id"], reason=REASON, author="operator:test"
    )
    db_conn.commit()
    with pytest.raises(RegenerationAlreadyLive):
        regenerate_item(
            db_conn, failed_item["item_id"], reason=REASON, author="operator:test"
        )


def test_a_clone_that_also_failed_does_not_block_another_attempt(
    failed_item, db_conn
):
    """
    The other half, and the one a too-strict guard gets wrong: once the clone
    has ALSO finished terminally, the operator may try again. Blocking forever
    would make the fix-and-retry loop a one-shot.
    """
    first = regenerate_item(
        db_conn, failed_item["item_id"], reason=REASON, author="operator:test"
    )
    db_conn.execute(
        "UPDATE content_items SET status = 'gate_failed' WHERE id = %s", (first,)
    )
    db_conn.commit()
    second = regenerate_item(
        db_conn, failed_item["item_id"], reason=REASON, author="operator:test"
    )
    assert second != first


def test_a_regeneration_without_a_reason_is_refused(failed_item, db_conn):
    with pytest.raises(RegenerationReasonRequired):
        regenerate_item(
            db_conn, failed_item["item_id"], reason="   ", author="operator:test"
        )


def test_the_lineage_is_queryable(failed_item, db_conn):
    """
    Why this is a table and not only an event: the `already live` guard READS
    it, and a guard that scans the event log gets slower and less certain as
    the log grows.
    """
    child = regenerate_item(
        db_conn,
        failed_item["item_id"],
        reason="a specific reason worth finding later",
        author="operator:test",
    )
    db_conn.commit()
    row = db_conn.execute(
        "SELECT parent_item_id, reason, author FROM content_regenerations "
        "WHERE child_item_id = %s",
        (child,),
    ).fetchone()
    assert row[0] == failed_item["item_id"]
    assert row[1] == "a specific reason worth finding later"
    assert row[2] == "operator:test"


def test_terminal_and_live_statuses_do_not_overlap():
    """
    Non-vacuity for the two refusals. If a status were in both lists, a parent
    could be simultaneously clonable and blocking, and which test passed would
    depend on evaluation order rather than on the rule.
    """
    assert not set(TERMINAL_STATUSES) & set(LIVE_STATUSES)
