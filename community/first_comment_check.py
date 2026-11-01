"""
Check that each post's first comment (the link, D-71) actually landed.

ClickBid's Facebook posts from 2026-10-28 on were published WITH `firstComment`
in the payload -- Zernio echoes it back -- and no comment exists on any of them,
while Instagram's twin posts and every other brand's Facebook page got theirs.
Nothing noticed, because nothing looked. This looks, once per post:

  firstComment sent?  no  -> `none_sent`                          (done)
  our comment there?  yes -> `present`                            (done)
                      no  -> post it ourselves -> `backfilled`
  next tick, still no     -> `still_missing`                      (done, health)

`still_missing` after a backfill means the platform removed it, not that the
bridge dropped it -- a different problem with a different fix, so it is told
apart rather than retried forever. REQ-003: every write is a comment on OUR
publication, resolved from OUR rows, the same placement D-71 already makes.
"""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any

from db.client import log_event

logger = logging.getLogger(__name__)

EVENT = "community.first_comment_checked"
#: Outcomes after which a post is never looked at again.
TERMINAL = ("none_sent", "present", "still_missing")
#: A failed check is tried this many times in all, then left for health.
MAX_FAILED_CHECKS = 2
#: Give the bridge time to place the comment before calling it missing.
SETTLE = dt.timedelta(minutes=15)
#: How far back to look. Covers a restart after a long outage.
LOOKBACK = dt.timedelta(hours=72)
#: Posts checked per tick: two or three GETs each, every 12 minutes.
PER_TICK = 25


def _link(text: str) -> str | None:
    return next((w for w in text.split() if w.startswith("http")), None)


def ensure_first_comments(conn: Any, transport: Any, now: dt.datetime | None = None) -> dict[str, int]:
    now = now or dt.datetime.now(dt.timezone.utc)
    rows = conn.execute(
        "SELECT p.id, "
        "       EXISTS (SELECT 1 FROM events e WHERE e.category = %s "
        "                 AND e.detail->>'publication_id' = p.id::text "
        "                 AND e.detail->>'outcome' = 'backfilled') "
        "  FROM publications p JOIN channels ch ON ch.id = p.channel_id "
        " WHERE p.status = 'published' AND p.platform_post_id IS NOT NULL "
        "   AND ch.platform IN ('facebook', 'instagram') "
        "   AND p.published_at BETWEEN %s AND %s "
        "   AND NOT EXISTS (SELECT 1 FROM events e WHERE e.category = %s "
        "                     AND e.detail->>'publication_id' = p.id::text "
        "                     AND e.detail->>'outcome' = ANY(%s)) "
        "   AND (SELECT count(*) FROM events e WHERE e.category = %s "
        "          AND e.detail->>'publication_id' = p.id::text "
        "          AND e.detail->>'outcome' = 'check_failed') < %s "
        " ORDER BY p.published_at DESC LIMIT %s",
        (EVENT, now - LOOKBACK, now - SETTLE, EVENT, list(TERMINAL), EVENT,
         MAX_FAILED_CHECKS, PER_TICK),
    ).fetchall()

    counts: dict[str, int] = {}
    for publication_id, backfilled_before in rows:
        try:
            sent = transport.sent_first_comment(publication_id=publication_id)
            if sent is None:
                outcome = "none_sent"
            else:
                link = _link(sent)
                ours = transport.own_comment_bodies(publication_id=publication_id)
                if any((link and link in body) or body.strip() == sent for body in ours):
                    outcome = "present"
                elif backfilled_before:
                    outcome = "still_missing"
                else:
                    transport.comment_on_own_post(publication_id=publication_id, text=sent)
                    outcome = "backfilled"
        except Exception as exc:  # noqa: BLE001 -- one post never stops the sweep
            logger.warning("first comment check failed for publication %s: %s", publication_id, exc)
            outcome = "check_failed"
            # The bridge's own answer, not just its status: a 400 on ClickBid's
            # Facebook page said nothing until the payload was kept.
            log_event(conn, EVENT, publication_id=publication_id, outcome=outcome,
                      error=f"{type(exc).__name__}: {exc}"[:300],
                      response=str(getattr(exc, "payload", None))[:600])
        else:
            log_event(conn, EVENT, publication_id=publication_id, outcome=outcome)
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts
