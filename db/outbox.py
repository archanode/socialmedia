"""
The shared write-ahead intent primitive (D-12, D-13, D-14).

What it guarantees, stated precisely
------------------------------------
DETECTION, not survival.

    1. `begin_intent`  -- record the intent durably. COMMITTED before the side
                          effect starts.
    2. (the side effect happens here, OUTSIDE any transaction)
    3. `clear_intent`  -- persist the result AND delete the marker in ONE
                          transaction.

If the process dies between 2 and 3, the side effect happened and nothing
recorded it. That cannot be prevented -- there is no distributed transaction
between this database and TikTok's servers, and pretending otherwise is the
failure D-14 names. What CAN be guaranteed is that the crash leaves a committed
marker behind, so the next startup's `pending_intents` call finds it. The state
is then *known-uncertain* instead of silently wrong, and a caller that owns the
kind decides whether to probe, repair, or page a human.

This is SPIKE-002's `token_store.py` generalized, not reimplemented (D-12,
CONTEXT "Reusable Assets"). The spike's `refresh_inflight` table becomes rows in
`write_ahead_intents` with kind='token_refresh'; REQ-001's publish path becomes
rows with kind='publish'. The spike file stays where it is as SPIKE evidence;
its pattern moved here.

What deliberately is NOT here
-----------------------------
`recover()`. The spike's recovery probes TikTok with the token it was about to
spend, because for THAT kind, "did the effect happen?" is answerable only by
trying it. There is no generic answer -- a publish probes `status/fetch` by
publish_id, a refresh probes the token endpoint, and a future kind will probe
something else again. Auto-repair therefore belongs to the adapter that owns the
kind (D-14). This module's job ends at making the uncertainty visible.

Also not here: any notion of retry, backoff, or queueing. A row means "recorded
and not cleared", nothing more. See the migration's header for why there is no
status column.

The transaction rule that is structural, not stylistic
------------------------------------------------------
The external call must NOT run inside a transaction opened by this module. Over
a networked Postgres (D-01/D-03) an open transaction spanning an HTTP call holds
row locks for the duration of somebody else's outage. `db/client.py` sets
`idle_in_transaction_session_timeout` to 30s so that a bug of this shape fails
loudly rather than silently degrading, but the primary defense is that
`begin_intent` returns with its transaction already committed -- there is no
open transaction to accidentally hold.
"""

from __future__ import annotations

import uuid
from typing import Any, Callable

import psycopg
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row
from psycopg.types.json import Json

from db.client import log_event

__all__ = [
    "AlreadyInFlight",
    "CrashInjected",
    "IntentNotFound",
    "begin_intent",
    "clear_intent",
    "pending_intents",
]


class AlreadyInFlight(Exception):
    """
    An intent for this (kind, intent_key) is already recorded and uncleared.

    Raised instead of overwriting, because overwriting is how a refresh token
    gets double-spent (spike scenario 7) and how one content item gets published
    twice (REQ-001). The caller's correct response is never "retry immediately"
    -- it is to look at `pending_intents`, because either another worker is
    mid-effect right now, or a previous attempt died and left this behind.
    """


class IntentNotFound(Exception):
    """
    `clear_intent` found no marker matching (kind, intent_key, attempt_id).

    This is raised rather than shrugged, and the enclosing transaction is rolled
    back with it, so the result write does not land either. A missing marker
    means something else already cleared it -- a recovery path, a second worker,
    or an operator -- and in every one of those cases applying this attempt's
    result on top would be a silent double-apply of a result that may already
    have been superseded.
    """


class CrashInjected(Exception):
    """
    Raised by a test seam to simulate the process dying at a chosen point.

    Carried over from `token_store.py`'s `crash_at` parameter, which CONTEXT
    lists as an Established Pattern. The alternative -- actually killing a
    process to test each window -- is used where it is the only honest option
    (REQ-014's resume proof kills a real subprocess); for the windows *inside*
    one function, an injected exception hits the exact instruction boundary the
    test means to hit, every time.
    """


def begin_intent(
    conn: psycopg.Connection,
    kind: str,
    key: str,
    payload: dict[str, Any] | None = None,
    generation: int = 0,
    crash_after_begin: Callable[[], None] | None = None,
) -> str:
    """
    Step 1: durably record the intent BEFORE the side effect. Returns attempt_id.

    Mirrors `token_store.py`'s "BEGIN IMMEDIATE -> INSERT refresh_inflight ->
    COMMIT". The transaction is committed when this function returns; the caller
    then performs the side effect with nothing open.

    Raises `AlreadyInFlight` if a marker for this (kind, key) already exists.
    That check is the unique index itself, not a preceding SELECT: a
    check-then-insert has a race between the two statements, and the index does
    not.

    `crash_after_begin` is a test-only seam invoked after the COMMIT and before
    returning -- the point where the marker exists and the side effect has not
    started (spike scenario 3).
    """
    attempt = uuid.uuid4()
    try:
        with conn.transaction():
            conn.execute(
                "INSERT INTO write_ahead_intents "
                "(kind, intent_key, attempt_id, payload_json, generation) "
                "VALUES (%s, %s, %s, %s, %s)",
                (kind, key, attempt, Json(payload or {}), generation),
            )
            # Inside the same transaction as the marker: an intent that was
            # recorded but left no event, or an event with no marker, would both
            # be lies about what happened.
            log_event(
                conn,
                "intent.begin",
                kind=kind,
                intent_key=key,
                attempt_id=str(attempt),
                generation=generation,
            )
    except UniqueViolation as exc:
        # Note what is NOT done here: no ON CONFLICT DO NOTHING, no upsert. The
        # collision is information, and swallowing it would let two callers both
        # believe they hold the intent.
        raise AlreadyInFlight(f"{kind}:{key} already in flight") from exc

    if crash_after_begin is not None:
        crash_after_begin()

    return str(attempt)


def clear_intent(
    conn: psycopg.Connection,
    kind: str,
    key: str,
    attempt_id: str,
    apply_result: Callable[[psycopg.Connection], None],
    crash_before_clear: Callable[[], None] | None = None,
) -> None:
    """
    Step 3: persist the result AND delete the marker in ONE transaction (D-13).

    `apply_result(conn)` performs the caller's result-persisting writes using
    this same open transaction -- e.g. `UPDATE publications SET platform_post_id
    = ...` or `UPDATE accounts SET token_expires_at = ...`. It must not perform
    I/O of its own; anything it does is inside a transaction holding row locks.

    The single-transaction property is the whole design. Two transactions --
    "write the result, then delete the marker" -- would reintroduce a window
    where the result is durable and the marker still says an attempt is in
    flight, which on the next startup looks identical to a real crash and
    invites a duplicate side effect.

    `crash_before_clear` is a test-only seam invoked INSIDE the transaction,
    after `apply_result` and before the DELETE (spike scenario 6): a crash there
    must roll back both, leaving the marker intact and the result unwritten.

    Raises `IntentNotFound` -- rolling back everything, including
    `apply_result`'s writes -- if the marker is gone or belongs to another
    attempt.
    """
    attempt = uuid.UUID(attempt_id)
    with conn.transaction():
        apply_result(conn)

        if crash_before_clear is not None:
            crash_before_clear()

        row = conn.execute(
            "DELETE FROM write_ahead_intents "
            "WHERE kind = %s AND intent_key = %s AND attempt_id = %s "
            "RETURNING id",
            (kind, key, attempt),
        ).fetchone()
        if row is None:
            raise IntentNotFound(
                f"no in-flight intent {kind}:{key} for attempt {attempt_id}"
            )

        log_event(
            conn,
            "intent.clear",
            kind=kind,
            intent_key=key,
            attempt_id=attempt_id,
        )


def pending_intents(
    conn: psycopg.Connection,
    kind: str | None = None,
    quiet_attempt_ids: Any = None,
) -> list[dict[str, Any]]:
    """
    The startup-detection read. A non-empty result is the D-13 contract firing.

    Each row is an intent that was recorded and never cleared: either an attempt
    running right now, or the residue of one that died. This module cannot tell
    those apart and does not try -- `started_at` is returned so the caller can
    apply its own staleness threshold, the same way the reaper uses
    `heartbeat_at`.

    A non-empty result also writes one `intent.pending_on_startup` event. That
    makes the detection itself auditable: "we found N uncleared intents at
    07:14" is then answerable by query rather than by trusting that whoever
    called this logged it. The event is only written when there is something to
    report, so a healthy poll does not fill the forensic log with silence.

    `quiet_attempt_ids` narrows what counts as "something to report", not what
    is RETURNED. D-39 commits a publish's own markers inside the approval
    transaction, so by the time `publish_item` takes this snapshot its own
    fresh markers exist -- and every healthy publish was logging
    `intent.pending_on_startup` about work it started forty milliseconds
    earlier. An alert that fires on every success is an alert the operator
    learns to scroll past, which is D-43's fatigue failure arriving through
    the forensic log. The rows themselves are still returned unconditionally:
    the caller NEEDS its own markers in the snapshot to recognise them as its
    own (`_publish_one_channel`'s fresh-attempt check), and filtering them out
    of the return would break exactly that. Filtered in Python rather than in
    SQL because db/ is under the AST tripwire that forbids dynamically built
    SQL.
    """
    with conn.cursor(row_factory=dict_row) as cur:
        # Two literal queries rather than one composed with an optional WHERE
        # clause: db/ is under an AST tripwire that forbids dynamically built
        # SQL (tests/test_permission_discipline.py), and the duplication is
        # three lines against a rule worth keeping absolute.
        #
        # attempt_id is cast to text in SQL so callers compare against the
        # string `begin_intent` returned, rather than depending on how psycopg
        # happens to adapt a UUID column today.
        if kind is None:
            cur.execute(
                "SELECT id, kind, intent_key, attempt_id::text AS attempt_id, "
                "payload_json, generation, started_at "
                "FROM write_ahead_intents ORDER BY started_at, id"
            )
        else:
            cur.execute(
                "SELECT id, kind, intent_key, attempt_id::text AS attempt_id, "
                "payload_json, generation, started_at "
                "FROM write_ahead_intents WHERE kind = %s ORDER BY started_at, id",
                (kind,),
            )
        rows = [dict(r) for r in cur.fetchall()]

    quiet = {str(a) for a in (quiet_attempt_ids or ())}
    reportable = [r for r in rows if r["attempt_id"] not in quiet]
    if reportable:
        log_event(
            conn,
            "intent.pending_on_startup",
            kind=kind,
            count=len(reportable),
            intents=[
                {
                    "kind": r["kind"],
                    "intent_key": r["intent_key"],
                    "attempt_id": r["attempt_id"],
                    "started_at": r["started_at"],
                }
                for r in reportable
            ],
        )

    return rows
