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

WHO MAY RESTART, and the distinction is the whole of the safety here.

`restart_command` builds a STRING for a human. `restart_orchestrator` actually
does it, added 2026-09-27 at the operator's request -- "i want to grant you the
ability to restart the service, and for you to automatically restart it after
every update". That is a real change to what this codebase can do to the
machine, so the boundary it must not cross is stated here rather than assumed:

    THE BUILD HARNESS MAY.     A supervised Claude Code session deploying code
                               it just wrote and tested, with every action in a
                               transcript a human reads. This is REQ-008's
                               amended shape applied to a second permission:
                               the control is that the act lands in a diff and
                               a log somebody sees.

    THE MAINTAINER MAY NOT.    Its charter is explicit -- "It does NOT commit to
                               main and does NOT restart the service" -- and the
                               reason is measured, not cautious. On 2026-09-23
                               four defects were fixed in this repo by the same
                               read-logs-hypothesise-patch loop and the
                               diagnosis was wrong on three at first pass. An
                               unattended agent that can patch AND restart can
                               put its own wrong diagnosis into production
                               between two of the operator's alerts, and the
                               step after "restart the service" here is
                               "publish to real brand accounts".

Nothing enforces that in code because nothing needs to yet: `maintenance/` does
not import this module, and `AUTO_REMEDIABLE` holds content decisions only. If a
maintainer path ever reaches for this function, that is the moment the boundary
needs a lock rather than a paragraph.

RESTARTING NEEDS A PERMISSION THIS ACCOUNT DOES NOT HAVE BY DEFAULT. Windows
gives Interactive Users query rights and nothing else; START and STOP have to be
granted. `docs/service-restart-permission.md` has the exact grant and, more
importantly, why it is START and STOP and never CHANGE_CONFIG.
"""

from __future__ import annotations

import glob
import os
import pathlib
import shutil
from typing import Any

#: Absolute, because `os_utility_env()`'s PATH does not include PowerShell's directory.
_POWERSHELL = (pathlib.Path(os.environ.get("SystemRoot", r"C:\Windows"))
               / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")

__all__ = [
    "NSSM_PATH_ENV",
    "ORCHESTRATOR_SERVICE",
    "RestartRefused",
    "WorkInFlight",
    "restart_command",
    "restart_orchestrator",
    "resolve_nssm",
    "running_sha",
    "work_in_flight",
]


class RestartRefused(RuntimeError):
    """The restart did not happen, and the message says what to do about it."""


class WorkInFlight(RestartRefused):
    """
    Something is mid-render. Restarting would destroy it.

    NOT A WARNING, A REFUSAL. On 2026-09-25 a credit-balance blip killed a
    generation run mid-flight and item 173 was left terminal with an unfinished
    variant and retry budget it never got to spend -- a paid render lost to an
    interruption of a few seconds. An automatic restart is an interruption
    somebody chose, so it has to check first.
    """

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


# ---------------------------------------------------------------------------
# Restarting, with the check that has been done by hand every time until now
# ---------------------------------------------------------------------------

#: How long to wait for the service to come back and announce itself.
RESTART_TIMEOUT_S = 90

#: How often to look for the new `orchestrator.started` event.
RESTART_POLL_S = 3


def work_in_flight(conn: Any) -> dict[str, int]:
    """
    What a restart would interrupt right now. Empty dict means nothing.

    Reads the two places real work is visible: a stage the state machine has
    claimed, and a provider job that has been submitted and not settled. Both
    matter for different reasons -- a stage is recoverable by the reaper, a
    half-finished GENERATION is money already spent.
    """
    stages = conn.execute(
        "SELECT count(*) FROM pipeline_stages WHERE status = 'running'"
    ).fetchone()[0]
    jobs = conn.execute(
        "SELECT count(*) FROM generation_jobs WHERE status IN "
        "('submitted', 'running')"
    ).fetchone()[0]
    busy = {}
    if stages:
        busy["stages_running"] = int(stages)
    if jobs:
        busy["generation_jobs_in_flight"] = int(jobs)
    return busy


def running_sha(conn: Any) -> str | None:
    """The commit the orchestrator announced when it last started."""
    row = conn.execute(
        "SELECT detail->>'git_sha' FROM events "
        "WHERE category = 'orchestrator.started' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return row[0] if row and row[0] else None


def restart_orchestrator(
    conn: Any,
    *,
    reason: str,
    force: bool = False,
    timeout_s: int = RESTART_TIMEOUT_S,
) -> dict[str, Any]:
    """
    Restart the orchestrator and confirm it came back on the new build.

    REFUSES RATHER THAN INTERRUPTS. `work_in_flight` is checked first and a
    non-empty answer is a refusal, not a warning -- see `WorkInFlight`. `force`
    exists for the case where the operator has decided the interruption is
    cheaper than the wait, and it is never the default.

    CONFIRMS RATHER THAN ASSUMES. A restart command that returns 0 has told you
    the SERVICE CONTROL MANAGER accepted the request, not that the process came
    back, and certainly not that it came back on the code you meant. This waits
    for a NEW `orchestrator.started` event and returns the sha it announced. The
    2026-09-08 failure this whole alert exists for was an old build behind
    panels that all showed green; a restart helper that reported success from an
    exit code would be the same mistake in a smaller box.

    `reason` is required and recorded. An unattended process restarting a
    service with no account of why is the thing `ops/regenerate.py` and
    `ops/publish_recover.py` both refuse to allow.
    """
    import subprocess
    import time

    from db.client import log_event

    if not reason.strip():
        raise RestartRefused(
            "a restart needs a reason: it interrupts a live service, and the "
            "next person reading the event log has to be able to tell a "
            "deliberate deploy from a loop"
        )

    busy = work_in_flight(conn)
    if busy and not force:
        raise WorkInFlight(
            f"not restarting: {busy}. A generation in flight is money already "
            f"spent, and killing it leaves an unfinished variant. Wait for the "
            f"tick to finish, or pass force=True if the interruption is cheaper "
            f"than the wait."
        )

    before = running_sha(conn)
    command = restart_command()
    nssm = resolve_nssm()
    argv = (
        [str(nssm), "restart", ORCHESTRATOR_SERVICE]
        if nssm is not None
        else [str(_POWERSHELL), "-NoProfile", "-Command",
              f"Restart-Service {ORCHESTRATOR_SERVICE} -Force"]
    )

    # Constructed env (WR-06): this runs in a process holding the Agent SDK's
    # credentials, and nssm / Restart-Service need none of them. Its PATH is
    # System32 only, hence the absolute PowerShell above.
    from ops.child_env import os_utility_env

    completed = subprocess.run(argv, capture_output=True, text=True, timeout=120,
                               env=os_utility_env())
    if completed.returncode != 0:
        output = f"{completed.stdout}\n{completed.stderr}".strip()
        # The one failure with a known cure, named rather than left to a
        # stack trace. Restarting a service needs rights this account may not
        # have, and "Access is denied" says nothing about how to get them.
        if "denied" in output.lower() or "can't open service" in output.lower():
            raise RestartRefused(
                f"no permission to restart {ORCHESTRATOR_SERVICE}. Grant this "
                f"account START and STOP on the service (see "
                f"`docs/service-restart-permission.md`), or run:\n"
                f"    {command}\n"
                f"from an elevated prompt.\n\n"
                f"The service manager said: {output[:300]}"
            )
        raise RestartRefused(
            f"restart command failed (exit {completed.returncode}): "
            f"{output[:400]}"
        )

    deadline = time.time() + timeout_s
    while time.time() < deadline:
        time.sleep(RESTART_POLL_S)
        now = running_sha(conn)
        if now and now != before:
            log_event(
                conn,
                "orchestrator.restarted",
                author="maintainer",
                from_sha=before,
                to_sha=now,
                forced=bool(busy),
                why=reason,
            )
            conn.commit()
            return {"restarted": True, "from_sha": before, "to_sha": now}

    raise RestartRefused(
        f"the restart command succeeded but no new orchestrator.started event "
        f"appeared within {timeout_s}s. The service may be crash-looping -- "
        f"check its log before assuming the new build is live. It was on "
        f"{(before or 'unknown')[:12]} before this."
    )


# ---------------------------------------------------------------------------
# SELF-RESTART, from inside the orchestrator (2026-10-02)
# ---------------------------------------------------------------------------
#
# `restart_orchestrator` runs `nssm restart` as a CHILD of the caller. That is
# right from outside the service and wrong from inside it: NSSM stops the
# service by killing its process tree, which kills the `nssm.exe` child before
# it issues the START -- leaving the service STOPPED. The maintainer runs inside
# the orchestrator, so its restart goes through Task Scheduler instead: the task
# runs under the Task Scheduler service, outside this process tree, and survives
# the stop it causes.

#: The scheduled task that performs the restart. Created on first use.
SELF_RESTART_TASK = r"MediaSystem\OrchestratorSelfRestart"

#: Work younger than this counts as in flight. `work_in_flight` counts EVERY
#: unsettled generation job, and measured 2026-10-02 there were 13 leaked rows
#: in 'submitted'/'running' going back a day -- so it would refuse every
#: restart forever. Bounded by age, a stuck row stops blocking.
_SELF_RESTART_RECENT_JOB_MIN = 30
_SELF_RESTART_RECENT_INTENT_MIN = 15

#: No more than one self-restart in this window, so a stale-build finding that
#: survives a restart (e.g. an uncommitted checkout) cannot loop.
_SELF_RESTART_COOLDOWN_MIN = 30


def recent_work_in_flight(conn: Any) -> dict[str, int]:
    """Running stages, recent generation jobs, recent publish intents."""
    stages = conn.execute(
        "SELECT count(*) FROM pipeline_stages WHERE status = 'running'"
    ).fetchone()[0]
    jobs = conn.execute(
        "SELECT count(*) FROM generation_jobs WHERE status IN ('submitted','running') "
        "AND started_at > now() - make_interval(mins => %s)",
        (_SELF_RESTART_RECENT_JOB_MIN,),
    ).fetchone()[0]
    intents = conn.execute(
        "SELECT count(*) FROM write_ahead_intents WHERE kind = 'publish' "
        "AND started_at > now() - make_interval(mins => %s)",
        (_SELF_RESTART_RECENT_INTENT_MIN,),
    ).fetchone()[0]
    busy = {}
    if stages:
        busy["stages_running"] = int(stages)
    if jobs:
        busy["recent_generation_jobs"] = int(jobs)
    if intents:
        busy["recent_publish_intents"] = int(intents)
    return busy


def request_self_restart(conn: Any, *, reason: str, runner: Any = None) -> str:
    """
    Ask Task Scheduler to restart this service. Returns what happened, as text.

    Refuses (returns the refusal, never raises) when real work is in flight or
    a self-restart happened inside the cooldown. `runner` is subprocess.run by
    default and injectable for tests. Records `orchestrator.self_restart_requested`
    BEFORE triggering, because after the trigger this process may not exist.
    """
    import subprocess

    from db.client import log_event

    if not (reason or "").strip():
        return "refused: a restart needs a reason"
    busy = recent_work_in_flight(conn)
    if busy:
        return f"deferred: work in flight {busy}"
    recent = conn.execute(
        "SELECT count(*) FROM events WHERE category = 'orchestrator.self_restart_requested' "
        "AND ts > now() - make_interval(mins => %s)",
        (_SELF_RESTART_COOLDOWN_MIN,),
    ).fetchone()[0]
    if recent:
        return "deferred: a self-restart was already requested inside the cooldown"
    nssm = resolve_nssm()
    if nssm is None:
        return "refused: nssm.exe not found"

    # Constructed env for both schtasks children (WR-06). Passed through `run`
    # rather than `subprocess.run`, so the tripwire's AST scan cannot see these
    # two calls -- which is why they went without one until 2026-10-27.
    from ops.child_env import os_utility_env

    run = runner or subprocess.run
    create = run(
        ["schtasks", "/Create", "/F", "/TN", SELF_RESTART_TASK,
         "/TR", f'"{nssm}" restart {ORCHESTRATOR_SERVICE}',
         "/SC", "ONCE", "/ST", "00:00", "/RU", "SYSTEM"],
        capture_output=True, text=True, timeout=60, env=os_utility_env(),
    )
    if create.returncode != 0:
        return f"refused: could not create the restart task: {(create.stderr or create.stdout)[:300]}"
    log_event(conn, "orchestrator.self_restart_requested", reason=reason[:500],
              running_sha=running_sha(conn))
    try:
        conn.commit()
    except Exception:  # noqa: BLE001 -- best effort; the event is the record
        pass
    trigger = run(["schtasks", "/Run", "/TN", SELF_RESTART_TASK],
                  capture_output=True, text=True, timeout=60, env=os_utility_env())
    if trigger.returncode != 0:
        return f"refused: could not run the restart task: {(trigger.stderr or trigger.stdout)[:300]}"
    return "requested"
