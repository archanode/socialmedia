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

WHAT THE BODIES DO AND WHAT THEY DELIBERATELY DO NOT
-----------------------------------------------------
Nothing in this file computes anything. Every body calls into a module that owns
its own refusals and its own tests -- the same division `research_stage.py`
established. What this file adds is SEQUENCE, DURABILITY and HONESTY ABOUT WHAT
DID NOT RUN.

    scoring     -> learning.scoring.score_newly_matured
    posteriors  -> learning.scoring.fold_scored_publications, then the playbook
    stepcheck   -> learning.step_change.detect_step_changes / record_freeze
    promotion   -> strategy.promotion.promote_challenger

The promotion body is the ONLY production caller of `promote_challenger`. 06-04
built that door and shipped it with no caller on purpose, and the caller lands
here in the same phase for 05-VERIFICATION's reason: a mechanism with zero
production call sites is a mechanism that exists in the tests only, and a green
suite cannot tell the two apart.

FIVE MECHANISMS FAILED THAT STANDARD, AND FOUR STILL DO
---------------------------------------------------------
06-REVIEW WR-01/WR-02 found five REQ-bearing symbols with zero production call
sites. They are NOT equally close to being wired, and treating them as one list
is how the easy one stays undone and the dangerous one gets done by mistake.

  WIRED, in `_rollback_health` below:
    `strategy.promotion.rollback_rate` (REQ-023's health metric). A pure read
    over `events` that NOTHING BRANCHES ON, computed after every decision in
    `run_promotion` is already made, written to `output_json` and nowhere else.
    Wiring it cannot change an outcome, which is precisely why it needed no
    design work. Its window is read from the previous run rather than chosen,
    so no constant was invented to wire it.

  NOT WIRED, and each for its own reason:

    `strategy.promotion.demote_strategy` (REQ-023's symmetry). This is the one
    that must NOT be wired yet, and the reason is arithmetic rather than
    caution. `_cleared_verdict(adopting=False)` demotes when the posterior is
    NOT supported. CR-02 leaves the holdout's posterior sitting near 0.5
    against a ~0.80 bar wherever it is measurable at all, so a demotion pass
    added today would withdraw essentially every active strategy the moment
    sufficiency cleared. The asymmetry the requirement forbids is real and the
    fix for it is CR-02(a)/(b) -- an attribute-scoped holdout -- not a second
    call site. WHAT IT NEEDS: CR-02(a) closed first, then a pass over
    `status='active'` rows using this body's own `_temporal_split` seam.

    `learning.agent_kpis.write_agent_scorecards_for_period` (REQ-007, "Growth
    scores every post AND EVERY AGENT"). The closest of the four to a wiring,
    and still not one: it needs a PERIOD, and which period a monthly scorecard
    covers is a decision nobody has made. It also wants its own stage name, and
    `PIPELINES[...]` is written into `pipeline_stages` at `create_run`, so a
    name added later leaves every in-flight run with a stage list that no longer
    matches its pipeline. WHAT IT NEEDS: a period definition, plus a
    `learning_scorecards` registration landed the way 05-04 landed its widening.

    `learning.posteriors.shrunk_rate` (REQ-022, hierarchical pooling). No
    longer blocked on the schema: 037 gave `posteriors` a brand key and
    `run_posteriors` now pools each brand toward the portfolio through
    `read_pooled_posterior`, which is the same arithmetic. `shrunk_rate` itself
    still has no production caller; the pooled reader replaced the need.

    `learning.scoring.retier_channel` (REQ-020, "accounts are re-tiered as they
    grow"). Blocked on DATA, not on design: no follower count exists anywhere in
    this system -- not in the schema, not in any connector, not in any metrics
    field -- so no caller can supply the argument, `channels.follower_tier` is
    never written, and `tier_benchmark_channels` always takes its "no
    follower_tier" degradation. REQUIREMENTS.md marks REQ-020 COMPLETE and its
    third verification clause is unreachable in production; the row now says so.
    WHAT IT NEEDS: a follower-count source, then `account_tier_boundaries`.

NO MODEL CALL EXISTS ANYWHERE IN THIS PIPELINE
------------------------------------------------
Not in these bodies, not in the four modules they call. CLAUDE.md's cost rule
puts stages 6-7 in the deterministic-workflow class rather than the agent-
deliberation class, and every question this pipeline asks -- did the window
close, is this above the channel's median, how wide is the interval, did the
median break, is the posterior over the bar -- is arithmetic with one answer.
`tests/test_learning_cycle.py` asserts the absence by scanning the import graph
rather than by anybody remembering.

EVERY GOVERNANCE NUMBER IS RESOLVED IN ONE PLACE AND ALL OF THEM REFUSE
------------------------------------------------------------------------
`resolve_step_change_sensitivity`, `resolve_freeze_cycles`,
`resolve_evidence_precision` and `resolve_support_threshold` are the four seams,
each the single point at which this file reads a number an operator owns. All
four raise today. The bodies catch each refusal BY TYPE, record it BY NAME in
`output_json`, and COMPLETE -- an unset invariant is the not-in-force state, not
a stage failure, and dead-lettering it every month would page an operator about
a decision they already made by leaving the key null.

CONSTRUCTED DATA
------------------
Every proof of this pipeline runs on rows a test built. No publication this
system has ever made has been scored, and the two that were published were
deleted from the platforms before any metric was collected.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import math
from typing import Any

from config import settings
from config.settings import InvariantNotSet
from db.client import log_event
from learning.evidence import EvidencePrecisionNotSet, evidence_verdict, own_evidence
from learning.genres import genres_by_asset_id
from learning.playbook import (
    EVIDENCE_SOURCE_OWN,
    EVIDENCE_SOURCE_OWN_POOLED,
    PlaybookJudgementRefused,
    judge_playbook_entry,
    read_playbook_entries,
    write_playbook_entry,
)
from learning.posteriors import (
    PRIOR_SOURCE_UNINFORMATIVE,
    asset_belief_keys,
    credible_interval,
    read_pooled_posterior,
)
from learning.scoring import (
    CENTRAL_METRIC_BY_PLATFORM,
    WINSORIZE_FRACTION,
    AssetBackfillPending,
    HoldoutNotAMinority,
    HoldoutUnaccounted,
    fold_scored_publications,
    holdout_evidence,
    score_newly_matured,
)
from learning.step_change import (
    MINIMUM_SPAN_DAYS,
    StepChangeUnmeasurable,
    active_freeze,
    detect_step_changes,
    record_freeze,
)
from orchestrator.state_machine import PIPELINES, STAGE_REGISTRY
from strategy.allocator import (
    DESIGN_EPOCH,
    design_cycle_window,
    design_week_index,
)
from strategy.correlation import (
    CATEGORICAL_COLUMNS,
    AttributeValueMissing,
    CorrelationCeilingNotConfigured,
    UnknownAttributeLevel,
    VocabularyNotDeclared,
    audit_calendar_correlation,
)
from strategy.promotion import (
    PromotionRefused,
    RollbackRateUnmeasurable,
    promote_challenger,
    rollback_rate,
)

logger = logging.getLogger(__name__)

__all__ = [
    "LEARNING_DAY_OF_WEEK",
    "LEARNING_HOUR",
    "LEARNING_MINUTE",
    "PIPELINE_TYPE",
    "STAGE_NAMES",
    "STAGE_POSTERIORS",
    "STAGE_PROMOTION",
    "STAGE_SCORING",
    "STAGE_STEPCHECK",
    "resolve_freeze_cycles",
    "resolve_promotion_governance",
    "resolve_step_change_sensitivity",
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

#: WEEKLY since 2026-09-18, operator-directed: "I want the system to learn
#: faster and adapt posts faster." It was MONTHLY (day 8), per the Brief §B2
#: Stage 7 pyramid -- 24-72h safety triage, weekly tactic changes, monthly
#: channel-level challenger promotion, quarterly prompt rewriting.
#:
#: WHAT THE CHANGE ACTUALLY BUYS, stated plainly because it is less than it
#: sounds. Running weekly makes SCORING happen sooner: `post_scores` rows appear
#: within days of a post maturing instead of up to five weeks later, so the
#: dashboard and the step-change detector have something to read. It does NOT
#: lower the bar for ACTING. REQ-005's evidence threshold -- roughly 20-30
#: observations of the relevant attribute, computed from that attribute's own
#: variance -- gates every strategy change, and checking four times as often
#: does not make twenty observations arrive any sooner. Time-to-first-signal
#: improves; time-to-first-CHANGE is bounded by post volume, not by cadence.
#:
#: SUNDAY, and every other slot on the calendar is why. The weekly calendar tick
#: plans from the active strategy on THURSDAY 04:45
#: (`strategy_stage.WEEKLY_CALENDAR_*`); the monthly cascade activates one on
#: day 1 04:45; the research run is Monday 07:00. Both governance writers --
#: the cascade activating a portfolio strategy and this promoting a challenger
#: over an incumbent -- write `strategies.status`, and two of them in the same
#: window race for the same incumbent. `_swap`'s CAS would refuse one, correctly
#: and completely opaquely. Sunday 05:15 sits three days before the calendar
#: reads a strategy and four days after it last did, which is the widest gap the
#: week has.
#:
#: THE UNIT OF `step_change_freeze_cycles` CHANGED WITH THIS, and that is the
#: one consequence a reader must not miss. That key is documented in
#: config/invariants.yaml as "how many MONTHLY cycles a channel's strategy stays
#: frozen", and `strategy_freezes.freeze_cycles` stores the same unit
#: deliberately so a days-here/cycles-there mismatch cannot arise. A cycle is
#: now a WEEK. At its shipped value of 1 the post-step-change safety freeze
#: silently became seven days instead of about thirty -- a 4x weakening with no
#: code change and no error anywhere. Restoring the intended window means
#: setting it to 4, which is the operator's edit by REQ-008 and is flagged to
#: them rather than made here.
#: AND THE HOUR CARRIES THE SEPARATION, not the day, because the day cannot.
#: The monthly cascade fires on day 1 at 04:45 and day 1 lands on a SUNDAY
#: about one month in seven. At the old 05:15 that left thirty minutes between
#: two governance writers -- and ClickBid's cascade on 2026-09-18 took ten, so
#: thirty minutes is not a margin, it is a coin toss with a bad side. 11:15
#: holds six and a half hours clear of the cascade whatever weekday the 1st
#: falls on, and stays well clear of Thursday's calendar tick and Monday's
#: research run.
LEARNING_DAY_OF_WEEK = "sun"
LEARNING_HOUR = 11
LEARNING_MINUTE = 15


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


# ---------------------------------------------------------------------------
# The governance seams
# ---------------------------------------------------------------------------
#
# One resolver per governance number this pipeline consults, each the ONE place
# the stage reads it. `strategy_stage.resolve_exploration_floor` is the
# precedent and the reason is the same: a test that needs the mechanism to run
# must supply the number EXPLICITLY, in a place that can be counted, rather than
# reaching inside the body -- and the production path must keep reading the
# getter, so a green suite never means "the invariant was consulted".
#
# THREE SEAMS, FOUR NUMBERS. The two step-change numbers are read here, because
# nothing downstream of `detect_step_changes`/`record_freeze` would read them
# otherwise. The two PROMOTION numbers are deliberately not read here at all --
# see `resolve_promotion_governance` for the control that made that the design
# rather than a preference.
#
# ALL FOUR REFUSE TODAY. `step_change_sensitivity`, `step_change_freeze_cycles`
# and `playbook_rule_threshold` are null in config/invariants.yaml and
# `evidence_thresholds` is `{}` so every KPI's precision target is missing. The
# stage bodies catch each refusal by type and RECORD it; nothing here defaults a
# number, and no code path in this file can proceed past a missing one.


def resolve_step_change_sensitivity() -> float:
    """REQ-024's MAD multiplier. Raises `StepChangeSensitivityNotSet` today."""
    return settings.get_step_change_sensitivity()


def resolve_freeze_cycles() -> int:
    """REQ-024's freeze window, in monthly cycles. Raises `FreezeWindowNotSet`."""
    return settings.get_step_change_freeze_cycles()


def resolve_promotion_governance(
    kpi: str,
) -> tuple[tuple[float, float] | None, float | None]:
    """
    The two numbers `promote_challenger` needs -- and in production, NEITHER.

    RETURNS `(None, None)`, AND THAT IS THE WHOLE DESIGN. `promote_challenger`
    resolves an absent `precision` through `learning.evidence.evidence_verdict`
    and an absent `support_threshold` through its own `_cleared_verdict`, which
    are the single consultation points for those two getters. This function must
    NOT read either one.

    THE FIRST DRAFT DID, and `tests/test_learning_evidence.py::
    test_the_precision_getter_has_exactly_one_caller_in_production` caught it on
    the full-suite run. That test's docstring names the exact shape the draft
    had: "a second caller would be a second place the precision target can be
    defaulted, mistyped, or wrapped in a `try/except` that falls back". The
    draft wrapped it in a `try/except`. It did not fall back to a constant --
    but the control is aimed at the SHAPE rather than at one instance of it, and
    the correct response to a control firing on the code is to change the code.

    So the seam is still ONE function a test can patch, and what it hands over
    in production is the absence itself. The refusal an operator sees is raised
    at the canonical site and names the canonical key; `run_promotion` catches
    `InvariantNotSet` around the whole call and records it.
    """
    return None, None


def _run_asset_id(conn: Any, run_id: int) -> int | None:
    """This run's asset, from `pipeline_runs`. NULL is a legitimate answer."""
    row = conn.execute(
        "SELECT asset_id FROM pipeline_runs WHERE id = %s", (run_id,)
    ).fetchone()
    if row is None or row[0] is None:
        return None
    return int(row[0])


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
    # PER BRAND (037): this run's brand, plus paused brands' leftovers. Before,
    # the first brand's run scored the whole portfolio and the rest scored 0.
    asset_id = _run_asset_id(conn, run_id)
    outcome = score_newly_matured(conn, now=_now(), asset_id=asset_id)
    output = outcome.as_output()
    output["asset_id"] = asset_id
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

    TWO LEVELS SINCE 037: the portfolio (`scope='global'`) and each brand
    (`scope='asset'`). The fold moves both in one transaction. Portfolio
    playbook entries are written and judged exactly as before; then every
    belief of each brand this fold touched -- and of this run's own brand -- is
    re-read POOLED toward the other brands (`read_pooled_posterior`: leave-one-
    out, capped at `pooling_shrinkage_k`, discounted across genres) and written
    as a brand entry carrying its borrowed weight (`prior_pseudo_obs`,
    `evidence_source='own_pooled'`). A brand entry is judged on its OWN evidence
    for sufficiency (the prior subtracted, REQ-006) and must clear the bar
    pooled AND own-only (operator decision 1). See `refresh_brand_playbook`.

    Until the one-time backfill has run, the fold refuses
    (`AssetBackfillPending`) and this body completes with the refusal recorded:
    nothing is folded, nothing is lost, and the next run's ledger sweep picks
    the scored posts up.

    RE-ENTRY IS SAFE, AND IT IS THE FOLD THAT MAKES IT SO (06-REVIEW CR-01).
    This body used to be the one learning stage with no idempotency guard: a
    crash partway through counted the same observations into the beliefs twice,
    permanently, in the direction that promotes -- and nothing downstream could
    detect it, because `own_evidence`'s audit doubles on both sides. The guard
    is `posterior_folds` (migration 016), checked and written inside
    `fold_scored_publications` rather than here, for 06-02's reason: a guardrail
    implemented in an orchestration body is a guardrail the next caller does not
    get. What this body adds is the RECORD -- `publications_already_folded` and
    `reentered`, so a resumed run that correctly folds nothing does not read
    like a month in which nothing matured.

    THE FOLD SET IS SWEPT FROM THE LEDGER, NOT READ OFF THIS RUN'S SCORING
    OUTPUT. The previous version folded only the ids in THIS run's
    `scored_publication_ids` -- so a publication scored by a run that then
    died before its posteriors stage was lost FOREVER: the next run's scoring
    stage would not re-score it (`post_scores`' primary key makes scoring
    once-ever) and the next run's fold would not see it (it was not in that
    run's output). Silent, permanent under-counting, in the direction that
    starves REQ-005's observation rate. The `posterior_folds` ledger exists
    precisely to answer "what has been counted": the candidate set is now
    every `post_scores` row NOT in the ledger, whoever scored it and whenever
    -- and the fold's own per-id skip plus the ledger transaction keep
    idempotency exactly as before. `swept_from_earlier_runs` records the ids
    this run rescued, so an operator can see the recovery rather than infer
    it from a count that came out larger than the month.
    """
    scoring_output = _stage_output(conn, run_id, STAGE_SCORING)
    this_runs_ids = [
        int(pid) for pid in scoring_output.get("scored_publication_ids", [])
    ]
    run_asset_id = _run_asset_id(conn, run_id)
    # The sweep is per brand too, matching `run_scoring`: this run's brand and
    # paused brands' leftovers. Another active brand's scored posts wait for
    # that brand's own run, which is the run its forensic `run_id` should name.
    unfolded = [
        int(row[0])
        for row in conn.execute(
            "SELECT s.publication_id "
            "  FROM post_scores s "
            "  LEFT JOIN posterior_folds f ON f.publication_id = s.publication_id "
            "  JOIN publications p ON p.id = s.publication_id "
            "  JOIN channels c ON c.id = p.channel_id "
            "  JOIN assets a ON a.id = c.asset_id "
            " WHERE f.publication_id IS NULL "
            "   AND (%s::bigint IS NULL OR c.asset_id = %s OR a.status <> 'active') "
            " ORDER BY s.publication_id",
            (run_asset_id, run_asset_id),
        ).fetchall()
    ]
    swept = sorted(set(unfolded) - set(this_runs_ids))
    # The UNION, this run's ids first: offering this run's own ids even when
    # they are already in the ledger is what keeps the CR-01 re-entry record
    # honest -- `fold_scored_publications` reports them back as
    # `already_folded`, so a resumed run still reads as re-entered rather
    # than as a month in which nothing matured.
    publication_ids = this_runs_ids + swept

    # THE FOLD LIVES IN `learning.scoring`, not here. 06-02 moved it there so
    # REQ-019's two guardrails -- the negative-signal veto and
    # winsorize-before-update -- are enforced at the boundary itself rather than
    # by whichever stage body happens to call it. A guardrail implemented in an
    # orchestration body is a guardrail the next caller does not get.
    try:
        result = fold_scored_publications(
            conn, publication_ids, winsorize_fraction=WINSORIZE_FRACTION, run_id=run_id
        )
    except AssetBackfillPending as refusal:
        logger.warning("learning posteriors: %s", refusal)
        return {
            "publications_folded": 0,
            "publications_offered": len(publication_ids),
            "fold_refused": {
                "exception": type(refusal).__name__,
                "pending_backfill": refusal.pending,
                "message": str(refusal),
            },
        }

    written_entries = 0
    judgements: dict[str, str] = {}
    judgement_refusals: dict[str, dict[str, str]] = {}
    # The two numbers the playbook gate consults, resolved through the SAME
    # seam the promotion stage uses -- `(None, None)` in production, so the
    # gate's own single consultation points (`evidence_verdict` for the
    # precision, `get_playbook_rule_threshold` for the bar) raise their named
    # refusals, which are caught and RECORDED below. A test patches the seam
    # and the gate becomes exercisable; nothing here defaults a number.
    playbook_precision, playbook_support = resolve_promotion_governance(
        "composite_score"
    )
    for belief in result.updates:
        record = belief.record
        low, high = credible_interval(
            record.alpha, record.beta, level=TRACER_CREDIBLE_LEVEL
        )
        hypothesis_text = _belief_hypothesis(belief.attribute, belief.value)
        write_playbook_entry(
            conn,
            scope="global",
            hypothesis=hypothesis_text,
            posterior_prob=record.mean,
            ci_low=low,
            ci_high=high,
            n_obs=record.n_obs,
            evidence_source=EVIDENCE_SOURCE_OWN,
            # ALWAYS `hypothesis` FROM THE FOLD. The status may then move --
            # in the gate step directly below, which is REQ-005/REQ-006
            # arithmetic over measured observations, never this stage's own
            # opinion (REQ-007: external measurement decides; the writer's
            # carry-forward rule keeps an already-validated belief from being
            # demoted by this routine write).
            status="hypothesis",
        )
        written_entries += 1

        # THE VALIDATED-PROMOTION PATH (REQ-006, previously structurally
        # unreachable: nothing anywhere could ever write status='validated',
        # so `is_a_rule_in_force` was False forever). The verdict is built
        # from the belief's OWN evidence -- the prior subtracted at the one
        # audited site -- and judged by `judge_playbook_entry`, the one
        # function that may move a status, on the same two numbers strategy
        # promotion uses. Every refusal is an outcome, recorded by name.
        try:
            verdict = evidence_verdict(
                own_evidence(record),
                kpi="composite_score",
                precision=playbook_precision,
            )
            judgements[hypothesis_text] = judge_playbook_entry(
                conn,
                scope="global",
                hypothesis=hypothesis_text,
                verdict=verdict,
                support_threshold=playbook_support,
            )
        except (
            EvidencePrecisionNotSet,
            InvariantNotSet,
            PlaybookJudgementRefused,
        ) as refusal:
            judgement_refusals[hypothesis_text] = {
                "exception": type(refusal).__name__,
                "reason": getattr(refusal, "reason", "invariant_not_set"),
                "message": str(refusal),
            }

    brand_ids = {belief.asset_id for belief in result.asset_updates}
    if run_asset_id is not None:
        brand_ids.add(run_asset_id)
    brand_playbook = refresh_brand_playbook(
        conn,
        asset_ids=sorted(a for a in brand_ids if a is not None),
        precision=playbook_precision,
        support=playbook_support,
    )
    family_report = _family_coherence_report(conn)

    return {
        # Family pooling's [M] claim, measured (operator 2026-11-25): report-only.
        "family_coherence": family_report,
        "publications_folded": len(publication_ids) - len(result.already_folded),
        "publications_offered": len(publication_ids),
        # Scored-but-never-folded ids from ABANDONED runs, rescued by this one
        # (the ledger sweep in the docstring). Empty on every ordinary month.
        "swept_from_earlier_runs": swept,
        # RE-ENTRY, NAMED (06-REVIEW CR-01). A resumed run that folds nothing
        # because everything was already counted and a quiet month in which
        # nothing matured both produce zero belief updates, and they mean
        # opposite things. `posterior_folds` is what tells them apart, and this
        # is where an operator reads the answer.
        "publications_already_folded": list(result.already_folded),
        "reentered": bool(result.already_folded),
        "publications_in_reward_pool": len(result.pool.observations),
        # TOTAL EXCLUSION, named. REQ-019 gives negative signals veto power over
        # reinforcing a post, and a vetoed publication contributes zero
        # observations rather than a reduced weight.
        "vetoed_publications": list(result.pool.vetoed),
        "excluded_observations": len(result.pool.vetoed),
        "negative_signal_unmeasurable_rows": result.pool.unmeasurable,
        "missing_attributes": list(result.missing_attributes),
        "posteriors_updated": len(result.updates),
        "playbook_entries_written": written_entries,
        # What the REQ-006 gate did per belief this run: validated /
        # reaffirmed / demoted / still_hypothesis -- and, separately, every
        # refusal by name. In production both governance numbers are unset, so
        # the normal state is every belief refused with the invariant named.
        "playbook_judgements": judgements,
        "playbook_judgement_refusals": judgement_refusals,
        "updates": [
            {
                "attribute": belief.attribute,
                "value": belief.value,
                "successes": belief.successes,
                "failures": belief.failures,
                "n_obs": belief.record.n_obs,
                "prior_source": belief.record.prior_source,
            }
            for belief in result.updates
        ],
        # PER BRAND (037). Each brand's pool is winsorized within the brand
        # (decision 6); its belief moves are the brand rows the portfolio sums.
        "by_asset": {
            str(asset_id): {
                "publications_in_reward_pool": len(pool.observations),
                "vetoed_publications": list(pool.vetoed),
                "posteriors_updated": sum(
                    1 for b in result.asset_updates if b.asset_id == asset_id
                ),
            }
            for asset_id, pool in result.pools_by_asset
        },
        "orphans_folded": sorted(
            {
                o.publication_id
                for asset_id, pool in result.pools_by_asset
                if run_asset_id is not None and asset_id != run_asset_id
                for o in pool.observations
            }
        ),
        "brand_playbook": brand_playbook,
        "success_definition": (
            "WINSORIZED composite_score >= 0.5 (above the channel's own "
            "trailing median, after the brief's top-band trim) -- Claude's "
            "discretion pending operator review, not a measured threshold. The "
            "winsorization runs BEFORE this comparison, which is REQ-019's "
            "clickbait guardrail: a top-tail spike is capped into the body and "
            "stops counting as a success."
        ),
        "winsorize_fraction": result.pool.winsorize_fraction,
        "prior_source": PRIOR_SOURCE_UNINFORMATIVE,
        "constructed_data": (
            "every posterior above was folded from constructed post_scores rows"
        ),
    }


def _belief_hypothesis(attribute: str, value: str) -> str:
    """The playbook's sentence for a belief -- one wording for both levels."""
    return f"{attribute}={value} outperforms its channel's median"


def _unchanged(entry: Any, *, posterior_prob: float, ci_low: float, ci_high: float,
               n_obs: int, prior_pseudo_obs: float) -> bool:
    """A live entry already saying exactly this needs no new history row."""
    return (
        entry.n_obs == n_obs
        and math.isclose(entry.posterior_prob, posterior_prob, abs_tol=1e-12)
        and math.isclose(entry.ci_low, ci_low, abs_tol=1e-12)
        and math.isclose(entry.ci_high, ci_high, abs_tol=1e-12)
        and math.isclose(entry.prior_pseudo_obs, prior_pseudo_obs, abs_tol=1e-12)
        and entry.evidence_source == EVIDENCE_SOURCE_OWN_POOLED
    )


def _family_coherence_report(conn: Any) -> list[dict[str, Any]]:
    """
    Per-family coherence, with one `learning.family_incoherent` event per
    flagged family. REPORT-ONLY (operator 2026-11-25, until ~2026-12-25):
    nothing here changes pooling. Never raises -- a report must not fail the
    stage that folds the evidence.
    """
    from learning.families import family_coherence

    try:
        with conn.transaction():  # savepoint: a failed read must not abort the fold
            report = family_coherence(conn)
    except Exception as exc:  # noqa: BLE001 -- report-only
        logger.warning("family coherence report failed: %s", exc)
        return [{"error": f"{type(exc).__name__}: {exc}"}]
    for entry in report:
        if entry["incoherent"]:
            log_event(
                conn,
                "learning.family_incoherent",
                attribute=entry["attribute"],
                family=entry["family"],
                disjoint_pairs=entry["disjoint_pairs"],
            )
    return report


def refresh_brand_playbook(
    conn: Any,
    *,
    asset_ids: list[int],
    precision: Any,
    support: Any,
) -> dict[str, Any]:
    """
    Write and judge every belief of these brands, pooled toward the others.

    EVERY belief the brand holds, not only the ones this fold moved: a brand's
    pooled number also moves when ANOTHER brand's evidence does (its prior is
    the others' data), so refreshing only touched rows would leave the rest
    describing last month's portfolio. An entry whose numbers did not change is
    not rewritten -- the writer appends a history row per call, and a weekly
    no-op row per belief per brand is noise in the ledger. The JUDGEMENT runs
    for every belief regardless: it is an in-place status check, and a bar an
    operator moves must apply to unchanged numbers too.

    The record judged is the POOLED one; `own_evidence` subtracts its prior, so
    sufficiency (REQ-005) and `n_obs` (REQ-006) are the brand's own posts only.
    The bar is cleared pooled AND own-only (decision 1).

    Refusals are recorded by name, never raised, for the stage's usual reason:
    an unset governance number is the not-in-force state. `HierarchyBroken` is
    NOT caught -- a brand row with no portfolio row is a broken invariant, and
    the stage failing loudly is the right answer to it.

    Public because `ops/backfill_asset_posteriors.py` writes the first brand
    entries with it, through the same path every later run uses.
    """
    out: dict[str, Any] = {}
    if not asset_ids:
        return out
    genres = genres_by_asset_id(conn)
    # Read once for every brand and belief (deviation 1: no per-row chatter).
    from learning.families import family_map

    families = family_map(conn)
    for asset_id in asset_ids:
        live = {
            entry.hypothesis: entry
            for entry in read_playbook_entries(conn, scope="asset", asset_id=asset_id)
        }
        written = unchanged = 0
        judgements: dict[str, str] = {}
        refusals: dict[str, dict[str, str]] = {}
        borrowed: dict[str, float] = {}
        try:
            for attribute, value in asset_belief_keys(conn, asset_id):
                pooled = read_pooled_posterior(
                    conn,
                    asset_id=asset_id,
                    attribute=attribute,
                    value=value,
                    genres=genres,
                    families=families,
                )
                if pooled is None:
                    continue
                record = pooled.record
                low, high = credible_interval(
                    record.alpha, record.beta, level=TRACER_CREDIBLE_LEVEL
                )
                text = _belief_hypothesis(attribute, value)
                borrowed[text] = pooled.prior_pseudo_obs
                previous = live.get(text)
                if previous is not None and _unchanged(
                    previous,
                    posterior_prob=record.mean,
                    ci_low=low,
                    ci_high=high,
                    n_obs=pooled.own_n,
                    prior_pseudo_obs=pooled.prior_pseudo_obs,
                ):
                    unchanged += 1
                else:
                    write_playbook_entry(
                        conn,
                        scope="asset",
                        asset_id=asset_id,
                        hypothesis=text,
                        posterior_prob=record.mean,
                        ci_low=low,
                        ci_high=high,
                        n_obs=pooled.own_n,
                        evidence_source=EVIDENCE_SOURCE_OWN_POOLED,
                        prior_pseudo_obs=pooled.prior_pseudo_obs,
                        # Always `hypothesis` from here; only the judge below
                        # moves a status (the writer keeps a validated rule).
                        status="hypothesis",
                    )
                    written += 1
                try:
                    verdict = evidence_verdict(
                        own_evidence(record),
                        kpi="composite_score",
                        precision=precision,
                    )
                    judgements[text] = judge_playbook_entry(
                        conn,
                        scope="asset",
                        asset_id=asset_id,
                        hypothesis=text,
                        verdict=verdict,
                        support_threshold=support,
                        own_posterior_prob=pooled.own_mean,
                    )
                except (
                    EvidencePrecisionNotSet,
                    InvariantNotSet,
                    PlaybookJudgementRefused,
                ) as refusal:
                    refusals[text] = {
                        "exception": type(refusal).__name__,
                        "reason": getattr(refusal, "reason", "invariant_not_set"),
                        "message": str(refusal),
                    }
        except InvariantNotSet as refusal:
            # `pooling_shrinkage_k` or `pooling_cross_genre_factor` unset: no
            # pooled number exists, so no brand entry is written at all.
            out[str(asset_id)] = {
                "refused": {
                    "exception": type(refusal).__name__,
                    "message": str(refusal),
                }
            }
            continue
        out[str(asset_id)] = {
            "entries_written": written,
            "entries_unchanged": unchanged,
            "judgements": judgements,
            "judgement_refusals": refusals,
            "prior_pseudo_obs": borrowed,
        }
    return out


def _eligible_channels(
    conn: Any, metric_name: str, platform: str, now: dt.datetime
) -> tuple[list[int], list[dict[str, Any]]]:
    """
    Channels on `platform` whose series is long enough, and those that are not.

    A PRE-FILTER, not a swallowed exception, and the distinction is REQ-024's.
    `detect_step_changes` raises `StepChangeUnmeasurable` for any REQUESTED
    channel that is too short -- which is the fail-closed direction, and its
    docstring says the eventual caller must therefore choose which channels to
    ask about. This is that choice, made in SQL against the same span rule the
    detector applies, and the channels left OUT come back in `output_json` by id
    rather than vanishing: "we did not look at this channel" and "we looked and
    saw nothing" must never read the same in a stage record.

    One call per PLATFORM, not per channel, and that is load-bearing. REQ-024's
    cross-asset clause classifies a break as `platform_wide` only when two or
    more DISTINCT ASSETS break together, and `_classify` computes that over
    whatever one detection run was handed. Asking channel by channel would make
    every break `channel`-side by construction -- the clause could never fire.
    So the query spans EVERY asset, not just this run's: a run scoped to one
    asset cannot see a platform-wide event, and seeing it is the whole point.
    """
    rows = conn.execute(
        "SELECT c.id, "
        "       max(m.collected_at)::date - min(m.collected_at)::date + 1 "
        "  FROM channels c "
        "  JOIN publications p ON p.channel_id = c.id "
        "  JOIN metrics_timeseries m ON m.publication_id = p.id "
        " WHERE c.platform = %s AND m.metric_name = %s AND m.collected_at <= %s "
        " GROUP BY c.id ORDER BY c.id",
        (platform, metric_name, now),
    ).fetchall()

    eligible: list[int] = []
    short: list[dict[str, Any]] = []
    for channel_id, span in rows:
        if int(span) >= MINIMUM_SPAN_DAYS:
            eligible.append(int(channel_id))
        else:
            short.append(
                {
                    "channel_id": int(channel_id),
                    "platform": platform,
                    "observed_span_days": int(span),
                    "required_span_days": MINIMUM_SPAN_DAYS,
                    "reason": "series_too_short",
                }
            )
    return eligible, short


def _detect_dropping_refusals(
    conn: Any,
    *,
    metric_name: str,
    platform: str,
    eligible: list[int],
    sensitivity: float,
    now: dt.datetime,
    skipped: list[dict[str, Any]],
) -> tuple[Any, ...] | None:
    """
    One detection call per platform, retried without whichever channel refused.

    06-REVIEW WR-07, and it is the same root cause as CR-04. `detect_step_changes`
    builds its verdicts in a list comprehension, so the FIRST channel that raises
    `StepChangeUnmeasurable` aborts the whole call -- and the previous handler
    recorded every eligible channel on the platform as unchecked and moved on. One
    borderline channel therefore blinded detection for every healthy channel
    beside it, fail-OPEN on the requirement: promotion proceeded unfrozen and the
    run completed clean. CR-04's zero-MAD refusal adds a second, entirely ordinary
    way to reach that branch, which is what makes fixing it now rather than later
    the right call.

    THE BATCH IS NOT SPLIT. Asking channel by channel would be the obvious repair
    and it would destroy REQ-024's cross-asset clause -- `_classify` computes
    `platform_wide` across whatever ONE run was handed, so a per-channel loop
    makes every break `channel`-side by construction (06-05 found that mutation
    survives 13 of 14 tests). So the batch stays whole and only SHRINKS: the
    detector's own docstring says the caller must choose which channels to ask
    about, and this is that choice being re-made with information the first
    attempt produced.

    Bounded by `len(eligible)` -- each pass removes exactly one channel or
    returns -- so a detector that refused unconditionally terminates rather than
    looping. A refusal that names no channel (`channel_id is None`) cannot be
    narrowed and is recorded against the whole platform, exactly as before.

    Returns `None` when nothing is left to judge.
    """
    remaining = list(eligible)
    for _ in range(len(eligible) + 1):
        if not remaining:
            return None
        try:
            return detect_step_changes(
                conn,
                metric_name=metric_name,
                channel_ids=remaining,
                sensitivity=sensitivity,
                now=now,
            )
        except StepChangeUnmeasurable as refusal:
            # The pre-filter and the detector disagreed about what "measurable"
            # means -- a span computed in the session timezone against one
            # bucketed in UTC, a gappy series with no baseline day, or CR-04's
            # zero-spread baseline. Recorded rather than raised: worth an
            # operator's attention, not worth stopping a monthly governance run
            # over, and the channel is named so the gap cannot be read as a
            # clean result.
            channel_id = getattr(refusal, "channel_id", None)
            skipped.append(
                {
                    "platform": platform,
                    "channel_id": None if channel_id is None else int(channel_id),
                    "channel_ids": (
                        list(remaining) if channel_id is None else [int(channel_id)]
                    ),
                    "reason": "detector_refused_after_prefilter",
                    "message": str(refusal),
                }
            )
            if channel_id is None:
                return None
            remaining = [cid for cid in remaining if cid != int(channel_id)]
    return None


def run_stepcheck(run_id: int, stage_id: int, conn: Any) -> dict[str, Any]:
    """
    REQ-024's step-change check: detect, classify, freeze. Before promotion.

    Runs the detector over every channel with enough series, on every platform
    this system has a central metric for, and writes a `strategy_freezes` row
    for each FREEZABLE break. The stage that follows it in the SAME run consults
    those freezes -- that ordering is the requirement, and it is asserted at the
    state-machine seam rather than here.

    A BREAK IS NOT AUTOMATICALLY A FREEZE (06-REVIEW CR-03). Every break is
    reported in `output["breaks"]`; only `verdict.is_freezable` ones -- a drop,
    or a `platform_wide` classification -- write a row. A channel-side RISE is
    detected, classified, counted in `reported_not_frozen` and left alone,
    because freezing a channel for improving refuses the promotion of the
    strategy that caused the improvement. `learning.step_change`'s
    `FREEZE_DIRECTIONS` owns that rule and `record_freeze` enforces it
    independently of this body.

    DEGRADED-RUN DISCIPLINE, `research_stage`'s. Neither governance number
    exists: `step_change_sensitivity` and `step_change_freeze_cycles` are both
    null. So the two refusals are caught by TYPE, RECORDED BY NAME in
    `output_json`, and the stage COMPLETES. An unset invariant is not a stage
    failure -- it is the not-in-force state, and dead-lettering it monthly would
    page an operator about a decision they already made by leaving the key null.
    The two are caught SEPARATELY because they fail at different points: without
    a sensitivity nothing is detected at all, while without a window a break IS
    detected and reported and merely cannot be frozen.

    A CHANNEL THAT IS ALREADY FROZEN IS NOT FROZEN AGAIN. That is idempotency
    for a resumed run -- this stage has no natural key to write against, so a
    crash between `record_freeze` and the stage transition would otherwise leave
    two rows for one break on the retry. The cost is named rather than hidden:
    `active_freeze`'s "a second break during a freeze extends it" cannot happen
    through this caller, because the second break is skipped. A channel that is
    still broken when its window expires is re-frozen by the next cycle, which
    is the behaviour an operator would expect from a monthly check; a channel
    that breaks WORSE mid-freeze is not re-windowed, and that is a real gap
    recorded in the plan's SUMMARY rather than a decision buried here.
    """
    now = _now()
    output: dict[str, Any] = {
        "checked": 0,
        "breaks": [],
        "freezes_recorded": [],
        #: Breaks DETECTED and deliberately not frozen -- a channel-side rise
        #: (06-REVIEW CR-03). Counted separately from `freezes_recorded` so an
        #: operator reading `output_json` can tell "the detector saw nothing"
        #: from "the detector saw an improvement and correctly left it alone".
        "reported_not_frozen": 0,
        "skipped_channels": [],
        "refusals": {},
        "constructed_data": (
            "production holds zero metrics_timeseries rows (verified "
            "2026-09-07), so every series this stage can read today is one a "
            "caller built"
        ),
    }

    try:
        sensitivity = resolve_step_change_sensitivity()
    except InvariantNotSet as refusal:
        output["refusals"]["step_change_sensitivity"] = {
            "exception": type(refusal).__name__,
            "message": str(refusal),
            "consequence": (
                "no drop can be classified as a platform step-change, so no "
                "channel can be frozen and REQ-024 is NOT IN FORCE. An unset "
                "sensitivity is not a sensitivity of zero, which would call "
                "every dip a step-change."
            ),
        }
        output["open_freezes"] = _open_freeze_count(conn)
        return output

    output["sensitivity"] = float(sensitivity)

    freeze_cycles: int | None
    try:
        freeze_cycles = resolve_freeze_cycles()
    except InvariantNotSet as refusal:
        freeze_cycles = None
        output["refusals"]["step_change_freeze_cycles"] = {
            "exception": type(refusal).__name__,
            "message": str(refusal),
            "consequence": (
                "breaks are DETECTED and reported below, and none of them can "
                "be frozen: a freeze has no length. REQ-024's criterion 7 names "
                "'the defined window' as though one existed; it is defined "
                "nowhere."
            ),
        }
    else:
        output["freeze_cycles"] = int(freeze_cycles)

    for platform, metric_name in sorted(CENTRAL_METRIC_BY_PLATFORM.items()):
        eligible, short = _eligible_channels(conn, metric_name, platform, now)
        output["skipped_channels"].extend(short)
        if not eligible:
            continue
        verdicts = _detect_dropping_refusals(
            conn,
            metric_name=metric_name,
            platform=platform,
            eligible=eligible,
            sensitivity=sensitivity,
            now=now,
            skipped=output["skipped_channels"],
        )
        if verdicts is None:
            continue

        output["checked"] += len(verdicts)
        for verdict in verdicts:
            if not verdict.is_break:
                continue
            record = {
                "channel_id": verdict.channel_id,
                "asset_id": verdict.asset_id,
                "platform": verdict.platform,
                "metric_name": verdict.metric_name,
                "direction": verdict.direction,
                "classification": verdict.classification,
                "departure_mads": verdict.departure_mads,
                "recent_median": verdict.recent_median,
                "baseline_median": verdict.baseline_median,
                "break_at": (
                    None if verdict.break_at is None else verdict.break_at.isoformat()
                ),
            }
            output["breaks"].append(record)
            # DIRECTION DECIDES THE FREEZE (06-REVIEW CR-03), and the break is
            # reported EITHER WAY. A channel-side rise is worth an operator's
            # attention and is not a platform shift to be insulated from -- it
            # is a content result, and freezing it refuses the promotion of the
            # strategy that produced it. Recorded before the freeze-window
            # refusal below so `not_freezable` cannot be mistaken for a
            # governance gap.
            record["freezable"] = bool(verdict.is_freezable)
            if not verdict.is_freezable:
                record["frozen"] = f"not_frozen:{verdict.direction}_is_not_a_freeze"
                output["reported_not_frozen"] += 1
                continue
            if freeze_cycles is None:
                record["frozen"] = "refused:step_change_freeze_cycles"
                continue
            if active_freeze(conn, channel_id=verdict.channel_id, now=now) is not None:
                record["frozen"] = "already_frozen"
                continue
            freeze_id = record_freeze(
                conn, verdict=verdict, freeze_cycles=freeze_cycles, now=now
            )
            record["frozen"] = "recorded"
            output["freezes_recorded"].append(
                {"freeze_id": freeze_id, "channel_id": verdict.channel_id}
            )

    output["open_freezes"] = _open_freeze_count(conn)
    logger.info(
        "learning stepcheck: %d channel(s) judged, %d break(s), %d freeze(s)",
        output["checked"],
        len(output["breaks"]),
        len(output["freezes_recorded"]),
    )
    return output


def _open_freeze_count(conn: Any) -> int:
    return int(
        conn.execute(
            "SELECT count(*) FROM strategy_freezes WHERE released_at IS NULL"
        ).fetchone()[0]
    )


def _temporal_split(
    conn: Any,
    *,
    asset_id: int,
    channel_id: int | None,
    created_at: dt.datetime,
    attributes: dict[str, str],
) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """
    The scored publications under a challenger's scope, split at its birth.

    REQ-023 requires validation on a held-out set "disjoint from the posts that
    motivated it", and this is the one split that is disjoint BY CONSTRUCTION
    rather than by a caller partitioning a list correctly: everything that
    matured BEFORE the challenger row existed is the evidence that could have
    motivated it, and everything that matured after could not have, because it
    had not happened yet. A random 70/30 split of one pool would satisfy the
    word "disjoint" while letting the same month of posts sit on both sides of
    it -- and no assertion downstream could tell the difference.

    `matured_at`, not `published_at`. REQ-004: a post's numbers are not evidence
    about anything until its window closes, so the moment it could have informed
    a decision is the moment it matured.

    A `channel_id IS NULL` strategy governs every channel beneath it, so its
    evidence is every channel of the asset -- the same widening
    `promotion._frozen_channels` applies to the freeze check, pointed at the
    evidence instead.

    DISJOINT IN TIME *AND* IN ATTRIBUTE (T-06-15, closed 2026-09-08)
    ------------------------------------------------------------------
    `attributes` is a `content_attributes` predicate and it is REQUIRED, not
    optional. THE HOLDOUT is filtered by it, so the verdict `run_promotion`
    stamps `attribute="strategy"` now describes rows a filter actually
    selected -- which is what REQ-005's "~20-30 observations of the RELEVANT
    ATTRIBUTE" asks for and what the earlier version could not say. There is no
    permissive default: `_attribute_predicate` refuses a challenger that names
    none, because "no predicate" and "every post on the channel" select the
    same population and that population is the defect.

    THE MOTIVATING SIDE IS DELIBERATELY *NOT* FILTERED, and the asymmetry is
    the point. That set exists to be excluded -- it is what REQ-023's "disjoint
    from the posts that motivated it" is disjoint FROM -- and what motivated a
    challenger is the INCUMBENT's performance, which by construction does not
    carry the challenger's attributes. Filtering it would shrink the exclusion
    set to near-empty and weaken the guarantee, so the broad set is kept: every
    scored post before the challenger's birth. Disjointness still holds by
    time, which is the only sense REQ-023 states.

    WHAT IS STILL TRUE AND STILL WORTH STATING. The posts were made under the
    INCUMBENT. A challenger is not active, so nothing was ever published under
    it; what the predicate selects is the exploration-slot posts (REQ-012)
    carrying the challenger's attribute combination, made while the incumbent
    ran. That is the only coherent held-out set this system can build before a
    strategy is live, and it is evidence about the ATTRIBUTES rather than about
    the strategy's execution. The distinction is real and is not closable by
    any split -- it needs the challenger to have run.

    THE OPEN HALF IS UPSTREAM. The Phase-5 cascade does not yet emit
    `constraints["content_attributes"]`, so in production every challenger is
    refused by name here. The refusal is the intended state: nothing can be
    promoted on channel-wide evidence, and the gate begins working the day the
    cascade populates the key, with no change to this module.
    """
    # THE PREDICATE IS A PARAMETER, NOT COMPOSED SQL, and that is not a style
    # preference -- `test_scorecard_writer.py` Rule D forbids a composed query
    # string anywhere near the governed tables, because a string built at
    # runtime is one an AST scan cannot read. Containment against `to_jsonb`
    # keeps the statement a single static literal with one JSONB argument, so
    # the scan sees the whole query and the predicate cannot carry SQL.
    # `COALESCE` because a publication with no `content_attributes` row is
    # LEFT-JOINed to nulls and must read as "does not match", not as unknown.
    rows = conn.execute(
        "SELECT s.publication_id, s.matured_at, "
        "       COALESCE(to_jsonb(a) @> %s::jsonb, false) AS matches "
        "  FROM post_scores s "
        "  JOIN publications p ON p.id = s.publication_id "
        "  JOIN channels c ON c.id = p.channel_id "
        "  LEFT JOIN content_attributes a "
        "         ON a.content_item_id = p.content_item_id "
        " WHERE c.asset_id = %s "
        "   AND (%s::bigint IS NULL OR p.channel_id = %s::bigint) "
        "   AND s.matured_at IS NOT NULL "
        " ORDER BY s.publication_id",
        (json.dumps(attributes), asset_id, channel_id, channel_id),
    ).fetchall()

    motivating: list[int] = []
    holdout: list[int] = []
    for publication_id, matured_at, matches in rows:
        stamp = matured_at
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=dt.timezone.utc)
        if stamp < created_at:
            motivating.append(int(publication_id))
        elif matches:
            holdout.append(int(publication_id))
    return tuple(motivating), tuple(holdout)


def _challenger_kpi(hypotheses: Any) -> str:
    """
    The KPI a challenger's evidence is judged against, off its own hypotheses.

    REQ-011 makes a hypothesis-free strategy unstorable, so a challenger always
    has at least one and its `target_kpi` is in `agents.hypotheses.
    KPI_VOCABULARY`. The FIRST is used and that choice is arbitrary in exactly
    one respect -- which KPI's precision target applies -- so it is recorded in
    `output_json` beside the outcome rather than left to be inferred.
    """
    if not isinstance(hypotheses, list) or not hypotheses:
        raise ValueError("challenger carries no hypotheses")
    first = hypotheses[0]
    if not isinstance(first, dict) or not first.get("target_kpi"):
        raise ValueError("challenger's first hypothesis names no target_kpi")
    return str(first["target_kpi"])


def _attribute_predicate(constraints: Any) -> dict[str, str]:
    """
    The structured content-attribute predicate a challenger is judged on.

    T-06-15, and this is the half that was open. `run_promotion` labels its
    verdict `attribute="strategy", value=f"id:{id}"`, and until this existed
    that was a LABEL rather than a filter: `_temporal_split` selected every
    scored post under the scope, so REQ-005's "~20-30 observations OF THE
    RELEVANT ATTRIBUTE" was satisfied with observations of the CHANNEL. Evidence
    about a channel, carrying a clean audit trail, presented as evidence about a
    strategy -- CLAUDE.md's laundering shape arriving through a promotion gate.

    A challenger now has to SAY what it is a claim about, in a form a `WHERE`
    clause can use, and the keys are `strategy.correlation.CATEGORICAL_COLUMNS`
    -- the same six columns REQ-021 makes non-null on every publishable item, so
    a predicate is answerable against every scored row by construction.

    RAISES rather than returning empty when the key is absent. A challenger with
    no predicate is not a challenger with a permissive one: the population that
    would be selected is the whole channel, which is the exact defect this
    closes. The refusal is recorded against the challenger like any other, the
    stage completes, and nothing is promoted on it.

    Reading it off `constraints` rather than off a hypothesis is deliberate.
    `StrategyOutput.constraints` is REQ-011's BINDING half -- the object the
    next cascade level is bound by -- so a strategy that constrains its content
    to an attribute combination is already saying what its posts look like. The
    open half is that the Phase-5 cascade does not yet EMIT this key, so in
    production every challenger takes the refusal below. That is the intended
    state: no promotion can be decided on channel-wide evidence, and the day the
    cascade emits a predicate the gate starts working with no change here.
    """
    if not isinstance(constraints, dict):
        raise ValueError(
            "challenger carries no constraints object, so it names no content "
            "attributes and there is nothing to select its evidence by"
        )
    raw = constraints.get("content_attributes")
    if raw is None:
        raise ValueError(
            "challenger's constraints name no 'content_attributes' predicate. "
            "Without one the held-out set is every scored post on the channel "
            "and the verdict would be labelled with an attribute no filter "
            "selected -- REQ-005 asks for observations OF THE RELEVANT "
            "ATTRIBUTE. Refused rather than answered"
        )
    if not isinstance(raw, dict) or not raw:
        raise ValueError(
            "challenger's 'content_attributes' predicate is not a non-empty "
            f"object; got {type(raw).__name__}"
        )
    unknown = sorted(set(raw) - set(CATEGORICAL_COLUMNS))
    if unknown:
        raise ValueError(
            f"challenger's 'content_attributes' predicate names {unknown}, "
            f"which are not content_attributes columns; the columns are "
            f"{list(CATEGORICAL_COLUMNS)}"
        )
    predicate: dict[str, str] = {}
    for column, value in raw.items():
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                f"challenger's 'content_attributes' predicate gives "
                f"{column!r} a non-string or blank value"
            )
        predicate[str(column)] = value.strip()
    return predicate


def run_promotion(run_id: int, stage_id: int, conn: Any) -> dict[str, Any]:
    """
    REQ-023's promotion gate, run over every challenger this asset holds.

    THE ONLY PRODUCTION CALLER of `strategy.promotion.promote_challenger`. 06-04
    built the door and shipped it with no caller by design; the 05-VERIFICATION
    lesson -- a mechanism with zero production call sites is a mechanism that
    exists in the tests only -- is why the caller lands in the same phase.

    Per challenger, in order: read its scope and its KPI, split its scored
    publications at its own creation time, hand the HELD-OUT half to the
    evidence seam, and call the door. Everything else -- the challenger status
    check, the disjointness check, the freeze consultation, the evidence refs,
    the incumbent, both halves of the evidence gate, and the compare-and-swapped
    transaction -- lives inside `promote_challenger` and is not re-implemented
    here. This body decides WHICH challengers are offered and WITH WHAT
    EVIDENCE, and nothing else.

    EVERY REFUSAL IS AN OUTCOME, NOT A FAILURE. A `PromotionRefused` carries a
    machine-readable `reason` and is recorded against the challenger; an
    `InvariantNotSet` is recorded against the KEY. The stage COMPLETES either
    way. That is the degraded-run discipline and it is also the only honest
    description of production today: with `evidence_thresholds` empty and
    `playbook_rule_threshold` null, the normal state of this stage is
    "completed, every challenger refused, every refusal named".

    A ROLLBACK IS NOT DRIVEN FROM HERE. `rollback_strategy` is deliberately
    ungated by both the evidence bar and the freeze (06-04), which means it is
    an operator's decision and not a monthly one -- an unattended job that
    withdrew strategies on its own judgement would be the elevation of privilege
    this phase's register names, wearing a safety feature's face.
    """
    now = _now()
    asset_id = _run_asset_id(conn, run_id)
    entries = conn.execute("SELECT count(*) FROM playbook").fetchone()[0]
    output: dict[str, Any] = {
        "promoted": 0,
        "refused": 0,
        "challengers": [],
        "refusals": {},
        "playbook_entries": int(entries),
        "asset_id": asset_id,
        "constructed_data": (
            "no strategy has ever been promoted by this system; production "
            "holds zero post_scores rows, so any outcome below was decided by "
            "rows a caller built"
        ),
    }
    if asset_id is None:
        output["not_attempted"] = (
            "this run carries no asset_id, so there is no challenger scope to "
            "read. Promotion is per-asset and a run without one is the tracer "
            "shape, not a governance run."
        )
        return output

    rows = conn.execute(
        "SELECT id, level, channel_id, version, created_at, hypotheses_json, "
        "       constraints_json "
        "  FROM strategies "
        " WHERE asset_id = %s AND status = 'challenger' "
        " ORDER BY id",
        (asset_id,),
    ).fetchall()

    for (
        strategy_id,
        level,
        channel_id,
        version,
        created_at,
        hypotheses,
        constraints,
    ) in rows:
        strategy_id = int(strategy_id)
        record: dict[str, Any] = {
            "strategy_id": strategy_id,
            "level": str(level),
            "channel_id": None if channel_id is None else int(channel_id),
            "version": int(version),
        }
        output["challengers"].append(record)

        try:
            kpi = _challenger_kpi(hypotheses)
        except ValueError as exc:
            record["outcome"] = "refused"
            record["reason"] = "no_target_kpi"
            record["detail"] = str(exc)
            output["refused"] += 1
            continue
        record["kpi"] = kpi

        try:
            attributes = _attribute_predicate(constraints)
        except ValueError as exc:
            record["outcome"] = "refused"
            record["reason"] = "no_attribute_predicate"
            record["detail"] = str(exc)
            output["refused"] += 1
            output["refusals"].setdefault(
                "no_attribute_predicate",
                {
                    "message": str(exc),
                    "consequence": (
                        "T-06-15. Without a content-attribute predicate the "
                        "held-out set is every scored post on the channel, so "
                        "the verdict would be labelled with an attribute no "
                        "filter selected -- evidence about a channel presented "
                        "as evidence about a strategy. Nothing is promoted on "
                        "it. The Phase-5 cascade does not emit the key yet, so "
                        "this is the expected state of every challenger today."
                    ),
                },
            )
            continue
        record["attribute_predicate"] = dict(sorted(attributes.items()))

        birth = created_at
        if birth.tzinfo is None:
            birth = birth.replace(tzinfo=dt.timezone.utc)
        motivating, holdout = _temporal_split(
            conn,
            asset_id=asset_id,
            channel_id=None if channel_id is None else int(channel_id),
            created_at=birth,
            attributes=attributes,
        )
        record["motivating_publications"] = len(motivating)
        record["holdout_publications"] = len(holdout)
        record["split_at"] = birth.isoformat()

        precision, support_threshold = resolve_promotion_governance(kpi)

        def evidence_for(
            publication_ids: tuple[int, ...], _strategy_id: int = strategy_id
        ):
            return holdout_evidence(
                conn,
                publication_ids,
                attribute="strategy",
                value=f"id:{_strategy_id}",
                winsorize_fraction=WINSORIZE_FRACTION,
                now=now,
            )

        try:
            superseded_id = promote_challenger(
                conn,
                challenger_id=strategy_id,
                motivating_publication_ids=motivating,
                holdout_publication_ids=holdout,
                evidence_for=evidence_for,
                kpi=kpi,
                precision=precision,
                support_threshold=support_threshold,
                now=now,
            )
        except PromotionRefused as refusal:
            record["outcome"] = "refused"
            record["reason"] = refusal.reason
            record["detail"] = str(refusal)
            output["refused"] += 1
            continue
        except HoldoutNotAMinority as refusal:
            # 06-REVIEW CR-02. The gate's arithmetic has become meaningless in
            # this regime, not merely negative, so it is recorded as its own
            # reason rather than collapsed into `unsupported` -- which is what
            # it used to return, forever, with a clean audit trail claiming the
            # evidence was sufficient and against the challenger.
            record["outcome"] = "refused"
            record["reason"] = "holdout_not_a_minority"
            record["detail"] = str(refusal)
            record["holdout_size"] = refusal.holdout_size
            record["comparator_pool_size"] = refusal.pool_size
            record["comparator_kind"] = refusal.kind
            output["refused"] += 1
            continue
        except HoldoutUnaccounted as refusal:
            # 06-REVIEW WR-11. The gate was handed ids it could not read back,
            # so the `n` it would have judged on is smaller than the evidence it
            # was offered. Named rather than folded into `insufficient_evidence`
            # -- that reason means "not enough posts", and this means "some of
            # the posts we counted on are unreadable", which points an operator
            # at `post_scores` rather than at the calendar.
            record["outcome"] = "refused"
            record["reason"] = "holdout_unaccounted"
            record["detail"] = str(refusal)
            record["unaccounted_publications"] = list(refusal.unaccounted)
            output["refused"] += 1
            continue
        except InvariantNotSet as refusal:
            # A governance number the CANONICAL site asked for and did not get.
            # Keyed by EXCEPTION TYPE rather than by invariants key: restating
            # the key here would be a second record of which number each
            # exception is about, and the getter's own message already names it
            # -- which is why the message is carried verbatim rather than
            # summarised.
            record["outcome"] = "refused"
            record["reason"] = "invariant_not_set"
            record["invariant"] = type(refusal).__name__
            record["detail"] = str(refusal)
            output["refused"] += 1
            output["refusals"].setdefault(
                type(refusal).__name__,
                {
                    "message": str(refusal),
                    "consequence": (
                        "a governance number REQ-005 or REQ-006 reserves to the "
                        "operator is unset, so the evidence gate cannot be "
                        "evaluated and no challenger can be adopted or "
                        "withdrawn. An unset number is not a number of zero."
                    ),
                },
            )
            continue

        record["outcome"] = "promoted"
        record["superseded_id"] = int(superseded_id)
        output["promoted"] += 1

    output["rollback_health"] = _rollback_health(conn, run_id)
    output["correlation_audit"] = _correlation_audit(
        conn, run_id=run_id, stage_id=stage_id, asset_id=asset_id, now=now
    )

    logger.info(
        "learning promotion: %d promoted, %d refused, over %d challenger(s)",
        output["promoted"],
        output["refused"],
        len(rows),
    )
    return output


def _correlation_audit(
    conn: Any, *, run_id: int, stage_id: int, asset_id: int, now: dt.datetime
) -> dict[str, Any]:
    """
    REQ-021's calendar-correlation audit, RECORDED. Nothing branches on it.

    `strategy.correlation.audit_calendar_correlation` shipped in Phase 5 with
    zero production callers, so "pairwise correlation stays below the defined
    ceiling" was a property nothing ever measured on a real calendar. This is
    the caller: once per learning run, per active channel of the run's asset,
    over the DESIGN-CYCLE window containing the current week -- aligned via
    `design_cycle_window`, because the allocator's own measurements show a
    straddled window reads worse than an aligned one and the aligned quarter
    is the design's actual guarantee scope.

    RECORDED, NOT GATING, and fail-open by refusal-with-a-record: the ceiling
    is `pairwise_correlation_ceiling`, null on disk today (0.3 is staged in an
    operator proposal, `[ASSUMED]`, and is read ONLY through the existing
    getter -- no number appears here). While it is null the audit is skipped
    with `learning.correlation_audit_skipped` in the event trail and the
    reason in `output_json`, so "the audit could not judge" is a visible fact
    rather than a silent gap. Every other refusal the audit can raise --
    an unusable vocabulary, an out-of-vocabulary row, a NULL attribute --
    is likewise recorded against the channel and the stage COMPLETES: this is
    evidence for the operator and for a later gating decision, not a gate.

    The vocabulary is read off the GOVERNING channel strategy -- active when
    one exists, else the newest channel row -- because the audit needs the
    declared level sets the calendar was drawn from, and the governing
    strategy is what declared them.
    """
    record: dict[str, Any] = {"channels": {}, "gating": False}

    monday = (now - dt.timedelta(days=now.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    week_index = design_week_index(monday)
    first_week, next_first_week = design_cycle_window(week_index)
    start = DESIGN_EPOCH + dt.timedelta(weeks=first_week)
    end = DESIGN_EPOCH + dt.timedelta(weeks=next_first_week)
    record["window"] = {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "design_weeks": [first_week, next_first_week],
    }

    channels = conn.execute(
        "SELECT id FROM channels "
        " WHERE asset_id = %s AND status = 'active' ORDER BY id",
        (asset_id,),
    ).fetchall()

    for (channel_id,) in channels:
        channel_id = int(channel_id)
        entry: dict[str, Any] = {}
        record["channels"][str(channel_id)] = entry

        strategy_row = conn.execute(
            "SELECT constraints_json FROM strategies "
            " WHERE asset_id = %s AND level = 'channel' AND channel_id = %s "
            " ORDER BY (status = 'active') DESC, id DESC LIMIT 1",
            (asset_id, channel_id),
        ).fetchone()
        vocabulary = (
            (strategy_row[0] or {}).get("vocabulary") if strategy_row else None
        )
        if not isinstance(vocabulary, dict):
            entry["skipped"] = "no_channel_vocabulary"
            continue
        # `format_lanes` is vocabulary METADATA, not a seventh category, and
        # `declared_levels` rightly refuses an extra column.
        vocabulary = {
            column: values
            for column, values in vocabulary.items()
            if column in CATEGORICAL_COLUMNS
        }

        try:
            audit = audit_calendar_correlation(
                conn,
                asset_id=asset_id,
                channel_id=channel_id,
                vocabulary=vocabulary,
                start=start,
                end=end,
            )
        except CorrelationCeilingNotConfigured as refusal:
            entry["skipped"] = "ceiling_not_configured"
            entry["detail"] = str(refusal)
            log_event(
                conn,
                "learning.correlation_audit_skipped",
                run_id=run_id,
                stage_id=stage_id,
                asset_id=asset_id,
                channel_id=channel_id,
                reason="ceiling_not_configured",
            )
            continue
        except (
            VocabularyNotDeclared,
            UnknownAttributeLevel,
            AttributeValueMissing,
            ValueError,
        ) as refusal:
            entry["skipped"] = "audit_refused"
            entry["exception"] = type(refusal).__name__
            entry["detail"] = str(refusal)
            log_event(
                conn,
                "learning.correlation_audit_skipped",
                run_id=run_id,
                stage_id=stage_id,
                asset_id=asset_id,
                channel_id=channel_id,
                reason=type(refusal).__name__,
            )
            continue

        worst = audit.worst
        entry.update(
            items=audit.items,
            ceiling=audit.ceiling,
            passed=audit.passed,
            offenders=[
                {"pair": list(p.pair), "value": p.value, "n": p.n}
                for p in audit.offenders
            ],
            unmeasurable=[
                {"pair": list(p.pair), "reason": p.unmeasurable}
                for p in audit.unmeasurable
            ],
            worst=(
                None
                if worst is None
                else {"pair": list(worst.pair), "value": worst.value}
            ),
        )
        log_event(
            conn,
            "learning.correlation_audit_recorded",
            run_id=run_id,
            stage_id=stage_id,
            asset_id=asset_id,
            channel_id=channel_id,
            items=audit.items,
            passed=audit.passed,
            offenders=len(audit.offenders),
            unmeasurable=len(audit.unmeasurable),
            summary=audit.describe(),
        )

    return record


def _rollback_health(conn: Any, run_id: int) -> dict[str, Any]:
    """
    REQ-023's health metric, REPORTED. The one of 06-REVIEW WR-02's five that
    was a wiring rather than a design.

    `rollback_rate` had no production caller, so "rollback frequency is logged
    as a health metric" was satisfied by a function nothing ran. It is wired
    HERE and only here because this is the stage that promotes, and it is safe
    to wire for a reason worth stating: **nothing branches on this number.** It
    is computed after every decision in this body has already been made and it
    goes into `output_json` and nowhere else, so wiring it cannot change an
    outcome -- which is exactly why it did not need the design work the other
    four do.

    THE WINDOW IS READ, NOT CHOSEN. It opens at the previous learning run's
    `started_at` -- or at this run's own, when there is no previous one -- so
    the figure answers "since the last time this pipeline made governance
    decisions". No new constant: a fixed 30 or 90 days here would be a number
    nothing in this project sources, which is the move the evidence discipline
    forbids.

    IT CLOSES ON THE DATABASE'S CLOCK, NOT ON THIS RUN'S `_now()`, and that is
    not a detail. `events.ts` is written by `log_event` on the DB clock, and
    `pipeline_runs.started_at` is too, so both ends of this window have to come
    from the same frame as the rows being counted. Closing it at the run's
    logical `now` -- captured at the top of `run_promotion`, before
    `promote_challenger` wrote anything -- would exclude the promotions THIS RUN
    JUST MADE from the very metric reporting on them, permanently, by one
    window. The fixed-clock test fixtures make that visible; production would
    have hidden it behind a few milliseconds.

    An empty window records `RollbackRateUnmeasurable` rather than a comforting
    0.0: zero promotions is the absence of a denominator, and REQ-023's own
    warning is that near-zero reads as health when it can equally mean the bar
    is too high to ever learn.

    PORTFOLIO-WIDE, and said so. `rollback_rate` reads `events` by category and
    timestamp with no asset predicate, while this stage is per-asset (IN-02's
    mismatch). Recording the scope is the difference between a figure a later
    reader can use and one they will misattribute to this asset.
    """
    row = conn.execute(
        "SELECT started_at FROM pipeline_runs "
        " WHERE pipeline_type = %s AND id < %s "
        " ORDER BY id DESC LIMIT 1",
        (PIPELINE_TYPE, run_id),
    ).fetchone()
    if row is None or row[0] is None:
        row = conn.execute(
            "SELECT started_at FROM pipeline_runs WHERE id = %s", (run_id,)
        ).fetchone()
    since = row[0]
    if since.tzinfo is None:
        since = since.replace(tzinfo=dt.timezone.utc)

    record: dict[str, Any] = {
        "window_start": since.isoformat(),
        "window_source": (
            "opens at the previous learning run's started_at (this run's, if "
            "there is no previous one) and closes on the database clock, the "
            "same frame events.ts is written in"
        ),
        "scope": (
            "PORTFOLIO-WIDE, not this asset. `rollback_rate` reads `events` by "
            "category and timestamp with no asset predicate, and this stage is "
            "per-asset."
        ),
        "nothing_branches_on_this": (
            "reported only; no code path in this repository reads it back"
        ),
    }
    try:
        # `until` is left to `rollback_rate`'s own default -- the wall clock --
        # for the reason in the docstring: it must sit in the same frame as
        # `events.ts`.
        health = rollback_rate(conn, since=since)
    except RollbackRateUnmeasurable as refusal:
        record["measurable"] = False
        record["detail"] = str(refusal)
        return record
    record.update(
        measurable=True,
        window_end=health.window_end.isoformat(),
        promotions=health.promotions,
        rollbacks=health.rollbacks,
        demotions=health.demotions,
        rate=health.rate,
        reading=(
            "REQ-023 reads this in the direction that inverts the obvious "
            "intuition: near-zero is not health, it can equally mean the bar is "
            "too high to ever learn."
        ),
    )
    return record


PIPELINES[PIPELINE_TYPE] = list(STAGE_NAMES)
STAGE_REGISTRY[STAGE_SCORING] = run_scoring
STAGE_REGISTRY[STAGE_POSTERIORS] = run_posteriors
STAGE_REGISTRY[STAGE_STEPCHECK] = run_stepcheck
STAGE_REGISTRY[STAGE_PROMOTION] = run_promotion
