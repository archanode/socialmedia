"""
INC-0008 / D-0117, corrected by D-0119: Read, Grep and Glob are confined, in
code, to non-secret project files -- for every agent built by
`agents/options.py`, which includes the maintainer and the comment-reply agent.

Every test runs against a MADE-UP repository tree under pytest's temp folder
(`fake_repo` points `path_confinement.REPO_ROOT` at it). No real project file,
backup, secret or log is opened. No database, no network, no model call; runs
under `MEDIA_TESTS_OFFLINE=1` (see tests/_offline_guard.py).
"""

from __future__ import annotations

import asyncio
import os
import pathlib

import pytest

from tools.hooks import path_confinement as pc
from tools.hooks.path_confinement import (
    PathRefused,
    check_read_target,
    confine_read_paths,
    make_read_confinement,
)

#: The made-up tree. Content is filler; only names and folders matter.
FAKE_FILES = (
    "CLAUDE.md",
    "pyproject.toml",
    "agents/options.py",
    "agents/roster.py",
    "community/replies.py",
    "config/assets/brand.yaml",
    "docs/GUIDE.md",
    "ops/secrets.py",
    "maintenance/guard.py",
    "backups/2026-12-01/public_table.csv",
    "backups/2026-12-01/notes.md",
    ".planning/STATE.md",
    "logs/service.txt",
    "exports/people.md",
    "scratch/notes.py",
    "research/data/handles.md",
)


@pytest.fixture()
def fake_repo(tmp_path, monkeypatch):
    root = pathlib.Path(os.path.realpath(tmp_path / "repo"))
    for rel in FAKE_FILES:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("made-up\n", encoding="utf-8")
    monkeypatch.setattr(pc, "REPO_ROOT", root)
    return root


def _read(path, cwd):
    check_read_target("Read", {"file_path": str(path)}, str(cwd))


# ---------------------------------------------------------------- Read ----

@pytest.mark.parametrize("path", [
    r"C:\ProgramData\media-system\db.secret",
    "C:/ProgramData/media-system/anything.txt",
    r"C:\Users\someone\.config\higgsfield\credentials.json",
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
def test_read_outside_the_allowlist_is_refused(fake_repo, path):
    with pytest.raises(PathRefused):
        _read(path, fake_repo)


@pytest.mark.parametrize("path", [
    "agents/options.py", "community/replies.py", "docs/GUIDE.md",
    "config/assets/brand.yaml", "maintenance/guard.py", "CLAUDE.md", "pyproject.toml",
    "ops/secrets.py",  # code ABOUT secrets, not a secret
])
def test_project_source_is_readable(fake_repo, path):
    _read(path, fake_repo)
    _read(fake_repo / path, fake_repo)  # absolute form too


@pytest.mark.parametrize("path", [
    "backups/2026-12-01/public_table.csv",   # ops/backup.py's export format
    "backups/2026-12-01/notes.md",           # allowed suffix, data folder
    ".planning/STATE.md",
    "logs/service.txt",
    "exports/people.md",
    "scratch/notes.py",                      # an UNNAMED folder: refused by default
    "research/data/handles.md",              # data folder nested in a readable one
    "config/assets/brand.csv",               # .csv anywhere
])
def test_data_folders_and_csv_are_refused(fake_repo, path):
    with pytest.raises(PathRefused):
        _read(path, fake_repo)


@pytest.mark.parametrize("tool,tool_input", [
    ("Grep", {"pattern": "x", "path": "backups"}),
    ("Grep", {"pattern": "x", "path": "backups/2026-12-01/public_table.csv"}),
    ("Grep", {"pattern": "x", "path": ".planning"}),
    ("Grep", {"pattern": "x", "path": "research/data"}),
    ("Glob", {"pattern": "**/*", "path": "backups"}),
    ("Glob", {"pattern": "backups/**/*.csv"}),
    ("Glob", {"pattern": "**/*.csv"}),
    ("Glob", {"pattern": ".planning/*.md"}),
    ("Glob", {"pattern": "*.md", "path": "logs"}),
])
def test_data_folders_are_refused_to_grep_and_glob(fake_repo, tool, tool_input):
    with pytest.raises(PathRefused):
        check_read_target(tool, tool_input, str(fake_repo))


def test_relative_paths_follow_the_reported_cwd_and_are_refused_without_one(fake_repo, tmp_path):
    # From inside agents/, "../.git/config" is the repo's .git -- refused.
    with pytest.raises(PathRefused):
        _read("../.git/config", fake_repo / "agents")
    # A service working folder that is NOT the repo makes a relative path land
    # outside it: refused, never re-based onto the repo.
    elsewhere = tmp_path / "service-cwd"
    elsewhere.mkdir()
    with pytest.raises(PathRefused):
        _read("agents/options.py", elsewhere)
    # No cwd in the hook input: refused rather than guessed.
    with pytest.raises(PathRefused):
        check_read_target("Read", {"file_path": "agents/options.py"}, None)
    with pytest.raises(PathRefused):
        check_read_target("Grep", {"pattern": "x", "path": "agents"}, None)
    with pytest.raises(PathRefused):
        check_read_target("Glob", {"pattern": "*.py"}, None)


# ---------------------------------------------------------------- Grep ----

def test_grep_refuses_a_folder_holding_a_refused_suffix(fake_repo):
    (fake_repo / "agents" / "report.csv").write_text("a,b\n", encoding="utf-8")
    with pytest.raises(PathRefused):
        check_read_target("Grep", {"pattern": "x", "path": "agents"}, str(fake_repo))
    # A non-simple glob narrows nothing: still refused.
    with pytest.raises(PathRefused):
        check_read_target("Grep", {"pattern": "x", "path": "agents", "glob": "r*"}, str(fake_repo))
    # A simple glob ripgrep would honour excludes the .csv: allowed.
    check_read_target("Grep", {"pattern": "x", "path": "agents", "glob": "*.py"}, str(fake_repo))
    check_read_target("Grep", {"pattern": "x", "path": "agents", "glob": "**/*.{py,md}"}, str(fake_repo))


def test_grep_refuses_a_data_folder_under_the_searched_folder(fake_repo):
    nested = fake_repo / "community" / "backups"
    nested.mkdir()
    (nested / "dump.md").write_text("made-up\n", encoding="utf-8")
    with pytest.raises(PathRefused):
        check_read_target("Grep", {"pattern": "x", "path": "community"}, str(fake_repo))
    with pytest.raises(PathRefused):
        check_read_target("Glob", {"pattern": "**/*.md", "path": "community"}, str(fake_repo))


def test_grep_refuses_a_secret_named_file_under_the_searched_folder(fake_repo):
    (fake_repo / "agents" / "service_token.yaml").write_text("x: 1\n", encoding="utf-8")
    with pytest.raises(PathRefused):
        check_read_target("Grep", {"pattern": "x", "path": "agents"}, str(fake_repo))


def test_a_linked_path_is_followed_before_the_test(fake_repo, tmp_path):
    """A symlink inside the (made-up) repo pointing outside it is refused."""
    outside = tmp_path / "outside.txt"
    outside.write_text("x", encoding="utf-8")
    link = fake_repo / "docs" / "looks_harmless.txt"
    try:
        os.symlink(outside, link)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation needs Developer Mode or elevation here")
    with pytest.raises(PathRefused):
        _read(link, fake_repo)
    with pytest.raises(PathRefused):
        check_read_target("Grep", {"path": "docs", "pattern": "x"}, str(fake_repo))


@pytest.mark.parametrize("tool_input", [
    {"pattern": "x", "path": "C:/ProgramData"},
    {"pattern": "x", "path": r"C:\Users"},
    {"pattern": "x", "path": "~"},
    {"pattern": "x", "path": "../.."},
    {"pattern": "x", "path": ".git"},
    {"pattern": "x"},  # whole-repo Grep
    {"pattern": "x", "path": "agents", "glob": "../../**/*"},
])
def test_grep_outside_the_allowlist_is_refused(fake_repo, tool_input):
    with pytest.raises(PathRefused):
        check_read_target("Grep", tool_input, str(fake_repo))


@pytest.mark.parametrize("tool_input", [
    {"pattern": "C:/ProgramData/**/*"},
    {"pattern": "../../**/*"},
    {"pattern": "~/**/*.json"},
    {"pattern": "**/*", "path": "C:/Users"},
    {"pattern": "**/*", "path": ".claude"},
])
def test_glob_outside_the_allowlist_is_refused(fake_repo, tool_input):
    with pytest.raises(PathRefused):
        check_read_target("Glob", tool_input, str(fake_repo))


def test_grep_and_glob_inside_the_project_are_allowed(fake_repo):
    check_read_target("Grep", {"pattern": "def ", "path": "agents"}, str(fake_repo))
    check_read_target("Glob", {"pattern": "**/*.py", "path": "community"}, str(fake_repo))
    check_read_target("Glob", {"pattern": "agents/**/*.py"}, str(fake_repo))
    check_read_target("Glob", {"pattern": "*.md"}, str(fake_repo))


# ------------------------------------------------------------ the hook ----

def _hook(tool, tool_input, cwd, hook=confine_read_paths):
    return asyncio.run(hook(
        {"tool_name": tool, "tool_input": tool_input, "cwd": str(cwd),
         "hook_event_name": "PreToolUse"}, None, None))


def _denied(out):
    return out.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"


def test_the_hook_denies_and_allows(fake_repo):
    assert _denied(_hook("Read", {"file_path": "C:/ProgramData/x.txt"}, fake_repo))
    assert _hook("Read", {"file_path": "agents/options.py"}, fake_repo) == {}
    assert _hook("WebSearch", {"query": "x"}, fake_repo) == {}


def test_the_hook_fails_closed_on_malformed_input(fake_repo):
    assert _denied(_hook("Read", {"file_path": None}, fake_repo))


@pytest.mark.parametrize("tool,tool_input", [
    ("NotebookRead", {"notebook_path": "C:/ProgramData/media-system/x.ipynb"}),
    ("read", {"file_path": "C:/ProgramData/media-system/x.txt"}),       # case
    ("LS", {"path": "C:/ProgramData/media-system"}),
    ("mcp__fs__read_file", {"path": "C:/ProgramData/media-system/x.txt"}),
    ("mcp__fs__read_text_file", {"file_path": "backups/2026-12-01/public_table.csv"}),
    ("SomeFutureReader", {"filePath": ".planning/STATE.md"}),
])
def test_no_reader_escapes_because_of_its_name(fake_repo, tool, tool_input):
    """D-0119: the hook has no matcher; the decision is made on name AND input."""
    assert _denied(_hook(tool, tool_input, fake_repo))


@pytest.fixture()
def built(monkeypatch):
    """build_agent_options without globbing C:\\Users for the CLI."""
    import agents.options as options

    monkeypatch.setattr(options, "resolve_cli_path", lambda: pathlib.Path("claude.exe"))
    return options.build_agent_options


def _confinement_matcher(options):
    from tools.hooks.gates import gate_privileged_tools
    from tools.hooks.invariants_guard import protect_invariants

    for m in options.hooks["PreToolUse"]:
        if gate_privileged_tools in m.hooks or protect_invariants in m.hooks:
            continue
        return m
    raise AssertionError("no read-confinement hook registered")


def test_every_agent_built_here_carries_the_confinement_hook_on_every_tool(built):
    matcher = _confinement_matcher(built())
    assert matcher.matcher is None, "a matcher string can miss a reader; None reaches every tool"
    assert matcher.hooks == [confine_read_paths]


# ------------------------------------------------- the vision-gate grant ----

@pytest.fixture()
def images(tmp_path):
    folder = tmp_path / "qa-inspect-x"
    folder.mkdir()
    granted = folder / "inspect-a.jpg"
    sibling = folder / "inspect-b.jpg"
    for p in (granted, sibling):
        p.write_bytes(b"\xff\xd8made-up\xff\xd9")
    return granted, sibling


def test_the_grant_opens_exactly_one_image_and_nothing_else(fake_repo, images):
    granted, sibling = images
    hook = make_read_confinement([str(granted)])
    assert _hook("Read", {"file_path": str(granted)}, fake_repo, hook) == {}
    assert _denied(_hook("Read", {"file_path": str(sibling)}, fake_repo, hook))
    assert _denied(_hook("Grep", {"pattern": "x", "path": str(granted.parent)}, fake_repo, hook))
    assert _denied(_hook("Glob", {"pattern": "*", "path": str(granted.parent)}, fake_repo, hook))
    assert _denied(_hook("Read", {"file_path": granted.name}, granted.parent, hook))  # relative
    assert _denied(_hook("Read", {"file_path": "C:/ProgramData/media-system/x.txt"}, fake_repo, hook))
    # The project rules still hold under a grant.
    assert _denied(_hook("Read", {"file_path": "backups/2026-12-01/public_table.csv"}, fake_repo, hook))
    assert _hook("Read", {"file_path": "agents/options.py"}, fake_repo, hook) == {}


def test_without_a_grant_the_image_is_refused(fake_repo, images):
    granted, _ = images
    assert _denied(_hook("Read", {"file_path": str(granted)}, fake_repo))


@pytest.mark.parametrize("bad", ["relative.jpg", "missing"])
def test_a_bad_grant_fails_at_construction(tmp_path, bad):
    target = bad if bad == "relative.jpg" else str(tmp_path / "missing.jpg")
    with pytest.raises(PathRefused):
        make_read_confinement([target])


def test_only_images_can_be_granted(tmp_path):
    text = tmp_path / "notes.txt"
    text.write_text("made-up", encoding="utf-8")
    with pytest.raises(PathRefused):
        make_read_confinement([str(text)])
    secretish = tmp_path / "token.png"
    secretish.write_bytes(b"x")
    with pytest.raises(PathRefused):
        make_read_confinement([str(secretish)])


def test_the_grant_reaches_only_the_call_that_asked(built, fake_repo, images):
    granted, _ = images
    plain = _confinement_matcher(built()).hooks[0]
    assert plain is confine_read_paths  # maintainer, reply agent, cascade: nothing extra
    assert _denied(_hook("Read", {"file_path": str(granted)}, fake_repo, plain))
    gated = _confinement_matcher(built(readable_images=(str(granted),))).hooks[0]
    assert gated is not confine_read_paths
    assert gated.granted_files == frozenset({pathlib.Path(os.path.realpath(granted))})
    assert _hook("Read", {"file_path": str(granted)}, fake_repo, gated) == {}


@pytest.mark.parametrize("module,func", [
    ("generation.qa_gates", "_default_classifier"),
    ("sandbox.gates", "_default_judge"),
])
def test_the_vision_gates_grant_exactly_the_image_they_pass(monkeypatch, images, module, func):
    import importlib

    from orchestrator import agent_stage

    granted, _ = images
    seen = {}

    def fake_call(prompt, schema, **kwargs):
        seen.update(kwargs, prompt=prompt)
        return "verdict"

    monkeypatch.setattr(agent_stage, "run_structured_call", fake_call)
    target = getattr(importlib.import_module(module), func)
    assert target(granted, prompt="p", schema=object) == "verdict"
    assert seen["readable_images"] == (str(granted.resolve()),)
    assert str(granted) in seen["prompt"]
