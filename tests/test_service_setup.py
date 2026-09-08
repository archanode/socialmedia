"""
The NSSM service wrapper and the DPAPI canary.

What these tests can and cannot prove -- read this before trusting a green run.

CAN: that `ops/install_service.ps1` still contains every line the service
     depends on, and that the interactive security context can read a keyring
     secret and record the fact.

CANNOT: that the SERVICE context can read it. Installing a Windows service
     requires elevation, which a test runner does not have and should not be
     given. The service-context half is an explicit human step
     (`install_service.ps1 -VerifyOnly`), and this file deliberately does not
     paper over that -- a test that asserted the interactive read and reported
     "verified" would retire the very question the canary exists to ask, which
     is strictly worse than having no test.

The install script is asserted BY CONTENT rather than by running it. That is a
weaker test than executing it, and it is the strongest one available here. Its
value is regression, not validation: the ObjectName line is a single line whose
absence produces a service that starts perfectly and then cannot read any secret
at 3am. Someone tidying this script months from now gets a failing test instead
of a silent reintroduction of the phase's biggest risk (RESEARCH gotcha 1).
"""

from __future__ import annotations

import json
import re
import subprocess

import pytest

from ops import verify_service_secret
from tests.conftest import REPO_ROOT, VENV_PYTHON

SCRIPT = REPO_ROOT / "ops" / "install_service.ps1"


@pytest.fixture(scope="module")
def script_text() -> str:
    return SCRIPT.read_text(encoding="utf-8")


def code_lines(text: str) -> list[str]:
    """
    Executable lines only -- comments stripped.

    Same reasoning as tests/test_permission_discipline.py's "Why AST and not
    grep": this script EXPLAINS in a comment why `$MyInvocation` must not be
    used in a param() default, so a naive substring scan flags the explanation
    and the obvious fix is to delete it, which is exactly backwards. PowerShell
    has no cheap AST from Python, but dropping comment lines gets the same
    property for these checks.
    """
    return [
        line
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def test_the_install_script_exists():
    assert SCRIPT.exists(), f"{SCRIPT} is missing"


# ---------------------------------------------------------------------------
# The line the whole plan turns on
# ---------------------------------------------------------------------------


def test_the_service_account_is_set_explicitly_and_needs_no_password(script_text):
    """
    Amended D-22/D-25, 2026-08-24. This test previously asserted the OPPOSITE --
    that ObjectName is the operator's own account and that a password is prompted
    for.

    That was correct while secrets were user-scoped, and became wrong the moment
    they moved to machine scope. It could never have been satisfied on this
    machine anyway: Windows Hello-only sign-in means the account has no
    service-usable password, and the service logon failed with "The user name or
    password is incorrect" (Event 7038) twice before the cause was found.

    Inverted rather than deleted. The requirement it protects has not gone away --
    "the service must run under a principal that can actually read the secrets" --
    only the correct answer to it has changed.
    """
    assert re.search(
        r'Invoke-Nssm\s+set\s+\$ServiceName\s+ObjectName\s+"LocalSystem"', script_text
    ), "ObjectName must be set EXPLICITLY to LocalSystem, not left to nssm's default"

    # The whole point of the change: no credential in the service configuration.
    assert "-AsSecureString" not in script_text, (
        "a password prompt means the user-scoped design crept back in"
    )
    assert not re.search(r"param\([^)]*\$Password", script_text, re.S), (
        "a password parameter would put a credential in shell history"
    )

    # LocalSystem is only safe here BECAUSE the store is machine-scoped. If that
    # reasoning is not written beside the line, someone re-introduces a
    # user-scoped store later and the service silently reads nothing again.
    assert "machine-scoped" in script_text.lower(), (
        "the reason LocalSystem is correct must be stated in the script"
    )


def test_the_dpapi_reason_is_written_down_next_to_the_line_it_explains(script_text):
    """
    The ObjectName line looks like boilerplate. It is the difference between a
    working system and one that fails at 3am with an error pointing somewhere
    else entirely, and an unexplained line is one a future reader deletes.
    """
    lowered = script_text.lower()
    assert "dpapi" in lowered
    assert "localsystem" in lowered


# ---------------------------------------------------------------------------
# The rest of the service definition
# ---------------------------------------------------------------------------


def test_both_powercfg_settings_are_applied(script_text):
    """Brief B4. A machine that sleeps is a machine that misses its schedule."""
    assert "powercfg /change standby-timeout-ac 0" in script_text
    assert "powercfg /change hibernate-timeout-ac 0" in script_text


def test_both_subagent_env_caps_are_set_on_the_service(script_text):
    """
    REQ-009, belt-and-suspenders alongside the setdefault in orchestrator/main.py.
    Values are asserted against config/settings.py so the two cannot drift into
    disagreeing about what the ceiling is.
    """
    from config import settings

    assert "AppEnvironmentExtra" in script_text
    assert "CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH" in script_text
    assert "CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS" in script_text
    assert f"$SubagentDepth         = {settings.SUBAGENT_SPAWN_DEPTH}" in script_text
    assert (
        f"$SubagentConcurrent    = {settings.MAX_CONCURRENT_SUBAGENTS}" in script_text
    )


def test_the_service_runs_the_venv_interpreter_not_a_system_python(script_text):
    """
    A system Python has none of the pins and would fail on import.

    RETARGETED 2026-09-08 (D-56, plan 07-03), not relaxed. This asserted
    `"-m orchestrator.main"` while exactly one service existed. The script now
    installs A service named by `-ServiceName` running `-m $EntryModule`, so a
    literal orchestrator.main in the configuring code is the DEFECT rather than
    the requirement: it would mean a dashboard install silently produced a second
    orchestrator.

    The requirement this test protects is unchanged -- "the service runs the
    venv's interpreter against a real module, not a system Python" -- only the
    spelling of the module has moved from a literal to a required argument.
    Which module the orchestrator gets is now asserted by
    tests/test_install_service_script.py, against the parameter that carries it.
    """
    assert r'".venv\Scripts\python.exe"' in script_text
    assert '"-m $EntryModule"' in script_text, (
        "the module must come from the required -EntryModule parameter"
    )
    # The orchestrator's own call is still written down -- as an explicit
    # example, which is the whole point of removing the default.
    assert "-EntryModule orchestrator.main" in script_text


def test_restart_policy_logging_and_autostart_are_configured(script_text):
    assert "AppExit Default Restart" in script_text
    assert "AppThrottle 1500" in script_text
    assert "AppStdout" in script_text and "AppStderr" in script_text
    assert "SERVICE_AUTO_START" in script_text


def test_the_nssm_path_is_configurable_and_falls_back_to_path(script_text):
    """
    D-27: NSSM 2.24 is extracted to C:\\nssm\\nssm-2.24 and is NOT on PATH. A
    script that only tried `nssm` would fail here and invite the wrong
    conclusion ("NSSM is not installed").
    """
    assert r'$NssmPath = "C:\nssm\nssm-2.24\win64\nssm.exe"' in script_text
    assert "Get-Command nssm" in script_text, "no PATH fallback"


def test_the_script_refuses_to_run_unelevated(script_text):
    assert "WindowsBuiltInRole]::Administrator" in script_text


def test_preconditions_exit_nonzero_rather_than_throwing(script_text):
    """
    A top-level `throw` in a PowerShell script prints a red error and STILL
    returns exit code 0 ([V] observed on PowerShell 5.1.26100 during this
    plan's execution). Anything wrapping this script -- a batch file, a
    scheduled task, a CI step -- would read a refused install as a successful
    one. Preconditions therefore call `Fail`, which exits 1.
    """
    assert "function Fail(" in script_text
    body = script_text.split("function Fail(", 1)[1]
    assert "exit 1" in body.split("}", 1)[0]

    fail_lines = [
        line for line in code_lines(script_text) if line.lstrip().startswith("Fail ")
    ]
    for guard in ("ELEVATED PowerShell", "NSSM not found at", "No venv interpreter at"):
        assert any(guard in line for line in fail_lines), (
            f"the {guard!r} precondition does not call Fail -- a throw there "
            f"would still exit 0"
        )

    assert not [
        line for line in code_lines(script_text) if line.lstrip().startswith("throw ")
    ], "a top-level throw exits 0; use Fail"


def test_the_repo_root_is_not_resolved_during_parameter_binding(script_text):
    """
    `$MyInvocation.MyCommand.Path` is NULL inside a param() default when the
    script is launched with `powershell.exe -File ...`, and Split-Path then
    fails during parameter binding -- before any of the script's own error
    handling exists, producing an unhelpful ParameterArgumentValidationError.
    [V] observed this session; -File is the most natural way to run it.
    """
    param_block = "\n".join(
        code_lines(script_text.split("param(", 1)[1].split("\n)", 1)[0])
    )
    assert "MyInvocation" not in param_block, (
        "$MyInvocation in a param() default breaks `powershell.exe -File`"
    )
    assert "$PSScriptRoot" in script_text


def _is_elevated() -> bool:
    """True when this process is running as Administrator."""
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001 -- not Windows, or the call is unavailable
        return False


@pytest.mark.slow
@pytest.mark.skipif(
    _is_elevated(),
    reason=(
        "This test EXECUTES the real installer and relies on the elevation guard "
        "to stop it. In an elevated shell there is no guard, and the script runs: "
        "on 2026-08-31 a `pytest` run from an admin PowerShell reconfigured the "
        "live MediaSystemOrchestrator, left it STOPPED, and changed its start type "
        "to Manual -- silently breaking the reboot survival Phase 1 verified. "
        "Skipped rather than made safe, because there is no safe way to run an "
        "installer against a production service."
    ),
)
def test_both_invocation_forms_refuse_cleanly_when_not_elevated():
    """
    Executes the real script, relying on the elevation guard to stop it.

    The guard IS the safety mechanism, so this can only run where the guard will
    fire -- an unelevated shell. The skipif above enforces that; the docstring
    used to claim the script "cannot get past the elevation guard here", which was
    an assumption about the operator's terminal, not a property of the test.

    An assumption about the environment, written as a safety argument, is how a
    test suite ends up stopping a production service.
    """
    for argv in (
        ["powershell.exe", "-NoProfile", "-File", str(SCRIPT), "-VerifyOnly"],
        [
            "powershell.exe",
            "-NoProfile",
            "-Command",
            f"& '{SCRIPT}' -VerifyOnly; exit $LASTEXITCODE",
        ],
    ):
        completed = subprocess.run(argv, capture_output=True, text=True, timeout=180)
        combined = completed.stdout + completed.stderr
        assert completed.returncode == 1, f"{argv[2]}: exit {completed.returncode}\n{combined}"
        assert "ELEVATED PowerShell" in combined, combined
        # It must fail on the elevation check, not on argument binding.
        assert "ParameterArgumentValidation" not in combined, combined


def test_verify_only_installs_the_canary_and_then_restores_the_orchestrator(
    script_text,
):
    """
    The -VerifyOnly flow must leave the service pointed back at its own entry
    module with the production restart policy. A verify mode that left a one-shot
    canary installed as the boot service would be a self-inflicted outage.

    RETARGETED 2026-09-08 (D-56, plan 07-03) from the literal
    `"-m orchestrator.main"` to `"-m $EntryModule"`. Same guarantee, one service
    wider: restoring a hardcoded orchestrator would mean a -VerifyOnly run
    against MediaSystemDashboard "restored" it to running the pipeline -- a
    second orchestrator, from the one flag that promises to change nothing.
    """
    verify_block = script_text.split("if ($VerifyOnly)", 1)[1]
    assert '"-m ops.verify_service_secret"' in verify_block
    assert "AppExit Default Exit" in verify_block, "the canary must not be restarted"
    assert "MEDIA_SERVICE_CONTEXT=1" in verify_block
    # Bounded at `exit $verdict`, which is where the -VerifyOnly branch ends.
    #
    # Splitting on "Restoring" alone runs to the END OF FILE and swallows the
    # full-install section, whose own `Start SERVICE_AUTO_START` would satisfy
    # the assertion below while verify-only stayed broken. The first version of
    # this test had exactly that flaw -- it was written with a comment warning
    # against it -- and a mutation run caught it. Bound the slice; do not trust
    # a substring search over a region you did not delimit.
    restore = verify_block.split("Restoring", 1)[1].split("exit $verdict", 1)[0]
    assert '"-m $EntryModule"' in restore
    assert "AppExit Default Restart" in restore

    # The START TYPE must be restored too, inside the -VerifyOnly block.
    #
    # Regression, 2026-08-31. The canary sets SERVICE_DEMAND_START so nssm cannot
    # relaunch a one-shot forever, and SERVICE_AUTO_START was only re-applied by
    # the FULL install path, which -VerifyOnly exits before reaching. A verify run
    # therefore left MediaSystemOrchestrator on Manual: still present, still
    # startable by hand, and silently unable to come back from a reboot -- the
    # property REQ-014 and Phase 1's reboot-survival proof rest on.
    #
    # Asserted against the -VerifyOnly block specifically, not the whole script,
    # because the full install already sets it and a whole-file search would pass
    # on that occurrence while verify-only stayed broken. That is exactly how this
    # went unnoticed.
    assert "Start SERVICE_AUTO_START" in restore, (
        "-VerifyOnly must restore SERVICE_AUTO_START. A verify mode that mutates "
        "the service's start type is not read-only, and the damage is invisible "
        "until the next reboot does not bring the orchestrator back."
    )


def test_verify_only_restores_the_service_even_when_a_step_fails_midway(script_text):
    """
    The restore must run from a `finally`, not as the next statement.

    WR-10 (2026-08-31 review). Restoring SERVICE_AUTO_START closed the happy-path
    recurrence of the reboot-survival regression, but not a mid-sequence failure
    of the same block. `Invoke-Nssm` calls `Fail` (which exits) on any non-zero
    nssm exit code, and `Start SERVICE_DEMAND_START` is applied BEFORE the
    restore. A transient nssm failure in between -- a locked service database,
    antivirus holding nssm.exe -- exited 1 with the orchestrator left on
    demand-start AND pointed at the one-shot canary. The operator sees a red
    error and concludes nothing happened; the next reboot comes back with no
    orchestrator and nothing in any log.

    `exit` unwinds through `finally` in PowerShell (verified directly, not
    assumed), so routing the restore through one covers the failure path as well
    as the happy path.

    This asserts STRUCTURE, which is all a content test can reach -- it cannot
    observe a real mid-run nssm failure. Its value is that it fails if someone
    later flattens the `finally` back into a straight-line statement, which is
    the drift that reintroduces the bug.

    Asserted against CODE ONLY, with comment lines stripped first. The first
    version of this test searched the raw text and matched the prose in the very
    comment explaining the fix -- `Start SERVICE_DEMAND_START` appears there
    hundreds of characters before the statement it describes, which inverted the
    ordering check and failed against correct code. Same lesson as the bounded
    slice above: do not run a substring search over a region you did not delimit.
    """
    verify_block = script_text.split("if ($VerifyOnly)", 1)[1].split("exit $verdict", 1)[0]
    code = "\n".join(
        line for line in verify_block.splitlines() if not line.lstrip().startswith("#")
    )

    # Checked before indexing so removing the guard fails with this sentence
    # rather than a bare `ValueError: substring not found`, which tells whoever
    # broke it nothing about what they broke.
    for keyword in ("try", "finally"):
        assert keyword in code, (
            f"-VerifyOnly must wrap the canary in try/{keyword}: the restore has to run "
            "even when an Invoke-Nssm step exits mid-sequence, or the service is left "
            "on demand-start and pointed at the canary, dead after the next reboot"
        )

    opens_try = code.index("try")
    demand_start = code.index("Start SERVICE_DEMAND_START")
    finally_at = code.index("finally")
    restore_auto = code.index("Start SERVICE_AUTO_START")

    assert opens_try < demand_start < finally_at < restore_auto, (
        "the canary's demand-start must be applied inside a `try` whose `finally` "
        "restores auto-start; a restore that merely follows the mutation is skipped "
        "by the `exit` inside Fail()"
    )

    # Everything the canary re-points must come back, not just the start type.
    # A service left on `-m ops.verify_service_secret` boots into a one-shot
    # instead of the orchestrator, which is exactly as silent as demand-start.
    restore = code[finally_at:]
    for setting in ('"-m $EntryModule"', "AppExit Default Restart", "Start SERVICE_AUTO_START"):
        assert setting in restore, f"the finally block must restore {setting}"

    # The restore must NOT use Invoke-Nssm: that calls Fail -> exit, and an exit
    # raised while unwinding an earlier exit would abandon the remaining restore
    # steps and replace the operator's original error with a second one.
    assert "Invoke-Nssm" not in restore, (
        "the restore runs in a finally and must use bare `& $script:Nssm` so one "
        "failed step cannot abort the rest of the restore"
    )
    assert "RESTORE INCOMPLETE" in restore, (
        "a partial restore must be loud -- it leaves the machine in the state that "
        "does not survive a reboot"
    )


def test_the_canary_must_actually_start_and_must_name_itself(script_text):
    """
    CR-01, the PowerShell half. The seventh vacuous check in this phase.

    `-VerifyOnly` is item 1 of 07-OPERATOR-ACTIONS and its exit code is the gate
    on the full install, so a green that examined nothing is not merely useless
    -- it is the thing that says "proceed". Two lines made it vacuous:

      1. `& $script:Nssm start $ServiceName | Out-Null` was the ONE nssm call in
         this script whose exit code was never checked, in a script that routes
         every other one through `Invoke-Nssm`. A service that did not start
         produced a 12-second sleep, a stop that stopped nothing, and a verdict
         read entirely off history.
      2. The canary's environment carried `MEDIA_SERVICE_CONTEXT=1` but not
         WHICH service, so the report it feeds could not scope itself and passed
         a brand-new MediaSystemDashboard on the orchestrator's August run.

    Asserted against CODE ONLY, comments stripped, for the reason `code_lines`
    gives: five source scans in this phase have already matched a forbidden
    string inside the comment explaining that it is forbidden, and the comments
    above these very lines name `& $script:Nssm start`.
    """
    verify_block = script_text.split("if ($VerifyOnly)", 1)[1].split("exit $verdict", 1)[0]
    code = "\n".join(
        line for line in verify_block.splitlines() if not line.lstrip().startswith("#")
    )

    assert "Invoke-Nssm start $ServiceName" in code, (
        "the canary's start must go through Invoke-Nssm, which fails on a "
        "non-zero exit code -- otherwise a service that never started yields a "
        "sleep and a PASS read off older events"
    )
    assert "& $script:Nssm start" not in code, (
        "the unchecked bare start is back: a canary whose start is not verified "
        "cannot say anything about the service it was supposed to exercise"
    )
    assert "MEDIA_SERVICE_NAME=$ServiceName" in code, (
        "the canary must tell the event log WHICH service it ran as, or the "
        "report cannot tell this service's run from another service's"
    )
    assert "--service $ServiceName" in code, (
        "the report must be scoped to the service just started; an unscoped "
        "--report answers 'has ANY service ever read the secret'"
    )


# ---------------------------------------------------------------------------
# The canary, in the only context a test can reach
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_the_canary_reads_the_secret_and_records_it_from_the_interactive_context(
    clean_ops_tables, child_env
):
    conn = clean_ops_tables

    completed = subprocess.run(
        [str(VENV_PYTHON), "-m", "ops.verify_service_secret"],
        cwd=str(REPO_ROOT),
        env=child_env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert completed.returncode == 0, f"{completed.stdout}\n{completed.stderr}"

    rows = conn.execute(
        "SELECT detail FROM events WHERE category = 'service.secret_check'"
    ).fetchall()
    assert len(rows) == 1, "the canary must record exactly one row per run"

    detail = rows[0][0]
    if isinstance(detail, str):
        detail = json.loads(detail)

    assert detail["readable"] is True
    assert detail["secret_entry"] == verify_service_secret.CANARY_ENTRY
    assert detail["fingerprint"]

    # And it is honest about WHICH context it ran in. A canary that reported
    # `ran_under_service: true` from a terminal would make the elevated check
    # look already-done, which is the one lie that would defeat the whole
    # exercise.
    assert detail["ran_under_service"] is False
    assert detail["is_local_system"] is False
    assert detail["session_name"], "an interactive run has a SESSIONNAME"


def test_the_canary_never_records_the_secret_value():
    """T-01-22, at the one place a secret is deliberately handled outside db/."""
    result = verify_service_secret.run_canary()
    assert result["readable"] is True

    from ops.secrets import get_secret

    value = get_secret(verify_service_secret.CANARY_ENTRY)
    blob = json.dumps(result, default=str)
    assert value not in blob
    # The fingerprint is a truncated digest, not a prefix of the value.
    assert result["fingerprint"] not in value

    written = verify_service_secret.RESULT_FILE.read_text(encoding="utf-8")
    assert value not in written


def test_the_report_distinguishes_an_interactive_run_from_a_service_run():
    """
    The distinction the whole check rests on. `context_report` must not call
    itself a service context from a terminal, and must not call itself
    interactive from a service.
    """
    report = verify_service_secret.context_report()
    assert report["ran_under_service"] is False

    import os
    from unittest import mock

    service_like = {
        k: v
        for k, v in os.environ.items()
        if k != "SESSIONNAME"
    }
    service_like[verify_service_secret.SERVICE_CONTEXT_ENV] = "1"
    with mock.patch.dict(os.environ, service_like, clear=True):
        assert verify_service_secret.context_report()["ran_under_service"] is True

    # A MISSING SESSIONNAME, ON ITS OWN, IS NOT A SERVICE CONTEXT.
    #
    # This assertion used to demand the opposite -- "purely on the absence of a
    # session" -- and so encoded the bug rather than catching it. On 2026-08-31
    # an operator's elevated PowerShell had no SESSIONNAME, and `context_report`
    # duly announced `ran_under_service: true` from a terminal. That is the one
    # lie this module's own docstring says would "defeat the whole exercise":
    # the operator reads a canary claiming the SERVICE could reach the secret,
    # on the strength of a run that never left their shell, and ships an
    # untested deployment.
    #
    # Service context is now established POSITIVELY -- session 0, the installer's
    # env flag, or LocalSystem identity -- and anything else resolves to
    # interactive, which is the safe direction.
    no_session = {k: v for k, v in os.environ.items() if k != "SESSIONNAME"}
    no_session.pop(verify_service_secret.SERVICE_CONTEXT_ENV, None)
    with mock.patch.dict(os.environ, no_session, clear=True):
        report = verify_service_secret.context_report()
        assert report["session_name"] is None
        assert report["ran_under_service"] is False, (
            "an interactive shell without SESSIONNAME must NOT be reported as a "
            "service context -- that is the failure mode this check exists to "
            "prevent, and it reports success"
        )


def test_session_zero_is_a_service_context(monkeypatch):
    """
    The affirmative signal. Windows isolates services in session 0 and nothing
    interactive runs there, so it identifies a service without depending on an
    environment variable somebody may not have inherited.
    """
    import os
    from unittest import mock

    monkeypatch.setattr(verify_service_secret, "_session_id", lambda: 0)
    stripped = {k: v for k, v in os.environ.items() if k != "SESSIONNAME"}
    stripped.pop(verify_service_secret.SERVICE_CONTEXT_ENV, None)
    with mock.patch.dict(os.environ, stripped, clear=True):
        assert verify_service_secret.context_report()["ran_under_service"] is True


def test_an_undeterminable_session_resolves_to_interactive(monkeypatch):
    """
    `_session_id` returns None when the API is unavailable. Unknown must mean
    interactive: a service run misreported as interactive asks somebody to check
    again, while the reverse hides an untested deployment behind a green tick.
    """
    monkeypatch.setattr(verify_service_secret, "_session_id", lambda: None)
    assert verify_service_secret.context_report()["ran_under_service"] is False


def test_the_machine_account_is_recognised_as_local_system(monkeypatch):
    """
    `is_local_system` compared USERNAME against the LITERAL string
    "%COMPUTERNAME%$" -- an unexpanded placeholder that can never match anything.
    The service actually runs as WORKGROUP\\MOBILEDESK$, so LocalSystem detection
    had never once fired, and this module exists to catch precisely the case
    where ObjectName was not applied.
    """
    monkeypatch.setenv("COMPUTERNAME", "MOBILEDESK")
    monkeypatch.setenv("USERNAME", "MOBILEDESK$")
    report = verify_service_secret.context_report()
    assert report["is_local_system"] is True
    assert report["ran_under_service"] is True

    monkeypatch.setenv("USERNAME", "SYSTEM")
    assert verify_service_secret.context_report()["is_local_system"] is True

    monkeypatch.setenv("USERNAME", "dangh")
    assert verify_service_secret.context_report()["is_local_system"] is False


# ---------------------------------------------------------------------------
# CR-01: what the report is allowed to call a PASS
# ---------------------------------------------------------------------------


def _record_canary(conn, *, service_name, minutes_ago=0, readable=True):
    """
    Write one `service.secret_check` event, with control over its age.

    Inserted directly rather than through `log_event` because the age is the
    variable under test and `log_event` always stamps `now()`. The DETAIL shape
    is the one `run_canary` builds -- if that ever drifts, the tests below stop
    describing anything real, which is why `test_the_canary_records_which_
    service_it_ran_as` pins the field against the real writer.
    """
    conn.execute(
        "INSERT INTO events (ts, category, detail) "
        "VALUES (now() - make_interval(mins => %s), %s, %s)",
        (
            minutes_ago,
            "service.secret_check",
            json.dumps(
                {
                    "readable": readable,
                    "ran_under_service": True,
                    "service_name": service_name,
                    "username": "SYSTEM",
                    "fingerprint": "abc123def456",
                }
            ),
        ),
    )


def test_the_canary_records_which_service_it_ran_as(monkeypatch):
    """
    Pins the field the report matches on against the code that WRITES it.

    Without this the two halves could drift -- the report filtering on
    `service_name` while the canary recorded something else, or nothing -- and
    the visible symptom would be a gate that never passes, whose obvious fix is
    to remove the filter.
    """
    monkeypatch.setenv(verify_service_secret.SERVICE_NAME_ENV, "MediaSystemDashboard")
    assert verify_service_secret.context_report()["service_name"] == "MediaSystemDashboard"

    # From a terminal there is no service, and the honest answer is None -- not
    # a guess, and not a value that could accidentally match a real request.
    monkeypatch.delenv(verify_service_secret.SERVICE_NAME_ENV, raising=False)
    assert verify_service_secret.context_report()["service_name"] is None


def test_the_report_does_not_pass_one_service_on_another_services_canary(
    clean_ops_tables,
):
    """
    CR-01, the finding itself. D-56 introduced a second service; the gate could
    not tell them apart.

    The operator follows 07-OPERATOR-ACTIONS item 1, runs `-VerifyOnly` against
    the brand-new MediaSystemDashboard, and the report prints "PASS: a
    SERVICE-context run read the secret" -- on the strength of the ORCHESTRATOR's
    run. Same machine, different service, possibly a different account, and
    certainly a different install. The gate is in the operator's own
    instructions, so a green that means nothing is actively harmful: it is the
    output that says proceed.
    """
    conn = clean_ops_tables
    _record_canary(conn, service_name="MediaSystemOrchestrator")

    assert verify_service_secret.report(service_name="MediaSystemDashboard") == 1, (
        "the orchestrator's canary was accepted as proof about the dashboard"
    )
    # And the same event still proves what it really does prove.
    assert verify_service_secret.report(service_name="MediaSystemOrchestrator") == 0


def test_the_report_does_not_pass_on_a_canary_that_names_no_service(clean_ops_tables):
    """
    Absence is not a match. The same asymmetry `ran_under_service` was rewritten
    for in August, one field along.

    Every event written before CR-01 has no `service_name` at all, so the
    tempting `recorded is None or recorded == asked` would make the entire
    historical table count as proof about whatever service is asked about next
    -- which is precisely the bug, restored by the accommodating branch.
    """
    conn = clean_ops_tables
    _record_canary(conn, service_name=None)

    assert verify_service_secret.report(service_name="MediaSystemDashboard") == 1
    # An unscoped look-around still shows it. The scoping is the caller's
    # question, not a rewrite of what the event says.
    assert verify_service_secret.report(service_name=None) == 0


def test_the_report_does_not_pass_on_a_stale_canary(clean_ops_tables):
    """
    "Has this service EVER read the secret" is a different question from "can it
    read the secret after the change I just made", and only the second is worth
    gating an install on.

    The old query had `LIMIT 20` and no time bound, so a run from any point in
    history counted -- including one from before the ACL, the service account or
    the store changed underneath it. The installer starts the service, sleeps
    12s and reports, so the window is generous by three orders of magnitude for
    the intended flow and still refuses last month.
    """
    conn = clean_ops_tables
    _record_canary(
        conn,
        service_name="MediaSystemDashboard",
        minutes_ago=verify_service_secret.DEFAULT_MAX_AGE_MINUTES + 5,
    )

    assert verify_service_secret.report(service_name="MediaSystemDashboard") == 1
    # Widen the window and the very same row proves it -- so the refusal above
    # is the AGE and nothing else.
    assert (
        verify_service_secret.report(
            service_name="MediaSystemDashboard",
            max_age_minutes=verify_service_secret.DEFAULT_MAX_AGE_MINUTES + 60,
        )
        == 0
    )


def test_a_fresh_matching_unreadable_canary_is_still_not_a_pass(clean_ops_tables):
    """
    The negative control on the two new filters: right service, right age, and
    the secret was NOT readable. If this passed, the added scoping would have
    replaced the check rather than narrowed it.
    """
    conn = clean_ops_tables
    _record_canary(conn, service_name="MediaSystemDashboard", readable=False)

    assert verify_service_secret.report(service_name="MediaSystemDashboard") == 1


def test_the_canary_result_file_lands_somewhere_gitignored():
    """
    The fallback path matters most when the database is unreachable, which is
    exactly the failure being probed -- so it writes to disk. That file records
    a machine's username and a secret fingerprint, so it must not be committable.
    """
    ignored = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "logs/" in ignored
    assert verify_service_secret.RESULT_FILE.parent.name == "logs"
