"""
Can LocalSystem actually RUN a model call, not merely find a path to the CLI?

Run this AS SYSTEM. Reading the ACL proved SYSTEM holds FullControl on
`claude.exe` and its directory; that is necessary and not sufficient, and
deviation 5 is the reason this file exists rather than a paragraph asserting it.
That deviation's credential question was settled by "a SYSTEM-run canary
confirmed LocalSystem can read AND parse it" -- the same standard applies here,
because an executable that resolves, opens, and then fails to launch under a
service account looks exactly like a resolver bug from the outside.

IT GOES THROUGH THE PRODUCTION SEAM ON PURPOSE. An earlier draft built its own
`ClaudeAgentOptions` and called the SDK's `query` directly, and
`tests/test_permission_discipline.py` refused it -- correctly, and usefully. A
bespoke call would only have proved that the SDK works under SYSTEM. What is in
doubt is whether OUR options builder hands the service a usable CLI path, so the
canary calls `run_structured_call`, which is the same seam every agent uses and
the only place `build_agent_options` is reached from.

    schtasks /create /tn media-cli-canary /ru SYSTEM /sc once /st 00:00 ^
      /tr "cmd /c cd /d C:\\Users\\dangh\\Projects\\media && .venv\\Scripts\\python.exe -m ops.canary_cli_as_system" /f
    schtasks /run /tn media-cli-canary
    type C:\\ProgramData\\media-system\\cli-canary.txt
    schtasks /delete /tn media-cli-canary /f

    Run as `-m ops.canary_cli_as_system`, NOT as the script path
    `ops\\canary_cli_as_system.py`: a script path puts `ops\\` on `sys.path`
    (not the repo root), so `import ops.*` fails with ModuleNotFoundError before
    the canary can test anything. `-m` runs it from the cwd set by `cd`, which
    IS the repo root. (Measured 2026-09-12: the old script-path form died at
    `No module named 'ops'` under SYSTEM.)

It writes to a machine-scoped path rather than printing, because a scheduled
task's stdout goes nowhere a human can read it.
"""

from __future__ import annotations

import getpass
import pathlib
import traceback

from pydantic import BaseModel

OUT = pathlib.Path(r"C:\ProgramData\media-system\cli-canary.txt")


class _Ack(BaseModel):
    """Smallest schema that still exercises structured output."""

    ok: bool


def main() -> None:
    lines: list[str] = []
    try:
        lines.append(f"identity: {getpass.getuser()}")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"identity: unknown ({exc})")

    try:
        from ops.cli_path import resolve_cli_path

        path = resolve_cli_path()
        lines.append(f"resolved: {path}")
        lines.append(f"is_file:  {path.is_file()}")
    except Exception:
        lines.append("RESOLVE FAILED:\n" + traceback.format_exc())
        _write(lines)
        return

    try:
        from agents.options import build_agent_options

        lines.append(f"options.cli_path: {build_agent_options().cli_path}")
    except Exception:
        lines.append("OPTIONS FAILED:\n" + traceback.format_exc())
        _write(lines)
        return

    # The part no ACL and no path check can answer.
    try:
        from orchestrator.agent_stage import run_structured_call

        answer = run_structured_call(
            "Return ok=true.",
            _Ack,
            model="claude-opus-5",
            max_budget_usd=1.00,
        )
        lines.append(f"CALL OK: {answer!r}")
    except Exception:
        lines.append("CALL FAILED:\n" + traceback.format_exc())

    _write(lines)


def _write(lines: list[str]) -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
