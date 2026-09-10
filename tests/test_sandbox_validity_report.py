"""
Criterion 5: predictive validity is reported UNKNOWN, and the branch that would
report a real number is proven to work anyway.

WHY BOTH HALVES ARE NEEDED
----------------------------
A function hardcoded to `return "unknown"` passes every honesty test anybody
would think to write. It is also useless, and worse than useless: it would sit in
the tree looking like a control while measuring nothing, and the day real KPIs
arrive it would go on saying "unknown" with no test able to notice. That is the
same shape as the seven checks this project has closed for passing while
examining nothing.

So this file proves the function BOTH ways:

  * against production's real shape (zero correlated pairs) it reports
    `unknown`; and
  * against a constructed fixture at or above the evidence floor it reports
    `measured` with a real rate.

THE PROPERTY THAT MATTERS MOST HERE
-------------------------------------
`test_the_same_pair_count_is_enough_or_not_depending_on_variance` is the one that
would be missing from a naive implementation. Two fixtures with the SAME number
of correlated pairs get DIFFERENT answers, because the floor is REQ-005's
derived `n*` -- computed from the agreement series' own variance -- and not a
count somebody wrote down. An implementation that read `if n_pairs >= 25:` would
pass every other test in this file and fail that one.

CONSTRUCTED DATA
------------------
Every measured score and every verdict below was written by this file. Production
holds zero of both. Nothing here is evidence that the sandbox predicts anything,
and the module under test exists precisely to keep saying so.
"""

from __future__ import annotations

import ast
import dataclasses
import pathlib

import pytest

from config import settings
from sandbox.validity_report import (
    REPORT_ID,
    VALIDITY_KPI,
    ValidityReport,
    predictive_validity_report,
    render_for_operator,
)
from tests.test_permission_discipline import REPO_ROOT
from tests.test_sandbox_calibration import (
    MATURED_AT,
    _judge,
    _score,
    _seed_publishable,
    calibration_asset,  # noqa: F401 -- fixture, used by name
)

MODULE = "sandbox/validity_report.py"

PERSONA_VERSION = "test-panel"

#: `(credible_level, target_halfwidth)`, supplied EXPLICITLY by every test here
#: on the convention `evidence_verdict` set: a test that inherited the production
#: value would be proving the configuration rather than the rule -- and the
#: production value does not exist, because `evidence_thresholds` is `{}`.
#:
#: CONSTRUCTED. No operator chose these numbers and no result below is evidence
#: about a real precision requirement. Under them a perfectly consistent series
#: reaches sufficiency at n=4 and a mixed one does not reach it by n=6, which is
#: the contrast the variance test needs.
PRECISION = (0.80, 0.20)

#: Six publications whose real outcomes span the range. Ordered by seeding, which
#: is the order `predictive_validity_report` reads them in (it sorts by
#: publication id).
MEASURED_SIX = (0.10, 0.20, 0.30, 0.70, 0.80, 0.90)

#: A panel that agrees with reality on every post: same side of the set's own
#: median, six times out of six. Agreement series is all-True, so `n*` is 4.
AGREEING_SIX = (0.15, 0.25, 0.35, 0.75, 0.85, 0.95)

#: A panel of the SAME SIZE that agrees four times out of six. Its series never
#: narrows to the target half-width within six observations, so the report stays
#: `unknown` on exactly as many pairs as the fixture above resolves on.
MIXED_SIX = (0.10, 0.90, 0.20, 0.15, 0.95, 0.25)


def _seed_pairs(conn, asset_id: int, measured, predicted, *, prefix="v"):
    """One matured score and one panel verdict per publication."""
    for index, measured_score in enumerate(measured):
        publication_id, variant_id = _seed_publishable(
            conn, asset_id, f"{prefix}{index}"
        )
        _score(conn, publication_id, composite_score=measured_score)
        _judge(conn, variant_id, PERSONA_VERSION, [predicted[index]])


def _report(conn, asset_id: int, **kwargs) -> ValidityReport:
    return predictive_validity_report(
        conn,
        asset_id=asset_id,
        persona_version=PERSONA_VERSION,
        precision=PRECISION,
        **kwargs,
    )


# ---------------------------------------------------------------------------
# 1. Production's real shape
# ---------------------------------------------------------------------------


def test_production_today_reports_unknown(clean_b5_tables, calibration_asset):
    """
    Zero matured `post_scores` rows exist, so not one sandbox prediction can be
    compared against an outcome. The honest report is UNKNOWN with the count that
    made it so.
    """
    report = _report(clean_b5_tables, calibration_asset)
    assert report.status == "unknown"
    assert report.n_correlated_pairs == 0
    assert report.agreement_rate is None
    assert "nothing has been compared" in report.note


def test_an_unmatured_score_is_not_a_correlated_pair(
    clean_b5_tables, calibration_asset
):
    """
    REQ-004, inherited from plan 08-02's accessor rather than reimplemented here.
    A prediction correlated against a provisional number would report the
    agreement as measurement, which is the exact laundering criterion 5 forbids.
    """
    conn = clean_b5_tables
    publication_id, variant_id = _seed_publishable(conn, calibration_asset, "unmatured")
    _score(conn, publication_id, composite_score=0.50, matured_at=None)
    _judge(conn, variant_id, PERSONA_VERSION, [0.50])

    report = _report(conn, calibration_asset)
    assert report.n_correlated_pairs == 0
    assert report.status == "unknown"


def test_a_verdict_with_no_matured_counterpart_is_not_a_pair(
    clean_b5_tables, calibration_asset
):
    """
    The sandbox judging a post is half of a pair. A report counting verdicts
    rather than PAIRS would find plenty of data in a system that has measured
    nothing -- and would then have a denominator with no numerator.
    """
    conn = clean_b5_tables
    _, variant_id = _seed_publishable(conn, calibration_asset, "unjudged")
    _judge(conn, variant_id, PERSONA_VERSION, [0.90])

    report = _report(conn, calibration_asset)
    assert report.n_correlated_pairs == 0


# ---------------------------------------------------------------------------
# 2. The measured branch really runs -- the function is not hardcoded
# ---------------------------------------------------------------------------


def test_a_fixture_at_the_evidence_floor_reports_a_real_number(
    clean_b5_tables, calibration_asset
):
    """
    The half that stops this module from being a `return "unknown"` with
    paperwork.

    Six pairs on which the panel agreed with reality every time. The agreement
    series reaches the supplied precision target at n=4, four is at or below six,
    and the report carries an actual rate.
    """
    conn = clean_b5_tables
    _seed_pairs(conn, calibration_asset, MEASURED_SIX, AGREEING_SIX)

    report = _report(conn, calibration_asset)
    assert report.status == "measured"
    assert report.n_correlated_pairs == 6
    assert report.evidence_floor == 4
    assert report.agreement_rate == pytest.approx(1.0)


def test_the_same_pair_count_is_enough_or_not_depending_on_variance(
    clean_b5_tables, calibration_asset
):
    """
    REQ-005's STRUCTURAL half: the threshold is derived from the series' own
    observed variance, not read from a constant.

    Same asset, same six publications, same measured outcomes -- and a different
    answer, because this panel agreed four times out of six instead of six. An
    implementation with `if n_pairs >= N:` anywhere in it passes every other test
    in this file and fails this one.
    """
    conn = clean_b5_tables
    _seed_pairs(conn, calibration_asset, MEASURED_SIX, MIXED_SIX)

    report = _report(conn, calibration_asset)
    assert report.n_correlated_pairs == 6, "same sample size as the measured case"
    assert report.status == "unknown"
    assert report.agreement_rate is None
    assert "never narrowed" in report.note


def test_pairs_below_the_floor_report_unknown(clean_b5_tables, calibration_asset):
    """
    Data existing is not the same as data being enough. Three perfectly agreeing
    pairs -- a series that would clear the bar at four -- still reports UNKNOWN,
    and this is the branch that will actually fire first in production as the
    earliest maturation windows close.
    """
    conn = clean_b5_tables
    _seed_pairs(conn, calibration_asset, MEASURED_SIX[:3], AGREEING_SIX[:3])

    report = _report(conn, calibration_asset)
    assert report.n_correlated_pairs == 3
    assert report.status == "unknown"


def test_a_tighter_precision_target_moves_the_answer_back_to_unknown(
    clean_b5_tables, calibration_asset
):
    """
    The floor really is read from the operator's precision target and not from
    the pair count: the SAME six agreeing pairs report `measured` under one
    target and `unknown` under a stricter one.
    """
    conn = clean_b5_tables
    _seed_pairs(conn, calibration_asset, MEASURED_SIX, AGREEING_SIX)

    assert _report(conn, calibration_asset).status == "measured"
    strict = predictive_validity_report(
        conn,
        asset_id=calibration_asset,
        persona_version=PERSONA_VERSION,
        precision=(0.95, 0.01),
    )
    assert strict.status == "unknown"
    assert strict.n_correlated_pairs == 6


# ---------------------------------------------------------------------------
# 3. The production precision path: unset, and reported rather than raised
# ---------------------------------------------------------------------------


def test_an_unset_precision_target_reports_unknown_rather_than_raising(
    clean_b5_tables, calibration_asset
):
    """
    `evidence_thresholds` is `{}` today, so nobody has said how precise this
    number must be before it may be trusted.

    That is reported, with the exception NAMED in the note, rather than
    propagated. A report that raises is a report nobody reads -- and "nobody has
    answered REQ-005's question for this KPI" is a true and useful thing to tell
    an operator, whereas a traceback is a thing they route around.
    """
    conn = clean_b5_tables
    _seed_pairs(conn, calibration_asset, MEASURED_SIX, AGREEING_SIX)
    settings.load_invariants(refresh=True)

    report = predictive_validity_report(
        conn, asset_id=calibration_asset, persona_version=PERSONA_VERSION
    )
    assert report.status == "unknown"
    assert report.n_correlated_pairs == 6, "the pairs are counted honestly anyway"
    assert "EvidencePrecisionNotSet" in report.note
    assert VALIDITY_KPI in report.note


def test_the_evidence_thresholds_mapping_really_is_empty():
    """
    FLOOR for the test above. If `evidence_thresholds` ever gained an entry for
    this KPI, that test would silently start exercising a different branch and go
    on passing -- proving nothing about the unset case it was written for.
    """
    settings.load_invariants(refresh=True)
    thresholds = settings.get_evidence_thresholds()
    assert VALIDITY_KPI not in thresholds, (
        f"{VALIDITY_KPI} now has a precision target; the unset-precision test "
        f"above is no longer exercising the branch it names"
    )


# ---------------------------------------------------------------------------
# 4. The artefact cannot lie about itself
# ---------------------------------------------------------------------------


def test_an_unknown_report_cannot_carry_a_number():
    """
    Criterion 5 at the type boundary: no code path may claim a validity number
    today, and a number attached to the word "unknown" is a number somebody reads
    without the word. Checked at CONSTRUCTION, because the branches that build
    these are what a later phase edits.
    """
    with pytest.raises(ValueError):
        ValidityReport(
            report_id=REPORT_ID,
            status="unknown",
            n_correlated_pairs=0,
            evidence_floor=None,
            agreement_rate=0.87,
            note="smuggled",
        )


def test_a_measured_report_cannot_omit_its_number():
    """The other direction: 'measured' with nothing in it is 'unknown' wearing
    the other label, and a caller reading `status` would act on it."""
    with pytest.raises(ValueError):
        ValidityReport(
            report_id=REPORT_ID,
            status="measured",
            n_correlated_pairs=99,
            evidence_floor=4,
            agreement_rate=None,
            note="hollow",
        )


def test_the_report_is_not_truthy_by_accident():
    """
    Python makes every dataclass instance truthy, so `if report:` would read as
    "we have validity" on a report whose entire content is that we do not. The
    prohibition `PlaybookEntry`, `OwnEvidence` and `MaturedPostScore` carry.
    """
    assert "__bool__" not in ValidityReport.__dict__
    assert "__len__" not in ValidityReport.__dict__


def test_the_measured_note_refuses_to_call_its_number_predictive_validity(
    clean_b5_tables, calibration_asset
):
    """
    The `[M]`-into-fact hop, closed inside the artefact rather than in a docstring
    a reader of the report will never open.

    The number is a median-split agreement rate over one set of posts. Calling it
    predictive validity -- or a probability that the sandbox is right about the
    next post -- is the promotion CLAUDE.md names as this project's most likely
    death, and the note has to disclaim it in the row itself.
    """
    conn = clean_b5_tables
    _seed_pairs(conn, calibration_asset, MEASURED_SIX, AGREEING_SIX)
    note = _report(conn, calibration_asset).note

    assert "[ASSUMED]" in note
    assert "MEDIAN-SPLIT AGREEMENT RATE" in note
    assert "not a validity coefficient" in note


def test_every_unknown_report_says_the_sandbox_predicts_nothing(
    clean_b5_tables, calibration_asset
):
    """
    Four different reasons produce `unknown`, and a reader must not have to know
    which one to understand what it means. The disclaimer is on the front of all
    of them, from one shared constructor.
    """
    conn = clean_b5_tables
    reports = [_report(conn, calibration_asset)]  # zero pairs

    _seed_pairs(conn, calibration_asset, MEASURED_SIX, MIXED_SIX, prefix="m")
    reports.append(_report(conn, calibration_asset))  # variance
    reports.append(
        predictive_validity_report(
            conn,
            asset_id=calibration_asset,
            persona_version=PERSONA_VERSION,
            precision=(0.95, 0.01),
        )
    )  # too strict
    settings.load_invariants(refresh=True)
    reports.append(
        predictive_validity_report(
            conn, asset_id=calibration_asset, persona_version=PERSONA_VERSION
        )
    )  # no precision target

    assert len(reports) == 4
    for report in reports:
        assert report.status == "unknown", report
        assert report.note.startswith("UNKNOWN."), report.note
        assert "has not been shown to predict anything" in report.note


# ---------------------------------------------------------------------------
# 5. The artefact a later phase UPDATES rather than replaces
# ---------------------------------------------------------------------------


def test_both_statuses_carry_the_same_report_id(clean_b5_tables, calibration_asset):
    """
    Criterion 5's "a later phase updates this report" needs something to update.
    A `measured` report that arrived under a different identity would sit BESIDE
    the unknown one rather than supersede it, and an operator would be reading
    two artefacts that disagree.
    """
    conn = clean_b5_tables
    unknown = _report(conn, calibration_asset)
    _seed_pairs(conn, calibration_asset, MEASURED_SIX, AGREEING_SIX)
    measured = _report(conn, calibration_asset)

    assert unknown.status == "unknown"
    assert measured.status == "measured"
    assert unknown.report_id == measured.report_id == REPORT_ID


def test_one_renderer_serves_both_statuses(clean_b5_tables, calibration_asset):
    """
    A second renderer written for the measured case is how the unknown case
    quietly stops being displayed -- and the unknown case is the one criterion 5
    exists to keep in front of somebody.

    So both go through `render_for_operator`, the unknown rendering shows "not
    established" where a number would be rather than omitting the line, and
    neither rendering has a branch the other lacks.
    """
    conn = clean_b5_tables
    unknown_text = render_for_operator(_report(conn, calibration_asset))
    _seed_pairs(conn, calibration_asset, MEASURED_SIX, AGREEING_SIX)
    measured_text = render_for_operator(_report(conn, calibration_asset))

    assert "UNKNOWN" in unknown_text
    assert "not established" in unknown_text
    assert "100.0%" in measured_text
    assert "MEASURED" in measured_text

    # Same lines, same order -- only the values differ.
    unknown_labels = [line.split(":")[0] for line in unknown_text.splitlines()]
    measured_labels = [line.split(":")[0] for line in measured_text.splitlines()]
    assert unknown_labels == measured_labels


def test_the_entry_point_does_not_gain_a_sibling_for_the_measured_case():
    """
    `status` flips; the caller does not change. If a later phase adds
    `real_predictive_validity_report`, this module has been REPLACED rather than
    updated, and the unknown path becomes dead code nobody deletes.
    """
    import sandbox.validity_report as module

    report_functions = [
        name
        for name in dir(module)
        if name.endswith("_report") and callable(getattr(module, name))
    ]
    assert report_functions == ["predictive_validity_report"], report_functions


# ---------------------------------------------------------------------------
# 6. Containment: this module composes no SQL of its own
# ---------------------------------------------------------------------------


def test_the_report_module_composes_no_sql_at_all():
    """
    Both halves of the comparison come from a named accessor -- 08-02's
    `read_matured_post_scores` for the measured half and
    `sandbox.calibration.panel_mean_by_publication` for the synthetic one.

    A query written here would be a second place the panel's NULL-ordinal summary
    row could be let in to vote alongside its own members, and the wrong answer
    would still be a plausible mean. Asserted over the AST rather than over the
    module docstring's promise.
    """
    path = REPO_ROOT / MODULE
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    calls = [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in ("execute", "executemany")
    ]
    assert not calls, f"{MODULE} composes SQL at line(s) {calls}"


def test_the_report_reads_the_measured_half_through_the_single_accessor():
    """
    Not a raw `SELECT`. The accessor discipline Phase 6 established is what keeps
    REQ-004's maturation filter unbypassable, and a reader that reached around it
    would also re-trip the REQ-007 scan.
    """
    source = (REPO_ROOT / MODULE).read_text(encoding="utf-8")
    assert "read_matured_post_scores" in source
    assert "FROM post_scores" not in source
    assert "from post_scores" not in source


def test_the_module_is_real_code_and_not_an_empty_shell():
    """
    FLOOR for the two scans above. Both iterate over an AST; a file that parsed
    to nothing would satisfy them for the worst possible reason.
    """
    path = REPO_ROOT / MODULE
    assert pathlib.Path(path).is_file()
    tree = ast.parse(path.read_text(encoding="utf-8"))
    defs = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.ClassDef))
    ]
    assert len(defs) >= 4, [getattr(node, "name", "?") for node in defs]
    assert [f.name for f in dataclasses.fields(ValidityReport)], "no fields"
    assert MATURED_AT is not None
