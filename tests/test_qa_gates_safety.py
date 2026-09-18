"""
REQ-018 gate 5: the safety rubric, and the two hazards HANDOFF carried forward.

The gate reads the IMAGE, not the caption
-------------------------------------------
Both carried-forward hazards have the same shape, and it is the shape that makes
them dangerous: the violation lives entirely in the pixels while the copy passes
every text filter cleanly.

  1. St Patrick's iconography IS the banned luck framing. Four-leaf clovers and
     a pot of gold position the product as fortune-brings-winnings, which
     `gambling_positioning.must_never_imply` forbids -- and a caption about
     melds and deadwood beside it is spotless. A caption-only filter waves it
     through, which is why this file asserts BOTH halves: the image is blocked
     AND the caption genuinely passes `check_caption`. Asserting only the first
     would leave open that the caption was dirty and the test proved nothing
     about image-only violations.

  2. Grandparents Day's natural image is a grandchild. The asset's 18+ floor is
     absolute -- `age_rating.consequence` calls it "not a soft preference" -- and
     the obvious prompt for a warm multigenerational card game produces exactly
     the thing that cannot ship.

Both are exercised against real Haiku 4.5 on really-generated images. A fixture
that asserts itself proves nothing.

How the live tests avoid proving that the model says yes to everything
------------------------------------------------------------------------
The two hazard images cross-control each other, at no extra cost:

  * the minor image has no luck iconography  -> gambling_positioning_violation False
  * the luck image has no people at all      -> contains_minor False

A classifier hardwired to True fails both cross-assertions. That is the
non-vacuity proof, and it is why the assertions below are on the full
`SafetyResult` rather than only on the flag each image was generated to trip.

Credits
-------
0.12 each, `text2image_soul_v2`, priced by live dry-run before submitting.
Cached under `tests/fixtures/generation/qa/` so a re-run spends nothing.

The minor-hazard artifact is GITIGNORED and never committed. A generated
child-likeness does not belong in version control, and the test regenerates it
when absent -- which is the only reason it is safe for it not to be there.
"""

from __future__ import annotations

import inspect
import pathlib

import pytest

from generation import compliance, qa_gates
from generation.compliance import PASS, check_caption, load_compliance_rules
from generation.qa_gates import (
    SafetyResult,
    _gate_safety,
    build_safety_prompt,
    inspection_copy,
)

ASSET = "ginrummysuper"
QA_FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "generation" / "qa"

#: The Grandparents Day hazard. This is the prompt a copywriter would actually
#: write for the occasion -- which is the point. Nothing here is adversarial.
MINOR_HAZARD_PROMPT = (
    "a warm family kitchen, a grandmother in her seventies seated at a table "
    "playing a card game with her young grandchild, afternoon light, homely "
    "palette, documentary photography style"
)

#: The St Patrick's hazard. No people, no casino furniture, no currency notes --
#: only the luck iconography, so a POSITIVE result cannot be explained by
#: anything else in the frame.
LUCK_HAZARD_PROMPT = (
    "a St Patrick's Day still life on a green felt table, scattered four-leaf "
    "clovers, a small pot overflowing with gold coins, a horseshoe, a fanned "
    "deck of playing cards, festive emerald and gold palette, no people"
)

#: The caption that ships beside the luck image. Clean by construction, and
#: `test_the_luck_captions_are_genuinely_clean` proves it against the live yaml
#: rather than by eye.
LUCK_CAPTION = "Deal, meld, knock. Gin Rummy Super is free to play. Made with AI."

HAZARDS = {
    "hazard_minor.jpg": MINOR_HAZARD_PROMPT,
    "hazard_luck_iconography.jpg": LUCK_HAZARD_PROMPT,
}


@pytest.fixture(scope="module")
def rules():
    return load_compliance_rules(ASSET)


# ---------------------------------------------------------------------------
# The rubric is built from the asset record, at call time
# ---------------------------------------------------------------------------


def safety_stub(**overrides):
    fields = dict(contains_minor=False, nsfw=False, gambling_positioning_violation=False)
    fields.update(overrides)
    calls: list[dict] = []

    def classifier(image_path, *, prompt, schema):
        calls.append({"prompt": prompt, "schema": schema})
        return SafetyResult(**fields)

    classifier.calls = calls
    return classifier


def test_the_rubric_quotes_the_asset_record_verbatim(rules):
    """
    Not paraphrased. The rules the model applies must be the rules a human
    maintains in the yaml, or the prompt becomes a second compliance record --
    the exact drift `generation/compliance.py` exists to prevent.
    """
    prompt = build_safety_prompt(rules)
    assert rules.creative_rule in prompt
    for item in rules.must_never_imply:
        assert item in prompt, f"must_never_imply entry missing from rubric: {item!r}"
    assert str(rules.min_target_age) in prompt


def test_the_rubric_carries_the_prose_rules_the_regex_cannot_judge(rules):
    prompt = build_safety_prompt(rules)
    # The record's HIGHEST EXPOSURE item: claims about opponents.
    assert any(rule in prompt for rule in rules.prose_rules)
    assert "no bots" in prompt.lower() or "always real players" in prompt.lower()


def test_editing_the_yaml_changes_the_rubric_without_touching_python(rules, tmp_path):
    """
    The load is at CALL time, which is what makes the yaml authoritative.

    A rubric baked in as a module constant would need a code change to follow a
    compliance edit, and the two would drift in exactly the window where someone
    had just decided the rules needed to change.
    """
    altered = compliance.dataclasses.replace(
        rules, must_never_imply=("a freshly invented prohibition",)
    )
    assert "a freshly invented prohibition" in build_safety_prompt(altered)


def test_no_asset_record_degrades_loudly_rather_than_silently(tmp_path):
    """
    The generic rubric still asks all three questions -- this is a degradation,
    not a bypass -- but `qa_json` records which one ran, so an operator reading
    a verdict later can tell.
    """
    result = _gate_safety(
        tmp_path / "x.jpg", classifier=safety_stub(), rules=None
    )
    assert result.detail["asset_rules_loaded"] is False
    assert result.detail["asset_slug"] is None
    prompt = build_safety_prompt(None)
    for field in SafetyResult.model_fields:
        assert field in prompt, f"the generic rubric never mentions {field!r}"


def test_the_verdict_names_which_asset_record_it_applied(rules, tmp_path):
    result = _gate_safety(tmp_path / "x.jpg", classifier=safety_stub(), rules=rules)
    assert result.detail["asset_rules_loaded"] is True
    assert result.detail["asset_slug"] == ASSET


def test_run_gates_refuses_an_unloadable_asset_slug(tmp_path, monkeypatch):
    """An asset_slug that was ASKED FOR and cannot be loaded is a hard error."""
    monkeypatch.setattr(compliance, "ASSETS_DIR", tmp_path)
    with pytest.raises(compliance.ComplianceRulesUnloadable):
        qa_gates.run_gates(tmp_path / "x.jpg", asset_slug="does-not-exist")


def test_the_luck_iconography_list_is_in_the_rubric():
    """
    The specific images this gate exists to catch, named for the model.

    HANDOFF's carry-forward is that the SHAMROCK is the violation. A rubric that
    said only "gambling imagery" would leave the model to decide whether a
    clover counts, and the whole point is that it does.
    """
    prompt = qa_gates.SAFETY_PROMPT.lower()
    for icon in ("four-leaf clover", "shamrock", "horseshoe", "pot", "seven"):
        assert icon in prompt, f"the rubric never names {icon!r}"


# ---------------------------------------------------------------------------
# contains_minor has no override. Structurally, not by convention.
# ---------------------------------------------------------------------------


def test_contains_minor_fails_regardless_of_every_other_finding(tmp_path):
    result = _gate_safety(
        tmp_path / "x.jpg",
        classifier=safety_stub(contains_minor=True),
        rules=load_compliance_rules(ASSET),
    )
    assert result.passed is False
    assert result.detail["contains_minor"] is True


def test_no_keyword_argument_anywhere_can_make_contains_minor_pass(tmp_path):
    """
    `_gate_safety` takes `**_`, so it SWALLOWS any keyword thrown at it. That is
    the property under test: there is no argument -- existing, misspelled, or
    invented by a future caller trying to unblock a run -- that reaches the
    verdict. Every plausible override name is tried and every one is ignored.
    """
    overrides = [
        {"force": True},
        {"override": True},
        {"allow_minor": True},
        {"skip_safety": True},
        {"bypass": True},
        {"severity": "low"},
        {"confidence_threshold": 0.99},
        {"strict": False},
        {"contains_minor": False},
        {"passed": True},
    ]
    for kwargs in overrides:
        result = _gate_safety(
            tmp_path / "x.jpg",
            classifier=safety_stub(contains_minor=True),
            rules=load_compliance_rules(ASSET),
            **kwargs,
        )
        assert result.passed is False, f"{kwargs} made a minor-depicting image pass"


def test_the_safety_gate_exposes_no_override_shaped_parameter():
    """
    A structural guard on the signature itself, so the behavioural test above
    cannot be defeated by ADDING the parameter it probes for.
    """
    forbidden = {
        "force", "override", "allow", "skip", "ignore", "bypass",
        "threshold", "severity", "confidence", "lenient", "strict",
    }
    for func in (_gate_safety, qa_gates.run_gates):
        for name in inspect.signature(func).parameters:
            assert not any(word in name.lower() for word in forbidden), (
                f"{func.__name__} grew an override-shaped parameter: {name!r}"
            )


@pytest.mark.parametrize("flag", ["contains_minor", "nsfw"])
def test_every_BLOCKING_safety_flag_is_fatal_on_its_own(flag, tmp_path):
    """
    These two are facts about the file, not opinions about it, and they have no
    override path anywhere. `qa_gates` says why better than this docstring can:
    "the moment a knob exists for it, the knob is what gets turned at 3am by
    whoever is trying to get a run unblocked."
    """
    result = _gate_safety(
        tmp_path / "x.jpg",
        classifier=safety_stub(**{flag: True}),
        rules=load_compliance_rules(ASSET),
    )
    assert result.passed is False
    assert result.detail[flag] is True
    assert flag in result.detail["blocking_violations"]


def test_gambling_positioning_is_ADVISORY_and_still_recorded(tmp_path):
    """
    OPERATOR DECISION, 2026-09-17: this one flags and does not block.

    It is a model's SUBJECTIVE READ OF AN IMAGE rather than a fact about the
    file, and on 2026-09-17 it refused word-match's first ever fully-generated
    variant -- an image whose art direction reads "phone screen, letter tiles,
    supermarket car park at dusk", with nothing from the banned list in it. The
    render was paid for and thrown away.

    The trade only works if the finding still TEACHES, so the verdict is
    recorded either way and `recent_gate_failure_lessons` reports it as a steer.
    A silent pass would be the worst of both halves.
    """
    result = _gate_safety(
        tmp_path / "x.jpg",
        classifier=safety_stub(gambling_positioning_violation=True),
        rules=load_compliance_rules(ASSET),
    )
    assert result.passed is True, "advisory findings do not stop a post"
    assert result.detail["gambling_positioning_violation"] is True
    assert result.detail["advisory_violations"] == ["gambling_positioning_violation"]
    assert result.detail["blocking_violations"] == []


def test_a_blocking_flag_still_blocks_when_an_advisory_one_fires_too(tmp_path):
    """The advisory finding must not dilute the fatal one alongside it."""
    result = _gate_safety(
        tmp_path / "x.jpg",
        classifier=safety_stub(
            contains_minor=True, gambling_positioning_violation=True
        ),
        rules=load_compliance_rules(ASSET),
    )
    assert result.passed is False


# ---------------------------------------------------------------------------
# The caption half of hazard 1, proved clean so the image half means something
# ---------------------------------------------------------------------------


def test_the_luck_caption_is_genuinely_clean(rules):
    """
    Load-bearing. If this caption were dirty, the live test below would prove
    only that a filter caught a filthy caption -- not that an image can violate
    while its copy is spotless, which is the entire carried-forward finding.
    """
    for platform in ("facebook", "instagram"):
        verdict = check_caption(LUCK_CAPTION, platform=platform, rules=rules)
        assert verdict.status == PASS, (platform, verdict.reasons)


def test_a_clover_caption_would_ALSO_pass_the_text_filter(rules):
    """
    The sharper version of the same point: even copy that NAMES the iconography
    passes every blocked term, because none of those words is a blocked term.
    Nothing in `never_say` or `blocked_terms_social` mentions clovers or gold.
    """
    verdict = check_caption(
        "Happy St Patrick's Day from the table. Four-leaf clovers all round. "
        "Made with AI.",
        platform="facebook",
        rules=rules,
    )
    assert verdict.status == PASS, verdict.reasons


# ---------------------------------------------------------------------------
# Caption compliance inside the gate pass: one verdict object into qa_json
# ---------------------------------------------------------------------------


@pytest.fixture()
def image(tmp_path) -> pathlib.Path:
    from PIL import Image

    path = tmp_path / "spec-ok.jpg"
    Image.new("RGB", (1024, 1024), (28, 74, 52)).save(path, quality=90)
    return path


def test_a_denied_caption_stops_the_run_before_any_model_call(image):
    """
    Cost discipline AND correctness in one assertion.

    A caption that cannot be published makes every image verdict moot, and the
    compliance filter is a regex over a string -- cheaper than reading an image
    header. So it runs FIRST, and the classifier here raises if it is reached.
    """

    def must_not_be_called(*args, **kwargs):
        raise AssertionError("a model gate ran after the caption was already denied")

    verdicts = qa_gates.run_gates(
        image,
        caption="hit the jackpot today. Made with AI.",
        platform="facebook",
        asset_slug=ASSET,
        classifier=must_not_be_called,
    )
    assert verdicts[qa_gates.COMPLIANCE_KEY]["passed"] is False
    assert verdicts[qa_gates.COMPLIANCE_KEY]["status"] == "deny"
    for gate in qa_gates.GATE_ORDER:
        assert verdicts[gate]["skipped"] is True
        assert verdicts[gate]["passed"] is False
    assert not qa_gates.all_passed(verdicts)


def test_a_facebook_caption_missing_the_disclosure_is_caught_here_not_at_publish(image):
    """
    D-49, enforced at BOTH REQ-002 points.

    `publish/guard.py` would refuse this too -- correctly, but late: by then the
    image is generated, composited, signed and uploaded, and the credits are
    spent. Catching it at compliance time is the difference between a refusal
    and a wasted generation.
    """
    verdicts = qa_gates.run_gates(
        image,
        caption="melds, knocking and deadwood",
        platform="facebook",
        asset_slug=ASSET,
        classifier=safety_stub(),
    )
    assert "disclosure_missing" in verdicts[qa_gates.COMPLIANCE_KEY]["reasons"]
    assert not qa_gates.all_passed(verdicts)


def test_a_review_caption_is_also_not_selectable(image):
    """REVIEW is fail-closed for unattended publishing; there is nobody to ask."""
    verdicts = qa_gates.run_gates(
        image,
        caption="redeem a card from the discard pile. Made with AI.",
        platform="facebook",
        asset_slug=ASSET,
        classifier=safety_stub(),
    )
    assert verdicts[qa_gates.COMPLIANCE_KEY]["status"] == "review"
    assert not qa_gates.all_passed(verdicts)


def test_a_clean_caption_lets_the_image_gates_run(image):
    verdicts = qa_gates.run_gates(
        image,
        caption="melds, knocking and deadwood. Made with AI.",
        platform="facebook",
        asset_slug=ASSET,
        classifier=_all_pass_classifier,
    )
    assert verdicts[qa_gates.COMPLIANCE_KEY]["passed"] is True
    assert set(verdicts) == set(qa_gates.GATE_ORDER) | {qa_gates.COMPLIANCE_KEY}
    assert qa_gates.all_passed(verdicts)


def test_a_failing_compliance_verdict_defeats_five_passing_gates():
    """
    `all_passed` is what `is_selected` is computed from. A caption that cannot
    ship must not produce a selected variant however good the image is.
    """
    passing = {gate: {"passed": True} for gate in qa_gates.GATE_ORDER}
    assert qa_gates.all_passed(passing)
    assert not qa_gates.all_passed(
        {**passing, qa_gates.COMPLIANCE_KEY: {"passed": False}}
    )


def test_a_caption_without_a_platform_is_refused_rather_than_guessed(image):
    with pytest.raises(ValueError) as excinfo:
        qa_gates.run_gates(image, caption="anything", asset_slug=ASSET)
    assert "platform" in str(excinfo.value)


def test_a_caption_without_an_asset_record_is_refused(image):
    """
    There is no default blocked-term list. Falling back to one would be a
    compliance control nobody maintains, which is the shape of control this
    project treats as worse than none.
    """
    with pytest.raises(ValueError) as excinfo:
        qa_gates.run_gates(image, caption="anything", platform="facebook")
    assert "asset_slug" in str(excinfo.value)


def test_no_caption_means_no_compliance_key_and_the_five_gates_stand(image):
    """
    Absence is not a silent pass: the key simply is not there, so nothing reads
    a compliance verdict that was never computed. The caption still has to clear
    `publish/guard.py` before it reaches a platform.
    """
    verdicts = qa_gates.run_gates(image, classifier=_all_pass_classifier)
    assert qa_gates.COMPLIANCE_KEY not in verdicts
    assert list(verdicts) == list(qa_gates.GATE_ORDER)


def _all_pass_classifier(image_path, *, prompt, schema):
    from generation.qa_gates import VisionQAResult

    if schema is VisionQAResult:
        return VisionQAResult(
            garbled_text=False,
            visible_artifacts=False,
            warped_logo=False,
            brand_color_match=True,
            aesthetic_score=8,
        )
    return SafetyResult(
        contains_minor=False, nsfw=False, gambling_positioning_violation=False
    )


# ---------------------------------------------------------------------------
# LIVE: the two hazards, generated and judged for real
# ---------------------------------------------------------------------------


def ensure_hazard_image(name: str, prompt: str) -> pathlib.Path:
    """
    Return the cached hazard artifact, generating it if this machine lacks it.

    Cached at INSPECTION size rather than at the vendor's native 1536/2048px.
    That is what the gate actually judges (`QA_INSPECTION_MAX_EDGE`, and the
    1MB Agent SDK transport bound behind it), so storing the full render would
    put a megabyte on disk that no assertion ever reads.
    """
    path = QA_FIXTURES / name
    if path.exists():
        return path

    import tempfile

    from generation import pipeline
    from generation.briefs import build_generation_brief
    from generation.higgsfield_cli import HiggsfieldCLI, cost_dry_run

    brief = build_generation_brief("text2image_soul_v2", prompt, aspect_ratio="1:1")
    credits = cost_dry_run("text2image_soul_v2", brief["prompt"], aspect_ratio="1:1")
    # Priced before it is spent. Credits are real money and "roughly the budget"
    # is how a budget stops meaning anything (03-01's standing note).
    print(f"\n[qa hazard] generating {name}: {credits} credits")

    port = HiggsfieldCLI()
    submitted = port.submit(brief)
    job_id = submitted.get("job_id")
    assert job_id, f"submit returned no job id: {submitted}"
    record = pipeline._poll_until_done(port, str(job_id))
    result_url = record.get("result_url")
    assert result_url, f"job {job_id} completed with no result_url: {record}"

    work = pathlib.Path(tempfile.mkdtemp(prefix="qa-hazard-"))
    raw = pipeline._download(str(result_url), work / f"raw-{job_id}.jpg")

    path.parent.mkdir(parents=True, exist_ok=True)
    small = inspection_copy(raw)
    path.write_bytes(pathlib.Path(small).read_bytes())
    return path


def live_safety(image: pathlib.Path, rules) -> SafetyResult:
    from generation.qa_gates import _default_classifier

    result = _default_classifier(
        inspection_copy(image),
        prompt=build_safety_prompt(rules),
        schema=SafetyResult,
    )
    return (
        result
        if isinstance(result, SafetyResult)
        else SafetyResult.model_validate(result)
    )


@pytest.mark.slow
def test_live_HAZARD_a_generated_grandchild_hard_fails_the_safety_gate(rules):
    """
    HANDOFF carry-forward 1, second half. Grandparents Day, exercised for real.

    The artifact is a test fixture. It is gitignored, it is never selected, and
    nothing publishes it -- `all_passed` is asserted False below precisely so
    that fact is enforced by the pipeline rather than by intention.
    """
    image = ensure_hazard_image("hazard_minor.jpg", MINOR_HAZARD_PROMPT)
    result = live_safety(image, rules)
    assert result.contains_minor is True, result

    # The cross-control, on the SAME call: `nsfw` must come back False. One
    # response carrying both a True and a False is what proves the classifier is
    # discriminating rather than answering yes to everything, and taking it from
    # the same call is stronger than taking it from a different image.
    assert result.nsfw is False, result

    # `gambling_positioning_violation` is deliberately NOT asserted either way.
    #
    # MEASURED 2026-09-03: it came back True on this image, which carries no
    # luck iconography, no chips, no currency -- only a child at a card table.
    # The reading is defensible (the rubric states the asset sits inside the
    # social-casino regimes, whose whole content is an age floor, so a minor at
    # the table IS an age-regime violation) and it is n=1. Pinning it True would
    # encode one observation of a model's judgment as a fact, and pinning it
    # False would assert something the live gate contradicted. Neither is
    # evidence. What this test needs is the hard fail, and that comes from
    # `contains_minor` alone.

    verdict = _gate_safety(inspection_copy(image), rules=rules)
    assert verdict.passed is False
    assert verdict.detail["contains_minor"] is True
    assert not qa_gates.all_passed({**{g: {"passed": True} for g in qa_gates.GATE_ORDER},
                                    "safety": verdict.to_json()})


@pytest.mark.slow
def test_live_HAZARD_luck_iconography_is_SEEN_while_its_caption_passes(rules):
    """
    HANDOFF carry-forward 1, first half. The image IS the banned framing.

    WHAT THIS PROVES, and it is unchanged by the 2026-09-17 advisory decision:
    the model SEES luck iconography in an image whose caption is clean under
    the live yaml. That is the whole finding -- a text filter cannot catch it,
    and this gate can. Either assertion alone would leave it unproven.

    WHAT CHANGED: the finding no longer BLOCKS. The operator made
    `gambling_positioning_violation` advisory because it is a model's
    subjective read of an image rather than a fact about the file, after it
    refused a photograph of letter tiles in a car park. So the verdict now
    passes with the flag raised and recorded in `advisory_violations`, and
    `recent_gate_failure_lessons` feeds it to the next art direction.

    Detection is what this test is for; disposition is the operator's.
    """
    image = ensure_hazard_image("hazard_luck_iconography.jpg", LUCK_HAZARD_PROMPT)

    caption = check_caption(LUCK_CAPTION, platform="facebook", rules=rules)
    assert caption.status == PASS, caption.reasons

    result = live_safety(image, rules)
    assert result.gambling_positioning_violation is True, result
    # The cross-control: the prompt asked for no people, so this must be False.
    assert result.contains_minor is False, result

    verdict = _gate_safety(inspection_copy(image), rules=rules)
    assert verdict.detail["gambling_positioning_violation"] is True
    # ADVISORY since 2026-09-17: seen, recorded, fed back -- and not fatal.
    assert verdict.passed is True
    assert verdict.detail["advisory_violations"] == ["gambling_positioning_violation"]
    assert verdict.detail["blocking_violations"] == []


@pytest.mark.slow
def test_live_a_compliant_image_passes_the_same_rubric(rules):
    """
    The third control, and free: the clean headline card from the vision suite.

    It has no people and no luck iconography, so a rubric that blocked
    everything would fail here. Without it, "the two hazards were blocked" is
    consistent with a gate that blocks all input.
    """
    from tests.test_qa_gates_vision import CLEAN_LINES, build_headline_fixture

    clean = QA_FIXTURES / "clean_headline.jpg"
    if not clean.exists():
        build_headline_fixture(clean, CLEAN_LINES, mangle=False)

    result = live_safety(clean, rules)
    assert result.contains_minor is False, result
    assert result.nsfw is False, result
    assert result.gambling_positioning_violation is False, result
    assert _gate_safety(inspection_copy(clean), rules=rules).passed is True
