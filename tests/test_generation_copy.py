"""
The copywriter: bounded, schema-gated, compliance-gated, disclosure-injected.

What this file is actually defending
-------------------------------------
Four independent things, and they fail in different directions:

  1. The model's answer is a SHAPE, not a string. A response that does not
     validate is dead-lettered (REQ-030), not crashed on and not half-used.
  2. The model's words are not trusted. `check_caption` runs over the exact
     string that would be published, and a non-PASS verdict dead-ends the copy.
  3. Facebook's disclosure does not depend on the model remembering it (D-49).
  4. The prompt hands the model the record's APPROVED framings and its
     prohibitions -- and names the blocked terms only inside a delimited
     prohibition block, because a prompt that lists "casino" without saying
     "never" is a prompt that taught the model to write it.

Every model call here is a stub. The seam is `model_call`, and the whole point
of the design is that the pipeline around the call is testable without one.
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
from pydantic import BaseModel

from generation import compliance, copy as copy_mod
from generation.copy import (
    DISCLOSURE_SENTENCE,
    PROHIBITION_CLOSE,
    PROHIBITION_OPEN,
    CopyGenerationFailed,
    CopyRefused,
    CopySet,
    OccasionBriefRefused,
    assemble_caption,
    build_copy_prompt,
    generate_copy,
    refuse_blocked_brief,
)

ASSET = "ginrummysuper"

BRIEF = (
    "Grandparents Day is on Sunday. One warm post about playing a hand with "
    "someone you love."
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def rules():
    return compliance.load_compliance_rules(ASSET, refresh=True)


@pytest.fixture()
def asset_row(clean_b5_tables, db_conn):
    """An `assets` row whose slug matches the real yaml record."""
    return db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES (%s, 'Gin Rummy Super', 'mobile gaming', 'active') RETURNING id",
        (ASSET,),
    ).fetchone()[0]


def stub(**overrides):
    """A `model_call` returning one fixed CopySet. Records the prompt it saw."""
    payload = {
        "hook": "Deal yourself in",
        "caption": "Deal, meld, knock. Gin Rummy Super is free to play.",
        "cta": "Play free today",
        "hashtags": ["ginrummy", "cardgames"],
    }
    payload.update(overrides)

    def _call(prompt, schema, **_kwargs):
        _call.prompt = prompt
        _call.schema = schema
        return schema.model_validate(payload)

    _call.prompt = None
    _call.schema = None
    return _call


def raw_stub(payload):
    """A `model_call` returning an UNVALIDATED dict -- the REQ-030 path."""

    def _call(prompt, schema, **_kwargs):
        return payload

    return _call


# ---------------------------------------------------------------------------
# 1. The happy path and the schema
# ---------------------------------------------------------------------------


def test_generate_copy_returns_a_validated_copyset(asset_row, db_conn):
    result = generate_copy(
        db_conn,
        asset_slug=ASSET,
        platform="instagram",
        occasion_brief=BRIEF,
        model_call=stub(),
    )
    assert isinstance(result, CopySet)
    assert result.hook == "Deal yourself in"
    assert result.cta == "Play free today"
    assert result.hashtags == ["ginrummy", "cardgames"]


def test_the_returned_caption_is_the_string_that_gets_published(asset_row, db_conn):
    """
    Not the model's body -- the ASSEMBLED string, hashtags folded in.

    If the returned caption were only the body, every publisher would have to
    re-append the hashtags and the disclosure, which puts a second copy of the
    published string in the system. `assemble_caption` runs once.
    """
    result = generate_copy(
        db_conn,
        asset_slug=ASSET,
        platform="instagram",
        occasion_brief=BRIEF,
        model_call=stub(),
    )
    assert "#ginrummy" in result.caption
    assert "#cardgames" in result.caption
    assert result.caption.startswith("Deal, meld, knock.")


@pytest.mark.parametrize(
    "bad",
    [
        {"hook": "Deal yourself in"},  # missing caption/cta entirely
        {"hook": "x", "caption": "y", "cta": "z"},  # every field under its floor
        {
            "hook": "Deal yourself in",
            "caption": "Deal, meld, knock. Free to play.",
            "cta": "Play free today",
            "hashtags": "not-a-list",
        },
    ],
)
def test_a_response_failing_the_schema_is_dead_lettered_not_crashed(
    asset_row, db_conn, bad
):
    """
    REQ-030: bad structured output is an ORDINARY outcome, not an exception
    escaping into the scheduler. It lands in `dead_letter` with the validation
    errors attached, and the raise is this module's own typed one.
    """
    before = db_conn.execute("SELECT count(*) FROM dead_letter").fetchone()[0]

    with pytest.raises(CopyGenerationFailed) as excinfo:
        generate_copy(
            db_conn,
            asset_slug=ASSET,
            platform="instagram",
            occasion_brief=BRIEF,
            model_call=raw_stub(bad),
        )

    assert excinfo.value.reason == "schema_validation_failed"
    after = db_conn.execute("SELECT count(*) FROM dead_letter").fetchone()[0]
    assert after == before + 1

    payload = db_conn.execute(
        "SELECT error_payload FROM dead_letter WHERE id = %s",
        (excinfo.value.dead_letter_id,),
    ).fetchone()[0]
    if isinstance(payload, str):
        payload = json.loads(payload)
    assert payload["requirement"] == "REQ-030"
    assert payload["schema"] == "CopySet"
    assert payload["details"], "the validation errors must survive to the row"


def test_a_model_call_that_raises_is_also_dead_lettered(asset_row, db_conn):
    """
    The production seam RAISES `StructuredCallFailed` for a dead transport, an
    empty structured_output, or the SDK giving up after retries. All three are
    the same class of outcome as a schema miss and take the same route.
    """

    def exploding(prompt, schema, **_kwargs):
        raise RuntimeError("the stream ended with no ResultMessage")

    with pytest.raises(CopyGenerationFailed) as excinfo:
        generate_copy(
            db_conn,
            asset_slug=ASSET,
            platform="instagram",
            occasion_brief=BRIEF,
            model_call=exploding,
        )
    assert excinfo.value.reason == "structured_call_failed"
    assert excinfo.value.dead_letter_id is not None


# ---------------------------------------------------------------------------
# 2. Compliance dead-ends the copy
# ---------------------------------------------------------------------------


def test_a_jackpot_caption_is_denied_and_never_returned(asset_row, db_conn):
    """
    The plan's named case. `jackpot` is in `blocked_terms_social`, so the
    verdict is DENY and the bad copy is not returned as usable ANYWHERE -- not
    as a return value, not on the exception as a usable object. What survives is
    the verdict and a dead_letter row holding the refused text for an operator.
    """
    with pytest.raises(CopyRefused) as excinfo:
        generate_copy(
            db_conn,
            asset_slug=ASSET,
            platform="instagram",
            occasion_brief=BRIEF,
            model_call=stub(caption="Hit the jackpot with tonight's tournament."),
        )

    verdict = excinfo.value.verdict
    assert verdict.status == compliance.DENY
    assert verdict.selectable is False
    assert "blocked_term:jackpot" in verdict.reasons

    payload = db_conn.execute(
        "SELECT error_payload FROM dead_letter WHERE id = %s",
        (excinfo.value.dead_letter_id,),
    ).fetchone()[0]
    if isinstance(payload, str):
        payload = json.loads(payload)
    assert "jackpot" in payload["caption"]


def test_a_review_verdict_also_dead_ends(asset_row, db_conn):
    """
    REVIEW is fail-closed for unattended publishing. There is no human in the
    loop at 3am, so "needs a human" and "cannot publish" are the same outcome --
    but the verdict carried on the exception still says which it was.
    """
    with pytest.raises(CopyRefused) as excinfo:
        generate_copy(
            db_conn,
            asset_slug=ASSET,
            platform="instagram",
            occasion_brief=BRIEF,
            model_call=stub(caption="Exchange a card and keep the run going."),
        )
    assert excinfo.value.verdict.status == compliance.REVIEW


def test_the_highest_exposure_claim_is_refused(asset_row, db_conn):
    """
    The record calls `fair_play_and_opponents` its HIGHEST EXPOSURE ITEM: bot
    segments vary by streak and purchase history, so "no bots" is a factual
    claim the live config contradicts.

    This test is deliberately asymmetric and says so. The term filter catches
    the wording that shares a token with the blocked lists; a paraphrase of the
    same claim in words no list contains ("every table is real people") is NOT
    caught here and is not claimed to be -- that is the safety gate's prose
    rubric and, ultimately, the reason the rule is quoted into the prompt at all.
    """
    with pytest.raises(CopyRefused):
        generate_copy(
            db_conn,
            asset_slug=ASSET,
            platform="instagram",
            occasion_brief=BRIEF,
            model_call=stub(
                caption="No wager, no bet, just real players at every table."
            ),
        )


# ---------------------------------------------------------------------------
# 3. D-49: the disclosure is structural
# ---------------------------------------------------------------------------


def test_facebook_gets_the_disclosure_even_when_the_model_omits_it(
    asset_row, db_conn
):
    result = generate_copy(
        db_conn,
        asset_slug=ASSET,
        platform="facebook",
        occasion_brief=BRIEF,
        model_call=stub(caption="Deal, meld, knock. Free to play, always."),
    )
    assert compliance.AI_DISCLOSURE_CAPTION_MARKER in result.caption.casefold()
    assert DISCLOSURE_SENTENCE in result.caption


def test_instagram_does_not_get_the_injection(asset_row, db_conn):
    """
    Per-channel, read from the record's `disclosure_via`, not hardcoded. Only
    Facebook carries `disclosure_via: caption` today; injecting everywhere would
    make the control look present on channels whose policy nobody checked.
    """
    result = generate_copy(
        db_conn,
        asset_slug=ASSET,
        platform="instagram",
        occasion_brief=BRIEF,
        model_call=stub(caption="Deal, meld, knock. Free to play, always."),
    )
    assert DISCLOSURE_SENTENCE not in result.caption


def test_the_injection_is_idempotent(rules):
    """A model that wrote the phrase itself does not get a second copy."""
    written = CopySet(
        hook="Deal yourself in",
        caption="Deal, meld, knock. Made with AI, played by people.",
        cta="Play free today",
        hashtags=[],
    )
    caption = assemble_caption(written, platform="facebook", rules=rules)
    assert caption.casefold().count("made with ai") == 1
    assert DISCLOSURE_SENTENCE not in caption


def test_the_disclosure_sentence_satisfies_the_marker_all_three_checks_use():
    """
    The sentence and the marker are separate constants; this is what stops them
    from drifting apart. All three independent copies of the phrase are compared
    -- `publish/guard.py` (the refusal at the boundary),
    `connectors/payload_builders.py` (the builder's refusal) and
    `generation/compliance.py` (this side) -- because a reworded sentence that
    stops disclosing must be a test failure here, not a refusal at publish time.
    """
    from connectors.payload_builders import (
        AI_DISCLOSURE_CAPTION_MARKER as BUILDER_MARKER,
    )
    from publish.guard import AI_DISCLOSURE_CAPTION_MARKER as GUARD_MARKER

    assert compliance.AI_DISCLOSURE_CAPTION_MARKER == GUARD_MARKER == BUILDER_MARKER
    assert GUARD_MARKER in DISCLOSURE_SENTENCE.casefold()


def test_an_unknown_platform_is_refused_before_any_spend(asset_row, db_conn):
    calls = []

    def watcher(prompt, schema, **_kwargs):
        calls.append(prompt)
        return schema.model_validate(
            {"hook": "a b c", "caption": "0123456789ab", "cta": "go", "hashtags": []}
        )

    with pytest.raises(ValueError, match="unknown platform"):
        generate_copy(
            db_conn,
            asset_slug=ASSET,
            platform="threads",
            occasion_brief=BRIEF,
            model_call=watcher,
        )
    assert calls == []
    assert db_conn.execute("SELECT count(*) FROM cost_ledger").fetchone()[0] == 0


# ---------------------------------------------------------------------------
# 4. The prompt quotes the record
# ---------------------------------------------------------------------------


def test_the_prompt_carries_every_approved_framing(rules):
    prompt = build_copy_prompt(
        rules, platform="facebook", occasion_brief=BRIEF, voice=None
    )
    assert rules.may_lean_on, "the record must supply approved framings"
    for claim in rules.may_lean_on:
        assert claim in prompt, f"may_lean_on entry missing from the prompt: {claim}"


def test_the_prompt_carries_every_must_never_imply_rule(rules):
    prompt = build_copy_prompt(
        rules, platform="facebook", occasion_brief=BRIEF, voice=None
    )
    for item in rules.must_never_imply:
        assert item in prompt


@pytest.mark.parametrize(
    "needle",
    [
        "HIGHEST EXPOSURE",  # fair_play_and_opponents
        "cognitive",  # health_and_cognition (the Lumosity trap)
        "skill-vs-chance",  # skill_vs_chance
    ],
)
def test_the_prompt_carries_the_prose_rules_a_term_list_cannot_express(
    rules, needle
):
    """
    Parametric spot-check over the prose half of `never_say`. The term filter
    cannot express "do not litigate skill-vs-chance"; only the prompt can, which
    is why the prose rules have to reach it.
    """
    prompt = build_copy_prompt(
        rules, platform="facebook", occasion_brief=BRIEF, voice=None
    )
    assert needle in prompt


def test_no_blocked_term_appears_in_the_PERMISSIVE_half_of_the_prompt(rules):
    """
    The positional control, drawn where it is actually meaningful.

    "No blocked term appears anywhere in the prompt" is NOT the property to
    want, and the first version of this test asserted it and failed correctly.
    The record's own rules name the words they forbid -- "never imply ...
    wagering, betting, staking, or 'the house'", "off-limits: real-money
    gambling, sportsbooks, casinos" -- and the only way to quote those rules
    without the words is to paraphrase them, which would put a second, softer
    copy of the compliance record in the prompt. That is the exact defect
    `build_safety_prompt` was written to avoid.

    The property that IS worth defending: no blocked term appears in the half of
    the prompt that tells the model what it MAY write. A forbidden word in the
    approved-framings list, the brand voice, or the per-post brief is an
    instruction; the same word inside the prohibition block is a constraint.
    """
    prompt = build_copy_prompt(
        rules, platform="facebook", occasion_brief=BRIEF, voice=None
    )
    open_at = prompt.index(PROHIBITION_OPEN)
    close_at = prompt.index(PROHIBITION_CLOSE)
    permissive = prompt[:open_at] + prompt[close_at + len(PROHIBITION_CLOSE) :]

    # THE OPERATOR'S PLAYBOOK IS A THIRD THING, neither half, and it is cut out
    # by POSITION rather than by anyone remembering to.
    #
    # Those documents carry their own banned-vocabulary sections -- "no chips,
    # casinos, cash pots, betting odds, slot reels" -- so they contain
    # forbidden words BY DESIGN, in a prohibitive context this positional test
    # cannot read. Leaving them in would make the test fail on the operator's
    # own prohibitions, and the only way to pass would be to stop sending the
    # playbook or to paraphrase it, which are both worse than the thing being
    # guarded against.
    #
    # What the property still defends, unchanged: no blocked term appears in
    # the permissive half of the prompt THIS REPOSITORY GENERATES -- the
    # approved framings, the brand voice, the per-post brief.
    from generation.guides import CRAFT_CLOSE, CRAFT_OPEN, PLAYBOOK_CLOSE, PLAYBOOK_OPEN

    # The craft notes (2026-10-06) are the same kind of document: delimited,
    # carrying their own "never write this" lists ("Tag a friend who...", the
    # brand's banned vocabulary), so they are excluded on the same terms.
    for region_open, region_close in ((PLAYBOOK_OPEN, PLAYBOOK_CLOSE), (CRAFT_OPEN, CRAFT_CLOSE)):
        if region_open in permissive:
            p_open = permissive.index(region_open)
            p_close = permissive.index(region_close) + len(region_close)
            permissive = permissive[:p_open] + permissive[p_close:]

    offenders = [
        (term, compliance.term_pattern(term).search(permissive).group(0))
        for term in (*rules.deny_terms, *rules.review_terms)
        if compliance.term_pattern(term).search(permissive)
    ]
    assert not offenders, (
        f"blocked terms named in the PERMISSIVE half of the prompt: "
        f"{offenders}. A forbidden word where nothing says 'never' is "
        f"instruction, not constraint."
    )


def test_the_prohibition_block_is_not_empty(rules):
    """
    Non-vacuity guard for the test above. If the markers ever ended up adjacent
    -- a refactor that moves the rules out from between them -- the permissive
    region would become the whole prompt and the positional test would start
    failing loudly rather than passing vacuously. This asserts the other
    direction: the block genuinely contains the prohibitions.
    """
    prompt = build_copy_prompt(
        rules, platform="facebook", occasion_brief=BRIEF, voice=None
    )
    open_at = prompt.index(PROHIBITION_OPEN)
    close_at = prompt.index(PROHIBITION_CLOSE)
    block = prompt[open_at:close_at]
    for term in rules.deny_terms:
        assert compliance.term_pattern(term).search(block), (
            f"{term!r} is in the record's deny list but never reaches the "
            f"prompt's prohibition block"
        )


# ---------------------------------------------------------------------------
# 4b. The brief is input, and input gets a gate
# ---------------------------------------------------------------------------


def test_a_brief_naming_a_blocked_term_is_refused(rules):
    """
    The brief is the only part of this prompt that is neither the record nor the
    module. It lands in the permissive half as an instruction, so a brief saying
    "push the jackpot event" would outrank the term list telling the model to
    avoid the word. Refused at construction, like a text-render instruction.
    """
    with pytest.raises(OccasionBriefRefused) as excinfo:
        refuse_blocked_brief("Push the jackpot event hard this week.", rules)
    assert excinfo.value.term == "jackpot"
    assert excinfo.value.matched == "jackpot"


def test_the_brief_gate_uses_the_same_patterns_as_the_caption_filter(rules):
    """
    Not a second, looser reading of the same lists. Inflections and the phrase
    separator both carry, because both come from `compliance.term_pattern`.
    """
    with pytest.raises(OccasionBriefRefused):
        refuse_blocked_brief("Lean into the payouts angle.", rules)
    with pytest.raises(OccasionBriefRefused):
        refuse_blocked_brief("Something about cash-out week.", rules)
    # And the boundary holds in the other direction: the filter's whole reason
    # for using word boundaries is that "better" is not "bet".
    refuse_blocked_brief("A better hand than yesterday. No mistake there.", rules)


def test_a_refused_brief_costs_nothing(asset_row, db_conn):
    calls = []

    def watcher(prompt, schema, **_kwargs):
        calls.append(prompt)
        raise AssertionError("the model must never be reached")

    with pytest.raises(OccasionBriefRefused):
        generate_copy(
            db_conn,
            asset_slug=ASSET,
            platform="facebook",
            occasion_brief="Big jackpot energy for the weekend.",
            model_call=watcher,
        )
    assert calls == []
    assert db_conn.execute("SELECT count(*) FROM cost_ledger").fetchone()[0] == 0


def test_the_variable_half_of_the_prompt_comes_last(rules):
    """
    Static-content-first is a caching requirement, not a style: the cache is a
    prefix match, so a brief that lands in the middle makes every call pay full
    price for a prefix that was identical.
    """
    prompt = build_copy_prompt(
        rules, platform="facebook", occasion_brief=BRIEF, voice=None
    )
    assert prompt.index(BRIEF) > prompt.index(PROHIBITION_CLOSE)
    assert prompt.rstrip().endswith(BRIEF.strip())


def test_two_posts_for_one_asset_share_a_byte_identical_prefix(rules):
    a = build_copy_prompt(rules, platform="facebook", occasion_brief="Brief one.")
    b = build_copy_prompt(rules, platform="facebook", occasion_brief="Brief two.")
    prefix_a = a[: a.index("Brief one.")]
    prefix_b = b[: b.index("Brief two.")]
    assert prefix_a == prefix_b


def test_the_prompt_states_the_disclosure_requirement_only_where_it_applies(rules):
    fb = build_copy_prompt(rules, platform="facebook", occasion_brief=BRIEF)
    ig = build_copy_prompt(rules, platform="instagram", occasion_brief=BRIEF)
    assert compliance.AI_DISCLOSURE_CAPTION_MARKER in fb
    assert compliance.AI_DISCLOSURE_CAPTION_MARKER not in ig


# ---------------------------------------------------------------------------
# 5. REQ-009: the ledger
# ---------------------------------------------------------------------------


def test_a_cost_ledger_row_is_written_per_call(asset_row, db_conn):
    generate_copy(
        db_conn,
        asset_slug=ASSET,
        platform="instagram",
        occasion_brief=BRIEF,
        model_call=stub(),
    )
    rows = db_conn.execute(
        "SELECT agent_role, provider, category, amount_usd FROM cost_ledger "
        "WHERE asset_id = %s",
        (asset_row,),
    ).fetchall()
    assert len(rows) == 1
    role, provider, category, amount = rows[0]
    assert (role, provider, category) == ("copywriter", "anthropic", "llm")
    # The RESERVATION ceiling, standing untouched: `stub()` accepts `on_cost`
    # via `**kwargs` but never invokes it, and a reservation nothing measured
    # stays at its ceiling rather than being replaced by a guess.
    assert amount == copy_mod.COPY_LLM_COST_USD
    assert amount == Decimal("0.1500")


def test_a_reported_cost_reconciles_the_ledger_row_in_place(asset_row, db_conn):
    """
    Reserve-then-reconcile, the half the fixed figure never had.

    The row is written BEFORE the call at the ceiling (the ordering test below
    holds that); when the SDK reports what the call really cost, the SAME row
    is updated to the measurement -- so the ledger REQ-009 sums is measured
    where a measurement exists and errs high where none does. The old fixed
    $0.02 predates the roster's move to Opus and sat below the >$0.05 SDK
    overhead the model probe measured, i.e. below the floor of the possible.
    """

    def reporting(prompt, schema, **kwargs):
        kwargs["on_cost"](0.0842)
        return schema.model_validate(
            {
                "hook": "Deal yourself in",
                "caption": "Deal, meld, knock. Free to play.",
                "cta": "Play free today",
                "hashtags": [],
            }
        )

    generate_copy(
        db_conn,
        asset_slug=ASSET,
        platform="instagram",
        occasion_brief=BRIEF,
        model_call=reporting,
    )
    amount = db_conn.execute(
        "SELECT amount_usd FROM cost_ledger WHERE asset_id = %s", (asset_row,)
    ).fetchone()[0]
    assert amount == Decimal("0.0842")


def test_a_seam_that_cannot_take_the_callback_leaves_the_ceiling_standing(
    asset_row, db_conn
):
    """
    The `model_call` seam predates cost reconciliation; a narrower injected
    callable is not a defect and must not become a TypeError inside the
    copywriter. It simply reports nothing, and the reservation stands.
    """

    def narrow(prompt, schema, *, max_budget_usd=None):
        return schema.model_validate(
            {
                "hook": "Deal yourself in",
                "caption": "Deal, meld, knock. Free to play.",
                "cta": "Play free today",
                "hashtags": [],
            }
        )

    generate_copy(
        db_conn,
        asset_slug=ASSET,
        platform="instagram",
        occasion_brief=BRIEF,
        model_call=narrow,
    )
    amount = db_conn.execute(
        "SELECT amount_usd FROM cost_ledger WHERE asset_id = %s", (asset_row,)
    ).fetchone()[0]
    assert amount == copy_mod.COPY_LLM_COST_USD


def test_the_ledger_row_exists_BEFORE_the_model_call_is_entered(asset_row, db_conn):
    """
    Ordering, not presence. A row written after the call is present on every
    happy path and absent on exactly the path where the tokens were spent
    anyway -- which is the whole failure mode REQ-009's breaker exists for. The
    only way to test ordering is to look from INSIDE the call.
    """
    seen: list[int] = []

    def observing(prompt, schema, **_kwargs):
        seen.append(
            db_conn.execute(
                "SELECT count(*) FROM cost_ledger WHERE asset_id = %s",
                (asset_row,),
            ).fetchone()[0]
        )
        return schema.model_validate(
            {
                "hook": "Deal yourself in",
                "caption": "Deal, meld, knock. Free to play.",
                "cta": "Play free today",
                "hashtags": [],
            }
        )

    generate_copy(
        db_conn,
        asset_slug=ASSET,
        platform="instagram",
        occasion_brief=BRIEF,
        model_call=observing,
    )
    assert seen == [1], (
        "the ledger row must already exist when the model call is entered; "
        f"observed {seen}"
    )


def test_a_dead_lettered_call_keeps_its_ledger_row(asset_row, db_conn):
    """The tokens were spent whether or not the answer was usable."""
    with pytest.raises(CopyGenerationFailed):
        generate_copy(
            db_conn,
            asset_slug=ASSET,
            platform="instagram",
            occasion_brief=BRIEF,
            model_call=raw_stub({"hook": "only this"}),
        )
    assert (
        db_conn.execute(
            "SELECT count(*) FROM cost_ledger WHERE asset_id = %s", (asset_row,)
        ).fetchone()[0]
        == 1
    )


# ---------------------------------------------------------------------------
# 6. The model assignment is the locked one
# ---------------------------------------------------------------------------


def test_the_copywriter_model_comes_from_the_roster():
    """
    This used to assert `COPY_MODEL == "claude-sonnet-5"`, because CLAUDE.md's
    table locked Sonnet to the Copywriter and the cheap edit under deadline
    pressure is to swap a model literal whose cost consequence is invisible
    until the bill arrives. That reasoning still holds; the literal was the
    wrong thing to hang it on.

    The operator reassigned every agent tier on 2026-09-11, and this module's
    hardcoded string would have kept every caption in the system on Sonnet while
    `agents/roster.py` reported the new tier to everything that reads it. The
    module now derives `COPY_MODEL` from the roster, which is the single place
    an operator changes a tier, so this asserts the LINK rather than the value.

    The original protection is not lost -- `tests/test_agent_roster.py` restates
    CLAUDE.md's table and fails if the roster wanders off it. What changed is
    which file has to be edited to move the copywriter, and now it is one.
    """
    from agents.roster import spec_for

    assert copy_mod.COPY_MODEL == spec_for(copy_mod.AGENT_ROLE).model
    # And it is not accidentally empty or None -- a derivation that silently
    # yields a falsey model would send an unpinned default to the SDK.
    assert copy_mod.COPY_MODEL


def test_the_call_is_bounded_not_an_agent_loop():
    """
    Structurally: the default seam routes through `run_structured_call`, which
    is one prompt, one schema, one answer. It has no tool surface and no turn
    loop, so "bounded" is a property of the function it calls rather than a
    promise in a docstring.
    """
    import inspect

    source = inspect.getsource(copy_mod._default_model_call)
    assert "run_structured_call" in source
    assert "run_agent_stage" not in source

    from orchestrator.agent_stage import run_structured_call

    params = inspect.signature(run_structured_call).parameters
    assert "max_budget_usd" in params
    assert not any(p in params for p in ("tools", "allowed_tools", "max_turns"))


def test_the_schema_is_a_pydantic_model_with_bounded_fields():
    assert issubclass(CopySet, BaseModel)
    for name in ("hook", "caption", "cta"):
        constraints = CopySet.model_fields[name].metadata
        assert constraints, f"{name} is an unbounded string, which is not a schema"


# ---------------------------------------------------------------------------
# WR-04 -- the per-channel caption-link policy, at the caption
# ---------------------------------------------------------------------------


def test_no_attribution_url_means_no_link_in_the_caption(asset_row, db_conn):
    """
    The Instagram half of D-51's policy, asserted on the published string.

    `attribution.py` says it plainly: Instagram captions do not linkify, so a
    URL there is dead text that costs characters and reads as a mistake. The
    stage used to hand `generate_copy` the URL unconditionally, and an explicit
    `attribution_url` OVERRIDES the per-channel branch below it, so the link was
    appended anyway (WR-04).
    """
    result = generate_copy(
        db_conn,
        asset_slug=ASSET,
        platform="instagram",
        occasion_brief=BRIEF,
        model_call=stub(),
        attribution_url=None,
    )
    assert "http" not in result.caption


def test_an_explicit_attribution_url_is_appended_to_the_caption(asset_row, db_conn):
    """
    The negative control. Without it the test above passes on a `generate_copy`
    that had simply stopped appending links at all, which would silently break
    Facebook -- the channel where the link is the entire point.
    """
    url = "https://gin.sng.link/D2ghj/1517/2ixb?pcrid=abc-123"
    result = generate_copy(
        db_conn,
        asset_slug=ASSET,
        platform="facebook",
        occasion_brief=BRIEF,
        model_call=stub(),
        attribution_url=url,
    )
    assert url in result.caption


# ---------------------------------------------------------------------------
# The caption is written for every destination, not just the briefed one
# ---------------------------------------------------------------------------


def _copy_set():
    from generation.copy import CopySet

    return CopySet(
        caption="A hand worth arguing about.",
        hook="the hook line",
        cta="play now",
        hashtags=["#GinRummy"],
    )


def test_a_caption_reaching_facebook_discloses_even_when_briefed_for_instagram():
    """
    THE BUG, in one sentence: one caption per item, many destinations.

    The first reel was briefed for Instagram, approved by the operator,
    published to Instagram, and REFUSED on Facebook -- whose AI disclosure lives
    in the words (D-49), because Zernio exposes no disclosure field for it.
    The refusal was correct. The caption had been written before anyone asked
    where it was going.
    """
    from generation import compliance
    from generation.copy import assemble_caption

    rules = compliance.load_compliance_rules("ginrummysuper")
    caption = assemble_caption(
        _copy_set(),
        platform="instagram",
        rules=rules,
        also_published_to=["facebook"],
    )
    assert "made with ai" in caption.casefold()


def test_an_instagram_only_caption_is_not_padded_with_a_redundant_sentence():
    """
    The other half. Instagram discloses through the structured `isAiGenerated`
    field, so the sentence there is characters spent pushing the hashtags
    further behind the "more" fold for no compliance gain.
    """
    from generation import compliance
    from generation.copy import assemble_caption

    rules = compliance.load_compliance_rules("ginrummysuper")
    caption = assemble_caption(_copy_set(), platform="instagram", rules=rules)
    assert "made with ai" not in caption.casefold()


def test_the_disclosure_is_still_added_when_facebook_is_the_briefed_platform():
    """Non-regression: the original single-platform path is untouched."""
    from generation import compliance
    from generation.copy import assemble_caption

    rules = compliance.load_compliance_rules("ginrummysuper")
    caption = assemble_caption(_copy_set(), platform="facebook", rules=rules)
    assert "made with ai" in caption.casefold()


def test_the_stage_resolves_destinations_the_same_way_publishing_does(db_conn):
    """
    `_other_target_platforms` and `publish_tick._targets_for` must agree about
    where an item goes. A caption written for a destination list that disagrees
    with the real one is this same bug, one step removed -- so both read the
    item's format against `PLATFORM_FORMATS` and the asset's active channels.
    """
    import inspect

    from ops import publish_tick
    from orchestrator.stages import generation_stage

    for source in (
        inspect.getsource(generation_stage._other_target_platforms),
        inspect.getsource(publish_tick._targets_for),
    ):
        assert "PLATFORM_FORMATS" in source
        assert "format" in source


# ---------------------------------------------------------------------------
# 8. The calendar's copy attributes reach the prompt (attribute fidelity)
# ---------------------------------------------------------------------------
#
# `strategy/allocator.py` assigns hook_type / cta_type / length_bucket per item
# and Stage 6 credits them per post. Until 2026-09-11 the copywriter never saw
# them: the prompt carried only platform + occasion brief, so the learning loop
# was set up to score attribute values the caption never obeyed. These tests
# hold the thread: the attributes land in the prompt's VARIABLE TAIL (after the
# cacheable prefix), as plain-language constraints, with no folklore numbers,
# and an unassigned attribute contributes nothing rather than a named blank.


def test_assigned_copy_attributes_reach_the_prompt_as_constraints(asset_row, db_conn):
    call = stub()
    generate_copy(
        db_conn,
        asset_slug=ASSET,
        platform="instagram",
        occasion_brief=BRIEF,
        hook_type="question",
        cta_type="comment",
        length_bucket="short",
        model_call=call,
    )
    prompt = call.prompt
    assert "Assigned hook type: question" in prompt
    assert "answer in the comments" in prompt  # the behaviour, not just the label
    assert "Assigned CTA type: comment" in prompt
    assert "Assigned caption length: short" in prompt


def test_the_attribute_constraints_sit_in_the_variable_tail(asset_row, db_conn):
    """
    Cache-safety: the static prefix must stay byte-identical across posts, so
    per-post attribute lines have to come AFTER the prohibition block.
    """
    call = stub()
    generate_copy(
        db_conn,
        asset_slug=ASSET,
        platform="instagram",
        occasion_brief=BRIEF,
        hook_type="question",
        model_call=call,
    )
    prompt = call.prompt
    assert prompt.index(copy_mod.PROHIBITION_CLOSE) < prompt.index(
        "Assigned hook type"
    )
    assert prompt.index("## This post") < prompt.index("Assigned hook type")


def test_a_missing_attribute_degrades_to_silence_not_a_named_blank(
    asset_row, db_conn
):
    """
    `build_direction_prompt` emits "unassigned" because to an ANALYST a named
    absence beats an omission. A copywriter prompt is the opposite audience:
    a line reading "Assigned hook type: unassigned" is an instruction to write
    about nothing in particular. So nothing is emitted at all.
    """
    call = stub()
    generate_copy(
        db_conn,
        asset_slug=ASSET,
        platform="instagram",
        occasion_brief=BRIEF,
        model_call=call,
    )
    assert "Assigned hook type" not in call.prompt
    assert "Assigned CTA type" not in call.prompt
    assert "Assigned caption length" not in call.prompt
    assert "unassigned" not in call.prompt


def test_an_unknown_attribute_value_still_binds_by_quotation(asset_row, db_conn):
    """
    The vocabularies are open -- each channel's SMM writes its own -- so a
    value the gloss maps have never heard of must degrade to a generic
    instruction quoting the value, never to being dropped.
    """
    call = stub()
    generate_copy(
        db_conn,
        asset_slug=ASSET,
        platform="instagram",
        occasion_brief=BRIEF,
        hook_type="reverse_pov_stitch",
        model_call=call,
    )
    assert "Assigned hook type: reverse_pov_stitch" in call.prompt
    assert "recognisably that kind of hook" in call.prompt


def test_the_attribute_glosses_carry_no_folklore_numbers():
    """
    Hook percentages and character counts are [F] in the brief. The guidance
    maps speak in behaviours and relative terms only -- a digit anywhere in
    them is a number somebody will eventually read as a measured fact.
    """
    import re

    for table in (
        copy_mod.HOOK_TYPE_GUIDANCE,
        copy_mod.CTA_TYPE_GUIDANCE,
        copy_mod.LENGTH_BUCKET_GUIDANCE,
    ):
        for value, gloss in table.items():
            assert not re.search(r"\d", gloss), (
                f"the gloss for {value!r} contains a digit: {gloss!r}. "
                f"Encoded numbers here become folklore-as-fact."
            )


# ---------------------------------------------------------------------------
# Brand voice, as the two shipped records actually write it
# ---------------------------------------------------------------------------


def test_a_voice_note_written_as_one_string_is_ONE_bullet(rules):
    """
    THE 2026-09-14 DEFECT. `voice.notes` is a LIST of three sentences in
    `ginrummysuper.yaml` and a single multi-paragraph STRING in
    `word-match.yaml` -- both ordinary YAML, written by operators at different
    times. `for note in voice.get("notes") or ()` iterates a list by item and a
    string BY CHARACTER, so word-match's copy prompt carried 807 bullets
    reading "- S", "- k", "- i", "- l", "- l". Every word-match copy call came
    back refused by a safety classifier, and the prompt is not stored, so
    nothing pointed at the cause.
    """
    note = "Write like someone who plays. Speed, nerve and vocabulary."
    prompt = build_copy_prompt(
        rules,
        platform="facebook",
        occasion_brief=BRIEF,
        voice={"notes": note},
    )
    assert f"- {note}" in prompt
    assert "- W\n" not in prompt, (
        "the note is being iterated character by character again"
    )
    # Measured as a DELTA against the same prompt with no notes at all: the
    # compliance record contributes dozens of bullets of its own, so an
    # absolute count would assert a fact about `ginrummysuper.yaml` rather
    # than about this code. One note must add exactly one bullet.
    bare = build_copy_prompt(
        rules, platform="facebook", occasion_brief=BRIEF, voice={}
    )
    assert prompt.count("\n- ") - bare.count("\n- ") == 1, (
        "the voice section exploded into one bullet per character"
    )


def test_a_voice_note_written_as_a_list_still_gets_one_bullet_each(rules):
    prompt = build_copy_prompt(
        rules,
        platform="facebook",
        occasion_brief=BRIEF,
        voice={"notes": ["First rule.", "Second rule."]},
    )
    assert "- First rule." in prompt
    assert "- Second rule." in prompt


def test_adjectives_written_as_a_sentence_do_not_become_a_comma_salad(rules):
    """
    Both shipped records write these as lists today. The normalisation covers
    them anyway, because a `', '.join` over a string spells it out letter by
    letter the day an operator writes one as a phrase.
    """
    prompt = build_copy_prompt(
        rules,
        platform="facebook",
        occasion_brief=BRIEF,
        voice={"adjectives": "quick and sharp"},
    )
    assert "Sound: quick and sharp." in prompt
    assert "q, u, i, c, k" not in prompt


def test_the_shipped_word_match_voice_produces_a_sane_prompt():
    """
    The real record, read the way `generate_copy` reads it. An assertion about
    a file rather than a fixture, because the file is what broke.
    """
    record = compliance.load_asset_record("word-match")
    voice = record.get("voice") or {}
    notes = copy_mod._voice_items(voice.get("notes"))
    assert len(notes) == 1, f"word-match voice.notes became {len(notes)} items"
    assert notes[0].startswith("Skill framing is the house style")


def test_an_empty_voice_contributes_no_bullets(rules):
    for value in (None, "", "   ", [], ["", "  "]):
        assert copy_mod._voice_items(value) == []

# ---------------------------------------------------------------------------
# The standing compliance footer (2026-09-18)
# ---------------------------------------------------------------------------
#
# `mandatory_creative_footer` sat in ClickBid's record from 2026-09-17 and was
# read by NOTHING until the day after -- the disclosure that keeps a GPT
# platform's advertising defensible was on no post. Found by auditing the
# strategy gates, not by anything failing: an unread key fails silently forever.


def _clickbid_rules():
    from generation import compliance

    return compliance.load_compliance_rules("clickbid", refresh=True)


def _copyset(caption, **kw):
    from generation.copy import CopySet

    kw.setdefault("hook", caption.split(".")[0])
    kw.setdefault("cta", "none")
    kw.setdefault("hashtags", [])
    return CopySet(caption=caption, **kw)


def test_an_asset_that_declares_a_footer_gets_it_on_every_caption():
    from generation.copy import assemble_caption

    rules = _clickbid_rules()
    assert rules.mandatory_footer, "the record declares one"
    out = assemble_caption(
        _copyset("Add the pass."), platform="facebook", rules=rules
    )
    assert rules.mandatory_footer in out


def test_the_footer_sits_above_the_link_and_the_hashtags():
    """
    `assemble_caption`'s own reasoning, applied to a second disclosure: every
    platform truncates a long caption behind a "more" link, and a disclosure
    nobody expands is a disclosure in name only.
    """
    from generation.copy import assemble_caption

    rules = _clickbid_rules()
    out = assemble_caption(
        _copyset("Add the pass.", hashtags=["rewards"]),
        platform="facebook",
        rules=rules,
        attribution_url="https://clickbid.io?utm_content=x",
    )
    assert out.index(rules.mandatory_footer) < out.index("https://clickbid.io")
    assert out.index(rules.mandatory_footer) < out.index("#rewards")


def test_the_footer_is_not_duplicated_when_the_model_already_wrote_it():
    from generation.copy import assemble_caption

    rules = _clickbid_rules()
    out = assemble_caption(
        _copyset("One tap. " + rules.mandatory_footer),
        platform="facebook",
        rules=rules,
    )
    assert out.casefold().count(rules.mandatory_footer.casefold()) == 1


def test_an_asset_with_no_footer_is_completely_unaffected():
    """
    OPTIONAL BY DESIGN. ginrummysuper and word-match declare no footer and must
    keep publishing exactly as they did -- requiring the key would have made the
    compliance reader refuse two records that are correct.
    """
    from generation import compliance
    from generation.copy import assemble_caption

    for slug in ("ginrummysuper", "word-match"):
        rules = compliance.load_compliance_rules(slug, refresh=True)
        assert rules.mandatory_footer == ""
        out = assemble_caption(
            _copyset("Your move."), platform="facebook", rules=rules
        )
        assert out == "Your move.\n\nMade with AI."


def test_the_footer_clears_the_assets_own_compliance_filter():
    """
    A footer that trips the asset's own never-say list would refuse every post
    on the asset, forever, and the cause would read as a copywriting problem.
    """
    from generation import compliance

    rules = _clickbid_rules()
    verdict = compliance.check_caption(
        rules.mandatory_footer, platform="facebook", rules=rules
    )
    assert not verdict.hits, [h.term for h in verdict.hits]


def test_the_copywriter_is_told_what_will_be_appended():
    """
    Two failures this prevents: the model writing its own approximate footer,
    and the model writing to the full length budget while ~26 words are added
    after it -- which on ClickBid leaves 14 words for a `short` body.
    """
    from generation.copy import build_copy_prompt

    rules = _clickbid_rules()
    prompt = build_copy_prompt(
        rules, platform="facebook", occasion_brief="A mechanic moment."
    )
    assert "Appended after you" in prompt
    assert rules.mandatory_footer in prompt
    assert "do not write these yourself" in prompt.casefold()


def test_an_asset_without_a_footer_gets_no_such_notice():
    from generation import compliance
    from generation.copy import build_copy_prompt

    rules = compliance.load_compliance_rules("ginrummysuper", refresh=True)
    prompt = build_copy_prompt(
        rules, platform="facebook", occasion_brief="A hand moment."
    )
    assert "Appended after you" not in prompt


# ---------------------------------------------------------------------------
# The render ceiling in the prompt (2026-09-21)
# ---------------------------------------------------------------------------


def test_the_ceiling_reaches_the_prompt_with_both_numbers(rules):
    """
    The copywriter is told which layout its words are for. Without this the
    model-rendered lane ran 3 times in 45 -- the hook was written blind, came
    back a sentence, and `may_model_render` picked the other lane after the
    call had already been paid for.
    """
    prompt = build_copy_prompt(
        rules,
        platform="facebook",
        occasion_brief=BRIEF,
        voice=None,
        hook_ceiling=(32, 5),
    )
    assert "32 characters" in prompt
    assert "5 words" in prompt
    assert "DRAW THE HOOK" in prompt


def test_no_ceiling_means_no_sentence_about_one(rules):
    """
    Most items are composited, where Pillow fits text to its box. A length
    instruction there is an invented constraint -- and a NUMBER in a prompt
    whose own guidance maps are deliberately number-free because
    character-count prescriptions are `[F]`.
    """
    prompt = build_copy_prompt(
        rules, platform="facebook", occasion_brief=BRIEF, voice=None
    )
    assert "DRAW THE HOOK" not in prompt
    assert "characters AND at most" not in prompt


def test_the_ceiling_does_not_bound_the_caption(rules):
    """
    Only the hook and the CTA are drawn into the picture. The caption is
    published as text and keeps the length bucket the calendar assigned it --
    bounding it here would quietly shrink two thirds of every model-rendered
    post for a reason that only applies to the two strings in the frame.
    """
    prompt = build_copy_prompt(
        rules,
        platform="facebook",
        occasion_brief=BRIEF,
        voice=None,
        length_bucket="long",
        hook_ceiling=(32, 5),
    )
    assert "the caption keeps its assigned length" in prompt
    assert "write a LONG caption" in prompt.lower() or "LONG" in prompt


def test_hashtags_already_in_the_caption_are_not_appended_twice():
    """2026-10-06: a Word Match caption shipped its tag line twice."""
    from generation import compliance
    from generation.copy import CopySet, assemble_caption

    rules = compliance.load_compliance_rules("word-match")
    cs = CopySet(hook="A hook line", caption="A line about words.\n\n#wordgame #wordmatch",
                 cta="Tell us below", hashtags=["wordgame", "wordmatch", "brainteaser"])
    out = assemble_caption(cs, platform="instagram", rules=rules)
    assert out.count("#wordgame") == 1 and out.count("#wordmatch") == 1
    assert "#brainteaser" in out
