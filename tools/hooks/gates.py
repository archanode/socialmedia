"""
REQ-010: publish / spend / delete are hook-gated, never allowlisted.

The requirement's two clauses protect against two different failures, and both
are needed:

  * "hook-gated" -- the denial must come from a `PreToolUse` hook, because hooks
    are the only step evaluated before allow rules.
  * "not allowlisted" -- an allowlisted tool is auto-approved and never reaches
    the `canUseTool` callback, so a gate written as a callback would be silently
    skipped for precisely the tools someone allowlisted by mistake.

This module implements the first clause. `agents/options.py` enforces the second
by refusing to build options whose allowlist contains a gated name.

Phase 1 has no live publish, spend or delete tools, so the gate is deny-all for
these names. That is not a placeholder -- it is the correct end state for a
phase that ships fakes only, and it means the gate is already load-bearing
before the first real tool exists rather than being retrofitted around one.

Matching by token, not by substring
-----------------------------------
`is_gated` matches a gated word at a token boundary, so `mcp__tiktok__publish_video`
is gated but `suspend_account` (which contains "spend") is not. Substring
matching would have gated `suspend_account`; that errs safe, but a gate that
fires on unrelated tools is a gate people route around. Phase 2 registers its
concrete tool names via `register_gated_tool` rather than relying on the pattern
to guess them.
"""

from __future__ import annotations

import contextlib
import re
from contextvars import ContextVar
from typing import Any, Iterator

# The vocabulary from REQ-010. Frozen: this is the requirement's own list, and
# widening it is a decision, not a convenience. Concrete Phase 2 tool names go
# through `register_gated_tool` instead.
GATED_TOOL_NAMES: frozenset[str] = frozenset({"publish", "spend", "delete"})

_registered: set[str] = set()

_GATE_RE = re.compile(
    r"(?:^|[^a-z])(" + "|".join(sorted(GATED_TOOL_NAMES)) + r")(?:[^a-z]|$)"
)

# Per-call approvals, set by ORCHESTRATOR code -- never by anything the model
# emits. An approval carried in `tool_input` would be forged by the agent on its
# first attempt, which is why nothing in this module reads the tool input. A
# ContextVar also scopes the approval to the task that set it, so a concurrent
# stage cannot ride on another stage's approval.
_approved: ContextVar[frozenset[str]] = ContextVar(
    "gsd_gate_approvals", default=frozenset()
)

DENY_REASON_TEMPLATE = (
    "{tool!r} is gated (REQ-010): publish, spend and delete tools are denied at "
    "the PreToolUse hook layer and are deliberately absent from every allowlist, "
    "because an allowlisted tool is auto-approved and never reaches the "
    "permission callback. Phase 1 ships no live publish/spend/delete tools, so "
    "this gate is deny-all."
)


def is_gated(tool_name: str) -> bool:
    """True if this tool name falls under the REQ-010 gate."""
    if not tool_name or not isinstance(tool_name, str):
        return False
    lowered = tool_name.lower()
    if lowered in _registered:
        return True
    return bool(_GATE_RE.search(lowered))


def register_gated_tool(*tool_names: str) -> None:
    """Register a concrete tool name as gated (Phase 2 and later)."""
    for name in tool_names:
        _registered.add(name.lower())


def reset_gated_tools() -> None:
    """
    Drop EVERY registration, including production's. Test-support only.

    ⚠ WINDOWS #5. This is a blunt instrument and it has already been misused. A
    test that registered one name and called this in its `finally` also dropped
    `publish/guard.py`'s import-time `publish_content_item` registration — for
    the REST OF THE PYTEST SESSION, because the registry is module-global and
    imports happen once. Later in-process gate assertions then ran against a
    disarmed registry, quietly rather than loudly.

    That is the worst shape a test-support helper can have: it makes OTHER tests
    wrong, silently, at a distance, and the further away the victim the less
    likely anyone connects it back.

    Prefer `temporarily_gated()` below, which cannot do this. Use this only to
    reset to a genuinely empty registry, and only when nothing else in the
    session depends on the production registrations.
    """
    _registered.clear()


@contextlib.contextmanager
def temporarily_gated(*tool_names: str) -> Iterator[None]:
    """
    Register names for the duration of the block, then remove EXACTLY those.

    The safe counterpart to `reset_gated_tools()`. Registrations that were
    already present — production's included — are untouched on the way in and
    still present on the way out, so a test can no longer disarm the gate for
    everything that runs after it.

    Idempotent about names already registered: it removes only what it added, so
    nesting or overlapping with a production registration cannot delete one.
    """
    added = {n.lower() for n in tool_names} - _registered
    _registered.update(added)
    try:
        yield
    finally:
        _registered.difference_update(added)


@contextlib.contextmanager
def approved_tool_call(*tool_names: str) -> Iterator[None]:
    """
    Grant a scoped, orchestrator-side approval for specific tool names.

    The gate ABSTAINS for an approved name -- it does not allow it. The name is
    still absent from the allowlist, and `dontAsk` denies anything not
    allowlisted, so approval alone cannot get a call through. Whether an
    approval should be upgraded to an explicit `"allow"` decision is a Phase 2
    question that needs a real tool and a real human-approval path behind it;
    deciding it now would be inventing a control with nothing to control.
    """
    token = _approved.set(_approved.get() | {n.lower() for n in tool_names})
    try:
        yield
    finally:
        _approved.reset(token)


async def gate_privileged_tools(
    input_data: dict[str, Any],
    tool_use_id: str | None,
    context: Any,
) -> dict[str, Any]:
    """
    PreToolUse hook. Denies any gated tool without a scoped approval.

    Registered with `matcher=None` (every tool) rather than a name regex: the
    gate cannot enumerate tool names that do not exist yet, and a matcher listing
    only names already known would leave `mcp__*` tools from a future MCP server
    unmatched. Filtering happens in `is_gated`, where it can be tested directly.
    """
    tool_name = input_data.get("tool_name", "")
    if not is_gated(tool_name):
        return {}
    if tool_name.lower() in _approved.get():
        return {}

    return {
        "hookSpecificOutput": {
            "hookEventName": input_data.get("hook_event_name", "PreToolUse"),
            "permissionDecision": "deny",
            "permissionDecisionReason": DENY_REASON_TEMPLATE.format(tool=tool_name),
        }
    }
