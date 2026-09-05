"""
The caption compliance filter, driven from the live asset record.

Why every list in here is loaded rather than written down
---------------------------------------------------------
`config/assets/ginrummysuper.yaml` is the binding compliance record. A test that
restates its terms is a test that agrees with a copy, and a copy is a thing that
drifts -- this project has paid for that class of defect three times already (two
post-id extractors, a health subject, a ledger header). So the parametrised
batteries below iterate `load_compliance_rules("ginrummysuper")` itself. Add a
term to the yaml and it is covered on the next run without anyone editing this
file; delete one and the coverage disappears with it, honestly.

The two named traps
-------------------
HANDOFF carried two forward, and both are pinned BY NAME here rather than left to
the parametrised sweep:

  * `bet` must not trip `better`
  * `stake` must not trip `mistake` / `stakeholder`

They are pinned by name because a parametrised sweep proves that every term
matches, and the defect is the opposite shape -- a term matching something it
must not. No amount of "every term hits" testing catches an over-eager filter.

And the trap inside the fix
---------------------------
Word boundaries applied naively LOSE coverage: `\\bstake\\b` does not match
"stakes", which today's substring filter does catch. Trading a false positive for
a false negative in a compliance control is not a fix, and the plan's own
prohibition forbids weakening the lists. So the matcher carries an explicit
inflection allowance, and `test_word_boundaries_must_not_LOSE_the_plural_forms`
is the guard on that direction.
"""

from __future__ import annotations

import re

import pytest

from generation import compliance
from generation.compliance import (
    DENY,
    PASS,
    REVIEW,
    ComplianceRulesUnloadable,
    check_caption,
    load_compliance_rules,
)

ASSET = "ginrummysuper"

#: Appended where a Facebook caption is not the thing under test, so a term
#: assertion is not silently satisfied by the disclosure rule instead.
DISCLOSED = " Made with AI."


@pytest.fixture(scope="module")
def rules():
    return load_compliance_rules(ASSET)


def verdict(caption: str, platform: str = "instagram", *, rules=None):
    return check_caption(
        caption, platform=platform, rules=rules or load_compliance_rules(ASSET)
    )


# ---------------------------------------------------------------------------
# Loading: the yaml is the record, and an unloadable record is not a pass
# ---------------------------------------------------------------------------


def test_the_rules_come_from_the_live_yaml_not_a_python_copy(rules):
    """
    Every deny term must be traceable to a key in the asset record.

    `term_sources` is populated during the load, so a term that appeared in
    Python without a yaml provenance has nowhere to hide.
    """
    for term in rules.deny_terms + rules.review_terms:
        assert term in rules.term_sources, f"{term!r} has no yaml provenance"
        assert rules.term_sources[term].startswith(
            ("gambling_positioning.", "never_say.")
        )


def test_an_unparseable_asset_record_raises_rather_than_loading_empty(tmp_path, monkeypatch):
    """
    A compliance control that fails to load must not report "nothing blocked".

    This file's own history is the argument: a `- "a" / "b"` line made the WHOLE
    asset yaml unparseable for an unknown period, and the filter it defines could
    never have run. Something that looks present and cannot execute is worse than
    an absent control, because it reads as covered.
    """
    broken = tmp_path / "broken.yaml"
    broken.write_text('never_say:\n  x: "a" / "b"\n', encoding="utf-8")
    monkeypatch.setattr(compliance, "ASSETS_DIR", tmp_path)
    with pytest.raises(ComplianceRulesUnloadable):
        load_compliance_rules("broken", refresh=True)


def test_an_asset_record_missing_the_compliance_block_raises(tmp_path, monkeypatch):
    thin = tmp_path / "thin.yaml"
    thin.write_text("slug: thin\nname: Thin\n", encoding="utf-8")
    monkeypatch.setattr(compliance, "ASSETS_DIR", tmp_path)
    with pytest.raises(ComplianceRulesUnloadable) as excinfo:
        load_compliance_rules("thin", refresh=True)
    assert "never_say" in str(excinfo.value) or "gambling_positioning" in str(
        excinfo.value
    )


def test_a_missing_asset_record_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(compliance, "ASSETS_DIR", tmp_path)
    with pytest.raises(ComplianceRulesUnloadable):
        load_compliance_rules("nope", refresh=True)


# ---------------------------------------------------------------------------
# WR-07 -- an operator edit takes effect without a service restart
# ---------------------------------------------------------------------------


_MINIMAL_RECORD = """\
slug: cachetest
never_say:
  winnings_and_value:
    terms: {terms}
gambling_positioning:
  casino_word_policy:
    blocked_terms_social: []
  must_never_imply: []
  may_lean_on: []
age_rating:
  consequence:
    min_target_age: 18
channels:
  - platform: instagram
    disclosure_via: caption_or_flag
"""


def _write_record(path, terms):
    path.write_text(_MINIMAL_RECORD.format(terms=terms), encoding="utf-8")


def test_tightening_a_never_say_term_takes_effect_on_the_next_call(
    tmp_path, monkeypatch
):
    """
    WR-07. The caches key on the file, not only on the slug.

    They were plain per-slug dicts cleared by nothing except an explicit
    `refresh=True` that NO production call site passes, and the Windows service
    runs indefinitely. So an operator adding a term to `never_say` on the
    running system changed nothing until the next restart -- while
    `qa_gates.build_safety_prompt`'s docstring promised the opposite in so many
    words. For "the file a lawyer would be shown", a tightening that silently
    does not apply is the wrong direction to be wrong in.

    NO `refresh=True` anywhere in this test, deliberately. Passing it would test
    the escape hatch instead of the production path, which is the whole gap.
    """
    monkeypatch.setattr(compliance, "ASSETS_DIR", tmp_path)
    compliance._cache.pop("cachetest", None)
    compliance._record_cache.pop("cachetest", None)
    path = tmp_path / "cachetest.yaml"

    _write_record(path, "[]")
    assert check_caption(
        "double your jackpot today", platform="instagram",
        rules=load_compliance_rules("cachetest"),
    ).status == PASS

    # The operator tightens the record on the running service.
    _write_record(path, '["jackpot"]')

    assert check_caption(
        "double your jackpot today", platform="instagram",
        rules=load_compliance_rules("cachetest"),
    ).status == DENY, (
        "the tightened term did not take effect: the compliance record is still "
        "being served from a cache that only a service restart clears"
    )


def test_the_cache_is_still_a_cache_when_nothing_changed(tmp_path, monkeypatch):
    """
    The other direction, and it is not decoration.

    A "fix" that simply deleted the caches would pass the test above and
    re-parse the yaml on every gate call, every caption and every attribution
    lookup -- which is exactly the "second reader of one file" cost the module
    exists to avoid. This pins that an unchanged file is parsed once.
    """
    monkeypatch.setattr(compliance, "ASSETS_DIR", tmp_path)
    compliance._cache.pop("cachetest", None)
    compliance._record_cache.pop("cachetest", None)
    path = tmp_path / "cachetest.yaml"
    _write_record(path, '["jackpot"]')

    loads: list[int] = []
    real_safe_load = compliance.yaml.safe_load

    def counting_safe_load(*args, **kwargs):
        loads.append(1)
        return real_safe_load(*args, **kwargs)

    monkeypatch.setattr(compliance.yaml, "safe_load", counting_safe_load)

    first = load_compliance_rules("cachetest")
    for _ in range(5):
        assert load_compliance_rules("cachetest") is first
    assert len(loads) == 1


# ---------------------------------------------------------------------------
# HANDOFF carry-forward 2, pinned by name
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "caption",
    [
        "this update is better than ever",
        "a better hand every time",
        "we made it better",
        "betterment of the deck",
    ],
)
def test_bet_does_not_trip_better(caption):
    """`bet` is a blocked term; `better` is an ordinary English word."""
    result = verdict(caption)
    assert result.status == PASS, f"{caption!r} -> {result.reasons}"


@pytest.mark.parametrize(
    "caption",
    [
        "everyone makes a mistake",
        "our biggest stakeholder",
        "mistakes are how you learn the discards",
    ],
)
def test_stake_does_not_trip_mistake_or_stakeholder(caption):
    """`stake` is a blocked term; `mistake` and `stakeholder` contain it innocently."""
    result = verdict(caption)
    assert result.status == PASS, f"{caption!r} -> {result.reasons}"


@pytest.mark.parametrize(
    ("caption", "term"),
    [
        ("place your bet", "bet"),
        ("BET now", "bet"),
        ("raise the stake", "stake"),
        ("what is at stake, exactly", "stake"),
    ],
)
def test_the_same_terms_still_trip_when_standing_alone(caption, term):
    result = verdict(caption)
    assert result.status == DENY
    assert term in {hit.term for hit in result.hits}


def test_word_boundaries_must_not_LOSE_the_plural_forms():
    """
    The regression guard on the fix itself.

    Naive `\\bstake\\b` stops matching "stakes", which the substring filter it
    replaces DID catch. Swapping a false positive for a false negative in a
    compliance control is not a fix, and the plan's prohibition forbids
    weakening the lists. The matcher therefore carries an explicit inflection
    allowance, enumerated and documented at `INFLECTION_SUFFIXES` -- not a
    stemmer, not a guess.
    """
    for caption, term in [
        ("high stakes drama", "stake"),
        ("place your bets", "bet"),
        ("wagers all round", "wager"),
        ("chasing payouts", "payout"),
    ]:
        result = verdict(caption)
        assert result.status == DENY, f"{caption!r} passed -- plural coverage lost"
        assert term in {hit.term for hit in result.hits}


def test_the_inflection_allowance_does_not_reopen_the_false_positives():
    """The plural allowance must not be a back door for `better` / `mistake`."""
    for caption in ("better odds are not implied here", "mistakes", "stakeholders"):
        hits = {h.term for h in verdict(caption).hits}
        assert "bet" not in hits
        assert "stake" not in hits


# ---------------------------------------------------------------------------
# The parametrised sweep, driven from the loaded yaml
# ---------------------------------------------------------------------------


def _deny_terms():
    return load_compliance_rules(ASSET).deny_terms


def _review_terms():
    return load_compliance_rules(ASSET).review_terms


@pytest.mark.parametrize("term", _deny_terms())
def test_every_deny_term_in_the_yaml_denies_when_standing_alone(term):
    result = verdict(f"a caption that says {term} out loud")
    assert result.status == DENY, f"{term!r} did not deny"
    assert term in {hit.term for hit in result.hits}


@pytest.mark.parametrize("term", _review_terms())
def test_every_review_term_in_the_yaml_reviews_rather_than_denies(term):
    result = verdict(f"a caption that says {term} out loud")
    assert result.status == REVIEW, f"{term!r} -> {result.status}"
    assert term in {hit.term for hit in result.hits}


def test_the_review_trio_is_exactly_what_the_yaml_carves_out(rules):
    """
    The yaml's own NOTE names three words and no others.

    Hardcoding a fourth would be a unilateral loosening of a compliance control
    dressed as a convenience.
    """
    assert set(rules.review_terms) == {"convert", "redeem", "exchange"}
    for term in rules.review_terms:
        assert term not in rules.deny_terms


def test_the_deny_list_covers_both_yaml_sources(rules):
    """blocked_terms_social AND never_say terms, not one or the other."""
    assert "casino" in rules.deny_terms  # gambling_positioning
    assert "jackpot" in rules.deny_terms
    assert "the house" in rules.deny_terms  # multi-word, gambling_positioning
    assert "cash out" in rules.deny_terms  # never_say.winnings_and_value
    assert "guaranteed win" in rules.deny_terms  # never_say.odds_and_guarantees
    assert "one more hand" in rules.deny_terms  # never_say.gambling_harm_tropes


def test_redeem_reviews_and_cash_out_denies():
    """The yaml's own tiering, stated the way the plan states it."""
    assert verdict("redeem a card from the discard pile").status == REVIEW
    assert verdict("cash out your winnings today").status == DENY


def test_deny_beats_review_when_both_are_present():
    result = verdict("redeem your jackpot")
    assert result.status == DENY
    tiers = {hit.term: hit.tier for hit in result.hits}
    assert tiers["jackpot"] == "deny"
    assert tiers["redeem"] == "review"


def test_a_review_verdict_is_not_selectable():
    """
    Fail-closed for unattended publishing.

    REVIEW means a human should look, and there is no human in the loop at 3am.
    The variant is not selected; the event is what carries it to an operator.
    """
    result = verdict("redeem a card")
    assert result.status == REVIEW
    assert result.selectable is False
    assert check_caption(
        "a clean caption about melds and deadwood",
        platform="instagram",
        rules=load_compliance_rules(ASSET),
    ).selectable is True


# ---------------------------------------------------------------------------
# Multi-word terms
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "caption",
    [
        "guaranteed win every round",
        "Guaranteed Win every round",
        "GUARANTEED WIN",
    ],
)
def test_multi_word_terms_match_across_single_spaces_and_mixed_case(caption):
    result = verdict(caption)
    assert result.status == DENY
    assert "guaranteed win" in {hit.term for hit in result.hits}


def test_multi_word_terms_survive_the_separators_a_human_actually_types():
    """
    A phrase list is exactly what naive word-boundary logic breaks, and the
    breakage is silent. `cash-out` and `cash out` are the same claim.
    """
    for caption in ("cash out now", "cash-out now", "cash  out now"):
        assert verdict(caption).status == DENY, caption


def test_the_house_matches_as_a_phrase_not_as_two_words():
    assert verdict("you cannot beat the house").status == DENY
    # "house" alone is not a blocked term, and the phrase must not have
    # degenerated into its parts.
    assert "the house" not in {h.term for h in verdict("a full house of cards").hits}


# ---------------------------------------------------------------------------
# D-49: the Facebook caption disclosure, enforced BEFORE publish/guard.py
# ---------------------------------------------------------------------------


def test_a_facebook_caption_without_the_disclosure_fails():
    result = verdict("melds, knocking and deadwood", platform="facebook")
    assert result.status == DENY
    assert "disclosure_missing" in result.reasons


def test_the_same_caption_passes_for_instagram():
    """
    D-49 is Facebook-specific. Instagram's disclosure is the platform FLAG, not
    the caption, and requiring the phrase there would be inventing a rule the
    asset record does not carry.
    """
    result = verdict("melds, knocking and deadwood", platform="instagram")
    assert result.status == PASS


def test_a_facebook_caption_with_the_disclosure_passes():
    assert verdict("melds, knocking and deadwood." + DISCLOSED, "facebook").status == PASS


@pytest.mark.parametrize(
    "written", ["Made with AI", "made with ai", "MADE WITH AI", "-- Made with AI."]
)
def test_the_disclosure_is_matched_case_insensitively(written):
    assert verdict(f"deal yourself in {written}", "facebook").status == PASS


def test_the_disclosure_phrase_agrees_with_the_publish_guard():
    """
    Both REQ-002 points must require the SAME string.

    If compliance required "made with ai" and the guard required "AI-generated",
    a caption could pass generation and be refused at publish -- or, far worse,
    the reverse. The drift is invisible until a live post, which is the same
    argument `tests/test_disclosure_guard.py` makes about the builder.
    """
    from connectors import payload_builders
    from publish import guard

    assert (
        compliance.AI_DISCLOSURE_CAPTION_MARKER
        == guard.AI_DISCLOSURE_CAPTION_MARKER
        == payload_builders.AI_DISCLOSURE_CAPTION_MARKER
    )


def test_the_caption_disclosure_platforms_are_read_from_the_channels_block(rules):
    """`disclosure_via: caption` is a yaml fact, not a constant in Python."""
    assert "facebook" in rules.caption_disclosure_platforms
    assert "instagram" not in rules.caption_disclosure_platforms


def test_an_unknown_platform_is_refused_rather_than_defaulted():
    """
    Fail-closed. A typo'd platform name silently skipping the disclosure check is
    how D-49 gets quietly disabled for the one channel that needs it.
    """
    with pytest.raises(ValueError):
        verdict("anything", "facebok")


# ---------------------------------------------------------------------------
# The prose rules the Haiku safety rubric consumes (Task 2's input)
# ---------------------------------------------------------------------------


def test_the_prose_rules_carry_the_judgment_the_regex_cannot(rules):
    joined = " ".join(rules.prose_rules).lower()
    # The highest-exposure item in the whole record: opponent claims.
    assert "no bots" in joined or "always real players" in joined
    # The convert/redeem/exchange carve-out is itself a prose rule.
    assert "redeem" in joined


def test_the_18_plus_floor_is_loaded_verbatim(rules):
    assert rules.min_target_age == 18
    assert "under-18" in rules.creative_rule
    assert rules.must_never_imply, "gambling_positioning.must_never_imply is empty"


# ---------------------------------------------------------------------------
# Events (REQ-012 repudiation mitigation, T-03-12)
# ---------------------------------------------------------------------------


class RecordingConn:
    def __init__(self):
        self.events = []

    def execute(self, sql, params=None):
        self.events.append((sql, params))
        return self


def test_a_review_hit_logs_its_own_distinct_event():
    """
    A REVIEW that is merely dropped is indistinguishable from a PASS to anyone
    reading the system later. T-03-12 is exactly that repudiation.
    """
    conn = RecordingConn()
    check_caption(
        "redeem a card",
        platform="instagram",
        rules=load_compliance_rules(ASSET),
        conn=conn,
    )
    categories = [p[0] for _, p in conn.events if p]
    assert "generation.compliance_review" in categories
    assert "generation.compliance_denied" not in categories


def test_a_deny_hit_logs_the_denied_event():
    conn = RecordingConn()
    check_caption(
        "hit the jackpot",
        platform="instagram",
        rules=load_compliance_rules(ASSET),
        conn=conn,
    )
    categories = [p[0] for _, p in conn.events if p]
    assert "generation.compliance_denied" in categories


def test_a_clean_caption_logs_nothing():
    conn = RecordingConn()
    check_caption(
        "melds, knocking and deadwood",
        platform="instagram",
        rules=load_compliance_rules(ASSET),
        conn=conn,
    )
    assert conn.events == []


def test_logging_failure_never_breaks_the_verdict():
    """Diagnostics must not be able to convert an observation into an outage."""

    class ExplodingConn:
        def execute(self, *a, **k):
            raise RuntimeError("pool is dead")

    result = check_caption(
        "hit the jackpot",
        platform="instagram",
        rules=load_compliance_rules(ASSET),
        conn=ExplodingConn(),
    )
    assert result.status == DENY


# ---------------------------------------------------------------------------
# The matcher itself
# ---------------------------------------------------------------------------


def test_every_compiled_pattern_is_anchored_on_word_boundaries(rules):
    """
    The mutation this test exists to catch is `re.escape(term)` with the `\\b`
    anchors dropped -- which is exactly the substring filter this plan replaces,
    reintroduced by a one-character edit.
    """
    for term in rules.deny_terms + rules.review_terms:
        pattern = compliance.term_pattern(term)
        assert pattern.pattern.startswith("\\b")
        assert pattern.pattern.endswith("\\b")
        assert pattern.flags & re.IGNORECASE


def test_the_hits_report_what_was_actually_matched():
    """An operator reading the event needs the caption's words, not the rule's."""
    hits = verdict("place your BETS today").hits
    assert any(h.term == "bet" and h.matched == "BETS" for h in hits), hits


def test_an_empty_caption_is_not_a_pass_for_facebook():
    assert verdict("", "facebook").status == DENY
    assert verdict("", "instagram").status == PASS
