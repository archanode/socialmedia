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
    DECLINABLE_STATUSES,
    DeclineReasonRequired,
    NotDeclinable,
    LIVE_STATUSES,
    decline_item,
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


# ---------------------------------------------------------------------------
# Declining: the terminal status that means nothing is broken
# ---------------------------------------------------------------------------


def test_declining_makes_a_generated_item_regenerable(failed_item, db_conn):
    """
    The gap this closed. `regenerate_item` refuses a live parent, and
    `generated` is live -- so publishable work a human judged unfit had nowhere
    to go. Declining is the recorded decision that moves it to terminal, after
    which the ordinary regeneration path applies.
    """
    db_conn.execute(
        "UPDATE content_items SET status = 'generated' WHERE id = %s",
        (failed_item["item_id"],),
    )
    with pytest.raises(RegenerationParentNotTerminal):
        regenerate_item(db_conn, failed_item["item_id"], reason=REASON,
                        author="cmo:test")

    decline_item(db_conn, failed_item["item_id"], reason="cards invisible",
                 author="cmo:test")
    child = regenerate_item(db_conn, failed_item["item_id"], reason=REASON,
                            author="cmo:test")
    db_conn.commit()
    assert child != failed_item["item_id"]


def test_a_decline_records_why_because_nothing_else_does(failed_item, db_conn):
    """
    Every other terminal status carries machine-readable evidence -- a failed
    gate in `qa_json`, a refused payload. A decline carries nothing but the
    sentence, so without it the row says only that somebody did not like it.
    """
    db_conn.execute(
        "UPDATE content_items SET status = 'generated' WHERE id = %s",
        (failed_item["item_id"],),
    )
    with pytest.raises(DeclineReasonRequired):
        decline_item(db_conn, failed_item["item_id"], reason="  ",
                     author="cmo:test")


@pytest.mark.parametrize("status", ("planned", "draft", "gate_failed"))
def test_only_finished_work_can_be_declined(failed_item, db_conn, status):
    """
    Before `generated` there is no creative to judge; after a real terminal
    status, overwriting it would destroy the record of how the item actually
    ended -- a gate failure relabelled as taste.
    """
    db_conn.execute(
        "UPDATE content_items SET status = %s WHERE id = %s",
        (status, failed_item["item_id"]),
    )
    with pytest.raises(NotDeclinable):
        decline_item(db_conn, failed_item["item_id"], reason="no",
                     author="cmo:test")


def test_declined_is_spelled_differently_from_every_other_ending():
    """
    `generation_stage` keeps these distinct on purpose: an operator reading the
    status column needs to know whether a rule refused the work, a channel
    refused the payload, or a person simply judged it not good enough. Only the
    last means nothing is broken.
    """
    from orchestrator.stages.generation_stage import (
        STATUS_DECLINED,
        STATUS_GATE_FAILED,
    )

    assert len({STATUS_DECLINED, STATUS_GATE_FAILED, "refused"}) == 3
    assert STATUS_DECLINED in TERMINAL_STATUSES

# ---------------------------------------------------------------------------
# A retired parent is never cloned (2026-09-19)
# ---------------------------------------------------------------------------


class _LineageConn:
    """Returns one (strategy_id, status) row, or None for no lineage."""

    def __init__(self, row):
        self._row = row

    def execute(self, *_a, **_k):
        row = self._row

        class _Cur:
            def fetchone(self):
                return row

        return _Cur()


def test_an_item_from_a_rolled_back_strategy_is_refused():
    """
    MY OWN MISTAKE, 2026-09-18. Word-match's `gate_failed` pile holds two eras
    that are indistinguishable by status: six items from the contaminated
    09-14 cascade that wrote gin rummy tactics for a WORD GAME (strategies 37
    and 38, rolled back), and eight from the clean re-run. I cloned item 54 out
    of the contaminated half without looking and produced item 76 with
    `topic_cluster: hand_puzzle` -- for a game with no hands and no cards.

    It never reached a page, and not because anything stopped it on purpose:
    the publish-side gate check refused it over an unrelated advisory-gate bug.
    A post is not kept off a brand page by luck twice.
    """
    from ops.regenerate import RegenerationParentRetired, _refuse_retired_parent

    with pytest.raises(RegenerationParentRetired) as excinfo:
        _refuse_retired_parent(_LineageConn((37, "rolled_back")), 54)
    assert "ROLLED BACK" in str(excinfo.value)
    assert "37" in str(excinfo.value)


@pytest.mark.parametrize("status", ["draft", "active", "superseded"])
def test_a_live_strategy_is_cloneable(status):
    from ops.regenerate import _refuse_retired_parent

    _refuse_retired_parent(_LineageConn((45, status)), 60)  # must not raise


def test_an_item_with_no_lineage_is_allowed():
    """
    `run_submit`'s hand-made items have no tactic and no strategy. Refusing
    them would refuse a shape this function exists to serve -- only an
    explicitly rolled-back strategy is a refusal.
    """
    from ops.regenerate import _refuse_retired_parent

    _refuse_retired_parent(_LineageConn(None), 1)  # must not raise


def test_the_guard_runs_before_the_parent_is_read():
    """
    Ordering, because a refusal that happens after the clone has been shaped is
    a refusal that can be skipped by a future reordering.
    """
    import inspect

    from ops import regenerate

    src = inspect.getsource(regenerate.regenerate_item)
    assert src.index("_refuse_retired_parent") < src.index("SELECT id, asset_id")


def test_a_parent_with_no_attributes_is_refused_without_leaving_a_child(failed_item, db_conn):
    """
    2026-10-16: E4 item 521 failed before its calendar wrote an attributes row.
    `regenerate_item` INSERTed the child first, then raised on the missing
    attributes -- and the half-made child (531) survived, doubling the slot.
    """
    item = failed_item["item_id"]
    db_conn.execute("DELETE FROM content_attributes WHERE content_item_id = %s", (item,))
    db_conn.commit()
    before = db_conn.execute("SELECT count(*) FROM content_items").fetchone()[0]
    with pytest.raises(ValueError, match="no attributes row"):
        regenerate_item(db_conn, item, reason=REASON, author="test")
    db_conn.commit()
    assert db_conn.execute("SELECT count(*) FROM content_items").fetchone()[0] == before
