"""
Approve the SCRIPT before paying for the footage.

Operator instruction, 2026-09-11: "all videos get approved before being rendered
as videos just based on the instructions and script so we don't have to waste the
video generation budget on non approved videos."

THE ECONOMICS, which are what make this obvious in hindsight. A video is three
to six Kling clips at roughly $0.33 each. The art-direction call that decides
what those clips SHOW costs a fraction of one clip. Three videos were refused
after generation on 2026-09-11 -- garbled card ranks, a casino table, invisible
cards -- and in every case the shot list already said so before a credit was
spent. "Overhead wide shot ... green felt" is readable in a second; paying $1.65
to look at it is a choice.

WHY THE BRIEF IS STORED RATHER THAN RE-DERIVED. Once a script is approved, the
clips must come from THAT script. Art-direction calls are not deterministic, so
re-running one would render something the operator never read, while the text
they approved described a video that does not exist. Storing it also makes the
per-tick cost of a waiting item zero rather than another Opus call every thirty
minutes.

IMAGES ARE NOT GATED. A still is one `nano_banana_pro` call at two credits, and
the QA gates already catch what goes wrong with them. Asking a human to read a
scene prompt to save two credits would spend the scarcer resource -- operator
attention -- to protect the cheaper one, and an approval queue people stop
reading is worse than no queue.
"""

from __future__ import annotations

import json
from typing import Any

from db.client import log_event

__all__ = [
    "APPROVED",
    "GATED_LANES",
    "REJECTED",
    "BriefDecisionRequired",
    "approve_brief",
    "brief_record",
    "pending_briefs",
    "record_decision",
    "store_pending_brief",
]

APPROVED = "approved"
REJECTED = "rejected"

#: Lanes whose generation is expensive enough to be worth a human read first.
#: `image` is deliberately absent -- see the module docstring.
#:
#: EMPTY as of 2026-09-12, operator directive "unpause video too": video now
#: renders and auto-publishes like images, with no script pre-approval. This
#: REVERSES the 2026-09-11 instruction this module was built for -- and the
#: operator was told, and accepted, both halves of the cost: (1) the human
#: quality check that caught the garbled-card / casino-table renders is gone,
#: and (2) this gate also protected the video BUDGET (art-direction approves
#: the script before ~$1.65 of Kling clips render), so unapproved scripts now
#: spend credits. REQ-009's spend cap and the credit-reserve floor still bound
#: the total. Re-gate by putting "video" back in this set.
#:
#: REAFFIRMED 2026-09-22, and written down because an empty control invites
#: being "fixed". A session flagged this set as a spend gate that had gone inert
#: -- the code, the brief storage and the `awaiting_brief` path all work, and
#: the set they consult is empty, which is the shape of four real defects found
#: that day. It is not one of them. The operator: "as we moved to automatic
#: publishing without human there is no need for that."
#:
#: So the emptiness is the DESIGN, not a regression: a gate whose whole purpose
#: is to park work for a human to read is meaningless in a pipeline with no
#: human in the loop. It would cost a full art-direction call per item to
#: produce scripts nobody is going to open. The machinery stays for the reason
#: `PAUSED_LANES` gives about itself -- rebuilding a lever under pressure is how
#: it gets built wrong -- and the spend it used to bound is bounded by REQ-009's
#: rolling cap and the credit-reserve floor instead.
GATED_LANES: frozenset[str] = frozenset()


class BriefDecisionRequired(ValueError):
    """A rejection with no note. The next art director learns nothing."""


def store_pending_brief(conn: Any, content_item_id: int, brief: Any) -> int:
    """
    Record the script an operator is being asked about. Idempotent per item.

    `ON CONFLICT DO NOTHING` rather than an upsert: if a brief is already stored
    the operator may already have read it, and silently replacing the text under
    a pending question is how somebody approves one script and gets another.
    """
    payload = brief if isinstance(brief, dict) else _as_dict(brief)
    row = conn.execute(
        "INSERT INTO content_briefs (content_item_id, brief_json) "
        "VALUES (%s, %s) ON CONFLICT (content_item_id) DO NOTHING RETURNING id",
        (content_item_id, json.dumps(payload)),
    ).fetchone()
    if row is None:
        existing = conn.execute(
            "SELECT id FROM content_briefs WHERE content_item_id = %s",
            (content_item_id,),
        ).fetchone()
        return int(existing[0])
    log_event(
        conn,
        "generation.brief_awaiting_approval",
        content_item_id=content_item_id,
        brief_id=int(row[0]),
    )
    return int(row[0])


def brief_record(conn: Any, content_item_id: int) -> dict[str, Any] | None:
    """The stored brief for one item, decision included, or None."""
    row = conn.execute(
        "SELECT id, brief_json, decision, notes, requested_at "
        "FROM content_briefs WHERE content_item_id = %s",
        (content_item_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "id": row[0],
        "brief": row[1],
        "decision": row[2],
        "notes": row[3],
        "requested_at": row[4],
    }


def pending_briefs(conn: Any, asset_id: int, *, limit: int = 10) -> list[dict]:
    """Scripts waiting on a human, oldest first."""
    rows = conn.execute(
        """
        SELECT b.content_item_id, b.brief_json, b.requested_at
          FROM content_briefs b
          JOIN content_items i ON i.id = b.content_item_id
         WHERE i.asset_id = %s AND b.decision IS NULL
         ORDER BY b.requested_at, b.content_item_id
         LIMIT %s
        """,
        (asset_id, limit),
    ).fetchall()
    return [
        {"content_item_id": r[0], "brief": r[1], "requested_at": r[2]} for r in rows
    ]


def record_decision(
    conn: Any,
    content_item_id: int,
    *,
    decision: str,
    author: str,
    notes: str = "",
) -> None:
    """
    Write the operator's answer. A rejection must say why.

    The note is required on a rejection and not on an approval, because they
    carry different information. "Yes" is fully described by itself; "no" is the
    only signal the next art-direction call can learn from, and a rejection
    nobody explained produces a second script with the same fault.
    """
    if decision not in (APPROVED, REJECTED):
        raise ValueError(f"decision must be {APPROVED!r} or {REJECTED!r}")
    if decision == REJECTED and not notes.strip():
        raise BriefDecisionRequired(
            "A rejected script needs a note. It is the only thing the next "
            "art-direction call can be told, and without it the retry produces "
            "the same shot list with different adjectives."
        )
    conn.execute(
        "UPDATE content_briefs SET decision = %s, decided_at = now(), "
        "decided_by = %s, notes = %s WHERE content_item_id = %s "
        "AND decision IS NULL",
        (decision, author, notes.strip() or None, content_item_id),
    )
    log_event(
        conn,
        "generation.brief_decided",
        content_item_id=content_item_id,
        decision=decision,
        author=author,
        notes=notes.strip(),
    )


def approve_brief(conn: Any, content_item_id: int, *, author: str) -> None:
    """Convenience for the approval surface."""
    record_decision(conn, content_item_id, decision=APPROVED, author=author)


def _as_dict(brief: Any) -> dict[str, Any]:
    """A PostBrief (or anything pydantic-ish) as plain JSON."""
    for attr in ("model_dump", "dict", "_asdict"):
        dump = getattr(brief, attr, None)
        if callable(dump):
            return dict(dump())
    return dict(vars(brief))
