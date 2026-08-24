"""
Tracer pipeline stages: `collect` then `report`.

These two bodies are the ONLY throwaway part of the tracer slice. The state
machine, the schema, the reaper and the entrypoint that surround them are the
real Phase 1 implementations -- the trivial bodies exist so that the path from
"scheduler fires" to "committed row in pipeline_stages" can be proven end to end
before any real work is hung off it.

Replacing these with research/strategy/generation/publish bodies is a matter of
registering different functions; nothing about the machinery changes.
"""

from __future__ import annotations

import os
import pathlib
import time
from typing import Any

import psycopg

from db.client import log_event
from orchestrator.state_machine import STAGE_REGISTRY

# --- The test-only pause seam ------------------------------------------------
# A crash-resume test that races a fixed sleep against a child process proves
# nothing on the runs where the race goes the other way. This seam makes the
# kill point deterministic: the child announces that it has reached a precise
# point by creating a marker file, then blocks forever, and the test kills it
# from outside once the marker appears.
#
# It has to work this way round because a test process cannot raise an exception
# into a different OS process -- the child must pause itself.
#
# Production overhead is one dict lookup against an unset environment variable.
PAUSE_AT_STAGE_ENV = "PIPELINE_TEST_PAUSE_AT_STAGE"
PAUSE_MARKER_ENV = "PIPELINE_TEST_PAUSE_MARKER"

# Long enough that it never elapses in a test; the test always kills first.
PAUSE_SECONDS = 3600


def _maybe_pause(stage_name: str) -> None:
    """
    Block forever if this stage is the configured test kill point.

    Placement inside a stage body matters and is not arbitrary: this seam sits
    in a pure DB/Python section, never mid-Agent-SDK-call. The Agent SDK spawns
    the bundled Claude Code CLI as a child process, and Windows does not kill
    descendants when a parent is TerminateProcess'd unless it was launched in a
    Job Object -- so killing during an agent call would strand an orphaned CLI
    process on every test run. Protecting within-stage side effects is the
    outbox primitive's job (plan 01-04), not this seam's.
    """
    if os.environ.get(PAUSE_AT_STAGE_ENV) != stage_name:
        return

    marker = os.environ.get(PAUSE_MARKER_ENV)
    if marker:
        path = pathlib.Path(marker)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("paused", encoding="utf-8")

    time.sleep(PAUSE_SECONDS)


def collect(run_id: int, stage_id: int, conn: psycopg.Connection) -> dict[str, Any]:
    """First tracer stage. Records that it ran, so a resume can prove it did not
    run twice -- the event count is the evidence."""
    _maybe_pause("collect")
    log_event(conn, "tracer.collected", run_id=run_id, stage_id=stage_id)
    return {"collected": True, "run_id": run_id}


def report(run_id: int, stage_id: int, conn: psycopg.Connection) -> dict[str, Any]:
    """Second tracer stage. The crash test's kill point."""
    _maybe_pause("report")
    log_event(conn, "tracer.reported", run_id=run_id, stage_id=stage_id)
    return {"reported": True, "run_id": run_id}


STAGE_REGISTRY["collect"] = collect
STAGE_REGISTRY["report"] = report
