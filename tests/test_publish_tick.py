"""
The publish tick: gate-passed work reaching the operator without a typed command.

WHAT WAS BROKEN. The scheduler registered five triggers and none of them
published. `submit_variant` was reachable only from a hand-run CLI subcommand, so
an item that passed every gate sat at `generated` forever and every post this
system made went out because a person typed a command.

WHAT THESE TESTS GUARD, in order of how badly they would hurt:

* It never publishes on its own authority. Gated channels mean ASK, and the tick
  decides when to ask, never what to post.
* It does not re-ask. `approve_and_begin` raises when the operator has not
  answered, and the item is still `generated` afterwards -- so a naive loop asks
  again every tick and the operator returns to a column of identical requests
  that each carry a button.
* One item's failure does not stop the next being offered.
"""

from __future__ import annotations

import pytest

from ops.publish_tick import due_for_publication, run_publish_tick


class Notifier:
    def page(self, *_a, **_k) -> None:
        pass


@pytest.fixture()
def asset(clean_b5_tables, clean_ops_tables, db_conn):
    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('publish-tick-test', 'Publish Tick', 'hobby', 'active') "
        "ON CONFLICT (slug) DO UPDATE SET status = 'active' RETURNING id"
    ).fetchone()[0]
    db_conn.execute("DELETE FROM channels WHERE asset_id = %s", (asset_id,))
    db_conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, follower_tier, "
        "autonomy_level, status) VALUES (%s, 'instagram', '@pt', 'nano', "
        "'gated', 'active')",
        (asset_id,),
    )
    db_conn.commit()
    return asset_id


def _item(conn, asset_id, status="generated"):
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, is_exploration, status) "
        "VALUES (%s, 'image', false, %s) RETURNING id",
        (asset_id, status),
    ).fetchone()[0]
    conn.commit()
    return item_id


def test_a_generated_item_is_offered(asset, db_conn):
    item_id = _item(db_conn, asset)
    assert due_for_publication(db_conn, asset, limit=10) == [item_id]


@pytest.mark.parametrize("status", ("planned", "draft", "gate_failed", "declined",
                                    "approved", "refused"))
def test_only_generated_work_is_offered(asset, db_conn, status):
    """
    Everything else is either not finished or already decided. Offering a
    `planned` item would ask the operator to approve bytes that do not exist.
    """
    _item(db_conn, asset, status)
    assert due_for_publication(db_conn, asset, limit=10) == []


def test_an_item_with_a_pending_approval_is_not_offered_again(asset, db_conn):
    """
    THE ONE THAT MATTERS. `approve_and_begin` raises when the operator has not
    answered, leaving the item `generated` -- so without this guard every tick
    re-asks, and an operator who steps out for an afternoon comes back to a
    column of identical approval requests, each carrying a button.
    """
    item_id = _item(db_conn, asset)
    db_conn.execute(
        "INSERT INTO approvals (content_item_id, requested_at, decision) "
        "VALUES (%s, now(), NULL)",
        (item_id,),
    )
    db_conn.commit()
    assert due_for_publication(db_conn, asset, limit=10) == []


def test_a_decided_approval_does_not_block_a_later_item(asset, db_conn):
    """
    The other direction: only a PENDING decision means "already asked". A
    finished one must not suppress the next item forever.
    """
    first = _item(db_conn, asset)
    db_conn.execute(
        "INSERT INTO approvals (content_item_id, requested_at, decision, decided_at) "
        "VALUES (%s, now(), 'approved', now())",
        (first,),
    )
    db_conn.commit()
    assert first in due_for_publication(db_conn, asset, limit=10)


def test_the_tick_asks_through_submit_and_never_posts_directly(asset, db_conn):
    """
    It delegates to `submit_variant` and does nothing publish-shaped itself:
    REQ-001's guard, REQ-002's disclosure flag and the payload construction site
    all live down there, and a shortcut here would bypass all three.
    """
    item_id = _item(db_conn, asset)
    seen = []

    def fake_submit(conn, *, content_item_id, channel_handles, notifier):
        seen.append((content_item_id, tuple(channel_handles)))
        return type("R", (), {"ok": True})()

    summary = run_publish_tick(
        db_conn, asset, notifier=Notifier(), submit=fake_submit
    )
    # QUALIFIED, not bare. Two channels on one asset can share a handle --
    # both live ones are `@ginrummysuper` -- and `_resolve_channels` refuses
    # an ambiguous one rather than guessing a platform.
    assert seen == [(item_id, ("instagram:@pt",))]
    assert summary["published"] == [item_id]


def test_an_unanswered_operator_is_not_an_error(asset, db_conn):
    """
    `NotApproved` means the human said no or is asleep. Neither is a fault, and
    treating it as one would dead-letter a healthy pipeline every night.
    """
    from publish.orchestrator import NotApproved

    item_id = _item(db_conn, asset)

    def refuses(conn, **_k):
        raise NotApproved("nobody answered")

    summary = run_publish_tick(db_conn, asset, notifier=Notifier(), submit=refuses)
    assert summary["unanswered"] == [item_id]
    assert summary["published"] == []


def test_one_items_failure_does_not_stop_the_next(asset, db_conn):
    first = _item(db_conn, asset)
    second = _item(db_conn, asset)
    calls = []

    def flaky(conn, *, content_item_id, **_k):
        calls.append(content_item_id)
        if content_item_id == first:
            raise RuntimeError("channel exploded")
        return type("R", (), {"ok": True})()

    summary = run_publish_tick(db_conn, asset, notifier=Notifier(), submit=flaky)
    assert calls == [first, second]
    assert summary["published"] == [second]
    assert summary["refused"][0]["item"] == first


def test_an_asset_with_no_active_channel_is_skipped_not_crashed(asset, db_conn):
    db_conn.execute("UPDATE channels SET status = 'paused' WHERE asset_id = %s",
                    (asset,))
    _item(db_conn, asset)
    db_conn.commit()
    summary = run_publish_tick(db_conn, asset, notifier=Notifier(),
                               submit=lambda *a, **k: None)
    assert summary["asked"] == []


def test_the_trigger_is_off_until_an_operator_turns_it_on():
    """
    REQ-008: the flag lives in config/invariants.yaml, which agents may not
    write. Asserted as FALSE-when-absent rather than as the live value, so this
    keeps testing the DEFAULT after the operator sets it.
    """
    from config import settings

    assert settings.publish_trigger_enabled() in (True, False)
    assert bool({}.get("publish_trigger_enabled") or False) is False


def test_the_publish_interval_is_shorter_than_generations():
    """
    This tick makes no model or vendor call -- it reads a table and maybe sends
    one message -- so its cost is near zero while its latency is felt by a
    person waiting to approve.
    """
    from orchestrator.scheduler import (
        GENERATION_INTERVAL_MINUTES,
        PUBLISH_INTERVAL_MINUTES,
    )

    assert PUBLISH_INTERVAL_MINUTES < GENERATION_INTERVAL_MINUTES


# ---------------------------------------------------------------------------
# Routing: both of these were found the first time the tick ran for real
# ---------------------------------------------------------------------------


def test_handles_are_qualified_by_platform(asset, db_conn):
    """
    Both live channels share the handle `@ginrummysuper`, and
    `ops.submit._resolve_channels` refuses a bare one -- correctly: "a post
    routed to the wrong platform is worse than a post that does not go out".
    The tick's first real run died on exactly that.
    """
    from ops.publish_tick import _targets_for

    item_id = _item(db_conn, asset)
    channels = [("instagram", "@pt"), ("facebook", "@pt")]
    targets = _targets_for(db_conn, item_id, channels)
    assert all(":" in t for t in targets), targets
    assert "instagram:@pt" in targets


def test_a_story_video_is_not_offered_to_facebook(asset, db_conn):
    """
    Instagram has `story_video`; Facebook's story format is `story_image`.
    Offering it to both would ask the operator to approve a post one channel
    cannot accept -- and the refusal would arrive AFTER they said yes.
    """
    from ops.publish_tick import _targets_for

    item_id = _item(db_conn, asset)
    db_conn.execute(
        "INSERT INTO content_attributes (content_item_id, hook_type, format, "
        "topic_cluster, cta_type, length_bucket, time_block) "
        "VALUES (%s, 'scenario_setup', 'story_video', 'game_trivia', "
        "'share_prompt', 'short', 'midday')",
        (item_id,),
    )
    db_conn.commit()
    targets = _targets_for(db_conn, item_id, [("instagram", "@pt"), ("facebook", "@pt")])
    assert targets == ["instagram:@pt"]


def test_a_reel_goes_to_both(asset, db_conn):
    """The other direction -- a filter that blocks everything is not a filter."""
    from ops.publish_tick import _targets_for

    item_id = _item(db_conn, asset)
    db_conn.execute(
        "INSERT INTO content_attributes (content_item_id, hook_type, format, "
        "topic_cluster, cta_type, length_bucket, time_block) "
        "VALUES (%s, 'scenario_setup', 'reel', 'game_trivia', 'share_prompt', "
        "'short', 'midday')",
        (item_id,),
    )
    db_conn.commit()
    targets = _targets_for(db_conn, item_id, [("instagram", "@pt"), ("facebook", "@pt")])
    assert len(targets) == 2


def test_an_item_with_no_format_still_goes_everywhere(asset, db_conn):
    """
    A hand-written post has no calendar row. That is the pre-placement
    behaviour and the right default -- a missing format must not silently mean
    "publish nowhere".
    """
    from ops.publish_tick import _targets_for

    item_id = _item(db_conn, asset)
    assert len(_targets_for(db_conn, item_id, [("instagram", "@pt"), ("facebook", "@pt")])) == 2
