"""
No model-written code runs before a human has approved it (INC-0008, D-0117).

Until 2026-12-04 the maintainer's patch -- source AND the test that proves it --
was executed by `proof.py` under the service account (LocalSystem) as soon as
the model returned it, and `autofix.apply_and_commit` then committed it to the
live checkout with no human in the loop. A model-written pytest file is
arbitrary code: it can read ProgramData, the operator's profile and the
network. The fix is not a better prompt; it is that execution now requires an
object only a human produces.

THE DEFAULT IS HUMAN APPROVAL. `HumanApproval` binds an approver to the exact
bytes of one patch (`patch_digest`). `require_approval` is called by
`proof.prove_patch` before any pytest child starts and by
`autofix.apply_and_commit` before any write to the live folder; a missing
approval, or one issued for a different patch, raises `ExecutionNotApproved`.

The sandboxed alternative the directive allows (no secrets, no ProgramData, no
network) is NOT built: this machine has no such sandbox today (Docker and WSL2
are rejected in Brief §B4). `SANDBOX_AVAILABLE` stays False until one exists
and is proven; there is no code path that treats a sandbox as present.
"""

from __future__ import annotations

import dataclasses
import datetime as _dt
import hashlib
import json
from typing import Any

__all__ = [
    "ExecutionNotApproved",
    "HumanApproval",
    "SANDBOX_AVAILABLE",
    "patch_digest",
    "require_approval",
]

#: No sandbox with no secrets / ProgramData / network exists on this machine.
SANDBOX_AVAILABLE = False


class ExecutionNotApproved(PermissionError):
    """Model-written code was about to run without a human approving it."""


@dataclasses.dataclass(frozen=True)
class HumanApproval:
    """A named human approved the patch whose digest is `digest`."""

    approver: str
    digest: str
    approved_at: str = dataclasses.field(
        default_factory=lambda: _dt.datetime.now(_dt.timezone.utc).isoformat()
    )

    def __post_init__(self) -> None:
        if not str(self.approver or "").strip():
            raise ExecutionNotApproved("an approval must name the human who gave it")
        if not str(self.digest or "").strip():
            raise ExecutionNotApproved("an approval must name the patch digest it covers")


def patch_digest(patch: Any) -> str:
    """sha256 over every byte that would run: paths, anchors, new text, test id."""
    body = {
        "finding_key": getattr(patch, "finding_key", ""),
        "test": f"{getattr(patch, 'test_path', '')}::{getattr(patch, 'test_name', '')}",
        "edits": [
            [getattr(e, "path", ""), getattr(e, "old_string", ""), getattr(e, "new_string", "")]
            for e in getattr(patch, "edits", ())
        ],
    }
    return hashlib.sha256(
        json.dumps(body, sort_keys=True, ensure_ascii=True).encode("utf-8")
    ).hexdigest()


def require_approval(patch: Any, approval: HumanApproval | None) -> HumanApproval:
    """Return the approval if it covers exactly this patch, else raise."""
    if approval is None:
        raise ExecutionNotApproved(
            "this patch contains model-written code and no human has approved "
            "it. It is queued for review (maintainer.patch_awaiting_approval); "
            "nothing was executed."
        )
    if not isinstance(approval, HumanApproval):
        raise ExecutionNotApproved(f"not a HumanApproval: {type(approval).__name__}")
    if approval.digest != patch_digest(patch):
        raise ExecutionNotApproved(
            "the approval was given for a different patch (digest mismatch); "
            "an approval covers exactly the bytes the human read."
        )
    return approval
