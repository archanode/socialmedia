"""
The minor check, as the operator set it on 2026-10-07.

"both gin rummy super and word match are NOT blocked for under 18 although we
do not market it to them (the gin rummy super i mean, word match is fine for
under 18) so the rule is misplaced". Pinned here so it cannot drift either way:
Word Match records a minor and ships; Gin Rummy Super still blocks a clear one;
neither reads ambiguity, blur or a game avatar as a minor.
"""

from __future__ import annotations

import pathlib

from generation import compliance, qa_gates
from generation.qa_gates import SafetyResult


def _stub(contains_minor: bool):
    def call(image_path, *, prompt, schema, on_cost=None):
        return SafetyResult(contains_minor=contains_minor, nsfw=False,
                            gambling_positioning_violation=False,
                            finding="a young person" if contains_minor else "")
    return call


def _gate(slug: str, contains_minor: bool):
    rules = compliance.load_compliance_rules(slug)
    return qa_gates._gate_safety(pathlib.Path("unused.jpg"), classifier=_stub(contains_minor), rules=rules)


def test_word_match_records_a_minor_and_ships():
    r = _gate("word-match", True)
    assert r.passed
    assert "contains_minor" in r.detail["advisory_violations"]
    assert r.detail["blocking_violations"] == []


def test_gin_rummy_super_still_blocks_a_clear_minor():
    r = _gate("ginrummysuper", True)
    assert not r.passed
    assert r.detail["blocking_violations"] == ["contains_minor"]


def test_the_exemption_is_word_match_only():
    assert qa_gates.MINOR_ADVISORY_ASSETS == frozenset({"word-match"})


def test_ambiguity_blur_and_avatars_are_not_a_minor():
    p = qa_gates.SAFETY_PROMPT
    assert "CLEARLY a child or" in p
    assert "If you cannot tell, the answer is FALSE." in p
    assert "avatars" in p
    assert "Ambiguity counts as TRUE" not in p
