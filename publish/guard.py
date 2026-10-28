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
# The SIX categorical columns, imported rather than re-listed. `ops/submit.py`
# imports the same constant for the same reason and takes the same documented
# exemption in the cascade scan scope: a second copy of this list is a second
# reading of REQ-021's schema, and the copy that drifts is the one nobody
# re-reads. This guard and the correlation audit must agree about which columns
# constitute "tagged", because the audit is what later reads them.
from strategy.correlation import CATEGORICAL_COLUMNS
from tools.hooks.gates import register_gated_tool

__all__ = [
    "DISCLOSURE_FIELDS",
    "GATED_TOOL_NAME",
    "PRIVACY_LEVELS",
    "SELF_ONLY",
    "AlreadyPublished",
    "AttributesNotSet",
    "AttributesPartial",
    "CapabilityNotProbed",
    "DisclosureNotProbed",
    "DisclosureNotSet",
    "PlatformUnknown",
    "PublishRefused",
    "PublishedAsDraft",
    "VisibilityNotProbed",
    "VisibilityNotSet",
    "capability_probe_passed",
    "enforce_attributes_present",
    "enforce_publish_invariants",
    "facebook_media_types",
    "facebook_media_types_of",
    "idempotency_key_for",
]

#: The concrete tool name Phase 5's publish tool will carry. Registered at
#: import (bottom of this module) per D-41 and review warning WR-07.
GATED_TOOL_NAME = "publish_content_item"

#: Platform -> the path in `post_info` that carries the platform's own
#: AI-disclosure flag. THE one place this mapping is written for the enforcement
#: path (D-41). Dotted paths are resolved by `_disclosed()` below.
#:
#: `[CITED]` docs.zernio.com/platforms/instagram, fetched 2026-08-27:
#: `isAiGenerated` is documented as applying to feed posts, Reels, Stories AND
#: carousels, "so Instagram can apply its AI-generated label".
#:
#: `[CITED]` docs.zernio.com/platforms/tiktok, fetched 2026-08-27:
#: `video_made_with_ai`. NOT `is_aigc` -- that name belongs to TikTok's direct
#: API (the `connectors/tiktok_oauth.py` track). Sending one where the other is
#: expected discloses nothing on the path the request actually travels.
#:
#: `[V]` developers.facebook.com Graph API Reference, Page `/photos` edge,
#: fetched 2026-08-27: `provenance_info.is_gen_ai`. This entry was `None` until
#: plan 02-03 -- the earlier absence-based finding ("no Facebook equivalent
#: found") was checked against Zernio's docs and Meta's POLICY pages; a direct
#: read of Meta's API reference found the field, so the finding is withdrawn
#: rather than hedged.
#:
#: A NESTED path, and the nesting matters: a flat `post_info.get(field)` check
#: would read `None` for a perfectly disclosed Facebook payload, and the
#: tempting "fix" -- adding a flat `provenance_info` key -- would send Meta a
#: field it ignores while our own guard reported success.
#:
#: Having the field is NOT the same claim as the field working on our path.
#: D-29 routes publishing through Zernio, whose Facebook docs expose no
#: provenance field, so whether the bridge FORWARDS it is `[M]` and unobserved.
#: That second question is what the `ai_disclosure` capability probe below
#: answers, and until it does, a Facebook publish is refused.
DISCLOSURE_FIELDS: dict[str, str] = {
    "instagram": "isAiGenerated",
    "tiktok": "video_made_with_ai",
    "facebook": "provenance_info.is_gen_ai",
}

#: `[V]` TikTok's privacy enum (SPIKE-002 transcription, corroborated by D-30).
#: Restated from `connectors/payload_builders.py` rather than imported, and the
#: direction of the dependency is the reason: `publish/` is the enforcement
#: layer and must not import from `connectors/` to decide whether to refuse --
#: a guard that depends on the thing it guards can be disarmed by editing the
#: thing it guards. `tests/test_visibility_probe.py` compares the two copies.
PRIVACY_LEVELS = (
    "PUBLIC_TO_EVERYONE",
    "MUTUAL_FOLLOW_FRIENDS",
    "FOLLOWER_OF_CREATOR",
    "SELF_ONLY",
)

#: The only TikTok visibility permitted before D-32's probe row exists.
SELF_ONLY = "SELF_ONLY"

#: Capability names in `capability_probes` (migration 004).
CAPABILITY_PUBLIC_VISIBILITY = "public_visibility"
CAPABILITY_AI_DISCLOSURE = "ai_disclosure"

#: D-49 (operator, 2026-09-01). The AI disclosure Facebook publishes carry IN THE
#: CAPTION, because the provider exposes no structured field for it.
#:
#: Matched case-insensitively as a substring, so "Made with AI", "made with ai"
#: and "... — Made with AI." all satisfy it. Deliberately a plain phrase and not
#: a regex: this string is the entire REQ-002 mechanism on this platform, and a
#: regex is a thing that can be subtly wrong in a way a literal cannot.
AI_DISCLOSURE_CAPTION_MARKER = "made with ai"

#: Where the caption lives in `post_info`. One name, because the builders and the
#: guard disagreeing about which key holds the caption is the WINDOWS #21 defect
#: in a new place — two readings of one payload, silently different.
CAPTION_KEY = "caption"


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


class CapabilityNotProbed(PublishRefused):
    """
    The payload is compliant, but we have never OBSERVED this capability working.

    The distinction from `DisclosureNotSet` is the whole idea of probe-then-trust
    (D-32, generalized in migration 004). `DisclosureNotSet` means the caller did
    not disclose. This means the caller disclosed correctly and we still cannot
    show that the disclosure -- or the visibility -- actually took effect on the
    platform, because nobody has ever looked.

    A vendor documenting a field is not evidence that the field works on our
    path; TikTok's own rule is that unaudited clients' content is restricted to
    private viewing `[V]`, and a 200 response cannot tell you which happened.
    `CLAUDE.md` names promoting an `[M]` claim to certainty as the most likely
    way this project fails, so the promotion is made a physical act: an operator
    runs `ops/record_probe.py` with evidence, and the row is what lifts the gate.
    """

    reason = "capability_not_probed"


class VisibilityNotProbed(CapabilityNotProbed):
    """
    D-32 / REQ-032: no `('tiktok','public_visibility')` row, so SELF_ONLY stands.

    NOT a subclass of `DisclosureNotSet` -- visibility and disclosure are
    different questions, and collapsing them would make a Telegram page about a
    silently-private post read as a compliance failure.
    """

    reason = "visibility_not_probed"


class VisibilityNotSet(PublishRefused):
    """
    A TikTok payload with no usable `privacy_level` at all.

    Refused rather than treated as "not SELF_ONLY, therefore probe-gated",
    because those two are only the same answer while the probe is unrecorded.
    The moment a `public_visibility` row exists, a payload with no privacy_level
    would sail through the probe gate and let TikTok pick the visibility -- which
    is precisely the silent-visibility failure D-32 exists to catch, arriving
    through the door D-32 just opened.
    """

    reason = "visibility_not_set"


class PublishedAsDraft(PublishRefused):
    """
    REQ-001-adjacent, WR-08: a TikTok payload whose `draft` is not False.

    TikTok's `draft: True` sends the post to the Creator Inbox instead of
    publishing it, and the response still carries a post id. Left unchecked,
    `publications` records `status='published'` with a `platform_post_id` for a
    post nobody can see -- a row that asserts something untrue about the world,
    which is the same harm as an undisclosed publish arriving at a compliant-
    looking log.

    Refused here as well as in `build_tiktok_post_info` for the D-41 reason: the
    builder is where a payload is USUALLY made, the guard is where every payload
    passes. Zernio's envelope sends `settings.draft` and a top-level `draft`
    together and which one it honours is [ASSUMED] -- an assumption is not
    something to publish on.
    """


class DisclosureNotProbed(CapabilityNotProbed, DisclosureNotSet):
    """
    No `ai_disclosure` probe row for this platform + media type.

    Inherits from BOTH, and the second parent is the fail-closed argument
    `PlatformUnknown` already makes: a caller writing the obvious
    `except DisclosureNotSet` must also refuse the case where the disclosure
    mechanism itself is unproven. "We cannot show this disclosed" has to land in
    the same branch as "this does not disclose", or the honest answer becomes
    the one that publishes.

    `reason` stays distinct because the two need different operator responses:
    `disclosure_not_set` is a payload bug someone fixes in code;
    `disclosure_not_probed` is a fact about the world that someone has to go and
    observe.
    """

    reason = "disclosure_not_probed"


class AttributesNotSet(PublishRefused):
    """
    REQ-021: this content item has no `content_attributes` row.

    A SIBLING of the other refusals in this family rather than a subclass of any
    of them, because it answers a question none of them asks. `DisclosureNotSet`
    is about the payload, `AlreadyPublished` is about the world, and this is
    about a fact that had to be recorded BEFORE either mattered. What it shares
    with them -- and the only thing it needs to share -- is `PublishRefused`, so
    every existing `except PublishRefused` caller is already correct for it.

    Why this must be a refusal and never a repair
    ----------------------------------------------
    The obvious "helpful" version of this check writes the missing row, or
    infers attributes from the caption, or fills defaults. Every one of those
    chooses the attributes while the outcome is either known or imminent, which
    is the exact confound REQ-021 exists to prevent: Brief §A5's causal reads are
    valid only because the attribute was fixed before the post went out. An
    inferred row does not merely fail to help -- it looks identical, in the
    table, to one that was chosen honestly, so it poisons every later analysis
    silently. There is no repair path in this module and none may be added.
    """

    reason = "attributes_not_set"


class AttributesPartial(AttributesNotSet):
    """
    REQ-021: the `content_attributes` row exists and one or more columns say
    nothing.

    WR-05, and 05-VERIFICATION's schema check behind it: the guard used to be
    `SELECT 1`, which proves a row EXISTS and not that it is populated, and all
    six categorical columns were NULLABLE in production -- so an all-NULL row
    satisfied REQ-021 completely. There was no second line of defence behind the
    guard either. Migration 011 closes the schema half; this closes the guard
    half, and the two are deliberately independent (see below).

    A SUBCLASS of `AttributesNotSet` rather than a sibling, which is the
    opposite of the choice `learning/scorecards.py` makes for
    `SelfAssessmentRefused`, and for a reason that inverts cleanly. There, a
    self-grade misread as a permissions problem would send somebody to fix the
    wrong thing. Here the two facts have the SAME remedy and the same verdict:
    REQ-021's tagging did not happen for this item, nothing may publish, and no
    repair path exists for either. So every `except AttributesNotSet` written
    against the missing-row case is already correct for this one, and `reason`
    keeps them countable apart in `events` where the distinction is forensic.

    NOT named `AttributesIncomplete`, deliberately: `ops.submit` already exports
    a class by that name for the SAME rule at the other end (an operator's
    `--attr` flags, refused before any row is written). Two identically-named
    exception classes in one tree is a caught-nothing `except` waiting to
    happen, and the two are not interchangeable -- that one is input validation
    and raises before a `content_items` INSERT; this one is a `PublishRefused`.

    Blank strings count as saying nothing
    ---------------------------------------
    `''` is not NULL and the schema's NOT NULL would admit it. For REQ-021's
    purpose it is identical: an empty `hook_type` is not a hook type anybody
    chose, and Brief §A5's attribute-level read cannot use it. `ops.submit`
    refuses blanks on input for the same reason, so the two ends agree.
    Migration 011 adds the matching CHECK, and this check still runs anyway --
    a guard that trusted the schema would stop enforcing the moment a later
    migration relaxed a column, which is the exact history WR-05 records.
    """

    reason = "attributes_partial"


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


def _disclosed(post_info: Any, path: str) -> bool:
    """
    Resolve a dotted disclosure path and require the leaf to be literally `True`.

    `is True`, never truthiness: `1`, `"true"` and a non-empty dict are all
    truthy and none of them is a disclosure. A truthiness check here is how
    REQ-002 quietly becomes "something roughly like disclosure was present".
    """
    node: Any = post_info
    for part in path.split("."):
        if not isinstance(node, dict):
            return False
        node = node.get(part)
    return node is True


def capability_probe_passed(
    conn: psycopg.Connection,
    platform: str,
    capability: str,
    media_type: str = "any",
) -> bool:
    """
    Has this capability been OBSERVED working? Read from the DB, at CALL time.

    Never cached, never read at import, never memoised on a module global.
    `[edge REQ-032/ordering]` -- an operator who records a probe must not have to
    restart the orchestrator for it to take effect, and more importantly an
    operator who REVOKES a probe (because the observation turned out to be
    wrong) must not have a stale in-process `True` keeping a gate open until the
    next reboot. One indexed lookup on a unique key is cheap; a wrong cached
    permission is not.

    A row with `media_type='any'` satisfies ANY media type -- that is what 'any'
    means in migration 004 ("observed for this platform regardless of media
    type"). A row with a specific media_type satisfies only that one: a photo
    observation must not lift the gate for video, which is the generalization
    Assumption A2 exists to prevent.

    Exported for plan 02-08's production wiring, which calls it in
    `ops/submit.py` and passes the resulting booleans into
    `connectors/payload_builders.py`'s probe arguments. That is the whole reason
    the builders take booleans rather than a connection: ONE read, one answer,
    so the builder and this guard cannot disagree about what has been observed.
    """
    row = conn.execute(
        "SELECT 1 FROM capability_probes "
        "WHERE platform = %s AND capability = %s AND media_type IN (%s, 'any') "
        "LIMIT 1",
        (
            str(platform).strip().lower(),
            str(capability).strip().lower(),
            str(media_type or "any").strip().lower(),
        ),
    ).fetchone()
    return row is not None


def facebook_media_types(post_info: Any) -> tuple[str, ...]:
    """
    Which media types this Facebook payload actually contains.

    PUBLIC (plan 02-08) rather than private, and for the same reason
    `capability_probe_passed` is: `ops/submit.py` has to decide which
    `ai_disclosure` probes a Facebook payload needs BEFORE the builder will
    build it, and this guard re-derives the same set afterwards. Two
    derivations of "which media types are in here" would be two chances to
    disagree, and the disagreement's shape is a payload the builder cleared and
    the guard refuses -- or worse, the other way round.

    Every distinct type must be separately probed, because Meta's own docs split
    exactly here: `provenance_info` is documented on the Page `/photos` edge
    `[V]` and appears nowhere in the `/videos` or Reels finish-phase parameter
    lists `[V-negative]`. A mixed post is therefore not "probably fine because
    the photo half is" -- it is two claims, and both have to have been observed.

    An undeterminable payload falls back to `('any',)`, which needs an explicit
    'any' row. That is the refuse-closed direction: we would rather demand an
    observation we may not need than skip one we did.
    """
    items = post_info.get("mediaItems") if isinstance(post_info, dict) else None
    return facebook_media_types_of(items)


def facebook_media_types_of(items: Any) -> tuple[str, ...]:
    """
    The same derivation, from a bare media-item list.

    `ops/submit.py` holds the items BEFORE a payload exists to read them out of
    -- the builder has not run yet, and running it is what the answer decides.
    Offering this entry point is what keeps that caller from wrapping the list
    in a `{"mediaItems": ...}` dict just to unwrap it one line later: on this
    path a hand-built dict shaped like a payload is exactly the thing plan 02-08
    prohibits, and a prohibition nobody can comply with gets ignored.
    """
    if not isinstance(items, (list, tuple)) or not items:
        return ("any",)
    kinds: list[str] = []
    for item in items:
        raw = item.get("type") if isinstance(item, dict) else None
        kind = str(raw).strip().lower() if raw else "any"
        # Zernio/Meta say "image"; `capability_probes` and TikTok say "photo".
        # Normalised HERE, in one place, rather than letting an operator guess
        # which vocabulary a probe row should be recorded under.
        kind = "photo" if kind == "image" else kind
        if kind not in kinds:
            kinds.append(kind)
    return tuple(kinds)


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
    AlreadyPublished     -- REQ-001: this (item, channel) already published.
    DisclosureNotSet     -- REQ-002: the payload does not disclose.
    PlatformUnknown      -- REQ-002, fail-closed: unknown platform, cannot prove.
    VisibilityNotSet     -- REQ-032: TikTok payload names no privacy_level.
    VisibilityNotProbed  -- REQ-032/D-32: non-SELF_ONLY with no probe row.
    DisclosureNotProbed  -- REQ-002: disclosure MECHANISM unobserved here.

    The last three are new in plan 02-03 and none of them widened the signature:
    everything the probe gates need (privacy_level, media_type, mediaItems) is
    already inside `post_info`, which is the object the builders produced. D-41
    marks this signature costly to change because Phase 5's hook is written
    against it, so reading the payload we already have beats adding a parameter
    that a future caller could pass inconsistently with the payload.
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

    disclosed = _disclosed(post_info, field)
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
            disclosure_field_present=isinstance(post_info, dict)
            and field.split(".")[0] in post_info,
        )
        raise exc

    # -- REQ-032 / D-32 + the probe-then-trust gates --------------------------
    # Read from `capability_probes` HERE, on this call, on this connection. Not
    # at import, not from a module global, not from config. That is what makes
    # "passing flips a stored flag, not a code path" literally true.
    _enforce_probe_gates(
        conn,
        content_item_id=content_item_id,
        channel_id=channel_id,
        platform=str(platform).strip().lower(),
        post_info=post_info,
        idempotency_key=key,
    )

    return key


def enforce_attributes_present(
    conn: psycopg.Connection,
    *,
    content_item_id: int,
    channel_id: int,
    platform: str,
    idempotency_key: str,
) -> None:
    """
    REQ-021's before-publish half: refuse an item with no `content_attributes`.

    A SIBLING of `enforce_publish_invariants`, not an extension of it. D-41
    marks that signature costly to change because Phase 5's publish hook is
    written against it, and this check needs nothing that signature carries --
    it reads one row keyed on the content item. So it is its own function, and
    the orchestrator calls both at the same pre-platform seam. One call site,
    two rules, no widened contract.

    Read-only, and that is a guarantee rather than an implementation note. See
    `AttributesNotSet` on why a repair path would be worse than the gap it
    closes.

    "Before or never" is a property of the schema, not of this function
    -------------------------------------------------------------------------
    `content_attributes` has no surrogate `id`; its primary key IS
    `content_item_id` (migration 002, and §B5 gives the table no id column). So
    the table can hold exactly zero or one row per item, there is no
    `ON CONFLICT ... DO UPDATE` shape that lets a late write masquerade as an
    on-time one without a second visible statement, and a row that exists here
    at publish time is a row that was written before publish time. This check is
    therefore a genuine test of the invariant rather than a proxy for it -- which
    is not true of most "was this recorded?" gates, and is worth stating because
    it is the reason no timestamp comparison is needed.

    Existence is not completeness (WR-05)
    -------------------------------------------------------------------------
    This was `SELECT 1` until 05-VERIFICATION checked the production schema:
    all six categorical columns were NULLABLE, so an all-NULL row -- a row that
    exists and says nothing -- passed. Both writers happened to populate all
    six, which meant REQ-021 was held by two call sites' discipline rather than
    by anything that would refuse a third. It now reads the six columns and
    refuses a row with a hole in it, so the guard is at least as strict as
    `ops.submit`, which has always refused to CREATE one.

    The column names are imported from `strategy.correlation`, the module
    that later READS them, so "tagged" means the same set of columns at both
    ends of the requirement.

    Raises
    ------
    AttributesNotSet -- no `content_attributes` row for `content_item_id`.
    AttributesPartial -- the row exists with a NULL or blank categorical column.
    """
    selected = ", ".join(CATEGORICAL_COLUMNS)
    row = conn.execute(
        f"SELECT {selected} FROM content_attributes WHERE content_item_id = %s",
        (content_item_id,),
    ).fetchone()
    if row is not None:
        unset = [
            column
            for column, value in zip(CATEGORICAL_COLUMNS, row)
            if value is None or not str(value).strip()
        ]
        if not unset:
            return

        partial = AttributesPartial(
            f"content item {content_item_id} has a content_attributes row whose "
            f"{unset} say nothing, so REQ-021 refuses to publish it. A row that "
            f"exists is not a row that was filled in: the attribute-level read "
            f"in Brief §A5 is valid only because each attribute was CHOSEN "
            f"before the outcome was known, and a NULL or blank column records "
            f"no choice at all. This guard does not write, default or infer the "
            f"missing values, for the same reason it does not create the row -- "
            f"a value picked now is indistinguishable in the table from one "
            f"picked honestly. Supply them at creation: "
            f"`strategy.allocator.build_week_calendar` writes all "
            f"{len(CATEGORICAL_COLUMNS)} from the channel's declared "
            f"vocabulary, and `ops.submit` takes them as `--attr NAME=VALUE` "
            f"(story_type optional; it records `none`/`unspecified`)."
        )
        _refuse(
            conn,
            partial,
            content_item_id=content_item_id,
            channel_id=channel_id,
            platform=platform,
            idempotency_key=idempotency_key,
            unset_columns=unset,
        )
        raise partial

    exc = AttributesNotSet(
        f"content item {content_item_id} has no content_attributes row, so "
        f"REQ-021 refuses to publish it. Attributes must be written BEFORE "
        f"publish, never inferred after: attributes chosen knowing the outcome "
        f"are what makes an attribute-level read confounded, and the confounded "
        f"row is indistinguishable in the table from an honest one. This guard "
        f"does not write, default or infer the row, deliberately -- the only two "
        f"outcomes are a pre-existing row or this refusal. "
        f"`strategy.allocator.build_week_calendar` writes the item and its "
        f"attributes in ONE transaction, which is the path that produces a "
        f"publishable item."
    )
    _refuse(
        conn,
        exc,
        content_item_id=content_item_id,
        channel_id=channel_id,
        platform=platform,
        idempotency_key=idempotency_key,
    )
    raise exc


def _enforce_probe_gates(
    conn: psycopg.Connection,
    *,
    content_item_id: int,
    channel_id: int,
    platform: str,
    post_info: Any,
    idempotency_key: str,
) -> None:
    """
    The three probe-then-trust refusals. Split out to keep the entry point readable.

    Deliberately NOT given its own public name or its own callers: this is one
    half of `enforce_publish_invariants`, and a second public entry point into
    the enforcement path is a second thing a future caller can forget to call.
    D-41's whole argument is that there is exactly one door.
    """

    def refuse(exc: PublishRefused, **detail: Any) -> None:
        _refuse(
            conn,
            exc,
            content_item_id=content_item_id,
            channel_id=channel_id,
            platform=platform,
            idempotency_key=idempotency_key,
            **detail,
        )
        raise exc

    # (a) D-32 / REQ-032 -- TikTok visibility -------------------------------
    if platform == "tiktok":
        # WR-08. Before visibility: a draft is not published at all, so asking
        # who can see it is the wrong question.
        #
        # ABSENT is treated as False here, deliberately unlike privacy_level two
        # lines down, which refuses when absent. The asymmetry is not sloppiness
        # -- it tracks what the platform does with silence. A payload naming no
        # privacy_level lets TikTok choose the visibility, which is the silent-
        # visibility failure D-32 exists to catch. A payload naming no `draft`
        # publishes: TikTok's default is not-a-draft, and Zernio's envelope sends
        # a top-level `draft: False` besides. Requiring the key to be present
        # would refuse every hand-made payload without closing any hole, and a
        # guard that refuses safe things is a guard someone eventually loosens.
        draft = post_info.get("draft", False) if isinstance(post_info, dict) else False
        if draft is not False:
            refuse(
                PublishedAsDraft(
                    f"post_info.draft is {draft!r}, not False. TikTok's draft "
                    f"flag sends the post to the Creator Inbox instead of "
                    f"publishing it while still returning a post id, so this "
                    f"would write a publications row describing a post nobody "
                    f"can see. Build the payload with "
                    f"build_tiktok_post_info(), which sets draft=False."
                ),
                draft=draft,
            )
        privacy_level = post_info.get("privacy_level") if isinstance(post_info, dict) else None
        if privacy_level not in PRIVACY_LEVELS:
            refuse(
                VisibilityNotSet(
                    f"post_info.privacy_level is {privacy_level!r}, which is not "
                    f"one of {PRIVACY_LEVELS} [V]. REQ-032 caps TikTok visibility "
                    f"at {SELF_ONLY}; a payload that names no level would let the "
                    f"platform choose one, which is the silent-visibility failure "
                    f"D-32 exists to catch."
                ),
                privacy_level=privacy_level,
            )
        if privacy_level != SELF_ONLY and not capability_probe_passed(
            conn, "tiktok", CAPABILITY_PUBLIC_VISIBILITY
        ):
            refuse(
                VisibilityNotProbed(
                    f"privacy_level {privacy_level!r} is refused: no "
                    f"('tiktok','{CAPABILITY_PUBLIC_VISIBILITY}') row exists in "
                    f"capability_probes, so REQ-032/D-32 pins visibility to "
                    f"{SELF_ONLY}. TikTok restricts all content from unaudited "
                    f"clients to private viewing [V]; the bridge's claim to be an "
                    f"audited client is [M] vendor marketing, and a 200 response "
                    f"cannot distinguish a public post from a silently private "
                    f"one. Record the probe only after observing a post publicly "
                    f"visible from a LOGGED-OUT view."
                ),
                privacy_level=privacy_level,
                capability=CAPABILITY_PUBLIC_VISIBILITY,
            )

    # (b) + (c) REQ-002 -- the disclosure MECHANISM, not the payload ---------
    # Instagram is absent from this list and the asymmetry is evidence-shaped:
    # `isAiGenerated` is documented to cover feed posts, Reels, Stories AND
    # carousels [CITED], so there is no unobserved media type to gate on. Adding
    # a probe requirement there would be caution wearing evidence's clothes.
    gated_media_types: tuple[str, ...] = ()
    if platform == "facebook":
        # D-49 (operator, 2026-09-01) REPLACES the probe requirement here.
        #
        # WAS: every Facebook publish refused, because Zernio exposes no
        # structured AI-disclosure field and an unobserved mechanism cannot be
        # trusted (WINDOWS #17, Open Question 2 resolved NEGATIVE). That refusal
        # was correct and it blocked the asset's PRIMARY channel and largest
        # audience — 35K followers against Instagram's 1.9K — indefinitely,
        # waiting on a provider capability that does not exist.
        #
        # NOW: disclosure happens IN THE CAPTION, and this gate verifies it.
        #
        # Why this satisfies REQ-002 rather than bending it. The invariant
        # requires that every published item DISCLOSES, and forbids logic that
        # hides or minimizes AI use. It does not mandate a particular transport
        # for the disclosure — a caption a human reads discloses at least as
        # plainly as a boolean a human never sees. What it forbids is publishing
        # undisclosed, and this refuses exactly that.
        #
        # It is also STRICTER than the probe it replaces, in the way that counts.
        # A probe row is recorded ONCE and then trusted forever; this is checked
        # on EVERY publish, against the actual bytes about to go out. The rejected
        # alternative — publish undisclosed and rely on Meta's automatic labelling
        # — depends on a third party detecting embedded provenance we do not yet
        # emit (REQ-002's C2PA half is Phase 3), so it is an assumption about
        # someone else's system where this is a fact about ours.
        caption = post_info.get(CAPTION_KEY) if isinstance(post_info, dict) else None
        caption_text = caption if isinstance(caption, str) else ""
        if AI_DISCLOSURE_CAPTION_MARKER not in caption_text.casefold():
            refuse(
                DisclosureNotSet(
                    f"Facebook publishes disclose in the CAPTION (D-49), and this "
                    f"caption does not. It must contain "
                    f"{AI_DISCLOSURE_CAPTION_MARKER!r} (case-insensitive); got "
                    f"{caption_text[:120]!r}. Zernio exposes no structured "
                    f"AI-disclosure field for Facebook (WINDOWS #17), so the "
                    f"caption IS the REQ-002 mechanism on this platform — there "
                    f"is no flag elsewhere that could be covering for it. Add the "
                    f"disclosure to the caption; do not remove this check."
                ),
                capability=CAPABILITY_AI_DISCLOSURE,
                media_type="caption",
            )
        # Falls through with gated_media_types empty: the caption check above IS
        # the Facebook disclosure gate now, so no probe row is required.
    elif platform == "tiktok":
        raw = post_info.get("media_type") if isinstance(post_info, dict) else None
        if raw and str(raw).strip().lower() == "photo":
            # Assumption A2. `video_made_with_ai` is named for video and
            # TikTok's docs are silent on photo-carousel applicability, so a
            # photo post carrying the flag is a payload we cannot prove
            # disclosed anything.
            gated_media_types = ("photo",)

    for media_type in gated_media_types:
        if capability_probe_passed(
            conn, platform, CAPABILITY_AI_DISCLOSURE, media_type
        ):
            continue
        refuse(
            DisclosureNotProbed(
                f"the AI-disclosure path for {platform!r} media_type "
                f"{media_type!r} has never been OBSERVED working: no "
                f"('{platform}','{CAPABILITY_AI_DISCLOSURE}','{media_type}') row "
                f"(nor an 'any' row) exists in capability_probes. The payload "
                f"DOES disclose -- this refusal is about the mechanism, not the "
                f"caller. REQ-002 was not amended (operator, 2026-08-27): we "
                f"refuse rather than publish undisclosed. Record the probe with "
                f"`python -m ops.record_probe --platform {platform} --capability "
                f"{CAPABILITY_AI_DISCLOSURE} --media-type {media_type} "
                f"--evidence ...` once it is seen working on the wire."
            ),
            capability=CAPABILITY_AI_DISCLOSURE,
            media_type=media_type,
        )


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
