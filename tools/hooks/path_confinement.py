"""
Read / Grep / Glob are confined to non-secret project files (INC-0008, D-0117).

`agents/options.py` allowlists Read, Grep and Glob for every agent -- the
maintainer and the comment-reply agent included -- and under
`permission_mode="dontAsk"` an allowlisted tool is auto-approved. Until
2026-12-04 nothing limited WHERE they read: a prompt-injected agent running as
LocalSystem could Read `C:\\ProgramData\\media-system\\...`, another user's
profile, or the Higgsfield `credentials.json`, and echo it into a reply.

This module is a `PreToolUse` hook registered for every agent at the single
construction site. It is the ENFORCEMENT, not advice: a refused call never
reaches the tool.

THE RULE, as an allowlist:
  * the resolved path (relative paths joined to the tool's cwd, then
    `os.path.realpath`, so `..`, symlinks and junctions are followed BEFORE the
    test) must lie inside the repository root;
  * no path segment may be a denied directory (.git, .venv, .claude,
    node_modules, ...);
  * a file must carry an allowed suffix (source, docs, config text) and its
    name must not look like a secret (.env, credential, secret, token, key,
    pem, ...) unless it is Python or Markdown source;
  * Grep over a directory is refused at the repo root and refused if any file
    beneath it fails the file rule (ripgrep would read its content);
  * Glob/Grep patterns must be relative and free of `..`, drive letters and `~`.

ProgramData, user profiles and every credential file are outside the repo or
fail the name rule, so each is refused by construction rather than by listing.
"""

from __future__ import annotations

import os
import pathlib
import re
from typing import Any

__all__ = [
    "CONFINED_TOOLS",
    "PathRefused",
    "REPO_ROOT",
    "check_read_target",
    "confine_read_paths",
]

REPO_ROOT = pathlib.Path(os.path.realpath(pathlib.Path(__file__).resolve().parents[2]))

CONFINED_TOOLS = frozenset({"Read", "Grep", "Glob"})

DENIED_DIRS = frozenset({
    ".git", ".venv", "venv", ".claude", "node_modules", "__pycache__",
    ".vercel", ".pytest_cache", "media-system", "logs",
})

ALLOWED_SUFFIXES = frozenset({
    ".py", ".md", ".txt", ".yaml", ".yml", ".toml", ".sql", ".html", ".j2",
    ".jinja", ".css", ".js", ".ini", ".cfg", ".csv",
})

#: Names that look like secret material. Matched case-insensitively on the
#: file NAME. Python/Markdown are exempt: `ops/secrets.py` is code, not a secret.
_SECRET_NAME = re.compile(
    r"(^\.env|^\.netrc$|^\.pgpass$|credential|secret|token|passw|apikey|api_key|"
    r"private|id_rsa|id_ed25519|\.pem$|\.key$|\.pfx$|\.p12$|\.kdbx$|\.crt$)",
    re.IGNORECASE,
)
_SOURCE_SUFFIXES = frozenset({".py", ".md"})

_BAD_PATTERN = re.compile(r"(^[\\/])|(^~)|(^[A-Za-z]:)|(\.\.)|(^\\\\)")

#: Grep over a directory walks it first; a tree larger than this is refused
#: rather than scanned, so the check cannot be used to stall the hook.
MAX_WALK_FILES = 20000


class PathRefused(PermissionError):
    """A read outside the non-secret project allowlist."""


def _resolve(raw: str, cwd: str | None) -> pathlib.Path:
    text = str(raw or "").strip()
    if not text:
        raise PathRefused("an empty path")
    if text.startswith("~"):
        raise PathRefused(f"{text!r}: home-relative paths are refused")
    candidate = pathlib.Path(text)
    if not candidate.is_absolute():
        base = pathlib.Path(cwd) if cwd else REPO_ROOT
        candidate = base / candidate
    return pathlib.Path(os.path.realpath(candidate))


def _inside_repo(resolved: pathlib.Path, raw: str) -> pathlib.PurePath:
    try:
        relative = resolved.relative_to(REPO_ROOT)
    except ValueError:
        raise PathRefused(
            f"{raw!r} resolves to {resolved}, outside the project. Agents read "
            f"non-secret project files only (INC-0008)."
        ) from None
    for part in relative.parts:
        if part.lower() in DENIED_DIRS:
            raise PathRefused(f"{raw!r} is inside {part!r}, which agents may not read")
    return relative


def _check_file_name(path: pathlib.Path, raw: str) -> None:
    suffix = path.suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise PathRefused(f"{raw!r}: suffix {suffix or '(none)'!r} is not on the read allowlist")
    if suffix not in _SOURCE_SUFFIXES and _SECRET_NAME.search(path.name):
        raise PathRefused(f"{raw!r}: the file name looks like secret material")


def check_read_target(tool: str, tool_input: dict[str, Any], cwd: str | None = None) -> None:
    """Raise `PathRefused` unless this Read/Grep/Glob call stays in the allowlist."""
    if tool not in CONFINED_TOOLS:
        return
    tool_input = tool_input or {}

    if tool == "Read":
        raw = tool_input.get("file_path") or tool_input.get("path") or ""
        resolved = _resolve(raw, cwd)
        _inside_repo(resolved, raw)
        _check_file_name(resolved, raw)
        return

    # Grep / Glob: the search root, then the patterns.
    raw = tool_input.get("path") or cwd or str(REPO_ROOT)
    resolved = _resolve(raw, cwd)
    _inside_repo(resolved, raw)
    for key in ("pattern", "glob") if tool == "Glob" else ("glob",):
        value = tool_input.get(key)
        if value and _BAD_PATTERN.search(str(value)):
            raise PathRefused(f"{key} {value!r} escapes the search root")

    if resolved.is_file():
        _check_file_name(resolved, raw)
        return
    if tool == "Grep":
        if resolved == REPO_ROOT:
            raise PathRefused("Grep over the whole repository is refused; name a directory or file")
        seen = 0
        for dirpath, dirnames, filenames in os.walk(resolved, followlinks=False):
            # Bytecode caches hold no secrets and ripgrep skips binaries; prune.
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            for d in dirnames:
                full = pathlib.Path(dirpath) / d
                if d.lower() in DENIED_DIRS or os.path.islink(full):
                    raise PathRefused(f"Grep over {raw!r} would enter {d!r}")
            for name in filenames:
                seen += 1
                if seen > MAX_WALK_FILES:
                    raise PathRefused(f"Grep over {raw!r} covers too many files")
                full = pathlib.Path(dirpath) / name
                if os.path.islink(full):
                    raise PathRefused(f"Grep over {raw!r} would follow a link ({name})")
                # Media and other non-text files are not secrets; a file whose
                # NAME looks like secret material is, whatever its suffix.
                if full.suffix.lower() not in _SOURCE_SUFFIXES and _SECRET_NAME.search(name):
                    raise PathRefused(
                        f"Grep over {raw!r} would read {name!r}, which looks like secret material"
                    )


async def confine_read_paths(
    input_data: dict[str, Any], tool_use_id: str | None, context: Any
) -> dict[str, Any]:
    """PreToolUse hook: deny Read/Grep/Glob outside the allowlist."""
    tool = str(input_data.get("tool_name") or "")
    if tool not in CONFINED_TOOLS:
        return {}
    try:
        check_read_target(tool, input_data.get("tool_input") or {}, input_data.get("cwd"))
    except PathRefused as exc:
        reason = str(exc)
    except Exception as exc:  # noqa: BLE001 -- fail CLOSED on anything odd
        reason = f"path check failed ({type(exc).__name__}); refused"
    else:
        return {}
    return {
        "hookSpecificOutput": {
            "hookEventName": input_data.get("hook_event_name", "PreToolUse"),
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }
