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
