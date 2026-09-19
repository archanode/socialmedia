"""
REQ-005's evidence threshold: the behavioural pair, and the structural proof.

The requirement asks for two different things and this file keeps them apart on
purpose:

  BEHAVIOURAL   below the threshold nothing may fire; above it, with a real
                effect, something may. Proven against CONSTRUCTED observation
                series under an explicitly supplied, test-scoped precision
                target.

  STRUCTURAL    "the threshold is derived from observed variance, not read from
                a constant". A behavioural suite cannot see the difference --
                06-RESEARCH's Pitfall 4 says so outright: a fixed constant
                trivially passes every unit test that does not specifically
                check for hardcoding. So the derived-ness is proven twice: by
                showing the crossing point MOVES with the series' own variance,
                and by an AST scan that forbids the constant existing at all.
                The scan has a teeth test; a scanner nobody has tried to fool is
                a scanner nobody knows the state of.

THE THIRD THING, WHICH IS A TYPE RATHER THAN A TEST
-----------------------------------------------------
"Read the own-evidence interval, never the blended one" would be a rule a
caller has to remember. `evidence_verdict` therefore does not accept a
`PosteriorRecord` at all -- it accepts `OwnEvidence`, constructible only by
`own_evidence()`, which is the one place the prior is subtracted. The tests
below assert the closure (a hand-built instance is refused, a `PosteriorRecord`
is a TypeError) rather than assuming the type is closed because it looks it.

EVERY NUMBER HERE IS CONSTRUCTED AND EVERY PRECISION TARGET IS TEST-SCOPED
---------------------------------------------------------------------------
`evidence_thresholds` is `{}` on disk and no test in this repository may write
to it. Every call below passes `precision=` explicitly, and
`TEST_PRECISION_TARGET` is labelled `[ASSUMED]` because it is: 06-RESEARCH's
Assumption A1 recommends the credible-interval-half-width RULE and the numbers
that parameterize it belong to an operator who has not set them. The one test
that does NOT pass `precision=` is the one asserting the production path
refuses.

Production holds zero `posteriors` rows and zero `post_scores` rows (verified
2026-09-06). No observation series in this file describes anything that
happened.
"""

from __future__ import annotations

import ast
import dataclasses
import math
import pathlib

import pytest

from config import settings
from config.settings import EvidencePrecisionNotSet
from learning.evidence import (
    REQUIRED_VERDICT_FIELDS,
    UNINFORMATIVE_BASE,
    EvidenceInsufficient,
    EvidenceProvenanceBroken,
    EvidenceVerdict,
    OwnEvidence,
    OwnEvidenceForged,
    evidence_verdict,
    first_sufficient_n,
    own_evidence,
)
from learning.posteriors import (
    PRIOR_SOURCE_COMPETITOR,
    PRIOR_SOURCE_UNINFORMATIVE,
    PosteriorRecord,
    credible_interval,
    read_posterior,
    seed_prior,
    update_posterior,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
EVIDENCE_PATH = REPO_ROOT / "learning" / "evidence.py"

#: `(credible_level, target_halfwidth)`, supplied EXPLICITLY at every call site.
#:
#: `[ASSUMED]` -- 06-RESEARCH's Assumption A1 recommends this SHAPE of rule and
#: sketches 0.9/0.1; neither number is sourced from the brief, from
#: REQUIREMENTS.md or from any measurement this project has taken. It lives here
#: as a test argument, exactly the way `tests/test_correlation_audit.py` holds
#: `ASSUMED_CEILING = 0.3`, and nothing writes it to `config/invariants.yaml`.
TEST_PRECISION_TARGET = (0.9, 0.15)

#: The KPI these verdicts are about. `agents.hypotheses.KPI_VOCABULARY`'s
#: spelling, so a verdict cannot be filed under a KPI no hypothesis can name.
KPI = "percentile_rank"


# ---------------------------------------------------------------------------
# Constructed posteriors. Nothing here models a measurement.
# ---------------------------------------------------------------------------


def constructed_posterior(
    *,
    successes: int,
    failures: int,
    prior_alpha: float = UNINFORMATIVE_BASE,
    prior_beta: float = UNINFORMATIVE_BASE,
    prior_source: str = PRIOR_SOURCE_UNINFORMATIVE,
    attribute: str = "hook_type",
    value: str = "question",
) -> PosteriorRecord:
    """
    A CONSTRUCTED `PosteriorRecord` with the arithmetic `update_posterior` would
    have produced: own evidence stacked on top of whatever prior was seeded, and
    `n_obs` counting the own observations only.

    Built in memory rather than through the database for the same reason
    `tests/test_correlation_audit.py` computes Cramer's V by hand: the property
    under test is arithmetic over a row's fields, and a database round trip
    would add a dependency without adding a proof. One test below DOES go
    through `seed_prior`/`update_posterior` against real rows, so the in-memory
    shape is pinned to the writer's rather than assumed to match it.
    """
    return PosteriorRecord(
        id=0,
        scope="global",
        attribute=attribute,
        value=value,
        alpha=prior_alpha + successes,
        beta=prior_beta + failures,
        n_obs=successes + failures,
        prior_source=prior_source,
        prior_alpha=prior_alpha,
        prior_beta=prior_beta,
    )


def constructed_evidence(**kwargs) -> OwnEvidence:
    """A CONSTRUCTED posterior taken through the one legitimate door."""
    return own_evidence(constructed_posterior(**kwargs))


def alternating_series(n: int) -> list[bool]:
    """A CONSTRUCTED near-even series -- the HIGH-variance case, p ~ 0.5."""
    return [index % 2 == 0 for index in range(n)]


def consistent_series(n: int) -> list[bool]:
    """A CONSTRUCTED all-success series -- the LOW-variance case, p = 1."""
    return [True] * n


# ---------------------------------------------------------------------------
# 1. The behavioural pair (REQ-005's first verification clause)
# ---------------------------------------------------------------------------


def test_thin_evidence_refuses_and_thicker_evidence_clears_at_a_test_scoped_precision():
    """
    REQ-005's behavioural clause, both directions, one attribute.

    The refusal names the observed half-width, the target and `n_obs` -- an
    "insufficient" that carries no numbers is a refusal nobody can audit, and an
    unauditable refusal is one somebody relaxes later without argument.
    """
    level, target = TEST_PRECISION_TARGET

    thin = evidence_verdict(
        constructed_evidence(successes=2, failures=1),
        kpi=KPI,
        precision=(level, target),
    )
    assert thin.threshold_met is False
    assert thin.observed_halfwidth > target
    with pytest.raises(EvidenceInsufficient) as refusal:
        thin.require()
    message = str(refusal.value)
    assert f"{thin.observed_halfwidth:.4f}" in message
    assert f"{target:.4f}" in message
    assert "3 own observation" in message
    assert refusal.value.verdict is thin

    thick = evidence_verdict(
        constructed_evidence(successes=30, failures=0),
        kpi=KPI,
        precision=(level, target),
    )
    assert thick.threshold_met is True
    assert thick.observed_halfwidth <= target
    assert thick.require() is thick


def test_a_single_observation_neither_clears_nor_unclears_a_belief():
    """
    "A single bad post never triggers a rewrite" (REQ-005), at the verdict level.

    Two directions, because only one of them is the famous failure. A single
    terrible post must not knock a well-evidenced attribute back below the bar,
    AND a single spectacular post must not carry an un-evidenced one over it.
    The second is how a lucky first post becomes a strategy.
    """
    level, target = TEST_PRECISION_TARGET

    assert evidence_verdict(
        constructed_evidence(successes=30, failures=0),
        kpi=KPI,
        precision=(level, target),
    ).threshold_met

    assert evidence_verdict(
        constructed_evidence(successes=30, failures=1),
        kpi=KPI,
        precision=(level, target),
    ).threshold_met, (
        "one bad observation must not withdraw a threshold the evidence had "
        "already met -- REQ-005 exists to stop exactly that oscillation"
    )

    assert (
        evidence_verdict(
            constructed_evidence(successes=1, failures=0),
            kpi=KPI,
            precision=(level, target),
        ).threshold_met
        is False
    ), "a single success is not evidence, however good it looked"


# ---------------------------------------------------------------------------
# 2. Derived from variance (REQ-005's second clause, behavioural half)
# ---------------------------------------------------------------------------


def test_the_crossing_point_moves_with_the_series_own_observed_variance():
    """
    THE derived-not-constant proof, asserted as a comparison rather than a value.

    A constant threshold would put both series at the same n by definition. A
    rule derived from the data cannot: an all-success series (variance 0)
    narrows its interval far faster than a coin-flip series (variance at its
    maximum), so the same precision target is reached at a different n. The
    assertion is the INEQUALITY, so it stays true if the interval method is ever
    replaced.
    """
    level, target = TEST_PRECISION_TARGET
    horizon = 200

    low_variance = first_sufficient_n(
        consistent_series(horizon), credible_level=level, target_halfwidth=target
    )
    high_variance = first_sufficient_n(
        alternating_series(horizon), credible_level=level, target_halfwidth=target
    )

    assert low_variance is not None and high_variance is not None
    assert low_variance < high_variance, (
        f"a low-variance attribute cleared at n={low_variance} and a "
        f"high-variance one at n={high_variance}; if these were equal the "
        f"threshold would be a constant wearing a function's clothes"
    )
    # And the crossing point is what the verdict agrees with, so the two entry
    # points cannot drift into disagreeing about the same series.
    assert evidence_verdict(
        constructed_evidence(successes=low_variance, failures=0),
        kpi=KPI,
        precision=(level, target),
    ).threshold_met
    assert not evidence_verdict(
        constructed_evidence(successes=low_variance - 1, failures=0),
        kpi=KPI,
        precision=(level, target),
    ).threshold_met


def test_a_series_that_never_gets_there_returns_none_rather_than_its_length():
    """
    "Never became sufficient" and "became sufficient at the very end" are
    different facts. Returning the length would let a caller act on the second
    while the truth was the first.
    """
    assert (
        first_sufficient_n(
            alternating_series(6), credible_level=0.9, target_halfwidth=0.05
        )
        is None
    )


def test_a_tighter_target_needs_more_observations():
    """
    The target is the operator's dial, and it points the way round it should:
    asking for a narrower interval costs more evidence, on the same series.
    """
    series = alternating_series(400)
    loose = first_sufficient_n(series, credible_level=0.9, target_halfwidth=0.2)
    tight = first_sufficient_n(series, credible_level=0.9, target_halfwidth=0.1)
    assert loose is not None and tight is not None and loose < tight


# ---------------------------------------------------------------------------
# 3. The own-evidence type -- the competitor-prior gate, closed by construction
# ---------------------------------------------------------------------------


def test_a_confident_competitor_prior_cannot_clear_the_gate_at_zero_own_observations():
    """
    06-RESEARCH A3's gate clause, and the mutation battery's target (b).

    The prior below implies a mean of 0.85 and a LIVE interval narrow enough to
    clear any reasonable target. It has seen none of our posts. The verdict must
    refuse anyway, because the evidence it measures is the own-evidence type --
    and the refusal must hold HOWEVER narrow the prior is, so the same assertion
    runs against seeds an order of magnitude stronger.
    """
    level, target = TEST_PRECISION_TARGET

    for scale in (1.0, 10.0, 100.0):
        seeded = constructed_posterior(
            successes=0,
            failures=0,
            prior_alpha=17.0 * scale,
            prior_beta=3.0 * scale,
            prior_source=PRIOR_SOURCE_COMPETITOR,
        )
        # The LIVE belief is confident, and confidently narrow.
        live_low, live_high = credible_interval(seeded.alpha, seeded.beta, level=level)
        assert seeded.mean == pytest.approx(0.85)
        assert seeded.n_obs == 0

        verdict = evidence_verdict(
            own_evidence(seeded), kpi=KPI, precision=(level, target)
        )
        assert verdict.threshold_met is False, (
            f"a competitor-seeded prior with a {seeded.mean:.2f} mean and a "
            f"live interval of [{live_low:.3f}, {live_high:.3f}] cleared an "
            f"OWN-evidence gate at n_obs=0. That is CLAUDE.md's named worst "
            f"failure reached through arithmetic."
        )
        assert verdict.n_obs == 0
        assert verdict.prior_source == PRIOR_SOURCE_COMPETITOR
        # The interval on the verdict is the own-evidence one: uniform, because
        # this row has observed nothing.
        assert (verdict.ci_low, verdict.ci_high) == pytest.approx(
            credible_interval(UNINFORMATIVE_BASE, UNINFORMATIVE_BASE, level=level)
        )
        if scale > 1.0:
            assert (live_high - live_low) < (verdict.ci_high - verdict.ci_low), (
                "the blended interval is strictly narrower, which is exactly "
                "why reading it here would be the defect"
            )


def test_the_gate_refuses_a_blended_posterior_by_type():
    """
    The wrong read is UNREPRESENTABLE, not merely forbidden.

    A `PosteriorRecord` carries the blended `alpha`/`beta`, and handing one to
    the gate is a TypeError at the call rather than a plausible number that is
    wrong. This is the control that does not depend on a caller remembering a
    rule -- the shape this project has had to reach for four times, after four
    controls that did.
    """
    record = constructed_posterior(
        successes=0,
        failures=0,
        prior_alpha=17.0,
        prior_beta=3.0,
        prior_source=PRIOR_SOURCE_COMPETITOR,
    )
    with pytest.raises(TypeError) as refusal:
        evidence_verdict(record, kpi=KPI, precision=TEST_PRECISION_TARGET)
    assert "own_evidence" in str(refusal.value)
    assert "PosteriorRecord" in str(refusal.value)


def test_own_evidence_cannot_be_built_outside_its_one_constructor():
    """
    The type is CLOSED, asserted rather than assumed.

    A hand-built `OwnEvidence` carrying blended figures is the one remaining
    route to the defect, and it refuses. The token is not obfuscation -- a
    determined caller can reach a module-private name -- it is the difference
    between a mistake and a line in a diff that says what it is doing.
    """
    with pytest.raises(OwnEvidenceForged):
        OwnEvidence(
            object(),
            attribute="hook_type",
            value="question",
            alpha=17.0,
            beta=3.0,
            n_obs=0,
            posterior_prob=0.85,
            prior_source=PRIOR_SOURCE_COMPETITOR,
        )


def test_own_evidence_carries_no_blended_parameters_at_all():
    """
    Absence, not disuse. A field holding the blended alpha/beta would be a field
    somebody eventually reads -- and `posterior_prob`, which IS carried because
    REQ-006 needs it, is never on either side of the threshold comparison.
    """
    fields = {f.name for f in dataclasses.fields(OwnEvidence)}
    assert fields == {
        "attribute",
        "value",
        "alpha",
        "beta",
        "n_obs",
        "posterior_prob",
        "prior_source",
    }
    assert not any("prior_alpha" in name or "blended" in name for name in fields)

    # The blended mean does not move the clearance: two records with identical
    # own evidence and wildly different priors get the same threshold answer.
    level, target = TEST_PRECISION_TARGET
    plain = evidence_verdict(
        constructed_evidence(successes=30, failures=0),
        kpi=KPI,
        precision=(level, target),
    )
    seeded = evidence_verdict(
        own_evidence(
            constructed_posterior(
                successes=30,
                failures=0,
                prior_alpha=17.0,
                prior_beta=3.0,
                prior_source=PRIOR_SOURCE_COMPETITOR,
            )
        ),
        kpi=KPI,
        precision=(level, target),
    )
    assert plain.observed_halfwidth == pytest.approx(seeded.observed_halfwidth)
    assert plain.threshold_met == seeded.threshold_met
    assert plain.posterior_prob != pytest.approx(seeded.posterior_prob), (
        "the belief strengths DO differ -- which is why carrying the blended "
        "mean beside the count is useful and reading it as sufficiency is not"
    )


def test_own_evidence_strips_the_prior_and_keeps_only_our_observations():
    seeded = constructed_posterior(
        successes=4,
        failures=1,
        prior_alpha=17.0,
        prior_beta=3.0,
        prior_source=PRIOR_SOURCE_COMPETITOR,
    )
    evidence = own_evidence(seeded)
    assert (evidence.alpha, evidence.beta) == (
        UNINFORMATIVE_BASE + 4,
        UNINFORMATIVE_BASE + 1,
    )
    assert evidence.n_obs == 5


@pytest.mark.parametrize(
    "record",
    [
        # n_obs inflated past the own-evidence mass: the shape a hand-written
        # row or a second write path would produce.
        PosteriorRecord(
            id=0,
            scope="global",
            attribute="format",
            value="single_image",
            alpha=2.0,
            beta=1.0,
            n_obs=40,
            prior_source=PRIOR_SOURCE_UNINFORMATIVE,
            prior_alpha=1.0,
            prior_beta=1.0,
        ),
        # alpha below its own prior: own evidence cannot be negative.
        PosteriorRecord(
            id=0,
            scope="global",
            attribute="format",
            value="single_image",
            alpha=2.0,
            beta=1.0,
            n_obs=0,
            prior_source=PRIOR_SOURCE_COMPETITOR,
            prior_alpha=17.0,
            prior_beta=3.0,
        ),
    ],
)
def test_a_row_whose_provenance_does_not_add_up_refuses(record):
    """
    The constructor refuses rather than measuring evidence whose origin it
    cannot account for. An inflated `n_obs` is the single cheapest way to walk a
    belief through REQ-005, and the arithmetic that would catch it exists only
    if somebody checks it.

    This audit is also what makes the "skip the subtraction" mutation fail
    LOUDLY: the subtraction and the audit live in the same function, so a
    version that passed the blended parameters through would immediately
    disagree with `n_obs`.
    """
    with pytest.raises(EvidenceProvenanceBroken):
        own_evidence(record)


# ---------------------------------------------------------------------------
# 4. The verdict object
# ---------------------------------------------------------------------------


def test_the_verdict_carries_the_evidence_count_beside_the_clearance():
    """
    REQ-005 and REQ-006 ask different questions, and a caller must hold both
    answers at once. `n_obs` (how much of our own evidence) and
    `posterior_prob` (how strong the belief) travel on ONE frozen object with
    the interval that produced the verdict.
    """
    verdict = evidence_verdict(
        constructed_evidence(successes=6, failures=2),
        kpi=KPI,
        precision=TEST_PRECISION_TARGET,
    )
    fields = {f.name for f in dataclasses.fields(EvidenceVerdict)}
    assert REQUIRED_VERDICT_FIELDS <= fields, REQUIRED_VERDICT_FIELDS - fields
    assert verdict.n_obs == 8
    assert verdict.posterior_prob == pytest.approx(7.0 / 10.0)
    assert verdict.ci_low < verdict.posterior_prob < verdict.ci_high
    assert verdict.observed_halfwidth == pytest.approx(
        (verdict.ci_high - verdict.ci_low) / 2.0
    )
    assert verdict.kpi == KPI


def test_a_verdict_has_no_truthiness_to_read():
    """
    `if verdict:` on a plain dataclass is true always, so a caller who wrote it
    would have built a gate that never refuses. The absence of `__bool__` and
    `__len__` makes that a thing somebody has to type deliberately, and it is
    asserted on the CLASS -- an instance test would pass against a class
    defining `__bool__` to return True.
    """
    assert "__bool__" not in vars(EvidenceVerdict)
    assert "__len__" not in vars(EvidenceVerdict)
    assert "__bool__" not in vars(OwnEvidence)
    assert "__len__" not in vars(OwnEvidence)

    verdict = evidence_verdict(
        constructed_evidence(successes=1, failures=1),
        kpi=KPI,
        precision=TEST_PRECISION_TARGET,
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        verdict.threshold_met = True  # type: ignore[misc]


# ---------------------------------------------------------------------------
# 5. The production path refuses (fail-closed)
# ---------------------------------------------------------------------------


def _unset(monkeypatch, key, value=None):
    """
    Put ONE governance key back in its unset state for this test.

    Injected rather than read off disk, since 2026-09-19: the operator ratified
    every Phase 6 number that day and every test reaching a refusal by finding a
    null file went red at once. The fail-closed behaviour has not changed and
    has not stopped mattering -- a number can be cleared and a fresh deployment
    starts with none of them set -- so the state under test is now supplied.

    Patching the parsed cache is sound for these paths because none of them
    launches a pipeline stage. A stage launch calls `get_spend_cap(refresh=True)`
    which RE-READS THE FILE and discards this patch; where that happens, the
    temp-file form in `tests/test_learning_cycle.py::withhold_governance` is the
    one to copy.
    """
    settings.load_invariants(refresh=True)
    patched = dict(settings.load_invariants())
    patched[key] = value
    monkeypatch.setattr(settings, "_cache", patched)


def test_consulting_the_rule_with_no_precision_target_set_refuses(monkeypatch):
    """
    A verdict asked for without an explicit precision REFUSES when no target is
    configured -- absent is "nobody has said how precise is precise enough",
    never "any precision will do".

    `evidence_thresholds` was `{}` on disk until the operator filled in all
    three KPIs on 2026-09-19, so the empty map is injected now. Still the live
    case rather than a museum piece: a KPI added to the vocabulary tomorrow has
    no entry until somebody writes one, and this is what happens then.

    This is the only test in this file that does not pass `precision=`.
    """
    _unset(monkeypatch, "evidence_thresholds", {})
    assert settings.get_evidence_thresholds() == {}
    with pytest.raises(EvidencePrecisionNotSet):
        evidence_verdict(constructed_evidence(successes=50, failures=0), kpi=KPI)


def test_the_precision_getter_has_exactly_one_caller_in_production():
    """
    The single consultation point, checked against DISK rather than a list.

    Every production package is walked and every call site of
    `get_evidence_precision` is collected. A second caller would be a second
    place the precision target can be defaulted, mistyped, or wrapped in a
    `try/except` that falls back -- and the fallback is always the constant
    REQ-005 forbids.
    """
    from tests.test_permission_discipline import PRODUCTION_PACKAGES

    files: list[pathlib.Path] = []
    for package in PRODUCTION_PACKAGES:
        files.extend(sorted((REPO_ROOT / package).rglob("*.py")))
    files.extend(sorted(REPO_ROOT.glob("*.py")))
    assert files, "the production scan found no files -- the scan itself is broken"

    callers: dict[str, list[str]] = {}
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Attribute):
                name = node.func.attr
            elif isinstance(node.func, ast.Name):
                name = node.func.id
            else:
                continue
            if name == "get_evidence_precision":
                key = str(path.relative_to(REPO_ROOT)).replace("\\", "/")
                callers.setdefault(key, []).append(ast.unparse(node))

    # THREE deliberate callers now. The census has been wrong twice by being
    # left behind, so each entry says what it is and why it does not weaken the
    # discipline this test guards -- which is NOT "few callers" but "no caller
    # defaults, mistypes, or falls back to the constant REQ-005 forbids".
    #
    #   learning/evidence.py      -- the consultation point itself.
    #   sandbox/validity_report.py -- Phase 8's validity report, consulting the
    #     same target for VALIDITY_KPI (added by 1d7f21c; the assertion said one
    #     caller until 2026-09-12, a census that outlived the second call site).
    #   ops/validate_invariants.py -- the operator CLI added 2026-09-19, whose
    #     whole purpose is to call every governance getter and report whether it
    #     RESOLVES. It catches `InvariantNotSet` and records the key as a
    #     problem, which is the OPPOSITE of the fallback this test exists to
    #     prevent: it never consumes the value for a decision, it prints whether
    #     one is readable. A tool that could not call the getter could not
    #     answer the question it was built to answer.
    assert sorted(callers) == [
        "learning/evidence.py",
        "ops/validate_invariants.py",
        "sandbox/validity_report.py",
    ], callers
    assert len(callers["learning/evidence.py"]) == 1, callers
    assert len(callers["sandbox/validity_report.py"]) == 1, callers
    assert len(callers["ops/validate_invariants.py"]) == 1, callers


# ---------------------------------------------------------------------------
# 6. The AST literal scan (REQ-005's structural clause) and its teeth
# ---------------------------------------------------------------------------

#: The ONLY numeric values `learning/evidence.py` may contain, by value.
#:
#: 0 and 1 are the additive and multiplicative identities and the bounds of a
#: probability; 2 is what "half a width" divides by. None of the three can be an
#: observation count that means anything: a threshold of "0, 1 or 2
#: observations" is not the "~20-30" REQ-005 guards against, and a rule that
#: fired at n=1 would fail the single-post test above long before this scan
#: mattered.
#:
#: Everything else is forbidden OUTRIGHT -- including a tolerance constant,
#: which is why `own_evidence` uses `math.isclose` instead of a literal epsilon.
#: A whitelist with room in it is a place to hide.
STRUCTURAL_LITERALS = frozenset({0, 1, 2})


def numeric_literals(source: str) -> list[str]:
    """
    Every non-structural numeric literal in a module, function bodies included.

    The WHOLE module is walked, not a named list of functions. A scan scoped to
    a hand-maintained set of function names stops covering the function added
    after it was written, which has silently happened twice in this repository;
    scoping to the parsed FILE means a new helper is covered the moment it
    exists, which the test below asserts by planting one.

    Docstrings and comments are not numeric constants and never appear here, so
    prose may keep saying "20-30" while code may not contain it.
    """
    offenders: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Constant):
            continue
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            continue
        if node.value in STRUCTURAL_LITERALS:
            continue
        offenders.append(repr(node.value))
    return offenders


def test_no_numeric_count_literal_exists_in_the_derivation_module():
    """
    REQ-005's structural clause. The threshold cannot be read from a constant
    because there is no constant in the file to read it from.
    """
    offenders = numeric_literals(EVIDENCE_PATH.read_text(encoding="utf-8"))
    assert offenders == [], (
        f"learning/evidence.py carries non-structural numeric literals "
        f"{offenders}. REQ-005's threshold must be DERIVED; a number here is "
        f"the constant the requirement forbids, whatever it is called."
    )


@pytest.mark.parametrize("smuggled", ["20", "25", "30", "8", "0.8", "1e-9", "-5"])
def test_the_literal_scanner_catches_a_smuggled_count(smuggled):
    """
    The teeth test. Every shape the laundering can take -- an inline comparison,
    a module constant, a default argument, a range bound -- is caught, because
    the ones that are not caught are the ones somebody uses.
    """
    assert numeric_literals(f"def f(n):\n    return n >= {smuggled}\n")
    assert numeric_literals(f"MIN_OBSERVATIONS = {smuggled}\n")
    assert numeric_literals(f"def f(n, floor={smuggled}):\n    return n >= floor\n")
    assert numeric_literals(f"def f(n):\n    return range({smuggled})\n")


def test_the_literal_scanner_catches_a_count_planted_in_the_real_module():
    """
    Scope derived from DISK, proven by planting rather than by inspection.

    A function appended to the real source -- one this test did not know about
    when it was written, which is the case that matters -- is scanned, because
    the scan walks the parsed file rather than a list of names somebody
    maintains. Two of this repository's scans silently stopped covering a
    package by exactly the mechanism this rules out.
    """
    source = EVIDENCE_PATH.read_text(encoding="utf-8")
    assert numeric_literals(source) == []
    planted = source + "\n\ndef _added_later(n):\n    return n >= 25\n"
    assert numeric_literals(planted) == ["25"]


def test_the_literal_scanner_does_not_flag_the_structural_values():
    """
    The narrowing must not have been bought by making the scan un-runnable: the
    shapes the module legitimately contains stay silent, or the check becomes
    noise somebody deletes.
    """
    assert not numeric_literals("BASE = 1.0\n")
    assert not numeric_literals("def f(a, b):\n    return (b - a) / 2.0\n")
    assert not numeric_literals("def f(x):\n    return 0 <= x <= 1\n")
    assert not numeric_literals('"""A docstring saying 20-30 observations."""\n')


# ---------------------------------------------------------------------------
# 7. Small n, where the interval most needs to be honest
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("n", [1, 2, 3])
def test_the_interval_is_exact_at_the_smallest_n_and_refuses_there(n):
    """
    The interval method's error behaviour at very small n, measured against
    CLOSED FORMS rather than asserted to be fine.

    06-RESEARCH's Don't-Hand-Roll table rejects a normal approximation precisely
    because it is measurably wrong at small n, "which is precisely when REQ-006
    most needs the interval to be honest" -- and small n is every n this project
    has. `learning.posteriors.credible_interval` is the exact interval
    (regularized incomplete beta, bisected), so the check here is against
    Beta(n+1, 1), whose CDF is x^(n+1) and whose q-quantile is therefore
    q^(1/(n+1)) in closed form.

    The measured error is the bisection tolerance and nothing else. And at every
    one of these n the verdict REFUSES, which is the honest answer: three posts
    is not evidence about an attribute.
    """
    level, target = TEST_PRECISION_TARGET
    tail = (1.0 - level) / 2.0
    low, high = credible_interval(UNINFORMATIVE_BASE + n, UNINFORMATIVE_BASE, level=level)
    assert low == pytest.approx(tail ** (1.0 / (n + 1.0)), abs=1e-9)
    assert high == pytest.approx((1.0 - tail) ** (1.0 / (n + 1.0)), abs=1e-9)

    verdict = evidence_verdict(
        constructed_evidence(successes=n, failures=0),
        kpi=KPI,
        precision=(level, target),
    )
    assert verdict.threshold_met is False
    assert verdict.observed_halfwidth == pytest.approx((high - low) / 2.0)
    assert math.isfinite(verdict.observed_halfwidth)


# ---------------------------------------------------------------------------
# 8. The same gate against real rows written by the real writers
# ---------------------------------------------------------------------------


def test_the_gate_reads_rows_the_real_writers_produced(clean_b5_tables, monkeypatch):
    """
    The in-memory record shape, pinned to what `seed_prior` and
    `update_posterior` actually write.

    Constructed rows, and the competitor weight is injected into the parsed
    cache rather than written to `config/invariants.yaml` -- that key is null on
    disk and no test in this repository may change it there.
    """
    conn = clean_b5_tables
    settings.load_invariants(refresh=True)
    patched = dict(settings.load_invariants())
    patched["competitor_prior_weight"] = 40.0
    monkeypatch.setattr(settings, "_cache", patched)

    level, target = TEST_PRECISION_TARGET
    seed_prior(
        conn,
        scope="global",
        attribute="hook_type",
        value="question",
        alpha0=17.0,
        beta0=3.0,
    )
    seeded = read_posterior(conn, scope="global", attribute="hook_type", value="question")
    assert seeded is not None
    assert not evidence_verdict(
        own_evidence(seeded), kpi=KPI, precision=(level, target)
    ).threshold_met, "a seeded prior alone is never sufficient"

    update_posterior(
        conn,
        scope="global",
        attribute="hook_type",
        value="question",
        successes=40,
        failures=0,
    )
    evidenced = read_posterior(
        conn, scope="global", attribute="hook_type", value="question"
    )
    assert evidenced is not None
    verdict = evidence_verdict(
        own_evidence(evidenced), kpi=KPI, precision=(level, target)
    )
    assert verdict.n_obs == 40
    assert verdict.prior_source == PRIOR_SOURCE_COMPETITOR
    assert verdict.threshold_met is True, (
        "own observations, and only own observations, are what move this gate"
    )
    assert (own_evidence(evidenced).alpha, own_evidence(evidenced).beta) == (
        UNINFORMATIVE_BASE + 40,
        UNINFORMATIVE_BASE,
    )
