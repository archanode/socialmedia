"""
`ops/install_service.ps1` installs A service, not THE service.

Read this before trusting a green run.

CAN prove: that the script has no way to pick a service for you. No default
    `$ServiceName`, no default `$EntryModule`, and no literal `"orchestrator.main"`
    left at any call site that configures a service.

CANNOT prove: that installing either service works. That needs elevation, a real
    NSSM, and a machine whose live `MediaSystemOrchestrator` is not something a
    test runner should be touching -- `tests/test_service_setup.py`'s own module
    docstring makes the same admission, and the 2026-08-31 incident it records
    (a `pytest` run from an admin shell reconfigured the live service and left it
    STOPPED) is why nothing here executes the script at all. These tests read it
    as text.

WHY THIS FILE EXISTS SEPARATELY FROM tests/test_service_setup.py

    That module asserts the service definition is COMPLETE -- every line the
    running service depends on is still present. This one asserts something the
    opposite shape: that a specific line is ABSENT and cannot come back. Before
    2026-09-08 there was exactly one service, so `$ServiceName`'s default silently
    WAS the orchestrator, and that was correct. D-56 adds a second service, and
    from that moment the same default is a loaded gun: a forgotten flag
    reconfigures the LIVE pipeline to run the dashboard's module, and a mistyped
    one installs a third service. Neither says anything until a reboot fails to
    bring the orchestrator back.

    A default is the kind of thing someone re-adds months later to make a command
    shorter to type. This file is what stops that being quiet.
"""

from __future__ import annotations

import re

import pytest

from tests.conftest import REPO_ROOT

SCRIPT = REPO_ROOT / "ops" / "install_service.ps1"


@pytest.fixture(scope="module")
def script_text() -> str:
    return SCRIPT.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def param_block(script_text: str) -> str:
    """
    The `param(...)` block only.

    Bounded deliberately, and the same lesson `test_service_setup.py` records
    twice: a substring search over a region you did not delimit will happily
    match prose in a comment three hundred lines away. `-EntryModule` is
    mentioned in the doc comment, in a Fail() message and in the dashboard
    example -- none of which declares a parameter.
    """
    assert "param(" in script_text, "the script has no param() block at all"
    body = script_text.split("param(", 1)[1].split("\n)", 1)[0]
    return body


def _code_lines(text: str) -> list[str]:
    """
    Executable lines only. Both comment forms dropped, and the BLOCK form is not
    optional here.

    `tests/test_service_setup.py`'s version drops `#` lines only, which is enough
    for what it asserts. This module asserts that certain strings appear ONLY in
    documentation -- and this script's documentation is a `<# ... #>` block whose
    lines do not start with `#`. Dropping line comments alone would classify the
    dashboard's documented example command as executable code and fail the very
    test that requires it to exist.
    """
    lines: list[str] = []
    in_block = False
    for line in text.splitlines():
        stripped = line.strip()
        if in_block:
            if "#>" in stripped:
                in_block = False
            continue
        if stripped.startswith("<#"):
            if "#>" not in stripped[2:]:
                in_block = True
            continue
        if not stripped or stripped.startswith("#"):
            continue
        lines.append(line)
    return lines


def test_the_install_script_exists():
    assert SCRIPT.exists(), f"{SCRIPT} is missing"


# ---------------------------------------------------------------------------
# The four assertions the plan turns on
# ---------------------------------------------------------------------------


def test_required_params_service_name_has_no_default(param_block):
    """
    `$ServiceName` must not be assigned a literal anywhere in `param()`.

    This is the whole point of the change. `[string] $ServiceName =
    "MediaSystemOrchestrator"` meant that omitting the flag targeted the live
    orchestrator, which was right with one service and is a silent wrong-target
    install with two.
    """
    code = "\n".join(_code_lines(param_block))

    assert "$ServiceName" in code, "-ServiceName is not declared as a parameter at all"
    assert not re.search(r"\$ServiceName\s*=", code), (
        "$ServiceName must have NO default in param(). A default means a "
        "forgotten -ServiceName silently reconfigures whichever service the "
        "default names -- on this machine, the live pipeline (D-56)."
    )
    # Belt and braces: the old default string must not survive as a fallback
    # anywhere in executable code (a doc comment naming it is fine and expected).
    for line in _code_lines(param_block):
        assert '"MediaSystemOrchestrator"' not in line, (
            f"the old default is back in param(): {line.strip()!r}"
        )


def test_required_params_entry_module_is_declared_and_has_no_default(param_block):
    """
    `-EntryModule` is what makes this "install A service" rather than "install
    the orchestrator, with the name swapped". Without it the script would still
    hardcode which PROGRAM runs, and a dashboard install would produce a second
    orchestrator under a different name -- the failure that is harder to spot
    than a crash, because both services start cleanly.
    """
    code = "\n".join(_code_lines(param_block))

    assert re.search(r"\[string\]\s*\$EntryModule", code), (
        "-EntryModule must be declared in param() as a [string]"
    )
    assert not re.search(r"\$EntryModule\s*=", code), (
        "$EntryModule must have NO default -- a default entry module is the same "
        "hazard as a default service name, one layer down"
    )


def test_required_params_are_enforced_by_fail_not_by_a_mandatory_prompt(script_text):
    """
    A missing argument must EXIT 1, not prompt.

    `[Parameter(Mandatory = $true)]` makes PowerShell ask for the value on the
    console. For a human at an elevated prompt that is merely mildly convenient;
    for anything wrapping this script -- a batch file, a scheduled task, an
    operator following a runbook by pasting -- it is a hang with no output, and a
    stall is not distinguishable from work in progress. The script already
    reasons this way about `Fail` vs `throw` (a top-level throw exits 0, so a
    wrapper reads a refusal as success); a prompt is the third state, and it is
    the worst of the three.
    """
    code = "\n".join(_code_lines(script_text))

    assert not re.search(r"Mandatory\s*=\s*\$true", code), (
        "Mandatory prompts for a missing value; use an explicit Fail() so a "
        "missing argument exits 1 with a message instead of stalling"
    )

    guards = [line for line in _code_lines(script_text) if "Fail " in line or "Fail(" in line]
    assert any("-ServiceName is required" in line for line in guards), (
        "no Fail() guard refuses a missing -ServiceName"
    )
    assert any("-EntryModule is required" in line for line in guards), (
        "no Fail() guard refuses a missing -EntryModule"
    )


def test_required_params_drive_the_nssm_install_call(script_text):
    """
    The install and the AppParameters set must both name `$EntryModule`.

    Asserted on CODE, comments stripped: the doc comment quotes
    `-EntryModule orchestrator.main` as the orchestrator's own example, which a
    raw search for the literal would flag as the bug it is documenting.
    """
    code = _code_lines(script_text)

    install = [line for line in code if re.search(r"Invoke-Nssm\s+install\s", line)]
    assert install, "no `Invoke-Nssm install` call site found"
    for line in install:
        assert "$EntryModule" in line, (
            f"the install call must run $EntryModule, not a literal: {line.strip()!r}"
        )
        assert "orchestrator.main" not in line, (
            f"a literal entry module survives at the install site: {line.strip()!r}"
        )

    app_params = [line for line in code if re.search(r"AppParameters", line)]
    assert app_params, "no AppParameters line found"
    # ops.verify_service_secret is the -VerifyOnly canary and is SUPPOSED to be a
    # literal -- it is the same one-shot module whichever service is being proven.
    for line in app_params:
        if "ops.verify_service_secret" in line:
            continue
        assert "$EntryModule" in line, (
            f"AppParameters must be built from $EntryModule: {line.strip()!r}"
        )
        assert "orchestrator.main" not in line, (
            f"a literal entry module survives in AppParameters: {line.strip()!r}"
        )


def test_required_params_the_dashboard_install_is_documented_but_not_executed(
    script_text,
):
    """
    D-56's second service must be *written down* in the script that installs it,
    because the operator reading this file is the one who will run it -- and
    documented as a command to run by hand, never as something this script or any
    test performs. `07-OPERATOR-ACTIONS.md` item 1 is the authority; this is the
    pointer to it from the place it will actually be needed.
    """
    assert "MediaSystemDashboard" in script_text, (
        "the dashboard's install is not documented anywhere in the script"
    )
    assert "dashboard.main" in script_text

    example = [
        line
        for line in script_text.splitlines()
        if "MediaSystemDashboard" in line and "install_service.ps1" in line
    ]
    assert example, (
        "the dashboard example must be a full example command line, not a bare "
        "mention of the service name"
    )

    # And it must stay documentation. No executable line may name the dashboard:
    # the script's job is to install whichever service it was ASKED for.
    for line in _code_lines(script_text):
        if "MediaSystemDashboard" in line or "dashboard.main" in line:
            assert line.lstrip().startswith(("Fail ", "Write-")), (
                f"an executable line names the dashboard specifically: {line.strip()!r}"
            )


# ---------------------------------------------------------------------------
# The half that a naive parameterization gets wrong (07-RESEARCH Pitfall 3)
# ---------------------------------------------------------------------------


def test_required_params_survive_the_verify_only_restore(script_text):
    """
    `-VerifyOnly` re-points the service at the canary and puts it back in a
    `finally`. The restore used to put back the literal `-m orchestrator.main`.

    That was correct while one service existed, and is the exact trap Pitfall 3
    warns about: a `-VerifyOnly` run against `MediaSystemDashboard` would
    "restore" it to running the ORCHESTRATOR -- two copies of the pipeline on one
    machine, from the one flag whose entire promise is that it changes nothing.

    Bounded to the -VerifyOnly block and comment-stripped, for the reason
    `test_service_setup.py` documents twice: splitting on a word that also
    appears in prose, or running past `exit $verdict` into the full-install
    section, produces a test that passes on the strength of a line somewhere
    else entirely.
    """
    verify_block = script_text.split("if ($VerifyOnly)", 1)[1].split("exit $verdict", 1)[0]
    code = "\n".join(_code_lines(verify_block))

    assert "finally" in code, "the -VerifyOnly restore must run from a finally (WR-10)"
    restore = code[code.index("finally"):]

    assert '"-m $EntryModule"' in restore, (
        "the finally must restore -m $EntryModule, not a hardcoded module"
    )
    assert "orchestrator.main" not in restore, (
        "a literal orchestrator.main in the restore means -VerifyOnly against the "
        "dashboard would leave it running the pipeline"
    )


def test_the_subagent_cap_question_is_answered_in_writing(script_text):
    """
    REQ-009's caps on a service that spawns no subagents: 07-RESEARCH left this
    open, and BOTH silent answers are wrong (T-07-10). Copying the block without
    thinking and deleting it without thinking look identical in a diff.

    The decision itself is not asserted here -- a test cannot tell a good call
    from a bad one. What it asserts is that a decision was WRITTEN DOWN next to
    the code, so the next editor inherits the reasoning instead of re-deriving it
    or guessing.
    """
    lowered = script_text.lower()
    assert "req-009" in lowered or "subagent" in lowered
    assert "dashboard.main" in script_text, (
        "the subagent-cap decision must name the service it is about"
    )
    # The two cap variables are still set -- applying a ceiling is the fail-safe
    # direction, omitting it is the fail-open one. If someone later removes them
    # for the dashboard, test_service_setup.py's own cap test fails too.
    assert "CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH" in script_text
    assert "CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS" in script_text


def test_the_log_file_is_steerable_so_two_services_need_not_share_one(script_text):
    """
    Two services appending to `logs\\service.log` is not a crash -- it is worse:
    a uvicorn traceback appearing in the file an operator reads to diagnose the
    PIPELINE. `-LogFile` exists so the dashboard can be pointed elsewhere.

    Deliberately NOT fail-closed like -ServiceName, and the asymmetry is the
    point: forgetting -LogFile costs interleaved lines, forgetting -ServiceName
    reconfigures the live orchestrator. The default stays the path HANDOFF.md and
    the running service already use.
    """
    param_code = "\n".join(
        _code_lines(script_text.split("param(", 1)[1].split("\n)", 1)[0])
    )
    assert re.search(r"\[string\]\s*\$LogFile", param_code), (
        "-LogFile must be a parameter, or the second service has no way to get "
        "its own log"
    )
    assert 'Join-Path $LogDir "service.log"' in script_text, (
        "the default log path must remain logs\\service.log -- it is where the "
        "RUNNING orchestrator writes and what HANDOFF.md tells an operator to read"
    )
