"""
Operator-initiated regeneration of an item whose generation ended terminally.

WHY THIS EXISTS, AND WHY IT IS NOT A RETRY BUTTON
---------------------------------------------------
`generation_stage.STATUS_GATE_FAILED` is terminal on purpose, and its own
comment says why: "an item that is picked up forever is a credit loop wearing a
retry's costume". Nothing automatic may reopen one. That property is worth
keeping exactly as it is.

But it left no path at all. On 2026-09-11 two video items failed -- one on
garbled card ranks, one on the safety gate's `gambling_positioning_violation` --
both causes were fixed in the direction prompt, and there was no way to exercise
the fix: `run_calendar` only ever plans `_next_week_start()`, that week was
already planned and is reused rather than rebuilt, and the failed items could not
be picked up again. The system could improve and had no way to show it.

The precedent for the answer is already in this codebase. `orchestrator.main
.trigger_emergency_strategy_rerun` bypasses the strategy cadence flag "by design
-- it is operator-initiated, so the cadence question does not arise". Same shape
here: a human who knows what was fixed asks for one more attempt, and says why.

WHAT IT DOES NOT DO, which is the part that keeps the guarantee:

* It never reopens the failed item. That row keeps its terminal status and its
  variant forever -- it is the evidence of what went wrong, and the sandbox
  verdicts point at it.
* It creates a NEW item with a NEW uuid. REQ-001 keys idempotency on the content
  uuid, so a regeneration that reused the old one would be indistinguishable
  from a republish of the thing that failed.
* It refuses to clone a parent that is not terminal, which would put two live
  items on one slot and generate it twice at full price.
* It refuses to clone a parent that ALREADY has a live clone. Without this the
  credit loop comes straight back, just with a human holding the button.
* It requires a reason, for `strategy/frequency.py`'s reason: an item that
  appears in the calendar with no account of why is an item the next operator
  finds and cannot explain.
"""

from __future__ import annotations

from typing import Any

from db.client import log_event

__all__ = [
    "DeclineReasonRequired",
    "NotDeclinable",
    "RegenerationParentNotTerminal",
    "RegenerationAlreadyLive",
    "RegenerationReasonRequired",
    "RegenerationParentRetired",
    "TERMINAL_STATUSES",
    "decline_item",
    "regenerate_item",
]


class RegenerationReasonRequired(ValueError):
    """No reason given. See the module docstring."""


class RegenerationParentNotTerminal(ValueError):
    """The parent item has not finished failing yet."""


class RegenerationAlreadyLive(ValueError):
    """This parent already has a clone that has not finished."""


#: The statuses a regeneration may be asked for. Every one means "generation
#: reached an end and produced nothing publishable".
#:
#: Spelled out rather than derived as "not approved": `planned` and `draft` are
#: not terminal, they are WAITING, and cloning one would put two live items on a
#: single calendar slot and pay for both.
TERMINAL_STATUSES = (
    "gate_failed",
    "refused",
    "generation_failed",
    # A human judged publishable work not good enough. Terminal like the rest,
    # and the only one that means nothing is broken -- see `decline_item`.
    "declined",
    # A human stopped generation while it was still IN FLIGHT, forfeiting the
    # clips already rendered -- see `ops/cancel_item.py`. Terminal, and
    # regenerating is the ordinary follow-on: the reason for cancelling is
    # usually that the BRIEF was wrong, and a clone gets a fresh one.
    "cancelled",
)

#: Statuses a clone can be in while it is still the live attempt. A parent with
#: a clone in one of these has its retry in flight already.
LIVE_STATUSES = ("planned", "draft", "generated", "approved")


class RegenerationParentRetired(ValueError):
    """
    The parent hangs off a strategy that was rolled back. Cloning it would
    republish the reasoning that was retired.
    """


def _refuse_retired_parent(conn: Any, parent_item_id: int) -> None:
    """
    Refuse to clone an item whose tactic belongs to a `rolled_back` strategy.

    WHY THIS EXISTS, and it is my own mistake on 2026-09-18 rather than a
    hypothetical. Word-match's `gate_failed` pile holds items from TWO eras: six
    from the contaminated 2026-09-14 cascade that wrote gin rummy tactics for a
    word game (strategies 37 and 38, rolled back), and eight from the clean
    re-run (45 and 46). They are indistinguishable by status -- every one reads
    `gate_failed` -- and I cloned item 54 out of the contaminated half without
    looking, producing item 76 with `topic_cluster: hand_puzzle` for a game that
    has no hands and no cards.

    It never reached a page, and not because anything here stopped it: the
    publish-side gate check refused it over an unrelated advisory-gate bug. A
    post is not kept off a brand page by luck twice.

    THE PATTERN THIS COMPLETES. `rolled_back` was already excluded from three
    readers on 2026-09-15 -- vocabulary continuity (d52a10d), `_newest_channel_
    strategy` and `_week_already_planned` (531e43d) -- each time because
    something downstream was resurrecting retired reasoning. This is the fourth
    reader, and the only one a HUMAN drives, which is exactly why it needed the
    refusal rather than a note in a docstring.

    An item with no tactic or no strategy is ALLOWED: `run_submit`'s hand-made
    items have no lineage, and refusing them would be refusing a shape this
    function is meant to serve. Only a strategy that is explicitly rolled back
    is a refusal.
    """
    row = conn.execute(
        "SELECT s.id, s.status FROM content_items i "
        "JOIN tactics t ON t.id = i.tactic_id "
        "JOIN strategies s ON s.id = t.strategy_id "
        "WHERE i.id = %s",
        (parent_item_id,),
    ).fetchone()
    if row is None:
        return
    strategy_id, status = int(row[0]), str(row[1] or "")
    if status != "rolled_back":
        return
    raise RegenerationParentRetired(
        f"item {parent_item_id} hangs off strategy {strategy_id}, which is "
        f"ROLLED BACK. Regenerating it would re-run reasoning somebody "
        f"deliberately retired -- and a retired strategy is retired because its "
        f"content was wrong for this asset, not because the render failed. "
        f"Clone an item from a live strategy, or re-run the cascade if the "
        f"whole week needs replacing."
    )


def regenerate_item(
    conn: Any,
    parent_item_id: int,
    *,
    reason: str,
    author: str,
    content_format: str | None = None,
) -> int:
    """
    Clone one terminally-failed item into a fresh attempt. Returns the new id.

    `content_format` optionally overrides the clone's format -- a reel may be
    retried as a story_video against the same tactic and topic. It is the ONLY
    attribute this function will change: the calendar assigned the rest under
    REQ-012's exploration quota, and an operator silently re-rolling a topic or
    a hook would be redesigning the week from a retry button.
    """
    if not reason.strip():
        raise RegenerationReasonRequired(
            "A regeneration needs a reason -- say what was fixed since the "
            "parent failed. An item in the calendar with no account of why it "
            "is there cannot be explained by whoever finds it next."
        )

    _refuse_retired_parent(conn, parent_item_id)

    parent = conn.execute(
        "SELECT id, asset_id, tactic_id, kind, planned_for, is_exploration, status "
        "FROM content_items WHERE id = %s",
        (parent_item_id,),
    ).fetchone()
    if parent is None:
        raise ValueError(f"no content item {parent_item_id}")

    status = parent[6]
    if status not in TERMINAL_STATUSES:
        raise RegenerationParentNotTerminal(
            f"item {parent_item_id} is '{status}', which is not terminal. "
            f"Regeneration is for items whose generation ENDED and produced "
            f"nothing publishable ({', '.join(TERMINAL_STATUSES)}); cloning a "
            f"waiting or published item would put two live items on one slot "
            f"and pay for both."
        )

    live = conn.execute(
        "SELECT i.id FROM content_items i "
        "JOIN content_regenerations r ON r.child_item_id = i.id "
        "WHERE r.parent_item_id = %s AND i.status = ANY(%s)",
        (parent_item_id, list(LIVE_STATUSES)),
    ).fetchone()
    if live is not None:
        raise RegenerationAlreadyLive(
            f"item {parent_item_id} already has a live regeneration (item "
            f"{live[0]}). Let it finish. Reopening on every click is the credit "
            f"loop the terminal status exists to prevent, with a human holding "
            f"the button."
        )

    # BEFORE the child INSERT (2026-10-16): checked after it, the raise left a
    # half-made child behind on an autocommit connection -- E4 item 531, a
    # second item in item 532's slot.
    attrs = conn.execute(
        "SELECT hook_type, format, topic_cluster, cta_type, length_bucket, "
        "time_block, story_type FROM content_attributes WHERE content_item_id = %s",
        (parent_item_id,),
    ).fetchone()
    if attrs is None:
        raise ValueError(
            f"item {parent_item_id} has no attributes row; the calendar never "
            f"finished designing it and there is nothing to clone"
        )

    child_id = int(
        conn.execute(
            "INSERT INTO content_items "
            "(asset_id, tactic_id, kind, planned_for, is_exploration, status) "
            "VALUES (%s, %s, %s, %s, %s, 'planned') RETURNING id",
            (parent[1], parent[2], parent[3], parent[4], parent[5]),
        ).fetchone()[0]
    )
    conn.execute(
        "INSERT INTO content_attributes "
        "(content_item_id, hook_type, format, topic_cluster, cta_type, "
        " length_bucket, time_block, story_type) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        (
            child_id,
            attrs[0],
            content_format or attrs[1],
            attrs[2],
            attrs[3],
            attrs[4],
            attrs[5],
            # The child keeps the parent's kind, so the parent's story type
            # still applies: a regeneration is the same experiment, re-made.
            attrs[6],
        ),
    )

    # The lineage, in a table rather than only an event: the `already live`
    # check above has to READ it, and a check that depends on scanning the
    # event log is a check that gets slower and less certain over time.
    conn.execute(
        "INSERT INTO content_regenerations "
        "(parent_item_id, child_item_id, reason, author) VALUES (%s, %s, %s, %s)",
        (parent_item_id, child_id, reason.strip(), author),
    )

    log_event(
        conn,
        "generation.regeneration_requested",
        asset_id=parent[1],
        parent_item_id=parent_item_id,
        child_item_id=child_id,
        parent_status=status,
        format_changed=bool(content_format and content_format != attrs[1]),
        new_format=content_format or attrs[1],
        author=author,
        reason=reason.strip(),
    )
    return child_id


class DeclineReasonRequired(ValueError):
    """A decline with no account of why."""


class NotDeclinable(ValueError):
    """Only work that actually reached a publishable state can be declined."""


#: What a decline may be applied to: work that GOT somewhere. Declining a
#: `planned` item would mean nothing -- there is no creative to judge yet -- and
#: declining an already-terminal one would overwrite the record of how it really
#: ended.
DECLINABLE_STATUSES = ("generated", "approved")


def decline_item(
    conn: Any, content_item_id: int, *, reason: str, author: str
) -> None:
    """
    Record that publishable work was judged not good enough.

    This is the ONLY way an item leaves a live state on a human's opinion rather
    than a rule, and it is deliberately a separate act from `regenerate_item`:
    "this one is not going out" and "make me another" are different decisions,
    one of them costs money, and a caller that wants both should have to say so
    twice.

    The reason is required and stored, because a decline is the one terminal
    status with no machine-readable cause attached -- no failed gate, no refused
    payload, nothing in `qa_json` to read later. Without the sentence, the row
    says only that somebody did not like it, and six months on nobody can tell
    whether the objection still applies.
    """
    if not reason.strip():
        raise DeclineReasonRequired(
            "A decline needs a reason. Every other terminal status carries its "
            "own evidence -- a failed gate, a refused payload -- and this one "
            "carries nothing but what you write here."
        )

    row = conn.execute(
        "SELECT status FROM content_items WHERE id = %s", (content_item_id,)
    ).fetchone()
    if row is None:
        raise ValueError(f"no content item {content_item_id}")
    if row[0] not in DECLINABLE_STATUSES:
        raise NotDeclinable(
            f"item {content_item_id} is '{row[0]}'. A decline is a judgement on "
            f"finished work, so it applies only to {DECLINABLE_STATUSES}: there "
            f"is nothing to judge before that, and after it the existing status "
            f"already records how the item really ended."
        )

    conn.execute(
        "UPDATE content_items SET status = 'declined' WHERE id = %s",
        (content_item_id,),
    )
    log_event(
        conn,
        "generation.item_declined",
        content_item_id=content_item_id,
        previous_status=row[0],
        author=author,
        reason=reason.strip(),
    )
