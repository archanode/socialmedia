"""
REQ-025 at the choke point: every marker refuses, and ordinary prose does not.

Two failure modes, and the second is the one that actually kills gates. A gate
that misses a violation is obviously bad. A gate that refuses legitimate input
is worse in practice, because the response to a gate that cries wolf is to work
around it, and a worked-around gate protects nothing while still appearing in
the test suite.

So this file tests both directions, and the false-positive cases are real
sentences a copywriter would write -- "textured linen", "add textural depth" --
which a plain substring check over the deny-list would refuse. That check WAS
the first implementation; these tests are why it is not the current one.
"""

from __future__ import annotations

import pytest

from generation.briefs import (
    _MARKER_RE,
    _TEXT_PARAM_WORDS,
    _TEXT_RENDER_MARKERS,
    GenerationBriefRefused,
    LOGO_KEEPOUT_HEIGHT_RATIO,
    LOGO_KEEPOUT_WIDTH_RATIO,
    RenderText,
    build_generation_brief,
)


@pytest.mark.parametrize("marker", _TEXT_RENDER_MARKERS)
def test_every_marker_refuses(marker: str):
    """
    Parametrized over the deny-list itself, not over a copy of it.

    A hand-written list of cases here would drift from the constant the moment
    somebody added a marker, and would drift silently -- the new marker would be
    unenforced and every test would stay green. Iterating the real tuple means
    adding a marker adds a test.
    """
    with pytest.raises(GenerationBriefRefused):
        build_generation_brief(
            "text2image_soul_v2", f"a warm autumn card table, {marker} something"
        )


@pytest.mark.parametrize("marker", _TEXT_RENDER_MARKERS)
def test_every_marker_refuses_in_upper_and_mixed_case(marker: str):
    for variant in (marker.upper(), marker.title(), marker.capitalize()):
        with pytest.raises(GenerationBriefRefused):
            build_generation_brief(
                "text2image_soul_v2", f"a scene, {variant}, softly lit"
            )


def test_a_marker_buried_mid_sentence_is_caught():
    """Not anchored to the start. A smuggled instruction is smuggled in the middle."""
    with pytest.raises(GenerationBriefRefused) as excinfo:
        build_generation_brief(
            "text2image_soul_v2",
            "a wide autumn table scene, shot on 50mm, with a small wooden sign "
            "that reads Gin Rummy Super in the corner, soft window light",
        )
    assert excinfo.value.marker == "sign that reads"


def test_the_refusal_names_the_phrase_to_fix():
    """
    An operator reading a dead_letter row needs the marker, not just "rejected".

    `reason` is a class attribute so a handler can branch on the KIND of
    refusal; `marker` is per-instance so a human can fix the specific sentence.
    """
    with pytest.raises(GenerationBriefRefused) as excinfo:
        build_generation_brief("text2image_soul_v2", "a table with written text")
    assert excinfo.value.marker == "written text"
    assert excinfo.value.reason == "text_render_instruction"
    assert "REQ-025" in str(excinfo.value)


# ---------------------------------------------------------------------------
# The other direction: prose that must NOT be refused
# ---------------------------------------------------------------------------

LEGITIMATE_PROMPTS = [
    # `with textured` contains `with text`; `add textural` contains `add text`.
    # A plain substring deny-list refuses both of these, and they are ordinary
    # scene descriptions.
    "a card table draped with textured linen, warm afternoon light",
    "a still life of a fanned deck, add textural depth to the wood grain",
    "an autumn tabletop, subtle vignette, no people",
    "a teacup beside a deck of cards, shallow depth of field",
    # `context`, `pretext`, `textile` all contain `text`.
    "a cosy interior context, woollen textile in the foreground",
    # `words` alone is fine; `the words` is the marker.
    "a scene evoking quiet afternoons, unhurried, wordless",
]


@pytest.mark.parametrize("prompt", LEGITIMATE_PROMPTS)
def test_ordinary_scene_prose_is_accepted(prompt: str):
    brief = build_generation_brief("text2image_soul_v2", prompt)
    assert brief["prompt"] == prompt


def test_word_boundaries_are_what_makes_that_work():
    """
    Pin the mechanism, not just the outcome.

    If somebody replaces the regex with a substring loop, the parametrized
    cases above go red and this one explains why in one line.
    """
    assert _MARKER_RE.search("with textured linen") is None
    assert _MARKER_RE.search("add textural depth") is None
    assert _MARKER_RE.search("with text overlay") is not None


# ---------------------------------------------------------------------------
# The builder's other refusals
# ---------------------------------------------------------------------------


def test_an_empty_prompt_is_refused():
    """An empty prompt is not a cheap generation; it is an unpredictable one."""
    with pytest.raises(ValueError):
        build_generation_brief("text2image_soul_v2", "   ")


def test_an_empty_job_type_is_refused():
    with pytest.raises(ValueError):
        build_generation_brief("", "an autumn card table")


def test_params_pass_through_verbatim():
    """
    The returned dict IS the request and IS what lands in request_json.

    No second, prettier copy that could drift from what was actually sent.
    """
    brief = build_generation_brief(
        "text2image_soul_v2", "an autumn card table", aspect_ratio="1:1", seed=7
    )
    assert brief == {
        "job_type": "text2image_soul_v2",
        "prompt": "an autumn card table",
        "aspect_ratio": "1:1",
        "seed": 7,
    }


# ---------------------------------------------------------------------------
# WR-03 -- the params are a second door into the same model
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("word", sorted(_TEXT_PARAM_WORDS))
def test_a_param_name_that_asks_for_text_is_refused(word: str):
    """
    Parametrized over the real constant, same reason as the marker list above.

    The name is the only place this request is visible. `params={"text": "GIN
    RUMMY SUPER"}` -- WR-03's worked example -- contains no marker phrase in the
    value, and `_param_args` turns it into `["--text", "GIN RUMMY SUPER"]` and
    hands it to the image model.
    """
    with pytest.raises(GenerationBriefRefused) as caught:
        build_generation_brief(
            "text2image_soul_v2", "an autumn card table", **{word: "GIN RUMMY SUPER"}
        )
    assert caught.value.marker == word


def test_a_compound_param_name_is_split_on_underscores():
    """
    `--overlay-text` is the spelling a future model will ship, and it is not in
    the word list as a whole. Splitting on `_` is what makes one entry cover
    every compound that contains it.
    """
    for key in ("overlay_text", "text_overlay", "caption_style", "burn_in_subtitles"):
        with pytest.raises(GenerationBriefRefused):
            build_generation_brief("text2image_soul_v2", "a card table", **{key: "x"})


def test_a_param_value_carrying_a_marker_phrase_is_refused():
    """
    The other half. A legitimately-named param can still carry the instruction.
    """
    with pytest.raises(GenerationBriefRefused) as caught:
        build_generation_brief(
            "text2image_soul_v2",
            "an autumn card table",
            negative_prompt="a sign that reads GIN RUMMY",
        )
    assert caught.value.marker == "sign that reads"


def test_the_value_check_sees_what_argv_sees_not_only_strings():
    """
    `_param_args` does `str(value)` on everything, so the check does too.

    A list or a dict that stringifies to a text-render instruction reaches the
    model exactly as a bare string would; a check written against `isinstance(
    value, str)` would look at a different thing from the one being sent.
    """
    with pytest.raises(GenerationBriefRefused):
        build_generation_brief(
            "text2image_soul_v2", "a card table", style=["moody", "with the caption"]
        )


def test_ordinary_params_still_pass():
    """
    The false-refusal direction, which matters as much here as for the prompt.

    These are the params the pipeline actually sends today. A gate that refuses
    `aspect_ratio` gets deleted within a week.
    """
    brief = build_generation_brief(
        "text2video_kling3_0",
        "a card table, warm afternoon light",
        aspect_ratio="9:16",
        quality="high",
        duration=5,
        seed=7,
        negative_prompt="blurry, textured noise, add textural depth",
        style=None,
    )
    assert brief["aspect_ratio"] == "9:16"
    assert brief["negative_prompt"].startswith("blurry")


# ---------------------------------------------------------------------------
# The lockup keep-out (2026-09-21)
# ---------------------------------------------------------------------------
#
# Item 34 gate-failed four times on `text_fidelity` over one missing `?`, and
# the rejected frames showed why: the composited lockup landed on the last
# words of a model-drawn copy panel. `_render_text_instruction` now names the
# corner as occupied. These tests guard the two halves of that fix -- that the
# sentence is actually sent, and that the numbers in it still bound the real
# mark for every brand kit this system ships.


def test_render_instruction_reserves_the_logo_corner():
    """
    The keep-out reaches the model, and says WHERE rather than only "no logo".

    "Do not draw a logo" and "leave room for the logo" are different
    instructions, and only the second one prevents an occlusion -- the old
    sentence said the first and item 34 still lost its question mark under the
    mark. So this asserts the geometry is present, not merely the prohibition.
    """
    brief = build_generation_brief(
        "text2image_soul_v2",
        "a card table, warm afternoon light",
        render_text=RenderText(headline="Who blinks first?", cta="Play a hand."),
    )
    prompt = brief["prompt"]
    assert "BOTTOM-RIGHT" in prompt
    assert f"{round(LOGO_KEEPOUT_WIDTH_RATIO * 100)}%" in prompt
    assert f"{round(LOGO_KEEPOUT_HEIGHT_RATIO * 100)}%" in prompt
    # The prohibition it sits beside is still there -- the keep-out ADDS to the
    # REQ-025 boundary, it does not soften it.
    assert "No logo, no wordmark" in prompt


def test_no_keepout_sentence_when_the_model_draws_no_text():
    """
    A composited still never hears about the corner, because nothing it can do
    about it. `render_text=None` is the whole composited lane (archetypes A and
    C), and a keep-out in that prompt would be scene direction bought with
    tokens for no effect.
    """
    brief = build_generation_brief(
        "text2image_soul_v2", "a card table, warm afternoon light"
    )
    assert "BOTTOM-RIGHT" not in brief["prompt"]


@pytest.mark.parametrize(
    "kit_slug", ["ginrummysuper", "word-match", "clickbid"]
)
@pytest.mark.parametrize("frame", [(1080, 1350), (1080, 1920), (1080, 1080)])
def test_keepout_bounds_the_real_mark_for_every_kit(
    kit_slug: str, frame: tuple[int, int]
):
    """
    THE TRIPWIRE, and the reason the ratios are a worst case rather than a
    measurement of one logo.

    `_paste_logo` sizes the mark at 18% of the frame WIDTH and lets its HEIGHT
    follow the logo's own aspect, which is per-asset: ginrummysuper is square
    (1.01), clickbid is a wide bar (0.26). A single stated height that happens
    to fit clickbid would understate ginrummysuper's by a factor of four -- and
    ginrummysuper is the asset the collision actually happened on.

    So the declared box must COVER the real one for every kit and every shipped
    aspect. A new brand kit with a taller mark fails here instead of quietly
    reintroducing the defect in production, which is the failure mode this
    project has now hit eight times: a constant that is right with one asset
    and wrong with two.
    """
    from PIL import Image

    from generation import compositing
    from generation.brand_kit import load_brand_kit

    kit = load_brand_kit(kit_slug)
    width, height = frame
    logo = Image.open(kit.logo_path)
    drawn_w = width * 0.18
    drawn_h = drawn_w * (logo.height / logo.width)

    assert drawn_w <= LOGO_KEEPOUT_WIDTH_RATIO * width, (
        f"{kit_slug}: the mark is drawn {drawn_w:.0f}px wide on a "
        f"{width}x{height} frame, wider than the "
        f"{LOGO_KEEPOUT_WIDTH_RATIO:.0%} the model is told to keep clear"
    )
    assert drawn_h <= LOGO_KEEPOUT_HEIGHT_RATIO * height, (
        f"{kit_slug}: the mark is drawn {drawn_h:.0f}px tall on a "
        f"{width}x{height} frame, taller than the "
        f"{LOGO_KEEPOUT_HEIGHT_RATIO:.0%} the model is told to keep clear. "
        f"Its aspect is {logo.height / logo.width:.2f}; raise "
        f"LOGO_KEEPOUT_HEIGHT_RATIO rather than shipping the collision."
    )
    # The margin the keep-out tells the model to inset by is the one the paste
    # actually uses, so the two describe the same rectangle.
    assert compositing.SAFE_MARGIN_RATIO == 0.06
