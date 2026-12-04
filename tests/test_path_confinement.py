"""
INC-0008 / D-0117: Read, Grep and Glob are confined, in code, to non-secret
project files -- for every agent built by `agents/options.py`, which includes
the maintainer and the comment-reply agent.

Pure filesystem checks; no database, no network, no model call.
"""

from __future__ import annotations

import asyncio
import os

import pytest

from agents.options import build_agent_options
from tools.hooks.path_confinement import (
    REPO_ROOT,
    PathRefused,
    check_read_target,
    confine_read_paths,
)

CWD = str(REPO_ROOT)


@pytest.mark.parametrize("path", [
    r"C:\ProgramData\media-system\db.secret",
    "C:/ProgramData/media-system/anything.txt",
    r"C:\Users\someone\.config\higgsfield\credentials.json",
    r"C:\Users\Default\NTUSER.DAT",
    r"\\server\share\x.py",
    "~/.ssh/id_rsa",
    "../../../../ProgramData/media-system/x.yaml",
    "agents/../../outside.py",
    ".git/config",
    ".venv/Lib/site-packages/x.py",
    ".claude/settings.local.json",
    ".env",
    "config/.env.local",
    "credentials.json",
    "connectors/token_cache.json",
    "ops/service_secret.yaml",
    "keys/server.pem",
    "anything.key",
    "image.png",
])
def test_read_outside_the_allowlist_is_refused(path):
    with pytest.raises(PathRefused):
        check_read_target("Read", {"file_path": path}, CWD)


@pytest.mark.parametrize("path", [
    "agents/options.py", "community/replies.py", "docs/SKILL_ROUTING.md",
    "config/assets/ginrummysuper.yaml", str(REPO_ROOT / "maintenance" / "guard.py"),
    "ops/secrets.py",  # code ABOUT secrets, not a secret
])
def test_project_source_is_readable(path):
    check_read_target("Read", {"file_path": path}, CWD)


def test_relative_path_is_resolved_against_the_tool_cwd():
    # From inside agents/, "../.git/config" is the repo's .git -- refused.
    with pytest.raises(PathRefused):
        check_read_target("Read", {"file_path": "../.git/config"}, str(REPO_ROOT / "agents"))
    # And a cwd outside the repo makes a bare name resolve outside too.
    with pytest.raises(PathRefused):
        check_read_target("Read", {"file_path": "options.py"}, os.environ.get("TEMP", "C:/"))


def test_a_linked_path_is_followed_before_the_test(tmp_path):
    """A symlink inside the repo pointing outside it is refused."""
    outside = tmp_path / "secret.txt"
    outside.write_text("x", encoding="utf-8")
    link_dir = REPO_ROOT / "tests" / "_tmp_inc0008_links"
    link_dir.mkdir(exist_ok=True)
    link = link_dir / "looks_harmless.txt"
    try:
        try:
            os.symlink(outside, link)
        except (OSError, NotImplementedError):
            pytest.skip("symlink creation needs Developer Mode or elevation here")
        with pytest.raises(PathRefused):
            check_read_target("Read", {"file_path": str(link)}, CWD)
        with pytest.raises(PathRefused):
            check_read_target("Grep", {"path": str(link_dir), "pattern": "x"}, CWD)
    finally:
        if link.is_symlink() or link.exists():
            link.unlink()
        link_dir.rmdir()


@pytest.mark.parametrize("tool_input", [
    {"pattern": "x", "path": "C:/ProgramData"},
    {"pattern": "x", "path": r"C:\Users"},
    {"pattern": "x", "path": "~"},
    {"pattern": "x", "path": "../.."},
    {"pattern": "x", "path": ".git"},
    {"pattern": "x"},  # whole-repo Grep would read untracked .env files
    {"pattern": "x", "path": "agents", "glob": "../../**/*"},
])
def test_grep_outside_the_allowlist_is_refused(tool_input):
    with pytest.raises(PathRefused):
        check_read_target("Grep", tool_input, CWD)


@pytest.mark.parametrize("tool_input", [
    {"pattern": "C:/ProgramData/**/*"},
    {"pattern": "../../**/*"},
    {"pattern": "~/**/*.json"},
    {"pattern": "**/*", "path": "C:/Users"},
    {"pattern": "**/*", "path": ".claude"},
])
def test_glob_outside_the_allowlist_is_refused(tool_input):
    with pytest.raises(PathRefused):
        check_read_target("Glob", tool_input, CWD)


def test_grep_and_glob_inside_the_project_are_allowed():
    check_read_target("Grep", {"pattern": "def ", "path": "agents"}, CWD)
    check_read_target("Glob", {"pattern": "**/*.py", "path": "community"}, CWD)


def test_the_hook_denies_and_allows():
    deny = asyncio.run(confine_read_paths(
        {"tool_name": "Read", "tool_input": {"file_path": "C:/ProgramData/x.txt"},
         "cwd": CWD, "hook_event_name": "PreToolUse"}, None, None))
    assert deny["hookSpecificOutput"]["permissionDecision"] == "deny"
    allow = asyncio.run(confine_read_paths(
        {"tool_name": "Read", "tool_input": {"file_path": "agents/options.py"}, "cwd": CWD},
        None, None))
    assert allow == {}
    other = asyncio.run(confine_read_paths({"tool_name": "WebSearch", "tool_input": {}}, None, None))
    assert other == {}


def test_the_hook_fails_closed_on_malformed_input():
    out = asyncio.run(confine_read_paths(
        {"tool_name": "Read", "tool_input": {"file_path": None}, "cwd": CWD}, None, None))
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_every_agent_built_here_carries_the_confinement_hook():
    options = build_agent_options()
    registered = [cb for m in options.hooks["PreToolUse"] for cb in m.hooks]
    assert confine_read_paths in registered
    matcher = next(m for m in options.hooks["PreToolUse"] if confine_read_paths in m.hooks)
    for tool in ("Read", "Grep", "Glob"):
        assert tool in matcher.matcher.split("|")
