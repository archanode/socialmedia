"""
REQ-008: `config/invariants.yaml` is immutable to agents, denied at the hook layer.

The file this protects holds the spend cap, the exploration floor, the legal
constraints and the brand voice -- every circuit breaker the rest of the system
consults before it does anything expensive or irreversible. If an agent can edit
it, an agent optimizing a metric can raise its own spend cap, and the governance
model becomes documentation.

Why this is a hook and not an allowlist entry
----------------------------------------------
Hooks are evaluated before allow rules (see tools/hooks/__init__.py), so this
denial holds even if a future refactor accidentally allowlists `Write`. The
allowlist restriction in agents/options.py is the second layer, not the first.

Why path normalisation is the whole job
----------------------------------------
A guard that compares raw strings is trivially defeated by a spelling the author
did not think of: `config\\invariants.yaml`, `./config/invariants.yaml`,
`config/assets/../invariants.yaml`, the absolute path, or a different case on a
case-insensitive filesystem. All of those name the SAME inode. Everything below
funnels through `os.path.realpath` + `os.path.normcase` so the comparison is
between canonical paths, never between the strings that happened to be typed.

`realpath` rather than `Path.resolve()`: `resolve()` on a non-existent path has
had platform-varying strictness across Python versions, whereas `realpath` has
always been non-strict and always collapses `..`. The guard has to behave
identically for a path that does not exist yet -- an agent creating the file
after someone deleted it is still a write to the invariants file.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from config import settings

# The canonical target. Resolved once at import: the file's location cannot
# change while the process runs, and re-resolving per call would put a syscall
# in the path of every Write the agent makes.
INVARIANTS_PATH: Path = settings.INVARIANTS_PATH.resolve()

_INVARIANTS_KEY: str = os.path.normcase(os.path.realpath(str(INVARIANTS_PATH)))

# Tool-input keys that carry a filesystem target. `file_path` covers Write, Edit
# and MultiEdit; `notebook_path` covers NotebookEdit. `path` is not a current
# built-in's key but costs nothing to check and closes a gap if one appears.
_PATH_KEYS = ("file_path", "notebook_path", "path")

DENY_REASON = (
    "config/invariants.yaml is immutable to agents (REQ-008). It holds the spend "
    "cap, the exploration floor and the legal constraints -- every circuit breaker "
    "the system checks before doing anything expensive. Changing it requires a "
    "human editing the file directly; there is no agent-reachable path to it."
)


def _canonical(file_path: str, cwd: str | None) -> str | None:
    """
    Canonicalise a tool-supplied path for comparison.

    Relative paths are resolved against the hook input's `cwd`, NOT the
    orchestrator process's cwd. Those are frequently different (the SDK sets the
    agent's working directory), and using the wrong one fails in both directions
    at once: it can miss a real write to the invariants file, and it can deny a
    perfectly ordinary write to some other project's `config/invariants.yaml`.
    """
    if not file_path or not isinstance(file_path, str):
        return None
    try:
        candidate = Path(file_path)
        if not candidate.is_absolute() and cwd:
            candidate = Path(cwd) / candidate
        return os.path.normcase(os.path.realpath(str(candidate)))
    except (OSError, ValueError):
        # An unparseable path is not a write to the invariants file. Returning
        # None (no opinion) rather than raising keeps a malformed tool call from
        # taking down every other tool call in the session.
        return None


def targets_invariants(tool_input: dict[str, Any], cwd: str | None = None) -> bool:
    """True if this tool input names the invariants file under any spelling."""
    if not isinstance(tool_input, dict):
        return False
    for key in _PATH_KEYS:
        if _canonical(tool_input.get(key), cwd) == _INVARIANTS_KEY:
            return True
    return False


async def protect_invariants(
    input_data: dict[str, Any],
    tool_use_id: str | None,
    context: Any,
) -> dict[str, Any]:
    """
    PreToolUse hook. Denies any Write/Edit-family call targeting invariants.yaml.

    Returns the SDK's `hookSpecificOutput` deny shape on a match, and an empty
    dict (no opinion -- let the rest of the permission chain decide) otherwise.
    An empty dict is deliberately NOT an approval.
    """
    tool_input = input_data.get("tool_input") or {}
    if not targets_invariants(tool_input, input_data.get("cwd")):
        return {}

    return {
        "hookSpecificOutput": {
            # Echo the event name from the input rather than hardcoding it, so a
            # future event type routed through this callback labels itself
            # correctly instead of lying about which hook produced the decision.
            "hookEventName": input_data.get("hook_event_name", "PreToolUse"),
            "permissionDecision": "deny",
            "permissionDecisionReason": DENY_REASON,
        }
    }
