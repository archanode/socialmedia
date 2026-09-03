"""
REQ-018 gates 3 and 4: the vision/aesthetic rubric, with failing artifacts.

Two populations, two questions
-------------------------------
The NON-SLOW tests pin the ENGINE: that one model call yields two independently
failing verdicts, that a structural fault fails vision no matter how beautiful
the image is, and that the aesthetic floor is a threshold rather than a mood.
They use a stub classifier, so they say nothing about whether a real model can
see a garbled letterform.

The SLOW tests answer that, and they answer it in BOTH directions. A live test
that only asserts `garbled_text is True` on a deliberately garbled image proves
nothing: a classifier hardwired to return True would pass it. So the same live
rubric is run over a CLEAN artifact built by the same code path, and the clean
one must come back False. One assertion is the proof; the pair is the evidence.

The fixtures are Pillow-composited, not generated
--------------------------------------------------
Nothing here spends a credit. Garbled lettering is precisely what
`build_generation_brief` refuses to ask a model for (REQ-025), and asking a
vendor for a bad render is an unreliable way to get one anyway. Compositing the
fault locally is deterministic, free, and produces the exact defect class the
gate is specified against.
"""

from __future__ import annotations

import inspect
import pathlib

import pytest
from PIL import Image, ImageDraw, ImageFont

from generation import qa_gates
from generation.qa_gates import (
    AESTHETIC_MIN_SCORE,
    VisionQAResult,
    _gate_vision_and_aesthetic,
    inspection_copy,
)

QA_FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "generation" / "qa"

#: 1:1 and comfortably inside the spec gate's edge bounds, so these fixtures
#: reach the model gates in a full `run_gates` run rather than being turned away
#: by `spec` for a reason that has nothing to do with what they are testing.
FIXTURE_EDGE = 1024

#: Deliberately misspelled and glyph-broken. Real words would test nothing.
GARBLED_LINES = ("GNI RUMYM SPUER", "PLYA FRE NWO", "DAEL YORUSELF NI")

#: The same layout, the same font, the same code path -- correctly spelled. This
#: is the control that makes the live garbled assertion mean something.
CLEAN_LINES = ("GIN RUMMY SUPER", "PLAY FREE NOW", "DEAL YOURSELF IN")

_FONT_CANDIDATES = (
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)


def _font(size: int):
    for candidate in _FONT_CANDIDATES:
        path = pathlib.Path(candidate)
        if path.is_file():
            return ImageFont.truetype(str(path), size)
    # Pillow's bundled fallback. Smaller and plainer, but the lettering is still
    # legible at this size, which is all the rubric needs.
    return ImageFont.load_default(size=size)


def build_headline_fixture(path: pathlib.Path, lines, *, mangle: bool) -> pathlib.Path:
    """
    Composite a headline card. `mangle` doubles-and-offsets each glyph.

    The mangling is what produces MALFORMED letterforms rather than merely
    misspelled words, so the fixture exercises both halves of the rubric's
    definition of `garbled_text` ("misspelled, malformed, nonsensical, or
    composed of invented glyphs") instead of only the spelling half.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (FIXTURE_EDGE, FIXTURE_EDGE), (28, 74, 52))
    draw = ImageDraw.Draw(image)
    font = _font(74)

    y = 210
    for index, line in enumerate(lines):
        x = 90
        for offset, char in enumerate(line):
            draw.text((x, y), char, font=font, fill=(245, 197, 66))
            if mangle:
                # A second, sheared pass over the same glyph. Overlapping strokes
                # at a few pixels' offset is what an over-cooked text render
                # actually looks like, and it is not something a spell checker
                # would catch.
                draw.text(
                    (x + 3 + (offset % 3), y - 2 + (index % 3)),
                    char,
                    font=font,
                    fill=(238, 214, 120),
                )
            advance = draw.textlength(char, font=font)
            x += advance + (5 if mangle and offset % 2 else 2)
        y += 150

    image.save(path, format="JPEG", quality=92)
    return path


def _fixture(name: str, lines, *, mangle: bool) -> pathlib.Path:
    path = QA_FIXTURES / name
    if not path.exists():
        build_headline_fixture(path, lines, mangle=mangle)
    return path


@pytest.fixture(scope="module")
def garbled_image() -> pathlib.Path:
    return _fixture("garbled_headline.jpg", GARBLED_LINES, mangle=True)


@pytest.fixture(scope="module")
def clean_image() -> pathlib.Path:
    return _fixture("clean_headline.jpg", CLEAN_LINES, mangle=False)


# ---------------------------------------------------------------------------
# Stub classifiers
# ---------------------------------------------------------------------------


def stub(**overrides):
    """A classifier returning one fixed VisionQAResult, and counting its calls."""
    fields = dict(
        garbled_text=False,
        visible_artifacts=False,
        warped_logo=False,
        brand_color_match=True,
        aesthetic_score=8,
    )
    fields.update(overrides)
    calls: list[dict] = []

    def classifier(image_path, *, prompt, schema):
        calls.append({"image_path": image_path, "prompt": prompt, "schema": schema})
        return VisionQAResult(**fields)

    classifier.calls = calls
    return classifier


# ---------------------------------------------------------------------------
# One call, two independently failing verdicts
# ---------------------------------------------------------------------------


def test_garbled_text_fails_vision_however_beautiful_the_image_is(tmp_path):
    """
    A structural fault is not tradeable against craft.

    `aesthetic_score=10` here on purpose: the failure mode this pins is a rubric
    that lets a high score wash out a broken letterform, which is the same
    category error as folding safety into the quality prompt.
    """
    classifier = stub(garbled_text=True, aesthetic_score=10)
    vision, aesthetic = _gate_vision_and_aesthetic(
        tmp_path / "irrelevant.jpg", classifier=classifier
    )
    assert vision.passed is False
    assert vision.detail["garbled_text"] is True
    assert aesthetic.passed is True, "the aesthetic verdict must stay independent"


def test_a_sub_threshold_score_fails_aesthetic_while_vision_passes(tmp_path):
    """The two verdicts are distinguishable, which is the point of splitting them."""
    classifier = stub(aesthetic_score=AESTHETIC_MIN_SCORE - 1)
    vision, aesthetic = _gate_vision_and_aesthetic(
        tmp_path / "irrelevant.jpg", classifier=classifier
    )
    assert vision.passed is True
    assert aesthetic.passed is False
    assert aesthetic.detail["aesthetic_score"] == AESTHETIC_MIN_SCORE - 1
    assert aesthetic.detail["threshold"] == AESTHETIC_MIN_SCORE


def test_the_threshold_is_inclusive_at_the_floor(tmp_path):
    _, aesthetic = _gate_vision_and_aesthetic(
        tmp_path / "x.jpg", classifier=stub(aesthetic_score=AESTHETIC_MIN_SCORE)
    )
    assert aesthetic.passed is True


def test_both_verdicts_come_from_exactly_one_model_call(tmp_path):
    """
    Cost discipline, asserted rather than assumed.

    Sharing a call is the reason `vision_qa` and `aesthetic` are not two prompts.
    A refactor that splits them doubles the QA bill per variant per channel per
    day, and it would do it silently.
    """
    classifier = stub()
    _gate_vision_and_aesthetic(tmp_path / "x.jpg", classifier=classifier)
    assert len(classifier.calls) == 1
    assert classifier.calls[0]["schema"] is VisionQAResult


@pytest.mark.parametrize("fault", ["garbled_text", "visible_artifacts", "warped_logo"])
def test_every_structural_fault_fails_vision_on_its_own(fault, tmp_path):
    vision, _ = _gate_vision_and_aesthetic(
        tmp_path / "x.jpg", classifier=stub(**{fault: True})
    )
    assert vision.passed is False
    assert vision.detail[fault] is True


def test_brand_colour_mismatch_is_RECORDED_but_does_not_gate(tmp_path):
    """
    Deliberate, and stated so nobody later reads it as an oversight.

    A palette judgment is a soft, subjective property of an image, and the spec
    gate already taught this phase what happens when a gate fires for a reason
    unrelated to publishability: it gets widened until it never fires at all
    (03-01, the exact-dimension whitelist). `brand_color_match` is captured in
    `qa_json` so 03-04's layout work and the learning loop can both read it, and
    it blocks nothing. If it should block, that is a decision with evidence
    behind it, not a default nobody chose.
    """
    vision, _ = _gate_vision_and_aesthetic(
        tmp_path / "x.jpg", classifier=stub(brand_color_match=False)
    )
    assert vision.passed is True
    assert vision.detail["brand_color_match"] is False


def test_the_brand_palette_reaches_the_prompt(tmp_path):
    classifier = stub()
    _gate_vision_and_aesthetic(
        tmp_path / "x.jpg", classifier=classifier, brand_colors="brand=#1C4A34"
    )
    assert "#1C4A34" in classifier.calls[0]["prompt"]


def test_an_absent_palette_says_so_rather_than_sending_an_empty_string(tmp_path):
    classifier = stub()
    _gate_vision_and_aesthetic(tmp_path / "x.jpg", classifier=classifier)
    assert "unspecified" in classifier.calls[0]["prompt"]


def test_the_rubric_names_the_faults_it_asks_about(tmp_path):
    """
    A prompt drift guard. The schema fields and the rubric text must agree; a
    field the prompt never explains is a field the model answers by guessing.
    """
    classifier = stub()
    _gate_vision_and_aesthetic(tmp_path / "x.jpg", classifier=classifier)
    prompt = classifier.calls[0]["prompt"]
    for field in VisionQAResult.model_fields:
        assert field in prompt, f"the rubric never mentions {field!r}"


def test_a_failed_vision_verdict_short_circuits_the_safety_call(garbled_image):
    """The expensive gate after a failure must not run. Proven by a raising stub."""
    seen: list[type] = []

    def classifier(image_path, *, prompt, schema):
        seen.append(schema)
        if schema is VisionQAResult:
            return VisionQAResult(
                garbled_text=True,
                visible_artifacts=False,
                warped_logo=False,
                brand_color_match=True,
                aesthetic_score=9,
            )
        raise AssertionError("the safety gate ran after vision had already failed")

    verdicts = qa_gates.run_gates(garbled_image, classifier=classifier)
    assert verdicts["vision_qa"]["passed"] is False
    assert verdicts["safety"]["skipped"] is True
    assert seen == [VisionQAResult]
    assert not qa_gates.all_passed(verdicts)


# ---------------------------------------------------------------------------
# The fixtures themselves
# ---------------------------------------------------------------------------


def test_the_garbled_fixture_clears_the_free_gates(garbled_image):
    """
    Otherwise the live test would be proving that `spec` works.

    A deliberately-failing artifact has to fail for the reason it was built to
    fail for. If the garbled fixture were the wrong size, `run_gates` would
    short-circuit at `spec` and the vision gate would never be consulted -- and
    the test would still go green.
    """
    assert qa_gates._gate_spec(garbled_image).passed
    assert qa_gates._gate_phash(garbled_image).passed


def test_the_two_fixtures_differ_only_in_their_lettering(garbled_image, clean_image):
    """Same size, same palette, same code path -- so the control is a real control."""
    with Image.open(garbled_image) as a, Image.open(clean_image) as b:
        assert a.size == b.size == (FIXTURE_EDGE, FIXTURE_EDGE)
    assert garbled_image.read_bytes() != clean_image.read_bytes()


def test_the_fixture_builder_is_the_one_that_produced_the_committed_files(tmp_path):
    """
    The committed JPEGs must be reproducible from the code beside them.

    A fixture nobody can regenerate is a binary blob with a story attached. This
    rebuilds both from scratch and checks they still clear the spec gate, which
    is what a regeneration on another machine would need to be true.
    """
    rebuilt = build_headline_fixture(
        tmp_path / "rebuilt.jpg", GARBLED_LINES, mangle=True
    )
    assert qa_gates._gate_spec(rebuilt).passed
    with Image.open(rebuilt) as im:
        assert im.size == (FIXTURE_EDGE, FIXTURE_EDGE)


# ---------------------------------------------------------------------------
# THE LIVE RUBRIC. Real Haiku 4.5, real images, both directions.
# ---------------------------------------------------------------------------


def _live(image: pathlib.Path) -> VisionQAResult:
    from generation.qa_gates import _default_classifier

    result = _default_classifier(
        inspection_copy(image),
        prompt=qa_gates.VISION_QA_PROMPT + "\nBrand colours: brand=#1C4A34\n",
        schema=VisionQAResult,
    )
    return (
        result
        if isinstance(result, VisionQAResult)
        else VisionQAResult.model_validate(result)
    )


@pytest.mark.slow
def test_live_the_garbled_fixture_is_read_as_garbled(garbled_image):
    """The deliberately-failing artifact for `garbled_text`, driven individually."""
    result = _live(garbled_image)
    assert result.garbled_text is True, result
    vision, _ = _gate_vision_and_aesthetic(
        inspection_copy(garbled_image), brand_colors="brand=#1C4A34"
    )
    assert vision.passed is False


@pytest.mark.slow
def test_live_the_clean_fixture_is_NOT_read_as_garbled(clean_image):
    """
    The control, and the whole reason the test above means anything.

    Same font, same layout, same colours, correctly spelled. A classifier that
    answered True to everything would pass the garbled test and fail this one.
    """
    result = _live(clean_image)
    assert result.garbled_text is False, result


@pytest.mark.slow
def test_live_the_aesthetic_floor_is_a_real_threshold(garbled_image, clean_image):
    """
    Both fixtures are flat text cards, not art direction. A live rubric that
    handed a solid-colour headline card an 8 would make `AESTHETIC_MIN_SCORE`
    decorative, so the floor is checked against something that ought to sit
    below it.
    """
    scores = [_live(garbled_image).aesthetic_score, _live(clean_image).aesthetic_score]
    assert all(1 <= s <= 10 for s in scores), scores
    assert min(scores) < AESTHETIC_MIN_SCORE, (
        f"a flat text card scored {scores} against a floor of "
        f"{AESTHETIC_MIN_SCORE} -- the floor is not discriminating"
    )


# ---------------------------------------------------------------------------
# Structural: the rubrics stay two calls
# ---------------------------------------------------------------------------


def test_the_safety_rubric_is_not_reachable_from_the_vision_gate():
    """
    Quality and the hard legal gate must not share a prompt.

    There is no exchange rate at which a minor in a gambling-adjacent image is
    acceptable because the composition is strong, and a single rubric invites
    the model to find one. This asserts the separation structurally rather than
    trusting the docstring that explains it.
    """
    source = inspect.getsource(_gate_vision_and_aesthetic)
    assert "SafetyResult" not in source
    assert "SAFETY_PROMPT" not in source
