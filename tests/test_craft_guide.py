"""
The distilled craft guide and voice checklist (operator 2026-10-06,
docs/SKILL_ROUTING.md). Third-party skills reach the runtime ONLY through these
files, so these tests are the evidence-discipline gate on everything they
carried: no performance numbers, no vendor pitches, no outbound engagement,
no engagement-bait instructions, and the right place in the prompt.
"""

from __future__ import annotations

import pathlib
import re

import pytest

from generation import guides

CRAFT = guides.SHARED_DIR / "craft.md"
VOICE = guides.GUIDES_DIR / "ginrummysuper" / "voice.md"

#: Shapes of a performance claim: "40%", "3x", "2.5x", "in 3 seconds",
#: "5 times more", "up to 70". Prose numbers in non-claim contexts (one ask per
#: post, list numbering, REQ ids, dates) do not match these.
CLAIM_SHAPES = (
    r"\d+(\.\d+)?\s*%",
    r"\b\d+(\.\d+)?\s*[xX]\b",
    r"\b\d+(\.\d+)?\s*(seconds?|secs?)\b",
    r"\b\d+\s*times\b",
    r"\bup to \d+",
)
VENDORS = ("vyral", "motion app", "mrbeast", "hormozi", "check the site", "pricing")


@pytest.fixture(params=[CRAFT, VOICE], ids=["craft", "voice"])
def doc(request) -> str:
    assert request.param.is_file(), f"{request.param} is missing"
    return request.param.read_text(encoding="utf-8")


def test_no_performance_numbers(doc):
    for shape in CLAIM_SHAPES:
        hits = re.findall(shape, doc)
        assert not hits, f"performance-claim shape {shape!r}: {hits}"


def test_no_vendor_pitches(doc):
    # Section F lists what the guide deliberately EXCLUDES ("any product pitch,
    # pricing pointer...") -- naming the exclusion is not a pitch.
    low = doc.lower().split("## f.")[0]
    for v in VENDORS:
        # the provenance lines name the source REPO; a pitch is anything else
        for line in low.splitlines():
            if v in line and "distilled from" not in line and "vyralcontent/" not in line:
                pytest.fail(f"vendor mention {v!r}: {line.strip()[:120]}")


def test_no_instruction_to_engage_with_other_accounts(doc):
    low = doc.lower()
    for phrase in ("comment on their", "comment on other", "like their posts", "follow accounts",
                   "engage with other accounts", "reply to other creators"):
        assert phrase not in low, phrase


def test_lengths_stay_small_enough_for_every_prompt():
    assert len(CRAFT.read_text(encoding="utf-8").split()) <= 3000
    assert len(VOICE.read_text(encoding="utf-8").split()) <= 900


def test_craft_sits_after_the_playbook_once_in_the_copy_prompt():
    from generation import compliance
    from generation.copy import build_copy_prompt

    rules = compliance.load_compliance_rules("ginrummysuper")
    prompt = build_copy_prompt(rules, platform="instagram", occasion_brief="A rule card about the knock.")
    assert prompt.count(guides.CRAFT_OPEN) == 1 and prompt.count(guides.CRAFT_CLOSE) == 1
    if guides.PLAYBOOK_CLOSE in prompt:
        assert prompt.index(guides.PLAYBOOK_CLOSE) < prompt.index(guides.CRAFT_OPEN)
    # Static before variable: the per-post section comes after the craft notes.
    assert prompt.index(guides.CRAFT_CLOSE) < prompt.index("## This post")


def test_learnings_reach_the_copy_prompt_labelled():
    from generation import compliance
    from generation.copy import build_copy_prompt

    rules = compliance.load_compliance_rules("ginrummysuper")
    line = ("[HYPOTHESIS UNDER TEST] hook_type=question outperforms its channel's median "
            "(posterior 0.70, 31%-wide CI [0.53, 0.84], n_obs=21, own evidence)")
    prompt = build_copy_prompt(rules, platform="instagram", occasion_brief="x", learnings=line)
    assert line in prompt
    assert "never state it as a fact" in prompt
    assert prompt.index(line) > prompt.index(guides.CRAFT_CLOSE), "variable content goes last"


def test_engagement_bait_is_refused_by_compliance():
    from generation import compliance

    rules = compliance.load_compliance_rules("ginrummysuper", refresh=True)
    terms = (*rules.deny_terms, *rules.review_terms)

    def hits(s):
        return [t for t in terms if compliance.term_pattern(t).search(s)]

    assert hits("Tag your gin rummy nemesis.")
    assert hits("Comment 1 or 2 below!")
    assert not hits("Who taught you, and would they still beat you? Tell us below.")
