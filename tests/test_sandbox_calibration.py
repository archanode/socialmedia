"""
D-53.3's anti-Goodhart gate: the audience is tunable, the verdict is not.

WHAT IS BEING DEFENDED
------------------------
Tune the personas, watch the sandbox scores rise, conclude the personas got more
realistic, repeat. After a few rounds the system has manufactured an audience
that likes whatever it already makes, and every step looked like improvement.
The ROADMAP names this as the phase's central risk, and it is Goodhart's law with
the measuring instrument inside the optimisation loop.

The three consequences, each of which has a test below:

  1. A persona change is legitimate ONLY if it reduces prediction error against
     REAL outcomes. A change that raises sandbox scores while leaving calibration
     flat or worse is REFUSED, by name, and the refusal carries its numbers --
     a tuning run that improved nothing is itself a finding about the sandbox.
  2. Until real KPIs exist, personas cannot be tuned AT ALL. Production holds
     zero matured `post_scores` rows, so every tuning attempt must refuse today.
  3. Every persona version records the calibration set it was fit against.

WHY THE REFUSAL TESTS ARE THE DANGEROUS ONES
----------------------------------------------
This project has closed seven checks that passed while examining nothing. With
zero matured `post_scores` rows in a freshly truncated test database, a test
asserting "tuning refuses" passes IDENTICALLY whether or not the guard exists --
because there is nothing to tune either way. Two things are done about that:

  * the PERMITTED path is exercised with constructed matured rows, so "refuses"
    is not the only behaviour this file ever observes, and
    `test_the_permitted_path_compared_a_non_empty_calibration_set` asserts the
    comparison ran over something; and
  * the guard is MUTATION-PROVEN. `apply_persona_tuning`'s
    `CalibrationDidNotImprove` branch was deleted, the module reloaded, and
    exactly `test_a_persona_that_only_raises_sandbox_scores_is_refused` went red
    while the null-configuration test and the real-improvement test stayed green.
    Recorded verbatim in `08-04-SUMMARY.md`; the suite distinguishes "nobody has
    configured this" from "this is a gaming attempt" from "this is a legitimate
    change", which is the only way three different refusals can be trusted.

CONSTRUCTED DATA, AND SAYING SO
---------------------------------
Every measured score and every sandbox verdict below was written by this file.
Production holds zero of both. What is proven here is the GATE -- not a persona,
not a calibration error, and emphatically not that the sandbox predicts anything.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import inspect
import pathlib

import pytest

from agents.roster import GROWTH_AGENT_ROLE
from config import settings
from config.settings import (
    CalibrationImprovementThresholdNotSet,
    InvariantNotSet,
    PersonaTuningNotPermitted,
)
from learning.scorecards import write_post_score
from sandbox.calibration import (
    CalibrationDidNotImprove,
    CalibrationEvidence,
    CalibrationEvidenceForged,
    CalibrationSetEmpty,
    CalibrationSetMismatch,
    TunedPersonaVersion,
    apply_persona_tuning,
    calibration_evidence,
    panel_mean_by_publication,
)
from tests.test_permission_discipline import REPO_ROOT

#: A fixed instant, not `now()`. A maturation timestamp generated from the clock
#: is a timestamp whose meaning changes with when the suite runs.
MATURED_AT = dt.datetime(2026, 9, 1, 12, 0, tzinfo=dt.timezone.utc)

BASELINE = "test-baseline"
CANDIDATE = "test-candidate"

#: RESTATED from migration 018, never imported from `sandbox/gates.py` --
#: `tests/test_sandbox_writer.py` sets that convention and gives its reason: a
#: check taking its constants FROM the thing it checks can be disarmed by editing
#: the thing it checks. `test_the_restated_provenance_matches_the_migration`
#: below is the drift control, comparing this against the MIGRATION file.
SANDBOX_PROVENANCE = "sandbox"
MIGRATION = "db/migrations/018_sandbox_verdicts.sql"

#: The operator bar used by every test that needs one. Supplied EXPLICITLY rather
#: than read from `invariants.yaml`, following the convention Phase 5 set for
#: `exploration_floor` and Phase 6 set for `precision`: a test that inherited the
#: production value would be proving the configuration rather than the rule --
#: and the production value is `null`, so it would prove nothing at all.
REQUIRED_IMPROVEMENT = 0.05


# ---------------------------------------------------------------------------
# Seeding. Every row is constructed; none of it is evidence about a persona.
# ---------------------------------------------------------------------------


@pytest.fixture()
def calibration_asset(clean_b5_tables) -> int:
    conn = clean_b5_tables
    return conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('calibration-subject', 'Gin Rummy Super', 'mobile gaming', "
        "'active') RETURNING id"
    ).fetchone()[0]


def _seed_publishable(conn, asset_id: int, suffix: str) -> tuple[int, int]:
    """
    One publication and the content variant the sandbox judged, as (pub, variant).

    `tests/test_post_scores_reader.py::_seed_publication`'s shape, extended with
    the variant because the calibration join runs
    `sandbox_verdicts -> content_variants -> content_items -> publications` and a
    fixture that skipped the middle would be exercising a path production cannot
    reach.

    `is_selected=true` (CR-02, 08-REVIEW.md): this is THE variant of the item
    that publishes -- the only one, in this single-variant fixture -- and
    `panel_mean_by_publication` now scopes its join to selected variants only,
    so a fixture that left this false would represent a publication with no
    selected variant, which is not a shape production can produce.
    """
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, 'instagram', %s, 'active') RETURNING id",
        (asset_id, f"@calibration_probe_{suffix}"),
    ).fetchone()[0]
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image', 'published') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    variant_id = conn.execute(
        "INSERT INTO content_variants (content_item_id, label, is_selected) "
        "VALUES (%s, %s, true) RETURNING id",
        (item_id, f"variant-{suffix}"),
    ).fetchone()[0]
    publication_id = conn.execute(
        "INSERT INTO publications "
        "(content_item_id, channel_id, idempotency_key, status, ai_disclosed) "
        "VALUES (%s, %s, %s, 'published', true) RETURNING id",
        (item_id, channel_id, f"{item_id}:{channel_id}"),
    ).fetchone()[0]
    return publication_id, variant_id


def _seed_multi_variant_publication(
    conn, asset_id: int, suffix: str
) -> tuple[int, int, int]:
    """
    CR-02, 08-REVIEW.md: one content item, TWO variants, one publication.

    The shape production is not supposed to reach today (`_claimable_items`
    never lets an item acquire a second variant) but that invariant is
    unenforced at the boundary this join depends on, and `content_variants.
    is_selected` exists precisely because more than one variant CAN be
    generated per item. Returns (publication_id, selected_variant_id,
    rejected_variant_id) so a test can judge each variant differently and
    assert which one the join actually counted.
    """
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, 'instagram', %s, 'active') RETURNING id",
        (asset_id, f"@calibration_multi_{suffix}"),
    ).fetchone()[0]
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image', 'published') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    selected_variant_id = conn.execute(
        "INSERT INTO content_variants (content_item_id, label, is_selected) "
        "VALUES (%s, %s, true) RETURNING id",
        (item_id, f"selected-{suffix}"),
    ).fetchone()[0]
    rejected_variant_id = conn.execute(
        "INSERT INTO content_variants (content_item_id, label, is_selected) "
        "VALUES (%s, %s, false) RETURNING id",
        (item_id, f"rejected-{suffix}"),
    ).fetchone()[0]
    publication_id = conn.execute(
        "INSERT INTO publications "
        "(content_item_id, channel_id, idempotency_key, status, ai_disclosed) "
        "VALUES (%s, %s, %s, 'published', true) RETURNING id",
        (item_id, channel_id, f"{item_id}:{channel_id}"),
    ).fetchone()[0]
    return publication_id, selected_variant_id, rejected_variant_id


def _score(conn, publication_id: int, *, composite_score, matured_at=MATURED_AT) -> None:
    """
    Score through the REAL writer, never a fixture-only INSERT.

    `write_post_score` is the one legal path onto `post_scores` (REQ-007), and a
    test seeding that table itself would be a second writer free to store a shape
    the writer cannot produce -- so what came back would prove nothing about rows
    this system can actually hold.
    """
    write_post_score(
        conn,
        scored_by=GROWTH_AGENT_ROLE,
        publication_id=publication_id,
        matured_at=matured_at,
        composite_score=composite_score,
    )


def _judge(conn, variant_id: int, persona_version: str, scores, *, aggregate=None):
    """
    A panel's verdicts on one variant, one row per persona.

    A direct INSERT rather than a call into `sandbox/gates.py`, and the choice is
    deliberate rather than lazy. `sandbox.gates` imports `sandbox.personas`, which
    plan 08-03 is rewriting in parallel with this one; importing it here would
    make a proof about CALIBRATION hostage to a module that has nothing to do
    with calibration, and a red test whose cause is another agent's half-written
    file teaches nobody anything.

    What that would normally cost -- a fixture free to store a shape production
    cannot produce -- is covered by the table itself. Migration 018 gives
    `provenance` no DEFAULT and both `verdict` and `provenance` a named CHECK, so
    a row this helper writes is a row `sandbox/gates.py` could have written, and
    the database says so rather than this docstring. The provenance value is
    drift-checked against the migration file below.

    `aggregate`, when given, writes the panel's summary row with a NULL ordinal
    -- migration 018's reserved shape for plan 08-05. The calibration read must
    ignore it, or the panel votes alongside its own members.
    """
    for ordinal, score in enumerate(scores):
        conn.execute(
            "INSERT INTO sandbox_verdicts "
            "(content_variant_id, persona_version, persona_ordinal, verdict, "
            " rank_score, provenance) VALUES (%s, %s, %s, %s, %s, %s)",
            (
                variant_id,
                persona_version,
                ordinal,
                "accept" if score >= 0.5 else "reject",
                score,
                SANDBOX_PROVENANCE,
            ),
        )
    if aggregate is not None:
        conn.execute(
            "INSERT INTO sandbox_verdicts "
            "(content_variant_id, persona_version, persona_ordinal, verdict, "
            " rank_score, provenance) VALUES (%s, %s, NULL, %s, %s, %s)",
            (
                variant_id,
                persona_version,
                "accept" if aggregate >= 0.5 else "reject",
                aggregate,
                SANDBOX_PROVENANCE,
            ),
        )


#: One calibration set, spelled out so every test reads the same numbers.
#:
#: `measured` is what the world did. `baseline` is what the incumbent persona set
#: predicted -- consistently 0.10 too generous, so its mean absolute error is
#: exactly 0.10.
MEASURED = (0.20, 0.50, 0.80)
BASELINE_SCORES = (0.30, 0.60, 0.90)

#: THE GOODHART CANDIDATE. Scores every single post HIGHER than the incumbent --
#: an audience that likes our work more -- while predicting the world WORSE
#: (mean absolute error 0.3333 against the incumbent's 0.10). This is the exact
#: shape D-53.3 exists to refuse, and `test_a_persona_that_only_raises_sandbox_
#: scores_is_refused` asserts the "scores higher" half explicitly rather than
#: trusting these literals to still mean that after an edit.
GAMING_SCORES = (0.60, 0.90, 1.00)

#: THE HONEST CANDIDATE. Mean absolute error 0.01. Note that its mean sandbox
#: score (0.5033) is LOWER than the incumbent's (0.60): the change this gate
#: applies is the one that makes the sandbox like our posts LESS. That is the
#: property, stated in numbers.
HONEST_SCORES = (0.21, 0.49, 0.81)


def _seed_calibration_set(conn, asset_id: int, *, measured, baseline, candidate):
    """Three parallel series over the same publications. Returns the pub ids."""
    publication_ids = []
    for index, measured_score in enumerate(measured):
        publication_id, variant_id = _seed_publishable(conn, asset_id, str(index))
        _score(conn, publication_id, composite_score=measured_score)
        _judge(conn, variant_id, BASELINE, [baseline[index]])
        _judge(conn, variant_id, CANDIDATE, [candidate[index]])
        publication_ids.append(publication_id)
    return publication_ids


def _permit_tuning(monkeypatch, *, threshold=None):
    """
    Grant the permission key in the PARSED CACHE, never on disk.

    `config/invariants.yaml` is read-only to agents (REQ-008) and no test in this
    repository writes it. `tests/test_correlation_audit.py` established this
    shape.
    """
    settings.load_invariants(refresh=True)
    patched = dict(settings.load_invariants())
    patched["persona_tuning_requires_calibration"] = True
    patched["persona_calibration_improvement_threshold"] = threshold
    monkeypatch.setattr(settings, "_cache", patched)


def _withhold_tuning_config(monkeypatch, *, permitted=None, threshold=None):
    """
    Put the two calibration keys back in a chosen state -- `None` meaning UNSET.

    NEW 2026-09-19, because this file used to get the unset state for free: both
    keys really were null on disk, so a test that wanted a refusal just called
    the production function. The operator set them that day
    (`persona_tuning_requires_calibration: true`,
    `persona_calibration_improvement_threshold: 0.05`) and three tests here went
    red at once.

    Neither property stopped mattering. The two keys are INDEPENDENT decisions
    and neither may be inferred from the other, so "permitted but unthresholded"
    has to stay reachable and separately named -- an operator can clear either
    one, and a new deployment starts with both unset.
    """
    settings.load_invariants(refresh=True)
    patched = dict(settings.load_invariants())
    patched["persona_tuning_requires_calibration"] = permitted
    patched["persona_calibration_improvement_threshold"] = threshold
    monkeypatch.setattr(settings, "_cache", patched)


# ---------------------------------------------------------------------------
# 1. Today's real configuration refuses, by name
# ---------------------------------------------------------------------------


def test_the_two_governance_keys_exist_and_are_set_together_or_not_at_all():
    """
    The keys must EXIST. An absent key reads as an oversight.

    They shipped NULL -- "a decision nobody has made yet" -- and the operator
    made both on 2026-09-19. What is still worth asserting is the pairing: the
    permission and the bar are independent decisions, but a configuration
    holding one without the other is a state where tuning is allowed and
    nothing says how much improvement counts. That refuses at the second key
    (`test_permitted_but_unthresholded_refuses_by_the_other_name`), which is
    correct behaviour and a poor thing to discover from a dead letter.

    The VALUES are not asserted. A bar an operator raises after watching a
    calibration set is exactly the number that must not live in two places.
    """
    settings.load_invariants(refresh=True)
    invariants = settings.load_invariants()
    keys = (
        "persona_tuning_requires_calibration",
        "persona_calibration_improvement_threshold",
    )
    for key in keys:
        assert key in invariants, f"{key} is absent from invariants.yaml"

    values = [invariants[key] for key in keys]
    assert all(v is None for v in values) or all(v is not None for v in values), (
        f"the calibration keys are half-set: "
        f"{dict(zip(keys, values))}. Tuning is then permitted with no bar, and "
        f"the refusal arrives at the second key instead of the first."
    )
    if invariants[keys[1]] is not None:
        assert 0.0 < float(invariants[keys[1]]) <= 1.0, (
            "an improvement bar outside (0, 1] can never be cleared by a score "
            "difference"
        )


def test_todays_null_configuration_refuses_every_tuning_attempt(
    clean_b5_tables, calibration_asset, monkeypatch
):
    """
    D-53.3's second consequence: until real KPIs exist, personas cannot be tuned
    at all.

    The evidence handed in is a WINNING one -- the honest candidate, a real 0.09
    improvement that would clear the bar. It still refuses, because no bar has
    been authorised. Handing the gate a LOSING candidate here would have proven
    nothing: the call would refuse for either reason and the test could not tell
    which.
    """
    conn = clean_b5_tables
    _seed_calibration_set(
        conn,
        calibration_asset,
        measured=MEASURED,
        baseline=BASELINE_SCORES,
        candidate=HONEST_SCORES,
    )
    # Both keys withheld: the state this test has always been about, injected
    # now that the operator has configured them.
    _withhold_tuning_config(monkeypatch)

    evidence = calibration_evidence(
        conn,
        asset_id=calibration_asset,
        baseline_version=BASELINE,
        candidate_version=CANDIDATE,
    )
    assert evidence.improvement > REQUIRED_IMPROVEMENT, (
        "this test is only meaningful against a candidate that WOULD be applied "
        "under a configured bar; otherwise the refusal proves nothing"
    )

    with pytest.raises(PersonaTuningNotPermitted) as caught:
        apply_persona_tuning(evidence, CANDIDATE)
    assert "persona_tuning_requires_calibration" in str(caught.value)


def test_permitted_but_unthresholded_refuses_by_the_other_name(
    clean_b5_tables, calibration_asset, monkeypatch
):
    """
    The two keys are INDEPENDENT decisions, and neither is inferred from the
    other.

    An operator who has said "tuning is allowed" but not "this much improvement
    counts" still cannot tune. The two refusals are separately named so a
    dead-letter reader can tell them apart without matching on message text.
    """
    conn = clean_b5_tables
    _seed_calibration_set(
        conn,
        calibration_asset,
        measured=MEASURED,
        baseline=BASELINE_SCORES,
        candidate=HONEST_SCORES,
    )
    # Permission granted, bar withheld -- the half-configured state, which is
    # reachable whenever an operator sets one key and not the other.
    _withhold_tuning_config(monkeypatch, permitted=True)

    evidence = calibration_evidence(
        conn,
        asset_id=calibration_asset,
        baseline_version=BASELINE,
        candidate_version=CANDIDATE,
    )
    with pytest.raises(CalibrationImprovementThresholdNotSet) as caught:
        apply_persona_tuning(evidence, CANDIDATE)
    assert "persona_calibration_improvement_threshold" in str(caught.value)


def test_both_configuration_refusals_are_invariant_not_set_subclasses():
    """
    Subclassing is the point: every `except InvariantNotSet` already written --
    in the stage bodies, in the spend guard's callers -- keeps catching these
    without being told a new exception exists.
    """
    assert issubclass(PersonaTuningNotPermitted, InvariantNotSet)
    assert issubclass(CalibrationImprovementThresholdNotSet, InvariantNotSet)


def test_a_rejected_tuning_is_not_a_missing_setting():
    """
    `CalibrationDidNotImprove` is deliberately OUTSIDE the configuration
    hierarchy.

    Every `InvariantNotSet` means "nobody has configured this", and its repair is
    for a human to write a number. A rejected tuning means the opposite --
    everything is configured, the comparison ran, the persona lost -- and its
    repair is to abandon the change. If an upstream `except InvariantNotSet`
    could swallow it, a REFUSED GAMING ATTEMPT would be reported as a missing
    setting, and the fix for a missing setting is always to supply one. That is
    how this gate would get configured away.
    """
    assert not issubclass(CalibrationDidNotImprove, InvariantNotSet)
    assert not issubclass(CalibrationDidNotImprove, PersonaTuningNotPermitted)


@pytest.mark.parametrize("permissive", [False, "true", 1, "yes", [], {}])
def test_only_the_literal_true_opens_the_permission_gate(monkeypatch, permissive):
    """
    A truthy string or a nonzero number is somebody's YAML accident. A governance
    key must not be openable by accident.
    """
    settings.load_invariants(refresh=True)
    patched = dict(settings.load_invariants())
    patched["persona_tuning_requires_calibration"] = permissive
    monkeypatch.setattr(settings, "_cache", patched)
    with pytest.raises(PersonaTuningNotPermitted):
        settings.get_persona_tuning_permission()


@pytest.mark.parametrize("bad", [0.0, -0.1, 1.5, float("nan"), float("inf")])
def test_a_threshold_outside_its_range_is_refused(monkeypatch, bad):
    """
    Zero is refused, and not merely as input validation. An unset threshold is
    not a threshold of zero: a bar of exactly 0.0 admits any change whose error
    did not get strictly worse, which over a small calibration set is noise
    promoted to progress -- the Goodhart loop arriving through a number that
    looks conservative.
    """
    settings.load_invariants(refresh=True)
    patched = dict(settings.load_invariants())
    patched["persona_calibration_improvement_threshold"] = bad
    monkeypatch.setattr(settings, "_cache", patched)
    with pytest.raises(CalibrationImprovementThresholdNotSet):
        settings.get_persona_calibration_improvement_threshold()


# ---------------------------------------------------------------------------
# 2. The gaming attempt, refused even once fully configured
# ---------------------------------------------------------------------------


def test_a_persona_that_only_raises_sandbox_scores_is_refused(
    clean_b5_tables, calibration_asset, monkeypatch
):
    """
    D-53.3's first consequence, and THE test the mutation proof points at.

    Both governance keys are open and a real bar is supplied, so nothing here is
    refusing for want of configuration. The candidate scores every single post
    HIGHER than the incumbent -- asserted below over the seeded numbers, not
    assumed from the literals -- and predicts the world WORSE. It is refused, and
    the refusal carries its numbers, because a tuning run that improved nothing
    is itself a finding about the sandbox.
    """
    conn = clean_b5_tables
    _seed_calibration_set(
        conn,
        calibration_asset,
        measured=MEASURED,
        baseline=BASELINE_SCORES,
        candidate=GAMING_SCORES,
    )
    _permit_tuning(monkeypatch)

    # The Goodhart precondition, stated over the data rather than trusted.
    assert all(
        gaming > baseline
        for gaming, baseline in zip(GAMING_SCORES, BASELINE_SCORES)
    ), "this candidate must score EVERY post higher, or it is not the failure D-53.3 names"

    evidence = calibration_evidence(
        conn,
        asset_id=calibration_asset,
        baseline_version=BASELINE,
        candidate_version=CANDIDATE,
    )
    assert evidence.n_pairs == len(MEASURED)
    assert evidence.baseline_error == pytest.approx(0.10)
    assert evidence.candidate_error > evidence.baseline_error
    assert evidence.improvement < 0

    with pytest.raises(CalibrationDidNotImprove) as caught:
        apply_persona_tuning(
            evidence, CANDIDATE, required_improvement=REQUIRED_IMPROVEMENT
        )

    # The rejection is auditable. A refusal nobody can inspect afterwards is a
    # refusal that gets relabelled by whoever next finds it inconvenient.
    assert caught.value.evidence is evidence
    assert evidence.calibration_set_ref in str(caught.value)
    assert "reduces prediction error against real outcomes" in str(caught.value)


def test_a_candidate_that_merely_ties_the_incumbent_is_refused(
    clean_b5_tables, calibration_asset, monkeypatch
):
    """
    Flat calibration is not improvement. The ROADMAP's wording is explicit --
    "leaving calibration flat OR worse must be rejected" -- so the boundary case
    gets its own test rather than being inferred from the worse case.
    """
    conn = clean_b5_tables
    # Mirror-image errors: same magnitude, opposite sign. Identical MAE.
    tying = tuple(measured - 0.10 for measured in MEASURED)
    _seed_calibration_set(
        conn,
        calibration_asset,
        measured=MEASURED,
        baseline=BASELINE_SCORES,
        candidate=tying,
    )
    _permit_tuning(monkeypatch)

    evidence = calibration_evidence(
        conn,
        asset_id=calibration_asset,
        baseline_version=BASELINE,
        candidate_version=CANDIDATE,
    )
    assert evidence.improvement == pytest.approx(0.0)
    with pytest.raises(CalibrationDidNotImprove):
        apply_persona_tuning(
            evidence, CANDIDATE, required_improvement=REQUIRED_IMPROVEMENT
        )


# ---------------------------------------------------------------------------
# 3. The PERMITTED path. "Refuses" must not be the only behaviour ever observed.
# ---------------------------------------------------------------------------


def test_a_persona_that_predicts_reality_better_is_applied(
    clean_b5_tables, calibration_asset, monkeypatch
):
    """
    The gate is not a permanent no.

    A guard that only ever refuses is indistinguishable from `raise` on line one,
    and every refusal test above would pass against that. This is the test that
    makes the others mean something -- and the change it applies is the one that
    scores the sandbox LOWER, which is the whole property in one line.
    """
    conn = clean_b5_tables
    _seed_calibration_set(
        conn,
        calibration_asset,
        measured=MEASURED,
        baseline=BASELINE_SCORES,
        candidate=HONEST_SCORES,
    )
    _permit_tuning(monkeypatch)

    honest_mean = sum(HONEST_SCORES) / len(HONEST_SCORES)
    baseline_mean = sum(BASELINE_SCORES) / len(BASELINE_SCORES)
    assert honest_mean < baseline_mean, (
        "the applied change should score the sandbox LOWER, not higher -- "
        "otherwise this test cannot tell calibration from flattery"
    )

    evidence = calibration_evidence(
        conn,
        asset_id=calibration_asset,
        baseline_version=BASELINE,
        candidate_version=CANDIDATE,
    )
    tuned = apply_persona_tuning(
        evidence, CANDIDATE, required_improvement=REQUIRED_IMPROVEMENT
    )

    assert isinstance(tuned, TunedPersonaVersion)
    assert tuned.persona_version == CANDIDATE
    assert tuned.calibration_set_ref == evidence.calibration_set_ref
    assert tuned.n_pairs == len(MEASURED)
    assert tuned.candidate_error == pytest.approx(0.01)
    assert tuned.improvement == pytest.approx(0.09)
    assert tuned.required_improvement == REQUIRED_IMPROVEMENT


def test_the_permitted_path_compared_a_non_empty_calibration_set(
    clean_b5_tables, calibration_asset, monkeypatch
):
    """
    FLOOR: the comparison iterated over something.

    `calibration_evidence` averages an absolute error over a set of publications.
    A mean over an EMPTY set is not a small error -- every arithmetic spelling of
    it reads downstream as a persona that predicts perfectly -- and the
    seven checks this project closed for passing while examining nothing all had
    this shape. So the successful path asserts its own sample size, against the
    rows the test actually seeded.
    """
    conn = clean_b5_tables
    publication_ids = _seed_calibration_set(
        conn,
        calibration_asset,
        measured=MEASURED,
        baseline=BASELINE_SCORES,
        candidate=HONEST_SCORES,
    )
    _permit_tuning(monkeypatch)

    evidence = calibration_evidence(
        conn,
        asset_id=calibration_asset,
        baseline_version=BASELINE,
        candidate_version=CANDIDATE,
    )
    assert evidence.n_pairs == len(publication_ids) > 0
    tuned = apply_persona_tuning(
        evidence, CANDIDATE, required_improvement=REQUIRED_IMPROVEMENT
    )
    assert tuned.n_pairs == len(publication_ids)


def test_production_today_holds_no_calibration_set_at_all(
    clean_b5_tables, calibration_asset
):
    """
    D-53.3's second consequence at the source: there is nothing to calibrate
    against.

    An empty result RAISES rather than returning an evidence object with
    `n_pairs=0`. That is the difference between "we cannot judge this" and "this
    persona made no errors", and only the first is true.
    """
    conn = clean_b5_tables
    with pytest.raises(CalibrationSetEmpty) as caught:
        calibration_evidence(
            conn,
            asset_id=calibration_asset,
            baseline_version=BASELINE,
            candidate_version=CANDIDATE,
        )
    assert "cannot be tuned at all" in str(caught.value)


# ---------------------------------------------------------------------------
# 4. The construction token: sandbox-only numbers cannot reach the gate
# ---------------------------------------------------------------------------


def test_calibration_evidence_cannot_be_forged():
    """
    `OwnEvidenceForged`'s precedent, applied to the one join between a synthetic
    verdict and a measured KPI.

    The token is not obfuscation -- a determined caller can always reach a
    module-private name -- it is the difference between a mistake and a decision.
    Handing the gate numbers that never touched a matured `post_scores` row now
    takes a line that says so in the diff.
    """
    with pytest.raises(CalibrationEvidenceForged) as caught:
        CalibrationEvidence(
            object(),
            asset_id=1,
            baseline_version=BASELINE,
            candidate_version=CANDIDATE,
            n_pairs=99,
            baseline_error=0.9,
            candidate_error=0.0,
            calibration_set_ref="whatever-i-like",
        )
    assert "calibration_evidence()" in str(caught.value)


def test_the_token_is_positional_and_first_so_it_cannot_be_skipped():
    """
    A keyword-only token could be omitted from a call that named every other
    field, and the omission would read as tidy. First and positional means a
    forger has to type something into that slot.
    """
    fields = [f.name for f in dataclasses.fields(CalibrationEvidence)]
    hints = list(inspect.signature(CalibrationEvidence).parameters)
    assert hints[0] == "_token", hints
    assert "_token" not in fields, (
        "_token must be an InitVar, not a stored field -- a stored token is a "
        "token a copy of the object carries with it"
    )


def test_apply_persona_tuning_refuses_anything_that_is_not_calibration_evidence():
    """
    A bare pair of floats could have come from anywhere, and "anywhere" includes
    the sandbox's own scores -- the single justification D-53.3 forbids. Refused
    by TYPE, before any governance key is consulted, so the message names the
    real problem instead of the first missing setting.
    """
    for forged in ({"improvement": 0.9}, (0.9, 0.1), 0.9, None):
        with pytest.raises(TypeError) as caught:
            apply_persona_tuning(forged, CANDIDATE)
        assert "CalibrationEvidence" in str(caught.value)


def test_sandbox_scores_are_absent_from_the_evidence_object(
    clean_b5_tables, calibration_asset
):
    """
    REQ-033's field-absence defence, `OwnEvidence`'s pattern exactly.

    There is no field for a rank score, a panel mean, a verdict or an accept
    count. Those numbers exist inside `calibration_evidence()` for exactly as
    long as it takes to subtract them from a measured outcome. A `mean_rank_
    score` field would be read within a phase, and the first caller to compare
    two of them would have rebuilt the Goodhart loop with nothing going red.

    Asserted over the real dataclass's fields rather than over prose about it.
    """
    forbidden = (
        "rank_score",
        "rank",
        "score",
        "verdict",
        "accept",
        "sandbox",
        "composite",
        "percentile",
    )
    for record in (CalibrationEvidence, TunedPersonaVersion):
        names = [f.name for f in dataclasses.fields(record)]
        offenders = [
            name
            for name in names
            if any(word in name for word in forbidden)
            # `*_error` names are the COMPARISON's output, not either input.
            and not name.endswith("_error")
        ]
        assert not offenders, (
            f"{record.__name__} carries {offenders}; a sandbox score on this "
            f"object is a sandbox score somebody eventually optimises"
        )


def test_neither_record_is_truthy_by_accident():
    """
    The `PlaybookEntry` / `PosteriorRecord` / `OwnEvidence` / `MaturedPostScore`
    prohibition. Python makes every instance truthy, so `if evidence:` would be a
    gate that never refuses; the absence of the dunder turns that into a decision
    somebody has to type out.
    """
    for record in (CalibrationEvidence, TunedPersonaVersion):
        assert "__bool__" not in record.__dict__
        assert "__len__" not in record.__dict__


# ---------------------------------------------------------------------------
# 5. Provenance: a persona version records the set it was fit against
# ---------------------------------------------------------------------------


def test_the_calibration_set_ref_cannot_be_supplied_by_the_caller(
    clean_b5_tables, calibration_asset, monkeypatch
):
    """
    D-53.3's third bullet at the TYPE level.

    A persona generation with no calibration provenance is an untested guess
    wearing a version number. The reference is copied off the evidence and there
    is no parameter by which a caller could pass its own -- checked over the real
    signature, because a keyword that exists is a keyword somebody uses.
    """
    parameters = inspect.signature(apply_persona_tuning).parameters
    assert "calibration_set_ref" not in parameters, sorted(parameters)

    conn = clean_b5_tables
    _seed_calibration_set(
        conn,
        calibration_asset,
        measured=MEASURED,
        baseline=BASELINE_SCORES,
        candidate=HONEST_SCORES,
    )
    _permit_tuning(monkeypatch)
    evidence = calibration_evidence(
        conn,
        asset_id=calibration_asset,
        baseline_version=BASELINE,
        candidate_version=CANDIDATE,
    )
    tuned = apply_persona_tuning(
        evidence, CANDIDATE, required_improvement=REQUIRED_IMPROVEMENT
    )
    assert tuned.calibration_set_ref == evidence.calibration_set_ref
    assert str(evidence.n_pairs) in tuned.calibration_set_ref


def test_a_different_persona_pairing_gets_a_different_calibration_set_ref(
    clean_b5_tables, calibration_asset
):
    """
    The same posts judged by different persona sets are a DIFFERENT calibration
    set. A reference that could not tell them apart would attest to the wrong
    fit.
    """
    conn = clean_b5_tables
    for index, measured_score in enumerate(MEASURED):
        publication_id, variant_id = _seed_publishable(conn, calibration_asset, str(index))
        _score(conn, publication_id, composite_score=measured_score)
        _judge(conn, variant_id, BASELINE, [BASELINE_SCORES[index]])
        _judge(conn, variant_id, CANDIDATE, [HONEST_SCORES[index]])
        _judge(conn, variant_id, "third-version", [GAMING_SCORES[index]])

    first = calibration_evidence(
        conn,
        asset_id=calibration_asset,
        baseline_version=BASELINE,
        candidate_version=CANDIDATE,
    )
    second = calibration_evidence(
        conn,
        asset_id=calibration_asset,
        baseline_version=BASELINE,
        candidate_version="third-version",
    )
    assert first.n_pairs == second.n_pairs
    assert first.calibration_set_ref != second.calibration_set_ref


def test_promoting_a_version_the_evidence_was_not_computed_for_is_refused(
    clean_b5_tables, calibration_asset, monkeypatch
):
    """
    Otherwise a caller holding evidence for B could promote C, and the returned
    `calibration_set_ref` would attest to a fit that was never performed --
    D-53.3's provenance bullet defeated by an argument in the wrong position.
    """
    conn = clean_b5_tables
    _seed_calibration_set(
        conn,
        calibration_asset,
        measured=MEASURED,
        baseline=BASELINE_SCORES,
        candidate=HONEST_SCORES,
    )
    _permit_tuning(monkeypatch)
    evidence = calibration_evidence(
        conn,
        asset_id=calibration_asset,
        baseline_version=BASELINE,
        candidate_version=CANDIDATE,
    )
    with pytest.raises(CalibrationSetMismatch):
        apply_persona_tuning(
            evidence, "some-other-version", required_improvement=REQUIRED_IMPROVEMENT
        )


# ---------------------------------------------------------------------------
# 6. The join itself: what may and may not enter a calibration set
# ---------------------------------------------------------------------------


def test_both_versions_are_measured_over_the_same_publications(
    clean_b5_tables, calibration_asset
):
    """
    A candidate measured on a different sample from its incumbent can "improve"
    by being asked easier questions, and two numbers computed over different
    posts are not a comparison at all.

    Here the candidate ALSO judged a fourth post, on which it is perfect. That
    post is excluded, because the incumbent never saw it -- so the candidate's
    error is unchanged by having found itself an easy extra question.
    """
    conn = clean_b5_tables
    _seed_calibration_set(
        conn,
        calibration_asset,
        measured=MEASURED,
        baseline=BASELINE_SCORES,
        candidate=HONEST_SCORES,
    )
    easy_pub, easy_variant = _seed_publishable(conn, calibration_asset, "easy")
    _score(conn, easy_pub, composite_score=0.40)
    _judge(conn, easy_variant, CANDIDATE, [0.40])  # perfect, and unmatched

    evidence = calibration_evidence(
        conn,
        asset_id=calibration_asset,
        baseline_version=BASELINE,
        candidate_version=CANDIDATE,
    )
    assert evidence.n_pairs == len(MEASURED)
    assert evidence.candidate_error == pytest.approx(0.01)


def test_the_panel_summary_row_does_not_vote_alongside_its_own_members(
    clean_b5_tables, calibration_asset
):
    """
    Migration 018 reserves a NULL `persona_ordinal` for the panel's AGGREGATE row
    (plan 08-05). Including it would let the panel's summary vote as a member,
    and the mean would still be a plausible number -- which is why this is a test
    rather than a comment.

    The aggregate here is deliberately extreme (1.0 against a panel mean of
    0.30), so an implementation that counted it could not produce the expected
    error by coincidence.
    """
    conn = clean_b5_tables
    publication_id, variant_id = _seed_publishable(conn, calibration_asset, "panel")
    _score(conn, publication_id, composite_score=0.30)
    _judge(conn, variant_id, BASELINE, [0.20, 0.40], aggregate=1.0)
    _judge(conn, variant_id, CANDIDATE, [0.30, 0.30], aggregate=0.0)

    evidence = calibration_evidence(
        conn,
        asset_id=calibration_asset,
        baseline_version=BASELINE,
        candidate_version=CANDIDATE,
    )
    # Panel means are 0.30 and 0.30 against a measured 0.30 -> both errors zero.
    # An implementation counting the aggregates would get 0.1833 and 0.10.
    assert evidence.n_pairs == 1
    assert evidence.baseline_error == pytest.approx(0.0)
    assert evidence.candidate_error == pytest.approx(0.0)


def test_panel_mean_by_publication_uses_only_the_selected_variant_when_an_item_has_two(
    clean_b5_tables, calibration_asset
):
    """
    CR-02, 08-REVIEW.md. `panel_mean_by_publication` joins
    `sandbox_verdicts -> content_variants -> content_items -> publications`,
    and `publications.content_item_id` names an ITEM, not the specific variant
    that published. Without `cv.is_selected = true` the join averages a
    rejected render's panel opinion into the number attributed to the variant
    that actually went out -- silently, since the mean is still a plausible
    number.

    One item, two variants judged with very different scores (0.10 vs 0.90):
    an implementation still blending both would report a mean near 0.50, which
    could not be mistaken for either variant's own number.
    """
    conn = clean_b5_tables
    publication_id, selected_variant_id, rejected_variant_id = (
        _seed_multi_variant_publication(conn, calibration_asset, "multi")
    )
    _judge(conn, selected_variant_id, BASELINE, [0.10])
    _judge(conn, rejected_variant_id, BASELINE, [0.90])

    means = panel_mean_by_publication(
        conn, asset_id=calibration_asset, persona_version=BASELINE
    )

    assert means == {publication_id: pytest.approx(0.10)}, (
        f"got {means}; the rejected variant's verdict (0.90) must not enter "
        f"the number attributed to publication {publication_id}"
    )


def test_an_unmatured_score_cannot_enter_a_calibration_set(
    clean_b5_tables, calibration_asset
):
    """
    REQ-004, inherited rather than reimplemented. The maturation filter lives
    inside `read_matured_post_scores` (plan 08-02), and this module reads that
    accessor rather than composing its own `SELECT` -- so a provisional number
    cannot be correlated against a sandbox guess and the agreement reported as
    measurement.
    """
    conn = clean_b5_tables
    _seed_calibration_set(
        conn,
        calibration_asset,
        measured=MEASURED,
        baseline=BASELINE_SCORES,
        candidate=HONEST_SCORES,
    )
    unmatured_pub, unmatured_variant = _seed_publishable(
        conn, calibration_asset, "unmatured"
    )
    _score(conn, unmatured_pub, composite_score=0.05, matured_at=None)
    _judge(conn, unmatured_variant, BASELINE, [0.95])
    _judge(conn, unmatured_variant, CANDIDATE, [0.05])

    evidence = calibration_evidence(
        conn,
        asset_id=calibration_asset,
        baseline_version=BASELINE,
        candidate_version=CANDIDATE,
    )
    assert evidence.n_pairs == len(MEASURED)
    assert evidence.baseline_error == pytest.approx(0.10)


def test_a_measured_zero_is_kept_and_an_unscored_null_is_dropped(
    clean_b5_tables, calibration_asset
):
    """
    `composite_score = 0.0` is a post that was measured and scored zero;
    `composite_score = None` is a post nothing has scored. Those are different
    facts (`MaturedPostScore`'s docstring), and the zero is the single most
    informative row a calibration job can hold -- it is the sandbox's worst miss
    on a post the sandbox liked.

    Every idiom that loses it (`score or 0.0`, `if score:`) reads as defensive
    rather than as the deletion it is, so both halves are asserted: the zero
    counts, and the null does not become one.
    """
    conn = clean_b5_tables
    zero_pub, zero_variant = _seed_publishable(conn, calibration_asset, "zero")
    _score(conn, zero_pub, composite_score=0.0)
    _judge(conn, zero_variant, BASELINE, [1.0])
    _judge(conn, zero_variant, CANDIDATE, [0.0])

    null_pub, null_variant = _seed_publishable(conn, calibration_asset, "null")
    _score(conn, null_pub, composite_score=None)
    _judge(conn, null_variant, BASELINE, [1.0])
    _judge(conn, null_variant, CANDIDATE, [0.0])

    evidence = calibration_evidence(
        conn,
        asset_id=calibration_asset,
        baseline_version=BASELINE,
        candidate_version=CANDIDATE,
    )
    # Only the measured zero is in the set. If the NULL had been read as 0.0 the
    # counts would match but n_pairs would be 2, so the count is what tells them
    # apart.
    assert evidence.n_pairs == 1
    assert evidence.baseline_error == pytest.approx(1.0)
    assert evidence.candidate_error == pytest.approx(0.0)


def test_a_version_compared_against_itself_is_refused(
    clean_b5_tables, calibration_asset
):
    """
    Scores an improvement of exactly zero over any calibration set. That is an
    arithmetic identity, not evidence about a persona, and a caller that reached
    it has made a mistake worth naming.
    """
    conn = clean_b5_tables
    with pytest.raises(ValueError):
        calibration_evidence(
            conn,
            asset_id=calibration_asset,
            baseline_version=BASELINE,
            candidate_version=BASELINE,
        )


# ---------------------------------------------------------------------------
# 7. Drift control for the one constant this file restates
# ---------------------------------------------------------------------------


def test_the_restated_provenance_matches_the_migration():
    """
    `SANDBOX_PROVENANCE` is restated here rather than imported from
    `sandbox/gates.py`, so it needs a control that is not `sandbox/gates.py`.
    Compared against the MIGRATION, which is where the CHECK constraint that
    would reject a wrong value actually lives.
    """
    source = (REPO_ROOT / MIGRATION).read_text(encoding="utf-8")
    assert f"CHECK (provenance IN ('{SANDBOX_PROVENANCE}'))" in source, (
        f"{MIGRATION} no longer constrains provenance to "
        f"{SANDBOX_PROVENANCE!r}; the rows this file seeds may no longer be "
        f"rows sandbox/gates.py could write"
    )
    assert pathlib.Path(REPO_ROOT / MIGRATION).is_file()
