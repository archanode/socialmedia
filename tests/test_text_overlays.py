"""
The four text-overlay archetypes, their rotation, and the length guard.

Operator, 2026-09-18: four distinct layouts, alternating, for every asset in
the portfolio and every asset added later.
"""

from __future__ import annotations

import pytest

from generation import text_overlays as t


def test_there_are_exactly_four_archetypes_with_stable_ids():
    """
    The ids are recorded against posts so outcomes can be compared. Renaming
    one silently re-labels every post that already ran under it.
    """
    assert [a.id for a in t.ARCHETYPES] == [
        "negative_space_field",
        "type_as_object",
        "framed_inset",
        "depth_sandwich",
    ]


def test_consecutive_items_cycle_through_all_four():
    seen = [t.archetype_for(i).id for i in range(100, 108)]
    assert seen[:4] == seen[4:]
    assert len(set(seen)) == 4


def test_the_rotation_is_stable_across_calls():
    """
    Keyed on the item id, not a counter or a random draw: a regeneration must
    test the SAME layout that failed, not a different one.
    """
    assert t.archetype_for(75).id == t.archetype_for(75).id
    assert t.archetype_for(75).id != t.archetype_for(76).id


def test_every_archetype_carries_the_fidelity_rules():
    for a in t.ARCHETYPES:
        treatment = t.treatment_for(
            next(i for i in range(200) if t.archetype_for(i).id == a.id)
        )
        assert t.FIDELITY_RULES in treatment


def test_no_archetype_direction_contains_content():
    """
    `treatment` is DIRECTION, never content -- only `headline` and `cta` are
    quoted to the model, which is what lets the fidelity gate check the pixels
    against exact strings. A direction that smuggled in a phrase would be
    unverifiable by construction.
    """
    for a in t.ARCHETYPES:
        assert '"' not in a.direction, a.id


def test_no_archetype_asks_for_a_logo():
    """
    REQ-025's amendment covers the caption-side copy block ONLY. `briefs`
    refuses a logo request wherever it appears, including in the treatment --
    so an archetype that mentioned one would refuse every post using it.
    """
    from generation.briefs import _refuse_logo_request, GenerationBriefRefused

    for a in t.ARCHETYPES:
        _refuse_logo_request(a.direction, where=a.id)  # must not raise
    with pytest.raises(GenerationBriefRefused):
        _refuse_logo_request("put the wordmark here", where="control")


def test_the_asset_direction_is_appended_not_replaced():
    """
    How type and photographs interact is portfolio-wide; the palette, type
    stack and contrast floors are the asset's. The eighth instance of the
    one-asset bug was a constant that was right for one product.
    """
    tactic = "Use duel_teal plates only, never as text on light."
    treatment = t.treatment_for(75, tactic)
    assert tactic in treatment
    assert t.FIDELITY_RULES in treatment
    assert treatment.index(t.FIDELITY_RULES) < treatment.index(tactic)


def test_an_absent_asset_tactic_is_simply_omitted():
    for empty in (None, "", "   "):
        treatment = t.treatment_for(75, empty)
        assert "Brand-specific direction" not in treatment


# ---------------------------------------------------------------------------
# The length guard -- why D-68 is not simply being un-reverted
# ---------------------------------------------------------------------------


def test_only_two_archetypes_ask_the_model_for_lettering():
    """
    A and C are composited and always ship. That is what makes a fidelity
    streak cost half the output rather than all of it, the way it did on
    2026-09-13 when every still was model-rendered and no image reached the
    feed for days.
    """
    assert t.MODEL_RENDERED_ARCHETYPES == {"type_as_object", "depth_sandwich"}
    assert len(t.MODEL_RENDERED_ARCHETYPES) * 2 == len(t.ARCHETYPES)


@pytest.mark.parametrize(
    "hook",
    ["Same set, same second.", "Your move.", "Two players. One grid."],
)
def test_short_plain_copy_may_be_model_rendered(hook):
    assert t.may_model_render(hook) is True


@pytest.mark.parametrize(
    "hook",
    [
        "There is no app to install.",
        "Here is what a month on ClickBid actually looks like, before you decide.",
    ],
)
def test_a_sentence_falls_back_to_compositing(hook):
    """
    The measured failure was a SENTENCE: D-68 was reverted because the model
    "could not render the hook sentence". The guard is on exactly that.
    """
    assert t.may_model_render(hook) is False


def test_a_long_cta_disqualifies_a_short_headline():
    """
    Both strings are sent and both are checked by `expected_strings()`, so a
    short headline with a long CTA fails fidelity just as surely.
    """
    assert t.may_model_render("Your move.", "Tap the link in our bio to begin") is False


def test_characters_the_model_must_interpret_are_refused():
    """
    A curly quote, an em dash or an ellipsis glyph is where "spelled exactly as
    written" quietly stops being true -- and the gate then fails on a
    difference no human would call a misspelling.
    """
    assert t.may_model_render("Beat the clock — not the odds") is False
    assert t.may_model_render("It’s your move") is False


def test_empty_copy_is_never_model_rendered():
    for empty in (None, "", "   "):
        assert t.may_model_render(empty) is False


# ---------------------------------------------------------------------------
# The hook ceiling (2026-09-21)
# ---------------------------------------------------------------------------
#
# Measured across the last 45 still variants: the rotation assigned a
# model-rendered archetype 21 times, the prompt actually asked for one 3 times,
# and headline lengths ran min 19 / median 72 / max 109 against a ceiling of
# 32. The copywriter was never told which layout its words were for, so
# `may_model_render` silently chose the other lane after the copy was paid for.


def test_the_ceiling_is_exactly_what_the_guard_enforces():
    """
    THE POINT OF THE WHOLE CHANGE. Telling the model "keep it short" while
    `may_model_render` tests 32 reproduces the silent fallback -- the prompt
    and the guard have to be the same number or the guard keeps winning.
    """
    for item_id in range(40):
        ceiling = t.hook_ceiling_for(item_id)
        if ceiling is None:
            continue
        assert ceiling == (t.MAX_MODEL_RENDERED_CHARS, t.MAX_MODEL_RENDERED_WORDS)


def test_a_ceiling_is_given_exactly_to_the_model_rendered_archetypes():
    """
    None for the composited two. A ceiling there would be an invented
    constraint on half the output: Pillow fits text to its box, so nothing
    about a long hook is unrenderable on archetypes A and C.
    """
    for item_id in range(40):
        wants = t.archetype_for(item_id).id in t.MODEL_RENDERED_ARCHETYPES
        assert (t.hook_ceiling_for(item_id) is not None) is wants


def test_copy_written_to_the_ceiling_actually_clears_the_guard():
    """
    The round trip, which is the only thing that proves the fix WORKS rather
    than merely that a number was passed around. A hook written to the stated
    ceiling must satisfy `may_model_render` -- if it does not, the copywriter
    would obey the prompt and still be sent down the composited lane.
    """
    model_rendered = next(
        i for i in range(40) if t.hook_ceiling_for(i) is not None
    )
    max_chars, max_words = t.hook_ceiling_for(model_rendered)
    hook = "Who blinks first?"          # 17 chars, 3 words
    cta = "Play a hand tonight."        # 20 chars, 4 words
    assert len(hook) <= max_chars and len(hook.split()) <= max_words
    assert len(cta) <= max_chars and len(cta.split()) <= max_words
    assert t.may_model_render(hook, cta) is True


def test_the_measured_failure_still_fails():
    """
    Item 34's real hook, 57 characters. The guard must still refuse it -- the
    fix is to stop ASKING for sentences, never to start rendering them. D-68
    was reverted because the model could not spell one.
    """
    assert t.may_model_render(
        "Remember the 7 of hearts they threw away three turns back?"
    ) is False
