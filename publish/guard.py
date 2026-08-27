"""
D-41: ONE guard function, holding REQ-001 and REQ-002 together.

Why the two invariants share a function rather than sitting in two
-------------------------------------------------------------------
REQ-001 says the `(content_id, channel)` check "lives in a `PreToolUse` hook,
not a prompt". Hooks fire on agent tool calls; agents are Phase 5. A CLI command
calling a Python function never passes through a hook, so as literally written
the invariant's enforcement point does not exist in the path Phase 2 builds
(D-41 states this plainly rather than papering over it).

The resolution is this module: the idempotency check and the disclosure check
live in one function that the publish path calls unconditionally before any
platform call, and Phase 5's hook delegates HERE instead of reimplementing them.
REQ-001's intent -- structurally impossible, not prompt-dependent -- is
satisfied, with exactly one place the rule is written and no window in which the
CLI path and the agent path can disagree. D-41 marks this signature "costly" to
change for that reason: Phase 5's hook is written against it.

Fail-closed by inheritance (the `db/spend_guard.py` trick, deliberately copied)
------------------------------------------------------------------------------
`PlatformUnknown` is a SUBCLASS of `DisclosureNotSet`, which is a subclass of
`PublishRefused`. So the obvious caller -- `except PublishRefused: refuse` -- is
also correct for the degenerate case where this guard has never been taught
which field a platform discloses through. An unknown platform is not a platform
with no disclosure requirement, exactly as `SpendCapNotConfigured` records that
an unset cap is not an unlimited cap.

What is deliberately NOT here
-----------------------------
Payload BUILDING. This guard refuses a payload that does not disclose; it never
repairs one, defaults one, or synthesizes one. REQ-002's prohibition is not
"disclosure is on by default" -- it is that no code path may publish with the
flag unset, and a guard that quietly set the flag for a caller who forgot would
be exactly the silent downgrade the requirement forbids, wearing a helpful face.
`connectors/payload_builders.py` (plan 02-03) is where a compliant payload gets
built, and it refuses an override that unsets the flag rather than ignoring it.
"""

from __future__ import annotations

from typing import Any

import psycopg

from db.client import log_event
from tools.hooks.gates import register_gated_tool

__all__ = [
    "DISCLOSURE_FIELDS",
    "GATED_TOOL_NAME",
    "AlreadyPublished",
    "DisclosureNotSet",
    "PlatformUnknown",
    "PublishRefused",
    "enforce_publish_invariants",
    "idempotency_key_for",
]

#: The concrete tool name Phase 5's publish tool will carry. Registered at
#: import (bottom of this module) per D-41 and review warning WR-07.
GATED_TOOL_NAME = "publish_content_item"

#: Platform -> the field name in `post_info` that carries the platform's own
#: AI-disclosure flag. THE one place this mapping is written for the enforcement
#: path (D-41), read by `ops/submit.py` when it builds a payload so the builder
#: cannot name a different field than the guard checks.
#:
#: `[CITED]` docs.zernio.com/platforms/instagram, fetched 2026-08-27:
#: `isAiGenerated` is documented as applying to feed posts, Reels, Stories AND
#: carousels, "so Instagram can apply its AI-generated label".
#:
#: Only `instagram` is here on purpose. TikTok's `video_made_with_ai` is
#: `[CITED]` too but its applicability to PHOTO posts is unconfirmed (CONTEXT
#: Must Verify #2), and Facebook has NO confirmed disclosure field at all
#: (RESEARCH Open Question 2, an absence rather than a gap in our reading). Plan
#: 02-03 grounds both. Until then an `instagram`-only mapping plus the
#: fail-closed unknown-platform branch below is the honest state: a platform
#: this guard cannot prove discloses does not publish.
DISCLOSURE_FIELDS: dict[str, str] = {
    "instagram": "isAiGenerated",
}


class PublishRefused(Exception):
    """
    The publish was refused before any platform call. Never a transport failure.

    `reason` is machine-readable because the two questions a caller has -- "do I
    retry this?" and "what do I tell the operator?" -- have different answers per
    subclass, and a caller forced to parse the message string is a caller whose
    behaviour changes when someone rewords a sentence. Same argument
    `db/spend_guard.py` makes for `SpendCapExceeded.reason`.
    """

    reason = "publish_refused"


class DisclosureNotSet(PublishRefused):
    """
    REQ-002: the payload does not carry the platform's AI-disclosure flag as
    literally `True`.

    Refused identically whether the field is absent, `False`, `None`, `0` or the
    string `"false"`. Treating a present-but-falsy value as "the caller decided"
    would make the invariant a default; treating an absent field as "nothing to
    disclose" would make it an opt-in. It is neither -- REQ-002 says EVERY
    published item, and non-disclosure is the only documented distribution
    penalty in this space `[V]`.
    """

    reason = "disclosure_not_set"


class PlatformUnknown(DisclosureNotSet):
    """
    This guard has not been taught which field this platform discloses through.

    A SUBCLASS of DisclosureNotSet, not a sibling: we cannot prove the payload
    discloses, and "cannot prove" must land in the same branch as "does not".
    The alternative -- passing an unrecognised platform through -- would mean a
    typo in a `channels.platform` value publishes with no disclosure check at
    all, which is the exact structural hole REQ-002 exists to close.
    """

    reason = "platform_unknown"


class AlreadyPublished(PublishRefused):
    """
    REQ-001: a `publications` row for this (content_item_id, channel_id) is
    already `published`.

    A `failed` row does NOT raise this. D-40 makes each channel an independent
    act with its own row, and a failed channel must be retryable without
    re-approving the item or touching its siblings. The distinction is the whole
    difference between "idempotent" and "single-shot".
    """

    reason = "already_published"


def idempotency_key_for(content_item_id: int, channel_id: int) -> str:
    """
    The deterministic key, derived exactly as the schema's own comment dictates.

    `db/migrations/002_full_schema.sql:418-422`, quoted:

        idempotency_key is a DETERMINISTIC derivation of (content_item_id,
        channel_id) -- e.g. f"{content_item_id}:{channel_id}" -- never a random
        value.

    Nothing random, nothing time-dependent, no attempt counter. A retry
    recomputes the same string and collides on the UNIQUE index instead of
    running a check-then-insert with a TOCTOU window between the check and the
    POST -- which is what makes REQ-001 true by construction rather than by
    diligence.
    """
    return f"{content_item_id}:{channel_id}"


def _disclosure_field(platform: Any) -> str | None:
    if not isinstance(platform, str):
        return None
    return DISCLOSURE_FIELDS.get(platform.strip().lower())


def _refuse(
    conn: psycopg.Connection,
    exc: PublishRefused,
    *,
    content_item_id: int,
    channel_id: int,
    platform: Any,
    idempotency_key: str,
    **detail: Any,
) -> None:
    """
    Write the forensic event BEFORE the exception propagates.

    Mirrors `db/spend_guard.py:233-244`. The connection is in autocommit, so the
    row is durable even though the caller is about to unwind -- a circuit
    breaker that trips without leaving a trace is indistinguishable from a
    system that has quietly stopped working.

    `post_info` itself is never logged. It carries operator-written caption text
    and, later, generated copy; the forensic question is "which rule refused,
    for which item, on which channel", and the answer to that does not need the
    payload.
    """
    log_event(
        conn,
        "publish.refused",
        reason=exc.reason,
        content_item_id=content_item_id,
        channel_id=channel_id,
        platform=platform,
        idempotency_key=idempotency_key,
        **detail,
    )


def enforce_publish_invariants(
    conn: psycopg.Connection,
    *,
    content_item_id: int,
    channel_id: int,
    platform: str,
    post_info: dict,
) -> str:
    """
    REQ-001 + REQ-002, checked together. Returns the deterministic idempotency key.

    Call this UNCONDITIONALLY before any platform API call, before the upload
    step, and before anything else with an external side effect. There is no
    exception path and no override parameter, by design: an override is a code
    path that publishes undisclosed, and REQ-002 forbids one even as a fallback.

    Keyword-only arguments on purpose. Phase 5's hook is written against this
    signature (D-41: "costly" to change), and positional arguments would let a
    future caller swap `content_item_id` and `channel_id` -- two integers, no
    type error, a key that points at the wrong publication.

    Raises
    ------
    AlreadyPublished  -- REQ-001: this (item, channel) already published.
    DisclosureNotSet  -- REQ-002: the payload does not disclose.
    PlatformUnknown   -- REQ-002, fail-closed: unknown platform, cannot prove.
    """
    key = idempotency_key_for(content_item_id, channel_id)

    # -- REQ-001 -------------------------------------------------------------
    # The pre-check. It is NOT the whole mechanism -- the UNIQUE index on
    # idempotency_key is, because a check and an insert in two statements have a
    # race between them. This read exists to refuse BEFORE the platform call
    # (which the index cannot do, since it only fires on the write afterwards),
    # and the two together are what REQ-001 asks for.
    row = conn.execute(
        "SELECT status, platform_post_id FROM publications WHERE idempotency_key = %s",
        (key,),
    ).fetchone()
    if row is not None and row[0] == "published":
        exc = AlreadyPublished(
            f"content item {content_item_id} is already published to channel "
            f"{channel_id} (idempotency_key={key!r}, "
            f"platform_post_id={row[1]!r}); REQ-001 refuses a second platform call"
        )
        _refuse(
            conn,
            exc,
            content_item_id=content_item_id,
            channel_id=channel_id,
            platform=platform,
            idempotency_key=key,
            existing_platform_post_id=row[1],
        )
        raise exc

    # -- REQ-002 -------------------------------------------------------------
    field = _disclosure_field(platform)
    if field is None:
        exc = PlatformUnknown(
            f"no AI-disclosure field is known for platform {platform!r}, so this "
            f"guard cannot prove the payload discloses. REQ-002 refuses rather "
            f"than passing an unchecked platform through. Known platforms: "
            f"{sorted(DISCLOSURE_FIELDS)}"
        )
        _refuse(
            conn,
            exc,
            content_item_id=content_item_id,
            channel_id=channel_id,
            platform=platform,
            idempotency_key=key,
        )
        raise exc

    disclosed = isinstance(post_info, dict) and post_info.get(field) is True
    if not disclosed:
        exc = DisclosureNotSet(
            f"post_info.{field} must be literally True for platform {platform!r} "
            f"-- REQ-002 requires the AI-disclosure flag on EVERY published item, "
            f"and non-disclosure is the only documented distribution penalty in "
            f"this space [V]. No platform penalizes content for being "
            f"AI-generated; hiding it is what gets penalized."
        )
        _refuse(
            conn,
            exc,
            content_item_id=content_item_id,
            channel_id=channel_id,
            platform=platform,
            idempotency_key=key,
            disclosure_field=field,
            # The FIELD's presence, never the payload. "absent" and "present but
            # not True" need different operator responses.
            disclosure_field_present=isinstance(post_info, dict) and field in post_info,
        )
        raise exc

    return key


# ---------------------------------------------------------------------------
# D-41 / WR-07: register the concrete tool name at import.
#
# `is_gated()`'s regex would ALREADY match "publish_content_item" -- "publish" is
# in GATED_TOOL_NAMES and the pattern matches it at a token boundary. This call
# is here anyway, and deliberately: a future rename to something like
# `send_to_channel` would silently stop being covered if the code had been
# written to depend on that coincidence, and the failure would be invisible
# (a gate that stops firing looks exactly like a gate nothing triggers).
# WR-07 is the recorded warning that this exact shape is how REQ-010's deny-all
# quietly stops covering a new tool.
# ---------------------------------------------------------------------------
register_gated_tool(GATED_TOOL_NAME)
