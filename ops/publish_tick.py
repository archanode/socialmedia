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

__all__ = ["due_for_publication", "run_publish_tick"]

#: How many items one tick may ask about. Small, for `MAX_ITEMS_PER_TICK`'s
#: reason one stage over: a burst of approval requests is worse than a queue of
#: them, because the operator answers the first two and the rest scroll away.
MAX_ASKS_PER_TICK = 2


def due_for_publication(conn: Any, asset_id: int, *, limit: int) -> list[int]:
    """
    Items that have passed the gates and have nobody waiting on a decision.

    `NOT EXISTS (a pending approval)` is the whole guard -- see the module
    docstring on re-asking. Oldest first, so a backlog drains in the order the
    calendar intended rather than newest-first.
    """
    rows = conn.execute(
        """
        SELECT i.id
          FROM content_items i
         WHERE i.asset_id = %s
           AND i.status = 'generated'
           AND NOT EXISTS (
                 SELECT 1 FROM approvals a
                  WHERE a.content_item_id = i.id AND a.decision IS NULL
               )
         ORDER BY COALESCE(i.planned_for, i.created_at), i.id
         LIMIT %s
        """,
        (asset_id, limit),
    ).fetchall()
    return [int(r[0]) for r in rows]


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
    limit: int = MAX_ASKS_PER_TICK,
) -> dict[str, Any]:
    """
    Ask about everything ready, publish whatever comes back approved.

    Returns a summary rather than raising: one item's refusal must not stop the
    next one being offered, which is `trigger_generation_pipeline`'s rule for
    assets applied to items. The things that CAN go wrong here are ordinary --
    the operator said no, the operator is asleep, a channel refused the payload
    -- and none of them is a reason to stop the tick.
    """
    from ops.submit import submit_variant
    from publish.orchestrator import NotApproved

    submit = submit or submit_variant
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

    asked: list[int] = []
    unroutable: list[int] = []
    published: list[int] = []
    unanswered: list[int] = []
    refused: list[dict[str, Any]] = []

    for item_id in due_for_publication(conn, asset_id, limit=limit):
        targets = _targets_for(conn, item_id, channels)
        if not targets:
            # Nothing this item's format can legally go to. Recorded, not
            # raised: a story_video on an asset whose only channel is Facebook
            # is a calendar problem, not a publish failure, and the tick must
            # keep going for every other item.
            unroutable.append(item_id)
            log_event(
                conn,
                "publish.no_channel_for_format",
                asset_id=asset_id,
                content_item_id=item_id,
            )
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
            # Recorded and moved past, for this function's stated reason.
            logger.exception("publish tick failed for item %s", item_id)
            refused.append({"item": item_id, "error": f"{type(exc).__name__}: {exc}"})
            continue

        if getattr(result, "ok", False):
            published.append(item_id)

    log_event(
        conn,
        "publish.tick",
        asset_id=asset_id,
        asked=asked,
        unroutable=unroutable,
        published=published,
        unanswered=unanswered,
        refused=refused,
    )
    return {
        "asked": asked,
        "unroutable": unroutable,
        "published": published,
        "unanswered": unanswered,
        "refused": refused,
    }
