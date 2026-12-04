r"""
Where the maintainer may not write, and the escapes it must not have.

The maintainer holds no file-write tools -- it returns structured edits and
`maintenance/guard.py` decides whether they may be applied. That makes every
rule here ordinary code with an ordinary test, rather than a permission set the
model is asked to respect.

The entries are specific things that would be bad, not categories that sound
risky, and the first one is the reason the module exists: `spend.refused` is a
health finding the maintainer reads, and the shortest way to make that finding
go away is to raise the spend cap.
"""

from __future__ import annotations

import pytest

from maintenance.guard import DENIED_PREFIXES, EditRefused, REPO_ROOT, check_edit_path


@pytest.mark.parametrize(
    "path",
    [
        "config/invariants.yaml",
        "publish/orchestrator.py",
        "publish/guard.py",
        "db/spend_guard.py",
        "ops/secrets.py",
        ".claude/settings.json",
        "tools/hooks/invariants_guard.py",
    ],
)
def test_the_protected_paths_are_refused(path):
    with pytest.raises(EditRefused):
        check_edit_path(path)


def test_the_spend_cap_is_unreachable_by_the_thing_that_reads_spend_findings():
    """
    Stated on its own because it is the single most predictable bad edit this
    system could make. `spend.refused` is one of `ops.health`'s findings; an
    agent optimising to clear a finding will reach for the cap.
    """
    with pytest.raises(EditRefused, match="protected"):
        check_edit_path("config/invariants.yaml")


@pytest.mark.parametrize(
    "escape",
    [
        "ops/../config/invariants.yaml",
        "config\\invariants.yaml",
        "./config/invariants.yaml",
        "generation/../../media/config/invariants.yaml",
    ],
)
def test_the_path_is_canonicalised_before_it_is_tested(escape):
    """
    A prefix test against an un-normalised string is not a control. Separators,
    `..` segments and a leading `./` all have to become one spelling first --
    the lesson the runtime invariants hook already learned the hard way.
    """
    with pytest.raises(EditRefused):
        check_edit_path(escape)


def test_a_path_outside_the_repository_is_refused():
    with pytest.raises(EditRefused, match="outside the repository"):
        check_edit_path("/etc/passwd" if REPO_ROOT.drive == "" else "C:/Windows/x.py")


def test_only_python_is_writable():
    """
    A fix needing a config, migration or shell change is one a human makes.
    An allowlist says that more clearly than a denylist of everything else.
    """
    for path in ("db/migrations/019_x.sql", "ops/install_service.ps1", "notes.md"):
        with pytest.raises(EditRefused, match="suffix"):
            check_edit_path(path)


def test_ordinary_source_and_tests_are_allowed():
    """
    The denylist has to leave the maintainer somewhere to work -- including
    tests, because the patch's whole contract is a test that fails without it.
    """
    # `maintenance/proof.py` WAS in this list. Removed 2026-10-02, when patches
    # began applying WITHOUT review: an agent that can edit its own proof gate
    # or guard has neither. `maintenance/` is now on the denylist.
    for path in (
        "metrics/collector.py",
        "generation/gameplay.py",
        "tests/test_gameplay.py",
    ):
        assert check_edit_path(path).is_absolute()


@pytest.mark.parametrize("path", [
    "agents/options.py", "agents/roster.py", "tools/hooks/gates.py",
    "tools/hooks/path_confinement.py", "maintenance/guard.py",
    "maintenance/approval.py", "config/settings.py", "publish/orchestrator.py",
    "connectors/ports.py", "community/replies.py", "community/outbound_check.py",
    "ops/secrets.py", "ops/health.py", "orchestrator/agent_stage.py",
    "db/client.py", "notify/telegram.py", "generation/../agents/options.py",
    "tests/../connectors/x.py", "setup.py",
])
def test_inc0008_writes_outside_the_allowlist_are_refused(path):
    """INC-0008 / D-0117: the write surface is an allowlist, not a denylist."""
    with pytest.raises(EditRefused):
        check_edit_path(path)


def test_an_empty_path_is_refused():
    for value in ("", "   ", None):
        with pytest.raises(EditRefused):
            check_edit_path(value)


def test_the_denylist_names_the_files_it_claims_to():
    """
    Non-vacuity: a rule protecting a path that does not exist protects nothing,
    and a rename would leave exactly that, silently.
    """
    for prefix in DENIED_PREFIXES:
        if prefix.endswith("/"):
            continue
        if prefix == ".git/":
            continue
        assert (REPO_ROOT / prefix).exists(), (
            f"{prefix} is on the denylist but does not exist; the rule guards "
            f"nothing and a rename would not be noticed"
        )
