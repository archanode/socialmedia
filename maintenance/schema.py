"""
What the maintainer is allowed to return. Structured edits, never prose.

`extra="forbid"` via `StageOutput`, so a model that invents a field is refused
by the schema rather than by review -- REQ-011's structural-defence shape,
applied to a patch instead of a strategy.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from agents.schemas import StageOutput


class ProposedEdit(StageOutput):
    """
    One exact replacement in one file.

    THE SHAPE IS THE `Edit` TOOL'S, deliberately: an anchored replacement that
    either matches exactly once or fails. A unified diff would be the obvious
    alternative and is the wrong one -- models produce diffs with drifting line
    numbers and fuzzy context, and a patch program's job is then to GUESS which
    hunk was meant. An anchored replacement cannot guess: `old_string` is found
    verbatim or the edit is refused.
    """

    path: str = Field(
        description=(
            "Repository-relative path, forward slashes. Must be inside the "
            "repo and must not be a governance, publishing or credential file."
        )
    )
    old_string: str = Field(
        description=(
            "Exact existing text to replace, including indentation. Must appear "
            "EXACTLY ONCE in the file -- include surrounding lines to "
            "disambiguate rather than relying on the first match. "
            "EMPTY MEANS CREATE A NEW FILE, which is how the maintainer writes "
            "the test that proves its own patch; creating over an existing file "
            "is refused rather than overwriting it."
        )
    )
    new_string: str = Field(
        description="Replacement text. May be empty to delete the matched text."
    )
    why: str = Field(
        min_length=1,
        description="One sentence: what this specific edit changes and why.",
    )


class MaintenancePatch(StageOutput):
    """
    One finding, one diagnosis, one patch, and the test that proves it.

    `test_path` and `test_name` are REQUIRED and are the whole contract. The
    maintainer's diagnoses are not trusted -- three of four were wrong on
    2026-09-23 -- so what it is asked for is not confidence but a FALSIFIER:
    a test that fails against the current tree and passes against the patched
    one. `maintenance/proof.py` runs both halves and discards any patch whose
    test does not go red first, which is exactly the check that would have
    stopped `3edb21f`'s test from shipping green while asserting the opposite
    of the truth.
    """

    finding_key: str = Field(
        description="The `kind:subject` of the health finding this addresses."
    )
    diagnosis: str = Field(
        min_length=1,
        description=(
            "What is actually wrong, in the codebase's own terms. Name the "
            "function and the mechanism, not the symptom."
        ),
    )
    confidence: Literal["high", "medium", "low"] = Field(
        description=(
            "How sure the diagnosis is. `low` is a legitimate answer and is "
            "better than a confident guess -- it is shown to the operator."
        )
    )
    edits: tuple[ProposedEdit, ...] = Field(
        min_length=1, description="The source changes, applied in order."
    )
    test_path: str = Field(
        description=(
            "Repo-relative path of the test file proving this fix. May be a new "
            "file created by one of the edits."
        )
    )
    test_name: str = Field(
        min_length=1,
        description=(
            "The single test function that must FAIL without the edits and PASS "
            "with them. Not a whole file -- one named test."
        ),
    )


class MaintenanceVerdict(StageOutput):
    """
    The diagnosing call's actual output: EXACTLY ONE of a patch or a refusal.

    ADDED 2026-10-02, the first time the call was wired to run. `diagnose`
    asked for `MaintenancePatch` alone, which left `NoActionNeeded` -- the
    honest answer the module docstring insists on -- with no way to be
    returned: a schema with one shape gets that shape filled, which is how a
    monitor becomes a generator of plausible edits.
    """

    patch: MaintenancePatch | None = Field(
        default=None, description="A fix with its falsifying test, or null."
    )
    no_action: "NoActionNeeded | None" = Field(
        default=None,
        description="Why no code change is warranted, or null. Set exactly one.",
    )


class NoActionNeeded(StageOutput):
    """
    The honest answer when a finding needs no code change.

    Present so that "I could not find a defect" has somewhere to go other than
    an invented patch. A maintainer with only one possible output shape will
    fill it, which is how a monitor becomes a generator of plausible edits.
    """

    finding_key: str
    reason: str = Field(
        min_length=1,
        description=(
            "Why no code change is warranted -- transient, external, already "
            "handled, or operator-owned."
        ),
    )


MaintenanceVerdict.model_rebuild()
