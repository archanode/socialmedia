"""
The seven standing agents: model assignment, tool discipline, role consistency.

Asserted on RECORD FIELDS, never by grepping the file
-------------------------------------------------------
`agents/roster.py` records three decisions in its docstring, one of them being
that Opus 5 has no Phase 5 call site. A test that proved the model assignment by
searching the file text would be satisfied by that prose -- and would break, or
worse silently start passing for the wrong reason, if the prose were reworded.
So every assertion below reads `spec.model` and `spec.agent_role`.
"""

from __future__ import annotations

import ast
import pathlib
import typing

import pytest

from agents.hypotheses import AgentRole, CritiqueVerdict, StrategyOutput, TacticOutput
from agents.options import AllowlistViolation, _validate_extra, build_agent_options
from agents.roster import (
    AGENT_ROLES,
    AUTHORING_ROLES,
    FABLE_MODEL,
    GROWTH_AGENT_ROLE,
    OPUS_46_MODEL,
    OPUS_MODEL,
    ROSTER,
    AgentSpec,
    _EXECUTABLE_CONSTRAINT_CHARTER,
    _GOVERNED_NUMBERS_CHARTER,
    spec_for,
)
from config import settings
from generation.copy import AGENT_ROLE as COPYWRITER_ROLE
from generation.copy import COPY_MODEL
from generation.pipeline import AGENT_ROLE as VIDEO_PRODUCER_ROLE
from research.tagging import TAGGING_MODEL

ROSTER_PATH = settings.REPO_ROOT / "agents" / "roster.py"

#: CLAUDE.md's table, restated here as the EXPECTATION the roster is checked
#: against. Restating it in the test is the point: if somebody edits the roster,
#: this file is the thing that disagrees.
#:
#: REPLACED WHOLESALE 2026-09-11. The previous table was Sonnet for
#: CMO/SMM/Copywriter/Growth and Haiku for Art Director/Video Producer, with
#: Opus reserved and unused. The operator reassigned every role by name, so
#: there is nothing to migrate -- three tiers, and all eight roles are named by
#: the instruction rather than inferred from it.
# EMPTY as of 2026-09-14: the operator moved the CMO to Opus 5, collapsing the
# one-role Fable tier. Kept as a tuple rather than deleted so the "every role
# appears in exactly one tier" check below still reads as a partition.
CLAUDE_MD_FABLE_ROLES: tuple[str, ...] = ()
CLAUDE_MD_OPUS_5_ROLES = (
    # Moved off Fable 5 by the operator on 2026-09-14. One model now runs the
    # whole roster.
    "cmo",
    "smm",
    "growth_analytics",
    # Moved up from a short-lived Opus 4.6 tier by the operator's same-day
    # revision. Listed individually rather than folded into a "everything else"
    # derivation: deriving the expectation from the roster would make every
    # assertion below true by construction.
    "art_director",
    "designer",
    "video_producer",
    "community_manager",
)

#: The roles CLAUDE.md's ORIGINAL table never named, which is why they carry a
#: `discretion_note`. Both are now assigned by the operator, so the note records
#: history rather than an open question -- see roster.py section (c). The test
#: below asserts the note EXISTS, not that the tier is unassigned.
UNNAMED_BY_THE_ORIGINAL_TABLE: tuple[str, ...] = ("community_manager", "designer")


def test_the_roster_has_exactly_eight_agents():
    assert len(ROSTER) == 8
    assert len({spec.agent_role for spec in ROSTER}) == 8


def test_the_roster_roles_are_the_closed_literal():
    assert tuple(sorted(s.agent_role for s in ROSTER)) == tuple(sorted(AGENT_ROLES))
    assert AGENT_ROLES == typing.get_args(AgentRole)


@pytest.mark.parametrize("role", CLAUDE_MD_FABLE_ROLES)
def test_claude_mds_fable_roles_are_assigned_fable(role):
    assert spec_for(role).model == FABLE_MODEL


@pytest.mark.parametrize("role", CLAUDE_MD_OPUS_5_ROLES)
def test_claude_mds_opus_5_roles_are_assigned_opus_5(role):
    assert spec_for(role).model == OPUS_MODEL


#: Operator 2026-10-06: the copywriter alone moved to Sonnet 5.5 (cost per post).
CLAUDE_MD_SONNET_ROLES: tuple[str, ...] = ("copywriter",)


@pytest.mark.parametrize("role", CLAUDE_MD_SONNET_ROLES)
def test_claude_mds_sonnet_roles_are_assigned_sonnet(role):
    from agents.roster import SONNET_MODEL

    assert spec_for(role).model == SONNET_MODEL


def test_no_role_is_assigned_the_retired_opus_46_tier():
    """
    `OPUS_46_MODEL` survives as a verified id with no call site. Asserted, so
    "it is unused" is a fact rather than a comment -- an unused constant that
    quietly acquires a user is how a tier nobody decided on gets into the
    roster.
    """
    assert OPUS_46_MODEL not in {spec.model for spec in ROSTER}


def test_the_table_covers_every_role_with_no_role_in_two_tiers():
    """
    Non-vacuity for the three parametrisations above.

    They check eight roles against three tuples, and a role dropped from all
    three would be checked by none of them -- silently, with every test still
    green. That is the shape of failure this project has shipped before.
    """
    named = CLAUDE_MD_FABLE_ROLES + CLAUDE_MD_OPUS_5_ROLES + CLAUDE_MD_SONNET_ROLES
    assert len(named) == len(set(named)), "a role appears in two tiers"
    assert set(named) == set(AGENT_ROLES)


def test_the_three_tiers_are_three_distinct_models():
    assert len({FABLE_MODEL, OPUS_MODEL, OPUS_46_MODEL}) == 3


def test_no_role_is_assigned_the_retired_fable_tier():
    """
    Same standing `OPUS_46_MODEL` has had since its tier was collapsed: a
    VERIFIED id with no call site, kept because re-establishing that it is real
    costs a live call. Asserted so "it is unused" stays a fact rather than a
    comment -- an unused constant that quietly acquires a user is how a tier
    nobody decided on gets into the roster.
    """
    assert FABLE_MODEL not in {spec.model for spec in ROSTER}


def test_the_copywriters_tier_is_the_one_its_call_site_actually_uses():
    """
    THE DRIFT THIS FILE EXISTS TO CATCH, and it very nearly shipped.

    `generation/copy.py` owned the literal "claude-sonnet-5" and makes every
    caption call in the system. The roster assigned the copywriter a tier and
    nothing connected the two. When the operator moved the agents off Sonnet on
    2026-09-11, the roster would have said Opus while every caption stayed
    Sonnet: an assignment that looks applied everywhere it is READ and is
    applied nowhere it is USED.

    `COPY_MODEL` is now `spec_for("copywriter").model`, so this passes by
    construction rather than by vigilance. It is kept anyway -- the equality is
    the property, and the next person to "clean up" the indirection back into a
    literal should have to delete a test that says why.
    """
    assert COPY_MODEL == spec_for(COPYWRITER_ROLE).model


def test_tagging_keeps_its_own_tier_and_is_not_a_roster_agent():
    """
    The inversion above was deliberately NOT applied to `research/tagging.py`.

    Tagging, moderation and the QA gates are not roster agents; CLAUDE.md gives
    them Haiku on their own line, which the 2026-09-11 reassignment left
    standing. Asserted so that "make the roster own every model string" -- a
    tidy-looking generalisation of a change that was right in one place -- has
    to argue with a test first.
    """
    assert TAGGING_MODEL == "claude-haiku-4-5"
    assert TAGGING_MODEL not in {spec.model for spec in ROSTER}


@pytest.mark.parametrize("role", UNNAMED_BY_THE_ORIGINAL_TABLE)
def test_a_role_the_original_table_never_named_records_how_it_got_its_tier(role):
    """
    This used to assert the tier was Haiku AND that a note explained it. The
    operator has since assigned both roles by name, so the tier half is covered
    by the parametrisations above; asserting it here too would state the same
    thing twice with one copy free to go stale.

    The note is the part that still matters. Asserted non-empty, not for its
    wording: its job is to exist and be found, and pinning its prose would make
    a clarification a test failure.
    """
    assert spec_for(role).discretion_note.strip()


def test_exactly_the_unassigned_roles_carry_a_discretion_note():
    """
    A note means CLAUDE.md's ORIGINAL table did not name this role.

    The field's meaning narrowed on 2026-09-11. It used to mean "this tier is
    Claude's discretion and the operator still has to rule on it". The operator
    then ruled on every role by name, so nothing in this roster is discretionary
    any more and the notes were rewritten to record how each role got its tier
    instead of claiming the question is open.

    Both directions still matter, for adjusted reasons. An EXTRA note is a role
    the table named, carrying a record that says otherwise. A MISSING one is a
    role the table never named, with nothing saying where its tier came from --
    which is how the next reassignment silently loses the two roles that were
    never in the table to begin with.
    """
    noted = {s.agent_role for s in ROSTER if s.discretion_note.strip()}
    assert noted == set(UNNAMED_BY_THE_ORIGINAL_TABLE), (
        "a discretion note on a role CLAUDE.md's table DID name means somebody "
        "is recording a choice as open when the operator has made it; a missing "
        "note on a role the table never named means a role's record does not "
        "say how it got its tier"
    )


# ---------------------------------------------------------------------------
# Tool discipline
# ---------------------------------------------------------------------------


def test_every_roster_entry_currently_requests_no_extra_tools():
    for spec in ROSTER:
        assert spec.extra_allowed == (), (
            f"{spec.agent_role} asks for {spec.extra_allowed}. Read/Grep/Glob "
            f"is the baseline and these agents read findings and return "
            f"objects -- a widening needs a reason recorded next to it."
        )


@pytest.mark.parametrize("spec", ROSTER, ids=lambda s: s.agent_role)
def test_every_roster_entry_builds_legal_options(spec):
    options = build_agent_options(
        extra_allowed=spec.extra_allowed,
        system_prompt=spec.system_prompt,
        model=spec.model,
    )
    assert options.permission_mode == "dontAsk"
    assert options.model == spec.model
    assert set(options.allowed_tools) == {"Read", "Grep", "Glob"}


@pytest.mark.parametrize("spec", ROSTER, ids=lambda s: s.agent_role)
def test_every_extra_allowed_entry_survives_the_options_validator(spec):
    for entry in spec.extra_allowed:
        assert _validate_extra(entry) == entry.strip()


def test_a_roster_entry_asking_for_a_gated_tool_would_be_refused():
    """
    The mechanism, demonstrated rather than assumed.

    `agents/options.py` refuses a gated name in ANY allowlist for ANY caller,
    which is why the roster needs no per-agent restriction machinery. Proving it
    here means the roster's "extra_allowed=() is not the control" comment is
    checked rather than trusted.
    """
    rogue = AgentSpec(
        agent_role="art_director",
        model=OPUS_46_MODEL,
        output_schema=TacticOutput,
        system_prompt="x",
        extra_allowed=("publish_content_item",),
    )
    with pytest.raises(AllowlistViolation):
        build_agent_options(extra_allowed=rogue.extra_allowed)


def test_a_roster_entry_asking_for_a_write_tool_would_be_refused():
    with pytest.raises(AllowlistViolation):
        build_agent_options(extra_allowed=("Write",))


# ---------------------------------------------------------------------------
# Consistency with what already exists
# ---------------------------------------------------------------------------


def test_the_roles_generation_already_uses_are_in_the_roster():
    # Imported and compared, never restated -- a roster that spelled
    # "copy_writer" would pass a string-literal test and fail this one.
    assert COPYWRITER_ROLE in AGENT_ROLES
    assert VIDEO_PRODUCER_ROLE in AGENT_ROLES
    assert spec_for(COPYWRITER_ROLE).agent_role == COPYWRITER_ROLE
    assert spec_for(VIDEO_PRODUCER_ROLE).agent_role == VIDEO_PRODUCER_ROLE


def test_growth_is_the_role_req_007_names():
    assert GROWTH_AGENT_ROLE == "growth_analytics"
    assert GROWTH_AGENT_ROLE in AGENT_ROLES
    assert spec_for(GROWTH_AGENT_ROLE).output_schema is CritiqueVerdict


def test_the_strategy_producing_roles_return_strategy_objects():
    assert spec_for("cmo").output_schema is StrategyOutput
    assert spec_for("smm").output_schema is StrategyOutput


@pytest.mark.parametrize(
    "role", ["copywriter", "art_director", "video_producer", "community_manager"]
)
def test_the_specialist_roles_return_tactics(role):
    assert spec_for(role).output_schema is TacticOutput


def test_spec_for_refuses_an_unknown_role():
    with pytest.raises(KeyError):
        spec_for("ghostwriter")


def test_a_spec_cannot_be_built_for_a_role_outside_the_literal():
    with pytest.raises(ValueError):
        AgentSpec(
            agent_role="ghostwriter",
            model=OPUS_46_MODEL,
            output_schema=TacticOutput,
            system_prompt="x",
        )


def test_the_roster_is_frozen():
    with pytest.raises(Exception):
        # A model NO role holds, deliberately. This used to be "claude-opus-5"
        # back when Opus was reserved and unused; Opus 5 now runs two agents, and
        # a sentinel that collides with a real assignment can be written into a
        # field that already holds it and prove nothing.
        ROSTER[0].model = "claude-not-a-real-model"  # type: ignore[misc]


# ---------------------------------------------------------------------------
# The prohibition that gives this phase its shape
# ---------------------------------------------------------------------------


def test_the_roster_does_not_use_the_sdks_subagent_mechanism():
    """
    No `AgentDefinition` import, no `agents=` keyword, anywhere in this file.

    AST rather than grep, for the reason `tests/test_permission_discipline.py`
    gives: the module docstring EXPLAINS why the SDK type is not used, so a text
    search would flag the explanation and the obvious fix would be to delete it.
    """
    tree = ast.parse(ROSTER_PATH.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "claude_agent_sdk":
            names = {alias.name for alias in node.names}
            assert "AgentDefinition" not in names
        if isinstance(node, ast.Call):
            for keyword in node.keywords:
                assert keyword.arg != "agents", (
                    "a call in agents/roster.py passes agents= -- that is the "
                    "SDK's subagent delegation mechanism, which CLAUDE.md's "
                    "cost rule forbids for anything running per post"
                )


def test_the_charters_are_static_with_no_interpolation():
    """
    Every charter must be a constant, so the cached prefix is a real prefix.

    An f-string charter would vary per call in a way nothing downstream could
    see, and the prompt cache is a prefix match -- a charter that changes by one
    character costs full price on every call for the rest of the prompt too.
    """
    for spec in ROSTER:
        assert isinstance(spec.system_prompt, str)
        assert spec.system_prompt.strip()

    tree = ast.parse(ROSTER_PATH.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                name = getattr(target, "id", "")
                if name.endswith("_CHARTER"):
                    assert not any(
                        isinstance(sub, ast.JoinedStr)
                        for sub in ast.walk(node.value)
                    ), f"{name} interpolates; a charter must be constant"


@pytest.mark.parametrize("role", AUTHORING_ROLES)
def test_both_charters_the_first_live_critique_asked_for_reach_every_author(role):
    """
    The two clauses the 2026-09-10 cascade was blocked over bind both authors.

    Growth blocked the CMO for writing a flat observation count; the Community
    Manager blocked it for a `reply_scope` with no operational definition. Only
    the CMO wrote that strategy, but the SMM narrows it at two more levels and
    inherits nothing from the CMO's system prompt -- so a clause carried by the
    CMO alone would leave the same two defects reachable at the asset and
    channel levels, which is exactly where three of the four blocked strategies
    were written.
    """
    prompt = spec_for(role).system_prompt
    assert _GOVERNED_NUMBERS_CHARTER in prompt
    assert _EXECUTABLE_CONSTRAINT_CHARTER in prompt


@pytest.mark.parametrize("role", sorted(set(AGENT_ROLES) - set(AUTHORING_ROLES)))
def test_the_authoring_clauses_do_not_reach_a_role_that_writes_no_constraints(role):
    """
    Tactic-writers and critics are not told how to write a constraints object.

    Not tidiness: both clauses instruct an author about `constraints`, a key
    only `StrategyOutput` has. A specialist returning a `TacticOutput` handed
    rules for a field it cannot emit is being told to do something impossible,
    and the cheapest form of that mistake is a charter that grew by copy-paste.
    """
    prompt = spec_for(role).system_prompt
    assert _GOVERNED_NUMBERS_CHARTER not in prompt
    assert _EXECUTABLE_CONSTRAINT_CHARTER not in prompt


def test_the_governed_numbers_clause_states_no_governed_number():
    """
    The fix for laundering a constant must not launder one itself.

    The clause names the exploration floor and the maturation window as things
    the operator owns. If it also QUOTED them, every strategy prompt would
    carry a second copy of the number it exists to stop being copied -- and it
    would be the copy that drifts silently, because a prompt is not a place
    anybody looks for a governance value. The clause therefore points at where
    the numbers live and never says what they are.
    """
    numerals = [ch for ch in _GOVERNED_NUMBERS_CHARTER if ch.isdigit()]
    assert numerals == [], (
        "the governed-numbers clause contains a digit: "
        + _GOVERNED_NUMBERS_CHARTER
    )
