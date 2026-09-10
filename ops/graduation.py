"""
REQ-028's autonomy gate: may this channel publish without asking a human, and
how does it earn or lose that?

Three things live here, and the split between them is the design:

    autonomy_level_for   the READ -- fail-closed, never raises (07-01)
    evaluate_promotion   the SLOW direction -- a trailing window, two floors,
                         both read from `config/invariants.yaml`
    demote               the FAST direction -- immediate, unconditional,
                         no window, no averaging

THE ASYMMETRY IS THE WHOLE POINT and it is not an accident of implementation.
Promotion requires N cycles of sustained evidence; demotion requires ONE event.
REQ-028 says "any safety-gate failure or manual rejection demotes it back", and
"any" is doing real work there -- a demotion that had to clear a rate floor
would let a channel keep publishing unattended through the exact incident that
proved it should not.

Why the answer is a function and not a column read
--------------------------------------------------
`channels.autonomy_level` has existed since migration 002, unpopulated, with a
comment that states the rule this module exists to enforce:

    REQ-028 owns this column's vocabulary and its transitions (Phase 7).
    Whatever reads it must treat an unrecognised value as the GATED state,
    never as unattended -- the unsafe direction must not be the default.

That rule is easy to state and easy to lose. Written inline at each call site it
survives exactly as long as the next person who writes
`if channel.autonomy_level == "gated"` -- which reads correctly, and quietly
treats NULL, `''`, `'Gated'` and a typo as NOT-gated, i.e. as permission to
publish to a live brand channel without asking. Routing every read through one
function means the unsafe direction has one place it could ever be introduced.

D-58: the level is PER-CHANNEL
------------------------------
Not per asset. The operator raises Instagram (1,885 followers) before Facebook
(35,000) precisely so the smaller audience is where a mistake lands, and a
function that resolved through the asset would hand the big channel the small
one's autonomy.
"""

from __future__ import annotations

from typing import Any

from config.settings import (
    AutonomyGraduationThresholdsNotSet,
    get_autonomy_graduation_thresholds,
)
from db.client import log_event

__all__ = [
    "GATED",
    "UNATTENDED",
    "LEVELS",
    "DEMOTED_BY_SAFETY_GATE",
    "DEMOTED_BY_REJECTION",
    "DEMOTED_BY_OPERATOR",
    "autonomy_level_for",
    "canonical_level",
    "channel_autonomy_rows",
    "channel_cycle_history",
    "demote",
    "evaluate_promotion",
    "promote",
    "review_channel",
]

# --- Why a channel was pulled back ------------------------------------------
#
# Named constants rather than string literals at three call sites, so the
# forensic query "how often does the safety gate cost a channel its autonomy"
# has one spelling to match on. Deliberately NOT a closed vocabulary and
# deliberately NOT validated against: `demote` accepts any non-empty reason,
# because the failure mode of a closed list here is a caller with a reason that
# does not fit silently passing an approximation -- and a demotion recorded
# under the wrong cause is worse than one recorded under a new one.

#: `qa_json['safety']` ran and refused. REQ-028 names this gate specifically.
DEMOTED_BY_SAFETY_GATE = "safety_gate_failed"

#: The operator said no -- Telegram, or any later reject surface.
DEMOTED_BY_REJECTION = "operator_rejected"

#: The operator pressed Force-to-Gated on the dashboard. Distinct from the two
#: automatic causes above so the UI can style an operator's own action
#: differently from a demotion the system decided on.
DEMOTED_BY_OPERATOR = "operator_forced"

#: Every post waits for a human. The state every channel ships in, and the
#: state any unrecognised value resolves to.
GATED = "gated"

#: The channel publishes without asking. The ONLY value that unlocks, matched
#: exactly -- no case folding, no stripping. See `autonomy_level_for`.
UNATTENDED = "unattended"

#: The closed vocabulary. `db/migrations/017_autonomy_level.sql` adds the CHECK
#: constraint that makes the database agree -- applied to the test database by
#: the suite's own fixture, and to production by an explicit operator run.
#: PRODUCTION IS STILL AT 013, so on the live database this function remains the
#: only thing enforcing the vocabulary, which is why it refuses rather than
#: trusts. The two layers fail in opposite directions and neither replaces the
#: other: see the migration's own header.
LEVELS = (GATED, UNATTENDED)


def canonical_level(stored: Any) -> str:
    """
    The stored value, resolved to one of `LEVELS`. The rule, in ONE place.

    Extracted so `autonomy_level_for` and `channel_autonomy_rows` cannot drift.
    That drift is the specific failure worth preventing here: a dashboard that
    canonicalised the level a second time, slightly differently, would show the
    operator "Unattended" for a row the publish path treats as gated -- and the
    operator would then be looking at a screen that disagrees with the system
    while both are behaving exactly as written.

    NO CASE FOLDING AND NO STRIPPING. See `autonomy_level_for`'s docstring for
    why the asymmetry is deliberate; this function is that rule and nothing
    else, deliberately without the logging, so a bulk read of every channel
    cannot write one event row per malformed value.
    """
    return UNATTENDED if stored == UNATTENDED else GATED


def autonomy_level_for(conn: Any, channel_id: int) -> str:
    """
    The channel's autonomy level, canonicalized, defaulting to `GATED`.

    Returns one of `LEVELS`. Never raises -- not for a missing row, not for a
    malformed value. "May this publish without asking?" has a safe answer in
    every failure case, and it is no; turning a lookup miss into an exception
    would make the dashboard's queue render a 500 where the honest rendering is
    "this one is gated".

    NO CASE FOLDING AND NO STRIPPING, deliberately. `' unattended '` and
    `'UNATTENDED'` resolve to `GATED`, and that asymmetry is the point: a
    normalizing reader is more permissive than an exact one, and every extra
    input it accepts is an input that publishes without asking. If a real row
    ever arrives with stray whitespace, the correct repair is to fix the row --
    a visible, one-time refusal -- rather than to widen the gate for every row
    forever. This mirrors `tools/hooks/invariants_guard.py`'s canonicalize-then-
    deny-by-default shape, with the canonicalization deliberately omitted on the
    unlock path.
    """
    row = conn.execute(
        "SELECT autonomy_level FROM channels WHERE id = %s", (channel_id,)
    ).fetchone()

    if row is None:
        # A channel id nothing resolves to. Logged rather than swallowed: it is
        # a real upstream bug, and a silent `GATED` would hide it forever behind
        # correct-looking behaviour.
        log_event(
            conn,
            "graduation.unknown_channel",
            channel_id=channel_id,
            resolved_to=GATED,
        )
        return GATED

    stored = row[0]
    level = canonical_level(stored)
    if level == UNATTENDED:
        return UNATTENDED

    if stored is not None and stored != GATED:
        # Not an error, but worth a row: this is the schema comment's rule
        # actually firing, and the operator should be able to find out that a
        # channel they believe is unattended is in fact gated by a typo.
        log_event(
            conn,
            "graduation.unrecognized_level",
            channel_id=channel_id,
            stored=stored,
            resolved_to=GATED,
        )

    return GATED


# ---------------------------------------------------------------------------
# REQ-028's slow direction -- earning autonomy
# ---------------------------------------------------------------------------

#: One batched query for a channel's trailing cycles. See
#: `channel_cycle_history` for what a "cycle" is and what this join can and
#: cannot see.
#:
#: ONE round trip regardless of window size. Supabase is across the network and
#: per-row chatter is the cost model this project was told to design around --
#: and a promotion check that issued a query per cycle would do it in a loop
#: over every channel.
_CYCLE_HISTORY_SQL = """
    SELECT a.id,
           a.decision,
           a.decided_at,
           ci.id,
           cv.qa_json,
           (p.id IS NOT NULL) AS reached_this_channel
      FROM approvals a
      JOIN content_items ci ON ci.id = a.content_item_id
      JOIN channels c ON c.id = %s AND c.asset_id = ci.asset_id
      LEFT JOIN content_variants cv
        ON cv.content_item_id = ci.id AND cv.is_selected
      LEFT JOIN publications p
        ON p.content_item_id = ci.id AND p.channel_id = c.id
     WHERE a.decided_at IS NOT NULL
       AND (p.id IS NOT NULL OR a.decision = 'rejected')
     ORDER BY a.decided_at DESC, a.id DESC
     LIMIT %s
"""


def channel_cycle_history(conn: Any, channel_id: int, limit: int) -> list[dict]:
    """
    The channel's trailing `limit` cycles, most recent first. One query.

    WHAT A CYCLE IS, AND WHY THIS DEFINITION
    ----------------------------------------
    One decided approval that reached this channel: either a post actually
    carried by it (a `publications` row for this `(content_item, channel)`), or
    a REJECTION of an item on this channel's asset.

    The rejection half is not a nicety, it is what stops the approval-rate floor
    being vacuous. Every `publications` row exists BECAUSE a human approved the
    item -- `approve_and_begin` raises `NotApproved` before any marker is
    written -- so a window built from publications alone would compute an
    approval rate of exactly 1.0 forever, and REQ-028's second floor would be a
    gate nothing can fail. A window that selects nothing it could refuse is the
    same defect as a `pytest -k` filter that deselects every test: green, and
    asserting nothing.

    ATTRIBUTION, AND ITS LIMIT, STATED PLAINLY
    ------------------------------------------
    A rejection is per-ITEM, not per-channel -- Telegram asks once about a post
    and the operator answers once, for every channel that post was going to. So
    a rejection is attributed to every channel on the item's asset. That is the
    SAME attribution `demote` uses when a rejection demotes "the channel(s) that
    were the target of that approval", applied consistently in both directions.
    Using a strict rule for the punishing direction and a lenient one for the
    rewarding direction is precisely how a gate becomes asymmetrically
    permissive.

    The limit that follows from it: two sibling channels on one asset share
    every rejection in their histories. They do NOT share their publications --
    a channel refused for `account_not_configured` gets no row, so its window is
    genuinely its own -- but the rejection half is asset-grained, and this
    docstring is the place that says so rather than a reader inferring
    per-channel precision the join cannot deliver. D-58's grain holds where it
    matters most: the LEVEL is per-channel and the demotion is per-channel, so a
    shared rejection gates both siblings rather than promoting one on the
    other's record.

    Returns dicts with `approval_id`, `content_item_id`, `decided_at`,
    `approved` and `gates_passed`. Never raises for an unknown channel -- an id
    nothing resolves to has no history, which is correctly reported as no
    evidence rather than as an error.
    """
    # Imported here rather than at module scope, on `ops/submit.py`'s own
    # precedent: `all_passed` is the single authority on what "passed" means,
    # and re-expressing it as SQL in the query above would be a second
    # implementation that goes stale the first time a gate is added. The lazy
    # import also keeps the read path from depending on the generation package
    # being loadable just to resolve an autonomy level.
    from generation.qa_gates import all_passed

    rows = conn.execute(_CYCLE_HISTORY_SQL, (channel_id, int(limit))).fetchall()

    history: list[dict] = []
    for approval_id, decision, decided_at, content_item_id, qa_json, _reached in rows:
        verdicts = qa_json if isinstance(qa_json, dict) else {}
        history.append(
            {
                "approval_id": approval_id,
                "content_item_id": content_item_id,
                "decided_at": decided_at,
                # Exact match against the one value that means yes, for the same
                # reason `autonomy_level_for` matches `UNATTENDED` exactly: NULL,
                # '' and any decision vocabulary added later must count as NOT
                # approved. The permissive reading is the one that promotes.
                "approved": decision == "approved",
                "gates_passed": all_passed(verdicts),
            }
        )
    return history


def evaluate_promotion(conn: Any, channel_id: int) -> bool:
    """
    Has this channel earned `unattended`? Reads the bar, never sets it.

    REQ-028's rule, literally: both the quality-gate pass rate and the
    human-approval rate must hold above their floors across the trailing
    `min_cycles` cycles. Fewer than `min_cycles` on record is False -- not
    enough evidence to have an opinion, which is REQ-005's discipline applied to
    a governance decision instead of a strategy one.

    BOTH floors, never either. `and`, not `or`, and the tests pin each half
    failing alone: a channel whose gates always pass but whose operator keeps
    rejecting it is producing technically-valid posts nobody wants.

    Raises `AutonomyGraduationThresholdsNotSet` when the operator has not set
    the bar -- fail-closed, propagated rather than swallowed so a caller cannot
    mistake "no bar configured" for "did not qualify". `review_channel` is the
    place that turns it into a quiet False, and it says why.

    NOTE THE NUMBERS ARE NOT HERE. `min_cycles`, `pass_rate_threshold` and
    `approval_rate_threshold` are read from `config/invariants.yaml` through
    `config.settings`, which REQ-008's hook and allowlist deny to every agent.
    Hardcoding any of the three in this file would put the pass mark inside code
    an agent can propose edits to, which is the failure the whole invariants
    layer exists to prevent.
    """
    thresholds = get_autonomy_graduation_thresholds()

    history = channel_cycle_history(conn, channel_id, limit=thresholds.min_cycles)
    if len(history) < thresholds.min_cycles:
        return False

    total = len(history)
    pass_rate = sum(1 for cycle in history if cycle["gates_passed"]) / total
    approval_rate = sum(1 for cycle in history if cycle["approved"]) / total

    return (
        pass_rate >= thresholds.pass_rate_threshold
        and approval_rate >= thresholds.approval_rate_threshold
    )


def promote(conn: Any, channel_id: int) -> None:
    """
    Raise this channel to `unattended`, and say so in the event log.

    Deliberately does NOT re-check `evaluate_promotion`. The caller decides;
    this writes. Folding the check in here would make the function that MOVES
    the level and the function that JUDGES it the same thing -- and the
    operator's own force-gate has no symmetric "force-promote" precisely because
    raising a channel must never be a one-click action.

    `from_level` is read BEFORE the write so the event records the TRANSITION
    rather than just the destination: "promoted to unattended" from an
    already-unattended channel is a different fact from a real promotion, and
    only the before-value can tell them apart afterwards. Read and write sit in
    ONE transaction so the pair cannot half-happen on an autocommit connection
    -- an event row claiming a transition the UPDATE never made would be worse
    than no event at all.
    """
    with conn.transaction():
        before = conn.execute(
            "SELECT autonomy_level FROM channels WHERE id = %s FOR UPDATE",
            (channel_id,),
        ).fetchone()

        if before is None:
            # No such channel. Logged rather than raised, matching
            # `autonomy_level_for`: a promotion aimed at nothing changed
            # nothing, and turning a bookkeeping miss into an exception would
            # let it take down whatever sweep called it.
            log_event(
                conn,
                "graduation.unknown_channel",
                channel_id=channel_id,
                attempted="promote",
            )
            return

        conn.execute(
            "UPDATE channels SET autonomy_level = %s WHERE id = %s",
            (UNATTENDED, channel_id),
        )
        log_event(
            conn,
            "graduation.promoted",
            channel_id=channel_id,
            # Canonicalized the same way the reader canonicalizes: anything
            # outside the vocabulary WAS gated in effect, so that is what the
            # event records it as.
            from_level=before[0] if before[0] in LEVELS else GATED,
            to_level=UNATTENDED,
        )


# ---------------------------------------------------------------------------
# What the operator sees
# ---------------------------------------------------------------------------

#: Every channel's level plus its last transition, in ONE query.
#:
#: A `LATERAL` subquery rather than one lookup per channel: Supabase is across
#: the network and the autonomy panel renders every channel in the portfolio, so
#: a per-row event lookup is exactly the chatter CLAUDE.md's deviation 1 says to
#: design around. `idx_events_category_ts` serves the inner scan.
#:
#: The channel id is compared as TEXT (`detail->>'channel_id' = c.id::text`)
#: rather than cast to bigint. A cast would raise on the first event row whose
#: `channel_id` is not numeric -- and `events.detail` is free-form JSONB written
#: by every module in this system, so "no writer does that today" is a fact with
#: an expiry date. A panel that 500s because some unrelated event logged a
#: string is a bad trade for a marginally tidier comparison.
_AUTONOMY_PANEL_SQL = """
    SELECT c.id, c.asset_id, c.platform, c.handle, c.autonomy_level, c.status,
           e.category, e.ts, e.detail
      FROM channels c
      LEFT JOIN LATERAL (
           SELECT ev.category, ev.ts, ev.detail
             FROM events ev
            WHERE ev.category IN ('graduation.promoted', 'graduation.demoted')
              AND ev.detail->>'channel_id' = c.id::text
            ORDER BY ev.id DESC
            LIMIT 1
      ) e ON TRUE
     ORDER BY c.platform, c.handle, c.id
"""


def channel_autonomy_rows(conn: Any) -> list[dict]:
    """
    Every channel's EFFECTIVE autonomy level and last transition. One query.

    "Effective", not stored, and the distinction is the reason this returns both.
    A row holding `'UNATTENDED'` is treated as GATED by every code path in this
    system, so a panel that rendered the raw column would tell the operator a
    channel is unattended while the publish path keeps asking them to approve
    every post -- a screen and a system that disagree while both behave exactly
    as written. `level` is what the system does; `stored` is what the column
    says; `mismatched` is true when they differ, which is a row worth repairing.

    `can_force_gate` is computed here rather than in a template so the "is there
    an action to offer" question has one answer in one place. It is false for a
    row already storing exactly `'gated'` and for a NULL row -- NULL is the
    honest, correct, universal starting state, not a defect, and offering an
    action that would change nothing observable is the dead control 07-UI-SPEC
    forbids. It is TRUE for a mismatched row, because force-gating is the repair.

    `asset_id` is carried per row (D-66/T-09-07) so a caller can scope this
    panel to one asset through `dashboard.asset_scope.scope_by_asset` the same
    way `ops/reporting.py`'s rows already could -- `_AUTONOMY_PANEL_SQL` did not
    select it before this, which is why this was the one read D-66 flagged as
    needing a SQL change before it could be scoped at all.
    """
    rows = []
    for (
        channel_id,
        asset_id,
        platform,
        handle,
        stored,
        status,
        category,
        ts,
        detail,
    ) in conn.execute(_AUTONOMY_PANEL_SQL).fetchall():
        level = canonical_level(stored)
        rows.append(
            {
                "channel_id": channel_id,
                "asset_id": asset_id,
                "platform": platform,
                "handle": handle,
                "status": status,
                "level": level,
                "stored": stored,
                "mismatched": stored is not None and stored not in LEVELS,
                "can_force_gate": stored is not None and stored != GATED,
                "last_transition": category,
                "last_transition_at": ts,
                "last_transition_reason": (detail or {}).get("reason"),
            }
        )
    return rows


# ---------------------------------------------------------------------------
# REQ-028's fast direction -- losing autonomy
# ---------------------------------------------------------------------------


def demote(conn: Any, channel_id: int, *, reason: str) -> None:
    """
    Pull this channel back to `gated`. Immediately, unconditionally, always.

    REQ-028: "any safety-gate failure or manual rejection demotes it back." The
    three words that shape this function are ANY, IMMEDIATELY and BACK:

      * NO WINDOW AND NO AVERAGING. A demotion that had to clear a rate floor
        would let a channel keep publishing unattended through the very incident
        that proved it should not. One event is the whole evidence requirement.
      * NO THRESHOLD READ. `evaluate_promotion` refuses to act when the operator
        has not set a bar; this one does not consult the bar at all, so an unset
        `autonomy_graduation` block cannot stop a demotion. The fail-closed
        direction for promotion is "do nothing"; for demotion it is "do it
        anyway", and wiring both through the same config read would have made
        the second inherit the first's refusal.
      * IDEMPOTENT. Demoting an already-gated channel is a no-op on the level
        and still writes the event. Callers demote whole channel SETS on a
        refusal path and must not have to check first -- and the event is the
        point anyway: "the safety gate refused a post for this channel" is a
        fact worth recording whether or not the level moved.

    NEVER RAISES for an unknown channel, for the same reason `autonomy_level_for`
    does not: every caller is on a path that is already refusing something, and
    a bookkeeping miss must not replace a clear refusal with a stack trace.

    `reason` is required and keyword-only so no caller can pass one positionally
    by accident and end up recording a channel id as a cause.
    """
    if not isinstance(reason, str) or not reason.strip():
        # An empty reason is the one input worth refusing: a demotion nobody can
        # explain afterwards is a channel the operator finds gated with no
        # account of why, which is how automated governance loses trust.
        #
        # `isinstance` rather than `str(reason).strip()`, and the difference is
        # not pedantry: `str(None)` is `'None'`, which is non-empty, so the
        # tempting one-liner would have recorded `reason: "None"` in the event
        # log and called it an explanation.
        raise ValueError(
            f"demote() requires a non-empty reason, got {reason!r} -- an "
            f"unexplained demotion is the one an operator cannot act on."
        )

    with conn.transaction():
        before = conn.execute(
            "SELECT autonomy_level FROM channels WHERE id = %s FOR UPDATE",
            (channel_id,),
        ).fetchone()

        if before is None:
            log_event(
                conn,
                "graduation.unknown_channel",
                channel_id=channel_id,
                attempted="demote",
                reason=reason,
            )
            return

        conn.execute(
            "UPDATE channels SET autonomy_level = %s WHERE id = %s",
            (GATED, channel_id),
        )
        from_level = before[0] if before[0] in LEVELS else GATED
        log_event(
            conn,
            "graduation.demoted",
            channel_id=channel_id,
            from_level=from_level,
            to_level=GATED,
            reason=reason,
            # Whether the level actually MOVED, recorded rather than inferred
            # from `from_level`. A dashboard listing "last transition" needs to
            # tell a real pull-back from the fifth idempotent no-op in a row.
            changed=from_level != GATED,
        )


def review_channel(conn: Any, channel_id: int) -> bool:
    """
    Promote this channel if it has earned it. Returns whether it moved.

    The composition a scheduled sweep or an operator command calls.

    NOT CALLED FROM THE APPROVE/PUBLISH PATH, and that placement is a threat
    mitigation rather than a preference (T-07-07). If promotion ran inside the
    cycle that just published, a channel demoted seconds earlier by a safety
    failure could be re-promoted by the very same cycle's arithmetic -- the
    demotion real, recorded, and undone before anyone read the event.
    Evaluation belongs on a separate clock from publishing.

    THERE IS NO AUTOMATIC CALLER TODAY, deliberately and visibly: all three
    thresholds ship null, so a scheduled sweep would do nothing but refuse on a
    cadence forever. Wiring one is a one-line trigger registration the day an
    operator writes the numbers, and this docstring is where that reader starts.

    Swallows `AutonomyGraduationThresholdsNotSet` into `False`. That is the
    fail-closed direction rather than a softening of it: "the bar is unset" and
    "this channel has not cleared the bar" produce the same outcome -- the
    channel stays gated -- and a sweep has nothing useful to do with the
    exception. Note the asymmetry with `evaluate_promotion`, which propagates: a
    caller asking the QUESTION deserves to know the bar is missing; a sweep
    taking the ACTION only needs to not take it.
    """
    try:
        if not evaluate_promotion(conn, channel_id):
            return False
    except AutonomyGraduationThresholdsNotSet:
        return False

    promote(conn, channel_id)
    return True
