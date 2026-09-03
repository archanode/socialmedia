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
    _TEXT_RENDER_MARKERS,
    GenerationBriefRefused,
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
