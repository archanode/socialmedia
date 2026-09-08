"""
REQ-028's autonomy gate: may this channel publish without asking a human?

This module is the first slice of Phase 7's graduation machinery. It answers
ONE question -- what autonomy level is this channel at -- and it answers it
fail-closed. Promotion, demotion and the evidence thresholds that drive them are
07-02's job and deliberately absent here; a reader looking for them should not
find a half-built version in this file.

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

from db.client import log_event

__all__ = ["GATED", "UNATTENDED", "LEVELS", "autonomy_level_for"]

#: Every post waits for a human. The state every channel ships in, and the
#: state any unrecognised value resolves to.
GATED = "gated"

#: The channel publishes without asking. The ONLY value that unlocks, matched
#: exactly -- no case folding, no stripping. See `autonomy_level_for`.
UNATTENDED = "unattended"

#: The closed vocabulary. Migration 017 (written by 07-03, applied by the
#: operator) adds the CHECK constraint that makes the database agree; until then
#: this function is the only thing enforcing it, which is the reason it refuses
#: rather than trusts.
LEVELS = (GATED, UNATTENDED)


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
    if stored == UNATTENDED:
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
