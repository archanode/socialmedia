"""
Where `claude.exe` is, resolved for a process that may be running as LocalSystem.

THE FAILURE THIS EXISTS TO PREVENT, measured 2026-09-11:

    CLINotFoundError: Claude Code not found.
    run_id=1364 stage=generate

The generation stage failed under the NSSM service while the identical call
succeeded from an interactive shell minutes earlier. The SDK finds the CLI on
PATH; `claude.exe` is installed at `C:\\Users\\<operator>\\.local\\bin`, which is
on the OPERATOR's PATH and not on LocalSystem's.

This is deviation 5's shape exactly, not deviation 3's. The binary is
user-scoped by LOCATION, not by encryption -- SYSTEM holds FullControl on both
the file and its directory (verified by ACL, 2026-09-11), so LocalSystem can
read and execute it perfectly well the moment it is handed a path. There is no
DPAPI wall here. Pointing the SDK at the file is enough.

DISCOVERY RATHER THAN CONFIGURATION, for deviation 3's reason. That deviation's
win was that "no credential appears in the service configuration at all -- one
fewer secret than the original design". The same logic applies to a path: a
service that must be reconfigured whenever the CLI moves is a service that
breaks silently at 3am after an installer update. So the env var is an OVERRIDE,
not the mechanism, and the mechanism is to look where the thing actually is.

WHY A `.cmd` SHIM IS REFUSED HERE TOO. `npm i -g @anthropic-ai/claude-code`
produces `claude.cmd`, which the SDK refuses to run on Windows. Finding one and
handing it over would turn a clear "not found" into a confusing "refused to
run", so a shim is treated as not-found with a message that says which it was.
"""

from __future__ import annotations

import glob
import os
import pathlib
import shutil

__all__ = ["CLI_PATH_ENV", "ClaudeCliNotFound", "resolve_cli_path"]

#: Operator override. An escape hatch for an install this module cannot guess,
#: never the normal path -- see the module docstring.
CLI_PATH_ENV = "CLAUDE_AGENT_CLI_PATH"

#: Where the native installer puts it, per user. Globbed across profiles
#: because the service runs as LocalSystem: `%USERPROFILE%` resolves to
#: SYSTEM's own profile there, so expanding it would look in the one place the
#: CLI is guaranteed NOT to be.
_USER_PROFILE_PATTERNS = (
    r"C:\Users\*\.local\bin\claude.exe",
    r"C:\Users\*\AppData\Local\Programs\claude\claude.exe",
)

#: Machine-scoped locations, checked FIRST. Nothing installs here today; it is
#: where an install would go if this machine ever wanted the CLI to be
#: genuinely machine-wide, and checking it costs one `exists()`.
_MACHINE_PATHS = (
    r"C:\ProgramData\media-system\bin\claude.exe",
    r"C:\Program Files\claude\claude.exe",
)


class ClaudeCliNotFound(RuntimeError):
    """No usable `claude.exe` anywhere this module knows to look."""


def _usable(path: str | os.PathLike[str] | None) -> pathlib.Path | None:
    """A real file that is not a shim the SDK will refuse."""
    if not path:
        return None
    p = pathlib.Path(path)
    if not p.is_file():
        return None
    if p.suffix.lower() in (".cmd", ".bat", ".ps1"):
        return None
    return p


def resolve_cli_path() -> pathlib.Path:
    """
    The CLI this process should run, or a refusal that says what to do.

    Order is deliberate. The override wins so an operator can always force a
    build; PATH comes next so an interactive session keeps using exactly what
    the developer's shell would; the filesystem sweep is last and is what makes
    the service work without being told anything.
    """
    override = os.environ.get(CLI_PATH_ENV)
    if override:
        found = _usable(override)
        if found is None:
            raise ClaudeCliNotFound(
                f"{CLI_PATH_ENV}={override!r} is not a runnable claude.exe. "
                f"It must be an existing file, and not a .cmd/.bat shim -- the "
                f"SDK refuses those on Windows."
            )
        return found

    on_path = _usable(shutil.which("claude.exe")) or _usable(shutil.which("claude"))
    if on_path is not None:
        return on_path

    for candidate in _MACHINE_PATHS:
        found = _usable(candidate)
        if found is not None:
            return found

    for pattern in _USER_PROFILE_PATTERNS:
        for candidate in sorted(glob.glob(pattern)):
            found = _usable(candidate)
            if found is not None:
                return found

    raise ClaudeCliNotFound(
        "No runnable claude.exe found on PATH, in "
        f"{', '.join(_MACHINE_PATHS)}, or under any user profile. "
        f"If it is installed somewhere else, set {CLI_PATH_ENV} to the full "
        "path of the executable. Note that a .cmd shim from "
        "`npm i -g @anthropic-ai/claude-code` will not do -- the SDK refuses "
        "those on Windows; install the native build."
    )
