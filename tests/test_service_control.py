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

import pytest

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


# ---------------------------------------------------------------------------
# Restarting: the guards, not the restart
# ---------------------------------------------------------------------------


class _Conn:
    """A connection stub that answers only the two counts and the sha query."""

    def __init__(self, *, stages=0, jobs=0, sha="abc123"):
        self._stages, self._jobs, self._sha = stages, jobs, sha
        self.committed = False
        self.logged = []

    def execute(self, sql, params=None):
        text = " ".join(sql.split())
        if "pipeline_stages" in text:
            return _Row((self._stages,))
        if "generation_jobs" in text:
            return _Row((self._jobs,))
        if "orchestrator.started" in text:
            return _Row((self._sha,))
        return _Row((0,))

    def commit(self):
        self.committed = True


class _Row:
    def __init__(self, row):
        self._row = row

    def fetchone(self):
        return self._row


def test_a_restart_is_refused_while_a_generation_is_in_flight():
    """
    A REFUSAL, NOT A WARNING.

    Item 173 was lost on 2026-09-25 when a ten-second credit-balance blip killed
    a run mid-render: the item went terminal holding an unfinished variant and
    retry budget it never got to spend. An automatic restart is an interruption
    somebody chose, so it checks before it interrupts.
    """
    with pytest.raises(service_control.WorkInFlight) as excinfo:
        service_control.restart_orchestrator(
            _Conn(jobs=1), reason="deploying a fix"
        )
    assert "generation_jobs_in_flight" in str(excinfo.value)


def test_a_restart_needs_a_reason():
    """
    `ops/regenerate.py` and `ops/publish_recover.py` both refuse an unevidenced
    act for this reason: an automated process doing something to production
    with no account of why is indistinguishable from a loop.
    """
    with pytest.raises(service_control.RestartRefused):
        service_control.restart_orchestrator(_Conn(), reason="   ")


def test_work_in_flight_reports_nothing_when_idle():
    assert service_control.work_in_flight(_Conn()) == {}
    assert service_control.work_in_flight(_Conn(stages=2, jobs=3)) == {
        "stages_running": 2,
        "generation_jobs_in_flight": 3,
    }


def test_the_maintainer_cannot_reach_the_restart():
    """
    THE BOUNDARY, asserted on imports rather than trusted to a docstring.

    The maintainer's charter forbids restarting the service, and the argument is
    measured: on 2026-09-23 four defects were fixed by its own loop and the
    diagnosis was wrong on three at first pass. An unattended agent that can
    patch AND restart can put a wrong diagnosis into production between two
    alerts -- and the step after "restart the service" here is "publish to real
    brand accounts".

    Checked as a property of the source, so adding the import is a visible act
    rather than something that happens. IMPORTS, not mentions: `guard.py` names
    `ops/service_control.py` in order to forbid patching it, and a substring
    check failed on the very file enforcing the boundary (2026-10-27).
    """
    import ast
    import pathlib

    import maintenance

    def _imports_it(path: pathlib.Path) -> bool:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and "service_control" in (node.module or ""):
                return True
            if isinstance(node, ast.Import) and any("service_control" in a.name for a in node.names):
                return True
        return False

    root = pathlib.Path(maintenance.__file__).parent
    offenders = [path.name for path in root.glob("*.py") if _imports_it(path)]
    assert not offenders, (
        f"maintenance modules now reach for the restart helper: {offenders}. "
        f"If that is deliberate, the charter needs changing first -- see "
        f"docs/service-restart-permission.md"
    )


# ---------------------------------------------------------------------------
# Registering an asset before it has anything to post
# ---------------------------------------------------------------------------


def test_a_new_asset_can_be_registered_as_draft(clean_b5_tables):
    """
    DRAFT IS THE ONLY SAFE STATE FOR AN ASSET WITH NO RECORD.

    All five pipelines select `WHERE status = 'active'`, and
    `compliance.load_asset_record` refuses to default -- "compliance rules
    cannot be defaulted". So an active asset with no `config/assets/<slug>.yaml`
    fails at the first gate of the first tick, and of every tick after it.

    Three assets were registered this way on 2026-09-27, before their channels
    existed in Zernio and before anyone had written down what they are.
    """
    from ops.seed_channels import seed

    conn = clean_b5_tables
    # `seed` returns the REFUSAL COUNT, not the id -- the asset is looked up by
    # the slug it was given.
    assert seed(
        conn, slug="probe-asset", name="Probe", channels=[], update=False,
        status="draft",
    ) == 0
    asset_id, status = conn.execute(
        "SELECT id, status FROM assets WHERE slug = 'probe-asset'"
    ).fetchone()
    assert status == "draft"

    # And no channels were invented for it.
    channels = conn.execute(
        "SELECT count(*) FROM channels WHERE asset_id = %s", (asset_id,)
    ).fetchone()[0]
    assert channels == 0


def test_re_seeding_does_not_change_an_existing_assets_status(clean_b5_tables):
    """
    Adding a channel later must not promote a draft into the live rotation.

    This is the shape of mistake `--update`'s refusal already guards against
    elsewhere in this script: a re-run of a half-remembered command should not
    change something nobody asked it to change.
    """
    from ops.seed_channels import seed

    conn = clean_b5_tables
    seed(
        conn, slug="probe-asset", name="Probe", channels=[], update=False,
        status="draft",
    )
    seed(
        conn, slug="probe-asset", name="Probe", channels=[], update=False,
        status="active",
    )
    status = conn.execute(
        "SELECT status FROM assets WHERE slug = 'probe-asset'"
    ).fetchone()[0]
    assert status == "draft", (
        "re-seeding promoted a draft asset into the live rotation"
    )
