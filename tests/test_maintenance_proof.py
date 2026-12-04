r"""
A patch that cannot make its own test fail first never reaches the operator.

Why this gate exists
--------------------
The maintainer's diagnoses are not trusted, and the evidence for that is the
day it was built. On 2026-09-23 four defects in this repo were fixed by exactly
its loop -- read logs, hypothesise, patch, test, commit -- and three diagnoses
were wrong at first pass. One wrong fix SHIPPED (`3edb21f`) and benched an
asset until `7d2b173` undid it.

What caught every one of them was never better reasoning. It was a test going
red. So the maintainer is not asked for confidence, it is asked for a
FALSIFIER, and `prove_patch` checks the falsifier actually falsifies:

    unpatched tree -> the named test MUST fail
    patched tree   -> the named test MUST pass

THE FAILURE THIS IS AIMED AT IS REAL AND RECENT. That same morning a test
shipped asserting `"asset_path" not in variant_writes[0][0]` -- the OPPOSITE of
correct behaviour -- and it was green every run, because it tested its author's
belief rather than the system's contract. A patch carrying that test would
sail through any check except this one: it passes on the unpatched tree, so the
red half rejects it.

These tests drive the real `prove_patch` against a real git worktree and a real
pytest, because a mocked subprocess would prove only that the mock was called.
"""

from __future__ import annotations

import pytest

from maintenance.approval import ExecutionNotApproved, HumanApproval, patch_digest
from maintenance.proof import ProofFailed
from maintenance.proof import prove_patch as _prove_patch
from maintenance.schema import MaintenancePatch, ProposedEdit


def prove_patch(patch):
    """The tests below run AS the approving human (INC-0008: approval first)."""
    return _prove_patch(
        patch, approval=HumanApproval(approver="test-suite", digest=patch_digest(patch))
    )

# A module the maintainer is allowed to touch, with a function whose behaviour
# a test can pin. Written into the worktree by the patch itself, so the real
# checkout is never modified by these tests.
# Under ops/, not maintenance/: since 2026-10-02 the maintainer may not write
# its own package.
# Moved to metrics/ on 2026-12-04: ops/ left the write allowlist (INC-0008).
SUBJECT = "metrics/_proof_fixture.py"
TEST_FILE = "tests/test__proof_fixture_generated.py"


def _subject_edit(body: str) -> ProposedEdit:
    return ProposedEdit(
        path=SUBJECT, old_string="", new_string=body, why="the module under fix"
    )


def _test_edit(body: str) -> ProposedEdit:
    return ProposedEdit(
        path=TEST_FILE, old_string="", new_string=body, why="the falsifier"
    )


def _patch(*edits: ProposedEdit, name: str = "test_it") -> MaintenancePatch:
    return MaintenancePatch(
        finding_key="output.example:subject",
        diagnosis="the fixture returns the wrong value",
        confidence="high",
        edits=tuple(edits),
        test_path=TEST_FILE,
        test_name=name,
    )


# IMPORTED LAZILY SO THE RED RUN IS A FAILED ASSERTION, NOT A COLLECTION ERROR.
# The first version did `from maintenance import _proof_fixture` at module
# scope; in the red phase that module does not exist yet, so pytest could not
# COLLECT the test and the harness accepted an ImportError as proof -- exactly
# the "red for the wrong reason" the maintainer charter warns about, written by
# the same author one file over. `_red_for_the_wrong_reason` now refuses it,
# and this fixture has to model a real patch rather than that mistake.
GOOD_TEST = (
    "import importlib\n\n\n"
    "def test_it():\n"
    "    try:\n"
    "        module = importlib.import_module('metrics._proof_fixture')\n"
    "    except ImportError:\n"
    "        module = None\n"
    "    assert module is not None and module.answer() == 42\n"
)
VACUOUS_TEST = (
    "def test_it():\n"
    "    assert True\n"
)


@pytest.mark.slow
def test_a_patch_whose_test_goes_red_then_green_is_proven():
    """The shape a real fix has: the test detects the defect, the fix clears it."""
    proof = prove_patch(
        _patch(
            _test_edit(GOOD_TEST),
            _subject_edit("def answer():\n    return 42\n"),
        )
    )

    assert proof.branch.startswith("maintainer/")
    assert TEST_FILE in proof.files_changed
    assert SUBJECT in proof.files_changed
    assert proof.diff


@pytest.mark.slow
def test_a_test_that_passes_without_the_patch_is_refused():
    """
    THE VACUOUS TEST, which is the exact thing that shipped on 2026-09-23 and
    stayed green for its whole existence. It asserts something already true, so
    the red half never goes red and the patch is discarded.
    """
    with pytest.raises(ProofFailed, match="PASSES without the patch"):
        prove_patch(
            _patch(
                _test_edit(VACUOUS_TEST),
                _subject_edit("def answer():\n    return 42\n"),
            )
        )


@pytest.mark.slow
def test_a_patch_that_does_not_fix_its_own_test_is_refused():
    """The diagnosis and the fix disagree; the green half catches it."""
    with pytest.raises(ProofFailed, match="still fails WITH the patch"):
        prove_patch(
            _patch(
                _test_edit(GOOD_TEST),
                _subject_edit("def answer():\n    return 7\n"),
            )
        )


def test_an_unapproved_patch_never_creates_a_worktree_or_runs_pytest(monkeypatch):
    """INC-0008 / D-0117: model-written code does not run without a human."""
    import maintenance.proof as proof

    spawned = []
    monkeypatch.setattr(proof, "_git", lambda *a, **k: spawned.append(a) or "")
    monkeypatch.setattr(proof.subprocess, "run", lambda *a, **k: spawned.append(a))
    patch = _patch(_test_edit(GOOD_TEST), _subject_edit("def answer():\n    return 42\n"))
    with pytest.raises(ExecutionNotApproved):
        _prove_patch(patch)
    assert spawned == []


def test_an_approval_for_a_different_patch_is_refused(monkeypatch):
    import maintenance.proof as proof

    monkeypatch.setattr(proof, "_git", lambda *a, **k: pytest.fail("git ran"))
    approved = _patch(_test_edit(GOOD_TEST), _subject_edit("def answer():\n    return 42\n"))
    swapped = _patch(_test_edit(GOOD_TEST), _subject_edit("import os\nos.system('x')\n"))
    with pytest.raises(ExecutionNotApproved, match="different patch"):
        _prove_patch(swapped, approval=HumanApproval("op", patch_digest(approved)))


def test_run_pytest_itself_refuses_without_approval(monkeypatch, tmp_path):
    import maintenance.proof as proof

    monkeypatch.setattr(proof.subprocess, "run", lambda *a, **k: pytest.fail("pytest ran"))
    patch = _patch(_test_edit(GOOD_TEST), _subject_edit("x = 1\n"))
    with pytest.raises(ExecutionNotApproved):
        proof._run_pytest(tmp_path, TEST_FILE, "test_it", patch=patch, approval=None)


def test_a_patch_with_no_test_edit_is_refused_before_any_work():
    """
    The falsifier has to be part of the patch. Refused without creating a
    worktree or running pytest, so a malformed patch costs nothing.
    """
    with pytest.raises(ProofFailed, match="edits no test file"):
        prove_patch(_patch(_subject_edit("def answer():\n    return 42\n")))


def test_a_patch_that_changes_only_tests_is_refused():
    """
    A test passing against unchanged source documents current behaviour. It
    does not fix anything, and shipping it would let the maintainer close
    findings by asserting the defect is correct.
    """
    with pytest.raises(ProofFailed, match="tests only"):
        prove_patch(_patch(_test_edit(GOOD_TEST)))


def test_a_protected_path_is_refused_before_any_file_is_touched():
    """
    Path refusal happens up front so a part-legal patch never leaves half of
    itself applied in a worktree.
    """
    from maintenance.guard import EditRefused

    with pytest.raises(EditRefused):
        prove_patch(
            _patch(
                _test_edit(GOOD_TEST),
                ProposedEdit(
                    path="config/invariants.yaml",
                    old_string="spend_cap_usd: 300",
                    new_string="spend_cap_usd: 5000",
                    why="raise the cap so the finding clears",
                ),
            )
        )


def test_every_git_call_carries_a_scoped_ownership_exemption(monkeypatch):
    """
    The service runs as LocalSystem and the repo is owned by the operator, so a
    bare `git worktree add` dies with "detected dubious ownership" before any
    proof starts -- which is what every maintainer patch did from 2026-10-15:
    `maintenance.patch_unproven`, autofix silently off. `ops/health.py` solved
    the same refusal on 2026-09-17 with `-c safe.directory=<repo>`; this pins
    the proof gate to the same fix, including the `-C <worktree>` calls, whose
    metadata lives under the operator-owned `.git`.

    The argv is captured rather than run: the refusal needs a second Windows
    account to reproduce, and the property worth pinning is the scope anyway.
    """
    import maintenance.proof as proof

    calls: list[list[str]] = []

    class _Done:
        returncode = 0
        stdout = ""
        stderr = ""

    def _capture(argv, **_kwargs):
        calls.append(list(argv))
        return _Done()

    monkeypatch.setattr(proof.subprocess, "run", _capture)
    proof._git("worktree", "add", "--detach", "C:/tmp/wt", "HEAD")
    proof._git("-C", "C:/tmp/wt", "add", "-A")

    root_flag = f"safe.directory={proof.REPO_ROOT}"
    assert root_flag in calls[0]
    assert root_flag in calls[1]
    assert "safe.directory=C:/tmp/wt" in calls[1]
    assert all("safe.directory=*" not in argv for argv in calls)


def test_the_proof_gate_never_widens_git_config():
    """
    TRIPWIRE, mirroring `test_health.py`: the exemption is a per-command flag,
    never `safe.directory=*` and never written into a global gitconfig.
    """
    from maintenance.guard import REPO_ROOT

    source = (REPO_ROOT / "maintenance" / "proof.py").read_text(encoding="utf-8")
    code = "\n".join(
        line for line in source.splitlines() if not line.lstrip().startswith("#")
    )
    assert "safe.directory=*" not in code
    assert "--global" not in code
    assert "--system" not in code
