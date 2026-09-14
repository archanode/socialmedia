"""
Stop an item whose generation is still IN FLIGHT, deliberately.

WHY THIS EXISTS, 2026-09-14. The operator found that generated video showed a
card with a patterned back on BOTH sides -- an object that cannot exist -- and
the cause was a standing art-direction rule overshooting (see
`generation/art_direction.py`). Four videos were mid-render against briefs
already known to carry the defect, each one spending ten credits a clip every
thirty minutes to finish something certain to be rejected.

There was no way to stop them. The two existing operator tools each refuse this
case, correctly and for their own reasons:

  * `ops/regenerate.py::decline_item` judges FINISHED work -- it applies only to
    `generated` / `approved`, because "there is nothing to judge before that".
  * `ops/regenerate.py::regenerate_item` clones a TERMINAL parent, and refuses a
    live one so two attempts never share a calendar slot.

An item mid-render is neither. This closes that gap and nothing wider.

WHY MARKING THE ITEM IS NOT ENOUGH, which is the whole subtlety.
`generation.pipeline.pending_variants` -- the resume pass's input -- keys on the
VARIANT, not the item: `asset_path IS NULL` and any job row in
`('submitted','running','completed')`. It never looks at `content_items.status`.
So an item marked terminal with its jobs left alone comes straight back on the
next tick and every tick after it, still spending. The exclusion has to be
structural, in the job rows, exactly as `_abandon_variant` argues in
`orchestrator/stages/generation_stage.py`.

`CANCELLED` is a distinct status from the two nearby ones and the distinction is
the point:

  * `failed` is a CLAIM that the work did not happen. Untrue here -- clips
    rendered and were charged for.
  * `needs_reconciliation` means we do not KNOW whether the provider charged us.
    Also untrue here; we know, and we are choosing to waste it.
  * `cancelled` says a human stopped this on purpose and the spend is forfeit.
    Recording that honestly is what lets a later reader tell a wasted credit
    from a lost one.

Being outside `pending_variants`' three-status allowlist is what actually stops
the resume, and it needs no change to that query -- the allowlist is positive,
so a new status is excluded by construction rather than by remembering to add it
somewhere.

THIS DOES NOT MAKE A REPLACEMENT. "Stop this" and "make me another" are separate
decisions, one of them costs money, and `decline_item`'s docstring already makes
that argument -- a caller who wants both says so twice. `cancel_item` leaves the
item terminal and `regenerate_item` clones it, in that order.
"""

from __future__ import annotations

from typing import Any

from db.client import log_event

__all__ = [
    "CANCELLED",
    "CANCELLABLE_STATUSES",
    "CancelReasonRequired",
    "NotCancellable",
    "cancel_item",
]

#: The terminal status a cancelled item and its job rows both take.
CANCELLED = "cancelled"

#: Statuses an item can be cancelled FROM: the live, pre-finished ones.
#:
#: `generated` and `approved` are deliberately absent -- work that finished is
#: `decline_item`'s business, and it stores the same kind of reason. Sending a
#: finished item here instead would lose the distinction between "we stopped
#: paying for this" and "we paid, looked, and said no".
CANCELLABLE_STATUSES = ("planned", "draft")


class CancelReasonRequired(ValueError):
    """A cancellation with no stated reason."""


class NotCancellable(ValueError):
    """The item is not in a live, pre-finished state."""


def cancel_item(
    conn: Any, content_item_id: int, *, reason: str, author: str
) -> dict[str, Any]:
    """
    Stop an in-flight item. Returns what was actually stopped.

    Idempotent by construction: a second call finds the item already
    `cancelled`, which is not in `CANCELLABLE_STATUSES`, and refuses rather than
    logging a second cancellation of the same work.
    """
    if not reason.strip():
        raise CancelReasonRequired(
            "A cancellation needs a reason. It forfeits credits already spent, "
            "and six months on the row says only that somebody stopped it."
        )

    row = conn.execute(
        "SELECT status FROM content_items WHERE id = %s", (content_item_id,)
    ).fetchone()
    if row is None:
        raise ValueError(f"no content item {content_item_id}")
    status = str(row[0])
    if status not in CANCELLABLE_STATUSES:
        raise NotCancellable(
            f"item {content_item_id} is {status!r}. Cancelling applies to work "
            f"still in flight ({', '.join(CANCELLABLE_STATUSES)}): finished "
            f"work is `decline_item`'s business, and anything already terminal "
            f"has a status that records how it really ended."
        )

    # Every job row for every variant of this item, whatever its current
    # status. Scoping to ('submitted','running') -- which is what
    # `_abandon_variant` does -- would leave the COMPLETED clips matching
    # `pending_variants`' allowlist, and the variant would resume anyway with
    # its already-rendered clips. That is the bug this line exists to avoid.
    jobs = conn.execute(
        "UPDATE generation_jobs SET status = %s, "
        "       error = COALESCE(error, %s) "
        " WHERE variant_id IN ("
        "         SELECT id FROM content_variants WHERE content_item_id = %s"
        "       ) "
        "   AND status <> %s "
        "RETURNING id",
        (CANCELLED, f"cancelled by {author}: {reason}"[:2000],
         content_item_id, CANCELLED),
    ).fetchall()

    conn.execute(
        "UPDATE content_items SET status = %s WHERE id = %s",
        (CANCELLED, content_item_id),
    )

    stopped = [int(j[0]) for j in jobs]
    log_event(
        conn,
        "generation.item_cancelled",
        content_item_id=content_item_id,
        previous_status=status,
        jobs_cancelled=stopped,
        reason=reason,
        author=author,
    )
    return {
        "content_item_id": content_item_id,
        "previous_status": status,
        "jobs_cancelled": stopped,
    }
