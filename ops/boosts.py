"""
Recording a paid boost against a publication -- Stage 1.1 of OPERATOR-ACTIONS-v2.

When the operator boosts a post in Meta Ads Manager (v2 §7.3), they record it
here. The record's `boosted_at` is what excludes the post from the learning
signal (`learning.scoring._unscored_candidates` and the comparator baseline):
paid reach inflates the exact engagement the loop ranks on, so a boosted post's
organic performance can no longer be measured and must not train the playbook.

    from ops.boosts import record_boost, end_boost
    record_boost(conn, publication_id=42, spend_usd="15.00")   # when you place it
    end_boost(conn, publication_id=42)                          # when it stops

Usable from a dashboard route (the boost-candidate surface's "record boost"
action -- wiring that button is the remaining UI half) or directly. Writes the
publication row and one `boost.recorded` / `boost.ended` event; touches nothing
else. `boost_spend` is stored verbatim (a Decimal or a numeric string) so the
7.3 reporting reads back exactly what was spent.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from db.client import log_event


def record_boost(
    conn: Any,
    *,
    publication_id: int,
    spend_usd: Decimal | str | float | None = None,
    boosted_at: dt.datetime | None = None,
) -> str:
    """
    Mark a publication as boosted, excluding it from the learning signal.

    Idempotent-ish: recording a boost on an already-boosted post updates the
    spend and timestamp rather than erroring -- an operator correcting a figure
    is the ordinary case. Raises `ValueError` for an unknown publication.
    """
    moment = boosted_at or dt.datetime.now(dt.timezone.utc)
    row = conn.execute(
        "SELECT status, boosted_at FROM publications WHERE id = %s",
        (publication_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"no publication with id {publication_id}")
    already = row[1]

    conn.execute(
        "UPDATE publications SET boosted_at = %s, boost_spend = %s WHERE id = %s",
        (moment, spend_usd, publication_id),
    )
    log_event(
        conn,
        "boost.recorded",
        publication_id=publication_id,
        spend_usd=str(spend_usd) if spend_usd is not None else None,
        boosted_at=moment.isoformat(),
        re_recorded=already is not None,
    )
    return (
        f"publication {publication_id} recorded as boosted (spend {spend_usd}); "
        f"it is now excluded from the learning signal and the comparator baseline."
    )


def end_boost(
    conn: Any,
    *,
    publication_id: int,
    ended_at: dt.datetime | None = None,
) -> str:
    """
    Record that a boost stopped. Sets `boost_ended_at`; the exclusion STANDS.

    Ending a boost does not un-contaminate the post: its matured metrics still
    mix organic and paid reach with no way to separate them. `boosted_at` stays
    set, so the post stays out of the learning signal permanently. This field
    exists for the record and for a future pre-boost-window refinement, not to
    re-admit the post.
    """
    moment = ended_at or dt.datetime.now(dt.timezone.utc)
    updated = conn.execute(
        "UPDATE publications SET boost_ended_at = %s "
        "WHERE id = %s AND boosted_at IS NOT NULL",
        (moment, publication_id),
    )
    if getattr(updated, "rowcount", 1) == 0:
        raise ValueError(
            f"publication {publication_id} has no active boost to end "
            f"(record_boost first)"
        )
    log_event(
        conn,
        "boost.ended",
        publication_id=publication_id,
        ended_at=moment.isoformat(),
    )
    return f"publication {publication_id} boost marked ended; exclusion stands."
