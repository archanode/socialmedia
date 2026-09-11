"""
Resolving `claude.exe` for a process that may be LocalSystem.

WHY THIS IS TESTED AT ALL. On 2026-09-11 every `generate` stage under the NSSM
service died with `CLINotFoundError` while the identical call from an
interactive shell succeeded seconds later. The SDK looks on PATH; the CLI lives
under the operator's profile, which is on the operator's PATH and not on
LocalSystem's. The bug was invisible from any developer shell, which is exactly
the class of bug this file has to hold still.
"""

from __future__ import annotations

import pytest

from ops.cli_path import (
    CLI_PATH_ENV,
    ClaudeCliNotFound,
    resolve_cli_path,
)


def test_the_override_wins_over_everything_else(tmp_path, monkeypatch):
    """An operator can always force a build, whatever is on PATH."""
    forced = tmp_path / "claude.exe"
    forced.write_bytes(b"stub")
    monkeypatch.setenv(CLI_PATH_ENV, str(forced))
    assert resolve_cli_path() == forced


def test_an_override_pointing_at_nothing_is_refused_by_name(monkeypatch):
    """
    Refused rather than silently falling back to PATH. An operator who set the
    variable meant it, and quietly using a different binary than the one they
    named is how the wrong build gets debugged for an afternoon.
    """
    monkeypatch.setenv(CLI_PATH_ENV, r"C:\nope\claude.exe")
    with pytest.raises(ClaudeCliNotFound) as excinfo:
        resolve_cli_path()
    assert "nope" in str(excinfo.value)


@pytest.mark.parametrize("suffix", (".cmd", ".bat", ".ps1"))
def test_a_shim_is_refused_and_the_message_says_which(tmp_path, monkeypatch, suffix):
    """
    `npm i -g @anthropic-ai/claude-code` produces `claude.cmd`, which the SDK
    refuses to run on Windows. Handing one over would turn a clear "not found"
    into a confusing "refused to run" deep inside the SDK.
    """
    shim = tmp_path / f"claude{suffix}"
    shim.write_text("@echo off", encoding="utf-8")
    monkeypatch.setenv(CLI_PATH_ENV, str(shim))
    with pytest.raises(ClaudeCliNotFound) as excinfo:
        resolve_cli_path()
    assert "shim" in str(excinfo.value).lower()


def test_a_directory_is_not_a_cli(tmp_path, monkeypatch):
    monkeypatch.setenv(CLI_PATH_ENV, str(tmp_path))
    with pytest.raises(ClaudeCliNotFound):
        resolve_cli_path()


def test_it_resolves_on_this_machine(monkeypatch):
    """
    The live check. Not a mock: the whole failure was that the real filesystem
    disagreed with the assumption, and a fully mocked resolver would have
    passed on 2026-09-11 while production was down.
    """
    monkeypatch.delenv(CLI_PATH_ENV, raising=False)
    found = resolve_cli_path()
    assert found.is_file()
    assert found.suffix.lower() == ".exe"


def test_the_profile_sweep_does_not_expand_the_services_own_profile():
    """
    The specific trap. Under LocalSystem `%USERPROFILE%` resolves to SYSTEM's
    profile, which is the one place the CLI is guaranteed NOT to be -- so the
    patterns must glob across `C:\\Users\\*` rather than expand a variable.
    """
    from ops import cli_path

    for pattern in cli_path._USER_PROFILE_PATTERNS:
        assert "*" in pattern, pattern
        assert "%" not in pattern and "~" not in pattern, pattern


def test_machine_paths_are_checked_before_user_profiles():
    """
    Order matters: a machine-wide install is the one every account can see, so
    it should win over an arbitrary user's copy when both exist.
    """
    from ops import cli_path

    source = cli_path.resolve_cli_path.__doc__ or ""
    assert source  # the ordering is documented where it is implemented
    body = cli_path.__dict__
    assert "_MACHINE_PATHS" in body and "_USER_PROFILE_PATTERNS" in body
    import inspect

    code = inspect.getsource(cli_path.resolve_cli_path)
    assert code.index("_MACHINE_PATHS") < code.index("_USER_PROFILE_PATTERNS")


def test_the_options_chokepoint_sets_cli_path():
    """
    The resolver is worthless if the one construction site does not use it.
    Asserted on a built object, not on the source text.
    """
    from agents.options import build_agent_options

    options = build_agent_options()
    assert options.cli_path
    assert str(options.cli_path).lower().endswith(".exe")
