"""
A patch is worth nothing without a test that fails without it.

THE MODULE THIS PACKAGE EXISTS FOR. The maintainer's diagnoses are not trusted
and should not be: on 2026-09-23 three of four were wrong at first pass, and
the one that shipped wrong (`3edb21f`) benched an asset for hours. What caught
every one of them was not better reasoning. It was a test going red.

So this runs the named test TWICE and requires both answers:

    unpatched tree  ->  the test MUST fail      (it is a real falsifier)
    patched tree    ->  the test MUST pass      (the patch actually fixes it)

A test that passes on the unpatched tree proves nothing -- it would have gone
green before the maintainer touched anything. That is not a hypothetical
failure mode: on the morning of 2026-09-23 a test shipped asserting
`"asset_path" not in variant_writes[0][0]`, which was the OPPOSITE of the
correct behaviour, and it was green in every run because it tested its author's
belief rather than the system's contract. THIS GATE IS THAT TEST'S ANTIDOTE,
and it is mechanical: no judgement, no prompt, just two pytest exits.

WHY A WORKTREE AND NOT A STASH. `git stash` mutates the checkout the live
orchestrator is importing from. The service runs from this same directory, so
stashing to run the red half would, for the length of a pytest run, serve a
half-patched module to whatever the scheduler fired in the meantime. A
worktree is a separate directory sharing the object store: the red and green
runs happen somewhere the running system never reads.
"""

from __future__ import annotations

import dataclasses
import shutil
import subprocess
import tempfile
import pathlib
from typing import Sequence

from maintenance.approval import HumanApproval, require_approval
from maintenance.guard import REPO_ROOT, check_edit_path
from ops.child_env import git_env
from maintenance.schema import MaintenancePatch, ProposedEdit

__all__ = [
    "PatchProof",
    "ProofFailed",
    "apply_edits",
    "prove_patch",
]

#: How long one pytest invocation may run. A maintainer patch touches one
#: module and names one test; a run that exceeds this is selecting far more
#: than it claimed, and waiting on it blocks the scheduler thread.
#:
#: WAS 900 AND THAT HID A DEADLOCK. `tests/conftest.py` takes a session-level
#: advisory lock, so pytest-inside-pytest had the outer session holding it and
#: the inner one polling forever -- three proof tests sat at the full timeout
#: for 45 minutes before failing. `MEDIA_TESTS_NESTED` is the fix; this is the
#: backstop, and it is short enough that the next such collision is obvious
#: within minutes rather than after lunch.
TEST_TIMEOUT_SECONDS = 300


class ProofFailed(RuntimeError):
    """The patch did not earn its way to a human."""


@dataclasses.dataclass(frozen=True)
class PatchProof:
    """
    The evidence shown to the operator. Every field is an observation.

    `red_output` and `green_output` are kept because the operator's question on
    seeing a proposed patch is "what exactly failed", and a summary written by
    the thing being reviewed is the one thing that must not stand in for it.
    """

    branch: str
    diff: str
    red_output: str
    green_output: str
    files_changed: tuple[str, ...]

    @property
    def summary(self) -> str:
        return (
            f"{len(self.files_changed)} file(s): "
            f"{', '.join(self.files_changed)}"
        )


def apply_edits(
    edits: Sequence[ProposedEdit], *, root: pathlib.Path
) -> tuple[str, ...]:
    """
    Apply anchored replacements under `root`. Returns the paths changed.

    EXACTLY ONCE OR REFUSE. An `old_string` matching twice is ambiguous and an
    `old_string` matching zero times is stale -- the model read a file that has
    since changed, which is the normal case for a maintainer running hours
    after its findings were collected. Both raise rather than guessing, for the
    reason `ProposedEdit` gives: a patch program that guesses which hunk was
    meant is how a fix lands in the wrong function.

    A new file is created when `old_string` is empty-after-strip and the target
    does not exist, which is how the maintainer writes the test that proves its
    own patch. It cannot overwrite an existing file that way.
    """
    changed: list[str] = []
    for edit in edits:
        absolute = check_edit_path(edit.path)
        relative = absolute.relative_to(REPO_ROOT).as_posix()
        target = root / relative

        if not target.exists():
            if edit.old_string.strip():
                raise ProofFailed(
                    f"{relative} does not exist, but the edit anchors on "
                    f"existing text. The maintainer read a file that is no "
                    f"longer there."
                )
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(edit.new_string, encoding="utf-8")
            changed.append(relative)
            continue

        body = target.read_text(encoding="utf-8")
        occurrences = body.count(edit.old_string)
        if occurrences == 0:
            raise ProofFailed(
                f"{relative}: the anchor text was not found. The file has "
                f"changed since the maintainer read it, or the anchor was "
                f"reconstructed rather than quoted."
            )
        if occurrences > 1:
            raise ProofFailed(
                f"{relative}: the anchor text appears {occurrences} times, so "
                f"which one was meant is a guess. The edit must quote enough "
                f"surrounding lines to be unique."
            )
        target.write_text(
            body.replace(edit.old_string, edit.new_string, 1), encoding="utf-8"
        )
        changed.append(relative)

    return tuple(dict.fromkeys(changed))


def _run_pytest(
    root: pathlib.Path,
    test_path: str,
    test_name: str,
    *,
    patch: MaintenancePatch,
    approval: HumanApproval | None,
) -> tuple[int, str]:
    """
    Run one named test in `root`. Returns (exit code, captured output).

    INC-0008 / D-0117: the test is MODEL-WRITTEN code, so the child process is
    refused unless a human approved exactly this patch. The check lives here,
    at the one place a pytest child is spawned, not only in the callers.
    """
    require_approval(patch, approval)
    command = [
        str(REPO_ROOT / ".venv" / "Scripts" / "python.exe"),
        "-m",
        "pytest",
        f"{test_path}::{test_name}",
        "-q",
        "-p",
        "no:cacheprovider",
    ]
    try:
        completed = subprocess.run(
            command,
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=TEST_TIMEOUT_SECONDS,
            env=_child_env(root),
        )
    except subprocess.TimeoutExpired:
        # A TIMEOUT IS A VERDICT, not a crash. The patch does not reach a human
        # either way, and letting this propagate would take the whole
        # maintainer tick down over one slow test.
        raise ProofFailed(
            f"{test_path}::{test_name} did not finish within "
            f"{TEST_TIMEOUT_SECONDS}s. A proof test selects one named test; a "
            f"run this long is selecting far more than it claimed, or is "
            f"waiting on something it will never get."
        ) from None
    return completed.returncode, (completed.stdout + completed.stderr)[-6000:]


#: What the proof's pytest child may see. It runs a test the MODEL wrote, so it
#: gets nothing of the parent's beyond what Python and the suite need: the
#: system set, temp dirs, the profile (Python and pytest resolve `~`), and
#: PROGRAMDATA, where the machine-scoped secret store holds the TEST database's
#: URI. `MEDIA_DB_SECRET_ENTRY` is deliberately absent, so conftest falls back
#: to the test entry. Until 2026-10-27 this was `dict(os.environ)`, which handed
#: the Agent SDK's tokens to model-written code.
_PYTEST_ALLOWED_ENV: tuple[str, ...] = (
    "SystemRoot", "SystemDrive", "windir", "COMSPEC", "PATHEXT",
    "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "TEMP", "TMP",
    "HOME", "HOMEDRIVE", "HOMEPATH", "USERPROFILE", "USERNAME",
    "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
)


def _child_env(root: pathlib.Path) -> dict[str, str]:
    from ops.child_env import constructed_env

    env = constructed_env(
        _PYTEST_ALLOWED_ENV,
        child="the maintainer's proof test run",
        why="it executes a model-written test, which must not hold the service's credentials.",
    )
    env["PYTHONPATH"] = str(root)
    # A model-written test must never page the operator's phone.
    env["MEDIA_LIVE_PAGING"] = "0"
    # See `tests/conftest.py::_migrated_database`: the outer session already
    # migrated and holds the suite's advisory lock, so the inner run must not
    # queue behind it.
    env["MEDIA_TESTS_NESTED"] = "1"
    return env


def prove_patch(
    patch: MaintenancePatch, *, approval: HumanApproval | None = None
) -> PatchProof:
    """
    Red without the patch, green with it, on a branch. Or `ProofFailed`.

    THE ORDER IS THE GUARANTEE. The red run happens on a worktree carrying ONLY
    the new test -- the test file is applied, the source edits are not -- so
    "does this test actually detect the defect" is answered before the fix
    exists to hide it. Then the source edits go on and the same test must pass.

    A maintainer that cannot make its own test fail first has not found a
    defect; it has written an assertion that agrees with the code. That is not
    a theoretical distinction here -- it is precisely what shipped on the
    morning this module was written.
    """
    if not patch.edits:
        raise ProofFailed("a patch with no edits")

    # Refuse every path BEFORE touching disk, so a patch that is part-legal
    # does not leave half of itself applied in a worktree.
    for edit in patch.edits:
        check_edit_path(edit.path)

    test_edits = tuple(e for e in patch.edits if _is_test(e.path))
    source_edits = tuple(e for e in patch.edits if not _is_test(e.path))
    if not test_edits:
        raise ProofFailed(
            f"the patch names {patch.test_path}::{patch.test_name} as its proof "
            f"but edits no test file. The falsifier has to be part of the patch."
        )
    if not source_edits:
        raise ProofFailed(
            "the patch changes tests only. A test that passes against unchanged "
            "source documents current behaviour; it does not fix anything."
        )

    # INC-0008: no worktree, no file write, no pytest before a human approved
    # these exact bytes. Raises ExecutionNotApproved (not ProofFailed) so the
    # caller queues the patch for review rather than calling it disproven.
    require_approval(patch, approval)

    branch = f"maintainer/{_slug(patch.finding_key)}"
    worktree = pathlib.Path(tempfile.mkdtemp(prefix="maintainer-"))
    try:
        _git("worktree", "add", "--detach", str(worktree), "HEAD")

        # --- RED: the test alone, against unchanged source -----------------
        apply_edits(test_edits, root=worktree)
        red_code, red_output = _run_pytest(
            worktree, patch.test_path, patch.test_name,
            patch=patch, approval=approval,
        )
        if _red_for_the_wrong_reason(red_output):
            # RED IS NOT ENOUGH; IT HAS TO BE RED FOR THE RIGHT REASON. A test
            # that cannot import its module, or that pytest cannot collect,
            # exits non-zero and would otherwise sail through this gate --
            # proving only that something is missing, which is true of any
            # typo. The maintainer's own charter tells it this; here is the
            # part that checks rather than asks.
            raise ProofFailed(
                f"{patch.test_path}::{patch.test_name} went red with a "
                f"COLLECTION ERROR rather than a failed assertion, so it "
                f"demonstrates nothing about the defect. Make it assert the "
                f"behaviour the finding describes, against code that "
                f"imports.\n\n{red_output}"
            )
        if red_code == 0:
            raise ProofFailed(
                f"{patch.test_path}::{patch.test_name} PASSES without the "
                f"patch, so it does not detect the defect the patch claims to "
                f"fix. This is the exact shape of the vacuous test that "
                f"shipped on 2026-09-23 and stayed green for its whole "
                f"existence.\n\n{red_output}"
            )

        # --- GREEN: the source edits on top --------------------------------
        apply_edits(source_edits, root=worktree)
        green_code, green_output = _run_pytest(
            worktree, patch.test_path, patch.test_name,
            patch=patch, approval=approval,
        )
        if green_code != 0:
            raise ProofFailed(
                f"{patch.test_path}::{patch.test_name} still fails WITH the "
                f"patch applied. The diagnosis and the fix disagree.\n\n"
                f"{green_output}"
            )

        # `git diff` IGNORES UNTRACKED FILES, and a maintainer patch is
        # mostly new files -- the test it wrote is always one. The first
        # version of this returned an empty diff for a patch that had changed
        # two files. Staging first is what makes the new files visible.
        _git("-C", str(worktree), "add", "-A")
        diff = _git("-C", str(worktree), "diff", "--cached")
        files = tuple(dict.fromkeys(_relative(e.path) for e in patch.edits))
        return PatchProof(
            branch=branch,
            diff=diff,
            red_output=red_output,
            green_output=green_output,
            files_changed=files,
        )
    finally:
        # The worktree is scratch space: the branch the operator reviews is
        # created from the diff, not from this directory, so nothing is lost by
        # removing it and a stale worktree would accumulate on every run.
        _git("worktree", "remove", "--force", str(worktree), check=False)
        shutil.rmtree(worktree, ignore_errors=True)


def _red_for_the_wrong_reason(output: str) -> bool:
    """
    Did the red run fail to COLLECT rather than fail an assertion?

    pytest exits non-zero for both, so the exit code cannot tell them apart.
    The summary can: a collection failure is reported as `ERROR`, an assertion
    failure as `FAILED`. A run with errors and no failures proved nothing.
    """
    low = output.lower()
    collected_badly = (
        "errors during collection" in low
        or "error collecting" in low
        or "no tests ran" in low
    )
    return collected_badly and "failed" not in low


def _is_test(path: str) -> bool:
    posix = str(path).replace("\\", "/")
    return posix.startswith("tests/") or pathlib.Path(posix).name.startswith("test_")


def _relative(path: str) -> str:
    return check_edit_path(path).relative_to(REPO_ROOT).as_posix()


def _slug(text: str) -> str:
    keep = [c if (c.isalnum() or c in "-_") else "-" for c in str(text).lower()]
    return "".join(keep).strip("-")[:60] or "finding"


def git_executable() -> str:
    """git as an absolute path: `git_env()`'s PATH holds System32 and nothing
    else. The bare name is the last resort, and fails loudly rather than late."""
    from ops.health import _resolve_git

    return _resolve_git() or "git"


def _git(*args: str, check: bool = True) -> str:
    # The service runs as LocalSystem and the repo is owned by the operator, so
    # bare git refuses with "detected dubious ownership" -- every proof failed
    # that way from 2026-10-15 until this flag. Same remedy as
    # `ops/health.py::_current_git_sha`: scoped per command to this repo (and
    # to the scratch worktree a `-C` call names), never `*`, never written into
    # a gitconfig where it would widen every git command on the machine.
    safe = [str(REPO_ROOT)]
    if len(args) >= 2 and args[0] == "-C":
        safe.append(args[1])
    exemptions = [flag for path in safe for flag in ("-c", f"safe.directory={path}")]
    completed = subprocess.run(
        [git_executable(), *exemptions, *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=120,
        env=git_env(),
    )
    if check and completed.returncode != 0:
        raise ProofFailed(
            f"git {' '.join(args)} failed: {completed.stderr.strip()[:500]}"
        )
    return completed.stdout
