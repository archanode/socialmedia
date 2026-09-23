"""
The findings the maintainer may act on ITSELF, and the rule that decides which.

Operator, 2026-09-23, on being shown an `output.unfilled_key` page: "i like how
the agent informs me, but i want the agent to decline the post himself without
my approval, i just need the notification on telegram".

THIS IS A DIFFERENT ACT FROM APPLYING A CODE PATCH, and the difference is why
it is safe to do unattended while the patch path stays gated:

  * The trigger is a MEASUREMENT, not a diagnosis. `gameplay.has_key_screen`
    counts pixels above a calibrated chroma threshold. There is no model in the
    loop and no judgement to be wrong about -- which matters, because on the
    day this was written three of four maintainer-shaped diagnoses WERE wrong.
  * It FAILS SAFE. Declining stops a post. Every mistake it can make is a post
    that did not go out, which is recoverable by regenerating; the mistake it
    prevents is an unfilled chroma key on a real brand account, which is not.
  * It is REVERSIBLE by an existing, documented path: `ops.regenerate
    .regenerate_item` clones the tactic and re-briefs it.
  * It writes no code and touches no governance.

So the asymmetry is total: acting costs a re-render, not acting costs a
published defect. That is the whole argument, and it does not generalise --
`spend.refused` has the opposite shape (acting costs money, not acting costs
nothing), which is why nothing here will ever touch a cap.

WHAT IS DELIBERATELY NOT AUTOMATED. Not `asset.generation_blocked` (the remedy
is a diagnosis, not an action), not "the picture looks distorted" -- that is a
JUDGEMENT and `vision_qa` already owns it, so a pixel heuristic pretending to
cover it would be confident, wrong and unattended all at once -- not any
dead-letter resolution (`ops/deadletter.py` argues at length that resolution
records a HUMAN having looked, and inferring it from a later success is
precisely the wrong inference), and nothing that publishes, spends or deletes.
Adding a second entry to `AUTO_REMEDIABLE` is a decision, not a configuration.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from db.client import log_event
from ops.regenerate import decline_item

__all__ = [
    "AUTO_REMEDIABLE",
    "Remediation",
    "remediate_finding",
]

#: Finding kinds the maintainer may act on without asking. One entry, and the
#: module docstring is the argument for it.
AUTO_REMEDIABLE: frozenset[str] = frozenset(
    {
        # The screen was never filled -- a pixel count above a calibrated
        # chroma threshold.
        "output.unfilled_key",
        # The file itself is corrupt, truncated, has no video stream or zero
        # duration. Operator, 2026-09-23. A DECODER refused it, which is the
        # same class of fact as the pixel count: no model, nothing to be wrong
        # about. "The picture looks distorted" is deliberately NOT here -- that
        # is a judgement and it belongs to `vision_qa`, which already owns it.
        "output.unplayable",
    }
)

#: What goes in `content_items.status` and in the Telegram note. Written by the
#: system rather than a person, and the author string says so -- `decline_item`
#: requires an author and a reason precisely so a terminal status always
#: answers "who decided this, and why".
AUTHOR = "maintainer (automatic)"


@dataclasses.dataclass(frozen=True)
class Remediation:
    """One action taken, for the operator's notification."""

    finding_key: str
    action: str
    content_item_id: int
    detail: str

    @property
    def headline(self) -> str:
        return f"{self.action} item {self.content_item_id}"


def remediate_finding(conn: Any, finding: Any) -> Remediation | None:
    """
    Act on one finding if it is automatable, else return None.

    Returns the record to notify about. Does NOT commit -- the caller owns the
    transaction, so an action and the event describing it land together or not
    at all.

    IDEMPOTENT BY WAY OF `decline_item`'s OWN GUARD, not by a check here.
    `DECLINABLE_STATUSES` is ("generated", "approved"), so an item already
    declined, discarded or published raises rather than being declined twice.
    That is caught and reported as "nothing to do" instead of being an error:
    the maintainer racing a human who just declined the same item is a normal
    outcome, not a fault.
    """
    kind = getattr(finding, "kind", "")
    if kind not in AUTO_REMEDIABLE:
        return None

    item_id = (getattr(finding, "detail", None) or {}).get("content_item_id")
    if not item_id:
        return None
    item_id = int(item_id)

    # The WHY differs per kind and both end up on a terminal row somebody will
    # read months later, so neither gets the other's explanation.
    if kind == "output.unfilled_key":
        measured = (
            "the selected artifact still carries a key-coloured region big "
            "enough to be a screen, so the real capture was never placed and "
            "what would publish is the raw chroma key "
            "(ops/health.py::_unfilled_key_in_artifact)"
        )
    else:
        problem = (getattr(finding, "detail", None) or {}).get("problem", "")
        measured = (
            f"a decoder refused the selected artifact: {problem} "
            f"(ops/health.py::_unplayable_artifact)"
        )
    reason = (
        f"declined automatically by the maintainer: {finding.title}. Because "
        f"{measured}. This is a measurement, not a judgement. Recover with "
        f"ops.regenerate.regenerate_item to re-brief the same tactic."
    )
    try:
        decline_item(conn, item_id, reason=reason, author=AUTHOR)
    except Exception as exc:  # noqa: BLE001 - see the docstring
        # Already terminal, already published, or gone. Not a fault, and not
        # something to page about: the finding itself is what the operator
        # sees, and it now carries why nothing was done.
        log_event(
            conn,
            "maintainer.remediation_skipped",
            content_item_id=item_id,
            finding=getattr(finding, "key", ""),
            why=f"{type(exc).__name__}: {exc}"[:500],
        )
        return None

    log_event(
        conn,
        "maintainer.item_declined",
        content_item_id=item_id,
        finding=getattr(finding, "key", ""),
        variant_id=(getattr(finding, "detail", None) or {}).get("variant_id"),
        why=kind,
    )
    return Remediation(
        finding_key=getattr(finding, "key", ""),
        action="declined",
        content_item_id=item_id,
        detail=(
            f"{finding.title}\n\n"
            f"Declined automatically -- the screen was measured, not judged. "
            f"Nothing published. To try again: "
            f"ops.regenerate.regenerate_item({item_id}, ...)"
        ),
    )
