"""
Try a strategy on a channel without scheduling it, then promote it if it works.

Operator, 2026-09-24: "a test enviorment where i can push with you new post
strategy/tactics to any of the channels, without scheduling it, just in order
to see the result, and if succesful to be able to replace existing scheduled
posts in any of the channels."

    create()   an item flagged `is_test`, generated on demand, never published
    promote()  it takes a scheduled item's slot; that item is PUSHED BACK, not
               declined -- "the old one is not declined it is just pushed after
               the new one"

WHY `is_test` AND NOT AN EMPTY `planned_for`. "Unscheduled" is the obvious
encoding and it is the one that publishes immediately: `ops/publish_tick.py`
offers anything matching `planned_for IS NULL OR planned_for <= now()`, so a
slotless item is not "not due", it is "due now". The flag is excluded by name
in all three of that module's selection queries.

WHY NOTHING IS DECLINED ON PROMOTION. The operator's rule, and it is the right
one economically: a scheduled post that gets bumped has already cost a brief,
a render and its gate calls. Declining it to make room would throw that away to
gain nothing -- the slot is the scarce thing, not the content. So the displaced
item and everything behind it shift one slot later, and the calendar keeps its
spacing.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from config.story_types import default_for_kind
from db.client import log_event

__all__ = [
    "NoSlotToTake",
    "NotPromotable",
    "NotATestItem",
    "PromotionResult",
    "create_test_item",
    "list_test_items",
    "promotable_channels",
    "promote",
]


class NotATestItem(ValueError):
    """Promotion was asked for something that is not a test post."""


class NoSlotToTake(ValueError):
    """There is no scheduled item on that channel to take a slot from."""


class NotPromotable(ValueError):
    """
    The test post is not yet a post a publish tick could carry out.

    Separate from `NotATestItem` because the answer is different: that one
    means "you asked about the wrong row", this one means "this row is not
    finished", and only the second is something waiting fixes.
    """


@dataclasses.dataclass(frozen=True)
class PromotionResult:
    """What promoting one test item changed."""

    promoted_item_id: int
    took_slot_from: int
    slot: Any
    shifted: tuple[int, ...]

    def __str__(self) -> str:
        return (
            f"item {self.promoted_item_id} took item {self.took_slot_from}'s "
            f"slot ({self.slot}); {len(self.shifted)} item(s) pushed back"
        )


def create_test_item(
    conn: Any,
    *,
    asset_id: int,
    tactic_id: int | None,
    kind: str,
    attributes: dict[str, str] | None = None,
) -> int:
    """
    One unscheduled, unpublishable item for a strategy the operator is trying.

    `planned_for` is NULL and that is safe ONLY because `is_test` is set in the
    same INSERT -- see the module docstring. The two are written together
    deliberately: a test item that existed for even one tick without its flag
    would be a live post waiting for the publish cadence.

    `attributes` WRITES THE `content_attributes` ROW, and passing it is close to
    mandatory for any test post that might later be promoted. REQ-021 gives
    every item that row, `art_direction.load_direction` REFUSES an item without
    one ("refusing to invent what it is about"), and the learning loop reads
    those columns to answer which hook type worked.

    IT WAS OPTIONAL BY OMISSION AND THAT COST A DAY. On 2026-09-24 twenty-four
    approved test posts were promoted into the live schedule with no attributes
    and no tactic. Nothing complained, because the batch script that made them
    never called the generation lane -- the defect surfaced only when the lane
    was wired and every one of them refused. `ops/rebuild_treated.py` is the
    repair. It stays OPTIONAL rather than required because a test item that is
    only ever looked at on the dashboard genuinely does not need one, and
    forcing a caller to invent attributes for a post nobody will promote is how
    invented attributes get into the learning loop.
    """
    row = conn.execute(
        "INSERT INTO content_items (asset_id, tactic_id, kind, status, is_test) "
        "VALUES (%s, %s, %s, 'planned', TRUE) RETURNING id",
        (asset_id, tactic_id, kind),
    ).fetchone()
    item_id = int(row[0])
    if attributes:
        conn.execute(
            "INSERT INTO content_attributes (content_item_id, format, "
            " topic_cluster, hook_type, cta_type, length_bucket, time_block, "
            " story_type) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (content_item_id) DO NOTHING",
            (
                item_id,
                attributes.get("format"),
                attributes.get("topic_cluster"),
                attributes.get("hook_type"),
                attributes.get("cta_type"),
                attributes.get("length_bucket"),
                attributes.get("time_block", "weekday_evening"),
                attributes.get("story_type") or default_for_kind(kind),
            ),
        )
    log_event(
        conn,
        "test_campaign.item_created",
        content_item_id=item_id,
        asset_id=asset_id,
        kind=kind,
        why="a test-campaign post: generated on demand, never published",
    )
    return item_id


def list_test_items(conn: Any, *, asset_id: int | None = None) -> list[dict]:
    """
    Everything on the dashboard's test-campaign tab, newest first.

    Returns the variant's artifact path and caption alongside the item, because
    the operator's question is "what does it look like" and an item id does not
    answer it.
    """
    rows = conn.execute(
        """
        SELECT i.id, i.asset_id, a.slug, i.kind, i.status, i.created_at,
               v.id, v.asset_path, v.caption_text, v.is_selected
          FROM content_items i
          JOIN assets a ON a.id = i.asset_id
          LEFT JOIN content_variants v
                 ON v.content_item_id = i.id AND v.is_selected
         WHERE i.is_test
           -- CAST, because an untyped placeholder compared against NULL gives
           -- Postgres nothing to infer from and it raises
           -- IndeterminateDatatype. Found by calling this from the dashboard
           -- route, the only caller that passes None -- every test passed a
           -- real asset_id, so eleven were green against a query that could
           -- not run in production.
           --
           -- And the first fix for THAT wrote the placeholder token into this
           -- comment, where psycopg counted it as a third parameter. A comment
           -- is not inert to a driver that scans the whole string.
           AND (%s::bigint IS NULL OR i.asset_id = %s::bigint)
         ORDER BY i.created_at DESC, i.id DESC
        """,
        (asset_id, asset_id),
    ).fetchall()
    return [
        {
            "content_item_id": r[0],
            "asset_id": r[1],
            "asset_slug": r[2],
            "kind": r[3],
            "status": r[4],
            "created_at": r[5],
            "variant_id": r[6],
            "asset_path": r[7],
            "caption": r[8],
            "ready": bool(r[9]),
        }
        for r in rows
    ]


def promotable_channels(conn: Any, asset_id: int) -> list[dict]:
    """
    The active channels a brand's test post could be pushed to, by id.

    Here rather than in the dashboard route that renders them: the dashboard
    opens no SQL of its own (`test_the_dashboard_opens_no_sql_of_its_own`).
    """
    return [
        {"id": r[0], "platform": r[1], "handle": r[2]}
        for r in conn.execute(
            "SELECT id, platform, handle FROM channels "
            "WHERE asset_id = %s AND status = 'active' ORDER BY id",
            (asset_id,),
        ).fetchall()
    ]


def promote(
    conn: Any, test_item_id: int, *, channel_id: int, author: str
) -> PromotionResult:
    """
    Give a test item the next scheduled slot on a channel; push the rest back.

    NOTHING IS DECLINED. The item that held the slot keeps its content, its
    variant and its gates, and moves to the slot behind it -- and so on down the
    line, so the calendar's spacing is preserved rather than collapsing two
    posts onto one timestamp.

    THE SHIFT IS A ROTATION, NOT A REWRITE. Each displaced item takes the NEXT
    item's timestamp, and the last one is pushed by the gap it already had. That
    keeps every slot a timestamp the calendar allocator actually chose, rather
    than inventing arithmetic the frequency rules never agreed to -- REQ-012's
    exploration quota and the per-channel frequency are both expressed in those
    slots.

    Commits nothing: the caller owns the transaction, so the promotion and its
    event land together or not at all.
    """
    row = conn.execute(
        "SELECT asset_id, is_test, status FROM content_items WHERE id = %s",
        (test_item_id,),
    ).fetchone()
    if row is None:
        raise NotATestItem(f"item {test_item_id} does not exist")
    asset_id, is_test, status = int(row[0]), bool(row[1]), row[2]
    if not is_test:
        raise NotATestItem(
            f"item {test_item_id} is not a test-campaign post. Promotion "
            f"assigns a calendar slot, and an item that already has one would "
            f"end up holding two."
        )

    # -- CAN THIS POST ACTUALLY PUBLISH? --------------------------------------
    #
    # ADDED 2026-09-24, AFTER IT WENT WRONG. Twenty-four approved test posts
    # were promoted into the live schedule and every one of them was
    # unpublishable: no `generation_jobs` row (D-50 refuses that at the publish
    # tick), no `content_attributes` row (`load_direction` refuses that at
    # generation), and a caption that was an engineering label. The schedule
    # looked full for four weeks. It was full of posts that would each fail,
    # quietly, one per slot, starting the following Monday.
    #
    # PROMOTION IS THE RIGHT PLACE FOR THIS CHECK and the only one. A test post
    # is allowed to be half-built -- that is what the tab is for, and refusing
    # an incomplete item at CREATION would defeat it. What must never happen is
    # a half-built post taking a slot a publishable post was holding.
    #
    # The check names what is missing rather than saying "not ready", because
    # every one of these has a different fix and the operator is the one who
    # has to choose it.
    missing = [
        why
        for why, ok in (
            (
                "a selected content_variants row",
                conn.execute(
                    "SELECT EXISTS (SELECT 1 FROM content_variants "
                    "WHERE content_item_id = %s AND is_selected)",
                    (test_item_id,),
                ).fetchone()[0],
            ),
            (
                "generation_jobs lineage on that variant (D-50 refuses to "
                "publish media this pipeline cannot show it produced)",
                conn.execute(
                    "SELECT EXISTS (SELECT 1 FROM content_variants v "
                    "WHERE v.content_item_id = %s AND v.is_selected "
                    "AND v.generation_job_id IS NOT NULL)",
                    (test_item_id,),
                ).fetchone()[0],
            ),
            (
                "a content_attributes row (REQ-021; without it the item has "
                "no format and the learning loop has nothing to attribute a "
                "result to)",
                conn.execute(
                    "SELECT EXISTS (SELECT 1 FROM content_attributes "
                    "WHERE content_item_id = %s)",
                    (test_item_id,),
                ).fetchone()[0],
            ),
            (
                "a tactic, which is the only route from an item to its "
                "channel and therefore to its platform",
                conn.execute(
                    "SELECT tactic_id IS NOT NULL FROM content_items "
                    "WHERE id = %s",
                    (test_item_id,),
                ).fetchone()[0],
            ),
        )
        if not ok
    ]
    if missing:
        raise NotPromotable(
            f"item {test_item_id} cannot take a calendar slot yet. It is "
            f"missing: " + "; ".join(missing) + ". Promoting it would displace "
            f"a post that CAN publish, in favour of one that cannot."
        )

    # THE QUEUE ON THIS CHANNEL, not on the asset. An item's channel is
    # reachable only through `tactic_id -> tactics.strategy_id ->
    # strategies.channel_id`; `content_items` carries no channel column, and
    # the first version of this query ignored the chain and scoped by asset.
    #
    # That was not a tidiness problem. clickbid plans BOTH its channels at the
    # SAME timestamps, so an asset-wide rotation moved each item to the slot of
    # the one behind it -- which held the identical timestamp -- and the
    # displaced post did not move at all. Measured on real data: item 119 took
    # item 113's 09-28 17:00 slot and 113 stayed at 09-28 17:00, two posts on
    # one timestamp. Within a single channel the slots are distinct, which is
    # what makes the rotation mean something.
    #
    # Test items are excluded: one test post cannot take another's slot,
    # because a test post has none to give.
    scheduled = conn.execute(
        """
        SELECT i.id, i.planned_for
          FROM content_items i
          JOIN tactics t ON t.id = i.tactic_id
          JOIN strategies s ON s.id = t.strategy_id
         WHERE s.channel_id = %s
           AND i.asset_id = %s
           AND NOT i.is_test
           AND i.planned_for IS NOT NULL
           AND i.status NOT IN (
               'published', 'declined', 'discarded', 'cancelled',
               'gate_failed', 'refused', 'generation_failed'
           )
           -- ALREADY POSTED IS DECIDED BY `publications`, NOT BY STATUS.
           --
           -- This system leaves a posted item at status `approved` and records
           -- the fact in `publications`; 'published' as a STATUS is not what
           -- the publish tick writes. So the status list above -- which reads
           -- like it covers this -- excludes almost nothing that has actually
           -- gone out, and the first version of this query offered clickbid
           -- item 69's slot for reuse: a post live on two channels since
           -- 09-18. Shifting it would rewrite when a published post was
           -- supposed to publish.
           --
           -- Found by running the push button against real data. The test that
           -- was meant to cover it seeded `status='published'` and passed,
           -- against a value production does not use.
           AND NOT EXISTS (
                 SELECT 1 FROM publications p WHERE p.content_item_id = i.id
               )
         ORDER BY i.planned_for, i.id
        """,
        (channel_id, asset_id),
    ).fetchall()
    if not scheduled:
        raise NoSlotToTake(
            f"asset {asset_id} has no scheduled item to take a slot from, so "
            f"there is nothing for item {test_item_id} to go in front of. Let "
            f"the calendar plan a week first."
        )

    slots = [r[1] for r in scheduled]
    ids = [int(r[0]) for r in scheduled]
    target_slot = slots[0]
    displaced = ids[0]

    # Rotate: every scheduled item moves to the slot of the one behind it. The
    # last keeps its own spacing by being pushed the gap it already had, so a
    # weekly cadence stays weekly rather than collapsing onto the final slot.
    shifted: list[int] = []
    for index, item_id in enumerate(ids):
        if index + 1 < len(slots):
            new_slot = slots[index + 1]
        elif len(slots) >= 2:
            gap = slots[-1] - slots[-2]
            new_slot = slots[-1] + gap
        else:
            # One scheduled item and nothing to measure a gap with. A week is
            # the calendar's own planning horizon, so it is the honest default
            # rather than an invented interval.
            new_slot = conn.execute(
                "SELECT %s::timestamptz + interval '7 days'", (slots[-1],)
            ).fetchone()[0]
        conn.execute(
            "UPDATE content_items SET planned_for = %s WHERE id = %s",
            (new_slot, item_id),
        )
        shifted.append(item_id)

    conn.execute(
        "UPDATE content_items SET is_test = FALSE, planned_for = %s WHERE id = %s",
        (target_slot, test_item_id),
    )
    log_event(
        conn,
        "test_campaign.promoted",
        content_item_id=test_item_id,
        channel_id=channel_id,
        took_slot_from=displaced,
        slot=str(target_slot),
        shifted=shifted,
        author=author,
        why=(
            "operator promoted a tested post into the schedule; the item that "
            "held the slot was pushed back, not declined"
        ),
    )
    return PromotionResult(
        promoted_item_id=test_item_id,
        took_slot_from=displaced,
        slot=target_slot,
        shifted=tuple(shifted),
    )
