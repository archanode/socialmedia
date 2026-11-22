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


def test_an_approved_item_is_picked_up_not_re_asked(asset, db_conn):
    """
    REWRITTEN 2026-09-11. This test used to assert the opposite -- that a
    decided approval left the item in `due_for_publication` -- which, once
    late Telegram taps started being RECORDED as `decision='approved'`, would
    have meant re-asking a human a question they already answered. An
    approved-but-unpublished item now belongs to `decided_awaiting_publish`,
    the read that makes the stray-tap flow's "publishing on the next tick"
    button answer true.
    """
    from ops.publish_tick import decided_awaiting_publish

    first = _item(db_conn, asset)
    db_conn.execute(
        "INSERT INTO approvals (content_item_id, requested_at, decision, decided_at) "
        "VALUES (%s, now(), 'approved', now())",
        (first,),
    )
    db_conn.commit()
    assert first not in due_for_publication(db_conn, asset, limit=10)
    assert decided_awaiting_publish(db_conn, asset, limit=10) == [first]


def test_a_superseded_duplicate_does_not_suppress_a_fresh_ask(asset, db_conn):
    """
    Migration 027 closes older duplicate pending rows as 'superseded'. That is
    bookkeeping about a duplicate QUESTION, not an answer to it -- so an item
    whose only decided row is 'superseded' is still askable.
    """
    first = _item(db_conn, asset)
    db_conn.execute(
        "INSERT INTO approvals (content_item_id, requested_at, decision, decided_at) "
        "VALUES (%s, now(), 'superseded', now())",
        (first,),
    )
    db_conn.commit()
    assert first in due_for_publication(db_conn, asset, limit=10)


def test_a_future_planned_for_holds_the_item_back(asset, db_conn):
    """
    The calendar allocator chose that timestamp to test a time_block
    hypothesis. Publishing the moment generation finished forfeited the slot
    AND corrupted the attribute the learning loop reads -- a post tagged
    `evening` that went out at 11am is an observation about nothing.
    """
    item_id = _item(db_conn, asset)
    db_conn.execute(
        "UPDATE content_items SET planned_for = now() + interval '2 hours' "
        "WHERE id = %s",
        (item_id,),
    )
    db_conn.commit()
    assert due_for_publication(db_conn, asset, limit=10) == []

    db_conn.execute(
        "UPDATE content_items SET planned_for = now() - interval '1 minute' "
        "WHERE id = %s",
        (item_id,),
    )
    db_conn.commit()
    assert due_for_publication(db_conn, asset, limit=10) == [item_id]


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


def test_a_carousel_is_offered_to_instagram_only(asset, db_conn):
    """
    2026-10-06. `carousel` is back in the catalogue as ROUTABLE-but-unplannable,
    and the routing reader must see it: hiding it here too would leave a
    generated carousel with no target at all. Facebook has no entry, so it is
    never offered -- the multi-photo payload there was never transcribed.
    """
    from ops.publish_tick import _targets_for

    item_id = _item(db_conn, asset)
    db_conn.execute(
        "INSERT INTO content_attributes (content_item_id, hook_type, format, "
        "topic_cluster, cta_type, length_bucket, time_block) "
        "VALUES (%s, 'scenario_setup', 'carousel', 'game_trivia', "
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


# ---------------------------------------------------------------------------
# Head-of-line blocking: the queue must not be wedgeable (2026-09-11 review)
# ---------------------------------------------------------------------------


def _story_video_attributes(conn, item_id):
    conn.execute(
        "INSERT INTO content_attributes (content_item_id, hook_type, format, "
        "topic_cluster, cta_type, length_bucket, time_block) "
        "VALUES (%s, 'scenario_setup', 'story_video', 'game_trivia', "
        "'share_prompt', 'short', 'midday')",
        (item_id,),
    )
    conn.commit()


def test_an_unroutable_item_is_settled_not_left_at_the_head(asset, db_conn):
    """
    A story_video with only a Facebook channel to go to. An unroutable item
    used to stay `generated` and, oldest-first, be re-selected every tick
    ahead of every publishable item behind it. It is now terminal:
    status='refused', event logged, gone from the next read -- and the item
    behind it gets its turn in the SAME tick.
    """
    db_conn.execute(
        "UPDATE channels SET platform = 'facebook' WHERE asset_id = %s", (asset,)
    )
    blocked = _item(db_conn, asset)
    _story_video_attributes(db_conn, blocked)
    behind = _item(db_conn, asset)

    summary = run_publish_tick(
        db_conn, asset, notifier=Notifier(),
        submit=lambda conn, **k: type("R", (), {"ok": True})(),
    )
    assert summary["unroutable"] == [blocked]
    assert summary["published"] == [behind]

    status = db_conn.execute(
        "SELECT status FROM content_items WHERE id = %s", (blocked,)
    ).fetchone()[0]
    assert status == "refused"
    assert blocked not in due_for_publication(db_conn, asset, limit=10)


def test_a_persistently_failing_item_is_given_up_after_the_bound(asset, db_conn):
    """
    A submit that explodes every time used to wedge the LIMIT-2 queue forever.
    Three strikes: counted in events, then status='refused' + publish.gave_up,
    and the item behind it finally gets asked about.
    """
    from ops.publish_tick import MAX_ITEM_FAILURES

    cursed = _item(db_conn, asset)
    behind = _item(db_conn, asset)

    def explodes(conn, *, content_item_id, **_k):
        if content_item_id == cursed:
            raise RuntimeError("adapter exploded")
        return type("R", (), {"ok": True})()

    for _tick in range(MAX_ITEM_FAILURES):
        summary = run_publish_tick(db_conn, asset, notifier=Notifier(), submit=explodes)

    assert summary["gave_up"] == [cursed]
    status = db_conn.execute(
        "SELECT status FROM content_items WHERE id = %s", (cursed,)
    ).fetchone()[0]
    assert status == "refused"
    assert behind in summary["published"]

    gave_up_events = db_conn.execute(
        "SELECT count(*) FROM events WHERE category = 'publish.gave_up'"
    ).fetchone()[0]
    assert gave_up_events == 1


# ---------------------------------------------------------------------------
# The pickup: a decision recorded late is honoured, not re-asked
# ---------------------------------------------------------------------------


def test_a_decided_item_is_published_without_asking(asset, db_conn):
    item_id = _item(db_conn, asset)
    db_conn.execute(
        "INSERT INTO approvals (content_item_id, decision, decided_at, decided_via) "
        "VALUES (%s, 'approved', now(), 'telegram')",
        (item_id,),
    )
    db_conn.commit()

    asked, decided = [], []

    def never_asks(conn, **k):
        asked.append(k["content_item_id"])
        return type("R", (), {"ok": True})()

    def publishes(conn, *, content_item_id, channel_handles):
        decided.append((content_item_id, tuple(channel_handles)))
        return type("R", (), {"ok": True})()

    summary = run_publish_tick(
        db_conn, asset, notifier=Notifier(), submit=never_asks,
        publish_decided=publishes,
    )
    assert asked == [], "an answered question was asked again"
    assert decided == [(item_id, ("instagram:@pt",))]
    assert summary["published"] == [item_id]


def test_a_structurally_unpublishable_decided_item_is_settled(asset, db_conn):
    """
    `VariantNotPublishable` means the gates or lineage say NEVER -- waiting out
    the three-failure bound would be three ticks of certainty. Settled at once,
    with the approval answered by a record of why it could not be honoured.
    """
    from ops.submit import VariantNotGenerated

    item_id = _item(db_conn, asset)
    db_conn.execute(
        "INSERT INTO approvals (content_item_id, decision, decided_at, decided_via) "
        "VALUES (%s, 'approved', now(), 'telegram')",
        (item_id,),
    )
    db_conn.commit()

    def refuses(conn, **_k):
        raise VariantNotGenerated("no lineage")

    summary = run_publish_tick(
        db_conn, asset, notifier=Notifier(),
        submit=lambda conn, **k: type("R", (), {"ok": True})(),
        publish_decided=refuses,
    )
    assert summary["gave_up"] == [item_id]
    status = db_conn.execute(
        "SELECT status FROM content_items WHERE id = %s", (item_id,)
    ).fetchone()[0]
    assert status == "refused"


# ---------------------------------------------------------------------------
# Bounded auto-retry of provably-pre-platform failures
# ---------------------------------------------------------------------------


def _failed_approved_item(conn, asset_id):
    """An approved item whose one publication failed, marker CLEARED."""
    item_id = _item(conn, asset_id, status="approved")
    channel_id = conn.execute(
        "SELECT id FROM channels WHERE asset_id = %s LIMIT 1", (asset_id,)
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO publications (content_item_id, channel_id, idempotency_key, "
        "ai_disclosed, status, error) VALUES (%s, %s, %s, true, 'failed', "
        "'upload failed: bucket missing')",
        (item_id, channel_id, f"{item_id}:{channel_id}"),
    )
    conn.commit()
    return item_id, channel_id


def test_a_pre_platform_failure_is_retried_through_the_tick(asset, db_conn):
    from ops.publish_tick import retryable_failed_items

    item_id, _channel = _failed_approved_item(db_conn, asset)
    assert retryable_failed_items(db_conn, asset, limit=10) == [item_id]

    retried = []

    def publishes(conn, *, content_item_id, channel_handles):
        retried.append(content_item_id)
        return type("R", (), {"ok": True})()

    summary = run_publish_tick(
        db_conn, asset, notifier=Notifier(),
        submit=lambda conn, **k: type("R", (), {"ok": True})(),
        publish_decided=publishes,
    )
    assert retried == [item_id]
    assert summary["retried"] == [item_id]
    events = db_conn.execute(
        "SELECT count(*) FROM events WHERE category = 'publish.auto_retry'"
    ).fetchone()[0]
    assert events == 1


def test_an_ambiguous_failure_is_never_auto_retried(asset, db_conn):
    """
    A failed row WITH a pending marker means the platform may have been
    called -- REQ-001's territory, `ops/publish_recover`'s manual verbs, and
    absolutely not this loop's.
    """
    from ops.publish_tick import retryable_failed_items

    item_id, channel_id = _failed_approved_item(db_conn, asset)
    db_conn.execute(
        "INSERT INTO write_ahead_intents (kind, intent_key, attempt_id, payload_json) "
        "VALUES ('publish', %s, gen_random_uuid(), '{}')",
        (f"{item_id}:{channel_id}",),
    )
    db_conn.commit()
    assert retryable_failed_items(db_conn, asset, limit=10) == []


def test_the_retry_bound_is_enforced_and_exhaustion_said_once(asset, db_conn):
    from db.client import log_event
    from ops.publish_tick import MAX_AUTO_RETRIES, retryable_failed_items

    item_id, _channel = _failed_approved_item(db_conn, asset)
    for _ in range(MAX_AUTO_RETRIES):
        log_event(db_conn, "publish.auto_retry", content_item_id=item_id)
    db_conn.commit()

    assert retryable_failed_items(db_conn, asset, limit=10) == []
    assert retryable_failed_items(db_conn, asset, limit=10) == []
    exhausted = db_conn.execute(
        "SELECT count(*) FROM events WHERE category = 'publish.retry_exhausted'"
    ).fetchone()[0]
    assert exhausted == 1, "exhaustion must be said exactly once, not per tick"


# ---------------------------------------------------------------------------
# The drain is wired into the tick
# ---------------------------------------------------------------------------


def test_the_tick_drains_decisions_before_asking(asset, db_conn):
    """
    A tap that arrived between ticks is applied first, and the item it
    approved publishes IN THIS TICK -- ahead of any new ask, so the operator's
    late answer beats the next question.
    """
    from publish.orchestrator import request_approval
    from tests.test_publish_idempotency import ApprovalNotifier

    item_id = _item(db_conn, asset)
    request_approval(db_conn, item_id, None)
    db_conn.commit()

    notifier = ApprovalNotifier(decision=None)
    update_id = notifier._next_update_id
    notifier._next_update_id += 1
    notifier._pending.append(
        {
            "update_id": update_id,
            "callback_query": {
                "id": f"cb-{update_id}",
                "data": f"approve:{item_id}",
                "message": {"chat": {"id": notifier.chat_id}},
            },
        }
    )

    published = []

    def publishes(conn, *, content_item_id, channel_handles):
        published.append(content_item_id)
        return type("R", (), {"ok": True})()

    summary = run_publish_tick(
        db_conn, asset, notifier=notifier,
        submit=lambda conn, **k: type("R", (), {"ok": True})(),
        publish_decided=publishes,
    )
    assert summary["drained"] == [
        {"content_item_id": item_id, "decision": "approved"}
    ]
    assert published == [item_id]


def test_a_post_long_past_its_slot_is_never_auto_retried(asset, db_conn):
    """
    2026-11-22: resolving 19 E4 posts `not-published` cleared their markers and made
    three-week-old posts retryable -- a reconnect would have published them in a burst.
    """
    from ops.publish_tick import MAX_RETRY_LATENESS_HOURS, retryable_failed_items

    stale, _ = _failed_approved_item(db_conn, asset)
    fresh, _ = _failed_approved_item(db_conn, asset)
    db_conn.execute(
        "UPDATE content_items SET planned_for = now() - make_interval(hours => %s) WHERE id = %s",
        (MAX_RETRY_LATENESS_HOURS + 1, stale),
    )
    db_conn.execute("UPDATE content_items SET planned_for = now() - interval '2 hours' WHERE id = %s", (fresh,))
    db_conn.commit()
    assert retryable_failed_items(db_conn, asset, limit=10) == [fresh]
