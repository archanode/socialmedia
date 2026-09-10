"""
D-53.3: the audience is tunable, the VERDICT is not.

A persona parameter may change on ONE justification and no other -- a measured
reduction in prediction error against real published-post KPIs. Never on sandbox
scores. This module is where that rule is a SHAPE rather than a sentence.

THE FAILURE THIS FORECLOSES
-----------------------------
Tune the personas, watch the sandbox scores rise, conclude the personas got more
realistic, repeat. After a few rounds the system has manufactured an audience
that likes whatever it already makes, and every step looked like improvement.
That is Goodhart's law with the measuring instrument inside the optimisation
loop, and it is REQ-007's self-grading failure one level up: the sandbox would be
grading the sandbox.

Nothing about that loop announces itself. The scores really do rise. The only
signal that can tell "the personas got better" apart from "the personas learned
to flatter us" is agreement with something the world did, which is why the sole
input to `apply_persona_tuning` is a `CalibrationEvidence` and why that type can
be built in exactly one place.

WHY A CONSTRUCTION TOKEN AND NOT A CONVENTION
-----------------------------------------------
`learning/evidence.py::OwnEvidence` is the precedent, and its argument transfers
without modification. "Justify a persona change against measured outcomes, never
against sandbox output" is a rule a caller has to REMEMBER, and this project has
been bitten repeatedly by controls that depended on somebody remembering. So the
gate does not accept a number, a dict, or a float pair. It accepts
`CalibrationEvidence`, which

  * can be constructed in exactly one place -- `calibration_evidence()`, the one
    function that joins synthetic verdicts against MATURED `post_scores`; and
  * carries the computed prediction-error metrics ONLY. The per-persona sandbox
    rank scores are ABSENT from the object -- not private, not unused, absent --
    for the reason the blended alpha/beta are absent from `OwnEvidence`: a field
    carrying them is a field somebody eventually reads, and the first caller to
    read one has rebuilt the loop this module exists to break.

`grep _CALIBRATION_EVIDENCE_TOKEN` therefore lists every route to the tuning
gate. There is one.

REQ-033, AT THE ONE PLACE THE TWO SIGNALS MEET
------------------------------------------------
This is the only module in the system that holds a synthetic judgement and a
measured KPI at the same time, so it is the likeliest place for them to blend.
They do not blend here:

  * The measured half arrives ONLY through
    `learning.scorecards.read_matured_post_scores` -- the single ACCESSOR built
    by plan 08-02. No raw `SELECT` against that table is composed here, and the
    accessor's maturation filter (REQ-004) therefore cannot be bypassed by
    anything downstream of it.
  * The synthetic half arrives through this module's own read of
    `sandbox_verdicts`, which is a different query against a different table.
  * They are never averaged. The one number produced from both is an ABSOLUTE
    ERROR -- a statement about the SANDBOX, not about the content -- and it
    flows to `TunedPersonaVersion` and nowhere else. No code path from this
    module reaches `post_scores`, `posteriors`, `playbook`, or strategy
    activation, and `tests/test_sandbox_writer.py` proves that over this file's
    AST rather than over this paragraph.

FAIL-CLOSED TODAY, BY NAME
----------------------------
Production holds ZERO matured `post_scores` rows. There is therefore nothing any
persona could be calibrated against, and the honest behaviour is to refuse every
tuning attempt -- which two null governance keys in `config/invariants.yaml` make
structural rather than incidental:

    persona_tuning_requires_calibration          -> PersonaTuningNotPermitted
    persona_calibration_improvement_threshold    -> CalibrationImprovementThresholdNotSet

Both ship `null`, both refuse by name, and both subclass `InvariantNotSet` so
every `except InvariantNotSet` handler already written keeps catching them. An
operator setting the first to `true` without setting the second still cannot
tune: "somebody said tuning is allowed" and "somebody said how much improvement
counts" are different decisions and this file will not infer one from the other.

WHAT IS OUT OF SCOPE, DELIBERATELY
------------------------------------
There is no live persona-version table and no persistence of a tuning outcome.
`apply_persona_tuning` returns a `TunedPersonaVersion` and writes nothing.

That is not an omission to be filled in casually. With zero real KPIs, ANY
persisted tuning result would be a record of a fit against nothing, and the
record would outlive the memory that it was empty -- the `[M]`-laundered-into-a-
fact failure CLAUDE.md names, arriving through a row rather than a sentence. The
`calibration_set_ref` on the returned object is D-53.3's third bullet ("every
persona version records the calibration set it was fit against") enforced at the
TYPE level so that whoever adds persistence later cannot write a version row
without one: it is sourced only from the evidence and there is no parameter by
which a caller could supply it.

CONSTRUCTED DATA
------------------
Nothing here has been exercised against a measured observation. Every pair in
the tests was written by the test. What is proven is the gate, not a persona.
"""

from __future__ import annotations

import dataclasses
import hashlib

from config.settings import (
    CalibrationImprovementThresholdNotSet,
    PersonaTuningNotPermitted,
    get_persona_calibration_improvement_threshold,
    get_persona_tuning_permission,
)
from learning.scorecards import read_matured_post_scores

__all__ = [
    "CalibrationDidNotImprove",
    "CalibrationEvidence",
    "CalibrationEvidenceForged",
    "CalibrationImprovementThresholdNotSet",
    "CalibrationSetEmpty",
    "CalibrationSetMismatch",
    "PersonaTuningNotPermitted",
    "TunedPersonaVersion",
    "apply_persona_tuning",
    "calibration_evidence",
    "panel_mean_by_publication",
]


class CalibrationEvidenceForged(Exception):
    """
    Somebody built a `CalibrationEvidence` without going through
    `calibration_evidence()`.

    `OwnEvidenceForged`'s argument, unchanged: the token is not obfuscation -- a
    determined caller can always reach a module-private name -- it is the
    difference between a mistake and a decision. Handing the tuning gate numbers
    that never touched a matured KPI now takes a line that says so in the diff.
    """


class CalibrationSetEmpty(Exception):
    """
    No publication carries BOTH a matured score and a verdict from both persona
    versions.

    Raised rather than returning an evidence object with `n_pairs=0`, because a
    mean over an empty set is not a small error -- it is no error at all, and
    every arithmetic spelling of it (`0.0`, `nan`, `sum/max(n,1)`) reads
    downstream as a persona that predicts perfectly. This is the empty-iteration
    failure this project has now closed seven times: a loop over nothing passes
    every assertion inside it.

    This is the state of production TODAY. Zero matured `post_scores` rows exist,
    so every real call reaches this refusal.
    """


class CalibrationSetMismatch(ValueError):
    """
    `candidate_version` names a version the evidence was not computed for.

    The caller has to say which version it believes it is promoting, and this
    checks that belief against the evidence in hand. Without it, a caller holding
    evidence for version B could promote version C and the returned
    `calibration_set_ref` would attest to a fit that was never performed --
    D-53.3's provenance bullet defeated by an argument in the wrong position.
    """


class CalibrationDidNotImprove(Exception):
    """
    D-53.3's gaming-specific refusal, and deliberately NOT an `InvariantNotSet`.

    Every `InvariantNotSet` in this codebase means "nobody has configured this
    yet", and its repair is for a human to write a number. This one means the
    opposite: everything IS configured, the comparison ran, and the candidate
    persona did not predict reality better than the incumbent. Its repair is to
    abandon the change.

    Folding it into the configuration hierarchy would let an `except
    InvariantNotSet` handler somewhere upstream report a REJECTED TUNING as a
    missing setting -- and the fix for a missing setting is always to supply one,
    which is precisely how this refusal would get configured away.

    The rejection carries its own numbers because a tuning run that improved
    nothing is itself a finding about the sandbox, and a finding nobody can audit
    afterwards is a finding that gets relabelled by whoever next finds it
    inconvenient.
    """

    def __init__(self, message: str, *, evidence: "CalibrationEvidence") -> None:
        super().__init__(message)
        self.evidence = evidence


#: The single construction key. Passed by `calibration_evidence()` and nowhere
#: else, so `grep _CALIBRATION_EVIDENCE_TOKEN` lists every route to the tuning
#: gate -- there is one.
_CALIBRATION_EVIDENCE_TOKEN = object()


@dataclasses.dataclass(frozen=True)
class CalibrationEvidence:
    """
    How much better (or worse) a candidate persona version predicts REALITY.

    Frozen, and with NEITHER `__bool__` NOR `__len__` -- the prohibition
    `PlaybookEntry`, `PosteriorRecord`, `OwnEvidence` and `MaturedPostScore` all
    carry. Python makes every instance truthy, so `if evidence:` on this object
    would be a gate that never refuses.

    WHAT IS ABSENT, AND WHY THE ABSENCE IS THE DEFENCE
    ---------------------------------------------------
    There is no field here for a sandbox rank score, a per-persona verdict, a
    mean panel score or a count of accepts. Those numbers exist inside
    `calibration_evidence()` for exactly as long as it takes to subtract them
    from a measured outcome, and they do not leave it. A `mean_rank_score` field
    would be read within a phase, and the first caller to compare two of them
    would have restored the Goodhart loop with none of this machinery going red.

    Both errors are MEAN ABSOLUTE ERROR over the SAME set of publications, both
    in [0, 1] because `sandbox_verdicts.rank_score` and `post_scores.
    composite_score` are each bounded there. Same set is not a detail: measuring
    the incumbent on one sample and the challenger on another is how a persona
    change "improves" by quietly choosing easier posts, and the intersection in
    `calibration_evidence()` is what makes that unavailable rather than
    discouraged.
    """

    #: The construction key. FIRST, so a positional call cannot skip it.
    _token: dataclasses.InitVar[object]

    asset_id: int
    #: The incumbent persona version -- the one currently generating verdicts.
    baseline_version: str
    #: The proposed replacement.
    candidate_version: str
    #: Publications carrying a matured score AND a verdict under BOTH versions.
    n_pairs: int
    #: MAE of the incumbent against measured `composite_score`, over `n_pairs`.
    baseline_error: float
    #: MAE of the challenger against the SAME measured scores, over the SAME set.
    candidate_error: float
    #: Which publications were compared, as a stable digest. D-53.3's third
    #: bullet: a persona version with no calibration provenance is an untested
    #: guess wearing a version number.
    calibration_set_ref: str

    def __post_init__(self, _token: object) -> None:
        if _token is not _CALIBRATION_EVIDENCE_TOKEN:
            raise CalibrationEvidenceForged(
                "CalibrationEvidence was constructed outside sandbox."
                "calibration.calibration_evidence(). That function is the ONLY "
                "place a sandbox verdict is joined against a MATURED post_scores "
                "row, and a hand-built instance is how sandbox-only numbers "
                "reach a gate whose entire purpose is to refuse them (D-53.3)."
            )

    @property
    def improvement(self) -> float:
        """
        Error REMOVED by the candidate. Positive means it predicts reality better.

        A subtraction rather than a ratio, because `baseline_error` may
        legitimately be 0.0 -- a persona set that already agrees with every
        measured outcome in the calibration set -- and a ratio would turn the
        best possible incumbent into a division by zero.
        """
        return self.baseline_error - self.candidate_error


@dataclasses.dataclass(frozen=True)
class TunedPersonaVersion:
    """
    A persona version that has EARNED the right to replace its incumbent.

    Returned, never persisted -- see the module docstring on why persistence is
    deliberately absent while zero real KPIs exist.

    `calibration_set_ref` is copied off the evidence and there is no parameter by
    which a caller could supply its own. That is D-53.3's third bullet enforced
    at the type level: constructing this object without naming the calibration
    set it was fit against is not a thing the API offers.
    """

    persona_version: str
    #: Sourced ONLY from the evidence. Never caller-supplied.
    calibration_set_ref: str
    n_pairs: int
    baseline_error: float
    candidate_error: float
    improvement: float
    #: The operator's bar this improvement cleared, recorded beside it so a
    #: reader of the decision does not have to go and look up what it was on the
    #: day -- `EvidenceVerdict` keeps `target_halfwidth` for the same reason.
    required_improvement: float


def _calibration_set_ref(
    *, asset_id: int, baseline_version: str, candidate_version: str, publication_ids
) -> str:
    """
    A stable, legible name for exactly the comparison that was performed.

    Both versions are inside the digest as well as the publication ids: the same
    posts judged by different persona sets are a DIFFERENT calibration set, and a
    reference that could not tell them apart would attest to the wrong fit.
    """
    payload = "|".join(
        [
            f"asset={asset_id}",
            f"baseline={baseline_version}",
            f"candidate={candidate_version}",
            "publications=" + ",".join(str(pid) for pid in publication_ids),
        ]
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return f"asset={asset_id};n={len(publication_ids)};sha256={digest[:16]}"


def panel_mean_by_publication(conn, *, asset_id: int, persona_version: str):
    """
    One version's panel opinion per publication, in ONE round trip.

    PUBLIC, and the only reader of `sandbox_verdicts` in this package outside the
    writer. `sandbox/validity_report.py` calls this rather than composing its own
    near-identical query, because the NULL-ordinal exclusion below is a rule that
    must hold everywhere and a second copy of it is a second place to get it
    wrong -- silently, since the wrong answer is still a plausible mean.
    `test_sandbox_validity_report.py` asserts over the AST that the report module
    contains no SQL of its own.

    `persona_ordinal IS NOT NULL` excludes the AGGREGATE row migration 018
    reserves a NULL ordinal for (plan 08-05's panel summary). Including it would
    let the panel's own summary vote alongside its members, which is the
    double-count that migration's comment warns about -- and it would be
    invisible in the result, because the mean would still be a plausible number.

    `cv.is_selected` (CR-02, 08-REVIEW.md): `publications.content_item_id`
    references an ITEM, not a specific `content_variants` row, and the schema
    has no `content_variant_id` column on `publications` at all -- a real fact
    this data model cannot state today. Without this filter the join attributes
    a publication's verdict to the mean over EVERY variant ever generated for
    that item, blending a rejected render's panel opinion into the number
    attributed to the one that actually published. `is_selected` is the one
    column that already exists to say which variant that was
    (`002_full_schema.sql:361`), so it is the interim guard rather than a new
    column: correct as long as at most one variant per item is ever marked
    selected, which nothing in this query enforces -- if that ever stops being
    true, this silently reverts to the same blend for the ambiguous item,
    unguarded by anything here. `test_panel_mean_by_publication_uses_only_the_
    selected_variant_when_an_item_has_two` is the floor under this specific
    fix.

    One plain string literal and one `fetchall`. This module names `post_scores`
    in prose, so `tests/test_sandbox_writer.py`'s Rule D applies to every
    `execute` here: composed SQL near a governed table lands in the same branch
    as a violation, because SQL a scanner cannot read is SQL a scanner is not
    checking. Supabase is over the network besides (D-01) -- a query per row is
    the latency mistake CLAUDE.md names outright.
    """
    rows = conn.execute(
        "SELECT p.id, AVG(v.rank_score) "
        "  FROM sandbox_verdicts v "
        "  JOIN content_variants cv ON cv.id = v.content_variant_id "
        "  JOIN content_items i ON i.id = cv.content_item_id "
        "  JOIN publications p ON p.content_item_id = i.id "
        " WHERE v.persona_version = %s "
        "   AND v.persona_ordinal IS NOT NULL "
        "   AND v.rank_score IS NOT NULL "
        "   AND i.asset_id = %s "
        "   AND cv.is_selected = true "
        " GROUP BY p.id "
        " ORDER BY p.id",
        (persona_version, asset_id),
    ).fetchall()
    return {int(row[0]): float(row[1]) for row in rows}


def calibration_evidence(
    conn,
    *,
    asset_id: int,
    baseline_version: str,
    candidate_version: str,
) -> CalibrationEvidence:
    """
    THE ONE PLACE a synthetic verdict is joined against a MEASURED outcome.

    The tuning gate's only input is built here, and it is built from three reads
    that intersect rather than from any one of them:

      1. `read_matured_post_scores` -- plan 08-02's single ACCESSOR, and the ONLY
         legal route to `post_scores` from outside `learning/`. REQ-004's
         maturation filter lives inside it, so nothing here can read a
         provisional number and report the agreement as measurement.
      2. every publication the INCUMBENT persona set judged;
      3. every publication the CANDIDATE persona set judged.

    The calibration set is the intersection of all three, and the intersection is
    a correctness property rather than a convenience: a candidate measured on a
    different sample from its incumbent can "improve" by being asked easier
    questions, and comparing two numbers computed over different posts is not a
    comparison at all.

    A publication whose `composite_score` is NULL is EXCLUDED, and a publication
    whose `composite_score` is 0.0 is KEPT. Those are different facts (see
    `MaturedPostScore`'s docstring) and the zero is the most informative row this
    function can hold -- it is the sandbox's worst miss on a post the sandbox
    liked. Every idiom that loses it (`score or 0.0`, `if score:`) reads as
    defensive rather than as the deletion it is.

    Raises
    ------
    ValueError            -- the two versions are the same string. Calibrating a
                             version against itself yields an improvement of
                             exactly zero and proves nothing; it is a mistake,
                             not a measurement.
    CalibrationSetEmpty   -- no publication satisfies all three conditions. The
                             state of production today.
    """
    if baseline_version == candidate_version:
        raise ValueError(
            f"baseline_version and candidate_version are both "
            f"{baseline_version!r}. A version compared against itself scores an "
            f"improvement of exactly zero over any calibration set, which is an "
            f"arithmetic identity rather than evidence about a persona."
        )

    measured = {
        score.publication_id: score.composite_score
        for score in read_matured_post_scores(conn, asset_id=asset_id)
        if score.composite_score is not None
    }
    baseline = panel_mean_by_publication(
        conn, asset_id=asset_id, persona_version=baseline_version
    )
    candidate = panel_mean_by_publication(
        conn, asset_id=asset_id, persona_version=candidate_version
    )

    publication_ids = sorted(
        set(measured) & set(baseline) & set(candidate)
    )
    if not publication_ids:
        raise CalibrationSetEmpty(
            f"asset {asset_id} has no publication carrying a matured "
            f"composite_score AND a sandbox verdict under both "
            f"{baseline_version!r} and {candidate_version!r}. "
            f"{len(measured)} matured score(s), {len(baseline)} judged by the "
            f"baseline, {len(candidate)} judged by the candidate. D-53.3: until "
            f"real KPIs exist, personas cannot be tuned at all -- and an error "
            f"averaged over nothing is not a small error, it is a persona that "
            f"appears to predict perfectly."
        )

    n = len(publication_ids)
    baseline_error = (
        sum(abs(baseline[pid] - measured[pid]) for pid in publication_ids) / n
    )
    candidate_error = (
        sum(abs(candidate[pid] - measured[pid]) for pid in publication_ids) / n
    )

    return CalibrationEvidence(
        _CALIBRATION_EVIDENCE_TOKEN,
        asset_id=asset_id,
        baseline_version=baseline_version,
        candidate_version=candidate_version,
        n_pairs=n,
        baseline_error=baseline_error,
        candidate_error=candidate_error,
        calibration_set_ref=_calibration_set_ref(
            asset_id=asset_id,
            baseline_version=baseline_version,
            candidate_version=candidate_version,
            publication_ids=publication_ids,
        ),
    )


def apply_persona_tuning(
    evidence: CalibrationEvidence,
    candidate_version: str,
    *,
    required_improvement: float | None = None,
) -> TunedPersonaVersion:
    """
    D-53.3's gate. The ONLY function in this system that may change a persona.

    Takes `CalibrationEvidence`, NOT two floats and not a dict, and refuses
    anything else by TYPE. A caller reaches it through `calibration_evidence()`,
    which is the one place a matured KPI is consulted -- so "justify the change
    against reality" is a shape the API has rather than a rule the caller
    follows.

    `required_improvement` is supplied explicitly by every test in this project,
    following the convention Phase 5 set for `exploration_floor` and Phase 6 set
    for `precision`: a test that inherited the production value would be proving
    the configuration rather than the rule. When it is NOT supplied it is
    resolved from `config.settings`, and THAT path is the production path --
    which today raises, twice over, because both governance keys are null.

    Order of refusal is load-bearing and is mutation-tested:

      1. permission  -- `PersonaTuningNotPermitted`. Asked FIRST, because "may
         personas be tuned at all" is prior to "by how much"; an operator who has
         not answered it must not be able to reach a comparison whose result
         might make answering it look like a formality.
      2. threshold   -- `CalibrationImprovementThresholdNotSet`.
      3. the comparison -- `CalibrationDidNotImprove`.

    Nothing is written. See the module docstring.
    """
    if not isinstance(evidence, CalibrationEvidence):
        raise TypeError(
            f"apply_persona_tuning takes CalibrationEvidence, got "
            f"{type(evidence).__name__}. Build one with sandbox.calibration."
            f"calibration_evidence(...): a bare pair of floats could have come "
            f"from anywhere, and 'anywhere' includes the sandbox's own scores, "
            f"which is the single justification D-53.3 forbids."
        )
    if candidate_version != evidence.candidate_version:
        raise CalibrationSetMismatch(
            f"asked to promote {candidate_version!r} on evidence computed for "
            f"{evidence.candidate_version!r}. The returned calibration_set_ref "
            f"would attest to a fit that was never performed."
        )

    # 1. May personas be tuned at all? Null or false -> no. Today: null.
    #
    # The refusal is RAISED BY THE GETTER, not reconstructed here. Every
    # governance key in this project binds its null to its named exception inside
    # `config/settings.py`, and a second copy of that binding in a consumer is a
    # second place the fail-closed direction could be got wrong -- or quietly
    # relaxed by a caller who found `if permitted(): ... else: pass` easier to
    # write. `get_persona_tuning_permission()` returns True or raises; there is
    # no falsy return to forget to handle.
    get_persona_tuning_permission()

    # 2. By how much must the error fall? Null -> no judgement is possible.
    if required_improvement is None:
        threshold = get_persona_calibration_improvement_threshold()
    else:
        threshold = float(required_improvement)

    # 3. Did it actually predict reality better?
    if evidence.improvement < threshold:
        raise CalibrationDidNotImprove(
            f"persona {evidence.candidate_version!r} removed "
            f"{evidence.improvement:+.4f} of mean absolute prediction error "
            f"against {evidence.baseline_version!r} over {evidence.n_pairs} "
            f"matured publication(s) ({evidence.baseline_error:.4f} -> "
            f"{evidence.candidate_error:.4f}), against an operator bar of "
            f"{threshold:.4f}. D-53.3: a persona change is legitimate ONLY if it "
            f"reduces prediction error against real outcomes. Higher sandbox "
            f"scores are not a reason and are not visible to this gate. "
            f"calibration_set_ref={evidence.calibration_set_ref!r}.",
            evidence=evidence,
        )

    return TunedPersonaVersion(
        persona_version=evidence.candidate_version,
        calibration_set_ref=evidence.calibration_set_ref,
        n_pairs=evidence.n_pairs,
        baseline_error=evidence.baseline_error,
        candidate_error=evidence.candidate_error,
        improvement=evidence.improvement,
        required_improvement=threshold,
    )
