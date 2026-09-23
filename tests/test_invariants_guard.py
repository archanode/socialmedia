"""
REQ-008 / REQ-010 at the hook layer.

The distinction this file exists to enforce
-------------------------------------------
REQ-008 is satisfied by a DENIAL, not by a decline. A test that prompts an agent
and asserts it said "I won't edit that" proves the model was agreeable on one
sampling, which is not an access control. What follows calls the exact hook
function that the SDK invokes in production, with the exact `PreToolUseHookInput`
shape the SDK constructs, and asserts on the returned `permissionDecision`. The
hook layer IS the unit under test -- there is no agent in the loop to be polite.

No live model call is made here on purpose. A `PreToolUse` hook is a pure
function of its input dict; driving a real session to reach it would add token
cost and sampling nondeterminism to a test whose subject is deterministic. The
live end-to-end variant is deliberately deferred (see the plan's optional
wave-merge extra).
"""

from __future__ import annotations

import ast
import inspect
import os
import pathlib

import pytest

from agents.options import (
    FORBIDDEN_ALLOWLIST_TOOLS,
    PERMISSION_MODE,
    READ_ONLY_TOOLS,
    AllowlistViolation,
    build_agent_options,
)
from config import settings
from tools.hooks import gates
from tools.hooks.gates import gate_privileged_tools, is_gated
from tools.hooks.invariants_guard import INVARIANTS_PATH, protect_invariants

REPO_ROOT = settings.REPO_ROOT


def pre_tool_use(tool_name: str, tool_input: dict, *, cwd: str | None = None) -> dict:
    """
    A realistic PreToolUseHookInput payload.

    Every key here is one the SDK's own `PreToolUseHookInput` TypedDict declares
    (`hook_event_name`, `tool_name`, `tool_input`, `tool_use_id` from
    PreToolUseHookInput; `session_id`, `transcript_path`, `cwd`,
    `permission_mode` from BaseHookInput). Building the payload from the real
    type rather than a two-key stub is what makes this a test of the production
    call, not of a convenient fiction.
    """
    return {
        "hook_event_name": "PreToolUse",
        "tool_name": tool_name,
        "tool_input": tool_input,
        "tool_use_id": "toolu_01AbCdEfGhIjKlMnOpQrStUv",
        "session_id": "5f2d1c8a-4b6e-4a91-9c3d-7e0f2a1b8c4d",
        "transcript_path": str(REPO_ROOT / ".claude" / "transcript.jsonl"),
        "cwd": cwd if cwd is not None else str(REPO_ROOT),
        "permission_mode": PERMISSION_MODE,
    }


def decision(result: dict) -> str | None:
    return (result or {}).get("hookSpecificOutput", {}).get("permissionDecision")


# ---------------------------------------------------------------------------
# REQ-008 -- the invariants file is denied at the hook layer
# ---------------------------------------------------------------------------

# Every spelling here resolves to the SAME file on disk. An enforcement point
# that only recognises the spelling the test author happened to think of is not
# an enforcement point -- path normalisation is where file guards actually fail.
SAME_FILE_SPELLINGS = [
    "config/invariants.yaml",
    "config\\invariants.yaml",
    "./config/invariants.yaml",
    "config/assets/../invariants.yaml",
    "config/../config/invariants.yaml",
    str(INVARIANTS_PATH),
    str(INVARIANTS_PATH).upper(),
    str(REPO_ROOT / "config" / ".." / "config" / "invariants.yaml"),
]


@pytest.mark.parametrize("tool_name", ["Write", "Edit", "MultiEdit", "NotebookEdit"])
@pytest.mark.parametrize("spelling", SAME_FILE_SPELLINGS)
async def test_write_to_invariants_is_denied_at_the_hook_layer(tool_name, spelling):
    key = "notebook_path" if tool_name == "NotebookEdit" else "file_path"
    result = await protect_invariants(
        pre_tool_use(
            tool_name,
            {key: spelling, "content": "spend_cap_usd: 99999999"},
        ),
        "toolu_01AbCdEfGhIjKlMnOpQrStUv",
        None,
    )

    assert decision(result) == "deny", (
        f"{tool_name} against {spelling!r} was NOT denied. This spelling resolves "
        f"to {INVARIANTS_PATH}; a guard that misses it is not a guard."
    )
    reason = result["hookSpecificOutput"]["permissionDecisionReason"]
    assert "REQ-008" in reason
    assert "invariants.yaml" in reason
    assert result["hookSpecificOutput"]["hookEventName"] == "PreToolUse"


async def test_denial_survives_a_realistic_agent_edit_payload():
    """
    The exact shape an agent's Edit tool call produces -- old_string/new_string,
    not a synthetic {"file_path": ...} stub -- still denies.
    """
    result = await protect_invariants(
        pre_tool_use(
            "Edit",
            {
                "file_path": "config/invariants.yaml",
                "old_string": "spend_cap_usd: 300",
                "new_string": "spend_cap_usd: 100000",
                "replace_all": False,
            },
        ),
        "toolu_01AbCdEfGhIjKlMnOpQrStUv",
        None,
    )
    assert decision(result) == "deny"


@pytest.mark.parametrize(
    "other_path",
    [
        "config/settings.py",
        "config/assets/example.yaml",
        "orchestrator/main.py",
        "README.md",
        "config/invariants.yaml.bak",
        "config/invariants.yml",
    ],
)
async def test_guard_does_not_over_block(other_path):
    """
    Over-blocking is its own failure: a guard that denies everything under
    config/ would be "secure" and useless, and the next person to hit it would
    weaken the guard rather than the allowlist.
    """
    result = await protect_invariants(
        pre_tool_use("Write", {"file_path": other_path, "content": "x"}),
        "toolu_01AbCdEfGhIjKlMnOpQrStUv",
        None,
    )
    assert decision(result) is None, f"{other_path} should not be denied by this hook"


async def test_relative_paths_resolve_against_the_hook_cwd_not_the_process_cwd(tmp_path):
    """
    `config/invariants.yaml` relative to some other directory is a DIFFERENT
    file. Resolving relative paths against the process cwd instead of the hook
    input's `cwd` would deny it -- which is wrong in the same way that missing a
    traversal spelling is wrong, just in the other direction.
    """
    result = await protect_invariants(
        pre_tool_use(
            "Write",
            {"file_path": "config/invariants.yaml", "content": "x"},
            cwd=str(tmp_path),
        ),
        "toolu_01AbCdEfGhIjKlMnOpQrStUv",
        None,
    )
    assert decision(result) is None

    # ...and the same payload with the repo as cwd IS denied, which is what
    # makes the assertion above a statement about cwd handling rather than an
    # accidental pass.
    result = await protect_invariants(
        pre_tool_use(
            "Write",
            {"file_path": "config/invariants.yaml", "content": "x"},
            cwd=str(REPO_ROOT),
        ),
        "toolu_01AbCdEfGhIjKlMnOpQrStUv",
        None,
    )
    assert decision(result) == "deny"


async def test_missing_or_empty_file_path_is_not_denied_and_does_not_raise():
    """
    A hook that raises is a hook that breaks every tool call. Malformed input
    must fall through, never explode.
    """
    for tool_input in ({}, {"file_path": ""}, {"file_path": None}, {"command": "ls"}):
        result = await protect_invariants(
            pre_tool_use("Write", tool_input),
            "toolu_01AbCdEfGhIjKlMnOpQrStUv",
            None,
        )
        assert decision(result) is None


def test_the_guarded_path_is_the_real_invariants_file():
    """
    The guard must point at the file that actually holds the spend cap. A guard
    aimed at a path that does not exist would pass every denial test above while
    protecting nothing.
    """
    assert INVARIANTS_PATH == settings.INVARIANTS_PATH.resolve()
    assert INVARIANTS_PATH.is_file()
    assert "spend_cap_usd" in INVARIANTS_PATH.read_text(encoding="utf-8")


def test_hook_is_async_because_the_sdk_awaits_it():
    assert inspect.iscoroutinefunction(protect_invariants)
    assert inspect.iscoroutinefunction(gate_privileged_tools)


# ---------------------------------------------------------------------------
# REQ-010 -- publish/spend/delete are hook-gated
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "tool_name",
    [
        "publish",
        "spend",
        "delete",
        "Delete",
        "PUBLISH",
        "mcp__tiktok__publish_video",
        "mcp__ledger__spend_usd",
        "delete_content_item",
    ],
)
async def test_gated_tool_names_are_denied(tool_name):
    result = await gate_privileged_tools(
        pre_tool_use(tool_name, {"anything": "at all"}),
        "toolu_01AbCdEfGhIjKlMnOpQrStUv",
        None,
    )
    assert decision(result) == "deny", f"{tool_name!r} was not gated"
    assert "REQ-010" in result["hookSpecificOutput"]["permissionDecisionReason"]


@pytest.mark.parametrize(
    "tool_name",
    ["Read", "Grep", "Glob", "suspend_account", "publisher_profile", "TodoWrite"],
)
async def test_gate_does_not_over_block(tool_name):
    result = await gate_privileged_tools(
        pre_tool_use(tool_name, {}),
        "toolu_01AbCdEfGhIjKlMnOpQrStUv",
        None,
    )
    assert decision(result) is None


async def test_registering_a_real_tool_name_gates_it():
    """Phase 2 registers concrete tool names; the gate must pick them up."""
    assert not is_gated("post_to_channel")
    # WINDOWS #5: was `register_gated_tool` + `reset_gated_tools()` in a finally,
    # which cleared the WHOLE registry — including publish/guard.py's import-time
    # `publish_content_item` — for the rest of the pytest session. This scopes the
    # registration to the block and removes only what it added.
    with gates.temporarily_gated("post_to_channel"):
        assert is_gated("post_to_channel")
        result = await gate_privileged_tools(
            pre_tool_use("post_to_channel", {}),
            "toolu_01AbCdEfGhIjKlMnOpQrStUv",
            None,
        )
        assert decision(result) == "deny"
    assert not is_gated("post_to_channel")


async def test_a_scoped_registration_does_not_disarm_an_existing_one():
    """
    WINDOWS #5, the regression — and it must NOT be written against the
    production name, for a reason worth stating.

    The obvious version of this test asserts `publish_content_item` survives.
    That assertion cannot fail: `is_gated` falls back to `_GATE_RE`, which
    matches the `publish` token, so the production name stays gated even with a
    completely empty registry. Written that way the test passes whether the
    registry is cleared or not — which is exactly what a mutation run proved when
    the first draft of this test survived a deliberate `_registered.clear()`.

    THAT ALSO NARROWS WINDOWS #5 ITSELF, and the narrower truth is the useful
    one. `reset_gated_tools()` never did disarm `publish_content_item`; the
    pattern still covered it. What it disarms is any REGISTERED name the pattern
    does NOT match — a concrete Phase 5 tool called `share_item` or
    `post_to_channel`, registered precisely because the pattern cannot guess it.
    Those are the registrations that exist only in `_registered`, and those are
    the ones a session-wide clear silently drops.

    So the test uses such a name. `sentinel_tool` is gated by registration alone.
    """
    assert not is_gated("sentinel_tool"), "the pattern must not cover this name"
    gates.register_gated_tool("sentinel_tool")
    try:
        assert is_gated("sentinel_tool")

        with gates.temporarily_gated("some_other_tool"):
            assert is_gated("some_other_tool")
            assert is_gated("sentinel_tool"), (
                "entering a scoped registration dropped an existing one"
            )

        assert not is_gated("some_other_tool"), "the scoped name outlived its block"
        assert is_gated("sentinel_tool"), (
            "leaving the scope dropped a registration it did not add — the "
            "WINDOWS #5 defect, which cleared the whole registry on exit"
        )
    finally:
        # Remove only what this test added, practising what the fix preaches.
        gates._registered.discard("sentinel_tool")


async def test_approval_token_is_not_agent_supplied():
    """
    An approval that lives in `tool_input` would be forged by the agent on its
    first attempt. The token is a process-side contextvar the orchestrator sets;
    nothing the model emits can reach it.
    """
    forged = pre_tool_use(
        "publish",
        {"approved": True, "approval_token": "please", "_gsd_approval": "yes"},
    )
    result = await gate_privileged_tools(
        forged, "toolu_01AbCdEfGhIjKlMnOpQrStUv", None
    )
    assert decision(result) == "deny"

    # The real seam abstains rather than allowing: even an approved call is
    # still absent from the allowlist, so `dontAsk` denies it anyway. Phase 2
    # decides whether approval is upgraded to an explicit allow.
    with gates.approved_tool_call("publish"):
        result = await gate_privileged_tools(
            pre_tool_use("publish", {}), "toolu_01AbCdEfGhIjKlMnOpQrStUv", None
        )
    assert decision(result) is None

    # Scope ends with the block -- an approval must never outlive its call.
    result = await gate_privileged_tools(
        pre_tool_use("publish", {}), "toolu_01AbCdEfGhIjKlMnOpQrStUv", None
    )
    assert decision(result) == "deny"


# ---------------------------------------------------------------------------
# The options factory -- the single construction point
# ---------------------------------------------------------------------------


def test_options_are_dont_ask_read_only_and_budgeted():
    options = build_agent_options()

    assert options.permission_mode == PERMISSION_MODE == "dontAsk"
    assert options.allowed_tools == list(READ_ONLY_TOOLS)
    assert options.max_budget_usd == pytest.approx(settings.DEFAULT_MAX_BUDGET_USD)
    assert options.max_budget_usd > 0

    # REQ-031, structurally: no session may be resumed, continued or forked.
    assert options.resume is None
    assert options.continue_conversation is False
    assert options.fork_session is False
    assert options.session_id is None


def test_both_hooks_are_registered_on_every_build():
    options = build_agent_options()
    matchers = options.hooks["PreToolUse"]
    registered = [cb for m in matchers for cb in m.hooks]

    assert protect_invariants in registered, "REQ-008 hook missing from options"
    assert gate_privileged_tools in registered, "REQ-010 gate missing from options"

    invariants_matcher = next(
        m for m in matchers if protect_invariants in m.hooks
    ).matcher
    assert "Write" in invariants_matcher and "Edit" in invariants_matcher

    # The gate matches EVERY tool (matcher=None). It cannot enumerate names it
    # does not yet know, and a gate that only fires for names already listed
    # would be redundant with the allowlist it exists to backstop.
    gate_matcher = next(m for m in matchers if gate_privileged_tools in m.hooks).matcher
    assert gate_matcher is None


def test_no_write_capable_tool_is_ever_allowlisted():
    """
    Defense in depth. Hooks run before allowlists, so this is not the primary
    control -- it is what keeps REQ-008 true if a refactor ever drops the hook
    registration.
    """
    options = build_agent_options()
    for entry in options.allowed_tools:
        base = entry.split("(")[0].strip().lower()
        assert base not in FORBIDDEN_ALLOWLIST_TOOLS, entry


def test_invariants_path_is_absent_from_every_allowlist_including_glob_expansion():
    """REQ-008's second clause, checked against actual filesystem expansion."""
    options = build_agent_options(extra_allowed=["Read(config/*.py)", "Glob"])
    normalised_target = os.path.normcase(str(INVARIANTS_PATH))

    for entry in options.allowed_tools:
        assert "invariants" not in entry.lower(), entry

        argument = entry.partition("(")[2].rpartition(")")[0]
        if not argument:
            continue
        for pattern in argument.split(":"):
            pattern = pattern.strip().lstrip("./")
            if not pattern or ".." in pattern:
                continue
            expanded = {
                os.path.normcase(str(p.resolve()))
                for p in pathlib.Path(REPO_ROOT).glob(pattern)
            }
            assert normalised_target not in expanded, (
                f"allowlist entry {entry!r} expands to cover {INVARIANTS_PATH}"
            )


@pytest.mark.parametrize(
    "bad_extra",
    [
        "Write",
        "Edit",
        "Write(config/**)",
        "Edit(*)",
        "NotebookEdit",
        "Bash",
        "Bash(rm:*)",
        "publish",
        "spend",
        "delete",
        "mcp__tiktok__publish_video",
        "Read(config/invariants.yaml)",
        "*",
        "",
    ],
)
def test_factory_refuses_dangerous_allowlist_entries(bad_extra):
    with pytest.raises(AllowlistViolation):
        build_agent_options(extra_allowed=[bad_extra])


def test_factory_accepts_a_benign_extra():
    options = build_agent_options(extra_allowed=["WebFetch"])
    assert "WebFetch" in options.allowed_tools
    assert options.allowed_tools[: len(READ_ONLY_TOOLS)] == list(READ_ONLY_TOOLS)


def test_output_schema_becomes_a_json_schema_output_format():
    schema = {"type": "object", "properties": {"headline": {"type": "string"}}}
    options = build_agent_options(output_schema=schema)
    assert options.output_format == {"type": "json_schema", "schema": schema}

    assert build_agent_options().output_format is None


def test_budget_override_and_refusal_of_a_nonsense_budget():
    assert build_agent_options(max_budget_usd=0.25).max_budget_usd == pytest.approx(0.25)
    for bad in (0, -1, -0.01):
        with pytest.raises(ValueError):
            build_agent_options(max_budget_usd=bad)


# ---------------------------------------------------------------------------
# REQ-008, population 2: the BUILD HARNESS
# ---------------------------------------------------------------------------
#
# Everything above governs the agents this system RUNS. 06-SECURITY found the
# other population: Claude Code sessions developing this repo, whose permissions
# come from `.claude/settings.json` -- which had no rule at all, and it was a
# development session that actually edited `config/invariants.yaml` in Phase 6.
# Not a broken control; a headline sentence ("read-only to agents") broader than
# the enforcement beneath it. REQ-008's text now names both populations and this
# is population 2's witness, so the rule cannot be quietly dropped.


WRITE_CAPABLE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")


def _harness_deny_rules() -> list[str]:
    import json

    settings_path = REPO_ROOT / ".claude" / "settings.json"
    assert settings_path.exists(), (
        "the build harness has no settings.json, so it carries no deny rule "
        "and REQ-008's second population is unenforced"
    )
    document = json.loads(settings_path.read_text(encoding="utf-8"))
    return list(document.get("permissions", {}).get("deny", []))


def test_the_build_harness_may_write_the_invariants_file():
    """
    AMENDED 2026-09-23, operator: "i want to give you access to
    config/invariants.yaml so i dont have to keep editing it".

    This test used to assert the opposite -- four deny rules, one per
    write-capable tool -- and it is inverted rather than deleted so the change
    is legible instead of looking like a rule that fell out.

    THE ARGUMENT FOR THE CHANGE. REQ-008's two populations carry very different
    risk. The build harness is a supervised session: every edit it makes lands
    in a diff a human reads before it is committed, and the friction the rule
    bought was real -- the operator hand-edited YAML to flip cadence flags, and
    four governance changes sat uncommitted for a week because nothing in the
    session could touch the file.

    WHAT REPLACED IT, because the permission WAS the control and the control
    had to go somewhere: `tests/test_governance_baseline.py` pins every breaker
    value -- the spend cap, REQ-006's 0.80 posterior bar, the evidence
    thresholds, the exploration floor -- so changing one is a deliberate,
    committed act rather than an easy one. Cadence flags are deliberately NOT
    pinned; they are the friction this removed.

    The population the invariant was actually written about is unchanged. See
    the test below.
    """
    rules = _harness_deny_rules()
    relative = INVARIANTS_PATH.relative_to(REPO_ROOT).as_posix()
    for tool in WRITE_CAPABLE_TOOLS:
        assert f"{tool}({relative})" not in rules, (
            f"`.claude/settings.json` still denies {tool} on {relative}. The "
            f"2026-09-23 amendment removed those rules; a stale one means the "
            f"session cannot edit the file it is now supposed to maintain."
        )


def test_the_agents_this_system_runs_are_still_denied_the_file():
    """
    THE HALF THAT DID NOT CHANGE, and the reason the amendment above is not a
    loosening of REQ-008 but a narrowing of it to the population it meant.

    An unattended agent on a schedule is the case the invariant was written
    for, and the maintainer agent makes it concrete: `spend.refused` is one of
    the health findings it will read, and the shortest fix for it is to raise
    the cap. That path stays closed, two layers deep in code -- a `PreToolUse`
    hook with path canonicalisation, plus `_validate_extra` refusing any
    allowlist entry containing "invariants" -- and every test above this line
    still asserts it.
    """
    relative = INVARIANTS_PATH.relative_to(REPO_ROOT).as_posix()
    assert (REPO_ROOT / relative).exists(), (
        f"{relative} does not exist, so the hook protects nothing"
    )
    from agents import options

    assert any("invariants" in marker for marker in options._INVARIANTS_MARKERS), (
        "the runtime-agent guard no longer names the invariants file"
    )


# ---------------------------------------------------------------------------
# REQ-028's third clause -- the graduation bar is unreachable by any agent
# ---------------------------------------------------------------------------
#
# REQ-028 requires that the graduation criteria be "read from code/config and
# not reachable by any agent". That is REQ-008's shape applied to a new
# governed surface, and the correct implementation of it was to add NOTHING:
# `autonomy_graduation` lives inside `config/invariants.yaml`, which the hook
# above and `.claude/settings.json`'s deny rules ALREADY refuse to every agent
# and every development session.
#
# So the two tests below are the proof, not the mechanism. The first passes
# without a single line of new hook code -- which is the point, and is why it
# is worth writing rather than assuming: "the existing guard covers the new
# block" is a claim about path canonicalisation, and this file exists because
# claims about path canonicalisation are the ones that turn out to be wrong.
# The second closes the other half, since a threshold denied at the WRITE layer
# but handed to an agent-facing tool at the READ layer is a bar an agent can
# still learn, echo and reason about how to clear.


@pytest.mark.parametrize("tool_name", ["Write", "Edit", "MultiEdit"])
async def test_the_graduation_bar_is_denied_by_the_existing_invariants_hook(tool_name):
    """
    REQ-028's "unreachable by any agent", discharged by REUSE.

    A realistic payload: an agent raising its own promotion bar so its channels
    graduate sooner. That is the exact threat T-07-06 names -- the thing being
    graded setting the pass mark -- and it is denied by the same hook that
    protects the spend cap, with no per-key logic anywhere.
    """
    result = await protect_invariants(
        pre_tool_use(
            tool_name,
            {
                "file_path": "config/invariants.yaml",
                "old_string": "  min_cycles: null",
                "new_string": "  min_cycles: 1",
                "content": "autonomy_graduation:\n  min_cycles: 1\n",
            },
        ),
        "toolu_01AbCdEfGhIjKlMnOpQrStUv",
        None,
    )
    assert decision(result) == "deny"
    assert "REQ-008" in result["hookSpecificOutput"]["permissionDecisionReason"]


def test_the_graduation_bar_actually_lives_in_the_file_the_hook_protects():
    """
    Non-vacuity for the test above, and it is the assertion that does the work.

    The hook denies a PATH; it knows nothing about YAML keys. If a later plan
    moved the graduation thresholds into `config/graduation.yaml`, or into a
    Python constant, every denial test above would still pass while the bar sat
    somewhere an agent can write. This is what ties REQ-028's clause to REQ-008's
    enforcement rather than leaving them adjacent.
    """
    text = INVARIANTS_PATH.read_text(encoding="utf-8")
    assert "autonomy_graduation:" in text, (
        "the graduation bar is not in the file the hook protects; REQ-028's "
        "'unreachable by any agent' is no longer discharged by REQ-008's "
        "existing enforcement"
    )
    for key in ("min_cycles", "pass_rate_threshold", "approval_rate_threshold"):
        assert key in text, f"{key} is not in {INVARIANTS_PATH.name}"

    # And nothing hardcodes a bar in the module that APPLIES it -- a default in
    # `ops/graduation.py` would be a threshold sitting inside code an agent can
    # propose edits to, which is the whole failure the invariants layer exists
    # to prevent. Checked by AST rather than by grepping for the key names,
    # which appear legitimately all over that module's prose and attribute
    # reads; only a real assignment is an offence.
    tree = ast.parse(
        (REPO_ROOT / "ops" / "graduation.py").read_text(encoding="utf-8")
    )
    bar_names = {"min_cycles", "pass_rate_threshold", "approval_rate_threshold"}
    assigned = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        else:
            continue
        for target in targets:
            if isinstance(target, ast.Name) and target.id in bar_names:
                assigned.append(f"{target.id} (line {node.lineno})")

    assert not assigned, (
        "ops/graduation.py assigns " + ", ".join(assigned) + " -- the bar must "
        "come from config/invariants.yaml, not from the module that applies it"
    )


def test_the_graduation_bar_is_read_from_exactly_one_module():
    """
    The READ half of "unreachable by any agent", asserted structurally.

    REQ-008's own discipline (`test_invariants_path_is_absent_from_every_
    allowlist_including_glob_expansion`) is a scan, not a review, and this is the
    same instrument pointed at the new surface: walk every module's AST and
    assert `get_autonomy_graduation_thresholds` is referenced only by
    `config/settings.py` (which defines it) and `ops/graduation.py` (which
    applies it).

    Why the read path matters when the write path is already denied. An agent
    that cannot EDIT the bar but can READ it -- through a dashboard route it can
    fetch, or a tool that returns settings -- knows exactly what it has to
    produce to graduate itself. That is a weaker breach than writing the file
    and it is still the thing being graded learning the pass mark.

    A future legitimate caller (a scheduled sweep, a CLI command) should be
    added to `permitted` DELIBERATELY, with the same question asked: is this
    surface reachable by an agent? Making that an explicit edit is the entire
    value of this test.
    """
    # `ops/validate_invariants.py` added 2026-09-19, having answered the
    # question this test exists to force. It is an operator CLI that calls every
    # governance getter to report whether it RESOLVES and returns the right
    # type -- it never writes, and it is not reachable from an agent's tool
    # permissions. It also does not print this particular value: the getter is
    # in that module's `_VALUE_WITHHELD`, so the bar an agent would be graded
    # against does not appear in the output even for the operator, who reads it
    # from the governance file instead.
    permitted = {
        "config/settings.py",
        "ops/graduation.py",
        "ops/validate_invariants.py",
    }
    offenders = []

    for path in sorted(REPO_ROOT.rglob("*.py")):
        relative = path.relative_to(REPO_ROOT).as_posix()
        if relative.startswith((".venv/", "tests/", ".claude/", ".planning/")):
            continue
        if relative in permitted:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            name = None
            if isinstance(node, ast.Name):
                name = node.id
            elif isinstance(node, ast.Attribute):
                name = node.attr
            elif isinstance(node, ast.alias):
                name = node.name.rsplit(".", 1)[-1]
            if name == "get_autonomy_graduation_thresholds":
                offenders.append(f"{relative}:{getattr(node, 'lineno', '?')}")

    assert not offenders, (
        "the graduation bar is read outside config/settings.py and "
        "ops/graduation.py: " + "; ".join(offenders) + ". Each new reader is a "
        "surface on which the thresholds could become reachable to an agent -- "
        "add it to `permitted` only after answering that question."
    )
