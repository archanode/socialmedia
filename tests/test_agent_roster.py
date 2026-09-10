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
    GROWTH_AGENT_ROLE,
    HAIKU_MODEL,
    ROSTER,
    SONNET_MODEL,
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

#: CLAUDE.md's locked table, restated here as the EXPECTATION the roster is
#: checked against. Restating it in the test is the point: if somebody edits the
#: roster, this file is the thing that disagrees.
CLAUDE_MD_SONNET_ROLES = ("cmo", "smm", "copywriter", "growth_analytics")
CLAUDE_MD_HAIKU_ROLES = ("art_director", "video_producer")

#: The roles CLAUDE.md's table does not assign. Their tier is Claude's
#: discretion and the record has to say so, per role.
#:
#: `designer` joined 2026-09-10, when the operator saw a composited
#: call-to-action they judged extremely bad and asked for a role that would own
#: that decision better than they could. The ROLE is the operator's decision;
#: its model TIER is not one they made, so it carries a note like the Community
#: Manager's rather than being presented as locked.
UNASSIGNED_BY_CLAUDE_MD: tuple[str, ...] = ("community_manager", "designer")


def test_the_roster_has_exactly_eight_agents():
    assert len(ROSTER) == 8
    assert len({spec.agent_role for spec in ROSTER}) == 8


def test_the_roster_roles_are_the_closed_literal():
    assert tuple(sorted(s.agent_role for s in ROSTER)) == tuple(sorted(AGENT_ROLES))
    assert AGENT_ROLES == typing.get_args(AgentRole)


@pytest.mark.parametrize("role", CLAUDE_MD_SONNET_ROLES)
def test_claude_mds_sonnet_roles_are_assigned_sonnet(role):
    assert spec_for(role).model == SONNET_MODEL


@pytest.mark.parametrize("role", CLAUDE_MD_HAIKU_ROLES)
def test_claude_mds_haiku_roles_are_assigned_haiku(role):
    assert spec_for(role).model == HAIKU_MODEL


def test_the_model_literals_are_the_ones_the_existing_call_sites_use():
    # Imported and compared, not retyped. If `generation/copy.py` moves to a
    # different Sonnet build, the roster moves with it or this fails.
    assert SONNET_MODEL == COPY_MODEL
    assert HAIKU_MODEL == TAGGING_MODEL
    assert SONNET_MODEL != HAIKU_MODEL


def test_opus_has_no_call_site_anywhere_in_the_roster():
    """
    Recorded as a DECISION in roster.py, asserted as a fact here.

    Phase 5's cascade is monthly; CLAUDE.md reserves Opus 5 for quarterly
    strategy resets, which belong to Phase 6's cadence pyramid. The assertion is
    on the fields so it cannot be satisfied by the docstring that explains it.
    """
    for spec in ROSTER:
        assert "opus" not in spec.model.lower(), (
            f"{spec.agent_role} is assigned {spec.model}. Opus 5 has no Phase 5 "
            f"call site by decision -- see agents/roster.py."
        )


@pytest.mark.parametrize("role", UNASSIGNED_BY_CLAUDE_MD)
def test_an_unassigned_tier_is_flagged_as_discretion(role):
    spec = spec_for(role)
    assert spec.model == HAIKU_MODEL
    # Asserted non-empty, not for its wording: the note's job is to exist and be
    # found, and pinning its prose would make a clarification a test failure.
    assert spec.discretion_note.strip()


def test_exactly_the_unassigned_roles_carry_a_discretion_note():
    """
    A note means CLAUDE.md's table did not make this assignment.

    Both directions matter. An EXTRA note is a model tier chosen without the
    table saying so, which is the operator's decision and not Claude's. A
    MISSING one is worse: a role the table never assigned, presented as though
    it had been, with nothing recording that somebody still has to rule on it.
    """
    noted = {s.agent_role for s in ROSTER if s.discretion_note.strip()}
    assert noted == set(UNASSIGNED_BY_CLAUDE_MD), (
        "a discretion note that is not in UNASSIGNED_BY_CLAUDE_MD means a model "
        "assignment was made without CLAUDE.md saying so, and that is a "
        "decision for the operator; a missing one means a role is presenting an "
        "unmade decision as settled"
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
        model=HAIKU_MODEL,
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
            model=HAIKU_MODEL,
            output_schema=TacticOutput,
            system_prompt="x",
        )


def test_the_roster_is_frozen():
    with pytest.raises(Exception):
        ROSTER[0].model = "claude-opus-5"  # type: ignore[misc]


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
