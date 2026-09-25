"""
Stale-run recovery.

A process killed with TerminateProcess gets no chance to write its own status.
It leaves a `pipeline_stages` row committed as 'running' that nothing is running,
and that row is not claimable -- `claim_stage`'s CAS predicate deliberately
matches only 'pending' and 'interrupted', because from the database's point of
view a 'running' row is indistinguishable from one a healthy process owns.

The reaper is what breaks that tie, and heartbeat staleness is the only evidence
it can use: a live stage refreshes `heartbeat_at`, a dead one cannot. Without
this module a crashed run stays wedged forever -- resume would find a stage it
is not allowed to claim and stop.

This is why the heartbeat is not optional decoration on the state machine. It is
the sole signal distinguishing "slow" from "dead", and a stage that does long
work without heartbeating will be reaped and re-entered while still executing.
"""

from __future__ import annotations

import logging
from typing import Any

import psycopg

from db.client import log_event
from orchestrator.state_machine import sync_run_status

logger = logging.getLogger(__name__)

# Production staleness threshold. Comfortably above the state machine's 30s
# heartbeat interval, so a brief network blip or a slow transaction does not
# get a healthy stage reaped; low enough that a real crash is recovered within
# minutes rather than hours.
DEFAULT_STALE_AFTER_MINUTES = 5


def reap_stale_runs(
    conn: psycopg.Connection, stale_after_minutes: int = DEFAULT_STALE_AFTER_MINUTES
) -> list[dict[str, Any]]:
    """
    Flip stale-heartbeat 'running' stages to 'interrupted' so they can be
    reclaimed, then bring their owning runs' statuses back into agreement.

    Returns one dict per reaped stage.

    `stale_after_minutes=0` makes the predicate `heartbeat_at < now()`, which
    every running row satisfies. That is a TEST-ONLY setting: it is how the
    crash-resume test recovers a stage killed seconds ago, deterministically,
    without sleeping out a real threshold. In production it would also flip
    legitimately-running concurrent stages, so scheduled callers keep the
    default.
    """
    with conn.transaction():
        # One statement, RETURNING the rows it changed -- no select-then-update
        # window in which another process could claim a row this one is about
        # to flip.
        reaped = conn.execute(
            """
            UPDATE pipeline_stages
               SET status = 'interrupted'
             WHERE status = 'running'
               AND heartbeat_at < now() - make_interval(mins => %s)
            RETURNING id, run_id, stage_name, heartbeat_at
            """,
            (stale_after_minutes,),
        ).fetchall()

        rows = [
            {
                "id": r[0],
                "run_id": r[1],
                "stage_name": r[2],
                "heartbeat_at": r[3],
            }
            for r in reaped
        ]

        for row in rows:
            # One event per reaped row, not one per sweep: "which stage died,
            # and how stale was it when we noticed" is the question worth being
            # able to answer at 3am.
            log_event(
                conn,
                "reaper.marked_interrupted",
                stage_id=row["id"],
                run_id=row["run_id"],
                stage_name=row["stage_name"],
                heartbeat_at=row["heartbeat_at"],
                stale_after_minutes=stale_after_minutes,
            )
            logger.warning(
                "reaped stale stage %s (%s) of run %s",
                row["id"],
                row["stage_name"],
                row["run_id"],
            )

        # Bring each affected run's status back into agreement with its stages.
        # Without this the run row still claims 'running' while nothing runs,
        # and the create-or-resume path cannot tell it apart from live work.
        # `sync_run_status` derives 'interrupted' once every stage is
        # terminal-or-interrupted, which is what makes the run recognisable as
        # active-and-resumable on the next launch.
        for run_id in sorted({row["run_id"] for row in rows}):
            sync_run_status(conn, run_id)

        rows.extend(_reap_orphan_runs(conn, stale_after_minutes))

    return rows


def _reap_orphan_runs(
    conn: psycopg.Connection, stale_after_minutes: int
) -> list[dict[str, Any]]:
    """
    Runs that are 'running' with NOTHING running in them. Returns reaped rows.

    THE GAP THIS CLOSES, found in production on 2026-09-25. The sweep above
    keys entirely on STAGES already in 'running' state. A run whose process died
    BEFORE it ever claimed a stage leaves its stage at 'pending' with a NULL
    heartbeat, which matches that predicate zero times -- so the run stayed
    'running' forever, and `create_run` refused every subsequent run for that
    asset with `ActiveRunExists`. Word Match generation was wedged that way for
    26 minutes and nothing in the system could clear it; it took an operator
    running SQL by hand.

    The schema anticipated this and the code never used it. `pipeline_runs
    .heartbeat_at` carries the comment "The reaper's input. A run whose
    heartbeat stops advancing is a run whose process died" -- and until now the
    reaper read only the stage column. `state_machine.heartbeat` has always
    refreshed both.

    THE `NOT EXISTS` IS THE SAFETY, not the timestamp. A run whose stage is
    genuinely running is excluded outright, however stale the RUN row looks, so
    a long stage that heartbeats its own row cannot be reaped out from under
    itself. What is left is a run with a stale heartbeat and nothing in flight,
    which is abandoned by definition.

    PENDING STAGES BECOME 'interrupted' RATHER THAN 'failed', so the run is
    RESUMABLE: `claim_stage`'s CAS matches 'pending' and 'interrupted', and
    `sync_run_status` will only derive a terminal run status once no stage is
    left to do. A crash before the first claim should cost a resume, not a run.
    """
    orphans = conn.execute(
        """
        SELECT pr.id, pr.pipeline_type, pr.heartbeat_at
          FROM pipeline_runs pr
         WHERE pr.status = 'running'
           AND pr.heartbeat_at < now() - make_interval(mins => %s)
           AND NOT EXISTS (
                 SELECT 1 FROM pipeline_stages ps
                  WHERE ps.run_id = pr.id AND ps.status = 'running'
               )
        """,
        (stale_after_minutes,),
    ).fetchall()

    reaped: list[dict[str, Any]] = []
    for run_id, pipeline_type, heartbeat_at in orphans:
        stages = conn.execute(
            """
            UPDATE pipeline_stages SET status = 'interrupted'
             WHERE run_id = %s AND status = 'pending'
            RETURNING id, stage_name
            """,
            (run_id,),
        ).fetchall()
        log_event(
            conn,
            "reaper.orphan_run_reaped",
            run_id=run_id,
            pipeline_type=pipeline_type,
            heartbeat_at=heartbeat_at,
            stages_interrupted=[int(r[0]) for r in stages],
            stale_after_minutes=stale_after_minutes,
        )
        logger.warning(
            "reaped orphan run %s (%s): no stage was ever running",
            run_id,
            pipeline_type,
        )
        sync_run_status(conn, run_id)
        reaped.extend(
            {
                "id": int(r[0]),
                "run_id": run_id,
                "stage_name": r[1],
                "heartbeat_at": heartbeat_at,
                "orphan_run": True,
            }
            for r in stages
        )
        if not stages:
            # A run with no pending stage either: every stage is already
            # terminal and only the RUN row was left claiming 'running'.
            # `sync_run_status` above has now corrected it, and there is no
            # stage to report -- but the run was still reaped, so say so.
            reaped.append(
                {
                    "id": None,
                    "run_id": run_id,
                    "stage_name": None,
                    "heartbeat_at": heartbeat_at,
                    "orphan_run": True,
                }
            )
    return reaped


def reap_job() -> list[dict[str, Any]]:
    """Scheduler entrypoint. Owns its connection; never raises into APScheduler."""
    from db.client import get_conn

    try:
        with get_conn() as conn:
            return reap_stale_runs(conn)
    except Exception:
        # A reaper that dies takes crash recovery down with it, silently. Log
        # and let the next interval try again.
        logger.exception("reaper sweep failed")
        return []
