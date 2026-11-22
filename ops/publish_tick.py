"""
The missing half: generated work reaching the operator without a human running a command.

WHAT WAS ACTUALLY BROKEN, found 2026-09-11 while asking why nothing reached
Telegram on its own. The scheduler registers five triggers -- tracer, generation,
research, strategy, learning -- and NONE of them publishes. `submit_variant`,
the function that asks for approval and posts, was reachable from exactly one
place: `cmd_submit_variant`, a hand-run CLI subcommand.

So an item that passed every gate sat at `generated` forever. Every post this
system has made went out because a person typed a command. The creation half ran
unattended and the publishing half did not, which is not a partially automated
pipeline -- it is a pipeline that stops.

WHAT THIS DOES NOT CHANGE, and it is the important part: it does not publish
anything on its own authority. Both live channels are `gated`, so
`submit_variant` inserts a PENDING approvals row, sends the operator the post and
its image, and publishes only what comes back approved. This tick decides WHEN
TO ASK, never what to publish. REQ-001's idempotency guard, REQ-002's disclosure
flag and the publish guard are all downstream and untouched.

THE RE-ASKING PROBLEM is the one real design question here, and it is why this
is not a three-line loop. `approve_and_begin` polls for a decision a bounded
number of times and raises `NotApproved` if the operator has not answered --
which is correct for a person at a keyboard and wrong for a tick that fires
every thirty minutes, because the item is still `generated` afterwards and the
next tick would ask again. An operator who steps out for an afternoon would come
back to a column of identical approval requests, which is the same alert-fatigue
failure `page_operator`'s dedupe was built for, in a place where it matters more:
these carry a button.

So an item whose approval is already PENDING is skipped. The pending row is the
record that the operator has been asked, it already exists (the schema inserts
it before the request is sent, and `idx_approvals_pending` is built for exactly
this read), and a decision arriving later is finalised through the approval path
rather than by asking again.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from db.client import log_event

logger = logging.getLogger(__name__)

__all__ = [
    "decided_awaiting_publish",
    "due_for_publication",
    "retryable_failed_items",
    "run_publish_tick",
]

#: How many items one tick may ask about. Small, for `MAX_ITEMS_PER_TICK`'s
#: reason one stage over: a burst of approval requests is worse than a queue of
#: them, because the operator answers the first two and the rest scroll away.
MAX_ASKS_PER_TICK = 2

#: How many times one item may fail the tick's submit machinery before the tick
#: stops offering it (status -> 'refused', `publish.gave_up`). Without a bound,
#: a persistently-failing item sits at the head of the oldest-first LIMIT-2
#: queue and starves everything behind it -- head-of-line blocking discovered
#: in the 2026-09-11 review. Three is a judgement call, not a measurement:
#: enough to ride out a transient (a Supabase blip, a Telegram outage), few
#: enough that a structural failure stops consuming the operator's ask budget
#: within two hours of ticks.
MAX_ITEM_FAILURES = 3

#: How many automatic re-publishes a provably-pre-platform failure gets before
#: it is left to `ops/publish_recover`'s manual verbs. Same shape of bound as
#: MAX_ITEM_FAILURES, same reasoning.
MAX_AUTO_RETRIES = 3

#: An auto-retry publishes only while the post is still close to its slot.
#:
#: 2026-11-22: 19 E4 Instagram posts (slots 2026-11-02..15) failed on a
#: disconnected account. Resolving them `not-published` clears their markers,
#: which made every one of them retryable here -- so reconnecting the account
#: would have published three-week-old posts (occasions, dated copy) in a burst.
#: A late retry is a scheduling decision, not a transient-failure retry, and
#: belongs to a human (`ops/regenerate` or a re-plan). Logged once per item.
MAX_RETRY_LATENESS_HOURS = 48


def due_for_publication(conn: Any, asset_id: int, *, limit: int) -> list[int]:
    """
    Items ready to be ASKED about: gates passed, nobody waiting, nobody decided.

    Four guards, each the residue of a real failure mode:

      * `NOT EXISTS (a pending approval)` -- the no-re-ask rule; see the module
        docstring.
      * `NOT EXISTS (a decided approval)` -- an item whose approval is already
        'approved' belongs to `decided_awaiting_publish` (asking again would
        re-ask an answered question), and one already 'rejected' was the
        operator saying no: before 2026-09-11 a rejection wrote only the
        approvals row while the item stayed `generated`, so this query
        re-offered it every ten minutes, forever. The status write in
        `publish/orchestrator.py` now closes that at the source
        (status='declined'); this clause is the belt to that braces, and it is
        what protects the rows rejected before the fix existed.
      * `planned_for <= now()` -- the calendar allocator chose that timestamp
        to test a `time_block` hypothesis, and publishing the moment
        generation finished both forfeited the scheduled slot and corrupted
        the attribute the learning loop reads: a post tagged `evening` that
        went out at 11am is an observation about nothing.
      * `status = 'generated'` -- everything else is unfinished or decided.

    Oldest first, so a backlog drains in the order the calendar intended.
    """
    rows = conn.execute(
        """
        SELECT i.id
          FROM content_items i
         WHERE i.asset_id = %s
           AND i.status = 'generated'
           AND (i.planned_for IS NULL OR i.planned_for <= now())
           -- A TEST CAMPAIGN POST IS NEVER PUBLISHED (migration 035).
           -- Excluded BY NAME rather than by having no slot: the
           -- `planned_for IS NULL` arm above means "due now", so an
           -- unscheduled test post is the one shape that would reach a live
           -- brand account immediately.
           AND NOT i.is_test
           AND NOT EXISTS (
                 SELECT 1 FROM approvals a
                  WHERE a.content_item_id = i.id AND a.decision IS NULL
               )
           AND NOT EXISTS (
                 SELECT 1 FROM approvals a
                  WHERE a.content_item_id = i.id
                    AND a.decision IN ('approved', 'rejected')
               )
         ORDER BY COALESCE(i.planned_for, i.created_at), i.id
         LIMIT %s
        """,
        (asset_id, limit),
    ).fetchall()
    return [int(r[0]) for r in rows]


def decided_awaiting_publish(conn: Any, asset_id: int, *, limit: int) -> list[int]:
    """
    Items a human already APPROVED that nothing has published yet.

    These exist because a Telegram tap can arrive after the asking process's
    poll window closed: `_record_stray_decision` writes `decision='approved'`
    on the pending row and answers the button, and THIS query is the promise
    that made that honest -- "publishing on the next tick" is only true if the
    next tick actually looks. The item is still `generated` (the submit paths
    flip it to `approved` only when they run), so without this read the
    decision would sit applied-but-inert forever, which is the same stranding
    the stray-tap fix exists to close, one step later.
    """
    rows = conn.execute(
        """
        SELECT i.id
          FROM content_items i
         WHERE i.asset_id = %s
           AND i.status = 'generated'
           -- A TEST CAMPAIGN POST IS NEVER PUBLISHED (migration 035).
           -- Excluded BY NAME rather than by having no slot: the
           -- `planned_for IS NULL` arm above means "due now", so an
           -- unscheduled test post is the one shape that would reach a live
           -- brand account immediately.
           AND NOT i.is_test
           AND EXISTS (
                 SELECT 1 FROM approvals a
                  WHERE a.content_item_id = i.id AND a.decision = 'approved'
               )
         ORDER BY COALESCE(i.planned_for, i.created_at), i.id
         LIMIT %s
        """,
        (asset_id, limit),
    ).fetchall()
    return [int(r[0]) for r in rows]


def retryable_failed_items(
    conn: Any, asset_id: int, *, limit: int, max_retries: int = MAX_AUTO_RETRIES
) -> list[int]:
    """
    Approved items whose publish failed PROVABLY BEFORE the platform was called.

    The proof is structural, not textual: `_fail_channel` leaves the
    write-ahead marker by default (a timeout is a request that may well have
    landed) and clears it ONLY at sites provably upstream of `adapter.publish`
    -- the upload failure (WINDOWS #20) and, since 2026-09-11, a post-approval
    guard refusal. So `failed row AND no pending marker` can only mean "an
    attempt was recorded and the platform was never handed anything", which is
    exactly the case REQ-001 permits retrying. A failed row WITH a marker is
    genuinely ambiguous and stays on `ops/publish_recover`'s manual path,
    untouched.

    Bounded by counting this tick's own `publish.auto_retry` events -- the
    retry is recorded before it runs, so a crash mid-retry still consumed a
    slot rather than earning an extra one. Items at the bound are excluded
    here and marked exhausted by the caller, once.
    """
    rows = conn.execute(
        """
        SELECT DISTINCT i.id, COALESCE(i.planned_for, i.created_at) AS due
          FROM content_items i
          JOIN publications p ON p.content_item_id = i.id
         WHERE i.asset_id = %s
           AND i.status = 'approved'
           -- A TEST CAMPAIGN POST IS NEVER PUBLISHED (migration 035).
           -- Excluded BY NAME rather than by having no slot: the
           -- `planned_for IS NULL` arm above means "due now", so an
           -- unscheduled test post is the one shape that would reach a live
           -- brand account immediately.
           AND NOT i.is_test
           AND p.status = 'failed'
           AND NOT EXISTS (
                 SELECT 1 FROM write_ahead_intents w
                  WHERE w.kind = 'publish'
                    AND w.intent_key = p.idempotency_key
               )
           AND COALESCE(i.planned_for, i.created_at)
               > now() - make_interval(hours => %s)
         ORDER BY due, i.id
         LIMIT %s
        """,
        (asset_id, MAX_RETRY_LATENESS_HOURS, limit),
    ).fetchall()

    retryable: list[int] = []
    for row in rows:
        item_id = int(row[0])
        used = _event_count(conn, "publish.auto_retry", item_id)
        if used < max_retries:
            retryable.append(item_id)
        elif _event_count(conn, "publish.retry_exhausted", item_id) == 0:
            # Said ONCE, or the log fills with a daily restatement of the same
            # fact -- the alert-fatigue rule every pager in this system obeys.
            log_event(
                conn,
                "publish.retry_exhausted",
                asset_id=asset_id,
                content_item_id=item_id,
                retries=used,
                resolve_with="python -m ops.publish_recover --list",
            )
    return retryable


def _event_count(conn: Any, category: str, content_item_id: int) -> int:
    """How many times `category` was logged for this item. One indexed read."""
    row = conn.execute(
        "SELECT count(*) FROM events WHERE category = %s "
        "AND (detail ->> 'content_item_id')::bigint = %s",
        (category, content_item_id),
    ).fetchone()
    return int(row[0]) if row else 0


def _note_item_failure(conn: Any, asset_id: int, item_id: int, error: str) -> bool:
    """
    Record one tick failure for this item; True when the item is given up on.

    The counting is the head-of-line fix's second half: an unroutable item is
    settled immediately (`status='refused'`, no counting needed), but an item
    that fails the submit machinery -- a flaky upload, an adapter constructor
    error -- looks transient, and treating every such failure as terminal
    would throw away posts a retry would have saved. So each failure writes a
    `publish.tick_item_failed` row, and the item is refused only when
    `MAX_ITEM_FAILURES` of them exist: the queue's oldest-first LIMIT-2 read
    is then starved for at most three ticks, not forever.
    """
    log_event(
        conn,
        "publish.tick_item_failed",
        asset_id=asset_id,
        content_item_id=item_id,
        error=error,
    )
    if _event_count(conn, "publish.tick_item_failed", item_id) < MAX_ITEM_FAILURES:
        return False
    conn.execute(
        "UPDATE content_items SET status = %s WHERE id = %s",
        ("refused", item_id),
    )
    log_event(
        conn,
        "publish.gave_up",
        asset_id=asset_id,
        content_item_id=item_id,
        failures=MAX_ITEM_FAILURES,
    )
    return True


def _targets_for(
    conn: Any, content_item_id: int, channels: list[tuple[str, str]]
) -> list[str]:
    """
    The channels this item's FORMAT can actually be published to, qualified.

    TWO BUGS LIVE HERE, both found the first time this tick ran for real.

    Handles are returned as "platform:handle" because both live channels share
    the handle `@ginrummysuper`, and `ops.submit._resolve_channels` rightly
    refuses a bare one: "a post routed to the wrong platform is worse than a
    post that does not go out".

    And the format decides the platform. `story_video` exists on Instagram and
    NOT on Facebook -- Facebook's story format is `story_image` -- so offering a
    story video to both would ask the operator to approve a post one channel
    cannot accept, and the refusal would arrive after they had said yes. An item
    with no recorded format goes everywhere, which is the pre-placement
    behaviour and the right default for a hand-written post.
    """
    row = conn.execute(
        "SELECT format FROM content_attributes WHERE content_item_id = %s",
        (content_item_id,),
    ).fetchone()
    content_format = row[0] if row else None
    if not content_format:
        return [f"{platform}:{handle}" for platform, handle in channels]

    from agents.hypotheses import PLATFORM_FORMATS

    return [
        f"{platform}:{handle}"
        for platform, handle in channels
        if content_format in (PLATFORM_FORMATS.get(platform) or {})
    ]


def run_publish_tick(
    conn: Any,
    asset_id: int,
    *,
    notifier: Any,
    submit: Callable[..., Any] | None = None,
    publish_decided: Callable[..., Any] | None = None,
    limit: int = MAX_ASKS_PER_TICK,
) -> dict[str, Any]:
    """
    Drain decisions, honour them, retry the provably-safe, THEN ask anything new.

    The ordering is the design. Asking blocks on a human for up to the whole
    poll window, so everything mechanical -- applying taps that arrived between
    ticks, publishing what is already approved, re-driving a pre-platform
    failure -- runs first, and an operator who answered late sees their answer
    acted on before they are asked anything else. It also keeps the
    single-getUpdates-consumer discipline: the drain and the ask's poll loop
    both live in this sequential function, so they can never race each other
    for Telegram's queue.

    Returns a summary rather than raising: one item's refusal must not stop the
    next one being offered, which is `trigger_generation_pipeline`'s rule for
    assets applied to items. The things that CAN go wrong here are ordinary --
    the operator said no, the operator is asleep, a channel refused the payload
    -- and none of them is a reason to stop the tick.
    """
    from ops.submit import VariantNotPublishable, publish_approved_variant, submit_variant
    from publish.orchestrator import NotApproved, drain_operator_decisions

    submit = submit or submit_variant
    publish_decided = publish_decided or publish_approved_variant
    channels = [
        (r[0], r[1])
        for r in conn.execute(
            "SELECT platform, handle FROM channels WHERE asset_id = %s "
            "AND status = 'active' ORDER BY id",
            (asset_id,),
        ).fetchall()
    ]
    if not channels:
        return {"asked": [], "published": [], "skipped": "no active channels"}

    # -- 1. the drain: late taps become recorded decisions -------------------
    # Guarded on capability rather than assumed: the tick's notifier contract
    # was page/request_approval only, and a caller wiring a minimal pager must
    # not start crashing because draining arrived. A notifier that cannot poll
    # simply has no queue to drain. Failures are swallowed WITH a log line for
    # the tick's stated reason -- a Telegram outage must not stop the items
    # already decided from publishing below.
    drained: list[dict[str, Any]] = []
    if hasattr(notifier, "poll_updates"):
        try:
            drained = drain_operator_decisions(conn, notifier)["applied"]
        except Exception:  # noqa: BLE001
            logger.exception("draining operator decisions failed; tick continues")

    asked: list[int] = []
    unroutable: list[int] = []
    published: list[int] = []
    unanswered: list[int] = []
    refused: list[dict[str, Any]] = []
    gave_up: list[int] = []
    retried: list[int] = []

    def _publish_decided_item(item_id: int, *, is_retry: bool) -> None:
        targets = _targets_for(conn, item_id, channels)
        if not targets:
            unroutable.append(item_id)
            _settle_unroutable(conn, asset_id, item_id)
            return
        try:
            result = publish_decided(
                conn, content_item_id=item_id, channel_handles=targets
            )
        except VariantNotPublishable as exc:
            # Structural: the gates or the lineage rule say this can never
            # publish, so waiting three failures would be three ticks of
            # certainty. Settled now, and the operator's approval is answered
            # with a record of why it could not be honoured.
            conn.execute(
                "UPDATE content_items SET status = %s WHERE id = %s",
                ("refused", item_id),
            )
            refused.append({"item": item_id, "error": f"{exc.reason}: {exc}"})
            gave_up.append(item_id)
            return
        except Exception as exc:  # noqa: BLE001
            logger.exception("decided-item publish failed for item %s", item_id)
            refused.append({"item": item_id, "error": f"{type(exc).__name__}: {exc}"})
            if _note_item_failure(conn, asset_id, item_id, str(exc)):
                gave_up.append(item_id)
            return
        if getattr(result, "ok", False):
            published.append(item_id)
        if is_retry:
            retried.append(item_id)

    # -- 2. honour what is already approved (the late-tap pickup) ------------
    for item_id in decided_awaiting_publish(conn, asset_id, limit=limit):
        _publish_decided_item(item_id, is_retry=False)

    # -- 3. bounded auto-retry of provably-pre-platform failures -------------
    # The event is written BEFORE the attempt, so a crash mid-retry still
    # consumed a retry slot -- the bound cannot be evaded by dying.
    for item_id in retryable_failed_items(conn, asset_id, limit=limit):
        log_event(
            conn,
            "publish.auto_retry",
            asset_id=asset_id,
            content_item_id=item_id,
            attempt=_event_count(conn, "publish.auto_retry", item_id) + 1,
        )
        _publish_decided_item(item_id, is_retry=True)

    # -- 3b. the Facebook group share queue ----------------------------------
    # Cards for fresh Facebook posts (publish/share_queue.py). BEFORE the ask,
    # because an ask blocks on a human for the whole poll window and a share is
    # time-sensitive. Swallowed with a log line for the drain's reason: a
    # share-queue fault must never stop this asset's publishing. Needs a
    # notifier that can send buttons; one that cannot simply gets no cards.
    try:
        from publish.share_queue import run_share_queue

        shares = run_share_queue(conn, asset_id, notifier=notifier)
        if shares["created"] or shares["carded"] or shares["expired"]:
            log_event(conn, "share.tick", asset_id=asset_id, **shares)
    except Exception:  # noqa: BLE001
        logger.exception("share queue failed for asset %s; tick continues", asset_id)

    # -- 4. ask about anything newly ready -----------------------------------
    for item_id in due_for_publication(conn, asset_id, limit=limit):
        targets = _targets_for(conn, item_id, channels)
        if not targets:
            unroutable.append(item_id)
            _settle_unroutable(conn, asset_id, item_id)
            continue

        asked.append(item_id)
        try:
            result = submit(
                conn,
                content_item_id=item_id,
                channel_handles=targets,
                notifier=notifier,
            )
        except NotApproved:
            # Not an error. The operator said no, or has not answered yet; the
            # pending row keeps this item out of the next tick either way, and
            # nothing was published or marked.
            unanswered.append(item_id)
            log_event(
                conn,
                "publish.awaiting_operator",
                asset_id=asset_id,
                content_item_id=item_id,
            )
            continue
        except Exception as exc:  # noqa: BLE001
            # Recorded and moved past, for this function's stated reason --
            # but COUNTED. The oldest-first LIMIT read means a persistently
            # failing item is re-selected every tick ahead of everything
            # younger, so unbounded tolerance here was head-of-line blocking
            # for the entire asset.
            logger.exception("publish tick failed for item %s", item_id)
            refused.append({"item": item_id, "error": f"{type(exc).__name__}: {exc}"})
            if _note_item_failure(conn, asset_id, item_id, str(exc)):
                gave_up.append(item_id)
            continue

        if getattr(result, "ok", False):
            published.append(item_id)

    log_event(
        conn,
        "publish.tick",
        asset_id=asset_id,
        drained=drained,
        asked=asked,
        unroutable=unroutable,
        published=published,
        unanswered=unanswered,
        refused=refused,
        retried=retried,
        gave_up=gave_up,
    )
    return {
        "drained": drained,
        "asked": asked,
        "unroutable": unroutable,
        "published": published,
        "unanswered": unanswered,
        "refused": refused,
        "retried": retried,
        "gave_up": gave_up,
    }


def _settle_unroutable(conn: Any, asset_id: int, item_id: int) -> None:
    """
    An item no active channel's format catalogue accepts is SETTLED, not skipped.

    It used to be recorded and left `generated` -- and the oldest-first LIMIT
    read then re-selected it every tick, ahead of every publishable item behind
    it: two unroutable items and the whole asset stopped asking (head-of-line
    blocking, 2026-09-11 review). Routability only changes when the channel
    roster or the format catalogue does, which is an operator act -- so the
    honest treatment is the terminal status the no-publishable-channel paths
    already use (`refused`), with the event naming why, and the operator's
    remedy is `ops/regenerate` or a channel change, either of which produces a
    fresh item or a fresh look.
    """
    conn.execute(
        "UPDATE content_items SET status = %s WHERE id = %s",
        ("refused", item_id),
    )
    log_event(
        conn,
        "publish.no_channel_for_format",
        asset_id=asset_id,
        content_item_id=item_id,
        status_set="refused",
    )
