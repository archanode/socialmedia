"""
Stage 7: the learning loop, as four resumable sub-stages on the production
state machine.

    scoring -> posteriors -> stepcheck -> promotion

Registered DARK. `learning_trigger_enabled` is false in config/invariants.yaml,
so nothing schedules this pipeline; a run exists only when something creates one
deliberately. That is the honest state: production holds zero rows in
`metrics_timeseries`, `post_scores`, `posteriors` and `playbook` (verified
2026-09-06), and six of the numbers this loop is governed by are null. A
recurring trigger would run a pipeline that correctly refuses, on a cadence,
forever.

ALL FOUR STAGE NAMES ARE REGISTERED NOW, on purpose
-----------------------------------------------------
`create_run` writes one `pipeline_stages` row per name from
`PIPELINES[pipeline_type]` at creation time. A stage name added later leaves
every in-flight run with a stage list that no longer matches its pipeline --
`strategy_stage.py`'s docstring records 05-04 widening all four BODIES without
re-registering anything and without stranding a run, which is the shape to copy.
So `stepcheck` and `promotion` exist here today with thin-but-real bodies, and
06-04/06-05 widen the bodies rather than the registry.

STAGE ORDER IS FIXED HERE AND IS LOAD-BEARING
-----------------------------------------------
`scoring -> posteriors -> stepcheck -> promotion`. A freeze detected by
stepcheck must be visible to the SAME run's promotion stage: REQ-024's whole
purpose is that a platform step-change stops strategy from being updated on the
back of it, and a promotion that ran first would have already updated it. The
order is asserted at the STATE-MACHINE SEAM, by reading `pipeline_stages` rows
back, rather than by unit-testing the bodies -- a module tested in isolation
looks identical to a wired one in a green suite.

WHY THE BODIES ARE THIN AND WHAT THAT DOES NOT MEAN
-----------------------------------------------------
Nothing in this file computes anything. Every body calls into a module that owns
its own refusals and its own tests -- the same division `research_stage.py`
established. What this file adds is SEQUENCE, DURABILITY and HONESTY ABOUT WHAT
DID NOT RUN.

`stepcheck` and `promotion` record what they did NOT do, in `output_json`, in
words, naming the plan that owns the missing half. A stage that completed
silently would be indistinguishable from one that had nothing to do -- and after
06-04 lands, indistinguishable from one whose body was never wired in.

CONSTRUCTED DATA
------------------
Every proof of this pipeline runs on rows a test built. No publication this
system has ever made has been scored, and the two that were published were
deleted from the platforms before any metric was collected.
"""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any

from db.client import log_event
from learning.playbook import (
    EVIDENCE_SOURCE_OWN,
    write_playbook_entry,
)
from learning.posteriors import (
    PRIOR_SOURCE_UNINFORMATIVE,
    credible_interval,
    update_posterior,
)
from learning.scoring import SUCCESS_PERCENTILE, score_newly_matured
from orchestrator.state_machine import PIPELINES, STAGE_REGISTRY

#: The six categorical columns of `content_attributes`, which is what a belief
#: in this system is ABOUT. Imported rather than restated: `strategy.correlation`
#: already owns this list, the calendar designs against it, and a second copy is
#: how a seventh attribute becomes invisible to the learning loop.
from strategy.correlation import CATEGORICAL_COLUMNS

logger = logging.getLogger(__name__)

__all__ = [
    "PIPELINE_TYPE",
    "STAGE_NAMES",
    "STAGE_POSTERIORS",
    "STAGE_PROMOTION",
    "STAGE_SCORING",
    "STAGE_STEPCHECK",
    "run_posteriors",
    "run_promotion",
    "run_scoring",
    "run_stepcheck",
]

#: The `pipeline_runs.pipeline_type` these stages belong to.
PIPELINE_TYPE = "learning"

#: The stage names, PREFIXED.
#:
#: `STAGE_REGISTRY` is one flat namespace shared by every pipeline in the
#: system, and `scoring` / `promotion` are exactly the bare words a later
#: pipeline would reach for. A collision would not raise -- the later module's
#: registration would silently overwrite this one at import time, and a learning
#: run would start executing somebody else's body with no error anywhere.
STAGE_SCORING = "learning_scoring"
STAGE_POSTERIORS = "learning_posteriors"
STAGE_STEPCHECK = "learning_stepcheck"
STAGE_PROMOTION = "learning_promotion"

#: In order. `create_run` writes one `pipeline_stages` row per name and
#: `resume_run` walks them by id, so this list IS the pipeline. See the module
#: docstring for why stepcheck precedes promotion.
STAGE_NAMES = [STAGE_SCORING, STAGE_POSTERIORS, STAGE_STEPCHECK, STAGE_PROMOTION]

#: The credible level used when a posterior is written into the playbook.
#:
#: Supplied EXPLICITLY at the one call site below rather than defaulted inside
#: `credible_interval`, and deliberately NOT read from
#: `evidence_thresholds.<kpi>.credible_level` yet: that key is empty, its getter
#: refuses, and 06-02 owns wiring the precision target into the sufficiency
#: rule. Using it here would make the tracer refuse for a reason that has
#: nothing to do with what it is proving. 0.9 is a REPORTING choice for an
#: interval nothing acts on today -- no promotion path reads it, because there
#: is no promotion path.
TRACER_CREDIBLE_LEVEL = 0.9


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _stage_output(conn: Any, run_id: int, stage_name: str) -> dict[str, Any]:
    """
    Read an earlier stage's recorded output from `pipeline_stages`.

    From the ROW, never from an in-process variable handed between bodies.
    REQ-014: nothing survives the process boundary, so a resumed run must be
    able to reconstruct what the previous stage produced from the database
    alone. A body that took its input from a module-level cache would work
    perfectly until the first crash between two stages.
    """
    row = conn.execute(
        "SELECT output_json FROM pipeline_stages "
        " WHERE run_id = %s AND stage_name = %s "
        " ORDER BY id LIMIT 1",
        (run_id, stage_name),
    ).fetchone()
    if row is None or row[0] is None:
        return {}
    return dict(row[0])


def run_scoring(run_id: int, stage_id: int, conn: Any) -> dict[str, Any]:
    """
    REQ-004's gate applied to every unscored publication. Writes `post_scores`.

    Deferrals are COUNTED AND NAMED in the output. A publication deferred every
    cycle toward the retention edge is silent loss otherwise -- REQ-016 makes a
    reading not taken before that edge permanent -- and "the scoring stage
    completed" reads identically whether it scored everything or nothing.
    """
    outcome = score_newly_matured(conn, now=_now())
    output = outcome.as_output()
    output["constructed_data"] = (
        "production holds zero metrics_timeseries and zero post_scores rows "
        "(verified 2026-09-06); any figure above came from rows a caller built"
    )
    logger.info(
        "learning scoring: %d scored, %d deferred, %d excluded",
        len(outcome.scored),
        len(outcome.deferred),
        len(outcome.excluded),
    )
    return output


def run_posteriors(run_id: int, stage_id: int, conn: Any) -> dict[str, Any]:
    """
    Fold this run's newly scored posts into a Beta posterior per attribute value.

    Success is `percentile_rank >= learning.scoring.SUCCESS_PERCENTILE` -- above
    the channel's own trailing median. Recorded in the output rather than left
    implicit, because it is a definitional choice flagged for operator review
    and not a measured threshold.

    Scope is `global` for every row this body writes, and that is a SCHEMA
    LIMIT rather than a modelling opinion: `posteriors` has `scope` but no
    channel or platform key (migration 002), so a channel-scoped belief has
    nowhere to record WHICH channel it is about. 06-03's hierarchical pooling is
    where that gains a key; writing `scope='channel'` today would produce rows
    that claim a specificity the table cannot express.
    """
    scoring_output = _stage_output(conn, run_id, STAGE_SCORING)
    publication_ids = [int(pid) for pid in scoring_output.get("scored_publication_ids", [])]

    updated: list[dict[str, Any]] = []
    written_entries = 0

    #: (attribute, value) -> [successes, failures], accumulated across this
    #: run's posts so one UPDATE lands per belief rather than one per post.
    tally: dict[tuple[str, str], list[int]] = {}

    for publication_id in publication_ids:
        row = conn.execute(
            "SELECT a.hook_type, a.format, a.topic_cluster, a.cta_type, "
            "       a.length_bucket, a.time_block, s.percentile_rank "
            "  FROM publications p "
            "  JOIN content_attributes a ON a.content_item_id = p.content_item_id "
            "  JOIN post_scores s ON s.publication_id = p.id "
            " WHERE p.id = %s",
            (publication_id,),
        ).fetchone()
        if row is None:
            # No attributes row. REQ-021's guard refuses to PUBLISH without one,
            # so this is only reachable for rows written before that guard
            # existed. Skipped and counted, never guessed at: an attribute
            # inferred here would be a belief about a choice nobody made.
            log_event(
                conn,
                "learning.attributes_missing",
                publication_id=publication_id,
                run_id=run_id,
                detail="scored publication has no content_attributes row",
            )
            continue

        success = float(row[6]) >= SUCCESS_PERCENTILE
        for column, value in zip(CATEGORICAL_COLUMNS, row[:6]):
            key = (column, str(value))
            counts = tally.setdefault(key, [0, 0])
            counts[0 if success else 1] += 1

    for (attribute, value), (successes, failures) in sorted(tally.items()):
        record = update_posterior(
            conn,
            scope="global",
            attribute=attribute,
            value=value,
            successes=successes,
            failures=failures,
        )
        low, high = credible_interval(
            record.alpha, record.beta, level=TRACER_CREDIBLE_LEVEL
        )
        write_playbook_entry(
            conn,
            scope="global",
            hypothesis=f"{attribute}={value} outperforms its channel's median",
            posterior_prob=record.mean,
            ci_low=low,
            ci_high=high,
            n_obs=record.n_obs,
            evidence_source=EVIDENCE_SOURCE_OWN,
            # ALWAYS `hypothesis`. Promotion to `validated` is REQ-023's
            # held-out validation and belongs to 06-04; a belief this stage
            # marked validated would be a self-graded promotion.
            status="hypothesis",
        )
        written_entries += 1
        updated.append(
            {
                "attribute": attribute,
                "value": value,
                "successes": successes,
                "failures": failures,
                "n_obs": record.n_obs,
                "prior_source": record.prior_source,
            }
        )

    return {
        "publications_folded": len(publication_ids),
        "posteriors_updated": len(updated),
        "playbook_entries_written": written_entries,
        "updates": updated,
        "success_definition": (
            "percentile_rank >= 0.5 (above the channel's own trailing median) "
            "-- Claude's discretion pending operator review, not a measured "
            "threshold"
        ),
        "prior_source": PRIOR_SOURCE_UNINFORMATIVE,
        "constructed_data": (
            "every posterior above was folded from constructed post_scores rows"
        ),
    }


def run_stepcheck(run_id: int, stage_id: int, conn: Any) -> dict[str, Any]:
    """
    REQ-024's step-change check. THIN: it reports that it did not check.

    A count of open freezes is a real read of real state, and it is the whole
    body today. `step_change_sensitivity` and `step_change_freeze_cycles` are
    both null, so a detector written now would refuse on its first call anyway
    -- and this stage exists at all so that 06-05 widens a body rather than a
    registry.
    """
    open_freezes = conn.execute(
        "SELECT count(*) FROM strategy_freezes WHERE released_at IS NULL"
    ).fetchone()[0]
    return {
        "checked": 0,
        "open_freezes": int(open_freezes),
        "not_yet_in_force": (
            "step-change detection arrives in 06-05. step_change_sensitivity "
            "and step_change_freeze_cycles are both null in "
            "config/invariants.yaml, so no drop can be classified and no freeze "
            "can be sized."
        ),
    }


def run_promotion(run_id: int, stage_id: int, conn: Any) -> dict[str, Any]:
    """
    REQ-023's promotion. THIN: it reports that it promoted nothing.

    Counts only. `SELECT count(*) FROM playbook` is deliberately outside the
    single-ACCESSOR rule that `tests/test_playbook_writer.py` enforces on
    statistical columns -- a cardinality cannot misread a belief -- and reading
    `posterior_prob` here to decide anything would be exactly the second
    unguarded read path that rule exists to prevent. When promotion becomes
    real, it goes through `learning.playbook.read_playbook_entries`.
    """
    entries = conn.execute("SELECT count(*) FROM playbook").fetchone()[0]
    validated = conn.execute(
        "SELECT count(*) FROM playbook WHERE status = 'validated'"
    ).fetchone()[0]
    return {
        "promoted": 0,
        "playbook_entries": int(entries),
        "validated_entries": int(validated),
        "not_yet_in_force": (
            "promotion and demotion arrive in 06-04. playbook_rule_threshold is "
            "null in config/invariants.yaml, so no entry can be a rule in "
            "force, and REQ-023's held-out validation does not exist yet."
        ),
    }


PIPELINES[PIPELINE_TYPE] = list(STAGE_NAMES)
STAGE_REGISTRY[STAGE_SCORING] = run_scoring
STAGE_REGISTRY[STAGE_POSTERIORS] = run_posteriors
STAGE_REGISTRY[STAGE_STEPCHECK] = run_stepcheck
STAGE_REGISTRY[STAGE_PROMOTION] = run_promotion
