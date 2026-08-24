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

    return rows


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
