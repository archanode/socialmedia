"""
Read / Grep / Glob are confined to non-secret project files (INC-0008, D-0117,
corrected by D-0119).

`agents/options.py` allowlists Read, Grep and Glob for every agent -- the
maintainer and the comment-reply agent included -- and under
`permission_mode="dontAsk"` an allowlisted tool is auto-approved. Until
2026-12-04 nothing limited WHERE they read: a prompt-injected agent running as
LocalSystem could Read `C:\\ProgramData\\media-system\\...`, another user's
profile, or the Higgsfield `credentials.json`, and echo it into a reply.

This module is a `PreToolUse` hook registered for every agent at the single
construction site, with NO matcher (every tool call reaches it) so that a
file-reading tool cannot slip past because of how a matcher string is spelled.
It is the ENFORCEMENT, not advice: a refused call never reaches the tool.

THE RULE, as an allowlist (D-0119 made the folder part an allowlist too):
  * the resolved path (relative paths joined to the tool's cwd, then
    `os.path.realpath`, so `..`, symlinks and junctions are followed BEFORE the
    test) must lie inside the repository root;
  * its FIRST segment must be one of `READABLE_TOP_DIRS` (source, config, docs,
    tests), or it must be a single file at the repository root. Everything else
    -- `backups/` (ops/backup.py writes every public table there as .csv),
    `.planning/`, logs, exports, dumps -- is refused because it is not named,
    not because it is listed;
  * no path segment may be a denied directory (`DENIED_DIRS`, a second layer
    for data folders nested inside a readable folder);
  * a file must carry an allowed suffix (source, docs, config text; NOT .csv,
    which is the export format) and its name must not look like a secret (.env,
    credential, secret, token, key, pem, ...) unless it is Python or Markdown;
  * Grep over a directory applies that same file rule to EVERY file ripgrep
    could search beneath it (narrowed only by a simple `*.ext` glob), refuses
    any link or denied directory beneath it, and is refused at the repo root;
  * Glob/Grep patterns must be relative and free of `..`, drive letters and
    `~`; a Glob from the repo root must start with a readable folder.

Relative paths: they are joined to the `cwd` the CLI reports in the hook input
-- the same folder the tool itself resolves against -- so when the service
runs with a working folder that is not the repository, a relative path lands
outside it and is refused. When the hook input carries no cwd, relative paths
and root-less Grep/Glob are REFUSED rather than guessed against the repo root,
because the tool would resolve them against a folder the hook cannot see.

`make_read_confinement(readable_files)` returns a per-call variant that may
ALSO Read exactly the image files named at construction (the vision QA gates).
It grants nothing else: not Grep, not Glob, not the folder, not a sibling file.
"""

from __future__ import annotations

import fnmatch
import os
import pathlib
import re
from typing import Any, Awaitable, Callable, Iterable

__all__ = [
    "CONFINED_TOOLS",
    "GRANTABLE_IMAGE_SUFFIXES",
    "PathRefused",
    "READABLE_TOP_DIRS",
    "REPO_ROOT",
    "check_read_target",
    "confine_read_paths",
    "make_read_confinement",
]

REPO_ROOT = pathlib.Path(os.path.realpath(pathlib.Path(__file__).resolve().parents[2]))

#: Tools that read files, by name (compared case-insensitively). Any OTHER tool
#: whose input carries a path key is checked as a Read too -- see `_classify`.
CONFINED_TOOLS = frozenset({"Read", "Grep", "Glob", "NotebookRead", "LS"})
_CONFINED_LOWER = frozenset(t.lower() for t in CONFINED_TOOLS)

#: Writers are governed by the write allowlist / invariants hook and are refused
#: in every agent allowlist; they are not readers, so the read rule skips them.
_WRITE_TOOLS = frozenset({"write", "edit", "multiedit", "notebookedit"})

#: Input keys that name a file or folder, across the CLI's tools and common MCP
#: file servers. A tool carrying one of these is treated as a reader.
_PATH_KEYS = ("file_path", "notebook_path", "path", "filePath", "filename", "file",
              "directory", "dir", "root")

#: The only top-level folders agents may read. Named, not inferred (D-0119).
READABLE_TOP_DIRS = frozenset({
    "agents", "community", "config", "connectors", "dashboard", "db", "docs",
    "generation", "learning", "maintenance", "metrics", "notify", "ops",
    "orchestrator", "publish", "research", "sandbox", "site", "strategy",
    "tests", "tools", "vendor", "worker_scraper",
})

#: Second layer, for data folders nested inside a readable folder.
DENIED_DIRS = frozenset({
    ".git", ".venv", "venv", ".claude", "node_modules", "__pycache__",
    ".vercel", ".pytest_cache", "media-system", "logs", "log",
    ".planning", "backups", "backup", "exports", "export", "dumps", "dump",
    "data", "tmp", "temp", "output", "outputs", "personal", "pii",
})

ALLOWED_SUFFIXES = frozenset({
    ".py", ".md", ".txt", ".yaml", ".yml", ".toml", ".sql", ".html", ".j2",
    ".jinja", ".css", ".js", ".ini", ".cfg",
})

#: What `make_read_confinement` may grant: the formats the QA gates hand over.
GRANTABLE_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_NEVER_GRANT_DIRS = frozenset({
    "media-system", ".git", ".claude", ".ssh", ".config", "backups", ".planning",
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

#: A Grep glob this module can evaluate exactly: `*.ext`, `**/*.ext`,
#: `*.{a,b}`. Anything else narrows nothing -- every file must pass.
_SIMPLE_GLOB = re.compile(r"^(\*\*/)?\*\.(\{[A-Za-z0-9,]+\}|[A-Za-z0-9]+)$")

#: Grep over a directory walks it first; a tree larger than this is refused
#: rather than scanned, so the check cannot be used to stall the hook.
MAX_WALK_FILES = 20000


class PathRefused(PermissionError):
    """A read outside the non-secret project allowlist."""


def _is_remote(text: str) -> bool:
    return text.startswith(("\\\\", "//", "\\/", "/\\"))


def _resolve(raw: str, cwd: str | None) -> pathlib.Path:
    text = str(raw or "").strip()
    if not text:
        raise PathRefused("an empty path")
    if text.startswith("~"):
        raise PathRefused(f"{text!r}: home-relative paths are refused")
    if _is_remote(text):
        # Refused BEFORE realpath: resolving \\host\share makes Windows open an
        # SMB connection from the hook itself (and offer the machine's
        # credentials to that host).
        raise PathRefused(f"{text!r}: network and device paths are refused")
    candidate = pathlib.Path(text)
    if not candidate.is_absolute():
        if not cwd:
            raise PathRefused(
                f"{text!r} is relative and the call carries no working folder; "
                f"refused rather than guessed (INC-0008)"
            )
        candidate = pathlib.Path(cwd) / candidate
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
    parts = relative.parts
    if parts:
        top = parts[0].lower()
        is_root_file = len(parts) == 1 and not resolved.is_dir()
        if top not in READABLE_TOP_DIRS and not is_root_file:
            raise PathRefused(
                f"{raw!r} is inside {parts[0]!r}, which is not a folder agents may read"
            )
    return relative


def _check_file_name(path: pathlib.Path, raw: str) -> None:
    suffix = path.suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise PathRefused(f"{raw!r}: suffix {suffix or '(none)'!r} is not on the read allowlist")
    if suffix not in _SOURCE_SUFFIXES and _SECRET_NAME.search(path.name):
        raise PathRefused(f"{raw!r}: the file name looks like secret material")


def _check_file(path: pathlib.Path, raw: str) -> None:
    """The whole Read rule for one resolved file: folder, link, suffix, name."""
    if os.path.islink(path):
        raise PathRefused(f"{raw!r} is a link")
    _inside_repo(pathlib.Path(os.path.realpath(path)), raw)
    _check_file_name(path, raw)


def _glob_suffixes(glob: str | None) -> frozenset[str] | None:
    """Suffixes a simple Grep glob limits the search to; None = no narrowing."""
    if not glob:
        return None
    match = _SIMPLE_GLOB.match(str(glob).strip())
    if not match:
        return None
    body = match.group(2).strip("{}")
    return frozenset("." + ext.lower() for ext in body.split(",") if ext)


def _check_grep_tree(root: pathlib.Path, raw: str, glob: str | None) -> None:
    narrowed = _glob_suffixes(glob)
    seen = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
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
            if narrowed is not None and full.suffix.lower() not in narrowed:
                continue  # ripgrep would not open it under this glob
            try:
                _check_file(full, name)
            except PathRefused as exc:
                raise PathRefused(f"Grep over {raw!r} could read a refused file: {exc}") from None


def _check_glob_pattern(resolved: pathlib.Path, pattern: str) -> pathlib.Path:
    """A Glob from the repo root must start in a readable folder; return its root."""
    if resolved != REPO_ROOT:
        return resolved
    segments = [s for s in re.split(r"[\\/]", pattern) if s]
    if len(segments) <= 1 and "**" not in pattern:
        return resolved  # root files only; names, filtered by the root-file rule
    first = segments[0] if segments else ""
    if first.lower() not in READABLE_TOP_DIRS:
        raise PathRefused(
            f"Glob {pattern!r} from the repository root must start with a readable "
            f"folder ({', '.join(sorted(READABLE_TOP_DIRS))})"
        )
    return REPO_ROOT / first


def check_read_target(tool: str, tool_input: dict[str, Any], cwd: str | None = None) -> None:
    """Raise `PathRefused` unless this Read/Grep/Glob call stays in the allowlist."""
    tool_input = tool_input or {}
    kind = _classify(tool, tool_input)
    if kind is None:
        return

    if kind == "Read":
        raw = next((tool_input.get(k) for k in _PATH_KEYS if tool_input.get(k)), "")
        resolved = _resolve(raw, cwd)
        _inside_repo(resolved, raw)
        if resolved.is_dir():
            raise PathRefused(f"{raw!r} is a folder; name a file")
        _check_file(resolved, raw)
        return

    # Grep / Glob / LS: the search root, then the patterns.
    raw = next((tool_input.get(k) for k in _PATH_KEYS if tool_input.get(k)), None) or cwd
    if not raw:
        raise PathRefused(f"{kind} names no folder and the call carries no working folder")
    resolved = _resolve(raw, cwd)
    _inside_repo(resolved, raw)
    for key in ("pattern", "glob") if kind == "Glob" else ("glob",):
        value = tool_input.get(key)
        if value and _BAD_PATTERN.search(str(value)):
            raise PathRefused(f"{key} {value!r} escapes the search root")

    if resolved.is_file():
        _check_file(resolved, raw)
        return
    if kind == "Grep":
        if resolved == REPO_ROOT:
            raise PathRefused("Grep over the whole repository is refused; name a directory or file")
        _check_grep_tree(resolved, raw, tool_input.get("glob"))
        return
    # Glob / LS list NAMES only, but a data folder's names are still refused.
    root = _check_glob_pattern(resolved, str(tool_input.get("pattern") or "*"))
    if root != REPO_ROOT:
        _inside_repo(pathlib.Path(os.path.realpath(root)), str(root))
        seen = 0
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            for d in dirnames:
                if d.lower() in DENIED_DIRS or os.path.islink(pathlib.Path(dirpath) / d):
                    raise PathRefused(f"{kind} over {raw!r} would list {d!r}")
            seen += len(filenames)
            if seen > MAX_WALK_FILES:
                raise PathRefused(f"{kind} over {raw!r} covers too many files")


def _classify(tool: str, tool_input: dict[str, Any]) -> str | None:
    """Which rule a call falls under, or None when it reads no file."""
    name = str(tool or "").strip()
    lower = name.lower()
    if lower in _WRITE_TOOLS:
        return None
    if lower == "grep":
        return "Grep"
    if lower in ("glob", "ls"):
        return "Glob"
    if lower in _CONFINED_LOWER:
        return "Read"
    if any(tool_input.get(k) for k in _PATH_KEYS):
        # An unknown tool carrying a path (an MCP file server, a renamed
        # reader) is checked as a Read -- so a folder is refused outright.
        # Nothing here touches the filesystem before the rule has run.
        return "Read"
    return None


def _deny(input_data: dict[str, Any], reason: str) -> dict[str, Any]:
    return {
        "hookSpecificOutput": {
            "hookEventName": input_data.get("hook_event_name", "PreToolUse"),
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def _decide(input_data: dict[str, Any], granted: frozenset[pathlib.Path]) -> dict[str, Any]:
    tool = str(input_data.get("tool_name") or "")
    tool_input = input_data.get("tool_input") or {}
    try:
        if granted and tool.lower() == "read":
            raw = str(tool_input.get("file_path") or "")
            if raw and not _is_remote(raw) and pathlib.Path(raw).is_absolute():
                if pathlib.Path(os.path.realpath(str(raw))) in granted:
                    return {}
        check_read_target(tool, tool_input, input_data.get("cwd"))
    except PathRefused as exc:
        return _deny(input_data, str(exc))
    except Exception as exc:  # noqa: BLE001 -- fail CLOSED on anything odd
        return _deny(input_data, f"path check failed ({type(exc).__name__}); refused")
    return {}


async def confine_read_paths(
    input_data: dict[str, Any], tool_use_id: str | None, context: Any
) -> dict[str, Any]:
    """PreToolUse hook: deny file reads outside the allowlist. Every tool reaches it."""
    return _decide(input_data, frozenset())


def make_read_confinement(
    readable_files: Iterable[str | os.PathLike[str]] = (),
) -> Callable[[dict[str, Any], str | None, Any], Awaitable[dict[str, Any]]]:
    """
    The hook, plus Read of EXACTLY these image files and nothing else.

    For the vision QA gates, which hand the model one image (often a resized
    copy in a fresh temp folder) and ask it to Read it. Each entry must be an
    absolute path to an existing regular image file (`GRANTABLE_IMAGE_SUFFIXES`)
    whose name does not look like a secret; anything else raises `PathRefused`
    at construction, so a bad grant fails loudly in code rather than silently
    widening the hook. The grant is compared on `realpath`, applies to Read
    only, and covers neither the containing folder nor any other file.
    With no entries this returns `confine_read_paths` itself.
    """
    granted: set[pathlib.Path] = set()
    for entry in readable_files:
        path = pathlib.Path(os.fspath(entry))
        if _is_remote(str(entry)) or not path.is_absolute():
            raise PathRefused(f"grant {entry!r}: must be an absolute path")
        if os.path.islink(path) or not path.is_file():
            raise PathRefused(f"grant {entry!r}: must be an existing regular file")
        real = pathlib.Path(os.path.realpath(path))
        if real.suffix.lower() not in GRANTABLE_IMAGE_SUFFIXES:
            raise PathRefused(f"grant {entry!r}: only image files may be granted")
        # Not DENIED_DIRS: that set names `temp`, and the gates' copies live in
        # the OS temp folder. These are the places a grant must never reach.
        if _SECRET_NAME.search(real.name) or any(
            p.lower() in _NEVER_GRANT_DIRS for p in real.parts
        ):
            raise PathRefused(f"grant {entry!r}: refused location or name")
        granted.add(real)
    if not granted:
        return confine_read_paths
    frozen = frozenset(granted)

    async def confine_read_paths_with_grant(
        input_data: dict[str, Any], tool_use_id: str | None, context: Any
    ) -> dict[str, Any]:
        return _decide(input_data, frozen)

    confine_read_paths_with_grant.granted_files = frozen  # type: ignore[attr-defined]
    return confine_read_paths_with_grant
