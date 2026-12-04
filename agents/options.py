"""
The ONLY place `ClaudeAgentOptions` is constructed.

Same chokepoint philosophy as `db/client.py` (D-05), for the same reason: a
guarantee that has to be re-stated at every call site is a guarantee that will
eventually be forgotten at one of them. Everything REQ-008/009/010/031 promise
about how agents run is a property of this one function, and a static tripwire
in tests/test_permission_discipline.py keeps it the only construction point.

What this function guarantees, unconditionally, on every build
---------------------------------------------------------------
  permission_mode="dontAsk"   REQ-010. Anything not allowlisted is DENIED, and
                              `can_use_tool` is never called -- so a headless
                              agent can never stall waiting on a callback nobody
                              is there to answer. `default` would stall;
                              `bypassPermissions` would disable the hooks' whole
                              reason for existing. Neither is reachable from
                              here, because this function does not take a
                              permission-mode argument at all.

  hooks                       REQ-008 invariants guard + REQ-010 gate, both
                              registered every time. Not optional, not a
                              parameter.

  max_budget_usd              REQ-009, always set. A per-query ceiling is the
                              only thing standing between a looping agent and
                              the spend cap, and a cap you can forget to pass is
                              not a cap -- hence a settings-backed default
                              rather than `None`.

  no session continuity       REQ-031. `resume`, `continue_conversation` and
                              `fork_session` are pinned off. There is no
                              parameter to turn them on: a genuine within-stage
                              follow-up should use one `ClaudeSDKClient` session
                              held open inside the stage, not a session id
                              retrieved from somewhere that outlived it.

  allowlist                   Read/Grep/Glob only. No write-capable tool, ever;
                              no gated name, ever; nothing naming the invariants
                              file, ever. Hooks already deny those, so this is
                              defense in depth -- specifically against a future
                              refactor that drops a hook registration.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Sequence

from claude_agent_sdk import ClaudeAgentOptions, HookMatcher

from config import settings
from ops.cli_path import resolve_cli_path
from tools.hooks.gates import gate_privileged_tools, is_gated
from tools.hooks.invariants_guard import INVARIANTS_PATH, protect_invariants
from tools.hooks.path_confinement import make_read_confinement

# REQ-010. Named as a constant so the static tripwire can assert this is the
# only permission-mode literal in production code.
PERMISSION_MODE = "dontAsk"

# The baseline allowlist. Read-only by construction: nothing here can change a
# byte on disk, spend a dollar, or reach the network.
READ_ONLY_TOOLS: tuple[str, ...] = ("Read", "Grep", "Glob")

# Tools that must never appear in any allowlist, for either of two reasons.
#
# WRITE-CAPABLE. `Bash` is here because `echo >> config/invariants.yaml` is a
# write to the invariants file that no Write/Edit-shaped hook would ever see --
# the shell is a hole straight through the file guard.
#
# DELEGATION (`task`, `agent`, `subagent`). 05-REVIEW WR-07. These are the tools
# by which a parent agent invokes a subagent, and `agents/roster.py`'s own
# docstring says that mechanism is "the literal shape CLAUDE.md's cost rule
# forbids": open-ended, model-decided, multi-turn control flow, and under
# `permission_mode="dontAsk"` an allowlisted tool is AUTO-APPROVED and never
# reaches the permission callback at all. That docstring also claimed the
# refusal already existed -- "options.py already refuses any gated
# (publish/spend/delete) or write-capable name in ANY allowlist for ANY caller"
# -- and it did not: `is_gated` covers publish/spend/delete, this set covered
# writes, and neither named the delegation tool. `AgentSpec(extra_allowed=
# ("Task",))` passed `_validate_extra` cleanly. It no longer does.
#
# Named rather than derived because the SDK does not export the list, and it
# carries BOTH spellings on purpose: Claude Code calls it `Task`, the Agent SDK
# calls it `Agent`, and a set that knew only the one this codebase happens to
# run under would stop covering the other after a transport change.
FORBIDDEN_ALLOWLIST_TOOLS: frozenset[str] = frozenset(
    {
        "write",
        "edit",
        "multiedit",
        "notebookedit",
        "bash",
        "bashoutput",
        "killshell",
        "execute",
        "run",
        "task",
        "agent",
        "subagent",
    }
)

#: The delegation subset of the set above, so the refusal can say WHICH rule was
#: broken. A caller told "Task allowlists a write-capable tool" would go looking
#: for the wrong bug, and the reason it is refused is the cost rule, not REQ-008.
DELEGATION_TOOLS: frozenset[str] = frozenset({"task", "agent", "subagent"})

# Matcher for the invariants hook. Broader than the Write|Edit pair the research
# names, because MultiEdit and NotebookEdit reach the same file through the same
# `file_path`/`notebook_path` keys.
INVARIANTS_MATCHER = "Write|Edit|MultiEdit|NotebookEdit"

# INC-0008: the read tools in READ_ONLY_TOOLS, path-confined by a hook.
# D-0119: the hook is registered with matcher=None (every tool) and decides by
# tool name AND input inside `path_confinement._classify`, so a file-reading
# tool cannot escape because a matcher string did not spell its name. This
# constant is kept only as documentation of the tools that are allowlisted.
READ_MATCHER = None

_TOOL_NAME_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_.-]*)")

_INVARIANTS_MARKERS = ("invariants.yaml", "invariants.yml", "invariants")


class AllowlistViolation(ValueError):
    """
    An `extra_allowed` entry would have widened the allowlist past what REQ-008
    and REQ-010 permit.

    Raised rather than silently filtered: a caller that asked for `Write` and got
    options without it would go looking for the bug in the wrong place, and a
    caller that asked for it deliberately needs to be told no, loudly.
    """


def _validate_extra(entry: Any) -> str:
    if not isinstance(entry, str) or not entry.strip():
        raise AllowlistViolation(
            f"allowlist entry must be a non-empty string, got {entry!r}"
        )
    entry = entry.strip()

    match = _TOOL_NAME_RE.match(entry)
    if match is None:
        # Covers "*", "mcp__*", and anything else whose tool name cannot be
        # determined. An allowlist entry nobody can statically read is an
        # allowlist entry nobody can statically audit.
        raise AllowlistViolation(
            f"allowlist entry {entry!r} has no readable tool name. Wildcard "
            f"entries are refused: an entry that cannot be audited statically "
            f"cannot be shown to exclude Write, Edit or the invariants file."
        )

    base = match.group(1)
    if base.lower() in DELEGATION_TOOLS:
        raise AllowlistViolation(
            f"{entry!r} allowlists the subagent DELEGATION tool. That is "
            f"open-ended, model-decided, multi-turn control flow -- the shape "
            f"CLAUDE.md's cost rule forbids, where cost scales with post volume "
            f"x 15 rather than with post volume. Under permission_mode="
            f"{PERMISSION_MODE!r} an allowlisted tool is auto-approved and never "
            f"reaches the permission callback, so this would not even be a "
            f"decision anybody saw. The roster is typed Python records invoked "
            f"as bounded functions; see agents/roster.py."
        )
    if base.lower() in FORBIDDEN_ALLOWLIST_TOOLS:
        raise AllowlistViolation(
            f"{entry!r} allowlists a write-capable tool. REQ-008 keeps the "
            f"invariants file out of every write allowlist; the PreToolUse hook "
            f"would still deny the file itself, but allowlisting Write/Edit/Bash "
            f"removes the second layer that keeps REQ-008 true if the hook "
            f"registration is ever dropped by a refactor."
        )

    if is_gated(base) or is_gated(entry):
        raise AllowlistViolation(
            f"{entry!r} allowlists a gated tool. REQ-010: publish, spend and "
            f"delete are hook-gated and must be absent from every allowlist, "
            f"because an allowlisted tool is auto-approved and never reaches the "
            f"permission callback."
        )

    lowered = entry.lower().replace("\\", "/")
    if any(marker in lowered for marker in _INVARIANTS_MARKERS):
        raise AllowlistViolation(
            f"{entry!r} names the invariants file. REQ-008 requires the path to "
            f"be absent from every allowlist, including glob expansions. Code "
            f"reads it through config/settings.py; no agent needs it."
        )

    if str(INVARIANTS_PATH).lower().replace("\\", "/") in lowered:
        raise AllowlistViolation(f"{entry!r} names the invariants file")

    return entry


def build_agent_options(
    *,
    output_schema: dict[str, Any] | None = None,
    max_budget_usd: float | None = None,
    extra_allowed: Iterable[str] = (),
    cwd: str | None = None,
    system_prompt: str | None = None,
    model: str | None = None,
    readable_images: Iterable[str] = (),
) -> ClaudeAgentOptions:
    """
    Build the one legal shape of `ClaudeAgentOptions` for this system.

    `readable_images` (D-0119): absolute paths of image files THIS call's Read
    may open in addition to the project allowlist -- the vision QA gates hand
    the model one image, often a resized copy in a fresh temp folder. Exact
    files only, Read only; `make_read_confinement` refuses anything that is not
    an existing image at construction. Every other caller (the maintainer, the
    reply agent, the cascade) passes nothing and gets the plain hook.

    Deliberately absent parameters: `permission_mode`, `hooks`, `resume`,
    `continue_conversation`, `fork_session`, `can_use_tool`. Each of those is a
    governance guarantee, and a guarantee with an override parameter is a
    default. If a future phase genuinely needs one, it changes this file -- where
    the change is reviewable -- rather than passing a keyword at a call site.
    """
    extras: Sequence[str] = [_validate_extra(e) for e in extra_allowed]

    allowed_tools = list(READ_ONLY_TOOLS) + [
        e for e in extras if e not in READ_ONLY_TOOLS
    ]

    budget = (
        float(settings.DEFAULT_MAX_BUDGET_USD)
        if max_budget_usd is None
        else float(max_budget_usd)
    )
    if budget <= 0:
        raise ValueError(
            f"max_budget_usd must be positive, got {budget!r}. A zero or negative "
            f"per-query budget is not 'no limit' and not 'no spend' -- it is an "
            f"unusable value that would fail at the CLI boundary instead of here."
        )

    output_format = (
        None
        if output_schema is None
        else {"type": "json_schema", "schema": output_schema}
    )

    # Every argument below is passed as an explicit keyword, never as a
    # `**kwargs` splat. That is not style: a dict-splat construction hides
    # `permission_mode` from static analysis, so the tripwire in
    # tests/test_permission_discipline.py could no longer prove that dontAsk is
    # the only mode this codebase ever sets. A guarantee that cannot be checked
    # statically is a guarantee that decays without anyone noticing.
    #
    # The optional arguments are passed unconditionally rather than being added
    # to a dict when present -- each one's SDK default is None, so passing None
    # is exactly equivalent, and it keeps the call site a complete, readable
    # statement of what an agent in this system is configured with.
    return ClaudeAgentOptions(
        allowed_tools=allowed_tools,
        permission_mode=PERMISSION_MODE,
        max_budget_usd=budget,
        # RESOLVED, never left to PATH (2026-09-11). The SDK finds the CLI on
        # PATH; `claude.exe` lives under the operator's profile, which is on the
        # OPERATOR's PATH and not on LocalSystem's -- so every generate stage
        # under the NSSM service died with CLINotFoundError while the identical
        # call from an interactive shell worked. `resolve_cli_path` looks where
        # the binary actually is rather than requiring the service to be told,
        # which is deviation 3's "no path in the service configuration" win
        # applied to an executable instead of a secret.
        cli_path=str(resolve_cli_path()),
        hooks={
            "PreToolUse": [
                HookMatcher(matcher=INVARIANTS_MATCHER, hooks=[protect_invariants]),
                # INC-0008 / D-0117: Read/Grep/Glob are allowlisted (auto-
                # approved), so WHERE they read is confined here, in code, to
                # non-secret project files. See tools/hooks/path_confinement.py.
                HookMatcher(
                    matcher=READ_MATCHER,
                    hooks=[make_read_confinement(tuple(readable_images))],
                ),
                # matcher=None -> every tool. The gate cannot enumerate names
                # that do not exist yet; filtering lives in `is_gated`.
                HookMatcher(matcher=None, hooks=[gate_privileged_tools]),
            ]
        },
        # REQ-031, pinned rather than merely omitted. Explicit falsey values
        # document the intent and make the static test's assertion meaningful:
        # "these are off" reads differently from "nobody set these".
        continue_conversation=False,
        resume=None,
        fork_session=False,
        session_id=None,
        output_format=output_format,
        cwd=cwd,
        system_prompt=system_prompt,
        model=model,
    )
