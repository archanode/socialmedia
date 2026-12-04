"""
What the operator is told, and the difference between an action and a proposal.

Operator, 2026-09-23: "i like how the agent informs me, but i want the agent to
decline the post himself without my approval, i just need the notification on
telegram".

So there are TWO message shapes here and they are not interchangeable:

  ACTED     the maintainer already declined an item. Nothing to decide. The
            message says what was measured, what was done, and how to undo it.
  PROPOSED  a code patch with its red/green evidence. Nothing has been applied
            and nothing will be without the operator.

They go through `page()` rather than `request_approval()`, and that is
deliberate for both. `request_approval` is REQ-001's publishing transaction
boundary -- its `approve:`/`reject:` callbacks are keyed to a content item and
answered by the publish tick. Borrowing it for a code patch would put two
unrelated decisions on one callback namespace, where the wrong handler
answering first is a silent mis-approval of something that publishes.

THE PATCH MESSAGE CARRIES THE EVIDENCE, NOT A SUMMARY OF IT. The operator's
question on being shown a patch is "what exactly failed", and a summary written
by the thing under review is the one thing that must not stand in for the
answer. So the red output is quoted, not described.
"""

from __future__ import annotations

from typing import Any, Sequence

__all__ = ["report_actions", "report_patch"]

#: Telegram caps a message at 4096 characters. A diff is routinely longer, and
#: the half that matters is the top -- what changed, in which file -- so it is
#: truncated with the branch named for the full read.
_DIFF_BUDGET = 1800
_OUTPUT_BUDGET = 700


def report_actions(notifier: Any, actions: Sequence[Any]) -> None:
    """
    Tell the operator what the maintainer DID. No buttons: it is already done.

    One message for the batch rather than one per item. A sweep that declines
    four posts in a minute is one event in the operator's evening, and four
    notifications for it is how a channel becomes noise -- the same argument
    `ops/health.py` makes with its paging cooldown.
    """
    if not actions:
        return
    lines = [
        f"The maintainer acted on {len(actions)} item(s). Nothing published.",
        "",
    ]
    for action in actions:
        lines += [f"• {action.headline}", f"  {action.detail}", ""]
    lines += [
        "These were MEASURED, not judged -- a pixel count or a decoder "
        "refusing the file. No model was asked for an opinion.",
    ]
    notifier.page(
        title=f"Maintainer: {len(actions)} item(s) declined",
        body="\n".join(lines),
        kind="maintainer.acted",
    )


def report_patch(notifier: Any, patch: Any, proof: Any) -> None:
    """
    Show a proposed patch with the evidence that it is real. Nothing applied.

    `confidence` is shown verbatim, including `low`. The maintainer is told
    that low is a legitimate answer, and hiding it here would remove the only
    signal distinguishing a fix it is sure of from one it is guessing at --
    which, on the day this was built, was three diagnoses out of four.
    """
    body = "\n".join(
        [
            f"Finding: {patch.finding_key}",
            f"Confidence: {patch.confidence.upper()}",
            "",
            "## Diagnosis",
            patch.diagnosis,
            "",
            f"## Proof: {patch.test_path}::{patch.test_name}",
            "",
            "WITHOUT the patch (must fail, and does):",
            "```",
            _tail(proof.red_output, _OUTPUT_BUDGET),
            "```",
            "WITH the patch (must pass, and does):",
            "```",
            _tail(proof.green_output, _OUTPUT_BUDGET),
            "```",
            f"## Changes ({proof.summary})",
            "```diff",
            _head(proof.diff, _DIFF_BUDGET),
            "```",
            "",
            "NOTHING HAS BEEN APPLIED. The branch is not created until you "
            f"ask for it:",
            f"    git checkout -b {proof.branch}",
            "",
            "Reply here to accept or discard.",
        ]
    )
    notifier.page(
        title=f"Maintainer proposes a patch: {patch.finding_key}",
        body=body,
        kind="maintainer.proposed",
    )


def report_autofix(notifier: Any, result: Any) -> None:
    """
    Tell the operator what the automatic pass DID (operator, 2026-10-02).

    Already done -- no buttons. Patches are named with their commit, so any one
    can be undone with `git revert <sha>` and a restart.
    """
    lines: list[str] = []
    if result.applied:
        lines += ["CODE FIXED AND COMMITTED (human-approved patch, INC-0008):"]
        lines += [f"• {a}" for a in result.applied]
        lines += ["Undo any one: git revert <sha>, then restart the service.", ""]
    if result.restart_needed:
        lines += [f"RESTART NEEDED -- the fix is committed but not running ({result.restart_needed}). "
                  "The maintainer may not restart the service; restart it yourself.", ""]
    if result.resolved:
        lines += [f"Closed {len(result.resolved)} routine failure(s) (transient outages / single-item refusals):"]
        lines += [f"• {r}" for r in result.resolved[:10]]
        lines += [""]
    if result.patterns:
        lines += ["REPEATED failures left open on purpose (a pattern, not an outcome) -- being diagnosed:"]
        lines += [f"• {p}" for p in dict.fromkeys(result.patterns)]
        lines += [""]
    if result.declined:
        lines += ["Fixes attempted and NOT applied (proof failed or reverted):"]
        lines += [f"• {d}" for d in result.declined]
    awaiting = getattr(result, "awaiting_approval", None) or []
    if awaiting:
        lines += ["", "Patches WAITING FOR YOUR APPROVAL (nothing was run or written):"]
        lines += [f"• {w}" for w in awaiting]
        lines += ["Details: events 'maintainer.patch_awaiting_approval'."]
    notifier.page(
        title="Maintainer: automatic fixes",
        body="\n".join(lines).strip(),
        kind="maintainer.autofix",
    )


def _tail(text: str, budget: int) -> str:
    """The END of a pytest run, which is where the verdict is."""
    body = str(text or "").strip()
    return body if len(body) <= budget else "…\n" + body[-budget:]


def _head(text: str, budget: int) -> str:
    """The START of a diff, which is where the changed lines are."""
    body = str(text or "").strip()
    return body if len(body) <= budget else body[:budget] + "\n… (truncated)"
