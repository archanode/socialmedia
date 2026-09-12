"""
Own-post comment ingestion: poll, store, and hand qualifying comments to the
reply path.

What this closes
------------------
`community/replies.py` shipped a complete, defended reply path with no comment
SOURCE and no TRIGGER -- nothing in the system could learn that a comment
existed, so the Community Manager was unreachable code with excellent
security properties. The operator has since directed a reply cadence ("fast
replies in the first hour matter"), which is exactly the decision
`community/__init__.py` recorded as pending. This module is that cadence's
body: a function a scheduler can call every 10-15 minutes cheaply.

REQ-003, twice over
---------------------
Structurally: the ONLY publications polled come from a SELECT over OUR
`publications` table (status 'published', last `RECENT_WINDOW_HOURS`), and
`own_post_comments.publication_id` is a NOT NULL FK to that table -- a comment
on somebody else's post has no row it could even be stored in. And again at
spend time: `reply_to_comment_on_own_post` re-verifies the publication before
the ledger reservation, so this module could hand it garbage and the boundary
would still hold. Belt here, braces there, and the braces were tested first.

The cadence, and why the poll function owns it
------------------------------------------------
Fast replies in the first hour matter (operator directive), so a publication
younger than `FAST_LANE_HOURS` is polled on EVERY tick, while older ones wait
`SLOW_POLL_INTERVAL` between polls. The scheduler just calls this function on
a 10-15 minute tick; the function decides who is due from
`own_post_comment_polls.last_polled_at` in one indexed read, so an idle tick
costs two SELECTs and no network. Cadence lives HERE rather than in scheduler
config because it is a property of the behaviour, not of the trigger -- a
scheduler wired at 5 or 20 minutes changes responsiveness, never correctness.

TODO(orchestrator/scheduler -- ANOTHER AGENT'S FILE): register
`community.ingest.poll_own_post_comments` on a 10-15 minute interval trigger
(cron-or-interval per `job:backup`'s restart reasoning), constructing the
ports: `community.ports.NoLiveCommentsSource()` until the live comment
transport is wired (see that class's go-live TODO) and the reply transport of
D-29's bridge once one exists. Until both exist the job runs loud-and-empty:
every tick records `community.comments_source_unavailable` rather than a
quiet zero.

Failure directions, each chosen on purpose
--------------------------------------------
* Source down -> recorded, tick continues to the REPLY half (stored comments
  do not need the source), next tick retries. "No comments" is never written.
* Reply REFUSED (`ReplyRefused`: not our post any more, forged delimiter) ->
  the row is marked 'refused' and NEVER retried. Retrying past a security
  refusal is how a refusal stops being one.
* Reply transport failed (`PlatformError`) -> ALSO marked 'refused', and this
  is the REQ-001-shaped call: the draft may or may not have landed on the
  platform, and a retry that re-drafts and re-sends risks a DOUBLE reply from
  a brand account. A lost reply is the cheaper failure than a doubled one, so
  this fails closed and the event trail carries the detail for a human.
* `SpendCapExceeded` and our own bugs -> PROPAGATE. A breaker is only a
  breaker if what it guards cannot run past it, and a bug must fail the job
  loudly rather than mark rows.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from typing import Any, Callable

from community.ports import (
    CommentsPort,
    CommentsSourceUnavailable,
    FetchedComment,
)
from community.replies import ReplyRefused, reply_to_comment_on_own_post
from community.reply_policy import screen_comment
from config.settings import (
    get_comment_replies_enabled,
    get_comment_reply_hourly_cap,
    get_comment_reply_mode,
)
from connectors.ports import PlatformError
from db.client import log_event

__all__ = [
    "FAST_LANE_HOURS",
    "MAX_REPLIES_PER_TICK",
    "PollResult",
    "RECENT_WINDOW_HOURS",
    "SLOW_POLL_INTERVAL",
    "poll_own_post_comments",
]

#: How long after publication a post's comments are polled at all. Comment
#: volume on a small page decays within a day or two; a bounded window keeps
#: the tick's cost a function of PUBLISH cadence, not of account age.
RECENT_WINDOW_HOURS = 48

#: The operator's directive, as a number: publications younger than this are
#: polled on EVERY scheduler tick, so a 10-15 minute tick gives first-hour
#: comments a first-hour answer.
FAST_LANE_HOURS = 2

#: Publications past the fast lane are polled at most this often. An hour, so
#: the long tail of a 48h window costs a handful of port calls per tick
#: instead of all of them.
SLOW_POLL_INTERVAL = dt.timedelta(minutes=60)

#: Replies drafted per tick, bounded. Each reply is a ledgered model call;
#: a comment flood (or a hostile one) spends at most this much per tick, and
#: REQ-009's rolling-sum breaker still owns the total. The backlog is worked
#: off in id order on subsequent ticks, oldest first.
MAX_REPLIES_PER_TICK = 10


@dataclasses.dataclass(frozen=True)
class PollResult:
    """What one tick did, for the log line and the tests."""

    publications_polled: int = 0
    comments_seen: int = 0
    comments_stored: int = 0
    replies_sent: int = 0
    replies_refused: int = 0
    # Stage 1.5 outcomes, each a terminal or held state distinct from a send:
    replies_dry_run: int = 0  # drafted and logged, not sent (mode = dry_run)
    replies_queued: int = 0  # routed to a human (blocklist or escalation)
    replies_held: int = 0  # left NULL for a later tick (kill switch or cap)
    source_unavailable: bool = False


def _due_publications(
    conn: Any, now: dt.datetime
) -> list[tuple[int, str, str | None]]:
    """
    `(publication_id, platform_post_id, caption)` for every publication due a
    poll this tick. ONE query (D-01: batch reads, no per-row chatter).

    The REQ-003 boundary in executable form: this SELECT over OUR
    `publications` table is the only place polling targets come from.
    """
    rows = conn.execute(
        "SELECT p.id, p.platform_post_id, "
        "       (SELECT cv.caption_text FROM content_variants cv "
        "         WHERE cv.content_item_id = p.content_item_id "
        "           AND cv.is_selected LIMIT 1) AS caption, "
        "       p.published_at, polls.last_polled_at "
        "  FROM publications p "
        "  LEFT JOIN own_post_comment_polls polls ON polls.publication_id = p.id "
        " WHERE p.status = 'published' "
        "   AND p.platform_post_id IS NOT NULL "
        "   AND p.published_at IS NOT NULL "
        "   AND p.published_at >= %s "
        " ORDER BY p.published_at DESC, p.id",
        (now - dt.timedelta(hours=RECENT_WINDOW_HOURS),),
    ).fetchall()

    due: list[tuple[int, str, str | None]] = []
    fast_cutoff = now - dt.timedelta(hours=FAST_LANE_HOURS)
    for publication_id, platform_post_id, caption, published_at, last_polled in rows:
        if published_at >= fast_cutoff:
            pass  # fast lane: every tick
        elif last_polled is not None and now - last_polled < SLOW_POLL_INTERVAL:
            continue  # slow lane, polled recently: not due
        due.append((publication_id, str(platform_post_id), caption))
    return due


def _record_fetched(
    conn: Any, publication_id: int, comments: tuple[FetchedComment, ...]
) -> int:
    """Store fetched comments, idempotent by the migration's unique index."""
    stored = 0
    for comment in comments:
        result = conn.execute(
            "INSERT INTO own_post_comments "
            "(publication_id, platform_comment_id, body, commented_at) "
            "VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (publication_id, platform_comment_id) DO NOTHING",
            (
                publication_id,
                comment.platform_comment_id,
                comment.body,
                comment.commented_at,
            ),
        )
        stored += result.rowcount or 0
    return stored


def _mark_polled(
    conn: Any,
    publication_id: int,
    now: dt.datetime,
    comments: tuple[FetchedComment, ...],
) -> None:
    newest = max(
        (c.commented_at for c in comments if c.commented_at is not None),
        default=None,
    )
    conn.execute(
        "INSERT INTO own_post_comment_polls "
        "(publication_id, last_polled_at, last_seen_at) VALUES (%s, %s, %s) "
        "ON CONFLICT (publication_id) DO UPDATE SET "
        "last_polled_at = EXCLUDED.last_polled_at, "
        "last_seen_at = GREATEST("
        "  COALESCE(own_post_comment_polls.last_seen_at, EXCLUDED.last_seen_at),"
        "  COALESCE(EXCLUDED.last_seen_at, own_post_comment_polls.last_seen_at))",
        (publication_id, now, newest),
    )


def _cursor_for(conn: Any, publication_id: int) -> dt.datetime | None:
    row = conn.execute(
        "SELECT last_seen_at FROM own_post_comment_polls WHERE publication_id = %s",
        (publication_id,),
    ).fetchone()
    return row[0] if row else None


def poll_own_post_comments(
    conn: Any,
    *,
    comments_port: CommentsPort,
    reply_port: Any,
    now: dt.datetime | None = None,
    call_fn: Callable[..., Any] | None = None,
) -> PollResult:
    """
    One scheduler tick: fetch new comments, store them, answer what qualifies.

    Cheap by construction -- see the module docstring's cadence section. The
    two halves are deliberately independent: a dead comment source does not
    stop stored comments being answered, and a refused reply does not stop
    fetching.
    """
    now = now or dt.datetime.now(dt.timezone.utc)

    polled = comments_seen = comments_stored = 0
    source_unavailable = False

    for publication_id, platform_post_id, _caption in _due_publications(conn, now):
        try:
            fetched = comments_port.list_comments_on_own_post(
                publication_id=publication_id,
                platform_post_id=platform_post_id,
                since=_cursor_for(conn, publication_id),
            )
        except CommentsSourceUnavailable as exc:
            # Once, loudly, then stop asking THIS tick -- the source is down
            # for every publication, and one event says so better than forty.
            # "No comments" is never what gets recorded here.
            source_unavailable = True
            log_event(
                conn,
                "community.comments_source_unavailable",
                publication_id=publication_id,
                detail=str(exc),
            )
            break
        polled += 1
        comments_seen += len(fetched)
        comments_stored += _record_fetched(conn, publication_id, fetched)
        _mark_polled(conn, publication_id, now, fetched)

    # ---- the reply half: stored comments that still need an answer ---------
    pending = conn.execute(
        "SELECT c.id, c.publication_id, c.platform_comment_id, c.body, "
        "       (SELECT cv.caption_text FROM content_variants cv "
        "         WHERE cv.content_item_id = p.content_item_id "
        "           AND cv.is_selected LIMIT 1) AS caption "
        "  FROM own_post_comments c "
        "  JOIN publications p ON p.id = c.publication_id "
        " WHERE c.reply_status IS NULL "
        "   AND p.published_at >= %s "
        " ORDER BY c.id "
        " LIMIT %s",
        (now - dt.timedelta(hours=RECENT_WINDOW_HOURS), MAX_REPLIES_PER_TICK),
    ).fetchall()

    # ---- Stage 1.5 go-live gates, read fresh every tick (1.3) --------------
    # The kill switch first: one config flip (comment_replies.enabled -> false)
    # and NOTHING is drafted or sent this tick or any tick after, with no
    # restart. The pending comments stay reply_status IS NULL, so they are
    # reconsidered the moment it flips back -- a held comment is not a refused
    # one. This is why "disabled" is not a reply_status.
    replies_sent = replies_refused = replies_dry_run = replies_queued = 0
    replies_held = 0
    replies_enabled = get_comment_replies_enabled(refresh=True)
    if not replies_enabled:
        replies_held = len(pending)
        if pending:
            log_event(
                conn,
                "community.replies_disabled",
                held=replies_held,
                detail="comment_replies.enabled is not true; nothing sent",
            )
    else:
        mode = get_comment_reply_mode(refresh=True)
        hourly_cap = get_comment_reply_hourly_cap(refresh=True)
        # The per-hour cap is global across channels: count sends in the last
        # rolling hour from the one table that records them, then keep counting
        # this tick's own sends against the same ceiling.
        sent_last_hour = conn.execute(
            "SELECT count(*) FROM own_post_comments "
            " WHERE reply_status = 'sent' AND replied_at >= %s",
            (now - dt.timedelta(hours=1),),
        ).fetchone()[0]

        for comment_id, publication_id, platform_comment_id, body, caption in pending:
            # 1. Editorial screen, BEFORE any spend. A blocklisted topic
            #    (money, account loss, abuse, minors) is never auto-answered --
            #    it is queued for a human, terminally. Fail-closed and free.
            verdict = screen_comment(body)
            if not verdict.eligible:
                replies_queued += 1
                conn.execute(
                    "UPDATE own_post_comments SET reply_status = 'queued_for_human', "
                    "replied_at = %s, reply_detail = %s WHERE id = %s",
                    (now, verdict.reason, comment_id),
                )
                log_event(
                    conn,
                    "community.reply_queued",
                    own_post_comment_id=comment_id,
                    publication_id=publication_id,
                    reason=verdict.reason,
                )
                continue

            # 2. Live send cap, checked BEFORE drafting so a reply we could not
            #    send this hour does not cost a model call. Held (NULL), not
            #    refused: the next tick with headroom picks it up. Dry-run never
            #    sends, so the cap does not gate it.
            may_send = mode == "live"
            if may_send and sent_last_hour >= hourly_cap:
                replies_held += 1
                log_event(
                    conn,
                    "community.reply_held",
                    own_post_comment_id=comment_id,
                    publication_id=publication_id,
                    reason=f"hourly_cap:{hourly_cap}",
                )
                continue

            # 3. Draft, with the post-draft veto. The port is reached only for a
            #    live, non-escalated reply under the cap; everything else comes
            #    back as a draft that was NOT sent.
            try:
                draft = reply_to_comment_on_own_post(
                    conn,
                    publication_id=publication_id,
                    platform_comment_id=platform_comment_id,
                    comment_body=body,
                    port=reply_port,
                    post_caption=caption,
                    call_fn=call_fn,
                    context={"own_post_comment_id": comment_id},
                    should_send=lambda d, _send=may_send: _send
                    and not d.escalate_to_human,
                )
            except ReplyRefused as exc:
                # Security and qualification refusals are FINAL for this comment.
                replies_refused += 1
                conn.execute(
                    "UPDATE own_post_comments SET reply_status = 'refused', "
                    "replied_at = %s, reply_detail = %s WHERE id = %s",
                    (now, f"{exc.reason}: {exc}", comment_id),
                )
                log_event(
                    conn,
                    "community.reply_refused",
                    own_post_comment_id=comment_id,
                    publication_id=publication_id,
                    reason=exc.reason,
                )
                continue
            except (PlatformError, TimeoutError, ConnectionError) as exc:
                # The transport failed AFTER a draft existed, and possibly after
                # the platform accepted it -- a timeout and a reset are exactly
                # the ambiguous cases. Marked 'refused' rather than left for
                # retry: re-drafting and re-sending risks a double reply from a
                # brand account, and a lost reply is the cheaper failure
                # (REQ-001's crash-window reasoning, applied to replies).
                replies_refused += 1
                conn.execute(
                    "UPDATE own_post_comments SET reply_status = 'refused', "
                    "replied_at = %s, reply_detail = %s WHERE id = %s",
                    (now, f"send_failed: {type(exc).__name__}: {exc}", comment_id),
                )
                log_event(
                    conn,
                    "community.reply_send_failed",
                    own_post_comment_id=comment_id,
                    publication_id=publication_id,
                    detail=f"{type(exc).__name__}: {exc}",
                )
                continue

            # 4. Classify what actually happened to the draft.
            if draft.escalate_to_human:
                # The drafter's read of the comment says a human should answer.
                # Never sent -- queued, terminally, in both modes.
                replies_queued += 1
                conn.execute(
                    "UPDATE own_post_comments SET reply_status = 'queued_for_human', "
                    "replied_at = %s, escalated = true, reply_text = %s, "
                    "reply_detail = %s WHERE id = %s",
                    (now, draft.reply_text, "escalated", comment_id),
                )
                log_event(
                    conn,
                    "community.reply_queued",
                    own_post_comment_id=comment_id,
                    publication_id=publication_id,
                    reason="escalated",
                )
            elif may_send:
                # Live, eligible, under cap, not escalated -> it was sent.
                replies_sent += 1
                sent_last_hour += 1
                conn.execute(
                    "UPDATE own_post_comments SET reply_status = 'sent', "
                    "replied_at = %s, escalated = false, reply_text = %s "
                    "WHERE id = %s",
                    (now, draft.reply_text, comment_id),
                )
            else:
                # Dry-run: drafted and recorded, not sent. The 72-hour review
                # reads reply_text to decide whether to go live (v2 §7.5).
                replies_dry_run += 1
                conn.execute(
                    "UPDATE own_post_comments SET reply_status = 'dry_run', "
                    "replied_at = %s, reply_text = %s WHERE id = %s",
                    (now, draft.reply_text, comment_id),
                )
                log_event(
                    conn,
                    "community.reply_dry_run",
                    own_post_comment_id=comment_id,
                    publication_id=publication_id,
                    chars=len(draft.reply_text),
                )

    result = PollResult(
        publications_polled=polled,
        comments_seen=comments_seen,
        comments_stored=comments_stored,
        replies_sent=replies_sent,
        replies_refused=replies_refused,
        replies_dry_run=replies_dry_run,
        replies_queued=replies_queued,
        replies_held=replies_held,
        source_unavailable=source_unavailable,
    )
    log_event(
        conn,
        "community.comment_poll_completed",
        **dataclasses.asdict(result),
    )
    return result
