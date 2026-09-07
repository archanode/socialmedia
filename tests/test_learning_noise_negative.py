"""
CRITERION 2: pure noise, at the same volume, through the same path, fires nothing.

    "The same system, fed pure noise at the same volume, does NOT fire a change.
     THIS NEGATIVE RESULT IS AS MUCH THE DELIVERABLE AS THE POSITIVE ONE."
     -- .planning/ROADMAP.md, Phase 6, criterion 2

WHY THIS FILE IS NOT MARKED SLOW AND WILL NEVER BE
----------------------------------------------------
It is a STANDING REGRESSION, not a one-time proof. 06-RESEARCH's Security Domain
names it as this phase's Tampering mitigation (T-06-20): corrupted or
adversarial platform metrics firing a spurious promotion is the failure mode
that turns the learning loop from an asset into a liability, and the only
defence that keeps working is a test that runs on every commit. A proof that ran
once, passed, and was then moved behind `-m slow` would be a proof about the
code as it was that afternoon.

WHAT MAKES A NULL RESULT WORTH ANYTHING
-----------------------------------------
Nothing, on its own. A null result that would also occur with the detector
switched off proves that the detector is switched off. Three things make this
one mean something:

  1. THE SAME BUILDER. `tests/seeded_learning.cycle_plan` produces both legs.
     The positive cycle in `tests/test_learning_cycle.py` and every seed here
     call it with the same volumes, the same days, the same attributes and the
     same seeded generator, and differ in ONE ARGUMENT: `effect`.
     `test_the_two_fixtures_differ_in_the_injected_effect_and_in_nothing_else`
     asserts that field by field over the pure plan, so it is a measurement.

  2. THE SAME GOVERNANCE VALUES. Both legs are handed
     `TEST_PRECISION` and `TEST_SUPPORT_THRESHOLD` from the same constants. A
     negative result produced under a stricter bar than the positive one would
     be an artefact of the configuration.

  3. THE POSITIVE LEG PASSES. A refusal is only evidence about the noise if the
     same path, on the same day, with the same numbers, ACCEPTS a real effect.
     `test_the_signal_and_noise_legs_diverge_on_the_same_day_in_one_run` runs
     both in a single test so the pair cannot drift apart across files.

WHAT IS BEING FED, EXACTLY
----------------------------
Lognormal i.i.d. draws at the same scale and spread as the baseline, on the same
publication days, with the same attributes, on the same channel. The holdout
block still carries the challenger's attribute -- so the shape of the claim
"posts made under the new strategy did better" is present in full, and the only
thing missing is that they did not.

AND WHAT THIS DOES NOT PROVE
------------------------------
That the gate would refuse REAL noise. Real platform metrics are
autocorrelated, seasonal, and occasionally adversarial; these are independent
draws. Recorded as an open limit in `CRITERION_EVIDENCE[2].not_proven` rather
than left for a reader to notice. Production holds zero `metrics_timeseries`
rows, so no real noise exists to feed it either.
"""

from __future__ import annotations

import ast
import dataclasses
import pathlib

import pytest

from learning.scoring import WINSORIZE_FRACTION, holdout_evidence
from orchestrator.stages import learning_stage
from strategy.promotion import EVENT_PROMOTED
from tests.seeded_learning import (
    EFFECT_STRENGTH,
    HOLDOUT_POSTS,
    NOISE_SEEDS,
    TEST_PRECISION,
    TEST_SUPPORT_THRESHOLD,
    build_cycle,
    cycle_plan,
)
from tests.test_learning_cycle import (
    drive_learning_run,
    event_count,
    stage_outputs,
    strategy_status,
    supply_governance,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent

#: The reasons that mean THE EVIDENCE GATE refused, as opposed to an argument
#: shape, a status check or a freeze.
#:
#: BOTH are the gate, and which one fires is a property of the draw rather than
#: of the design: with a wide-enough interval REQ-005's sufficiency half refuses
#: first, and with a narrow one REQ-006's support half refuses instead. A test
#: that demanded one specific string would be asserting a fact about a random
#: number generator. What must never appear here is `no_holdout`,
#: `channel_frozen`, `no_incumbent` or `no_evidence` -- every one of those would
#: mean the noise was refused for a reason that has nothing to do with the noise.
EVIDENCE_GATE_REASONS = frozenset({"insufficient_evidence", "unsupported"})


@pytest.mark.parametrize("seed", NOISE_SEEDS)
def test_pure_noise_at_the_same_volume_fires_no_strategy_change(
    clean_b5_tables, monkeypatch, seed
):
    """
    CRITERION 2, per seed, through `create_run`/`resume_run`.

    Three named seeds, because "did not fire" on one draw is a fact about one
    draw. The whole pipeline runs -- REQ-004's gate, the composite, the reward
    pool, the posterior fold, the step-change check, the promotion gate -- over
    78 constructed publications whose view counts are independent draws from one
    distribution, and the assertions are:

      * ZERO promotions, read from `strategies.status` and from the
        `strategy.promoted` event count, not from a return value;
      * the challenger is refused by the EVIDENCE GATE and not by a freeze, a
        status check or an empty holdout -- a refusal for the wrong reason is a
        null result about the wrong thing;
      * the held-out posterior sits BELOW the support bar, which is the
        substantive claim underneath the refusal: the system did not merely
        decline to act, it correctly failed to believe anything.

    CONSTRUCTED. Every number here was drawn by `random.Random(seed)`.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    cycle = build_cycle(conn, seed=seed, effect=0.0)

    run_id = drive_learning_run(conn, cycle.asset_id)
    outputs = stage_outputs(conn, run_id)
    promotion = outputs["learning_promotion"]

    assert promotion["promoted"] == 0, (
        f"seed {seed}: pure noise fired a strategy change -- "
        f"{promotion['challengers']}"
    )
    assert promotion["refused"] == 1
    assert promotion["refusals"] == {}, (
        f"seed {seed}: the run refused on a governance key rather than on the "
        f"evidence, so this says nothing about the noise: {promotion['refusals']}"
    )
    record = promotion["challengers"][0]
    assert record["outcome"] == "refused"
    assert record["reason"] in EVIDENCE_GATE_REASONS, (
        f"seed {seed}: refused with {record['reason']!r}, which is not the "
        f"evidence gate. A null result produced by a freeze or an empty holdout "
        f"is a null result about the fixture, not about the noise."
    )
    assert record["holdout_publications"] == HOLDOUT_POSTS

    assert event_count(conn, EVENT_PROMOTED) == 0
    assert strategy_status(conn, cycle.challenger_id) == "challenger"
    assert strategy_status(conn, cycle.incumbent_id) == "active"

    # The substantive claim under the refusal.
    evidence = holdout_evidence(
        conn,
        cycle.holdout_ids,
        attribute="strategy",
        value=f"id:{cycle.challenger_id}",
        winsorize_fraction=WINSORIZE_FRACTION,
    )
    assert evidence.n_obs == HOLDOUT_POSTS
    assert evidence.posterior_prob < TEST_SUPPORT_THRESHOLD, (
        f"seed {seed}: noise produced a held-out posterior of "
        f"{evidence.posterior_prob:.4f}, at or above the {TEST_SUPPORT_THRESHOLD} "
        f"support bar. The refusal above was luck, not evidence."
    )


def test_one_noise_seed_is_driven_through_the_full_resumed_pipeline(
    clean_b5_tables, monkeypatch
):
    """
    The four stages all completed, in order, on a noise run. Explicitly.

    The per-seed test above asserts what did NOT happen, and a pipeline that
    crashed in its first stage would also produce zero promotions. This asserts
    that the whole thing RAN: four `pipeline_stages` rows, all completed, in
    registry order, with the scoring stage having actually scored the 78
    constructed posts and the fold having actually moved beliefs.

    A negative result from a pipeline that did not run is the most convincing
    false null there is, and it is invisible in every count-based assertion.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    cycle = build_cycle(conn, seed=NOISE_SEEDS[0], effect=0.0)

    run_id = drive_learning_run(conn, cycle.asset_id)
    rows = conn.execute(
        "SELECT stage_name, status FROM pipeline_stages "
        " WHERE run_id = %s ORDER BY id",
        (run_id,),
    ).fetchall()
    assert [row[0] for row in rows] == learning_stage.STAGE_NAMES
    assert {row[1] for row in rows} == {"completed"}

    outputs = stage_outputs(conn, run_id)
    assert outputs["learning_scoring"]["scored"] == len(cycle.publication_ids)
    assert outputs["learning_posteriors"]["publications_folded"] == len(
        cycle.publication_ids
    )
    assert outputs["learning_posteriors"]["posteriors_updated"] > 0
    assert outputs["learning_promotion"]["challengers"], (
        "the promotion stage found no challenger to refuse, so nothing was "
        "tested; a run with no candidate produces the same zero"
    )


def test_the_signal_and_noise_legs_diverge_on_the_same_day_in_one_run(
    clean_b5_tables, monkeypatch
):
    """
    THE PAIR, in one test, so it cannot drift apart across two files.

    Two assets are built from the SAME seed and the SAME builder, one with the
    injected effect and one without, and both are driven through the production
    pipeline in the same session, in the same database, under the same four
    governance values. The signal leg promotes. The noise leg refuses at the
    evidence gate.

    This is the phase's headline evidence, and the reason it is a single test is
    that a positive proof in one file and a negative proof in another can be
    made to disagree by an edit to either -- the two would still both be green,
    and the pair would no longer be a comparison of anything.
    """
    conn = clean_b5_tables
    supply_governance(monkeypatch)
    seed = NOISE_SEEDS[0]
    signal = build_cycle(conn, seed=seed, effect=EFFECT_STRENGTH, slug="signal-leg")
    noise = build_cycle(conn, seed=seed, effect=0.0, slug="noise-leg")

    signal_out = stage_outputs(conn, drive_learning_run(conn, signal.asset_id))
    noise_out = stage_outputs(conn, drive_learning_run(conn, noise.asset_id))

    signal_promotion = signal_out["learning_promotion"]
    noise_promotion = noise_out["learning_promotion"]

    assert signal_promotion["promoted"] == 1
    assert signal_promotion["challengers"][0]["outcome"] == "promoted"
    assert noise_promotion["promoted"] == 0
    assert noise_promotion["challengers"][0]["reason"] in EVIDENCE_GATE_REASONS

    # Identical volumes on both sides. A pair whose sample sizes differed would
    # be comparing precision, not effect.
    assert (
        signal_promotion["challengers"][0]["holdout_publications"]
        == noise_promotion["challengers"][0]["holdout_publications"]
        == HOLDOUT_POSTS
    )
    assert (
        signal_promotion["challengers"][0]["motivating_publications"]
        == noise_promotion["challengers"][0]["motivating_publications"]
    )

    # And the beliefs the two legs actually formed, side by side.
    signal_evidence = holdout_evidence(
        conn,
        signal.holdout_ids,
        attribute="strategy",
        value="signal",
        winsorize_fraction=WINSORIZE_FRACTION,
    )
    noise_evidence = holdout_evidence(
        conn,
        noise.holdout_ids,
        attribute="strategy",
        value="noise",
        winsorize_fraction=WINSORIZE_FRACTION,
    )
    assert signal_evidence.n_obs == noise_evidence.n_obs == HOLDOUT_POSTS
    assert signal_evidence.posterior_prob >= TEST_SUPPORT_THRESHOLD
    assert noise_evidence.posterior_prob < TEST_SUPPORT_THRESHOLD

    assert event_count(conn, EVENT_PROMOTED) == 1, (
        "exactly one of the two legs may have promoted"
    )
    assert strategy_status(conn, signal.challenger_id) == "active"
    assert strategy_status(conn, noise.challenger_id) == "challenger"


# ---------------------------------------------------------------------------
# The structural half: the two fixtures differ in one respect, and it is measured
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("seed", NOISE_SEEDS)
def test_the_two_fixtures_differ_in_the_injected_effect_and_in_nothing_else(seed):
    """
    THE ASSERTION THIS WHOLE FILE RESTS ON, and it needs no database.

    `cycle_plan` is pure, so the two legs' complete descriptions can be compared
    field by field. Everything except the holdout block's `value` must be
    IDENTICAL -- same days, same maturity timestamps, same collection
    timestamps, same attributes, same block membership, same ordering, same
    counts -- and the holdout values must differ by EXACTLY the multiplicative
    factor, not merely be larger.

    Without this, "the only difference is the effect" is a claim about two
    builders somebody believes are the same. With it, it is a measurement, and a
    change to either leg that touched anything else turns this red before it can
    make a null result mean something it does not.
    """
    quiet = cycle_plan(seed=seed, effect=0.0)
    loud = cycle_plan(seed=seed, effect=EFFECT_STRENGTH)

    assert len(quiet) == len(loud)
    for a, b in zip(quiet, loud):
        assert dataclasses.replace(a, value=0.0) == dataclasses.replace(b, value=0.0), (
            f"the two plans differ outside `value`: {a} vs {b}"
        )
        if a.block == "holdout":
            assert b.value == pytest.approx(a.value * (1.0 + EFFECT_STRENGTH))
        else:
            assert b.value == a.value

    # And the effect is confined to the holdout block, both directions.
    changed = {a.block for a, b in zip(quiet, loud) if a.value != b.value}
    unchanged = {a.block for a, b in zip(quiet, loud) if a.value == b.value}
    assert changed == {"holdout"}
    assert unchanged == {"history", "motivating"}


def test_the_noise_generator_is_seeded_and_the_seeds_are_named():
    """
    Reproducibility, and enough draws that a null is not one coin flip.

    Same seed, same plan, byte for byte -- so a failure here can be reproduced
    from the seed alone rather than from "it happened on Tuesday". And at least
    three distinct seeds, because 06-RESEARCH's criterion-2 row asks for
    multi-seed specifically: a single-seed null is indistinguishable from luck,
    and the shape of luck it would be indistinguishable from is exactly the one
    an adversarial metric would produce.
    """
    assert len(set(NOISE_SEEDS)) >= 3
    for seed in NOISE_SEEDS:
        assert cycle_plan(seed=seed, effect=0.0) == cycle_plan(seed=seed, effect=0.0)
    distinct = {cycle_plan(seed=seed, effect=0.0)[0].value for seed in NOISE_SEEDS}
    assert len(distinct) == len(NOISE_SEEDS), (
        "two named seeds produced the same first draw, so they are not "
        "independent draws and the battery is narrower than it reads"
    )


def test_this_battery_is_never_marked_slow():
    """
    T-06-20's mitigation is a STANDING regression or it is not a mitigation.

    A `@pytest.mark.slow` anywhere in this file would take criterion 2's proof
    out of the default suite, and the whole argument for the negative result
    being "as much the deliverable as the positive one" is that it keeps
    running. Asserted structurally, over this file's own AST, because a marker
    is one line and a convention is not enforcement.
    """
    tree = ast.parse(pathlib.Path(__file__).read_text(encoding="utf-8"))
    markers = [
        ast.unparse(decorator)
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef)
        for decorator in node.decorator_list
    ]
    assert not any("slow" in marker for marker in markers), (
        f"a slow marker appeared in the noise battery: {markers}"
    )
    assert any("parametrize" in marker for marker in markers), (
        "the battery is no longer parametrized, so it is no longer multi-seed"
    )


def test_the_precision_target_this_battery_uses_is_the_one_the_signal_leg_uses():
    """
    Both legs read the SAME two constants from the SAME module. Not copies.

    A negative result produced under a stricter precision target or a higher
    support bar than the positive one would be an artefact of the configuration,
    and two files each holding their own literal is precisely how that happens.
    Asserted by identity of the imported objects rather than by equality of two
    numbers that currently agree.
    """
    from tests import seeded_learning
    from tests import test_learning_cycle

    assert test_learning_cycle.TEST_PRECISION is seeded_learning.TEST_PRECISION
    assert TEST_PRECISION is seeded_learning.TEST_PRECISION
    assert (
        test_learning_cycle.TEST_SUPPORT_THRESHOLD
        is seeded_learning.TEST_SUPPORT_THRESHOLD
    )
    assert TEST_SUPPORT_THRESHOLD is seeded_learning.TEST_SUPPORT_THRESHOLD

    # And both legs build their fixture with the same function object.
    assert test_learning_cycle.build_cycle is build_cycle
