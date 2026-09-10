"""
Criterion 5's honesty control: predictive validity is UNKNOWN, and says so.

WHAT THIS MODULE REFUSES TO DO
--------------------------------
Claim that the sandbox predicts anything.

The ROADMAP is explicit that LLM-simulated audience response is `[M]` at best as
a predictor -- simulated respondents show low variance, reproduce training-data
stereotypes, and shift with prompt framing. D-61 removed the sandbox's authority
for that reason. What remains is the obligation to say, in an artefact somebody
can read, that nobody knows whether any of it works.

Production holds ZERO matured `post_scores` rows, so today there is not one
publication on which a sandbox prediction can be compared against an outcome.
Every branch below the evidence floor returns `status="unknown"`,
unconditionally, and no branch anywhere returns a number the caller could read as
validity while the floor is unmet.

AN ARTEFACT A LATER PHASE UPDATES, NOT REPLACES
-------------------------------------------------
Criterion 5 says the report is what a later phase UPDATES. That is a structural
contract, not an intention, and it is spelled out here so the next hand can honour
it without guessing:

  * `REPORT_ID` is the artefact's stable identity. It is on every report this
    module produces, in both statuses, so a later phase's row supersedes this
    one rather than sitting beside it under a different name.
  * `predictive_validity_report` is the SAME entry point in both worlds. It does
    not gain a sibling called `real_predictive_validity_report` once data
    exists; `status` flips from `"unknown"` to `"measured"` and the caller is
    unchanged. `test_sandbox_validity_report.py` exercises BOTH branches, so
    "the measured branch works" is observed rather than promised -- which is what
    stops this function from being permanently hardcoded to "unknown".
  * `render_for_operator` renders both statuses through ONE code path, so a
    later phase changes no rendering. A second renderer for the real case is how
    the unknown case quietly stops being displayed.

WHERE THE FLOOR COMES FROM, AND WHY IT IS NOT A NEW CONSTANT
--------------------------------------------------------------
"How many observations before a number may be trusted" is REQ-005's question and
this project has already answered it once, in `learning/evidence.py`: NOT with a
count, but with an operator PRECISION TARGET, against which the threshold `n*` is
whatever n the data's own variance needs before its credible interval is that
narrow. A low-variance series clears early; a coin-flip series needs several
times as many observations.

That machinery is CITED here, not duplicated. `first_sufficient_n` is called on
the agreement series itself, so the floor for this report is derived from this
report's own data. Writing `if n_pairs >= 25:` would have been a new literal
constant answering a question the project had already answered better -- and a
constant is exactly the shape an `[M]` uses to become a fact.

`evidence_thresholds` is `{}` today, so the production path cannot even ask what
precision is required. That is ALSO reported as `unknown`, with the reason named,
rather than raised: a report that raises is a report nobody reads, and "nobody
has said how precise is precise enough" is a true and useful thing for an
operator to be told.

THE AGREEMENT SERIES, AND ITS `[ASSUMED]` LABEL
------------------------------------------------
`[ASSUMED]`, and the label is load-bearing. Reducing a real-valued prediction and
a real-valued outcome to one boolean per publication requires a rule, and this
one -- did the sandbox put this post on the same side of the calibration set's
OWN median as the world did -- is a reasonable choice that no requirement, brief
section or measurement in this project mandates. The median is computed from the
observed set rather than fixed, so no cut point is smuggled in as a constant, but
the CHOICE of a median split is still a choice.

It is documented rather than buried because the number it produces is a
`median-split agreement rate` and NOT a validity coefficient, and the difference
is precisely the `[M]`-into-fact hop CLAUDE.md names. `ValidityReport.note` says
so in the artefact itself, where a reader who never opens this file will see it.

REQ-033
---------
The measured half arrives only through
`learning.scorecards.read_matured_post_scores`; the synthetic half only through
`sandbox.calibration.panel_mean_by_publication`. They are never averaged. The one
number produced from both is an agreement RATE -- a statement about the sandbox,
not about the content -- and nothing here writes any table at all.
"""

from __future__ import annotations

import dataclasses
import statistics
from typing import Literal

from config.settings import EvidencePrecisionNotSet, get_evidence_precision
from learning.evidence import first_sufficient_n
from learning.scorecards import read_matured_post_scores
from sandbox.calibration import panel_mean_by_publication

__all__ = [
    "REPORT_ID",
    "VALIDITY_KPI",
    "ValidityReport",
    "predictive_validity_report",
    "render_for_operator",
]

#: The artefact's stable identity. Criterion 5's "a later phase UPDATES this
#: report" is only meaningful if there is something to update -- a name a later
#: row can supersede rather than sit beside.
REPORT_ID = "sandbox-predictive-validity"

#: The KPI key under which an operator would state how precise this number must
#: be before it may be trusted (`evidence_thresholds` in `invariants.yaml`).
#: Absent today, like every other entry in that mapping.
VALIDITY_KPI = "sandbox_agreement"

_UNKNOWN_PREFIX = (
    "UNKNOWN. The sandbox has not been shown to predict anything, and this "
    "report does not claim otherwise."
)


@dataclasses.dataclass(frozen=True)
class ValidityReport:
    """
    What is known about whether the sandbox predicts real outcomes. Today: nothing.

    Frozen, and with NEITHER `__bool__` NOR `__len__`, for the reason every other
    record in this system carries the prohibition: Python makes each instance
    truthy, so `if report:` would read as "we have validity" on a report whose
    entire content is that we do not.

    `agreement_rate` is `None` in the `unknown` status and that is not a zero.
    "No measurement" and "measured, and the sandbox agreed with reality never"
    are opposite facts, and an `Optional` is the only spelling that keeps them
    apart -- `MaturedPostScore`'s argument about `composite_score`, and the same
    stakes.
    """

    #: The artefact identity a later phase's row supersedes. See module docstring.
    report_id: str
    status: Literal["unknown", "measured"]
    #: Publications carrying BOTH a matured `composite_score` and a panel verdict.
    n_correlated_pairs: int
    #: `n*` from REQ-005's machinery, or `None` when it could not be derived.
    evidence_floor: int | None
    #: The median-split agreement rate. `None` unless `status == "measured"`.
    agreement_rate: float | None
    #: Why this report says what it says, in the artefact rather than in a log.
    note: str

    def __post_init__(self) -> None:
        # The one invariant that would make this artefact a lie. Checked at
        # construction rather than trusted to the branches above, because the
        # branches are what a later phase edits.
        if self.status == "unknown" and self.agreement_rate is not None:
            raise ValueError(
                f"a report with status='unknown' carries agreement_rate="
                f"{self.agreement_rate!r}. Criterion 5: no code path may claim "
                f"a validity number today, and a number attached to 'unknown' "
                f"is a number somebody reads without the word."
            )
        if self.status == "measured" and self.agreement_rate is None:
            raise ValueError(
                "a report with status='measured' carries no number, which is "
                "'unknown' wearing the other label."
            )


def _agreement_series(pairs) -> list[bool]:
    """
    One boolean per publication: same side of the set's OWN median, or not.

    `[ASSUMED]` -- see the module docstring. The medians are computed from the
    observed values rather than fixed, so no cut point enters as a constant, but
    the choice of a median split is a modelling decision this project has not
    ratified anywhere.

    Ties (a value exactly at its median) are counted as ABOVE on both sides, so
    the rule is applied identically to prediction and outcome. A tie-breaking
    rule that differed between the two would manufacture agreement or
    disagreement out of the tie alone.
    """
    predicted = [predicted for predicted, _ in pairs]
    measured = [measured for _, measured in pairs]
    predicted_median = statistics.median(predicted)
    measured_median = statistics.median(measured)
    return [
        (p >= predicted_median) == (m >= measured_median) for p, m in pairs
    ]


def _unknown(n_pairs: int, evidence_floor: int | None, reason: str) -> ValidityReport:
    return ValidityReport(
        report_id=REPORT_ID,
        status="unknown",
        n_correlated_pairs=n_pairs,
        evidence_floor=evidence_floor,
        agreement_rate=None,
        note=f"{_UNKNOWN_PREFIX} {reason}",
    )


def predictive_validity_report(
    conn,
    *,
    asset_id: int,
    persona_version: str,
    precision: tuple[float, float] | None = None,
) -> ValidityReport:
    """
    Does the sandbox predict what actually happened? Today, and honestly: unknown.

    Counts the publications carrying BOTH a matured `post_scores` row (through
    plan 08-02's single ACCESSOR, so REQ-004's maturation filter cannot be
    bypassed) and a panel verdict under `persona_version` (through
    `sandbox.calibration.panel_mean_by_publication`, so the panel's own summary
    row cannot vote alongside its members). Returns `status="unknown"` whenever
    that count sits below the evidence floor derived from the agreement series'
    own variance -- which today is every call, because the count is zero.

    `precision` is `(credible_level, target_halfwidth)`, supplied explicitly by
    every test here on the convention `evidence_verdict` set: a test that
    inherited the production value would be proving the configuration rather than
    the rule. When it is NOT supplied it is resolved from
    `config.settings.get_evidence_precision(VALIDITY_KPI)`, which raises today
    because `evidence_thresholds` is `{}` -- and that refusal is CAUGHT and
    reported as `unknown` with its reason named, not propagated. A report that
    raises is a report nobody reads, and "nobody has said how precise is precise
    enough" is a true and useful thing to tell an operator.

    Writes nothing, anywhere.
    """
    measured = {
        score.publication_id: score.composite_score
        for score in read_matured_post_scores(conn, asset_id=asset_id)
        if score.composite_score is not None
    }
    predicted = panel_mean_by_publication(
        conn, asset_id=asset_id, persona_version=persona_version
    )
    publication_ids = sorted(set(measured) & set(predicted))
    pairs = [(predicted[pid], measured[pid]) for pid in publication_ids]
    n_pairs = len(pairs)

    if n_pairs == 0:
        return _unknown(
            0,
            None,
            f"No publication under asset {asset_id} carries both a matured "
            f"composite_score and a {persona_version!r} panel verdict, so "
            f"nothing has been compared. This is the state of production: the "
            f"sandbox has made predictions about content whose real outcome no "
            f"maturation window has yet closed on (REQ-004).",
        )

    if precision is None:
        try:
            credible_level, target_halfwidth = get_evidence_precision(VALIDITY_KPI)
        except EvidencePrecisionNotSet:
            return _unknown(
                n_pairs,
                None,
                f"{n_pairs} correlated pair(s) exist, but evidence_thresholds "
                f"has no precision target for {VALIDITY_KPI!r} in "
                f"config/invariants.yaml, so how narrow this number's credible "
                f"interval must be before it may be trusted is a question "
                f"nobody has answered (EvidencePrecisionNotSet, REQ-005). "
                f"Reporting a rate anyway is how an unqualified number becomes "
                f"a cited one.",
            )
    else:
        credible_level, target_halfwidth = precision

    series = _agreement_series(pairs)
    floor = first_sufficient_n(
        series, credible_level=credible_level, target_halfwidth=target_halfwidth
    )

    if floor is None:
        return _unknown(
            n_pairs,
            None,
            f"{n_pairs} correlated pair(s) were compared and the agreement "
            f"series never narrowed to the operator's target half-width of "
            f"{target_halfwidth} at the {credible_level:.0%} level. REQ-005's "
            f"threshold is an interval width rather than a count, so 'we have "
            f"enough posts' is not something this report can conclude from "
            f"n alone -- a near-even split needs several times as many "
            f"observations as a consistent one.",
        )

    agreement_rate = sum(1 for agreed in series if agreed) / n_pairs
    return ValidityReport(
        report_id=REPORT_ID,
        status="measured",
        n_correlated_pairs=n_pairs,
        evidence_floor=floor,
        agreement_rate=agreement_rate,
        note=(
            f"MEASURED over {n_pairs} correlated pair(s); the agreement series "
            f"reached the operator's precision target after {floor}. This is a "
            f"MEDIAN-SPLIT AGREEMENT RATE, [ASSUMED] (see the module docstring), "
            f"not a validity coefficient and not a probability that the sandbox "
            f"is right about the next post. It says how often the sandbox put a "
            f"post on the same side of this set's own median as the world did."
        ),
    )


def render_for_operator(report: ValidityReport) -> str:
    """
    ONE renderer for both statuses. A later phase changes nothing here.

    A second renderer written for the measured case is how the unknown case
    quietly stops being displayed -- and the unknown case is the one criterion 5
    exists to keep in front of somebody. So the status is a line, not a branch,
    and the number is a line that reads "not established" when there is none.
    """
    rate = (
        "not established"
        if report.agreement_rate is None
        else f"{report.agreement_rate:.1%}"
    )
    floor = "not derived" if report.evidence_floor is None else str(report.evidence_floor)
    return "\n".join(
        [
            f"[{report.report_id}] predictive validity: {report.status.upper()}",
            f"  correlated pairs      : {report.n_correlated_pairs}",
            f"  evidence floor (n*)   : {floor}",
            f"  median-split agreement: {rate}",
            # LABELLED, like every line above it. An unlabelled trailing
            # paragraph is the line a later renderer drops as decoration -- and
            # it is the line carrying the [ASSUMED] disclaimer and the reason
            # this report says what it says.
            f"  why                   : {report.note}",
        ]
    )
