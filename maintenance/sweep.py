"""
One maintainer tick: look, act on what is measurable, report the rest.

    ops.health.CHECKS  ->  findings
                       ->  ACT on the measurable ones      (decline, notify)
                       ->  REPORT the rest                 (no model call yet)

WHY THE MODEL IS NOT CALLED HERE YET. `diagnose()` exists and is wired to the
ledger, but nothing in this sweep invokes it. That is deliberate rather than
unfinished: `maintainer_trigger_enabled` is false, the detection half is hours
old, and its first day produced one real finding, one false positive of its own
and one gap that had to be patched. Pointing a diagnosing model at a sensor
nobody has watched for a week means reasoning confidently from noise -- and the
whole design premise here is that confident reasoning is the part that fails.

Turning it on is one call in `run_maintainer_sweep`, guarded by the same flag,
once the findings have a known shape. The pieces it needs -- the guard, the
proof gate, the report -- are built and tested, so that is a wiring change
rather than a project.

THE SWEEP IS READ-MOSTLY BY CONSTRUCTION. It can decline a content item and
write events. It cannot publish, spend, restart anything, or touch a file.
"""

from __future__ import annotations

import dataclasses
from typing import Any, Sequence

from db.client import log_event
from maintenance.remediate import AUTO_REMEDIABLE, Remediation, remediate_finding
from maintenance.report import report_actions

__all__ = ["SweepResult", "run_maintainer_sweep"]


@dataclasses.dataclass(frozen=True)
class SweepResult:
    """What one tick saw and did. Returned for the log line and for tests."""

    findings_seen: int
    acted: tuple[Remediation, ...]
    reported: tuple[str, ...]

    def __str__(self) -> str:
        return (
            f"seen={self.findings_seen} acted={len(self.acted)} "
            f"reported={len(self.reported)}"
        )


def _autofix_wanted(autofix: bool | None, production: bool) -> bool:
    """
    Whether this sweep runs `maintenance.autofix`.

    Explicit True/False wins. Otherwise only on the PRODUCTION path (checks run
    here, not injected), only with `maintainer_autofix_enabled`, and never
    under pytest: an autofix pass can call a live model and commit to the live
    checkout, neither of which a test that forgot to opt out should ever do.
    """
    import os

    if autofix is not None:
        return autofix
    if not production or os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    from config import settings

    return settings.get_maintainer_autofix_enabled()


def run_maintainer_sweep(
    conn: Any,
    *,
    notifier: Any,
    findings: Sequence[Any] | None = None,
    autofix: bool | None = None,
) -> SweepResult:
    """
    Run the checks, act on the measurable findings, notify once.

    `findings` is injectable so this is testable without the health module's
    database fixtures; production passes None and the checks run here.

    ONE TRANSACTION, COMMITTED BY THE CALLER. A decline and the event recording
    it must land together -- an item declined with no record of who decided it
    is exactly what `decline_item`'s required `author` and `reason` exist to
    prevent.

    THE NOTIFICATION IS SENT AFTER THE COMMIT DECISION, not inside it, and the
    ordering matters in the direction that is safe: a message about work that
    did not commit is confusing, while work that committed with no message is
    silent. So the caller commits first and this returns what to say.
    """
    production = findings is None
    if findings is None:
        from ops import health

        # `check_health`, NOT a loop over `CHECKS`. The first version of this
        # walked the tuple itself -- `[f for check in CHECKS for f in
        # check(conn)]` -- and died on the first real tick with
        # `_spend_refusals() missing 1 required positional argument`. The
        # checks do NOT share a signature; that one takes a `since_id` cursor,
        # and `check_health` is where the special case lives.
        #
        # Every sweep test passed throughout, because they all inject
        # `findings=` for testability and none exercised this branch. Tested
        # the seam, never the production path.
        #
        # `notifier=None` on purpose: the health JOB already pages on its own
        # ten-minute cadence with a cooldown, and a sweep that paged too would
        # double every alert.
        findings = health.check_health(conn, notifier=None)

    acted: list[Remediation] = []
    reported: list[str] = []
    for finding in findings:
        kind = getattr(finding, "kind", "")
        if kind in AUTO_REMEDIABLE:
            action = remediate_finding(conn, finding)
            if action is not None:
                acted.append(action)
                continue
        reported.append(getattr(finding, "key", kind))

    # THE AUTOMATIC HALF (operator, 2026-10-02: "Fix everything automatically").
    # Routine dead letters closed and one new finding
    # diagnosed and -- if its patch proves out -- applied. See
    # `maintenance/autofix.py` for what stays out of reach whatever the patch.
    if _autofix_wanted(autofix, production):
        from maintenance.autofix import run_autofix
        from maintenance.report import report_autofix

        try:
            fixed = run_autofix(conn, findings)
        except Exception as exc:  # noqa: BLE001 -- the sweep itself must finish
            log_event(conn, "maintainer.autofix_failed", why=f"{type(exc).__name__}: {exc}"[:500])
        else:
            log_event(
                conn,
                "maintainer.autofix",
                resolved=len(fixed.resolved),
                patterns=fixed.patterns,
                restart_needed=fixed.restart_needed,
                applied=fixed.applied,
                declined=fixed.declined,
                awaiting_approval=fixed.awaiting_approval,
            )
            if fixed.any():
                report_autofix(notifier, fixed)

    log_event(
        conn,
        "maintainer.sweep",
        findings_seen=len(findings),
        acted=len(acted),
        reported=len(reported),
        kinds=sorted({getattr(f, "kind", "") for f in findings}),
    )
    result = SweepResult(
        findings_seen=len(findings),
        acted=tuple(acted),
        reported=tuple(reported),
    )
    if acted:
        report_actions(notifier, acted)
    return result
