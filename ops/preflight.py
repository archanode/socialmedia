"""
Are the things a model-calling tick DEPENDS ON actually present?

WHY THIS EXISTS, 2026-09-11. `claude.exe` was not on LocalSystem's PATH, so
every generation tick did this, once every thirty minutes, indefinitely:

    create a pipeline run  ->  claim a stage  ->  make the first model call
    ->  CLINotFoundError  ->  fail the stage  ->  page the operator

Six runs, six stages, six identical Telegram pages, and a growing pile of
`failed` rows -- for a condition that was known before the first of them
started and could not possibly resolve on its own. The operator's words were
"please fix these generation problems so they don't keep happening all the
time", and the honest reading is that the recurrence is its own defect,
separate from the missing path that triggered it.

THE RULE THIS ENCODES: do not open a run you already know cannot finish. A run
that exists is a claim that work was attempted; a stage marked `failed` is
evidence about content generation. Neither is true when the process was never
able to call a model, and filling the tables with that makes the real failures
harder to find later.

WHAT IT DELIBERATELY DOES NOT DO. It does not check anything that can change
mid-tick, and it does not check anything whose absence is a legitimate outcome.
A missing brand kit, an empty calendar, an exhausted credit balance and a
tripped spend cap are all REAL results that the pipeline must record properly --
skipping a tick for those would hide exactly the thing the operator needs to
see. This is only for the process-level equipment without which no stage in the
pipeline could run at all.
"""

from __future__ import annotations

import dataclasses

__all__ = ["Problem", "check_model_call_dependencies", "describe"]


@dataclasses.dataclass(frozen=True)
class Problem:
    """One missing piece of equipment, and what to do about it."""

    #: Short stable key. Used as the page-dedupe key, so it must not carry ids,
    #: paths or timestamps that differ between otherwise identical failures.
    name: str
    detail: str
    remedy: str


def check_model_call_dependencies() -> list[Problem]:
    """
    Everything a tick needs before it may open a run that will call a model.

    Returns an empty list when the tick may proceed. Never raises: a preflight
    that can throw is one more thing that can break a tick, and a caller reading
    `if problems:` is clearer than one wrapping this in a try.
    """
    problems: list[Problem] = []

    try:
        from ops.cli_path import ClaudeCliNotFound, resolve_cli_path

        resolve_cli_path()
    except ClaudeCliNotFound as exc:
        problems.append(
            Problem(
                name="claude_cli_missing",
                detail=str(exc),
                remedy=(
                    "Install the native claude.exe, or set "
                    "CLAUDE_AGENT_CLI_PATH to it. If it IS installed and this "
                    "is the service failing while an interactive shell works, "
                    "the service is running code from before the cli_path fix "
                    "-- restart MediaSystemOrchestrator."
                ),
            )
        )
    except Exception as exc:  # noqa: BLE001 -- never let the preflight be the failure
        problems.append(
            Problem(
                name="claude_cli_unknown_error",
                detail=f"{type(exc).__name__}: {exc}",
                remedy="Resolving the CLI path raised unexpectedly; read the traceback.",
            )
        )

    return problems


def describe(problems: list[Problem]) -> str:
    """One human-readable block for a log line or a page body."""
    return "\n\n".join(f"{p.name}: {p.detail}\nWhat to do: {p.remedy}" for p in problems)
