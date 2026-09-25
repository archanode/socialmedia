"""
The restart command an alert prints has to be one this machine can run.

THE BUG THIS FILE EXISTS FOR, 2026-09-25. `orchestrator.stale_build` fired
correctly -- the orchestrator really was running a `qa_gates` whose duplicate
detector could not tell two puzzle cards apart -- and told the operator to run:

    nssm restart MediaSystemOrchestrator

`nssm.exe` is at `C:\\nssm\\nssm-2.24\\win64\\nssm.exe` on this machine and has
never been on PATH. The operator ran it and got "The term 'nssm' is not
recognized". So the one instruction the alert gives had never worked, on the
alert whose whole job is to get a stale build restarted.

An alert that fires correctly and then prescribes a command that errors is how
a real instruction gets learned as noise. That is the same alert-fatigue
failure D-43 guards against, reached through the remedy rather than the cadence,
which is why this is tested rather than just fixed.
"""

from __future__ import annotations

import pathlib

from ops import health, service_control
from ops.service_control import (
    NSSM_PATH_ENV,
    ORCHESTRATOR_SERVICE,
    resolve_nssm,
    restart_command,
)

HEALTH_SOURCE = pathlib.Path(health.__file__)


# ---------------------------------------------------------------------------
# The instruction itself
# ---------------------------------------------------------------------------


def test_no_alert_tells_the_operator_to_run_a_bare_nssm():
    """
    Asserted on the SOURCE, like `tests/test_conftest_guard_ordering.py`.

    A behavioural test would need the database state that makes each finding
    fire, and would quietly stop covering a THIRD call site the day somebody
    adds one. The property is "this string is not in this file", so it is
    checked that way.
    """
    source = HEALTH_SOURCE.read_text(encoding="utf-8")
    offenders = [
        line.strip()
        for line in source.splitlines()
        if "nssm restart" in line or "nssm.exe restart" in line
    ]
    assert not offenders, (
        "a health finding hard-codes an nssm command instead of calling "
        f"`_restart_hint()`: {offenders}"
    )


def test_the_resolved_command_names_a_file_that_exists():
    """
    Not a unit test -- a statement about this machine, which is the only thing
    that decides whether the operator's copy-paste works tonight.
    """
    command = restart_command()
    assert ORCHESTRATOR_SERVICE in command
    if command.startswith("Restart-Service"):
        # The no-nssm fallback is legitimate; nothing to check on disk.
        return
    binary = command.split(" restart ")[0].strip('"')
    assert pathlib.Path(binary).is_file(), binary


def test_the_health_hint_is_the_resolved_command():
    assert health._restart_hint() == restart_command()


# ---------------------------------------------------------------------------
# Resolution order
# ---------------------------------------------------------------------------


def test_an_override_wins(monkeypatch, tmp_path):
    """An operator can always force it -- `cli_path`'s first rule."""
    fake = tmp_path / "nssm.exe"
    fake.write_bytes(b"not really nssm")
    monkeypatch.setenv(NSSM_PATH_ENV, str(fake))
    assert resolve_nssm() == fake


def test_an_override_pointing_at_nothing_is_ignored_not_trusted(monkeypatch,
                                                                tmp_path):
    """
    A dangling override falls through to discovery rather than being handed
    back. Printing a path that does not exist is the bug this module fixes.
    """
    monkeypatch.setenv(NSSM_PATH_ENV, str(tmp_path / "does-not-exist.exe"))
    found = resolve_nssm()
    assert found is None or found.is_file()


def test_without_nssm_it_falls_back_to_a_command_windows_always_has(monkeypatch):
    """
    None, never a raise, and never a guess.

    `Restart-Service` is built into Windows and needs no nssm, so an operator
    on a machine where nssm was never unpacked still gets something runnable.
    """
    monkeypatch.delenv(NSSM_PATH_ENV, raising=False)
    monkeypatch.setattr(service_control.shutil, "which", lambda _name: None)
    monkeypatch.setattr(service_control, "_NSSM_PATTERNS", ())

    assert resolve_nssm() is None
    assert restart_command() == f"Restart-Service {ORCHESTRATOR_SERVICE} -Force"


def test_a_path_with_spaces_is_quoted(monkeypatch, tmp_path):
    """
    `C:\\Program Files\\nssm\\...` is a real candidate, and an unquoted path with
    a space is a command that runs the wrong thing rather than failing loudly.
    """
    spaced = tmp_path / "Program Files"
    spaced.mkdir()
    fake = spaced / "nssm.exe"
    fake.write_bytes(b"x")
    monkeypatch.setenv(NSSM_PATH_ENV, str(fake))
    assert restart_command().startswith(f'"{fake}"')
