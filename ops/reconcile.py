"""
Correcting our records to match what the provider actually did.

`STATUS_NEEDS_RECONCILIATION` exists for the case where "an ambiguous submit may
have queued and charged for a job whose handle never reached us", and its own
comment prescribes the remedy: "list the provider's recent jobs and reconcile,
never retry". Until now there was no code that did that, so an item landing in
this status was stranded with its credits already spent.

Hit for real on 2026-09-11. Item 22's five clips were generated, charged and
downloaded; a QA gate call then failed with "Not logged in" -- almost certainly
two `claude.exe` processes racing, since the service and a hand-run driver were
ticking at once -- and the handler moved every job row to
`needs_reconciliation`. Five completed clips, roughly $1.65, unreachable by any
automatic pass.

THE ONE RULE HERE: the provider is the authority, never this process. A row is
corrected only when the vendor says that job completed. Marking a job complete
because we believe it should be is how a variant gets composited from clips that
do not exist, and the whole reason the status exists is that our record and
reality had already disagreed once.

RECONCILING IS NOT RETRYING. Nothing here submits a job or spends a credit. It
reads the provider, corrects rows that are demonstrably wrong, and puts the item
back where the ordinary resume pass can finish the work already paid for.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from db.client import log_event

logger = logging.getLogger(__name__)

__all__ = ["ReconcileResult", "reconcile_variant"]


class ReconcileResult(dict):
    """What changed, and what the provider said about each job."""


def reconcile_variant(
    conn: Any,
    variant_id: int,
    *,
    poll: Callable[[str], dict] | None = None,
    author: str = "operator",
) -> ReconcileResult:
    """
    Ask the provider about every job on this variant and correct our rows.

    Returns the per-job vendor status and whether the item was made resumable.
    An item is only released when EVERY job is confirmed complete: a partially
    reconciled variant would composite a short video from whichever clips
    happened to land, and a five-shot cut missing its middle is worse than one
    that never renders.
    """
    if poll is None:
        from generation.higgsfield_cli import HiggsfieldCLI

        poll = HiggsfieldCLI(conn=conn).poll

    rows = conn.execute(
        "SELECT id, request_json->>'provider_job_id', status "
        "FROM generation_jobs WHERE variant_id = %s ORDER BY id",
        (variant_id,),
    ).fetchall()
    if not rows:
        raise ValueError(f"variant {variant_id} has no generation jobs")

    per_job: dict[int, str] = {}
    corrected: list[int] = []
    for job_id, provider_job_id, status in rows:
        if not provider_job_id:
            per_job[job_id] = "no-provider-handle"
            continue
        try:
            vendor = str((poll(provider_job_id) or {}).get("status") or "unknown")
        except Exception as exc:  # noqa: BLE001
            logger.exception("reconcile: poll failed for job %s", job_id)
            per_job[job_id] = f"poll-failed: {type(exc).__name__}"
            continue
        per_job[job_id] = vendor
        if vendor == "completed" and status != "completed":
            conn.execute(
                "UPDATE generation_jobs SET status = 'completed', error = NULL "
                "WHERE id = %s",
                (job_id,),
            )
            corrected.append(job_id)

    all_complete = bool(per_job) and all(v == "completed" for v in per_job.values())
    released = False
    if all_complete:
        item = conn.execute(
            "SELECT content_item_id FROM content_variants WHERE id = %s",
            (variant_id,),
        ).fetchone()
        if item is not None:
            conn.execute(
                "UPDATE content_items SET status = 'planned' WHERE id = %s "
                "AND status = 'needs_reconciliation'",
                (item[0],),
            )
            released = True

    log_event(
        conn,
        "generation.variant_reconciled",
        variant_id=variant_id,
        per_job=per_job,
        corrected=corrected,
        released=released,
        author=author,
    )
    return ReconcileResult(
        variant_id=variant_id,
        per_job=per_job,
        corrected=corrected,
        released=released,
    )
