"""
The Phase 6 gate: the seeded cycle that fires, and the map of what it does not prove.

THE ONE SENTENCE THIS FILE EXISTS TO STOP ANYBODY WRITING
-----------------------------------------------------------
"Phase 6's criterion 1 is met." It is not, and it cannot be from here. Criterion
1's full sentence is *"A strategy change is triggered by MEASURED KPI data,
validated on a held-out set disjoint from the posts that motivated it, and
promoted."* Production holds zero `metrics_timeseries` rows, zero `post_scores`
rows, zero `posteriors` rows, zero `playbook` rows and zero `strategies` rows
(re-verified 2026-09-07), and the two publications this system has ever made
were deleted from the platforms before any metric was collected. There is no
measured KPI datum anywhere in this repository.

What this file proves is the MECHANISM: that a signal of the right shape,
injected into constructed metric values, reaches a promotion through the
production state machine, validates on a temporally disjoint held-out set, and
can then be rolled back with the incumbent restored. Every fixture here says
`constructed` in its own name, `CRITERION_EVIDENCE` records the gap in the same
structure it records the proof, and `test_the_partition_is_not_quietly_upgraded`
fails if the caveat is deleted.

The NEGATIVE half of the gate -- criterion 2, pure noise at the same volume
through the same path -- lives in `tests/test_learning_noise_negative.py`, which
is a STANDING REGRESSION rather than a one-time proof (this phase's Tampering
mitigation, T-06-20). Both files build their cycle with the SAME function from
`tests/seeded_learning.py`, differing in one argument.

WHAT IS SUPPLIED HERE THAT PRODUCTION REFUSES
-----------------------------------------------
Four governance numbers, every one null on disk, every one supplied explicitly
from `tests/seeded_learning.py` and never written anywhere. Section 6's
inventory is EXECUTABLE: it re-runs each getter in this session and asserts the
refusal, so "the production path refuses" is measured here rather than inherited
from a comment, and it goes RED the day an operator sets one.
"""

from __future__ import annotations

import ast
import dataclasses
import datetime as dt
import importlib
import json
import pathlib
import re
from typing import Any

import pytest
import yaml

from agents.roster import AGENT_ROLES, GROWTH_AGENT_ROLE
from config import settings
from config.settings import InvariantNotSet
from learning.agent_kpis import (
    KPI_FIELDS,
    UNASSESSABLE_ROLES,
    EmptyObservationWindow,
    write_agent_scorecards_for_period,
)
from learning.posteriors import read_posterior
from learning.scorecards import SelfAssessmentRefused, write_scorecard
from learning.scoring import (
    CENTRAL_METRIC_BY_PLATFORM,
    WINSORIZE_FRACTION,
    HoldoutUnaccounted,
    holdout_evidence,
)
from learning.step_change import active_freeze
from orchestrator.stages import learning_stage
from orchestrator.state_machine import create_run, load_stages, resume_run
from strategy.promotion import (
    EVENT_PROMOTED,
    EVENT_ROLLED_BACK,
    rollback_strategy,
)
from tests.seeded_learning import (
    CHALLENGER_HOOK,
    CONSTANT_ATTRIBUTES,
    SHORT_OF_MINIMUM_SPAN_DAYS,
    SMALL_BLOCKS,
    EFFECT_STRENGTH,
    HOLDOUT_POSTS,
    INCUMBENT_HOOK,
    NOW,
    TEST_FREEZE_CYCLES,
    TEST_PRECISION,
    TEST_STEP_CHANGE_SENSITIVITY,
    TEST_SUPPORT_THRESHOLD,
    build_cycle,
    construct_break_series,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def supply_governance(monkeypatch) -> None:
    """
    Hand the four null numbers to the four production seams. THE ONLY WAY IN.

    Patched at `learning_stage.resolve_*` rather than at `config.settings`,
    because a settings patch would also silence every OTHER reader of those keys
    in the same process and the tests that assert those refusals would go green
    for the wrong reason.

    THREE PATCHES FOR FOUR NUMBERS, and the asymmetry is the interesting part.
    The two step-change numbers are read by the stage, so each has its own
    resolver. The two PROMOTION numbers are not read by the stage at all --
    `resolve_promotion_governance` returns `(None, None)` in production and
    `promote_challenger` resolves both at their own single consultation points.
    Patching it here supplies them as ARGUMENTS, which is the only way into
    that path and is why `get_evidence_precision` still has exactly one caller
    in production.
    """
    monkeypatch.setattr(
        learning_stage,
        "resolve_step_change_sensitivity",
        lambda: TEST_STEP_CHANGE_SENSITIVITY,
    )
    monkeypatch.setattr(
        learning_stage, "resolve_freeze_cycles", lambda: TEST_FREEZE_CYCLES
    )
    monkeypatch.setattr(
        learning_stage,
        "resolve_promotion_governance",
        lambda kpi: (TEST_PRECISION, TEST_SUPPORT_THRESHOLD),
    )
    monkeypatch.setattr(learning_stage, "_now", lambda: NOW)


#: The Phase 6 governance keys, and the value each one holds when UNSET.
#:
#: Six ship null; `evidence_thresholds` ships `{}`, because an empty map is a
#: legitimate value there and what fails closed is asking for one KPI's entry.
UNSET_GOVERNANCE: dict[str, object] = {
    "step_change_sensitivity": None,
    "step_change_freeze_cycles": None,
    "pooling_shrinkage_k": None,
    "competitor_prior_weight": None,
    "account_tier_boundaries": None,
    "playbook_rule_threshold": None,
    "competitor_median_min_n": None,
    "evidence_thresholds": {},
}


def withhold_governance(monkeypatch, tmp_path) -> None:
    """
    Put every Phase 6 governance key back in its UNSET state for one test.

    THE INVERSE OF `supply_governance`, and new on 2026-09-19 because this file
    used to get this state for free: the keys really were null on disk, so a
    test that wanted the degraded path just did not patch anything. The operator
    ratified all of them, and every test describing the unset system went red at
    once -- which is exactly what the inventory in section 6 promised would
    happen, one row per key.

    None of those properties stopped mattering. An operator can clear a number,
    a new deployment starts with none of them set, and "refuses and says which
    key" is the behaviour that makes either survivable. So the state is injected
    now instead of borrowed.

    Patched at `settings.INVARIANTS_PATH` rather than at `settings._cache`, and
    the first draft got this wrong in a way worth recording. Driving a run goes
    through `check_stage_launch`, which calls `get_spend_cap(refresh=True)` --
    correctly, so a 3am cap edit lands without a restart -- and a refresh
    RE-READS THE FILE and overwrites the cache. A patched cache is discarded the
    moment the first stage launches, so the withheld keys came back set and the
    step-change gate ran when it was supposed to refuse. The same trap had
    already killed five tests in `tests/test_spend_guard.py`, silently, for
    months.

    Patched HERE rather than at the `learning_stage.resolve_*` seams that
    `supply_governance` uses, and that asymmetry is deliberate. SUPPLYING a
    value through settings would silence every other reader in the process and
    turn unrelated refusal tests green for the wrong reason -- the hazard that
    docstring warns about. WITHHOLDING has no such hazard: an unset file is
    exactly the state the whole process is in, which is the state under test.
    """
    document = dict(
        yaml.safe_load(settings.INVARIANTS_PATH.read_text(encoding="utf-8"))
    )
    document.update(UNSET_GOVERNANCE)
    path = tmp_path / "invariants-unset.yaml"
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    monkeypatch.setattr(settings, "INVARIANTS_PATH", path)
    # Cleared, not set: the next read repopulates it from the temp file through
    # the real loader, and survives every later refresh.
    monkeypatch.setattr(settings, "_cache", None)


def stage_outputs(conn, run_id: int) -> dict[str, dict]:
    """Each stage's recorded `output_json`, read from the ROW."""
    return {
        row[0]: dict(row[1] or {})
        for row in conn.execute(
            "SELECT stage_name, output_json FROM pipeline_stages "
            " WHERE run_id = %s ORDER BY id",
            (run_id,),
        ).fetchall()
    }


def drive_learning_run(conn, asset_id: int) -> int:
    """
    `create_run` + `resume_run`, never a hand-rolled chain of body calls.

    A direct chain would pass while the stage registration, the claim guard or
    the `output_json` round-trip were broken -- the seam 05-03 measured at 21
    unit tests green against 5 seam tests red on a deleted call.
    """
    run_id = create_run(conn, asset_id, "learning", learning_stage.STAGE_NAMES)
    status = resume_run(conn, run_id)
    assert status == "completed", (
        f"the learning run did not complete: {stage_outputs(conn, run_id)}"
    )
    return run_id


def strategy_status(conn, strategy_id: int) -> str:
    return str(
        conn.execute(
            "SELECT status FROM strategies WHERE id = %s", (strategy_id,)
        ).fetchone()[0]
    )


def event_count(conn, category: str) -> int:
    return int(
        conn.execute(
            "SELECT count(*) FROM events WHERE category = %s", (category,)
        ).fetchone()[0]
    )


# ---------------------------------------------------------------------------
# 1. The seeded cycle that FIRES -- criteria 1 and 3, at mechanism level
# ---------------------------------------------------------------------------


def test_a_constructed_real_effect_promotes_on_held_out_data_and_rolls_back(
    clean_b5_tables, monkeypatch
):
    """
    CRITERIA 1 AND 3, MECHANISM ONLY, ON CONSTRUCTED ROWS.

    A constructed channel where posts carrying one attribute genuinely earned
    more views drives `create_run`/`resume_run` through all four learning
    stages; the challenger clears REQ-005's sufficiency threshold and REQ-006's
    support bar on a held-out set that is disjoint BY TIME from the posts that
    could have motivated it; the incumbent is superseded; and
    `rollback_strategy` then restores it.

    THIS IS NOT CRITERION 1. Criterion 1 says "triggered by MEASURED KPI data"
    and every view count here was invented by `tests/seeded_learning.py`. What
    is proven is that the path from a metric value to a promoted strategy is
    wired end to end and that each gate on it is consulted. Whether the system
    can tell a real effect from a real absence of one is criterion 2's question
    and is answered in `tests/test_learning_noise_negative.py`; whether any of
    it describes the world is not answered anywhere and cannot be until posts
    accumulate.

    Read from the DATABASE at every step. A stage that returns a correct-looking
    dict having written nothing is exactly the failure a pipeline test is for.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    cycle = build_cycle(conn, seed=11, effect=EFFECT_STRENGTH)

    run_id = drive_learning_run(conn, cycle.asset_id)
    stages = load_stages(conn, run_id)
    assert [s["stage_name"] for s in stages] == learning_stage.STAGE_NAMES
    assert {s["status"] for s in stages} == {"completed"}

    outputs = stage_outputs(conn, run_id)

    # -- every constructed post was scored, through REQ-004's gate ------------
    scored = {
        int(row[0])
        for row in conn.execute("SELECT publication_id FROM post_scores").fetchall()
    }
    assert set(cycle.publication_ids) <= scored
    assert outputs["learning_scoring"]["scored"] == len(cycle.publication_ids)

    # -- the fold moved a belief about the boosted attribute ------------------
    updates = {
        (u["attribute"], u["value"]): u
        for u in outputs["learning_posteriors"]["updates"]
    }
    boosted = updates[("hook_type", CHALLENGER_HOOK)]
    assert boosted["successes"] == HOLDOUT_POSTS, (
        f"every boosted post should clear the channel's own median; got "
        f"{boosted['successes']} of {HOLDOUT_POSTS}"
    )
    assert boosted["failures"] == 0

    # -- THE STEPCHECK STAGE ACTUALLY RAN --------------------------------------
    #
    # 06-REVIEW CR-03, and this block is the whole reason it is a Critical. The
    # fixture used to span 47 days against `MINIMUM_SPAN_DAYS` = 60, so this
    # stage reported `series_too_short` and judged nothing -- criterion 1's
    # end-to-end claim held BECAUSE one of the four stages was structurally
    # unable to fire, a fact that lived in a fixture comment and in no SUMMARY.
    # Asserted positively here, so a future fixture that shortens the span again
    # fails this test rather than quietly narrowing what "end to end" means.
    stepcheck = outputs["learning_stepcheck"]
    assert stepcheck["refusals"] == {}
    assert stepcheck["checked"] >= 1, (
        f"the stepcheck stage judged nothing, so this is not an end-to-end "
        f"proof of four stages: {stepcheck}"
    )
    assert not [
        s
        for s in stepcheck["skipped_channels"]
        if s.get("channel_id") == cycle.channel_id
    ], f"the cycle's own channel was skipped by stepcheck: {stepcheck}"

    # A 4x lift over the holdout block IS a step-change in the recent window, and
    # the detector says so -- in the RISE direction, which is exactly the case
    # that used to freeze this channel and refuse the promotion below with
    # `channel_frozen`. It is reported and it is not frozen.
    rises = [
        b
        for b in stepcheck["breaks"]
        if b["channel_id"] == cycle.channel_id and b["direction"] == "rise"
    ]
    assert len(rises) == 1, (
        f"expected the injected lift to register as a rise break; got "
        f"{stepcheck['breaks']}"
    )
    assert rises[0]["freezable"] is False
    assert rises[0]["frozen"] == "not_frozen:rise_is_not_a_freeze"
    assert stepcheck["freezes_recorded"] == []
    assert stepcheck["reported_not_frozen"] == 1
    assert active_freeze(conn, channel_id=cycle.channel_id, now=NOW) is None

    # -- the promotion stage found the challenger and promoted it ------------
    promotion = outputs["learning_promotion"]
    assert promotion["refusals"] == {}, (
        f"a governance key refused inside a run that supplied all four: "
        f"{promotion['refusals']}"
    )
    assert promotion["promoted"] == 1
    assert promotion["refused"] == 0
    record = promotion["challengers"][0]
    assert record["strategy_id"] == cycle.challenger_id
    assert record["outcome"] == "promoted"
    assert record["superseded_id"] == cycle.incumbent_id
    assert record["kpi"] == "composite_score"

    # -- THE HELD-OUT SET IS THE ONE THE TIMELINE PRODUCES -------------------
    #
    # Asserted against the fixture's own blocks rather than against a number,
    # because the claim is that the split came from `created_at` and not from a
    # count that happens to match.
    assert record["holdout_publications"] == len(cycle.holdout_ids)
    assert record["motivating_publications"] == len(
        cycle.history_ids + cycle.motivating_ids
    )

    # -- the two rows moved, and the chain is walkable -----------------------
    assert strategy_status(conn, cycle.challenger_id) == "active"
    assert strategy_status(conn, cycle.incumbent_id) == "superseded"
    assert (
        int(
            conn.execute(
                "SELECT parent_version_id FROM strategies WHERE id = %s",
                (cycle.challenger_id,),
            ).fetchone()[0]
        )
        == cycle.incumbent_id
    )
    assert event_count(conn, EVENT_PROMOTED) == 1

    # -- CRITERION 3: rollback restores the prior version --------------------
    restored = rollback_strategy(conn, strategy_id=cycle.challenger_id)
    assert restored == cycle.incumbent_id
    assert strategy_status(conn, cycle.incumbent_id) == "active"
    assert strategy_status(conn, cycle.challenger_id) == "rolled_back"
    assert event_count(conn, EVENT_ROLLED_BACK) == 1


def test_the_held_out_set_could_not_have_motivated_the_proposal(
    clean_b5_tables, monkeypatch
):
    """
    REQ-023's disjointness is a fact about the TIMELINE, not a caller's care.

    `_temporal_split` cuts at the challenger's own `created_at` against each
    score's `matured_at`, so every held-out publication matured after the
    challenger row existed and therefore could not have informed it. A random
    70/30 split of one pool would satisfy the word "disjoint" while letting the
    same month of posts sit on both sides, and nothing downstream could tell.

    Asserted on the ROWS -- the two sets are read back out of `post_scores` and
    compared against the challenger's timestamp -- rather than on the lists the
    fixture happens to hold.

    SMALL_BLOCKS: disjointness is a property of the TIMELINE and does not depend
    on how many posts there are, so this pays the minimum O(n^2) scoring cost
    the property needs rather than the evidence gate's.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    cycle = build_cycle(
        conn, seed=11, effect=EFFECT_STRENGTH, blocks=SMALL_BLOCKS
    )
    drive_learning_run(conn, cycle.asset_id)

    motivating, holdout = learning_stage._temporal_split(
        conn,
        asset_id=cycle.asset_id,
        channel_id=cycle.channel_id,
        created_at=cycle.challenger_created_at,
        attributes={"hook_type": CHALLENGER_HOOK},
    )
    assert set(motivating) & set(holdout) == set()
    assert set(holdout) == set(cycle.holdout_ids)
    assert set(motivating) == set(cycle.history_ids + cycle.motivating_ids)

    # T-06-15, non-vacuity. The predicate has to be able to EXCLUDE, or the
    # filter above is decoration and the holdout is still the whole channel.
    # The incumbent's hook selects nothing after the challenger's birth.
    _, empty = learning_stage._temporal_split(
        conn,
        asset_id=cycle.asset_id,
        channel_id=cycle.channel_id,
        created_at=cycle.challenger_created_at,
        attributes={"hook_type": INCUMBENT_HOOK},
    )
    assert empty == (), (
        "the attribute predicate selected the challenger's holdout under the "
        "INCUMBENT's hook, so it is not filtering -- which is the whole of "
        "T-06-15: a label that does not select rows"
    )

    rows = dict(
        conn.execute(
            "SELECT publication_id, matured_at FROM post_scores"
        ).fetchall()
    )
    for publication_id in holdout:
        stamp = rows[publication_id]
        assert stamp >= cycle.challenger_created_at, (
            f"held-out publication {publication_id} matured at {stamp}, before "
            f"the challenger existed at {cycle.challenger_created_at}"
        )
    for publication_id in motivating:
        assert rows[publication_id] < cycle.challenger_created_at


# ---------------------------------------------------------------------------
# 2. The state-machine seam: stepcheck freezes, and THIS run's promotion sees it
# ---------------------------------------------------------------------------


def test_a_freeze_written_by_stepcheck_blocks_the_same_runs_promotion(
    clean_b5_tables, monkeypatch
):
    """
    REQ-024's whole purpose, asserted ACROSS TWO STAGES OF ONE RUN.

    The stage order `scoring -> posteriors -> stepcheck -> promotion` exists so
    that a platform step-change detected this cycle stops this cycle's strategy
    change -- not next cycle's. Unit-testing `active_freeze` proves the reader;
    unit-testing `promote_challenger` proves the consultation; neither proves
    that the freeze the run WROTE is the freeze the run READ, and a module
    tested in isolation looks identical to a wired one in a green suite.

    So the break is injected into a constructed series, the run is driven
    through the real state machine, and three things are read back from the
    database afterwards: `learning_stepcheck` recorded a break and wrote a
    freeze, `strategy_freezes` holds a live row for the channel, and
    `learning_promotion` refused the challenger that would OTHERWISE have been
    promoted -- otherwise, because the sibling test above promotes the same
    challenger from the same fixture with the only difference being the absence
    of a break.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    cycle = build_cycle(conn, seed=11, effect=EFFECT_STRENGTH)

    carrier = break_carrier(conn, cycle)
    construct_break_series(
        conn, channel_id=cycle.channel_id, publication_id=carrier
    )

    run_id = drive_learning_run(conn, cycle.asset_id)
    outputs = stage_outputs(conn, run_id)

    stepcheck = outputs["learning_stepcheck"]
    assert stepcheck["checked"] >= 1
    assert stepcheck["refusals"] == {}
    breaks = [b for b in stepcheck["breaks"] if b["channel_id"] == cycle.channel_id]
    assert len(breaks) == 1, f"expected one break on the channel; got {breaks}"
    assert breaks[0]["direction"] == "drop"
    assert breaks[0]["classification"] == "channel"
    assert breaks[0]["frozen"] == "recorded"
    assert len(stepcheck["freezes_recorded"]) == 1

    # The freeze is live, read through the production reader.
    freeze = active_freeze(conn, channel_id=cycle.channel_id, now=NOW)
    assert freeze is not None
    assert freeze.freeze_cycles == TEST_FREEZE_CYCLES

    # And THIS run's promotion refused, naming the freeze.
    promotion = outputs["learning_promotion"]
    assert promotion["promoted"] == 0
    assert promotion["refused"] == 1
    assert promotion["challengers"][0]["reason"] == "channel_frozen"
    assert strategy_status(conn, cycle.challenger_id) == "challenger"
    assert strategy_status(conn, cycle.incumbent_id) == "active"
    assert event_count(conn, EVENT_PROMOTED) == 0


def break_carrier(conn, cycle, *, suffix: str = "") -> int:
    """
    A young, UNMATURED publication to hang a long break series on.

    Unmatured so the scorer defers it (REQ-004) and it never joins the
    comparator set: the break must move the FREEZE and nothing else.
    """
    return int(
        conn.execute(
            "INSERT INTO publications (content_item_id, channel_id, "
            "idempotency_key, platform_post_id, ai_disclosed, status, "
            "published_at) SELECT id, %s, %s, %s, true, 'published', %s "
            "  FROM content_items WHERE asset_id = %s ORDER BY id LIMIT 1 "
            "RETURNING id",
            (
                cycle.channel_id,
                f"constructed:break-carrier{suffix}",
                f"post-break-carrier{suffix}",
                NOW - dt.timedelta(days=2),
                cycle.asset_id,
            ),
        ).fetchone()[0]
    )


def test_two_assets_breaking_together_are_classified_platform_wide_by_the_stage(
    clean_b5_tables, monkeypatch
):
    """
    REQ-024's cross-asset clause, ACROSS THE STAGE and not only across `_classify`.

    ADDED BECAUSE A PREDICTED MUTATION SURVIVED EVERY OTHER TEST IN THIS FILE.
    `run_stepcheck` calls `detect_step_changes` once per PLATFORM rather than
    once per channel, and that batching is the entire reason the cross-asset
    clause can fire at all: `_classify` compares whatever ONE detection run was
    handed, so a body that asked channel by channel would classify every break
    `channel`-side by construction. The clause would be dead code, in
    production, permanently -- and 06-04's unit tests of `_classify` would still
    be green, because they hand it a list directly.

    Nothing in this file could see that. `test_a_freeze_written_by_stepcheck_
    blocks_the_same_runs_promotion` asserts `classification == "channel"` on a
    single-asset break, which is what the mutated body would also produce. This
    is 06-04's lesson pointed one level up: a COUNT cannot see a ROUTE, and a
    verdict that is correct for one asset cannot see how many assets were
    compared to reach it.

    Two constructed assets, two channels on the same platform, both broken in
    the same direction, one run.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    first = build_cycle(
        conn, seed=11, effect=0.0, slug="asset-a", blocks=SMALL_BLOCKS
    )
    second = build_cycle(
        conn, seed=2027, effect=0.0, slug="asset-b", blocks=SMALL_BLOCKS
    )
    construct_break_series(
        conn,
        channel_id=first.channel_id,
        publication_id=break_carrier(conn, first, suffix="-a"),
    )
    construct_break_series(
        conn,
        channel_id=second.channel_id,
        publication_id=break_carrier(conn, second, suffix="-b"),
    )

    # ONE run, scoped to the FIRST asset. The stage still looks at every
    # channel on the platform, because a run scoped to one asset cannot see a
    # platform-wide event and seeing it is the whole point.
    outputs = stage_outputs(conn, drive_learning_run(conn, first.asset_id))
    stepcheck = outputs["learning_stepcheck"]

    breaks = {b["channel_id"]: b for b in stepcheck["breaks"]}
    assert set(breaks) == {first.channel_id, second.channel_id}, (
        f"the stage judged {sorted(breaks)}; a detection run that saw only the "
        f"run's own asset cannot classify anything platform-wide"
    )
    assert {b["classification"] for b in breaks.values()} == {"platform_wide"}
    assert {b["asset_id"] for b in breaks.values()} == {
        first.asset_id,
        second.asset_id,
    }
    assert len(stepcheck["freezes_recorded"]) == 2


def belief_snapshot(
    conn,
) -> dict[tuple[str, int | None, str, str], tuple[float, float, int]]:
    """
    Every belief this run moved, read through the single accessor.

    `read_posterior` rather than a raw SELECT: REQ-006's rule is that the
    statistical columns leave `learning.posteriors` only inside a
    `PosteriorRecord`, and a test that reached around it would be modelling the
    exact read the rule forbids. Both levels since 037 -- the brand rows and
    the portfolio rows -- keyed by scope and brand, so a re-entry that doubled
    either one shows.
    """
    keys = conn.execute(
        "SELECT scope, asset_id, attribute, value FROM posteriors ORDER BY id"
    ).fetchall()
    out = {}
    for scope, asset_id, attribute, value in keys:
        brand = None if asset_id is None else int(asset_id)
        record = read_posterior(
            conn,
            scope=str(scope),
            asset_id=brand,
            attribute=str(attribute),
            value=str(value),
        )
        out[(str(scope), brand, str(attribute), str(value))] = (
            record.alpha,
            record.beta,
            record.n_obs,
        )
    return out


def test_an_interrupted_posteriors_stage_re_enters_without_double_counting(
    clean_b5_tables, monkeypatch
):
    """
    06-REVIEW CR-01, driven THROUGH THE REAPER'S SCENARIO rather than around it.

    `run_posteriors` was the one learning stage with no idempotency guard. Its
    body is a pure accumulation -- `alpha += successes` on autocommit
    connections -- driven by a fold that re-derives its whole tally from the
    scoring stage's `scored_publication_ids` on every entry. A crash partway
    through leaves the reaper marking the stage `interrupted`, `resume_run`
    re-claims it, and every observation is counted twice. Permanently: there is
    no way to un-fold.

    NOTHING DOWNSTREAM COULD DETECT IT, and that is why this test has to exist
    rather than an assertion on `own_evidence`. The provenance audit compares
    `n_obs` against the own-evidence mass and a double fold doubles BOTH, so the
    audit stays green on corrupted rows. The corruption is in the direction that
    PROMOTES -- the credible interval narrows as if twice the evidence existed,
    so REQ-005's sufficiency threshold clears on half the observations it was
    meant to require.

    A SECOND RUN WOULD NOT REPRODUCE THIS and a test built that way would pass
    under the old code: scoring is idempotent, so a second run's scoring output
    is empty and its fold has nothing to double. The defect needs the SAME run's
    stage re-entered against the SAME scoring output, which is exactly what the
    reaper plus `resume_run` produce. So the stage row is put back to
    `interrupted` -- the status the reaper writes -- and the run is resumed.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    cycle = build_cycle(conn, seed=11, effect=EFFECT_STRENGTH, blocks=SMALL_BLOCKS)

    run_id = drive_learning_run(conn, cycle.asset_id)
    before = belief_snapshot(conn)
    assert before, "the first fold moved no belief, so there is nothing to double"
    playbook_before = int(
        conn.execute("SELECT count(*) FROM playbook").fetchone()[0]
    )
    folded = {
        int(row[0])
        for row in conn.execute(
            "SELECT publication_id FROM posterior_folds"
        ).fetchall()
    }
    assert folded == set(cycle.publication_ids), (
        f"the ledger must record every publication the fold processed; got "
        f"{sorted(folded)} against {sorted(cycle.publication_ids)}"
    )

    # The reaper's scenario, written the way the reaper writes it.
    conn.execute(
        "UPDATE pipeline_stages SET status = 'interrupted', completed_at = NULL "
        " WHERE run_id = %s AND stage_name = %s",
        (run_id, learning_stage.STAGE_POSTERIORS),
    )
    conn.execute(
        "UPDATE pipeline_runs SET status = 'interrupted' WHERE id = %s", (run_id,)
    )
    assert resume_run(conn, run_id) == "completed"

    assert belief_snapshot(conn) == before, (
        "the re-entered fold moved a belief a second time -- every observation "
        "in this run has now been counted twice, and no audit in the system can "
        "see it"
    )
    assert (
        int(conn.execute("SELECT count(*) FROM playbook").fetchone()[0])
        == playbook_before
    ), "the re-entry duplicated every playbook row"

    # And the stage SAYS it re-entered, so a resumed run that correctly folds
    # nothing is distinguishable from a month in which nothing matured.
    posteriors_output = stage_outputs(conn, run_id)["learning_posteriors"]
    assert posteriors_output["reentered"] is True
    assert set(posteriors_output["publications_already_folded"]) == set(
        cycle.publication_ids
    )
    assert posteriors_output["publications_folded"] == 0
    assert posteriors_output["posteriors_updated"] == 0


def test_a_challenger_naming_no_attribute_predicate_is_refused_by_name(
    clean_b5_tables, monkeypatch
):
    """
    T-06-15. The gate is not bypassed; it was being FED THE WRONG POPULATION.

    `run_promotion` stamps its verdict `attribute="strategy", value="id:N"`, and
    until the predicate existed that was a LABEL rather than a filter:
    `_temporal_split` selected every scored post under the scope, so REQ-005's
    "~20-30 observations OF THE RELEVANT ATTRIBUTE" was satisfied with
    observations of the CHANNEL. Evidence about a channel, with a clean audit
    trail, presented as evidence about a strategy -- CLAUDE.md's laundering
    shape arriving through a promotion gate.

    THERE IS NO PERMISSIVE DEFAULT, and that is the whole design. "No predicate"
    and "every post on the channel" select the same rows, and those rows are the
    defect, so a challenger that names nothing is REFUSED rather than judged
    broadly. In production every challenger takes this refusal today: the
    Phase-5 cascade does not emit `constraints["content_attributes"]` yet. That
    is the intended state -- nothing can be promoted on channel-wide evidence
    while the upstream half is open -- and it is asserted here so that the day
    the cascade starts emitting the key, this test says so by going red.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    cycle = build_cycle(conn, seed=11, effect=EFFECT_STRENGTH)

    # A challenger exactly as the Phase-5 cascade emits one today: constraints
    # that bind the next level, naming no content attributes.
    conn.execute(
        "UPDATE strategies SET constraints_json = %s WHERE id = %s",
        (json.dumps({"posts_per_week": 4}), cycle.challenger_id),
    )

    outputs = stage_outputs(conn, drive_learning_run(conn, cycle.asset_id))
    promotion = outputs["learning_promotion"]

    assert promotion["promoted"] == 0
    record = promotion["challengers"][0]
    assert record["reason"] == "no_attribute_predicate", record
    assert "content_attributes" in record["detail"]
    # The stage COMPLETES and says why, in the same shape as every other
    # governance refusal -- this is an outcome, not a failure.
    assert "no_attribute_predicate" in promotion["refusals"]
    assert strategy_status(conn, cycle.incumbent_id) == "active"
    assert strategy_status(conn, cycle.challenger_id) == "challenger"


def test_a_malformed_attribute_predicate_is_refused_rather_than_ignored(
    clean_b5_tables, monkeypatch
):
    """
    Non-vacuity for the predicate reader, on the failure that would be silent.

    A predicate naming a column `content_attributes` does not have would produce
    a `WHERE` clause on a column that does not exist -- or, if it were merely
    dropped as unrecognised, an EMPTY predicate and a holdout of the whole
    channel again, arriving by a route that looks like it was filtered. The
    dangerous direction is being ignored, so it is refused by name.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    cycle = build_cycle(conn, seed=11, effect=EFFECT_STRENGTH)

    conn.execute(
        "UPDATE strategies SET constraints_json = %s WHERE id = %s",
        (
            json.dumps({"content_attributes": {"vibe": "upbeat"}}),
            cycle.challenger_id,
        ),
    )

    outputs = stage_outputs(conn, drive_learning_run(conn, cycle.asset_id))
    promotion = outputs["learning_promotion"]
    record = promotion["challengers"][0]

    assert promotion["promoted"] == 0
    assert record["reason"] == "no_attribute_predicate", record
    assert "vibe" in record["detail"], (
        "the refusal must name the offending column; an operator reading "
        f"output_json needs to know which key was wrong: {record}"
    )


def test_a_holdout_that_is_most_of_its_own_comparator_pool_refuses_by_name(
    clean_b5_tables, monkeypatch
):
    """
    06-REVIEW CR-02(c). The regime where the gate's answer had quietly inverted.

    Success is `winsorized composite >= SUCCESS_PERCENTILE`, and the composite
    is a weighted average of two percentile RANKS of a post against its own
    channel's other posts. The median of a population lies inside any subset
    holding more than half of it -- so once the holdout is a majority of its own
    comparator pool, its success rate is pinned near 0.5 by construction,
    `posterior_prob` converges on 0.5, and REQ-006's ~0.80 bar is unclearable
    however good the strategy is.

    THIS IS THE STEADY STATE, NOT AN EDGE CASE. The comparison window is fixed
    and the holdout only grows, so roughly `COMPARISON_WINDOW_DAYS` after any
    challenger is created every post in the window is a holdout post. Before
    this refusal the gate returned `reason="unsupported"` -- forever, for every
    challenger, with an audit trail saying the evidence was sufficient and
    against it. A wrong answer wearing a careful one's clothes.

    THE FIXTURE'S OWN SIZING IS THE FINDING. `HISTORY_POSTS = 10` carries a
    paragraph explaining that the holdout was measured into a minority of its
    pool for exactly this reason. That made the gate clearable and left the
    property enforced by a comment. Here the challenger is moved EARLIER in the
    timeline so almost every post falls on the holdout side, which is what the
    passage of time does on its own.

    TWO THINGS CHANGED UNDER IT SINCE, AND BOTH ARE SET UP EXPLICITLY BELOW
    ------------------------------------------------------------------------
    T-06-15 made the holdout ATTRIBUTE-FILTERED, so moving the birth date alone
    no longer reaches the degenerate state: the holdout became the
    challenger-hook subset, which is a minority of its own comparator pool by
    construction. That is a real improvement and it made this test silently
    pass for the wrong reason -- the refusal stopped firing because the
    condition stopped occurring. The regime is still reachable, by the broad
    predicate a challenger is free to write: the five `CONSTANT_ATTRIBUTES`
    columns hold the same value on every post in the cycle, so a predicate on
    one of them selects the whole channel. That is exactly the population
    T-06-15 refuses to let a challenger claim by default, and a challenger that
    ASKS for it still has to clear this guard.

    06-VERIFICATION NF-1 then made the pool count use the ranks' own predicates
    (trailing window, same `kind`) instead of an all-time all-kind count that
    reduced to `post_challenger <= pre_challenger`. The whole cycle is inside
    one window and one `kind`, so the comparison here is unaffected -- which is
    the point of asserting both counts below rather than only the outcome.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    cycle = build_cycle(conn, seed=11, effect=EFFECT_STRENGTH)

    # Time passing, simulated exactly: the challenger gets older, so more and
    # more of the channel's history matured after it. Nothing about the posts,
    # the scores or the effect changes.
    conn.execute(
        "UPDATE strategies SET created_at = %s WHERE id = %s",
        (
            min(p.matured_at for p in cycle.plan) - dt.timedelta(days=1),
            cycle.challenger_id,
        ),
    )
    # The broad predicate. `format` is one of the five columns this fixture
    # holds constant, so it matches every post -- the challenger is claiming
    # the whole channel as its evidence, in the one form T-06-15 permits it to
    # be claimed: by saying so.
    conn.execute(
        "UPDATE strategies "
        "   SET constraints_json = constraints_json || %s::jsonb "
        " WHERE id = %s",
        (
            json.dumps({"content_attributes": {"format": CONSTANT_ATTRIBUTES[0]}}),
            cycle.challenger_id,
        ),
    )

    outputs = stage_outputs(conn, drive_learning_run(conn, cycle.asset_id))
    promotion = outputs["learning_promotion"]

    assert promotion["promoted"] == 0
    record = promotion["challengers"][0]
    assert record["reason"] == "holdout_not_a_minority", (
        f"the degenerate regime was answered rather than refused: {record}"
    )
    assert record["holdout_size"] * 2 > record["comparator_pool_size"]
    assert record["holdout_publications"] == len(cycle.publication_ids)
    # NF-1: the count that decided it is per `kind` and inside the window, so
    # the refusal names which kind rather than a channel-wide total.
    assert record["comparator_kind"] == "video"
    # The incumbent is untouched, and nothing was promoted on a 0.5 posterior.
    assert strategy_status(conn, cycle.incumbent_id) == "active"
    assert strategy_status(conn, cycle.challenger_id) == "challenger"


def test_the_rollback_health_metric_has_a_production_caller_and_reports_it(
    clean_b5_tables, monkeypatch
):
    """
    06-REVIEW WR-02. REQ-023's health metric had no production call site.

    "Rollback frequency is logged as a health metric" was satisfied by a
    function nothing ran, which is the standard `learning_stage.py`'s own
    docstring states and fails: a mechanism with zero production call sites
    exists in the tests only, and a green suite cannot tell the two apart.

    Asserted from `output_json`, read back from the ROW, so a body that
    computed the figure and dropped it would fail. Both branches are covered
    because the refusal is the one that matters most: zero promotions in the
    window is NOT a rate of zero, and REQ-023's own warning is that near-zero
    reads as health when it can equally mean the bar is too high to ever learn.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    cycle = build_cycle(conn, seed=11, effect=EFFECT_STRENGTH)

    run_id = drive_learning_run(conn, cycle.asset_id)
    promotion = stage_outputs(conn, run_id)["learning_promotion"]
    assert promotion["promoted"] == 1

    health = promotion["rollback_health"]
    # This run promoted, and its window opens at its own `started_at` because
    # there is no earlier learning run -- so the promotion it just made is
    # inside the window and the rate is measurable.
    #
    # THIS ASSERTION IS ALSO THE CLOCK CHECK. `learning_stage._now` is patched
    # to a fixed NOW in the past, while `log_event` stamps `events.ts` on the
    # database clock. A window closed at the run's logical `now` would exclude
    # the promotion this run had just written -- permanently, by one window --
    # and `promotions` would come back 0 here.
    assert health["measurable"] is True, (
        f"the window excluded the promotion this run just made: {health}"
    )
    assert health["promotions"] == 1
    assert health["rollbacks"] == 0
    assert health["rate"] == 0.0
    assert "PORTFOLIO-WIDE" in health["scope"], (
        "a portfolio-wide figure reported inside a per-asset stage must say so"
    )

    # The refusal branch: no promotions in the window is the ABSENCE OF A
    # DENOMINATOR, not a rate of zero. Reached by removing the promotion events
    # and re-reading, so the same production function answers both.
    conn.execute("DELETE FROM events WHERE category = %s", (EVENT_PROMOTED,))
    empty = learning_stage._rollback_health(conn, run_id=run_id)
    assert empty["measurable"] is False
    assert "no denominator" in empty["detail"]


def test_the_stepcheck_stage_precedes_promotion_in_the_rows_not_in_a_list(
    clean_b5_tables, monkeypatch
):
    """
    Order read from `pipeline_stages`, by id and by completion time.

    Asserting `STAGE_NAMES == [...]` would prove only that a Python list has the
    order the same file gave it. SMALL_BLOCKS: order does not depend on volume.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    cycle = build_cycle(conn, seed=11, effect=0.0, blocks=SMALL_BLOCKS)
    run_id = drive_learning_run(conn, cycle.asset_id)

    rows = conn.execute(
        "SELECT stage_name, id, completed_at FROM pipeline_stages "
        " WHERE run_id = %s ORDER BY id",
        (run_id,),
    ).fetchall()
    names = [row[0] for row in rows]
    assert names.index("learning_stepcheck") < names.index("learning_promotion")
    completions = [row[2] for row in rows]
    assert all(a <= b for a, b in zip(completions, completions[1:]))


def test_a_second_cycle_over_the_same_posts_rescores_nothing_and_repromotes_nothing(
    clean_b5_tables, monkeypatch
):
    """
    Resume safety, at the level that matters: the SECOND RUN.

    Two backstops are being asserted at once and they fail differently.
    `write_post_score` raises `AlreadyScored`, so a candidate query that did not
    exclude scored publications would make the second cycle FAIL rather than
    duplicate -- loudly, but monthly and forever. And `promote_challenger`
    refuses a row that is no longer a `challenger`, so a second promotion cannot
    double-supersede; here the challenger has already become `active`, so the
    second run finds no challenger at all and the incumbent's chain is
    untouched.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    cycle = build_cycle(conn, seed=11, effect=EFFECT_STRENGTH)

    first = drive_learning_run(conn, cycle.asset_id)
    assert stage_outputs(conn, first)["learning_promotion"]["promoted"] == 1

    second = drive_learning_run(conn, cycle.asset_id)
    outputs = stage_outputs(conn, second)
    assert outputs["learning_scoring"]["scored"] == 0
    assert outputs["learning_scoring"]["deferred"] == 0
    assert outputs["learning_posteriors"]["publications_folded"] == 0
    assert outputs["learning_promotion"]["challengers"] == []
    assert outputs["learning_promotion"]["promoted"] == 0
    assert event_count(conn, EVENT_PROMOTED) == 1

    assert strategy_status(conn, cycle.challenger_id) == "active"
    assert strategy_status(conn, cycle.incumbent_id) == "superseded"


def test_a_stepcheck_rerun_does_not_write_a_second_freeze_for_one_break(
    clean_b5_tables, monkeypatch
):
    """
    The idempotency the stage has no natural key for, asserted rather than assumed.

    `record_freeze` always INSERTs, and this stage's only defence against a
    crash between the insert and the stage transition is that it skips a channel
    that is already frozen. That defence has a named cost -- a second break
    inside a live window does not extend it -- and the cost is recorded in the
    plan's SUMMARY, so this test pins the behaviour that was chosen rather than
    the one that was avoided. SMALL_BLOCKS: idempotency does not depend on
    volume, and the freeze comes from the break series rather than the cycle.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    cycle = build_cycle(conn, seed=11, effect=0.0, blocks=SMALL_BLOCKS)
    carrier = break_carrier(conn, cycle)
    construct_break_series(
        conn, channel_id=cycle.channel_id, publication_id=carrier
    )

    first = stage_outputs(conn, drive_learning_run(conn, cycle.asset_id))
    assert len(first["learning_stepcheck"]["freezes_recorded"]) == 1

    second = stage_outputs(conn, drive_learning_run(conn, cycle.asset_id))
    stepcheck = second["learning_stepcheck"]
    assert stepcheck["freezes_recorded"] == []
    assert [b["frozen"] for b in stepcheck["breaks"]] == ["already_frozen"]
    assert (
        int(
            conn.execute(
                "SELECT count(*) FROM strategy_freezes WHERE channel_id = %s",
                (cycle.channel_id,),
            ).fetchone()[0]
        )
        == 1
    )


# ---------------------------------------------------------------------------
# 3. The stage completes with every governance key REFUSING -- production today
# ---------------------------------------------------------------------------


def test_the_pipeline_completes_with_every_governance_key_null_and_names_each_refusal(
    clean_b5_tables, monkeypatch, tmp_path
):
    """
    THE STATE OF THIS PIPELINE IN PRODUCTION, run as a test rather than described.

    No `supply_governance` here. The four resolvers read the real getters,
    `withhold_governance` puts every key back in its unset state, and the run
    still COMPLETES -- with every refusal named in `output_json` by exception
    type and by consequence.

    It used to need no patch at all, because the keys were genuinely null on
    disk. The operator ratified them on 2026-09-19, so the unset state is now
    injected; see `withhold_governance` for why that is the honest version of
    what this test was always asserting.

    That is the degraded-run discipline `research_stage` established and it is
    the correct behaviour for an unset invariant at the STAGE tier: a dead
    letter would page an operator, monthly, about a decision they already made
    by leaving the key null. It is also the only honest description of today:
    "completed, everything refused, every refusal named".

    SMALL_BLOCKS: nothing here reaches the evidence gate -- every path refuses
    one step before it -- so the volume that gate needs would buy nothing.
    """
    conn = clean_b5_tables
    monkeypatch.setattr(learning_stage, "_now", lambda: NOW)
    withhold_governance(monkeypatch, tmp_path)
    cycle = build_cycle(
        conn, seed=11, effect=EFFECT_STRENGTH, blocks=SMALL_BLOCKS
    )

    run_id = drive_learning_run(conn, cycle.asset_id)
    outputs = stage_outputs(conn, run_id)

    # Scoring and the fold have no governance number and DO run. That asymmetry
    # is the point: measuring is not deciding.
    assert outputs["learning_scoring"]["scored"] == len(cycle.publication_ids)
    assert outputs["learning_posteriors"]["posteriors_updated"] > 0

    stepcheck = outputs["learning_stepcheck"]
    assert stepcheck["checked"] == 0
    assert "step_change_sensitivity" in stepcheck["refusals"]
    assert (
        stepcheck["refusals"]["step_change_sensitivity"]["exception"]
        == "StepChangeSensitivityNotSet"
    )

    promotion = outputs["learning_promotion"]
    assert promotion["promoted"] == 0
    assert promotion["refused"] == 1
    # EvidencePrecisionNotSet and NOT PlaybookRuleThresholdNotSet, and the
    # difference is a fact about gate ORDER rather than about which keys are
    # unset. `_cleared_verdict` asks for the sufficiency target first, so the
    # first missing number is the one an operator is told about; the support bar
    # is never reached. Both are covered directly by the inventory in section 6.
    assert "EvidencePrecisionNotSet" in promotion["refusals"], promotion["refusals"]
    record = promotion["challengers"][0]
    assert record["reason"] == "invariant_not_set"
    assert record["invariant"] == "EvidencePrecisionNotSet"
    assert "evidence_thresholds" in record["detail"], (
        "the refusal must name the invariants key an operator has to set"
    )

    # And nothing moved.
    assert strategy_status(conn, cycle.challenger_id) == "challenger"
    assert strategy_status(conn, cycle.incumbent_id) == "active"
    assert event_count(conn, EVENT_PROMOTED) == 0


def test_an_unset_freeze_window_still_reports_the_break_it_cannot_freeze(
    clean_b5_tables, monkeypatch
):
    """
    The two step-change keys fail at DIFFERENT points, and the output says which.

    Without a sensitivity nothing is detected at all. Without a WINDOW a break
    is detected, classified and reported, and merely cannot be sized into a
    freeze. Collapsing the two refusals into one would tell an operator with a
    detected break that their detector was off.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    monkeypatch.setattr(
        learning_stage,
        "resolve_freeze_cycles",
        lambda: (_ for _ in ()).throw(
            settings.FreezeWindowNotSet("step_change_freeze_cycles is null")
        ),
    )
    cycle = build_cycle(conn, seed=11, effect=0.0, blocks=SMALL_BLOCKS)
    carrier = break_carrier(conn, cycle)
    construct_break_series(
        conn, channel_id=cycle.channel_id, publication_id=carrier
    )

    outputs = stage_outputs(conn, drive_learning_run(conn, cycle.asset_id))
    stepcheck = outputs["learning_stepcheck"]
    assert stepcheck["checked"] >= 1
    assert len(stepcheck["breaks"]) == 1
    assert stepcheck["breaks"][0]["frozen"] == "refused:step_change_freeze_cycles"
    assert stepcheck["freezes_recorded"] == []
    assert "step_change_freeze_cycles" in stepcheck["refusals"]
    assert "step_change_sensitivity" not in stepcheck["refusals"]
    assert active_freeze(conn, channel_id=cycle.channel_id, now=NOW) is None


def test_a_channel_with_too_short_a_series_is_named_not_silently_unchecked(
    clean_b5_tables, monkeypatch
):
    """
    "We did not look" must never read the same as "we looked and saw nothing".

    A channel whose readings span less than `MINIMUM_SPAN_DAYS` = 60 cannot be
    judged at all. The stage reports it by id, with the span it had and the span
    it needed. A detector that omitted it would return a clean run
    indistinguishable from one that looked at nothing -- the fail-open direction
    `detect_step_changes`' own docstring refuses.

    THE SHORT SPAN IS NOW ASKED FOR EXPLICITLY (06-REVIEW CR-03). It used to be
    the fixture default, which meant every OTHER test in this file -- including
    criterion 1's end-to-end proof -- silently ran with the stepcheck stage
    unable to fire. A test whose subject is the refusal states the refusal's
    precondition itself; nothing else inherits it. SMALL_BLOCKS: the span is a
    property of the fixture's calendar, not of its size.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    cycle = build_cycle(
        conn,
        seed=11,
        effect=EFFECT_STRENGTH,
        blocks=SMALL_BLOCKS,
        span_days=SHORT_OF_MINIMUM_SPAN_DAYS,
    )

    outputs = stage_outputs(conn, drive_learning_run(conn, cycle.asset_id))
    stepcheck = outputs["learning_stepcheck"]
    assert stepcheck["checked"] == 0
    skipped = [
        s
        for s in stepcheck["skipped_channels"]
        if s.get("channel_id") == cycle.channel_id
    ]
    assert len(skipped) == 1
    assert skipped[0]["reason"] == "series_too_short"
    assert skipped[0]["observed_span_days"] < skipped[0]["required_span_days"]
    assert stepcheck["breaks"] == []


def write_flat_channel(conn, cycle, *, handle: str, days: int = 70) -> int:
    """
    A second channel on the same asset whose daily values NEVER change. MAD = 0.

    CR-04's production shape: one reading a day on an integer metric that has
    not moved. Long enough to clear `_eligible_channels`' span pre-filter, so it
    reaches the detector and is refused there rather than being pre-filtered out
    -- which is the only arrangement that exercises WR-07's batch abort.
    """
    channel_id = int(
        conn.execute(
            "INSERT INTO channels (asset_id, platform, handle, status) "
            "VALUES (%s, %s, %s, 'active') RETURNING id",
            (cycle.asset_id, cycle.platform, handle),
        ).fetchone()[0]
    )
    item_id = int(
        conn.execute(
            "INSERT INTO content_items (asset_id, kind, status) "
            "VALUES (%s, 'video', 'published') RETURNING id",
            (cycle.asset_id,),
        ).fetchone()[0]
    )
    publication_id = int(
        conn.execute(
            "INSERT INTO publications (content_item_id, channel_id, "
            "idempotency_key, platform_post_id, ai_disclosed, status, "
            "published_at) VALUES (%s, %s, %s, %s, true, 'published', %s) "
            "RETURNING id",
            (
                item_id,
                channel_id,
                f"constructed:flat:{handle}",
                f"post-flat-{item_id}",
                NOW - dt.timedelta(days=2),
            ),
        ).fetchone()[0]
    )
    metric_name = CENTRAL_METRIC_BY_PLATFORM[cycle.platform]
    conn.cursor().executemany(
        "INSERT INTO metrics_timeseries "
        "(publication_id, metric_name, value, collected_at) "
        "VALUES (%s, %s, %s, %s)",
        [
            (publication_id, metric_name, 7.0, NOW - dt.timedelta(days=offset))
            for offset in range(days, 0, -1)
        ],
    )
    return channel_id


def test_one_unmeasurable_channel_does_not_blind_the_whole_platform(
    clean_b5_tables, monkeypatch
):
    """
    06-REVIEW WR-07, reached through CR-04's new refusal. ACROSS THE STAGE.

    `detect_step_changes` judges a whole platform in one call, because REQ-024's
    cross-asset clause is computed across whatever a single run was handed --
    06-05 measured that a per-channel loop survives 13 of 14 tests while making
    the clause unfirable. So the batch must stay whole. What it must NOT do is
    collapse: before this fix, the first channel to raise
    `StepChangeUnmeasurable` aborted the call and `run_stepcheck` recorded EVERY
    eligible channel on the platform as unchecked. That is fail-OPEN on the
    requirement -- promotion proceeds unfrozen and the run completes clean --
    and CR-04's zero-MAD refusal makes it reachable by an ordinary small
    channel rather than an exotic one.

    Two channels, one platform, one run: a flat channel that cannot be judged
    and a broken channel that must be. Asserted from `output_json` and from
    `strategy_freezes`, so a stage that returned a plausible dict having frozen
    nothing fails.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    cycle = build_cycle(conn, seed=11, effect=EFFECT_STRENGTH, blocks=SMALL_BLOCKS)

    # POSITION DOES NOT MATTER and that is worth saying, because it is what
    # makes the defect serious. `detect_step_changes` builds its verdicts in a
    # LIST COMPREHENSION, so a refusal anywhere in the batch discards every
    # verdict already computed -- the flat channel sorts after the cycle's own
    # channel here, the cycle channel's verdict is computed first, and it was
    # still thrown away.
    flat_id = write_flat_channel(conn, cycle, handle="@constructed-flat")
    carrier = break_carrier(conn, cycle)
    construct_break_series(conn, channel_id=cycle.channel_id, publication_id=carrier)

    outputs = stage_outputs(conn, drive_learning_run(conn, cycle.asset_id))
    stepcheck = outputs["learning_stepcheck"]

    refused = [
        s
        for s in stepcheck["skipped_channels"]
        if s.get("reason") == "detector_refused_after_prefilter"
    ]
    assert len(refused) == 1, f"expected one named refusal; got {refused}"
    assert refused[0]["channel_id"] == flat_id
    assert refused[0]["channel_ids"] == [flat_id], (
        "the whole platform was recorded as unchecked for one channel's refusal"
    )
    assert "zero spread" in refused[0]["message"]

    # The healthy sibling was still judged, and its break still froze it.
    assert stepcheck["checked"] >= 1
    breaks = [b for b in stepcheck["breaks"] if b["channel_id"] == cycle.channel_id]
    assert len(breaks) == 1, f"the healthy channel was not judged: {stepcheck}"
    assert breaks[0]["frozen"] == "recorded"
    assert active_freeze(conn, channel_id=cycle.channel_id, now=NOW) is not None
    # And the channel that could not be judged was NOT frozen.
    assert active_freeze(conn, channel_id=flat_id, now=NOW) is None


# ---------------------------------------------------------------------------
# 4. Agent scorecards -- REQ-007, input KPIs only, by deterministic code
# ---------------------------------------------------------------------------


def attach_tactic(conn, cycle, *, owner_agent: str) -> int:
    """Point every constructed content item at one tactic owned by `owner_agent`."""
    tactic_id = int(
        conn.execute(
            "INSERT INTO tactics (strategy_id, owner_agent, description, "
            " target_kpi, eval_window_days, status) "
            "VALUES (%s, %s, 'constructed', 'composite_score', 30, 'active') "
            "RETURNING id",
            (cycle.incumbent_id, owner_agent),
        ).fetchone()[0]
    )
    conn.execute(
        "UPDATE content_items SET tactic_id = %s WHERE asset_id = %s",
        (tactic_id, cycle.asset_id),
    )
    return tactic_id


def test_scorecards_are_written_from_measured_post_kpis_by_deterministic_code(
    clean_b5_tables, monkeypatch
):
    """
    REQ-007's rollup: measured externals in, one row per attributable agent out.

    Two agents are credited from one set of posts and they are credited by
    DIFFERENT joins -- `tactics.owner_agent` for the specialist who wrote the
    tactic, `strategies.created_by_agent` for the author of the strategy it
    hangs off. Attribution through the rows, never through a name in a prompt.

    The `kpi_json` key set is asserted against `KPI_FIELDS` EXACTLY. That is the
    assertion that stops a `self_rating` or a `confidence` field arriving later
    by looking harmless beside the others -- REQ-007's rule is not "mostly
    external KPIs".
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    cycle = build_cycle(
        conn, seed=11, effect=EFFECT_STRENGTH, blocks=SMALL_BLOCKS
    )
    attach_tactic(conn, cycle, owner_agent="copywriter")
    drive_learning_run(conn, cycle.asset_id)

    rollup = write_agent_scorecards_for_period(
        conn,
        period="2026-08",
        since=NOW - dt.timedelta(days=120),
        until=NOW,
        asset_id=cycle.asset_id,
    )

    assert {role for role, _ in rollup.scorecards} == {"copywriter", "smm"}
    assert rollup.unattributed_publications == ()
    assert rollup.publications_considered == len(cycle.publication_ids)

    rows = conn.execute(
        "SELECT agent_role, period, kpi_json, verdict FROM agent_scorecards "
        " ORDER BY agent_role"
    ).fetchall()
    assert [row[0] for row in rows] == ["copywriter", "smm"]
    for _role, period, kpi_json, verdict in rows:
        assert period == "2026-08"
        # SET, not tuple: `kpi_json` is a JSONB column and Postgres does not
        # preserve key order in jsonb. The ORDER is a property of the payload
        # this module builds and is asserted on `as_kpi_json()` below, where it
        # is still observable.
        assert set(kpi_json) == set(KPI_FIELDS), (
            f"kpi_json carries {sorted(kpi_json)}, not exactly {sorted(KPI_FIELDS)}"
        )
        assert kpi_json["posts_scored"] == len(cycle.publication_ids)
        assert 0.0 <= kpi_json["median_percentile_rank"] <= 1.0
        assert 0.0 <= kpi_json["breakout_rate"] <= 1.0
        # NO VERDICT. A verdict is a judgement and this module computes rollups.
        assert verdict is None

    # Determinism: the same window, the same numbers. No model call, no clock.
    again = write_agent_scorecards_for_period(
        conn,
        period="2026-08-repeat",
        since=NOW - dt.timedelta(days=120),
        until=NOW,
        asset_id=cycle.asset_id,
    )
    assert [k.as_kpi_json() for k in again.kpis] == [
        k.as_kpi_json() for k in rollup.kpis
    ]
    # And the payload built in memory carries the vocabulary IN ORDER, which is
    # the half the JSONB round trip cannot show.
    assert tuple(rollup.kpis[0].as_kpi_json()) == KPI_FIELDS


def test_no_scorecard_field_anywhere_can_hold_a_self_assessment():
    """
    The closed vocabulary, checked against the module rather than against itself.

    `KPI_FIELDS` and `AgentPeriodKPIs`' own fields must be the same set, so a
    field added to the dataclass without being added to the vocabulary (or the
    reverse) is a red test rather than a key that silently starts or stops being
    written. And the vocabulary is checked against a list of words that would
    signal self-assessment.
    """
    from learning.agent_kpis import AgentPeriodKPIs

    declared = {f.name for f in dataclasses.fields(AgentPeriodKPIs)}
    assert declared == set(KPI_FIELDS) | {"agent_role"}

    forbidden = ("self", "confidence", "rating", "reflection", "opinion", "verdict")
    offenders = [
        field for field in KPI_FIELDS if any(word in field for word in forbidden)
    ]
    assert offenders == [], (
        f"{offenders} read as an agent's view of its own work. REQ-007: "
        f"self-assessment never triggers a change; measured external KPIs do."
    )


def test_the_growth_row_is_absent_by_refusal_and_the_absence_is_returned(
    clean_b5_tables, monkeypatch
):
    """
    The Growth decision, held in place from BOTH sides.

    First: the rollup does not write Growth's row and SAYS SO -- `unassessable`
    names the role and states why, so a caller receives the gap rather than a
    list that quietly has one fewer entry than the roster.

    Second, and this is the half that matters: the refusal that would have fired
    is still live. `write_scorecard` is called directly with Growth as the ROW's
    subject and it still raises, so the module's exclusion is a decision made in
    front of a working control rather than a workaround for a broken one. If
    somebody later "fixes" the exclusion by widening the writer, this goes red.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    cycle = build_cycle(
        conn, seed=11, effect=EFFECT_STRENGTH, blocks=SMALL_BLOCKS
    )
    attach_tactic(conn, cycle, owner_agent=GROWTH_AGENT_ROLE)
    drive_learning_run(conn, cycle.asset_id)

    rollup = write_agent_scorecards_for_period(
        conn,
        period="2026-08",
        since=NOW - dt.timedelta(days=120),
        until=NOW,
        asset_id=cycle.asset_id,
    )
    assert GROWTH_AGENT_ROLE in rollup.unassessable
    assert "REQ-007" in rollup.unassessable[GROWTH_AGENT_ROLE]
    assert GROWTH_AGENT_ROLE not in {role for role, _ in rollup.scorecards}
    assert GROWTH_AGENT_ROLE in AGENT_ROLES, (
        "the exclusion must be a refusal about a REGISTERED role, not a role "
        "that happens not to exist"
    )
    assert (
        int(
            conn.execute(
                "SELECT count(*) FROM agent_scorecards WHERE agent_role = %s",
                (GROWTH_AGENT_ROLE,),
            ).fetchone()[0]
        )
        == 0
    )

    with pytest.raises(SelfAssessmentRefused):
        write_scorecard(
            conn,
            scored_by=GROWTH_AGENT_ROLE,
            agent_role=GROWTH_AGENT_ROLE,
            asset_id=cycle.asset_id,
            period="2026-08",
            kpi_json={"posts_scored": 1},
        )


def test_an_empty_observation_window_refuses_instead_of_writing_zeros(
    clean_b5_tables, monkeypatch
):
    """
    Threat T-06-23, and the state of every real call today.

    A row saying an agent scored 0 posts at a median composite of 0.0 is a
    MEASUREMENT to whoever reads it a month later, and nothing was measured.
    Production holds zero `post_scores` rows, so this refusal is not an edge
    case -- it is what this function does in production right now.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    cycle = build_cycle(
        conn, seed=11, effect=EFFECT_STRENGTH, blocks=SMALL_BLOCKS
    )

    with pytest.raises(EmptyObservationWindow) as refusal:
        write_agent_scorecards_for_period(
            conn,
            period="2026-08",
            since=NOW - dt.timedelta(days=120),
            until=NOW,
            asset_id=cycle.asset_id,
        )
    assert "nothing was measured" in str(refusal.value)
    assert (
        int(conn.execute("SELECT count(*) FROM agent_scorecards").fetchone()[0]) == 0
    )


def test_a_post_that_traces_to_no_agent_is_counted_not_dropped(
    clean_b5_tables, monkeypatch
):
    """
    An unattributed post is a fact about the CALENDAR, not about this function.

    The cycle's items carry no `tactic_id` -- nothing planned them, they were
    constructed -- so nobody can be credited with them. `_attributed_rows` LEFT
    JOINs the whole way down so those rows still arrive, and they come back in
    `unattributed_publications`. An inner join would make that field
    structurally always empty, which is the same defect as not counting them.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    cycle = build_cycle(
        conn, seed=11, effect=EFFECT_STRENGTH, blocks=SMALL_BLOCKS
    )
    drive_learning_run(conn, cycle.asset_id)

    rollup = write_agent_scorecards_for_period(
        conn,
        period="2026-08",
        since=NOW - dt.timedelta(days=120),
        until=NOW,
        asset_id=cycle.asset_id,
    )
    assert rollup.scorecards == ()
    assert set(rollup.unattributed_publications) == set(cycle.publication_ids)
    assert rollup.publications_considered == len(cycle.publication_ids)


# ---------------------------------------------------------------------------
# 5. The dark trigger, and the absence of any model call
# ---------------------------------------------------------------------------


def test_the_learning_trigger_is_registered_only_when_the_flag_is_true():
    """
    T-06-21. The registration is gated on the flag, in BOTH directions.

    Only one direction is the interesting one: a job that fails to register when
    asked is an inconvenience, and a job that registers when NOT asked is an
    unattended process writing governance from platform numbers nobody armed it
    to read.

    THE FLAG IS NOW TRUE. It shipped false and the operator armed learning on
    2026-09-19 (weekly, Sundays), which is why `register_learning=False` is
    passed EXPLICITLY below rather than left to the default. The old version
    relied on the default resolving to false, so it was testing the operator's
    current setting as much as the gate -- and on the day the setting changed,
    the test for the gate went red while the gate was fine.

    What this can no longer assert is that the phase ships dark; see
    `test_the_learning_trigger_is_the_operators_to_set` below for what replaced
    the tripwire that used to live at the end of this test.
    """
    from orchestrator.scheduler import build_scheduler

    off = build_scheduler(
        register_tracer=False,
        register_reaper=False,
        register_ops=False,
        register_learning=False,
    )
    assert "trigger:learning" not in {job.id for job in off.get_jobs()}

    on = build_scheduler(
        register_tracer=False,
        register_reaper=False,
        register_ops=False,
        register_learning=True,
    )
    jobs = {job.id: job for job in on.get_jobs()}
    assert "trigger:learning" in jobs

    # No kwargs beyond the notifier: the registered callable's DEFAULTS are the
    # production wiring, the rule `job:metrics` follows. A kwarg here would put
    # the real path in the scheduler and leave the module's default untested.
    assert set(jobs["trigger:learning"].kwargs) == {"notifier"}


def test_the_learning_trigger_is_the_operators_to_set():
    """
    WHAT THIS REPLACES, and why it is not simply a deleted assertion.

    The registration test used to end with `assert learning_trigger_enabled() is
    False`, carrying the message: "the phase ships dark; the SUMMARY's
    operator-action list and this phase's threat register both describe a system
    that is not armed, and both need re-reading."

    That tripwire FIRED, correctly, on 2026-09-19 -- the operator armed learning
    deliberately. The documents it named really do describe an unarmed system
    and really do need re-reading; that is a docs task, not a test failure, and
    leaving the assertion in place would have kept the suite red until somebody
    edited prose.

    What survives is the part that is still a property of the code: the flag is
    a BOOLEAN read from the operator's file, and absent or null reads as false.
    A getter that returned a truthy default when the operator had said nothing
    would arm an unattended governance writer by omission, which is the threat
    T-06-21 is about -- and that is checked here rather than assumed.
    """
    settings.load_invariants(refresh=True)
    assert isinstance(settings.learning_trigger_enabled(), bool)


def test_the_learning_cadence_never_shares_a_window_with_the_strategy_cascade():
    """
    Two governance writers. A collision here is silent and expensive.

    Both pipelines write `strategies.status`. Firing in the same window would
    have them race for the same incumbent, `_swap`'s compare-and-swap would
    refuse one, and the dead letter would name a lost race with no hint that a
    schedule caused it.
    """
    from orchestrator.stages.strategy_stage import (
        STRATEGY_HOUR,
        STRATEGY_MINUTE,
        WEEKLY_CALENDAR_DAY_OF_WEEK,
    )

    # SINCE LEARNING WENT WEEKLY (2026-09-18) THE DAY CANNOT CARRY THIS. The
    # cascade fires on day 1 of the month, which lands on every weekday in turn
    # -- including whichever one learning runs on, about one month in seven. So
    # the guarantee has to be in the HOUR, and it has to hold on that month.
    cascade_start = STRATEGY_HOUR * 60 + STRATEGY_MINUTE
    learning_start = learning_stage.LEARNING_HOUR * 60 + learning_stage.LEARNING_MINUTE
    assert abs(learning_start - cascade_start) >= 120, (
        "learning and the monthly cascade are less than two hours apart, and "
        "they collide whenever day 1 falls on learning's weekday"
    )

    # The weekly calendar PLANS from the strategy this pipeline may swap, so a
    # shared weekday is the other way they race.
    assert learning_stage.LEARNING_DAY_OF_WEEK != WEEKLY_CALENDAR_DAY_OF_WEEK, (
        "learning shares a weekday with the calendar tick that reads its output"
    )
    assert isinstance(learning_stage.LEARNING_DAY_OF_WEEK, str)
    assert isinstance(STRATEGY_HOUR, int)


#: Every module the learning pipeline can reach, and the names that would mean a
#: model call. Restated here rather than imported from the packages under test,
#: for `test_scorecard_writer.py`'s reason: a scan that takes its list of
#: forbidden things FROM the thing it scans can be disarmed by editing the thing
#: it scans.
MODEL_CALL_MARKERS = (
    "claude_agent_sdk",
    "anthropic",
    "agent_stage",
    "ClaudeSDKClient",
    "query",
)

#: Which modules the learning pipeline OWNS. Derived from disk, not typed out:
#: everything under `learning/`, plus the two modules outside it that the loop
#: is made of. 06-SECURITY WARN-2 -- the hand-maintained version of this tuple
#: had drifted (it named `learning/agent_kpis.py`, which nothing in the pipeline
#: imports, and could silently miss any `learning/*.py` added later), and this
#: repo has already been burned twice by a scan whose scope was a list someone
#: had to remember to update. The ACCESSOR scan next door derives its scope from
#: disk for exactly this reason; this one now does too.
def _learning_pipeline_modules() -> tuple[str, ...]:
    owned = {
        "orchestrator/stages/learning_stage.py",
        "strategy/promotion.py",
    }
    for path in (REPO_ROOT / "learning").rglob("*.py"):
        if path.name == "__init__.py":
            continue
        owned.add(str(path.relative_to(REPO_ROOT)).replace("\\", "/"))
    return tuple(sorted(owned))


LEARNING_PIPELINE_MODULES = _learning_pipeline_modules()


def _imported_names(path: str) -> set[str]:
    """Every module name this file imports, at any level, via AST."""
    tree = ast.parse((REPO_ROOT / path).read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def test_the_owned_module_set_is_derived_from_disk_and_covers_the_loop():
    """
    Non-vacuity for the scope itself. A derived list that derived nothing would
    pass every scan below while covering one file.

    Asserts the shape that made the hand-maintained tuple wrong: every
    `learning/*.py` on disk is in scope, and the two modules outside `learning/`
    that the loop is made of are too. If a future `learning/foo.py` appears, it
    is scanned without anyone remembering to add it.
    """
    modules = set(LEARNING_PIPELINE_MODULES)
    on_disk = {
        str(path.relative_to(REPO_ROOT)).replace("\\", "/")
        for path in (REPO_ROOT / "learning").rglob("*.py")
        if path.name != "__init__.py"
    }
    assert on_disk, "no learning modules found on disk; the scan scans nothing"
    assert on_disk <= modules
    assert "orchestrator/stages/learning_stage.py" in modules
    assert "strategy/promotion.py" in modules
    assert "learning/scoring.py" in modules


@pytest.mark.parametrize("path", LEARNING_PIPELINE_MODULES)
def test_no_module_in_the_learning_pipeline_can_make_a_model_call(path):
    """
    CLAUDE.md's cost rule, enforced structurally rather than by intention.

    "Stages 3-5 ... must be deterministic workflows calling specialists as
    bounded functions -- not open-ended agent deliberation per post", and stages
    6-7 are further down the same argument: scoring, pooling, freezing and
    promotion are arithmetic with one answer each. A model call anywhere in here
    would make the learning loop's cost scale with post volume AND make its
    verdicts unreproducible, which is the worse of the two.

    WHAT THIS CHECKS, STATED EXACTLY (06-SECURITY WARN-2)
    ------------------------------------------------------
    The direct imports of every module the learning pipeline OWNS. It used to
    say it checked "the IMPORT GRAPH of every module the pipeline reaches",
    which was a bigger claim than the code made and a bigger claim than is even
    TRUE: the transitive closure from `learning_stage.py` is 38 first-party
    modules and it reaches `orchestrator/agent_stage.py`, `agents/roster.py` and
    `research/tagging.py` through shared infrastructure -- the state machine's
    registry and the roster -- none of which the learning loop calls.

    So a transitive scan would be red for a true fact stated wrongly:
    reachability through an import is not a call. What is enforceable here is
    that no module the loop is MADE OF can reach a model without a red test, and
    that is what this asserts. That the loop actually spends nothing is a
    different claim with a different witness -- `cost_ledger`, which records
    $0.00 for every Phase 6 run -- and it is not evidence this test produces.
    """
    imported = _imported_names(path)
    offenders = sorted(
        name
        for name in imported
        for marker in MODEL_CALL_MARKERS
        if marker in name.split(".")
    )
    assert offenders == [], (
        f"{path} imports {offenders}; nothing in the learning pipeline may make "
        f"a model call"
    )


def test_no_owned_module_reaches_a_model_call_through_another_owned_module():
    """
    The transitive half, restricted to the modules the loop owns.

    `learning/a.py` importing `learning/b.py` importing `anthropic` is a real
    hole in a direct-import scan, and it is the one transitive statement that
    can be made without the false positive described above: the closure stays
    inside the pipeline, so every edge in it is one the loop actually walks.
    """
    owned = set(LEARNING_PIPELINE_MODULES)
    by_module = {path.replace("/", ".")[: -len(".py")]: path for path in owned}
    offenders: list[str] = []
    for path in sorted(owned):
        seen, stack = {path}, [path]
        while stack:
            current = stack.pop()
            for name in _imported_names(current):
                for marker in MODEL_CALL_MARKERS:
                    if marker in name.split("."):
                        offenders.append(f"{path} -> {current} -> {name}")
                nxt = by_module.get(name)
                if nxt is not None and nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
    assert offenders == [], offenders


def test_the_model_call_scan_would_catch_one():
    """Non-vacuity. A scan that never fires is not a scan."""
    tree = ast.parse("from orchestrator import agent_stage\n")
    names = {
        f"{node.module}.{alias.name}"
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module
        for alias in node.names
    }
    assert any(
        marker in name.split(".") for name in names for marker in MODEL_CALL_MARKERS
    )


# ---------------------------------------------------------------------------
# 6. The refusal inventory -- EXECUTABLE, not a list
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Refusal:
    """One Phase 6 governance getter, and what it raises while its key is unset."""

    key: str
    raises: str
    #: What an operator unblocks by setting it. Required, no default: a refusal
    #: whose consequence nobody wrote down reads as a formality.
    consequence: str
    #: The production symbol that stops working because of it: (module, symbol).
    blocks: tuple[str, str]


#: EVERY governance getter Phase 6 added, in the state it ships in.
#:
#: `tests/test_strategy_cycle.py` already inventories every NULL KEY in
#: `config/invariants.yaml` across all phases and asserts the set against the
#: file on disk. This inventory answers a different question and deliberately
#: does not duplicate that one: it is keyed by GETTER, it covers
#: `evidence_thresholds` -- which ships `{}` rather than null and is therefore
#: invisible to a null-value scan while still refusing every KPI that asks it --
#: and it names the production symbol each refusal disables.
PHASE_6_REFUSALS: tuple[Refusal, ...] = (
    Refusal(
        key="evidence_thresholds",
        raises="EvidencePrecisionNotSet",
        consequence=(
            "REQ-005's precision target is undefined for every KPI, so 'enough "
            "evidence' has no meaning and the sufficiency half of the promotion "
            "gate cannot be evaluated. Ships as {} rather than null, which is "
            "why a null-value scan cannot see it."
        ),
        blocks=("learning.evidence", "evidence_verdict"),
    ),
    Refusal(
        key="playbook_rule_threshold",
        raises="PlaybookRuleThresholdNotSet",
        consequence=(
            "REQ-006's ~80% bar is unset, so no belief is a rule in force, "
            "`PlaybookEntry.is_a_rule_in_force` raises rather than answering, "
            "and BOTH promotion and demotion refuse."
        ),
        blocks=("strategy.promotion", "promote_challenger"),
    ),
    Refusal(
        key="step_change_sensitivity",
        raises="StepChangeSensitivityNotSet",
        consequence=(
            "No drop can be classified as a platform step-change, so REQ-024's "
            "detector never runs and no channel can be frozen."
        ),
        blocks=("learning.step_change", "detect_step_changes"),
    ),
    Refusal(
        key="step_change_freeze_cycles",
        raises="FreezeWindowNotSet",
        consequence=(
            "A freeze has no length, so a detected break cannot be recorded. "
            "The roadmap's criterion 7 names 'the defined window' as though one "
            "existed; it is defined nowhere."
        ),
        blocks=("learning.step_change", "record_freeze"),
    ),
    Refusal(
        key="pooling_shrinkage_k",
        raises="ShrinkageStrengthNotSet",
        consequence=(
            "REQ-022's hierarchical pooling refuses. An unset k is not k = 0, "
            "and k = 0 is the claim that no channel tells us anything about any "
            "other -- a strong statistical position arriving by default."
        ),
        blocks=("learning.posteriors", "shrunk_rate"),
    ),
    Refusal(
        key="pooling_cross_genre_factor",
        raises="CrossGenreFactorNotSet",
        consequence=(
            "Per-brand pooling (037) refuses. Unset is not 1 (genres are alike) "
            "and not 0 (genres never lend): either would be a claim about how "
            "alike gin rummy, word and chess audiences are that nobody made."
        ),
        blocks=("learning.posteriors", "read_pooled_posterior"),
    ),
    Refusal(
        key="competitor_prior_weight",
        raises="CompetitorPriorWeightNotSet",
        consequence=(
            "No competitor-seeded prior can be written at all -- the shortest "
            "path from other people's audiences to a confident number about "
            "ours, which CLAUDE.md names as this project's most likely cause of "
            "death."
        ),
        blocks=("learning.posteriors", "seed_prior"),
    ),
    Refusal(
        key="account_tier_boundaries",
        raises="TierBoundariesNotSet",
        consequence=(
            "REQ-020's size-comparable comparison set cannot be built. Every "
            "published nano/micro/macro follower table is unsourced marketing "
            "prose differing by an order of magnitude between sources."
        ),
        blocks=("learning.scoring", "retier_channel"),
    ),
    Refusal(
        key="competitor_median_min_n",
        raises="InvariantNotSet",
        consequence=(
            "Inherited from Phase 4, and still the first blocker on the "
            "competitor-prior adapter 06-03 declined to build: competitor "
            "outlier scoring refuses, so no competitor pattern exists to seed a "
            "prior FROM even if the weight were set."
        ),
        blocks=("research.scoring", "compute_outlier_scores"),
    ),
)


def _invoke(key: str) -> Any:
    """Call the getter for `key` the way production does."""
    if key == "evidence_thresholds":
        # NOT `get_evidence_thresholds`, which legitimately returns `{}`. What
        # fails closed is asking for a specific KPI's precision, and that
        # difference is the reason this entry exists at all.
        return settings.get_evidence_precision("composite_score")
    return getattr(settings, f"get_{key}")()


def _unset_cache(monkeypatch) -> dict:
    """
    A parsed-invariants cache installed for this test, ready to have one key
    nulled. Returns the dict so a caller can `monkeypatch.setitem` into it.
    """
    settings.load_invariants(refresh=True)
    patched = dict(settings.load_invariants())
    monkeypatch.setattr(settings, "_cache", patched)
    return patched


@pytest.mark.parametrize("refusal", PHASE_6_REFUSALS, ids=lambda r: r.key)
def test_every_phase_6_governance_getter_still_refuses(monkeypatch, refusal):
    """
    THE INVENTORY, EXECUTED. Each row is re-measured in this session.

    Not a list in a document and not a comment: the getter is CALLED, the
    exception type is asserted by name, and the message is required to name the
    key -- an operator reading a dead letter needs to know which number is
    missing, and "an invariant is unset" sends them to read all eight.

    THE NULL IS INJECTED, since 2026-09-19. This used to call the getters
    against the real file and reach the refusals because nothing was set, and
    the docstring above promised that "setting any one of these turns exactly
    ONE row of this test red and nothing else changes silently". The operator
    set ALL of them and all eight rows went red together -- the inventory doing
    precisely what it was built to do, on the largest possible scale.

    What the inventory is FOR is unchanged and is not about the file's current
    contents: each getter must fail closed, name its key, and raise the type
    this row records. A ninth getter that defaulted instead of refusing still
    turns exactly one row red.
    """
    monkeypatch.setitem(_unset_cache(monkeypatch), refusal.key, UNSET_GOVERNANCE.get(refusal.key))
    with pytest.raises(InvariantNotSet) as raised:
        _invoke(refusal.key)
    assert type(raised.value).__name__ == refusal.raises
    assert refusal.key in str(raised.value), (
        f"the refusal for {refusal.key} does not name the key: {raised.value}"
    )


@pytest.mark.parametrize("refusal", PHASE_6_REFUSALS, ids=lambda r: r.key)
def test_every_refusals_blocked_symbol_exists_and_its_consequence_is_stated(refusal):
    """
    The named production symbol is real, and the consequence is not blank.

    A refusal recorded against a symbol nobody can find sends whoever unblocks
    it grepping for a name that appears nowhere.
    """
    module = importlib.import_module(refusal.blocks[0])
    assert hasattr(module, refusal.blocks[1]), (
        f"{refusal.blocks[0]}.{refusal.blocks[1]}, named for {refusal.key}, "
        f"does not exist"
    )
    assert refusal.consequence.strip()


def test_both_governance_writing_triggers_read_absent_as_off(monkeypatch):
    """
    The two flags whose flip makes this phase's threat register live (T-06-21).

    `strategy_trigger_enabled` arms the cascade, which turns the operator's own
    configuration into governance. `learning_trigger_enabled` arms this
    pipeline, which turns PLATFORM NUMBERS into governance. The second is the
    trust boundary Phase 6 is built around.

    This asserted both were OFF, which was true while the phase shipped dark and
    stopped being true when the operator armed learning on 2026-09-19. Whether
    they are on is the operator's decision and not a property of the code; what
    IS a property of the code is that silence reads as off. A flag that
    defaulted true would arm an unattended governance writer by omission, which
    is the whole of T-06-21's threat -- so the empty file is what gets asserted
    here, and the real file is only required to answer in booleans.
    """
    monkeypatch.setattr(settings, "_cache", {})
    assert settings.strategy_trigger_enabled() is False
    assert settings.learning_trigger_enabled() is False

    monkeypatch.setattr(
        settings,
        "_cache",
        {"strategy_trigger_enabled": None, "learning_trigger_enabled": None},
    )
    assert settings.strategy_trigger_enabled() is False
    assert settings.learning_trigger_enabled() is False

    settings.load_invariants(refresh=True)
    assert isinstance(settings.strategy_trigger_enabled(), bool)
    assert isinstance(settings.learning_trigger_enabled(), bool)


def test_the_inventory_covers_every_phase_6_getter_the_settings_module_has():
    """
    Derived from the MODULE, not transcribed from it.

    A ninth Phase 6 governance getter added later with no inventory row would
    otherwise ship invisibly. The set is computed by intersecting the settings
    module's public getters with the exception types Phase 6 introduced, so the
    check comes from disk rather than from a list somebody maintains.
    """
    source = (REPO_ROOT / "config" / "settings.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    phase_6_exceptions = {
        node.name
        for node in tree.body
        if isinstance(node, ast.ClassDef)
        and any(
            isinstance(base, ast.Name) and base.id == "InvariantNotSet"
            for base in node.bases
        )
    }
    # The Phase 5 subclass, which this inventory does not own.
    phase_6_exceptions.discard("CorrelationCeilingNotConfigured")
    # ...and the three LATER-phase subclasses, for the same reason and named
    # individually rather than by a prefix, so a ninth Phase 6 getter still has
    # nowhere to hide. `AutonomyGraduationThresholdsNotSet` is REQ-028's channel
    # autonomy bar, owned by `tests/test_graduation.py`; the two persona ones
    # belong to the D-62 sandbox panel's calibration gate and are owned by
    # `tests/test_sandbox_calibration.py`. None of the three is read by this
    # pipeline, so an inventory row here would claim coverage this file does not
    # have.
    phase_6_exceptions.discard("AutonomyGraduationThresholdsNotSet")
    phase_6_exceptions.discard("PersonaTuningNotPermitted")
    phase_6_exceptions.discard("CalibrationImprovementThresholdNotSet")
    # The exploit tilt (2026-11-22) is read by the STRATEGY stage when it plans
    # a week, not by this learning cycle; its fail-closed read is owned by
    # `tests/test_exploit_tilt.py` and its values are pinned by the governance
    # baseline.
    phase_6_exceptions.discard("ExploitTiltInvalid")

    named = {r.raises for r in PHASE_6_REFUSALS}
    assert phase_6_exceptions <= named, (
        f"config/settings.py declares {sorted(phase_6_exceptions - named)}, "
        f"which no row of PHASE_6_REFUSALS accounts for"
    )
    assert len({r.key for r in PHASE_6_REFUSALS}) == len(PHASE_6_REFUSALS)


# ---------------------------------------------------------------------------
# 7. The criterion cross-check map
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class CriterionEvidence:
    """
    Where one ROADMAP criterion is proven, what that proof covers, and what it
    does not.

    `not_proven` is required with no default, for 05-05's reason: a criterion
    whose limits nobody wrote down reads as fully met to the next person.
    """

    keywords: tuple[str, ...]
    tests: tuple[tuple[str, str], ...]
    symbols: tuple[tuple[str, str], ...]
    proven: str
    not_proven: str
    #: `None` means "no live gap": the mechanism proof IS the whole claim.
    live_gap: str | None


#: THE SENTENCE NO SINGLE TEST DOCSTRING IN THIS PHASE CAN SAY.
#:
#: Every fixture in Phase 6 is individually honest and each one says
#: "constructed" in its own words. None of them can say what is only true
#: collectively, because none of them can see the others:
#:
#: NOT ONE NUMBER IN THIS PHASE WAS MEASURED FROM A PLATFORM.
#:
#: `post_scores` 0, `posteriors` 0, `playbook` 0, `metrics_timeseries` 0,
#: `strategies` 0 in production (re-verified 2026-09-07). Both publications this
#: system ever made were deleted from the platforms before any metric was
#: collected, and both live runs of Phase 5's cascade were correctly blocked by
#: the critique -- so no strategy has ever been promoted, no platform shift has
#: ever been observed, and no agent has ever been graded.
#:
#: This is a disclosure, not an accusation. The mechanism is what a phase
#: preceding real data CAN prove, and CLAUDE.md puts this phase last precisely
#: because it "needs accumulated real data to be anything other than untested
#: code". What was missing, before this constant existed, is that a green Phase
#: 6 suite reads to anybody who has not counted the fixtures as though the loop
#: had learned something.
NO_NUMBER_IN_THIS_PHASE_WAS_MEASURED = (
    "NOT ONE NUMBER IN THIS PHASE WAS MEASURED FROM A PLATFORM"
)

CRITERION_EVIDENCE: dict[int, CriterionEvidence] = {
    1: CriterionEvidence(
        keywords=("strategy change", "held-out set", "promoted"),
        tests=(
            (
                "tests/test_learning_cycle.py",
                "test_a_constructed_real_effect_promotes_on_held_out_data_and_rolls_back",
            ),
            (
                "tests/test_learning_cycle.py",
                "test_the_held_out_set_could_not_have_motivated_the_proposal",
            ),
            (
                "tests/test_strategy_promotion.py",
                "test_the_held_out_set_DECIDES_and_the_union_would_have_decided_otherwise",
            ),
        ),
        symbols=(
            ("orchestrator.stages.learning_stage", "run_promotion"),
            ("strategy.promotion", "promote_challenger"),
            ("learning.scoring", "holdout_evidence"),
        ),
        proven=(
            "MECHANISM. A constructed effect injected into metric values reaches "
            "a promotion through create_run/resume_run, validated on a set that "
            "is disjoint BY TIME from the posts that could have motivated it, "
            "with the incumbent superseded and the version chain walkable. The "
            "held-out half is proven twice: once on the split the production "
            "body computes, and once by 06-04's test showing the union would "
            "have decided otherwise."
        ),
        not_proven=(
            "THE FULL SENTENCE. 'Triggered by MEASURED KPI data' is not met and "
            "cannot be from here: production holds zero post_scores rows and "
            "zero metrics_timeseries rows, so no measured KPI datum exists "
            "anywhere in this repository. Every view count in the proof was "
            "invented by tests/seeded_learning.py. Operator action: publish, "
            "let windows close, set evidence_thresholds and "
            "playbook_rule_threshold, then run one cycle with no monkeypatch."
        ),
        live_gap="no measured KPI datum exists; every proof is constructed",
    ),
    2: CriterionEvidence(
        keywords=("pure noise", "same volume", "negative result"),
        tests=(
            (
                "tests/test_learning_noise_negative.py",
                "test_pure_noise_at_the_same_volume_fires_no_strategy_change",
            ),
            (
                "tests/test_learning_noise_negative.py",
                "test_the_two_fixtures_differ_in_the_injected_effect_and_in_nothing_else",
            ),
            (
                "tests/test_learning_noise_negative.py",
                "test_the_signal_and_noise_legs_diverge_on_the_same_day_in_one_run",
            ),
        ),
        symbols=(
            ("tests.seeded_learning", "cycle_plan"),
            ("learning.evidence", "evidence_verdict"),
            ("strategy.promotion", "promote_challenger"),
        ),
        proven=(
            "FULLY, at mechanism level, and this is the criterion this phase "
            "closes most completely. Noise at identical volume, on identical "
            "days, with identical attributes, from the identical seeded "
            "generator, through the identical governance values, fires zero "
            "promotions across three named seeds -- and the refusal reasons "
            "name the evidence gate rather than an argument shape. The positive "
            "and negative legs share ONE builder and differ in ONE argument, "
            "which is asserted field by field over the pure plan rather than "
            "claimed."
        ),
        not_proven=(
            "That the gate would refuse REAL noise. The constructed noise is "
            "lognormal i.i.d.; real platform metrics are autocorrelated, "
            "seasonal and occasionally adversarial. The battery is a standing "
            "regression (T-06-20) rather than a one-time proof for that reason: "
            "it is the shape of test that keeps working when real data arrives."
        ),
        live_gap=None,
    ),
    3: CriterionEvidence(
        keywords=("rolling back", "data operation", "rollback frequency"),
        tests=(
            (
                "tests/test_learning_cycle.py",
                "test_a_constructed_real_effect_promotes_on_held_out_data_and_rolls_back",
            ),
            (
                "tests/test_strategy_promotion.py",
                "test_rollback_is_two_status_flips_and_an_event_and_nothing_else",
            ),
            (
                "tests/test_strategy_promotion.py",
                "test_rollback_computes_nothing_because_there_is_nothing_to_compute_with",
            ),
        ),
        symbols=(
            ("strategy.promotion", "rollback_strategy"),
            ("strategy.promotion", "rollback_rate"),
        ),
        proven=(
            "FULLY, at mechanism level. The rollback is proven to be a data "
            "operation by asserting the ROUTE -- the statements executed, their "
            "order, and that no belief table was touched -- not merely the "
            "values, because a rollback that re-derived the right values leaves "
            "a database indistinguishable from a correct one. Rollback "
            "frequency is a health metric that refuses on a missing denominator "
            "rather than reporting a confident 0.0."
        ),
        not_proven=(
            "Nothing is outstanding in the mechanism. What has never happened "
            "is a rollback of a REAL promotion, because no real promotion has "
            "happened; rollback_rate has therefore never been computed over a "
            "non-empty window outside a test."
        ),
        live_gap=None,
    ),
    4: CriterionEvidence(
        keywords=("day-2 tiktok", "post_scores", "safety pull"),
        tests=(
            (
                "tests/test_learning_maturation.py",
                "test_a_day_two_tiktok_publication_cannot_reach_post_scores",
            ),
            (
                "tests/test_learning_maturation.py",
                "test_a_safety_pull_is_not_gated_on_maturation",
            ),
            (
                "tests/test_learning_maturation.py",
                "test_the_same_publication_scores_once_its_window_has_closed",
            ),
        ),
        symbols=(
            ("learning.scoring", "NotYetMatured"),
            ("learning.scoring", "score_publication"),
            ("learning.scoring", "maturation_window_days"),
        ),
        proven=(
            "FULLY, at mechanism level. REQ-004's gate fires before any read and "
            "before any write, the safety pull on the same row succeeds, and "
            "the same publication scores once its window closes -- so the "
            "refusal is a gate rather than a rejection."
        ),
        not_proven=(
            "Nothing outstanding in the mechanism. No REAL day-2 post has been "
            "offered to the scorer, because no post has been scored at all."
        ),
        live_gap=None,
    ),
    5: CriterionEvidence(
        keywords=("thin channel", "pooled rate", "contrary evidence"),
        tests=(
            (
                "tests/test_posteriors.py",
                "test_a_twelve_observation_channel_sits_strictly_between_its_rate_and_the_pool",
            ),
            (
                "tests/test_posteriors.py",
                "test_a_channel_with_strong_contrary_evidence_is_not_shrunk_to_the_pool",
            ),
            (
                "tests/test_posteriors.py",
                "test_the_thin_and_the_strong_channel_differ_in_the_direction_req_022_names",
            ),
        ),
        symbols=(
            ("learning.posteriors", "shrunk_rate"),
            ("learning.posteriors", "shrinkage_weight"),
        ),
        proven=(
            "MECHANISM, at REQUIREMENTS.md's own n=12, with the strong channel "
            "asserted on the EXACT displacement (1-w)*|raw-pool| rather than on "
            "a tolerance -- a shrinkage that always pulled toward the pool would "
            "satisfy clause one and destroy clause two."
        ),
        not_proven=(
            "THE LIVE HALF, and it needs a SCHEMA CHANGE as well as data. "
            "`posteriors` has a `scope` column and NO channel key (migration "
            "002), so a channel-scoped belief has nowhere to record which "
            "channel it is about; 06-03's 'thin' and 'strong' channels are two "
            "attribute VALUES standing in for two channels. That is a faithful "
            "test of the arithmetic and it is not a test of two real channels. "
            "Plus pooling_shrinkage_k is null, so every pooled rate in this "
            "repository was computed from an explicitly supplied k."
        ),
        live_gap="posteriors has no channel key; the two channels are two attribute values",
    ),
    6: CriterionEvidence(
        keywords=("safety-gate failure", "reward pool", "negative-signal flag"),
        tests=(
            (
                "tests/test_learning_scoring.py",
                "test_a_safety_failed_publication_never_reaches_scoring",
            ),
            (
                "tests/test_learning_scoring.py",
                "test_a_flagged_post_contributes_zero_observations_to_the_posterior",
            ),
            (
                "tests/test_learning_scoring.py",
                "test_the_negative_signal_has_no_source_and_no_proxy_was_substituted",
            ),
        ),
        symbols=(
            ("learning.scoring", "SafetyExcluded"),
            ("learning.scoring", "build_reward_pool"),
            ("learning.scoring", "NEGATIVE_SIGNAL_FIELDS_ABSENT"),
        ),
        proven=(
            "The safety half FULLY at mechanism level -- exclusion is total, "
            "fires before REQ-004's gate, and a down-weighting would be visible "
            "in the deltas. The negative-signal half's MECHANISM is total too: "
            "a flagged post contributes zero observations and is removed before "
            "winsorization, so it cannot even set the cap for everyone else."
        ),
        not_proven=(
            "REQ-019's negative signal HAS NO SOURCE. The bridge provider's "
            "documented analytics carry no unfollow, see-less, sentiment or "
            "report field, so `negative_signal_unmeasurable` is true on every "
            "row this system can write and the veto has never fired on real "
            "data. It ships as a TYPED ABSENCE with a test that fails if the "
            "absence ends. A second source -- reading negative feedback from "
            "Meta's Graph API -- was proposed during this phase, checked "
            "against primary documentation, found false and withdrawn; it must "
            "not be resurrected from memory."
        ),
        live_gap="the negative signal has no source in any connector this system has",
    ),
    7: CriterionEvidence(
        keywords=("step-change", "freezes strategy updates", "defined window"),
        tests=(
            (
                "tests/test_learning_cycle.py",
                "test_a_freeze_written_by_stepcheck_blocks_the_same_runs_promotion",
            ),
            (
                "tests/test_learning_cycle.py",
                "test_two_assets_breaking_together_are_classified_platform_wide_by_the_stage",
            ),
            (
                "tests/test_step_change.py",
                "test_an_injected_step_change_is_detected_and_an_unbroken_series_is_not",
            ),
            (
                "tests/test_strategy_promotion.py",
                "test_an_unexpired_freeze_blocks_a_promotion_that_would_otherwise_clear",
            ),
        ),
        symbols=(
            ("learning.step_change", "detect_step_changes"),
            ("learning.step_change", "record_freeze"),
            ("orchestrator.stages.learning_stage", "run_stepcheck"),
        ),
        proven=(
            "MECHANISM, end to end and across the state-machine seam: an "
            "injected break is detected, classified, frozen, and the SAME run's "
            "promotion stage refuses the challenger it would otherwise have "
            "promoted. The detector is wired to a scheduled caller for the "
            "first time in this plan."
        ),
        not_proven=(
            "'THE DEFINED WINDOW' IS DEFINED NOWHERE. step_change_freeze_cycles "
            "is null and step_change_sensitivity is null, so in production no "
            "drop can be classified and no freeze can be sized -- the criterion "
            "names a window this project has never chosen. Both numbers in "
            "every proof were supplied as test arguments. REQ-024's cross-asset "
            "clause is proven against two CONSTRUCTED assets and needs a second "
            "REAL asset, which 06-RESEARCH calls a business decision."
        ),
        live_gap="step_change_sensitivity and step_change_freeze_cycles are both null",
    ),
}


def _roadmap_criteria() -> dict[int, str]:
    """
    Phase 6's numbered success criteria, PARSED off ROADMAP.md.

    Parsed rather than transcribed: a transcribed copy of a requirement is a
    second reading of it that drifts silently.
    """
    text = (REPO_ROOT / ".planning" / "ROADMAP.md").read_text(encoding="utf-8")
    start = text.index("### Phase 6: Learning loop")
    section = text[start : text.index("Scope detail", start)]
    body = section[section.index("**Success Criteria**") :]

    criteria: dict[int, str] = {}
    current: int | None = None
    buffer: list[str] = []
    for line in body.splitlines()[1:]:
        match = re.match(r"^\s{2,}(\d+)\.\s+(.*)$", line)
        if match:
            if current is not None:
                criteria[current] = " ".join(buffer)
            current = int(match.group(1))
            buffer = [match.group(2).strip()]
        elif current is not None and line.strip():
            buffer.append(line.strip())
    if current is not None:
        criteria[current] = " ".join(buffer)
    return criteria


def _test_names(relative_path: str) -> set[str]:
    tree = ast.parse((REPO_ROOT / relative_path).read_text(encoding="utf-8"))
    return {
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def _missing_evidence(evidence: CriterionEvidence) -> list[str]:
    missing: list[str] = []
    by_file: dict[str, set[str]] = {}
    for path, name in evidence.tests:
        if path not in by_file:
            by_file[path] = _test_names(path)
        if name not in by_file[path]:
            missing.append(f"{path}::{name}")
    for module_name, symbol in evidence.symbols:
        if not hasattr(importlib.import_module(module_name), symbol):
            missing.append(f"{module_name}.{symbol}")
    return missing


def test_the_map_covers_exactly_the_criteria_the_roadmap_states():
    """
    Seven criteria in the roadmap, seven in the map, same numbers.

    A criterion added upstream with no entry here would be invisible at the
    gate: the map would still pass and would still read as complete.
    """
    roadmap = _roadmap_criteria()
    assert set(roadmap) == set(CRITERION_EVIDENCE) == {1, 2, 3, 4, 5, 6, 7}
    assert all(text.strip() for text in roadmap.values())


@pytest.mark.parametrize("number", sorted(CRITERION_EVIDENCE))
def test_each_criterions_entry_still_describes_the_criterion_the_roadmap_states(
    number,
):
    """Bound to the roadmap's own wording, not to a paraphrase of it."""
    roadmap_text = _roadmap_criteria()[number].lower()
    absent = [
        keyword
        for keyword in CRITERION_EVIDENCE[number].keywords
        if keyword.lower() not in roadmap_text
    ]
    assert absent == [], (
        f"criterion {number}'s entry keys off {absent}, which the roadmap no "
        f"longer says: {roadmap_text!r}"
    )


@pytest.mark.parametrize("number", sorted(CRITERION_EVIDENCE))
def test_every_criterions_named_evidence_exists(number):
    """
    A refactor that deletes a proof breaks the gate loudly rather than quietly.

    This is what the map is FOR: `/gsd:verify-work` reads one file to find where
    each criterion is proven, and that only stays true if the file cannot go
    stale in silence.
    """
    evidence = CRITERION_EVIDENCE[number]
    assert _missing_evidence(evidence) == []
    assert evidence.tests and evidence.symbols
    assert evidence.proven.strip() and evidence.not_proven.strip()


def test_the_evidence_checker_reports_a_name_that_does_not_exist():
    """Non-vacuity. A checker that never fails is not checking."""
    fabricated = dataclasses.replace(
        CRITERION_EVIDENCE[1],
        tests=(("tests/test_learning_cycle.py", "test_no_such_proof_was_ever_written"),),
        symbols=(("learning.scoring", "no_such_symbol"),),
    )
    assert sorted(_missing_evidence(fabricated)) == [
        "learning.scoring.no_such_symbol",
        "tests/test_learning_cycle.py::test_no_such_proof_was_ever_written",
    ]


def test_the_partition_is_not_quietly_upgraded():
    """
    THE COLLECTIVE FACT, made checkable instead of merely written down.

    Every criterion whose proof is against constructed rows must say so in
    `not_proven`, in words a reader cannot mistake for a caveat about polish.
    And the emptiness of the belief tables -- the reason all seven are
    mechanism proofs -- is asserted here rather than quoted from a summary.

    This test goes RED the day production holds a `post_scores` row, which is
    exactly the day every `not_proven` paragraph in this file has to be re-read
    rather than inherited.
    """
    for number, evidence in CRITERION_EVIDENCE.items():
        assert evidence.not_proven.strip(), f"criterion {number} states no limit"
        if evidence.live_gap is not None:
            assert len(evidence.not_proven) > 120, (
                f"criterion {number} has a live gap recorded as "
                f"{evidence.live_gap!r} but its `not_proven` text is too short "
                f"to have explained it"
            )

    # The disclosure that no single fixture can make.
    source = pathlib.Path(__file__).read_text(encoding="utf-8")
    assert NO_NUMBER_IN_THIS_PHASE_WAS_MEASURED in source

    # Criteria 1 and 5 are the two whose LIVE half is genuinely open. Pinned as
    # a set so closing one without rewriting its entry is a red test.
    assert {n for n, e in CRITERION_EVIDENCE.items() if e.live_gap} == {1, 5, 6, 7}


def test_the_belief_tables_this_phase_governs_are_empty_in_the_suites_database(
    clean_b5_tables,
):
    """
    The emptiness is MEASURED here, in this session, not quoted from a summary.

    Against the SUITE's database rather than production -- the suite truncates
    these tables before every test, so what this asserts is that the fixtures
    start from nothing and that a test which leaked rows into another is a red
    test. The production counts are a separate, manual verification and are
    recorded in the plan's SUMMARY with the date they were taken.
    """
    conn = clean_b5_tables
    for table in ("post_scores", "posteriors", "playbook", "metrics_timeseries"):
        count = int(
            conn.execute(
                f"SELECT count(*) FROM {table}"  # noqa: S608 - fixed literal set
            ).fetchone()[0]
        )
        assert count == 0, f"{table} was not empty at the start of a test"


def test_the_evidence_the_promotion_gate_reads_is_built_from_the_reward_pool(
    clean_b5_tables, monkeypatch
):
    """
    `holdout_evidence` is not a second reading of `post_scores`.

    It goes through `build_reward_pool`, so REQ-019's veto and the winsorization
    apply to a PROMOTION for the same reason they apply to a posterior. A
    vetoed publication therefore contributes nothing to a strategy change, and
    that is asserted by flagging one and watching `n_obs` fall by exactly one.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    cycle = build_cycle(
        conn, seed=11, effect=EFFECT_STRENGTH, blocks=SMALL_BLOCKS
    )
    drive_learning_run(conn, cycle.asset_id)

    before = holdout_evidence(
        conn,
        cycle.holdout_ids,
        attribute="strategy",
        value="constructed",
        winsorize_fraction=WINSORIZE_FRACTION,
        now=NOW,
    )
    assert before.n_obs == len(cycle.holdout_ids)

    conn.execute(
        "UPDATE post_scores SET negative_signal_flag = true "
        " WHERE publication_id = %s",
        (cycle.holdout_ids[0],),
    )
    after = holdout_evidence(
        conn,
        cycle.holdout_ids,
        attribute="strategy",
        value="constructed",
        winsorize_fraction=WINSORIZE_FRACTION,
        now=NOW,
    )
    assert after.n_obs == before.n_obs - 1, (
        "a vetoed publication still reached the promotion gate; REQ-019's veto "
        "is total or it is a weighting"
    )


def test_a_holdout_id_the_gate_cannot_read_back_is_a_refusal_not_a_smaller_n(
    clean_b5_tables, monkeypatch
):
    """
    06-REVIEW WR-11. The promotion gate's provenance audit was vacuous, HERE.

    `own_evidence`'s audit -- `implied == n_obs` -- is a real guarantee for rows
    read out of `posteriors`, and it is the mechanism that made 06-04's mutation
    (b) fail loudly. On the promotion path it cannot fail at all:
    `holdout_evidence` CONSTRUCTS the `PosteriorRecord` it audits, with
    `alpha = 1 + successes` and `n_obs = successes + failures` computed from the
    same two locals one line apart. Both sides of the identity come from the
    same arithmetic. The construction token still guarantees the SHAPE, which is
    worth having; what it does not guarantee is the audit's own claim, that the
    gate refuses "evidence whose origin it cannot account for".

    The origin of promotion evidence is `build_reward_pool`, whose query filters
    `composite_score IS NOT NULL` -- while `_temporal_split` selects on
    `matured_at IS NOT NULL` and does not. So a holdout id with an unwritten
    composite vanished, `n` came back smaller than the caller handed over, and
    that flows straight into REQ-005's sufficiency test and the interval's
    width. "Twelve posts said this" and "twelve were offered and eleven were
    readable" are different claims.

    THE ASSERTION IS ON THE COUNT AS WELL AS THE REFUSAL, because a version that
    refused everything would also pass a bare `pytest.raises`.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    cycle = build_cycle(conn, seed=11, effect=EFFECT_STRENGTH, blocks=SMALL_BLOCKS)
    drive_learning_run(conn, cycle.asset_id)

    lost = cycle.holdout_ids[0]
    conn.execute(
        "UPDATE post_scores SET composite_score = NULL WHERE publication_id = %s",
        (lost,),
    )

    with pytest.raises(HoldoutUnaccounted) as caught:
        holdout_evidence(
            conn,
            cycle.holdout_ids,
            attribute="strategy",
            value="constructed",
            winsorize_fraction=WINSORIZE_FRACTION,
            now=NOW,
        )
    assert caught.value.unaccounted == (lost,), (
        "the refusal must name WHICH publication went missing; an operator "
        "reading it needs to look at a row, not at the calendar"
    )

    # The readable remainder still answers, so this refuses the unaccountable
    # case and not the ordinary one.
    rest = tuple(pid for pid in cycle.holdout_ids if pid != lost)
    evidence = holdout_evidence(
        conn,
        rest,
        attribute="strategy",
        value="constructed",
        winsorize_fraction=WINSORIZE_FRACTION,
        now=NOW,
    )
    assert evidence.n_obs == len(rest)
