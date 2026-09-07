"""
REQ-005's evidence threshold as a STOPPING RULE, not a count.

The requirement says "~20-30 observations of the relevant attribute, computed
from that attribute's own observed variance rather than hardcoded", and its
verification text asks for two separate proofs: a behavioural one (below the
threshold nothing fires, above it with a real effect something does) and a
STRUCTURAL one -- "the threshold is derived from observed variance, not read
from a constant".

The structural half is the hard one, and it is the reason this module exists
rather than a two-line comparison living wherever promotion happens.

WHAT IS DERIVED, AND FROM WHAT
--------------------------------
No count is stored anywhere. The operator sets a PRECISION TARGET per KPI --
`(credible_level, target_halfwidth)` in `evidence_thresholds` -- and the
threshold `n*` is whatever n the data itself needs before its own credible
interval is that narrow. A low-variance attribute (our posts carrying it nearly
always beat the channel median, or nearly always lose) narrows fast and clears
early; a coin-flip attribute needs several times as many observations for the
same interval. That difference IS "derived from the attribute's own observed
variance", and it is asserted directly in the tests by comparing the two
crossing points rather than by trusting the formula's shape.

`[ASSUMED]`, and this label is load-bearing. The credible-interval half-width
formulation is 06-RESEARCH's Assumption A1: standard statistics, but sourced
from no requirement, no brief section and no measurement this project has taken.
The brief states the PROPERTY (MEDIA_SYSTEM_BRIEF.md:433) and gives no method.
An operator has to confirm this is the rule they want, and the numbers that
parameterize it are theirs -- `evidence_thresholds` ships `{}` and
`get_evidence_precision` refuses, so nothing in production can consult this
module without somebody having decided first.

THE OWN-EVIDENCE INTERVAL, WHICH IS THE WHOLE POINT
-----------------------------------------------------
The interval this rule measures is NOT the posterior's live interval. It is the
interval of the OWN-observation evidence alone:

    own_alpha = UNINFORMATIVE_BASE + (alpha - prior_alpha)
    own_beta  = UNINFORMATIVE_BASE + (beta  - prior_beta)

A competitor-seeded prior moves `alpha`/`beta` and can make the LIVE interval
arbitrarily narrow while `n_obs` is still zero. Reading that interval would let
other people's audiences satisfy a threshold whose entire purpose is to count
OURS -- CLAUDE.md's named worst failure (an `[M]` laundered into a fact) reached
through arithmetic instead of prose, and 06-RESEARCH A3's gate clause in one
line. `learning/posteriors.py` built the provenance columns so this subtraction
is possible; this module is where the provenance is actually SPENT. Provenance
that is stored and never read at the gate is decoration.

WHY THAT IS A TYPE AND NOT A RULE
-----------------------------------
"Read the own-evidence interval, never the blended one" is a rule a caller has
to remember, and this project has been bitten four separate times by controls
that depended on somebody remembering: the single WRITER that had to become a
single ACCESSOR (REQ-006), the prompt delimiters that had to refuse forgery
rather than document it, the winsorization band that bounded its input instead
of its output, and the permission scanner whose package list quietly stopped
covering a package.

So `evidence_verdict` does not accept a `PosteriorRecord` AT ALL. It accepts
`OwnEvidence`, which:

  * carries the own-observation counts and nothing that could be mistaken for
    them -- the blended `alpha`/`beta` are not on it in any form;
  * can be constructed in EXACTLY ONE PLACE, `own_evidence()`, enforced by a
    module-private construction token (`tests/test_prompt_delimiter_forgery.py`
    is the precedent: a marker that refuses forgery beats a marker that
    documents it); and
  * makes handing the gate a blended posterior a TypeError at the call, rather
    than a plausible number that is wrong.

The consistency between the two halves is CHECKED inside that one constructor,
not assumed: a row whose `n_obs` disagrees with its own-evidence mass has had
its provenance broken by something, and a gate that quietly went on computing
would be reporting a number about a row it does not understand. That check is
also what makes the "consult the blended interval instead" mutation fail LOUDLY
-- the subtraction and the audit live in the same place, so removing the
subtraction breaks the audit.

WHAT THIS MODULE DOES NOT DECIDE
----------------------------------
Whether a belief is STRONG (`playbook_rule_threshold`, null, REQ-006) is a
different question on a different number, and `EvidenceVerdict` deliberately
carries `posterior_prob` beside `n_obs` so a caller holds both halves at once
rather than reading one and forgetting the other.

`evidence_verdict` is the SINGLE threshold-consultation symbol. 06-04's
promotion and demotion must both import this one name -- REQ-023's symmetry is
verifiable only if there is one thing to point at. A second, kinder copy of this
rule on the demotion side is how a system stops demoting what it happily
promotes.

CONSTRUCTED DATA
------------------
Nothing here has been exercised against a measured observation. Production holds
zero `posteriors` rows and zero `post_scores` rows (verified 2026-09-06). Every
crossing point in the tests was produced by a series the test wrote.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Iterable

from config.settings import EvidencePrecisionNotSet, get_evidence_precision
from learning.posteriors import PosteriorRecord, credible_interval

__all__ = [
    "EvidenceInsufficient",
    "EvidencePrecisionNotSet",
    "EvidenceProvenanceBroken",
    "EvidenceVerdict",
    "OwnEvidence",
    "OwnEvidenceForged",
    "REQUIRED_VERDICT_FIELDS",
    "UNINFORMATIVE_BASE",
    "evidence_verdict",
    "first_sufficient_n",
    "own_evidence",
]


#: The Beta parameters of a belief that has seen nothing: Beta(1, 1), uniform.
#:
#: A STRUCTURAL value, and the only numeric literal the derivation path is
#: allowed. It is the additive identity of the Beta-Binomial update -- `alpha`
#: and `beta` count successes and failures ON TOP of it -- not a tuning knob and
#: not a threshold wearing a name. The AST scan in
#: `tests/test_learning_evidence.py` whitelists it explicitly and by value, so a
#: count smuggled in as a module constant does not inherit the exemption.
UNINFORMATIVE_BASE = 1.0

#: Every field a caller must be able to read off a verdict.
#:
#: Asserted against `EvidenceVerdict`'s actual fields, so deleting one to make a
#: caller simpler breaks the test rather than the requirement. `n_obs` and
#: `posterior_prob` are both here for REQ-005's reason: a gate that read
#: clearance without the evidence count in hand is the gate this module exists
#: to prevent.
REQUIRED_VERDICT_FIELDS: frozenset[str] = frozenset(
    {
        "attribute",
        "value",
        "kpi",
        "n_obs",
        "posterior_prob",
        "ci_low",
        "ci_high",
        "observed_halfwidth",
        "target_halfwidth",
        "credible_level",
        "threshold_met",
        "prior_source",
    }
)


class EvidenceInsufficient(Exception):
    """
    REQ-005's refusal: not enough of OUR OWN evidence to justify a change.

    Carries the verdict that produced it, so a caller logging the refusal
    records the observed half-width, the target and `n_obs` rather than the word
    "insufficient". A refusal nobody can audit afterwards is a refusal that gets
    relaxed by whoever next finds it inconvenient.
    """

    def __init__(self, message: str, *, verdict: "EvidenceVerdict") -> None:
        super().__init__(message)
        self.verdict = verdict


class EvidenceProvenanceBroken(Exception):
    """
    A posterior's `n_obs` disagrees with its own-evidence mass.

    `update_posterior` moves `alpha`, `beta` and `n_obs` together and
    `seed_prior` moves none of them; a row where the two disagree was written by
    something else, and this gate cannot honestly say how much of that belief is
    ours. Refusing is the only safe direction: the alternative is a threshold
    computed over evidence of unknown origin, which is the exact confound the
    provenance columns were added to close.
    """


@dataclasses.dataclass(frozen=True)
class EvidenceVerdict:
    """
    One sufficiency answer, with everything it was computed from attached.

    Frozen, and with NEITHER `__bool__` NOR `__len__` -- the same prohibition
    `learning.playbook.PlaybookEntry` and `learning.posteriors.PosteriorRecord`
    carry. `if verdict:` on a dataclass is truthy always, so a caller who wrote
    it would have built a gate that never refuses; the absence of the dunder
    turns that into a decision somebody has to type out.

    `threshold_met` is the answer. `n_obs`, `posterior_prob` and the interval
    are the evidence for it, and they travel together because REQ-005 and
    REQ-006 ask different questions that a caller must not answer with one
    number.
    """

    attribute: str
    value: str
    kpi: str
    #: OUR OWN matured, scored observations. Never a competitor's.
    n_obs: int
    #: The LIVE Beta mean, prior included. Belief strength, never sufficiency.
    posterior_prob: float
    #: The OWN-EVIDENCE interval. Not the live one -- see the module docstring.
    ci_low: float
    ci_high: float
    observed_halfwidth: float
    target_halfwidth: float
    credible_level: float
    threshold_met: bool
    prior_source: str

    def require(self) -> "EvidenceVerdict":
        """
        Return self, or raise `EvidenceInsufficient`. The typed refusal.

        A caller that wants the exception asks for it. A caller that wants to
        report the near-miss reads `threshold_met` and the half-widths. Both
        exist because a promotion path wants the first and an operator digest
        wants the second, and collapsing them would cost one of them.
        """
        if self.threshold_met:
            return self
        raise EvidenceInsufficient(
            f"{self.attribute}={self.value!r} has {self.n_obs} own "
            f"observation(s); its {self.credible_level:.0%} own-evidence "
            f"credible interval is [{self.ci_low:.4f}, {self.ci_high:.4f}], a "
            f"half-width of {self.observed_halfwidth:.4f} against the "
            f"operator's target of {self.target_halfwidth:.4f} for "
            f"{self.kpi!r}. REQ-005: no strategy transition may be justified "
            f"below the threshold, and the threshold is this interval width, "
            f"not a count. prior_source={self.prior_source!r}.",
            verdict=self,
        )


class OwnEvidenceForged(Exception):
    """
    Somebody built an `OwnEvidence` without going through `own_evidence()`.

    The construction token is not obfuscation -- a determined caller can always
    reach a module-private name -- it is the difference between a mistake and a
    decision. Handing the gate blended figures now takes a line that says, in
    the diff, that it is bypassing the one place the prior is subtracted.
    """


#: The single construction key. Passed by `own_evidence()` and nowhere else, so
#: `grep _OWN_EVIDENCE_TOKEN` lists every route to a gate input -- there is one.
_OWN_EVIDENCE_TOKEN = object()


@dataclasses.dataclass(frozen=True)
class OwnEvidence:
    """
    A belief's OWN-observation evidence, with the prior already subtracted out.

    The blended `alpha`/`beta` are ABSENT, not merely unused: a field carrying
    them would be a field somebody eventually reads. `posterior_prob` is here
    because REQ-006's separate question needs it and a caller must hold both
    answers at once -- and it is never on either side of the threshold
    comparison, which `tests/test_learning_evidence.py` asserts directly.

    Constructed only by `own_evidence()`. Frozen, and with no `__bool__` or
    `__len__`, for the reason `PosteriorRecord` and `PlaybookEntry` carry the
    same prohibition.
    """

    #: The construction key. FIRST, so a positional call cannot skip it.
    _token: dataclasses.InitVar[object]

    attribute: str
    value: str
    #: Beta parameters of OUR observations on top of the uninformative base.
    alpha: float
    beta: float
    #: OUR OWN matured, scored observations. Never a competitor's.
    n_obs: int
    #: The LIVE Beta mean, prior included. Belief strength, never sufficiency.
    posterior_prob: float
    prior_source: str

    def __post_init__(self, _token: object) -> None:
        if _token is not _OWN_EVIDENCE_TOKEN:
            raise OwnEvidenceForged(
                "OwnEvidence was constructed outside learning.evidence."
                "own_evidence(). That function is the ONLY place the prior is "
                "subtracted off and the only place the provenance arithmetic is "
                "audited; a hand-built instance is how a blended posterior "
                "reaches a gate that exists to count our own observations."
            )


def own_evidence(record: PosteriorRecord) -> OwnEvidence:
    """
    THE ONE PLACE the prior comes off. The gate's only input is built here.

    The subtraction is this module's whole defence against a confident
    competitor prior, and the audit below it is what makes removing the
    subtraction fail loudly rather than quietly: `n_obs` and the own-evidence
    mass are equal by construction under `update_posterior`/`seed_prior`, so a
    version of this function that skipped the subtraction would immediately
    disagree with `n_obs` and raise.
    """
    own_alpha = UNINFORMATIVE_BASE + (record.alpha - record.prior_alpha)
    own_beta = UNINFORMATIVE_BASE + (record.beta - record.prior_beta)

    if own_alpha < UNINFORMATIVE_BASE or own_beta < UNINFORMATIVE_BASE:
        raise EvidenceProvenanceBroken(
            f"posterior {record.attribute}={record.value!r} has alpha="
            f"{record.alpha} below its prior_alpha={record.prior_alpha} or "
            f"beta={record.beta} below its prior_beta={record.prior_beta}. Own "
            f"evidence cannot be negative; something wrote this row outside "
            f"learning.posteriors."
        )
    implied = (own_alpha - UNINFORMATIVE_BASE) + (own_beta - UNINFORMATIVE_BASE)
    # `math.isclose` rather than a tolerance literal, and the reason is the AST
    # scan over this module: every numeric literal in this file has to be
    # structural, and a tolerance constant is a number a count could hide
    # behind. The stdlib default (rel_tol 1e-09) is floating-point slack on a
    # sum of integers that are equal by construction.
    if not math.isclose(implied, float(record.n_obs)):
        raise EvidenceProvenanceBroken(
            f"posterior {record.attribute}={record.value!r} claims "
            f"n_obs={record.n_obs} but its own-evidence mass is {implied}. "
            f"update_posterior moves alpha, beta and n_obs together and "
            f"seed_prior moves none of them, so a row where they disagree has "
            f"had its provenance broken -- or the prior was never subtracted. "
            f"This gate refuses rather than measuring evidence whose origin it "
            f"cannot account for."
        )
    return OwnEvidence(
        _OWN_EVIDENCE_TOKEN,
        attribute=record.attribute,
        value=record.value,
        alpha=own_alpha,
        beta=own_beta,
        n_obs=record.n_obs,
        posterior_prob=record.mean,
        prior_source=record.prior_source,
    )


def _halfwidth(low: float, high: float) -> float:
    """Half the interval's width. `HALF_DIVISOR` is what 'half' means."""
    return (high - low) / _HALF_DIVISOR


#: A width has two halves. Structural, like `UNINFORMATIVE_BASE`, and named for
#: the same reason: so the AST scan can whitelist geometry without whitelisting
#: an integer that might be a count.
_HALF_DIVISOR = 2.0


def evidence_verdict(
    evidence: OwnEvidence,
    *,
    kpi: str,
    precision: tuple[float, float] | None = None,
) -> EvidenceVerdict:
    """
    The SINGLE threshold consultation. 06-04's promotion and demotion both call this.

    Takes `OwnEvidence`, NOT a `PosteriorRecord`, and refuses anything else by
    type. A caller reaches it through `own_evidence(record)`, which is the one
    place the prior is subtracted -- so "gate on own observations" is a shape
    the API has rather than a rule the caller follows.

    `precision` is `(credible_level, target_halfwidth)`. Supplied explicitly by
    every test in this project -- a test that inherited the production value
    would be proving the configuration rather than the rule, the convention
    Phase 5 set for `exploration_floor` and `competitor_median_min_n`.

    When it is NOT supplied, it is resolved from `config.settings.
    get_evidence_precision`, and THIS IS THE ONLY CALL SITE of that getter in
    the codebase. `evidence_thresholds` is `{}` today, so the production path
    raises `EvidencePrecisionNotSet`: nobody has said how precise is precise
    enough for any KPI, and "absent" must not collapse into "any precision will
    do".
    """
    if not isinstance(evidence, OwnEvidence):
        raise TypeError(
            f"evidence_verdict takes OwnEvidence, got "
            f"{type(evidence).__name__}. Build one with "
            f"learning.evidence.own_evidence(record): a PosteriorRecord carries "
            f"the BLENDED alpha/beta, and a gate reading those would let a "
            f"competitor-seeded prior satisfy a threshold that exists to count "
            f"our own observations (REQ-005, 06-RESEARCH A3)."
        )

    if precision is None:
        credible_level, target_halfwidth = get_evidence_precision(kpi)
    else:
        credible_level, target_halfwidth = precision
        credible_level = float(credible_level)
        target_halfwidth = float(target_halfwidth)

    if not math.isfinite(target_halfwidth) or target_halfwidth <= 0:
        raise ValueError(
            f"target_halfwidth must be positive and finite; got "
            f"{target_halfwidth!r}. A non-positive target is a bar no interval "
            f"can clear, which is a refusal dressed as a number."
        )

    low, high = credible_interval(
        evidence.alpha, evidence.beta, level=credible_level
    )
    observed = _halfwidth(low, high)

    return EvidenceVerdict(
        attribute=evidence.attribute,
        value=evidence.value,
        kpi=kpi,
        n_obs=evidence.n_obs,
        posterior_prob=evidence.posterior_prob,
        ci_low=low,
        ci_high=high,
        observed_halfwidth=observed,
        target_halfwidth=target_halfwidth,
        credible_level=credible_level,
        # The comparison, in full. No count appears on either side: the left is
        # measured from this attribute's own observations and the right is the
        # operator's precision target.
        threshold_met=observed <= target_halfwidth,
        prior_source=evidence.prior_source,
    )


def first_sufficient_n(
    observations: Iterable[bool],
    *,
    credible_level: float,
    target_halfwidth: float,
) -> int | None:
    """
    The smallest prefix of `observations` whose own-evidence interval is narrow enough.

    This is `n*` -- REQ-005's threshold -- computed rather than configured, and
    it is a FUNCTION OF THE SERIES: a run of consistent outcomes narrows the
    interval quickly, a near-even split narrows it slowly, and the two therefore
    cross the operator's target at different n. That is the property the
    requirement names, and the tests assert it by comparing two constructed
    series rather than by reading this body.

    `None` when the supplied series never gets there. Not a large number, not
    the series length: "this evidence never became sufficient" is a different
    fact from "it became sufficient at the end", and a caller must not be able
    to confuse them.
    """
    successes = 0
    failures = 0
    for n, outcome in enumerate(observations, start=1):
        if outcome:
            successes += 1
        else:
            failures += 1
        low, high = credible_interval(
            UNINFORMATIVE_BASE + successes,
            UNINFORMATIVE_BASE + failures,
            level=credible_level,
        )
        if _halfwidth(low, high) <= target_halfwidth:
            return n
    return None
