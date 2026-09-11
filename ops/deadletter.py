"""
Clearing dead letters, which until now nothing could do.

THE DEFECT. `dead_letter` has a `resolved_at` column and `ops/health.py` reads
`WHERE resolved_at IS NULL` to decide whether to nag. Nothing in the codebase
ever WROTE that column. The table was append-only in practice, so every failure
ever recorded stayed open forever and the "N failures waiting on a human" alert
counted causes that had been fixed hours earlier.

Found 2026-09-11 when the operator asked what to do about two entries older than
24 hours. The honest answer was that there was nothing they COULD do, short of
editing the database by hand -- and an alert nobody can clear is an alert people
learn to ignore, which is the same failure mode as a pager that repeats.

WHY RESOLUTION IS MANUAL, and not inferred. It is tempting to auto-resolve a
dead letter when a later run of the same stage succeeds. That would be wrong
here: these rows are not "the stage is currently broken", they are "this
specific run stopped and its work was never finished". A later success on a
DIFFERENT item says nothing about whether the abandoned one was ever dealt with.
Somebody has to look, and this function is how they record that they did.

WHAT A RESOLUTION IS NOT: it is not a fix, and it does not restart anything. It
records that a human decided this failure needs no further action -- because the
cause was fixed, because the work was redone elsewhere, or because the item was
deliberately abandoned. The `reason` is required for exactly that ambiguity.
"""

from __future__ import annotations

from typing import Any, Sequence

from db.client import log_event

__all__ = ["ResolutionReasonRequired", "open_dead_letters", "resolve_dead_letters"]


class ResolutionReasonRequired(ValueError):
    """A dead letter closed with no account of why."""


def open_dead_letters(conn: Any, *, older_than_hours: int | None = None) -> list[dict]:
    """Everything still waiting on a human, oldest first."""
    clause = ""
    params: list[Any] = []
    if older_than_hours is not None:
        clause = "AND d.surfaced_at < now() - make_interval(hours => %s)"
        params.append(older_than_hours)
    rows = conn.execute(
        f"""
        SELECT d.id, d.stage_id, d.surfaced_at,
               s.stage_name, s.run_id,
               left(coalesce(d.error_payload->>'error', ''), 200) AS error
          FROM dead_letter d
          LEFT JOIN pipeline_stages s ON s.id = d.stage_id
         WHERE d.resolved_at IS NULL {clause}
         ORDER BY d.surfaced_at, d.id
        """,
        tuple(params),
    ).fetchall()
    return [
        {
            "id": r[0],
            "stage_id": r[1],
            "surfaced_at": r[2],
            "stage_name": r[3],
            "run_id": r[4],
            "error": r[5],
        }
        for r in rows
    ]


def resolve_dead_letters(
    conn: Any, ids: Sequence[int], *, reason: str, author: str
) -> int:
    """
    Mark dead letters dealt with. Returns how many rows this actually closed.

    The count is the RETURN VALUE rather than an assumption, because passing an
    id that was already resolved is the normal way this is used wrong -- two
    people clearing the same backlog -- and a caller that believes it closed
    five when it closed two would report a cleaner queue than exists.

    Already-resolved rows are left alone rather than re-stamped: the first
    resolution is the true one, and overwriting it would lose who actually made
    the call and when.
    """
    if not reason.strip():
        raise ResolutionReasonRequired(
            "Closing a dead letter needs a reason. The row records that a run "
            "stopped and was never finished; without a sentence, a resolved one "
            "is indistinguishable from a forgotten one."
        )
    if not ids:
        return 0

    rows = conn.execute(
        "UPDATE dead_letter SET resolved_at = now() "
        "WHERE id = ANY(%s) AND resolved_at IS NULL RETURNING id",
        (list(ids),),
    ).fetchall()
    closed = [int(r[0]) for r in rows]

    if closed:
        log_event(
            conn,
            "dead_letter.resolved",
            dead_letter_ids=closed,
            requested=list(ids),
            author=author,
            reason=reason.strip(),
        )
    return len(closed)
