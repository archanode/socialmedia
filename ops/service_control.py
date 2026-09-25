"""
The command that actually restarts this machine's services.

WHY THIS EXISTS. `ops.health` told the operator to run

    nssm restart MediaSystemOrchestrator

and on 2026-09-25 the operator ran it and got "The term 'nssm' is not
recognized". `nssm.exe` lives at `C:\\nssm\\nssm-2.24\\win64\\nssm.exe` on this
machine and has never been on PATH -- so the one instruction the alert gives had
never worked, on the alert whose entire purpose is to get a stale build
restarted.

THAT IS WORSE THAN A TYPO. `orchestrator.stale_build` is the check that caught
`qa_gates` running a duplicate detector that could not tell two cards apart. An
alert that fires correctly and then prescribes a command that errors is how a
real instruction gets learned as noise -- the alert-fatigue failure D-43 spends
a paragraph guarding against, arriving through the remedy rather than through
the cadence.

DISCOVERED, NOT CONFIGURED, for `ops/cli_path.py`'s reason and structure: a
service that has to be re-edited whenever an installer moves a file breaks
silently at 3am. Override first so an operator can always force it, PATH next
so an interactive shell keeps using what the developer's shell would, then a
filesystem sweep.

IT NEVER RESTARTS ANYTHING. This module builds a STRING for a human to run.
Restarting the orchestrator needs elevation this process does not have, and the
maintainer's charter forbids it outright -- "It does NOT commit to main and does
NOT restart the service". Returning the command keeps that boundary where it is
while making the instruction correct.
"""

from __future__ import annotations

import glob
import os
import pathlib
import shutil

__all__ = [
    "NSSM_PATH_ENV",
    "ORCHESTRATOR_SERVICE",
    "resolve_nssm",
    "restart_command",
]

#: Operator override, for an install this module cannot guess.
NSSM_PATH_ENV = "MEDIA_NSSM_PATH"

#: The service the stale-build check is about. Named here rather than repeated
#: at each call site -- D-56 split the dashboard and the orchestrator into two
#: services, and the finding has to name the right one.
ORCHESTRATOR_SERVICE = "MediaSystemOrchestrator"

#: Where nssm is on this machine, and where an installer would plausibly put
#: it. `win64` before `win32`: both ship in the same archive and either can
#: drive the service, but a 32-bit binary on a 64-bit host is the one more
#: likely to have been unpacked by accident.
_NSSM_PATTERNS = (
    r"C:\nssm\*\win64\nssm.exe",
    r"C:\nssm\nssm.exe",
    r"C:\Program Files\nssm\*\win64\nssm.exe",
    r"C:\ProgramData\media-system\bin\nssm.exe",
    r"C:\nssm\*\win32\nssm.exe",
)


def resolve_nssm() -> pathlib.Path | None:
    """
    The `nssm.exe` this machine has, or None.

    None rather than a raise: the caller is a health finding being rendered,
    and a check that crashed while describing a problem would replace a
    slightly-wrong instruction with no alert at all. `restart_command` falls
    back to a command that works without nssm.
    """
    override = os.environ.get(NSSM_PATH_ENV)
    if override and pathlib.Path(override).is_file():
        return pathlib.Path(override)

    found = shutil.which("nssm.exe") or shutil.which("nssm")
    if found:
        return pathlib.Path(found)

    for pattern in _NSSM_PATTERNS:
        for candidate in sorted(glob.glob(pattern), reverse=True):
            if pathlib.Path(candidate).is_file():
                return pathlib.Path(candidate)
    return None


def restart_command(service: str = ORCHESTRATOR_SERVICE) -> str:
    """
    A restart command this machine can actually run, quoted for a shell.

    Falls back to `Restart-Service`, which is built into Windows and needs no
    nssm at all. It is the FALLBACK rather than the default because nssm owns
    these services' lifecycle -- it is what `AppExit` and the restart throttle
    are configured on -- so driving them through their own supervisor is the
    behaviour an operator has already reasoned about.
    """
    nssm = resolve_nssm()
    if nssm is None:
        return f"Restart-Service {service} -Force"
    path = str(nssm)
    quoted = f'"{path}"' if " " in path else path
    return f"{quoted} restart {service}"
