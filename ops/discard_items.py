"""
Archive content items that died and will never publish.

WHAT "DEAD" MEANS HERE, and the list is deliberately short. An item is dead when
it reached a TERMINAL status and nothing will move it again: the gates refused
it, the vendor failed it, the Art Director could not direct it, the compliance
filter refused its words, or a human declined it. Those pile up on the calendar
and make a queue unreadable.

WHAT IS NOT DEAD, and this is the part worth being careful about:

  * `planned` and `draft` are IN FLIGHT. `ops/cancel_item.py` is their path, and
    it refuses anything finished for the same reason this refuses anything
    unfinished -- one tool per direction, so neither can be used by accident.
  * `generated` is waiting to be published and `approved` has BEEN published.
  * `needs_reconciliation` means nobody knows whether the vendor produced bytes
    we paid for. It is the one status that looks dead and is not, and sweeping
    it is how paid work gets thrown away. `ops/reconcile.py` asks the provider;
    on 2026-09-20 it asked about two such items and the answer for both was
    `completed` -- the renders existed and were recovered rather than discarded.

DISCARDING IS ONE-WAY FOR REGENERATION. `ops.regenerate.TERMINAL_STATUSES` does
not include `discarded`, so a discarded item cannot be cloned afterwards. That
is the intent -- an archived item is archived -- but it means the reason matters:
whoever reads the row later has only what was written here.
"""

from __future__ import annotations

from typing import Any, Sequence

from db.client import log_event

__all__ = [
    "DISCARDABLE_STATUSES",
    "DISCARDED",
    "DiscardReasonRequired",
    "discard_dead_items",
    "dead_items",
]

#: The status an archived item ends in.
DISCARDED = "discarded"

#: Statuses an item may be discarded FROM.
#:
#: Every one is terminal and carries its own explanation of how the item died,
#: which is why the set is enumerated rather than expressed as "not in flight":
#: a new status added later is not silently sweepable, and somebody has to
#: decide whether it belongs here.
DISCARDABLE_STATUSES: tuple[str, ...] = (
    "gate_failed",
    "generation_failed",
    "undirected",
    "refused",
    "declined",
)


class DiscardReasonRequired(ValueError):
    """
    Archiving an item needs a sentence.

    `ops/deadletter.py`'s rule, for the same reason: the row records that a post
    was planned and never made, and without a reason an archived one is
    indistinguishable from a forgotten one.
    """


def dead_items(
    conn: Any, *, asset_id: int | None = None
) -> list[dict[str, Any]]:
    """Every discardable item, newest first, with why it died."""
    rows = conn.execute(
        """
        SELECT i.id, a.slug, i.kind, i.status, i.planned_for
          FROM content_items i
          JOIN assets a ON a.id = i.asset_id
         WHERE i.status = ANY(%s)
           AND (%s::int IS NULL OR i.asset_id = %s::int)
         ORDER BY i.planned_for NULLS LAST, i.id
        """,
        (list(DISCARDABLE_STATUSES), asset_id, asset_id),
    ).fetchall()
    return [
        {
            "id": row[0],
            "asset": row[1],
            "kind": row[2],
            "status": row[3],
            "planned_for": row[4],
        }
        for row in rows
    ]


def discard_dead_items(
    conn: Any,
    ids: Sequence[int],
    *,
    reason: str,
    author: str,
) -> list[int]:
    """
    Archive the named items. Returns the ids this call actually changed.

    THE RETURN IS THE RECORD, not the request. Passing an id that was already
    discarded, or one that is `generated` and waiting to publish, is the normal
    way this is used wrong -- two people clearing the same backlog, or a stale
    list from a query run ten minutes ago. A caller that believed it archived
    thirty when it archived four would report a cleaner queue than exists.

    The status filter is in the UPDATE rather than checked first, so an item
    that changes status between the read and the write is not swept by a
    decision made about a different state.
    """
    if not reason.strip():
        raise DiscardReasonRequired(
            "Archiving a dead item needs a reason. The row records a post that "
            "was planned and never made; without a sentence, an archived one is "
            "indistinguishable from a forgotten one -- and it can no longer be "
            "regenerated, so this row is all a later reader gets."
        )
    if not ids:
        return []

    changed = conn.execute(
        "UPDATE content_items SET status = %s "
        " WHERE id = ANY(%s) AND status = ANY(%s) "
        "RETURNING id",
        (DISCARDED, list(ids), list(DISCARDABLE_STATUSES)),
    ).fetchall()
    discarded = [int(row[0]) for row in changed]

    if discarded:
        log_event(
            conn,
            "content.items_discarded",
            content_item_ids=discarded,
            requested=list(ids),
            author=author,
            reason=reason,
        )
    return discarded
