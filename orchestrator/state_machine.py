"""
The durable pipeline state machine (REQ-014).

The whole design rests on one rule: **durability lives in the database, never in
the process.** APScheduler triggers work; it does not remember it. If this
process is killed between any two statements below, everything needed to pick up
where it left off is already committed in `pipeline_runs`/`pipeline_stages`, and
a fresh process recomputes its cursor from those rows alone -- no in-memory
state, no scheduler jobstore, no local file.

Two resume granularities, and only the first is this module's job
-------------------------------------------------------------------
1. COARSE (here): `pipeline_stages.status` records which named stage last
   completed. Resuming means skipping every `completed` stage and re-entering
   the one that was `running`/`interrupted` at crash time.

2. FINE (NOT here -- the outbox primitive, plan 01-04): re-entering an
   interrupted stage may re-run a body that already performed an external side
   effect once, e.g. a platform POST. Coarse resume cannot protect that; only a
   write-ahead intent record can. A stage whose body is naturally idempotent
   needs only (1). A stage that calls an external API needs both.

Conflating these produces a state machine that resumes correctly at the stage
level while cheerfully double-posting inside a stage.
"""

from __future__ import annotations

import json
import datetime as dt
import logging
import threading
from typing import Any, Callable, Iterable

import psycopg

from db.client import get_conn, log_event
from db.spend_guard import SpendCapExceeded, check_stage_launch
from notify import NullNotifier

logger = logging.getLogger(__name__)

# stage_name -> stage body. Populated by orchestrator.stages at import time.
# A stage body's signature is fn(run_id: int, stage_id: int, conn) -> dict|None;
# the returned dict is persisted to pipeline_stages.output_json.
STAGE_REGISTRY: dict[str, Callable[..., Any]] = {}

# pipeline_type -> ordered stage names. The tracer is the only pipeline in this
# plan; the real pipelines arrive with their stages in later plans.
PIPELINES: dict[str, list[str]] = {
    "tracer": ["collect", "report"],
}

# How often a long-running stage refreshes its heartbeat. Must be comfortably
# below the reaper's staleness threshold (5 minutes) or a healthy stage gets
# reaped out from under itself.
HEARTBEAT_INTERVAL_SECONDS = 30

# A stage is claimable only from these statuses. This is the CAS predicate, and
# it is deliberately narrow: a stage sitting in 'running' is either genuinely
# executing in another process or is the wreckage of a killed one, and only the
# reaper -- which judges by heartbeat staleness -- is allowed to decide which.
CLAIMABLE_STATUSES = ("pending", "interrupted")

# Statuses that mean "this run still has work owed". The idempotent-launch guard
# uses exactly this set. Note that 'failed' is NOT here: a failed run has a
# dead_letter row waiting for a human, and quietly resuming or superseding it
# would bury the thing the dead letter exists to surface.
ACTIVE_RUN_STATUSES = ("running", "interrupted")


class ActiveRunExists(Exception):
    """An active run already exists for this (asset_id, pipeline_type)."""

    def __init__(self, run_id: int) -> None:
        super().__init__(f"active run {run_id} already exists")
        self.run_id = run_id


class StageClaimFailed(Exception):
    """
    A stage could not be claimed because its status was not claimable.

    In practice this means the stage is sitting in 'running': either another
    process genuinely owns it, or a previous process was killed while holding it
    and the reaper has not yet marked it 'interrupted'. Resuming is blocked
    until the reaper adjudicates -- which is exactly the intended behavior, not
    a bug to route around by widening the CAS predicate.
    """


class StageFailed(Exception):
    """A stage body raised. The run is dead-lettered but remains resumable."""


# ---------------------------------------------------------------------------
# Run lifecycle
# ---------------------------------------------------------------------------


def find_active_run(
    conn: psycopg.Connection, asset_id: int | None, pipeline_type: str
) -> int | None:
    """Return the id of an in-flight run for this asset/pipeline, if any."""
    row = conn.execute(
        """
        SELECT id FROM pipeline_runs
         WHERE asset_id IS NOT DISTINCT FROM %s
           AND pipeline_type = %s
           AND status = ANY(%s)
         ORDER BY id
         LIMIT 1
        """,
        (asset_id, pipeline_type, list(ACTIVE_RUN_STATUSES)),
    ).fetchone()
    return row[0] if row else None


def create_run(
    conn: psycopg.Connection,
    asset_id: int | None,
    pipeline_type: str,
    stage_names: Iterable[str],
) -> int:
    """
    Create a run and its stages (all 'pending'), returning the run id.

    Refuses if an active run already exists for the same
    (asset_id, pipeline_type). This is the idempotent-launch guard, and it lives
    HERE rather than only in the scheduler on purpose: APScheduler's `coalesce`
    collapses missed triggers, but a scheduler that was down across a reboot is
    only one of the ways a duplicate launch can arrive. The guard has to sit at
    the level every launch path passes through.

    Residual race: this is check-then-insert inside one transaction, which under
    READ COMMITTED does not prevent two concurrent creators from both passing
    the check. That is accepted rather than overlooked -- D-04 puts exactly one
    orchestrator process in this architecture, so this is defense in depth
    against a duplicate trigger, not against genuine concurrency. If a second
    orchestrator ever becomes real, this needs a partial unique index on
    (asset_id, pipeline_type) WHERE status IN ('running','interrupted'), which
    moves the guarantee into the database where it belongs.
    """
    stage_names = list(stage_names)
    if not stage_names:
        raise ValueError("a run needs at least one stage")

    with conn.transaction():
        existing = find_active_run(conn, asset_id, pipeline_type)
        if existing is not None:
            raise ActiveRunExists(existing)

        run_id = conn.execute(
            """
            INSERT INTO pipeline_runs (asset_id, pipeline_type, status)
            VALUES (%s, %s, 'running')
            RETURNING id
            """,
            (asset_id, pipeline_type),
        ).fetchone()[0]

        # ONE statement for all stages, not one per stage -- over a networked
        # Postgres, per-row chatter is the dominant latency cost (D-03).
        # unnest() with WITH ORDINALITY: array order is preserved, and ordering
        # the insert by it means the IDENTITY ids come out in stage order, which
        # is what `load_stages`'s ORDER BY id relies on to reconstruct the
        # pipeline sequence.
        conn.execute(
            """
            INSERT INTO pipeline_stages (run_id, stage_name, status)
            SELECT %s, name, 'pending'
              FROM unnest(%s::text[]) WITH ORDINALITY AS t(name, ord)
             ORDER BY t.ord
            """,
            (run_id, stage_names),
        )

        log_event(
            conn,
            "run.created",
            run_id=run_id,
            asset_id=asset_id,
            pipeline_type=pipeline_type,
            stages=stage_names,
        )

    return run_id


def create_or_resume_run(
    conn: psycopg.Connection,
    asset_id: int | None,
    pipeline_type: str,
    stage_names: Iterable[str] | None = None,
) -> int:
    """
    Return the run to work on: the existing active one, or a fresh one.

    A run left `interrupted` by the reaper is active-and-resumable -- it must not
    become eligible for a fresh `create_run`, and it must not be silently
    skipped either. Both of those failure modes look like success from the
    outside (a new run appears / the process exits 0) while quietly abandoning
    the work the crash interrupted.
    """
    existing = find_active_run(conn, asset_id, pipeline_type)
    if existing is not None:
        return existing
    if stage_names is None:
        stage_names = PIPELINES[pipeline_type]
    return create_run(conn, asset_id, pipeline_type, stage_names)


def load_stages(conn: psycopg.Connection, run_id: int) -> list[dict[str, Any]]:
    """
    Load every stage of a run in ONE query.

    Batch read, never a per-stage lookup loop (D-03): the resume cursor is
    computed from this list in Python, not by walking the table.
    """
    rows = conn.execute(
        """
        SELECT id, stage_name, status, retry_count
          FROM pipeline_stages
         WHERE run_id = %s
         ORDER BY id
        """,
        (run_id,),
    ).fetchall()
    return [
        {"id": r[0], "stage_name": r[1], "status": r[2], "retry_count": r[3]}
        for r in rows
    ]


# ---------------------------------------------------------------------------
# Stage transitions
# ---------------------------------------------------------------------------


def claim_stage(conn: psycopg.Connection, stage_id: int) -> bool:
    """
    Atomically take ownership of a stage. Returns False if someone else has it.

    ONE statement, compare-and-swap. This shape is chosen over a lock for two
    specific reasons:

      * It holds no lock across statements, so it is correct under any Supavisor
        pooling mode -- including transaction mode, should this ever move there.
      * There is nothing to leak. A process killed the instant after this commits
        leaves a committed 'running' row and no dangling lock, which is precisely
        the state the reaper is built to recognize.

    Advisory locks were deliberately rejected for claiming: they are released
    automatically on disconnect, so a crash would erase the very evidence that a
    stage was in flight.

    Zero rows returned means the CAS predicate did not match -- another claimant
    won, or the stage is 'running' wreckage awaiting the reaper.
    """
    row = conn.execute(
        """
        UPDATE pipeline_stages
           SET status       = 'running',
               started_at   = COALESCE(started_at, now()),
               heartbeat_at = now()
         WHERE id = %s
           AND status = ANY(%s)
        RETURNING id
        """,
        (stage_id, list(CLAIMABLE_STATUSES)),
    ).fetchone()
    return row is not None


def heartbeat(
    conn: psycopg.Connection, run_id: int, stage_id: int | None = None
) -> None:
    """
    Refresh liveness timestamps for a run and, if given, its running stage.

    This is the ONLY signal that distinguishes "working" from "dead" -- there is
    no other. A stage that does long work without heartbeating will be reaped as
    stale and re-entered while it is still running.
    """
    conn.execute(
        "UPDATE pipeline_runs SET heartbeat_at = now() WHERE id = %s", (run_id,)
    )
    if stage_id is not None:
        conn.execute(
            "UPDATE pipeline_stages SET heartbeat_at = now() WHERE id = %s",
            (stage_id,),
        )


def complete_stage(
    conn: psycopg.Connection, stage_id: int, output: dict[str, Any] | None = None
) -> None:
    """
    Mark a stage completed and persist its output.

    `allow_nan=False` ON THE SERIALISER (06-REVIEW WR-05). Python's `json.dumps`
    defaults to `allow_nan=True` and emits the bare tokens `NaN`, `Infinity` and
    `-Infinity`, none of which is valid JSON. `output_json` is JSONB, so
    Postgres rejects the string and the stage dead-letters on a syntax error
    naming a BYTE OFFSET -- with nothing anywhere saying which field of which
    stage's output held the number. That is what the scoring stage did when
    `channel_scoreboard` returned a NaN central metric for an empty window.

    The value fix is in `learning.scoring`; this is the SEAM fix, and it is
    worth having on its own: with `allow_nan=False` the next non-finite number
    to reach this boundary raises a Python `ValueError` at the point of
    serialisation, inside the stage that produced it, rather than as a Postgres
    parse error two layers down. A guard whose failure names the culprit is a
    different tool from one whose failure names an offset.
    """
    with conn.transaction():
        row = conn.execute(
            """
            UPDATE pipeline_stages
               SET status       = 'completed',
                   completed_at = now(),
                   heartbeat_at = now(),
                   output_json  = %s,
                   error        = NULL
             WHERE id = %s
            RETURNING run_id, stage_name
            """,
            (json.dumps(output or {}, default=str, allow_nan=False), stage_id),
        ).fetchone()
        if row is None:
            raise LookupError(f"no pipeline_stages row with id {stage_id}")
        run_id, stage_name = row
        log_event(
            conn,
            "stage.completed",
            run_id=run_id,
            stage_id=stage_id,
            stage_name=stage_name,
        )


def fail_stage(
    conn: psycopg.Connection, stage_id: int, error_payload: dict[str, Any]
) -> None:
    """
    Mark a stage failed and record a dead_letter row.

    Deliberately touches NO other stage and does NOT terminate the run. A
    completed sibling stays completed, and the run remains resumable -- an
    operator who fixes the underlying cause can re-drive it without redoing
    everything that already succeeded.

    This is the DURABLE half of ROADMAP criterion 3. The human half -- paging
    the operator -- is deliberately NOT done here: this function is also called
    from the reaper's recovery path and from tests that assert on rows, and a
    page fired from inside the row-writing function would fire in all of those
    too. `resume_run` pages, once, at the point where a stage actually failed.
    """
    with conn.transaction():
        row = conn.execute(
            """
            UPDATE pipeline_stages
               SET status       = 'failed',
                   heartbeat_at = now(),
                   error        = %s,
                   retry_count  = retry_count + 1
             WHERE id = %s
            RETURNING run_id, stage_name
            """,
            (str(error_payload.get("error", ""))[:2000], stage_id),
        ).fetchone()
        if row is None:
            raise LookupError(f"no pipeline_stages row with id {stage_id}")
        run_id, stage_name = row

        conn.execute(
            "INSERT INTO dead_letter (stage_id, error_payload) VALUES (%s, %s)",
            (stage_id, json.dumps(error_payload, default=str)),
        )
        log_event(
            conn,
            "stage.failed",
            run_id=run_id,
            stage_id=stage_id,
            stage_name=stage_name,
            error=error_payload.get("error"),
        )


def sync_run_status(conn: psycopg.Connection, run_id: int) -> str:
    """
    Recompute a run's status from its stages and persist it. Returns the status.

    The run row is derived state -- the stages are the truth. Deriving it rather
    than tracking it separately means the two can never disagree after a crash
    at an awkward moment.

    Precedence, MOST-TERMINAL first -- and 'failed' has to come first:

      any failed           -> 'failed'       (dead-lettered; needs a human)
      any pending/running  -> 'running'      (work still owed, process alive)
      any interrupted      -> 'interrupted'  (crashed; resumable)
      otherwise            -> 'completed'

    Why 'failed' outranks 'pending', which is not the obvious ordering:
    `resume_run` BREAKS at a failed stage rather than driving past it, so every
    stage behind a failure stays 'pending' permanently. Ranking 'pending' higher
    would read that unreachable queued work as evidence the run is still going,
    and the run would report 'running' forever. Three things follow from that,
    none of them visible:

      1. `find_active_run` matches ACTIVE_RUN_STATUSES, so `create_or_resume_run`
         keeps returning this wedged run -- the asset/pipeline can never start a
         new run again.
      2. Every scheduled trigger re-enters `resume_run`, re-hits the failed
         stage, breaks. A no-progress loop on the schedule, indefinitely.
      3. The UPDATE below stamps `heartbeat_at = now()` on EVERY call, including
         that no-op. `ops.health._stalled_runs` pages only when a 'running'
         run's heartbeat goes stale -- so the act of failing to make progress is
         what keeps the run looking alive, and the stall detector can never fire
         for the one condition it exists to catch.

    'pending' means work is OWED, not that it is reachable. Only a run with no
    failure in it can treat queued stages as progress.
    """
    counts = {
        r[0]: r[1]
        for r in conn.execute(
            "SELECT status, count(*) FROM pipeline_stages WHERE run_id = %s "
            "GROUP BY status",
            (run_id,),
        ).fetchall()
    }
    if counts.get("failed"):
        # First, not last. See the precedence note above -- a failure halts
        # every stage behind it, so queued work is not progress.
        status = "failed"
    elif counts.get("pending") or counts.get("running"):
        status = "running"
    elif counts.get("interrupted"):
        status = "interrupted"
    else:
        status = "completed"

    conn.execute(
        """
        UPDATE pipeline_runs
           SET status       = %s,
               heartbeat_at = now(),
               completed_at = CASE WHEN %s = 'completed' THEN now() ELSE NULL END
         WHERE id = %s
        """,
        (status, status, run_id),
    )
    return status


# ---------------------------------------------------------------------------
# Paging (ROADMAP criterion 3, the half that reaches a human)
# ---------------------------------------------------------------------------


#: How long a repeating fault stays quiet after it has been reported once.
#:
#: Six hours, chosen against the generation tick's thirty minutes: long enough
#: that a fault which cannot fix itself pages roughly four times a day instead
#: of forty-eight, short enough that a still-broken system re-announces itself
#: within a working day rather than going quiet and being forgotten.
PAGE_COOLDOWN = dt.timedelta(hours=6)

#: Distinguishes "caller said nothing about a key" from "caller explicitly said
#: None", which means never dedupe this page.
_DEFAULT_SENTINEL = object()


def _claim_page_slot(
    conn: psycopg.Connection, key: str, title: str, body: str
) -> tuple[bool, int]:
    """
    May this page go out, and how many were swallowed since the last one?

    One statement, so two processes racing the same key cannot both decide they
    are the one allowed to send: the UPSERT either resets the counter (this
    caller pages) or bumps it (this caller stays quiet), and exactly one of them
    can win that row.

    `suppressed = 0` IS the send signal, rather than a timestamp comparison.
    The first draft returned `last_paged_at >= now() - INTERVAL '1 second'`,
    which is wrong in the case the tests hit immediately: two pages inside the
    same second both see a fresh `last_paged_at` and both send. Reading the
    counter has no such window -- it is set to zero on precisely the path that
    grants the send, so the two cannot disagree.

    The `prior` CTE exists because the reset destroys the number worth
    reporting. A CTE sees the snapshot from before the statement, so it still
    holds how many were swallowed while this key was quiet.
    """
    row = conn.execute(
        """
        WITH prior AS (
            SELECT suppressed FROM operator_pages WHERE dedupe_key = %s
        ), upserted AS (
            INSERT INTO operator_pages
                (dedupe_key, last_paged_at, suppressed, last_title, last_body)
            VALUES (%s, now(), 0, %s, %s)
            ON CONFLICT (dedupe_key) DO UPDATE SET
                -- Cooldown expired: take the slot and page. Otherwise count it
                -- and leave last_paged_at alone, so the cooldown is measured
                -- from the last DELIVERY rather than the last occurrence.
                last_paged_at = CASE
                    WHEN operator_pages.last_paged_at < now() - %s::interval
                    THEN now() ELSE operator_pages.last_paged_at END,
                suppressed = CASE
                    WHEN operator_pages.last_paged_at < now() - %s::interval
                    THEN 0 ELSE operator_pages.suppressed + 1 END,
                last_title = EXCLUDED.last_title,
                last_body = EXCLUDED.last_body,
                updated_at = now()
            RETURNING suppressed
        )
        SELECT (SELECT suppressed FROM upserted) = 0 AS may_send,
               COALESCE((SELECT suppressed FROM prior), 0) AS prior_suppressed
        """,
        (key, key, title, body, PAGE_COOLDOWN, PAGE_COOLDOWN),
    ).fetchone()
    conn.commit()
    if row is None:
        return True, 0
    return bool(row[0]), int(row[1])


def page_operator(
    notifier: Any,
    conn: psycopg.Connection,
    title: str,
    body: str,
    **meta: Any,
) -> None:
    """
    Page, and never let paging become the failure.

    Every call site is inside an `except` block. If `notifier.page(...)` raised
    from there, its exception would REPLACE the one being handled -- the
    dead_letter row would describe Telegram being unreachable instead of the
    thing that actually broke, and the real error would be gone. So the page is
    wrapped, and a page that could not be delivered is itself recorded as a
    `page.failed` event.

    That event is the point. "The operator was never told" has to be answerable
    by query afterwards; a pager that fails silently converts a 3am outage into
    a 9am surprise with no trail explaining why nobody was woken.

    This module takes a PORT and knows nothing about any transport (D-10) --
    there is deliberately no import of any concrete adapter anywhere in this
    file.

    DEDUPLICATION (2026-09-11)
    ---------------------------
    A persistent fault pages ONCE per `PAGE_COOLDOWN`, not once per tick. The
    generation stage failed every thirty minutes for hours with a byte-identical
    CLINotFoundError, and the operator asked for it to stop -- rightly: an
    operator who learns the pager repeats starts skimming it, and the next page,
    the one about something new, arrives inside that noise.

    It is not a mute, and the distinction is the whole design. Every occurrence
    is still counted in `operator_pages` and still written to `events`, so "how
    long has this been broken" and "how many times" stay answerable. Only the
    buzzing is suppressed, and the page that does get through carries the count
    it stands for -- "and 11 more since 11:26" says more than eleven identical
    messages did.

    The key is `stage:category`, never the message text: every repeat carries a
    different run_id and stage_id, so keying on the body would dedupe nothing,
    which is the bug. A caller with a better key passes `dedupe_key`; a caller
    that passes `dedupe_key=None` explicitly is saying this page is unique and
    must always go out.

    FAIL OPEN, ALWAYS. If the dedupe bookkeeping raises for any reason, the page
    is sent. A missing page is a worse outcome than a duplicate one, and a
    suppressor that can swallow alerts when the database is unhappy is precisely
    the wrong thing to have during an incident.
    """
    key = meta.pop("dedupe_key", _DEFAULT_SENTINEL)
    if key is _DEFAULT_SENTINEL:
        stage = meta.get("stage") or meta.get("category") or "unknown"
        key = f"{stage}:{meta.get('category', 'unknown')}"

    suffix = ""
    if key is not None:
        try:
            allowed, suppressed = _claim_page_slot(conn, key, title, body)
            if not allowed:
                return
            if suppressed:
                suffix = (
                    f"\n\n(and {suppressed} more like this since the last "
                    f"alert -- suppressed to keep the pager useful)"
                )
        except Exception:
            # Fail open. See the docstring.
            logger.exception("page dedupe failed; sending anyway: %s", title)

    try:
        notifier.page(title, body + suffix, **meta)
    except Exception as exc:
        logger.exception("failed to page the operator: %s", title)
        try:
            log_event(
                conn,
                "page.failed",
                title=title,
                page_error=f"{type(exc).__name__}: {exc}",
                meta=meta,
            )
        except Exception:
            # The forensic write failed too. Nothing further is useful here, and
            # raising would defeat the entire purpose of this function.
            logger.exception("could not even record the page failure")


# ---------------------------------------------------------------------------
# Driving a run
# ---------------------------------------------------------------------------


class _Heartbeater:
    """
    Background daemon thread that keeps a running stage's heartbeat fresh.

    Without this, any stage taking longer than the reaper's staleness threshold
    would be reaped and re-entered while still executing -- the reaper cannot
    tell "slow" from "dead" by any means other than this timestamp.

    Daemon, and swallows its own errors: a transient DB blip during a heartbeat
    must not kill the stage that is doing the actual work. The worst case of a
    missed beat is a spurious reap, which the state machine already tolerates.
    """

    def __init__(self, run_id: int, stage_id: int) -> None:
        self._run_id = run_id
        self._stage_id = stage_id
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._loop, name=f"heartbeat-run{run_id}", daemon=True
        )

    def _loop(self) -> None:
        while not self._stop.wait(HEARTBEAT_INTERVAL_SECONDS):
            try:
                with get_conn() as conn:
                    heartbeat(conn, self._run_id, self._stage_id)
            except Exception:
                pass

    def __enter__(self) -> "_Heartbeater":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()


def resume_run(
    conn: psycopg.Connection, run_id: int, notifier: Any | None = None
) -> str:
    """
    Drive a run to completion from wherever it actually is. Returns run status.

    `notifier` is a `connectors.ports.NotificationPort` and defaults to a no-op,
    so every two-argument call written before plan 01-06 stays valid and so this
    module keeps knowing nothing about Telegram. The composition root
    (`orchestrator/main.py`) is what injects the live adapter.

    The cursor is recomputed from `pipeline_stages` status alone -- nothing is
    remembered across the process boundary, because nothing survives it. That is
    the entire REQ-014 contract in one sentence.

      completed              -> skip. Never re-executed. This is what stops a
                                resume from repeating finished work.
      pending / interrupted  -> claim and execute.
      running                -> NOT claimable. Either another process owns it or
                                it is the wreckage of a killed one; only the
                                reaper, judging by heartbeat staleness, may
                                decide. Raises StageClaimFailed.
      failed                 -> stop driving. The dead_letter row needs a human.
    """
    notifier = notifier if notifier is not None else NullNotifier()

    row = conn.execute(
        "SELECT pipeline_type, status, asset_id FROM pipeline_runs WHERE id = %s",
        (run_id,),
    ).fetchone()
    if row is None:
        raise LookupError(f"no pipeline_runs row with id {run_id}")
    pipeline_type, run_status, asset_id = row
    if run_status == "completed":
        return "completed"

    stages = load_stages(conn, run_id)
    log_event(
        conn,
        "run.resumed",
        run_id=run_id,
        pipeline_type=pipeline_type,
        from_status=run_status,
        cursor=[(s["stage_name"], s["status"]) for s in stages],
    )

    conn.execute(
        "UPDATE pipeline_runs SET status = 'running', heartbeat_at = now() "
        "WHERE id = %s",
        (run_id,),
    )

    for stage in stages:
        name, stage_id, status = stage["stage_name"], stage["id"], stage["status"]

        if status == "completed":
            continue

        if status == "failed":
            # A prior failure is dead-lettered and awaiting an operator. Driving
            # past it would execute later stages on the strength of a step that
            # did not actually happen.
            break

        # REQ-009. The spend circuit breaker sits HERE -- between deciding a
        # stage is next and claiming it -- because this is the only place a
        # stage transitions into 'running', and refusing after that transition
        # would already have started the work.
        #
        # Checked per stage rather than once per run: a run that crosses the cap
        # partway through stops at the next stage boundary instead of spending
        # to the end of its stage list. One aggregate query per stage is a cheap
        # price for that.
        #
        # The exception PROPAGATES. It is deliberately not swallowed into
        # fail_stage(): a refused launch is not a stage failure, the stage did
        # not fail, it never ran. Dead-lettering it would file a bug report
        # about the governance layer working correctly, and would mark the stage
        # 'failed' -- taking it out of the resumable set, so the run would not
        # pick up again once the window rolls or the operator raises the cap.
        # The run stays exactly where it is, resumable, with a `spend.refused`
        # row on the forensic log for the health job in 01-06 to page on.
        try:
            check_stage_launch(
                conn,
                asset_id=asset_id,
                run_id=run_id,
                stage_id=stage_id,
                stage_name=name,
            )
        except SpendCapExceeded as exc:
            # Paged, then re-raised unchanged. A tripped circuit breaker looks
            # from the outside exactly like a system that quietly stopped
            # working, and the two need opposite responses -- so the operator
            # has to be told which one it is. The exception still propagates
            # (the run is NOT dead-lettered; see the comment above) -- this adds
            # a page, it does not change the control flow.
            page_operator(
                notifier,
                conn,
                "Spend cap refused a stage launch",
                str(exc),
                run_id=run_id,
                stage=name,
                stage_id=stage_id,
                category="spend.refused",
                reason=getattr(exc, "reason", "unknown"),
            )
            raise

        if not claim_stage(conn, stage_id):
            raise StageClaimFailed(
                f"stage {stage_id} ({name!r}) of run {run_id} is not claimable "
                f"(status {status!r}). If a process was killed while holding it, "
                f"the reaper marks it 'interrupted' once its heartbeat goes "
                f"stale, and it becomes claimable then."
            )

        heartbeat(conn, run_id, stage_id)

        body = STAGE_REGISTRY.get(name)
        if body is None:
            error = f"no stage body registered for {name!r}"
            fail_stage(conn, stage_id, {"error": error, "stage": name})
            page_operator(
                notifier,
                conn,
                f"Pipeline stage failed: {name}",
                error,
                run_id=run_id,
                stage=name,
                stage_id=stage_id,
                category="LookupError",
            )
            break

        try:
            with _Heartbeater(run_id, stage_id):
                output = body(run_id=run_id, stage_id=stage_id, conn=conn)
        except Exception as exc:
            # The error CATEGORY, separately from the message. An operator woken
            # at 3am triages by class first -- a TimeoutError and a
            # ValidationError need different responses and the same message
            # prefix would hide that.
            category = type(exc).__name__
            fail_stage(
                conn,
                stage_id,
                {
                    "error": f"{category}: {exc}",
                    "stage": name,
                    "stage_id": stage_id,
                    "run_id": run_id,
                },
            )
            page_operator(
                notifier,
                conn,
                f"Pipeline stage failed: {name}",
                f"{category}: {exc}",
                run_id=run_id,
                stage=name,
                stage_id=stage_id,
                category=category,
            )
            break

        complete_stage(conn, stage_id, output if isinstance(output, dict) else {})
        heartbeat(conn, run_id)

    return sync_run_status(conn, run_id)


def run_pipeline(run_id: int, notifier: Any | None = None) -> str:
    """Connection-owning wrapper around resume_run."""
    with get_conn() as conn:
        return resume_run(conn, run_id, notifier=notifier)
