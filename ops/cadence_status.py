"""
Which cadences are switched ON, and which have actually RUN.

WHY THIS EXISTS. Every `*_trigger_enabled` flag is read ONCE, at service
startup, when `orchestrator/scheduler.py` decides whether to register the job.
So a flag is true in three quite different senses and an operator has had no
way to tell them apart:

  * true in `config/invariants.yaml`           -- you edited the file
  * true in the RUNNING service                -- you also restarted it
  * actually firing                            -- the cron slot has come round

`ops/validate_invariants.py` answers none of these: it checks the governance
GETTERS -- spend caps, thresholds, floors -- and the trigger flags are not in
that set, so it prints an identical clean report whether a cadence is on or
off. The gap was found on 2026-09-16 when an operator ran it immediately after
editing `learning_trigger_enabled` and reasonably read the green output as
confirmation.

The scheduler logs nothing on registration either, so there is no event to
query. What there IS, for every pipeline, is `pipeline_runs`: a row appears the
first time the job fires. That is the only evidence that survives a restart and
it is what this reads.

READ-ONLY. It changes nothing and is safe to run at any time.
"""

from __future__ import annotations

import datetime as dt

from config import settings
from db.client import get_conn
from orchestrator.scheduler import GENERATION_INTERVAL_MINUTES
from orchestrator.stages.learning_stage import (
    LEARNING_DAY_OF_WEEK,
    LEARNING_HOUR,
    LEARNING_MINUTE,
)
from orchestrator.stages.research_stage import (
    RESEARCH_DAY_OF_WEEK,
    RESEARCH_HOUR,
    RESEARCH_MINUTE,
)
from orchestrator.stages.strategy_stage import (
    STRATEGY_DAY_OF_MONTH,
    STRATEGY_HOUR,
    STRATEGY_MINUTE,
)

#: (flag getter name, pipeline_type, cadence text DERIVED from the scheduler's
#: own constants).
#:
#: THIS USED TO BE FOUR HAND-WRITTEN STRINGS AND ONE OF THEM WAS WRONG. The
#: original comment here said that asserting a schedule would be "a second copy
#: of the numbers that live beside each stage" and that two copies "disagree
#: eventually and the wrong one is always the one nobody reads" -- then wrote
#: the second copy in prose anyway. Learning was labelled `daily`. It is
#: WEEKLY since 2026-09-18 (`LEARNING_DAY_OF_WEEK = "sun"` at 05:15 UTC); it
#: was monthly on the 8th. Sunday is the widest gap the week has between the
#: two governance writers -- three days before the Thursday calendar tick
#: reads a strategy and four days after it last did.
#:
#: The consequence was not cosmetic. An operator enabling `learning_trigger_
#: enabled` and reading `daily` expects `post_scores` to start climbing
#: tonight; the true answer on 2026-09-17 was "not before 2026-10-08". Found
#: 2026-09-17 by reading `learning_stage.py` next to this table.
#:
#: So the strings are now IMPORTED and formatted, never retyped. One copy.
CADENCES = (
    (
        "generation_trigger_enabled",
        "generation",
        f"every {GENERATION_INTERVAL_MINUTES} min",
    ),
    (
        "research_trigger_enabled",
        "research",
        f"weekly, {RESEARCH_DAY_OF_WEEK} {RESEARCH_HOUR:02d}:{RESEARCH_MINUTE:02d} UTC",
    ),
    (
        "strategy_trigger_enabled",
        "strategy",
        f"monthly, day {STRATEGY_DAY_OF_MONTH} "
        f"{STRATEGY_HOUR:02d}:{STRATEGY_MINUTE:02d} UTC (+ weekly calendar)",
    ),
    (
        "learning_trigger_enabled",
        "learning",
        f"weekly, {LEARNING_DAY_OF_WEEK} "
        f"{LEARNING_HOUR:02d}:{LEARNING_MINUTE:02d} UTC",
    ),
)


def main() -> int:
    now = dt.datetime.now(dt.timezone.utc)
    print(f"CADENCE STATUS  ({now:%Y-%m-%d %H:%M} UTC)")
    print("=" * 74)
    print(f"{'pipeline':<12} {'flag':<8} {'runs':>6}  {'last run':<22} status")
    print("-" * 74)

    with get_conn() as conn:
        for getter_name, pipeline_type, cadence in CADENCES:
            getter = getattr(settings, getter_name, None)
            try:
                # refresh=True so this reads the FILE, not a value cached in
                # this process -- the whole question is what is on disk now.
                enabled = getter(refresh=True) if getter else None
            except TypeError:
                enabled = getter()
            except Exception as exc:  # a malformed file must not hide the rest
                enabled = f"ERR {type(exc).__name__}"

            row = conn.execute(
                "SELECT count(*), max(started_at) FROM pipeline_runs "
                " WHERE pipeline_type = %s",
                (pipeline_type,),
            ).fetchone()
            runs, last = row[0], row[1]

            latest_status = None
            if last is not None:
                latest_status = conn.execute(
                    "SELECT status FROM pipeline_runs "
                    " WHERE pipeline_type = %s ORDER BY id DESC LIMIT 1",
                    (pipeline_type,),
                ).fetchone()[0]

            flag = "ON" if enabled is True else ("off" if enabled is False else str(enabled))
            when = "never" if last is None else f"{last:%Y-%m-%d %H:%M} UTC"
            print(
                f"{pipeline_type:<12} {flag:<8} {runs:>6}  {when:<22} "
                f"{latest_status or '-'}"
            )
            print(f"{'':<12} {cadence}")

        print("-" * 74)
        scores = conn.execute("SELECT count(*) FROM post_scores").fetchone()[0]
        playbook = conn.execute("SELECT count(*) FROM playbook").fetchone()[0]
        print(f"post_scores: {scores}    playbook entries: {playbook}")

        # THE RESTART IS EVIDENCE, NOT AN INFERENCE. The closing note here
        # used to read "`runs: 0` means ... the RUNNING service has not been
        # restarted since" as a flat statement. For a MONTHLY cadence that
        # sentence is wrong 30 days out of 30 -- `runs: 0` on the 17th means
        # the slot has not come round, and says nothing about restarts. The
        # orchestrator emits `orchestrator.started` on boot, so the question
        # has an actual answer and this reads it rather than guessing.
        started = conn.execute(
            "SELECT max(ts) FROM events WHERE category = 'orchestrator.started'"
        ).fetchone()[0]

    print()
    if started is None:
        print("service last started: NO `orchestrator.started` EVENT ON RECORD.")
    else:
        print(f"service last started: {started:%Y-%m-%d %H:%M} UTC")
    print()
    print("Read the two columns together. A flag is ON in the FILE; the service")
    print("reads every flag once, at startup, so a flag edited after the start")
    print("time above is not yet live. `runs: 0` on top of a live flag means")
    print("only that the cadence's slot has not come round -- for a weekly")
    print("or monthly pipeline that is the normal reading most of the time.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
