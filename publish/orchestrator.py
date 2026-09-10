"""
The publish driver: approval opens the transaction, channels publish independently.

This is `tests/test_outbox.py`'s `TokenRefreshFlow` -- the proven per-kind wrapper
over `db/outbox.py`, already exercised against SPIKE-002's ten crash scenarios --
rebuilt for `kind='publish'` with a per-channel loop. Nothing about the outbox
primitive is reimplemented here; what is added is the two things D-14 says belong
to whoever owns the kind: the probe that answers "did the effect happen", and the
decision about what to do with each answer.

The three-step shape, and why the middle step has no transaction
----------------------------------------------------------------
    1. begin_intent   -- COMMITTED before the platform call
    2. the platform call, with NO transaction open
    3. clear_intent   -- the publications row AND the marker deletion, one txn

Step 2 runs outside a transaction because over networked Postgres an open
transaction spanning an HTTP call holds row locks for the duration of somebody
else's outage (`db/outbox.py:41-49`). If the process dies between 2 and 3 the
post exists and nothing recorded it -- that cannot be prevented, and pretending
otherwise is the failure D-14 names. What IS guaranteed is that the crash leaves
a committed marker, so the next run finds it, PROBES rather than retrying blind,
and records the post it already made. That is how REQ-001's "exactly one platform
post" survives a crash in the dangerous window.

D-39: approval is what opens the transaction
--------------------------------------------
The operator's Telegram reply is what writes the approval DECISION and every
per-channel `begin_intent` marker inside ONE `conn.transaction()`, satisfying
REQ-001's *same-transaction* wording literally rather than approximately.
psycopg nests `begin_intent`'s inner transaction as a savepoint, so the whole set
commits or none of it does.

Auto-approval was rejected (D-39) because the approval row would then exist while
encoding no decision -- REQ-001's guarantee structurally present and semantically
empty, first genuinely tested in Phase 5 with generated content, which is the
worst possible time to discover it.

D-40: channels are independent acts, not one distributed transaction
--------------------------------------------------------------------
Each channel gets its own intent, its own `publications` row and its own
outcome. A failure on one NEVER rolls back a sibling's success: the sibling's
post exists on a platform and cannot be unpublished, so a record that erased it
would be a lie about the world. A retry re-attempts only the channels that
failed -- the guard refuses the ones that succeeded, before any platform call.
"""

from __future__ import annotations

import dataclasses
import json
import pathlib
from typing import Any, Callable, Iterable, Sequence

import psycopg

from connectors.ports import AccountStatusUnavailable, extract_post_id
from db.client import log_event
from db.outbox import CrashInjected, begin_intent, clear_intent, pending_intents
from ops.graduation import DEMOTED_BY_REJECTION, demote
from publish.guard import (
    PublishRefused,
    enforce_attributes_present,
    enforce_publish_invariants,
    idempotency_key_for,
)

__all__ = [
    "ApprovalAlreadyDecided",
    "ApprovalOutcome",
    "ChannelResult",
    "ChannelTarget",
    "NeedsOperator",
    "NotApproved",
    "ProvenanceLost",
    "approve_and_begin",
    "approve_and_begin_now",
    "publish_item",
    "request_approval",
]

#: The outbox `kind` for this path. Joins `token_refresh` as a second kind; the
#: primitive itself is unchanged (D-12).
KIND = "publish"

#: Crash seams the tests drive. Named to match `tests/test_outbox.py`'s
#: vocabulary so the two files can be read side by side.
CRASH_POINTS = ("after_marker", "after_post", "before_commit")


class NeedsOperator(Exception):
    """
    Unrecoverable without a human. The page-the-operator path.

    Raised when a pending intent exists and the adapter offers no way to ask the
    platform whether the post happened. Retrying blind could double-post and
    giving up silently could lose a post -- so neither is done. The marker is
    left in place, which is what keeps the state known-uncertain rather than
    quietly wrong.
    """


class NotApproved(Exception):
    """The operator did not approve, or never answered. Nothing was published."""


class ApprovalAlreadyDecided(Exception):
    """
    This approval already carries a human decision. Nothing was published.

    CR-02 (2026-09-08 review). `approvals.decision` is the half of an approval a
    HUMAN actually made, and until this existed nothing on the publish path ever
    read it. The payload fingerprint guards WHAT publishes -- item, variant,
    caption, bytes, channel set, autonomy -- and deliberately not the decision,
    so a rejected approval re-approved from a stale dashboard tab produced a
    byte-identical hash, sailed through every check, published to a live brand
    channel, and then overwrote `decision='rejected'` with `'approved'`. The
    operator's "no" was gone from the record, which is worse than the publish.

    `AlreadyPublished` does not cover it. That guard needs a `publications` row,
    and a rejection leaves none -- no row, no marker, nothing to refuse against.

    The refusal is an ALLOWLIST, not a denylist of bad decisions: `decision IS
    NULL` is the only state that means "still awaiting a human", and every other
    value -- `rejected`, `approved`, a vocabulary this code has not been taught,
    or a decision that could not be read at all -- takes this same branch. A
    check written as `if decision == "rejected"` would be the permissive default
    T-06-15 already cost this project once, and the fingerprint refusal's own
    "absence and mismatch take the SAME branch" note says why.

    Carries `.decision` so a caller can say WHICH decision without re-querying.
    """

    def __init__(self, message: str, *, decision: object = None) -> None:
        super().__init__(message)
        self.decision = decision


class ProvenanceLost(Exception):
    """
    The bytes about to be uploaded do not carry the provenance they were signed
    with. T-03-26.

    Raised out of the lazy `public_url` closure, so it lands in
    `_publish_one_channel`'s upload handler -- the one site that CLEARS the
    intent marker, because an upload that never returned a URL is provably
    upstream of `adapter.publish` and "it did not happen" is a fact rather than
    a guess. The channel fails with the reason recorded, no platform call is
    made, and no operator is paged to confirm a post that does not exist.

    It fails every channel identically, which is the correct outcome without
    being a special case: this is a property of the ARTIFACT, so no channel
    could have published it, and D-40's independence is preserved rather than
    bypassed with an item-level abort.

    Deliberately NOT a `PublishRefused`. The guard's refusals are decisions about
    a PAYLOAD, checked before the upload exists; this is a decision about bytes.
    """


#: The C2PA validation states this path will publish.
#:
#: RESTATED rather than imported from `generation/c2pa_embed.VALID_STATES`, for
#: the reason `generation/compliance.py` restates the disclosure marker: the
#: layer doing the checking must not take its RULE from the layer being checked,
#: or the check can be relaxed by editing the thing it is checking.
#: `test_provenance_before_upload.py::test_the_accepted_states_agree_with_the_signer`
#: compares the two, so drift is a test failure rather than a live surprise.
#:
#: The MECHANISM is shared: `verify_manifest` is a twenty-line wrapper over
#: `c2pa.Reader`, the authority here is the c2pa library rather than any code of
#: ours, and a second hand-rolled reader would be a second place to get "read
#: the manifest" wrong. Sharing a reader and restating a rule is the line.
ACCEPTED_VALIDATION_STATES: frozenset[str] = frozenset({"Valid", "Trusted"})


def _require_provenance(asset_path: str | None, content_item_id: int) -> None:
    """
    Re-verify the signature on the bytes, HERE, immediately before they are read.

    T-03-26. `embed_manifest` proves the bytes were valid at signing time, in
    that process. `content_variants.asset_path` then names a file in a
    `tempfile.mkdtemp` work dir that has to survive until the operator approves
    -- hours later, in a different process -- and `upload_asset` checked only
    `source.is_file()`. A file substituted in that window with a stripped,
    forged or re-signed manifest uploaded clean, and nothing could have detected
    it even in principle: `generation_jobs.request_json` records the PROMPT
    digest, never an artifact digest.

    Medium, not high: exploiting it needs local write access to the work dir,
    which buys an attacker worse things. What makes it worth one function call
    is that the same call closes truncation and accidental corruption too, and
    it is the only control standing between a swept work dir (WR-10, unfixed)
    and a publish of bytes nobody signed.

    Position is the point. Not in `_publishable_variant`, which runs BEFORE the
    operator is paged and would leave the whole approval wait uncovered; not in
    `upload_asset`, which is also `run_submit`'s uploader and would refuse every
    hand-made post, none of which has a manifest and none of which should
    (`ops/submit.py` contains no c2pa code, by design -- a human's JPEG is not
    AI-generated). Here: after approval, inside the lazy `public_url` closure,
    one statement before the bytes are read, and reached only for a variant the
    database says this pipeline generated.

    `verify_manifest` REPORTS rather than judges (`c2pa_embed.py:409-423`)
    precisely so a caller can make this decision; the judgement is the two lines
    below and it lives in this file.
    """
    from generation.c2pa_embed import ManifestMissing, verify_manifest

    # ABSENCE is somebody else's refusal, and a better-worded one. `upload_asset`
    # runs on the very next line, does `pathlib.Path(...).is_file()` and raises
    # `UploadRefused: no such asset file: <path>` -- which is the right message
    # for a NULL column, for a URL written where a path belongs (CR-01), and for
    # an artifact a work-dir sweep deleted. Preempting it with a provenance
    # complaint would send the operator looking for tampering when the fault is
    # that there are no bytes at all. Nothing is bypassed: a SUBSTITUTED file
    # exists, and everything that exists is checked below.
    if not asset_path or not pathlib.Path(str(asset_path)).is_file():
        return
    try:
        state = verify_manifest(asset_path)["validation_state"]
    except ManifestMissing as exc:
        raise ProvenanceLost(
            f"content {content_item_id}'s selected variant was generated by "
            f"this pipeline, so it was signed -- and {asset_path} carries no "
            f"readable C2PA manifest now: {exc}. Something replaced, truncated "
            f"or re-encoded the file between signing and this upload. Refusing "
            f"to publish bytes whose origin nothing can check (REQ-002)."
        ) from exc

    if state not in ACCEPTED_VALIDATION_STATES:
        raise ProvenanceLost(
            f"content {content_item_id}'s asset {asset_path} carries a manifest "
            f"whose validation state is {state!r}, not one of "
            f"{sorted(ACCEPTED_VALIDATION_STATES)}. It verified at signing time, "
            f"so the bytes or the signature changed afterwards. "
            f"Embedded-but-unverifiable provenance asserts an origin nothing "
            f"can check, which is worse than none."
        )


@dataclasses.dataclass(frozen=True)
class ChannelTarget:
    """One channel's half of a publish: where it goes and what payload goes with it."""

    channel_id: int
    platform: str
    post_info: dict


@dataclasses.dataclass(frozen=True)
class ChannelResult:
    """
    What happened on ONE channel. Never an exception across the fan-out.

    `status` vocabulary, and the reason each is distinct:
      published      -- the post exists and `publications` records it.
      refused        -- the guard said no BEFORE any external side effect.
                        `reason` carries which invariant refused.
      failed         -- an attempt was made and did not complete. A
                        `publications` row records it, and a retry is permitted.
      needs_operator -- known-uncertain. The marker is still set and nothing
                        automatic will touch this channel again.
    """

    channel_id: int
    status: str
    platform_post_id: str | None = None
    error: str | None = None
    reason: str | None = None
    recovered: bool = False


@dataclasses.dataclass(frozen=True)
class ApprovalOutcome:
    approval_id: int
    decision: str | None
    #: channel_id -> attempt_id from `begin_intent`. Empty unless approved.
    attempts: dict[int, str] = dataclasses.field(default_factory=dict)


def _die(message: str) -> Callable[[], None]:
    """Build a crash seam callable for begin_intent/clear_intent."""

    def crash() -> None:
        raise CrashInjected(message)

    return crash


# ---------------------------------------------------------------------------
# D-39 -- approval opens the transaction
# ---------------------------------------------------------------------------


def _await_operator_decision(
    conn: psycopg.Connection,
    notifier: Any,
    content_item_id: int,
    max_polls: int,
) -> tuple[str | None, str | None]:
    """
    Read `getUpdates` until the operator answers. Returns (decision, callback_id).

    The operator's window is `max_polls * notify.telegram.POLL_SECONDS` -- the
    poll count IS the timeout, because each `poll_updates` blocks for one
    long-poll. An empty batch advances the count and nothing else.

    Two rules here are load-bearing and both come from `notify/telegram.py`:

    `offset` advances past EVERY update, including ones from other chats. The
    poll loop is a cursor over Telegram's queue, not a filter -- one stray
    message from a stranger would otherwise wedge it forever re-reading the same
    batch (`poll_updates` docstring).

    `from_operator` gates every update we ACT on (T-01-23). Telegram delivers
    updates from every chat the bot is in, so a consumer that parses
    `callback_data` without this check lets anyone who finds the bot approve this
    system's publications. An ignored callback is LOGGED rather than dropped
    silently: somebody pressing a button they should not have is worth a row.
    """
    offset: int | None = None
    approve = f"approve:{content_item_id}"
    reject = f"reject:{content_item_id}"

    for _ in range(max_polls):
        updates = notifier.poll_updates(offset)
        # An empty batch is Telegram saying "nothing in the last POLL_SECONDS",
        # NOT "the operator declined". Breaking here capped the operator's whole
        # window at one 30-second long-poll regardless of max_polls (CR-01) --
        # their Approve tap then reached a process that had already raised
        # NotApproved, leaving a permanently pending approvals row and an
        # orphaned draft item. The loop is bounded by max_polls, and only by
        # max_polls, so not-answering still terminates.
        for update in updates or ():
            if not isinstance(update, dict):
                continue
            update_id = update.get("update_id")
            if isinstance(update_id, int):
                offset = update_id + 1
            callback = update.get("callback_query")
            if not isinstance(callback, dict):
                continue
            data = str(callback.get("data", ""))
            if data not in (approve, reject):
                continue
            if not notifier.from_operator(update):
                log_event(
                    conn,
                    "publish.approval_ignored",
                    reason="not_from_operator",
                    content_item_id=content_item_id,
                    callback_data=data,
                    update_id=update_id,
                )
                continue
            return data.split(":", 1)[0], callback.get("id")
    return None, None


#: The `approvals.decided_via` vocabulary, from the column's own CHECK in
#: migration 002. The schema anticipated all three origins before any of them
#: existed; Phase 7 is what makes the second one real.
DECIDED_VIA = ("telegram", "dashboard", "auto")


def request_approval(
    conn: psycopg.Connection,
    content_item_id: int,
    notifier: Any = None,
    *,
    text: str | None = None,
    channel_count: int | None = None,
    media_path: str | None = None,
) -> int:
    """
    Open a PENDING approval, and page the operator only if there is one to page.

    Returns the new `approvals.id`. The row is INSERTed with `decision` NULL
    because the schema's own comment says a row exists from the moment approval
    is REQUESTED -- `idx_approvals_pending` is built for exactly that read, and
    it is what the dashboard's queue selects on.

    `notifier=None` is a first-class silent mode, not a convenience. Both new
    callers need the row without the Telegram round trip: the dashboard, where
    the operator is already looking at the page, and 07-02's auto-publish, where
    there is no operator by definition. Making silence an explicit argument is
    what stops a future caller from discovering that loading a web page sends a
    push notification to somebody's phone.
    """
    approval_id = conn.execute(
        "INSERT INTO approvals (content_item_id) VALUES (%s) RETURNING id",
        (content_item_id,),
    ).fetchone()[0]

    if notifier is not None:
        # `media_path` is forwarded, not interpreted. What the operator should
        # SEE is the caller's knowledge -- only `ops/submit.py` knows which
        # variant's bytes are about to go out -- and this function's job is to
        # open the approvals row and page. A notifier that does not accept the
        # argument is a notifier this call refuses to guess for.
        notifier.request_approval(
            text
            or (
                f"Publish content item {content_item_id} to "
                f"{channel_count} channel(s)?"
            ),
            content_item_id,
            media_path=media_path,
        )
    return int(approval_id)


def _finalize_decision(
    conn: psycopg.Connection,
    approval_id: int,
    content_item_id: int,
    channels: Sequence[ChannelTarget],
    *,
    decided_via: str,
) -> ApprovalOutcome:
    """
    D-39's transaction, extracted so there is exactly ONE of it.

    This is the block REQ-001's *same-transaction* wording is about: the
    approvals DECISION write and every per-channel `begin_intent` marker commit
    together or not at all. It was lifted verbatim out of `approve_and_begin`
    when the dashboard became a second approval origin -- parameterized on
    `decided_via` and on an EXISTING `approval_id`, and otherwise unchanged.

    Extracting it was the whole point of that refactor. The alternative was a
    dashboard path with its own copy of this transaction, which is how two
    publish implementations start: not by anyone deciding to write a second one,
    but by a second caller needing four of these five lines.

    `tests/test_publish_idempotency.py::test_the_approval_decision_and_every_
    intent_share_one_transaction` asserts the structure of this function, and
    that BOTH entry points reach it.

    Raises:
        ApprovalAlreadyDecided: the row already carries a human decision. The
            transaction rolls back, so no intent marker is left behind either.
    """
    if decided_via not in DECIDED_VIA:
        # Refused here rather than left to the CHECK constraint. The constraint
        # would raise mid-transaction, after `begin_intent` markers had been
        # created in the same block -- correct, but a rollback diagnosed from a
        # constraint name instead of from the caller's own bad argument.
        raise ValueError(
            f"decided_via must be one of {DECIDED_VIA}, got {decided_via!r}"
        )

    attempts: dict[int, str] = {}
    # ONE transaction: the decision and every per-channel marker. psycopg nests
    # begin_intent's own transaction as a SAVEPOINT, so this commits as a unit --
    # REQ-001's "written in the same transaction as approval", literally.
    with conn.transaction():
        # `AND decision IS NULL` -- CR-02/WR-10 (2026-09-08 review).
        #
        # Without it this UPDATE is a blind overwrite of whatever a human
        # already decided. Two distinct harms came through the same missing
        # clause: a REJECTED approval re-approved from a stale tab published and
        # then recorded itself as approved (CR-02), and a replayed approve of an
        # already-published Telegram decision moved `decided_at` to now() and
        # rewrote `decided_via` to say the dashboard did it (WR-10). The first
        # is a live post nobody authorised; the second silently destroys the
        # audit answer to "who approved this, and how", which
        # `approve_and_begin_now`'s own docstring names as the property worth
        # protecting.
        #
        # Refused HERE as well as in `ops.submit.resolve_pending_approval`, and
        # that is not redundancy for its own sake: this is the single write, in
        # the single transaction, that every approval origin passes through. A
        # guard only at the caller protects the callers that exist today.
        decided = conn.execute(
            "UPDATE approvals SET decision = %s, decided_at = now(), "
            "decided_via = %s WHERE id = %s AND decision IS NULL",
            ("approved", decided_via, approval_id),
        ).rowcount
        if decided != 1:
            # Raised inside the block, so the transaction rolls back and no
            # intent marker survives -- the decision and the markers commit
            # together or not at all, in both directions.
            raise ApprovalAlreadyDecided(
                f"approval {approval_id} is not pending: nothing was updated, so "
                f"a human decision already exists on that row and this call "
                f"would have overwritten it. Nothing was published. Re-submit "
                f"the item if it genuinely should go out.",
            )
        for target in channels:
            key = idempotency_key_for(content_item_id, target.channel_id)
            attempts[target.channel_id] = begin_intent(
                conn,
                KIND,
                key,
                payload={
                    # REFERENCES only. Never a credential, never a payload, never
                    # a URL that could expire -- recovery resolves what it needs
                    # from these three.
                    "content_item_id": content_item_id,
                    "channel_id": target.channel_id,
                    "platform": target.platform,
                },
            )

    return ApprovalOutcome(
        approval_id=approval_id, decision="approved", attempts=attempts
    )


def approve_and_begin_now(
    conn: psycopg.Connection,
    approval_id: int,
    content_item_id: int,
    channels: Sequence[ChannelTarget],
    *,
    decided_via: str,
) -> ApprovalOutcome:
    """
    Finalize an approval a human has ALREADY given, against an existing row.

    The dashboard's entry point, and 07-02's. No notifier, no poll: by the time
    this is called the decision has been made -- on a web page the operator is
    looking at, or by an autonomy level the operator set deliberately.

    It takes an EXISTING `approval_id` rather than inserting one, and that is
    the property worth protecting. Inserting a second `approvals` row for a
    decision that already has one would leave the queue showing a pending row
    forever after the post went out, and would break the audit answer to "who
    approved this, and how" by having two candidate rows.

    REQ-002 is preserved BY CONSTRUCTION rather than by a parallel check here:
    every `ChannelTarget` reaching this function was built by
    `ops.submit.post_info_for`, the single payload construction site where the
    AI-disclosure flag is set, and `publish.guard` re-checks it below.
    """
    return _finalize_decision(
        conn,
        approval_id,
        content_item_id,
        channels,
        decided_via=decided_via,
    )


def approve_and_begin(
    conn: psycopg.Connection,
    content_item_id: int,
    channels: Sequence[ChannelTarget],
    notifier: Any,
    *,
    text: str | None = None,
    media_path: str | None = None,
    max_polls: int = 10,
) -> ApprovalOutcome:
    """
    Ask the operator, then write the decision and every intent marker atomically.

    The approvals row is INSERTed pending (decision NULL) before the request is
    sent, because the schema's own comment says a row exists from the moment
    approval is requested -- `idx_approvals_pending` is built for exactly that
    read. The DECISION is written later, inside the transaction that also creates
    the markers, which is the half REQ-001's same-transaction wording is about.

    Raises `NotApproved` if the operator rejected or never answered. Nothing is
    published and no marker exists in that case, so a later re-submit is clean.

    UNCHANGED EXTERNALLY as of Phase 7. Same signature, same raises, same return
    type, same `decided_via='telegram'`. Its body is now three calls
    (`request_approval` -> `_await_operator_decision` -> `_finalize_decision`)
    instead of three inline blocks, because the dashboard needed the first and
    third without the second. `ops/submit.py`'s two call sites did not change,
    and `tests/test_outbox.py -k approve` plus `tests/test_publish_idempotency.py`
    are the gate on that claim.
    """
    approval_id = request_approval(
        conn,
        content_item_id,
        notifier,
        text=text,
        channel_count=len(channels),
        media_path=media_path,
    )

    decision, callback_id = _await_operator_decision(
        conn, notifier, content_item_id, max_polls
    )

    if callback_id is not None:
        # Telegram spins the button until this is called, so an approval flow
        # that forgets it looks broken to the operator even when it worked.
        notifier.answer_callback_query(
            callback_id, "Approved" if decision == "approve" else "Rejected"
        )

    if decision != "approve":
        if decision == "reject":
            conn.execute(
                "UPDATE approvals SET decision = %s, decided_at = now(), "
                "decided_via = %s WHERE id = %s",
                ("rejected", "telegram", approval_id),
            )
            # REQ-028: "any safety-gate failure or MANUAL REJECTION demotes it
            # back." Every channel this post was aimed at, not one -- the
            # operator rejected the ITEM, and they were being asked about all of
            # these at once. A rejection is the strongest signal there is that a
            # channel is not ready to publish without asking, because it is the
            # human saying so directly rather than a gate inferring it.
            #
            # Deliberately NOT applied to the no-answer branch below. Silence is
            # not a rejection -- the operator was asleep, or the poll window
            # expired -- and the row stays PENDING for exactly that reason.
            # Demoting on a timeout would let an unreachable phone quietly gate
            # the whole portfolio.
            for target in channels:
                demote(conn, target.channel_id, reason=DEMOTED_BY_REJECTION)
        # No decision at all leaves the row PENDING (decision NULL, decided_at
        # NULL) rather than inventing a rejection the operator never made.
        log_event(
            conn,
            "publish.not_approved",
            content_item_id=content_item_id,
            approval_id=approval_id,
            decision=decision,
        )
        raise NotApproved(
            f"content item {content_item_id} was not approved "
            f"(decision={decision!r}); nothing published"
        )

    return _finalize_decision(
        conn, approval_id, content_item_id, channels, decided_via="telegram"
    )


# ---------------------------------------------------------------------------
# D-40 -- the per-channel publish loop
# ---------------------------------------------------------------------------


def _content_ref(
    conn: psycopg.Connection, content_item_id: int
) -> tuple[str, str | None, bool]:
    """
    The item's stable UUID (D-35's object key), the selected asset's path, and
    whether those bytes came out of this pipeline.

    The third value is D-50's lineage fact, read from the same row rather than
    inferred: `content_variants.generation_job_id` is set by
    `generation/pipeline.generate_variant` in the SAME `UPDATE` that writes
    `asset_path`, and a hand-made `run_submit` post leaves it NULL. It is what
    lets `publish_item` demand provenance of generated bytes without demanding
    it of a human's JPEG (T-03-26).
    """
    row = conn.execute(
        "SELECT ci.uuid::text, cv.asset_path, cv.generation_job_id "
        "FROM content_items ci "
        "LEFT JOIN content_variants cv "
        "  ON cv.content_item_id = ci.id AND cv.is_selected "
        "WHERE ci.id = %s "
        "ORDER BY cv.id "
        "LIMIT 1",
        (content_item_id,),
    ).fetchone()
    if row is None:
        raise LookupError(f"no content_items row with id={content_item_id}")
    return row[0], row[1], row[2] is not None


def _platform_post_id(response: Any) -> str | None:
    """
    Dig the platform post id out of the response, or return None.

    Tolerant of the envelope on purpose: Zernio's publish response shape was NOT
    found in the docs fetched 2026-08-27 (RESEARCH Open Question 7), so pinning
    one key would encode a guess as a fact. What is NOT tolerant is the caller --
    a None here is treated as a failed publish, never as a success with a missing
    detail (threat T-01-13: a 200-shaped body with the id absent is how a caller
    records a post that does not exist).
    """
    # COLLAPSED to the single derivation in `connectors/ports` (WINDOWS #21,
    # closing WR-09). This function used to carry its own candidate list and its
    # own absence rule, and on 2026-08-31 they disagreed with the adapter's: the
    # first live publish SUCCEEDED, the adapter found the id at `post._id`, this
    # returned None, and the system recorded `failed` for a post that is on
    # Instagram. The record and the world disagreed -- the one direction REQ-001
    # exists to prevent.
    #
    # `tests/test_post_id_extractors_agree.py` guarded the two lists in step
    # afterwards, but parity over two hand-kept lists only catches divergence on
    # shapes somebody enumerated, and two gaps survived it: the lists were not
    # symmetric, and they disagreed on whether a falsy-but-present id (integer
    # `0`) counts. Sharing the derivation makes agreement structural instead of
    # asserted.
    #
    # Importing from `connectors.ports` keeps D-10's adapter-agnosticism: ports
    # is the contract module this file already depends on, not a provider's
    # transport.
    value = extract_post_id(response)
    return None if value is None else str(value)


def _apply_publication(
    content_item_id: int,
    target: ChannelTarget,
    key: str,
    post_id: str,
    ai_disclosed: bool,
) -> Callable[[psycopg.Connection], None]:
    """
    The DB half of the result, run INSIDE `clear_intent`'s transaction.

    Performs no I/O of its own -- it is executing inside a transaction holding
    row locks (`db/outbox.py:168-196`).

    `ON CONFLICT` handles the retry-after-failure case: a `failed` row from an
    earlier attempt becomes `published`. It does NOT paper over a double publish
    -- the guard already refused any pair whose row is `published`, and a second
    direct INSERT with the same key still raises on the UNIQUE constraint, which
    is what REQ-001's verification contract asserts.
    """

    def apply(conn: psycopg.Connection) -> None:
        conn.execute(
            "INSERT INTO publications "
            "(content_item_id, channel_id, idempotency_key, platform_post_id, "
            " ai_disclosed, status, published_at) "
            "VALUES (%s, %s, %s, %s, %s, 'published', now()) "
            "ON CONFLICT (idempotency_key) DO UPDATE SET "
            "  platform_post_id = EXCLUDED.platform_post_id, "
            "  ai_disclosed = EXCLUDED.ai_disclosed, "
            "  status = 'published', "
            "  published_at = EXCLUDED.published_at, "
            "  error = NULL",
            (content_item_id, target.channel_id, key, post_id, ai_disclosed),
        )

    return apply


#: How much of an unrecognised response body to keep in the event log. Enough to
#: read the envelope's shape, bounded so a huge or hostile body cannot bloat
#: `events`. The same 500-char discipline `zernio_client._scrub` already applies
#: to error text.
_PAYLOAD_LOG_LIMIT = 2000


def _payload_of(exc: BaseException) -> str | None:
    """
    The response body an exception carried, as text, or None.

    Exists because of a failure on 2026-08-31 that could not be diagnosed.
    `PublishResponseUnrecognised` carries `payload=` and its message tells the
    reader to "transcribe the real shape and correct PUBLISH_POST_ID_PATHS" --
    but `_fail_channel` logged only `str(exc)`, so the shape was never written
    down anywhere. The post had in fact published; the id was simply somewhere we
    did not look, and nothing recorded where.

    An instruction to inspect something, in a message logged instead of the thing
    it tells you to inspect, is not a diagnostic. This closes that.
    """
    return _as_log_text(getattr(exc, "payload", None))


def _as_log_text(payload: Any) -> str | None:
    """One response body, rendered for `events.detail` and bounded."""
    if payload is None:
        return None
    try:
        text = json.dumps(payload, default=str)
    except Exception:  # noqa: BLE001 -- a body we cannot serialise is still worth its repr
        text = repr(payload)
    if len(text) > _PAYLOAD_LOG_LIMIT:
        text = text[:_PAYLOAD_LOG_LIMIT] + f"...[truncated, {len(text)} chars]"
    return text


def _apply_failed_publication(
    content_item_id: int,
    target: ChannelTarget,
    key: str,
    error: str,
    ai_disclosed: bool,
) -> Callable[[psycopg.Connection], None]:
    """
    The failed-row write, as a callable so it can run inside `clear_intent`.

    Same SQL the leave-the-marker path runs directly; extracted so the
    never-reached-the-platform path can write the row and delete the marker in
    ONE transaction, exactly as the success path does. Two writes in two
    transactions would leave a window where the row says failed and the marker
    still says in-flight, which is the state this whole change exists to stop
    producing.
    """

    def apply(conn: psycopg.Connection) -> None:
        conn.execute(
            "INSERT INTO publications "
            "(content_item_id, channel_id, idempotency_key, ai_disclosed, status, error) "
            "VALUES (%s, %s, %s, %s, 'failed', %s) "
            "ON CONFLICT (idempotency_key) DO UPDATE SET "
            "  status = 'failed', "
            "  error = EXCLUDED.error "
            "WHERE publications.status <> 'published'",
            (content_item_id, target.channel_id, key, ai_disclosed, error),
        )

    return apply


def _fail_channel(
    conn: psycopg.Connection,
    content_item_id: int,
    target: ChannelTarget,
    key: str,
    error: str,
    ai_disclosed: bool,
    payload: str | None = None,
    clear_attempt: str | None = None,
) -> ChannelResult:
    """
    Record this channel as failed and CONTINUE.

    THE MARKER IS LEFT BY DEFAULT, and cleared only when the caller can prove the
    platform was never called (`clear_attempt`).

    Left by default because we usually do not know whether the platform processed
    the request -- a timeout is a request that may well have landed. Clearing it
    then would erase the only evidence an attempt was in flight, and the next run
    would re-publish blind. With the marker intact the next run probes.

    WINDOWS #20: that blanket rule was wrong for failures BEFORE the platform
    call. On 2026-08-31 the upload step failed because the D-34 bucket did not
    exist. Zernio was never contacted, so whether a post exists was not ambiguous
    -- it did not -- yet the marker for key '3:4' was left pending and needed
    manual `ops/publish_recover` resolution. The rule treated "we never called
    the platform" identically to "we called it and cannot tell", and only the
    second is genuinely uncertain. The cost is operator busywork on a case the
    code can settle itself, and it compounds because `ZernioPublisher` implements
    no `published_post_id` probe, so every such marker is resolved by hand.

    `clear_attempt` is the attempt id, passed ONLY from sites that are provably
    upstream of `adapter.publish`. It is opt-in rather than inferred: a future
    call site added between the upload and the platform call would otherwise
    inherit "clear" by default, and the direction that fails safe is leaving a
    marker that was not needed, never clearing one that was.

    The `WHERE publications.status <> 'published'` clause on the upsert is
    defence in depth: the guard refuses a published pair long before this runs,
    but a published row overwritten as `failed` would be a record contradicting a
    post that exists, and that is the one direction this system must never move.
    """
    write_failed_row = _apply_failed_publication(
        content_item_id, target, key, error, ai_disclosed
    )
    if clear_attempt is not None:
        # Row written and marker deleted in one transaction (D-13), so there is
        # no window in which they disagree.
        clear_intent(conn, KIND, key, clear_attempt, write_failed_row)
    else:
        write_failed_row(conn)
    detail: dict[str, Any] = {
        "content_item_id": content_item_id,
        "channel_id": target.channel_id,
        "platform": target.platform,
        "idempotency_key": key,
        "error": error,
    }
    if payload is not None:
        # The response body, when there was one. This is what makes an
        # unrecognised envelope FIXABLE rather than merely reported.
        detail["response_payload"] = payload
    log_event(conn, "publish.failed", **detail)
    return ChannelResult(target.channel_id, "failed", error=error)


def _preflight(
    conn: psycopg.Connection, content_item_id: int, target: ChannelTarget, adapter: Any
) -> str | None:
    """
    The mandatory account-status check, under a platform-conditional contract.

    Called UNCONDITIONALLY -- `PublisherPort.creator_info` is on the port so that
    no adapter can be written that structurally cannot make the call, and
    SPIKE-002 found TikTok documents it as a mandatory pre-publish step `[V]`.

    Three outcomes, three different responses (see
    `connectors/ports.AccountStatusUnavailable` for why this needs a TYPE):

      * success                     -> proceed
      * AccountStatusUnavailable    -> LOG `publish.preflight_skipped`, proceed.
                                       Zernio documents no account-status
                                       endpoint for Instagram or Facebook
                                       (COVERAGE.md records both as OPT-OUT
                                       recorded absences). Blocking a publish on
                                       an endpoint that does not exist would make
                                       Instagram permanently unpublishable.
      * any other exception         -> fail this channel CLOSED.

    Returns None when the publish may proceed, or an error string when it may not.
    The skip is typed and logged. It is never silent, and it is never a
    publish-blocking failure -- both halves matter, and only one of them is
    obvious.
    """
    try:
        adapter.creator_info()
    except AccountStatusUnavailable as exc:
        log_event(
            conn,
            "publish.preflight_skipped",
            content_item_id=content_item_id,
            channel_id=target.channel_id,
            platform=target.platform,
            reason=str(exc),
        )
        return None
    except Exception as exc:  # noqa: BLE001 -- any other pre-flight error fails closed
        return f"creator_info pre-flight failed: {exc!s}"
    return None


def _probe_published(adapter: Any, content_item_id: int, channel_id: int) -> str | None:
    """
    Ask the platform whether the post exists. Per-kind, per D-14.

    An adapter that cannot answer gets `NeedsOperator` rather than a retry. That
    is not caution -- a retry after an unknown outcome is precisely the
    double-post REQ-001 forbids, and "assume it did not happen" is a guess
    dressed as a default.
    """
    probe = getattr(adapter, "published_post_id", None)
    if not callable(probe):
        raise NeedsOperator(
            f"a pending 'publish' intent exists for content item "
            f"{content_item_id} on channel {channel_id}, but "
            f"{type(adapter).__name__} offers no published_post_id() probe. "
            f"Retrying blind could double-post (REQ-001); the marker is left in "
            f"place for an operator to resolve. Look at the account, then run:\n"
            f"  python -m ops.publish_recover --content-item {content_item_id} "
            f"--channel {channel_id} --resolve published --post-id <id> "
            f"--evidence <what you saw>\n"
            f"  python -m ops.publish_recover --content-item {content_item_id} "
            f"--channel {channel_id} --resolve not-published "
            f"--evidence <what you saw>"
        )
    return probe(content_item_id, channel_id)


def _publish_one_channel(
    conn: psycopg.Connection,
    content_item_id: int,
    target: ChannelTarget,
    adapter: Any,
    public_url: Callable[[], str],
    markers: dict[str, dict[str, Any]],
    crash_at: str | None,
    fresh_attempt: str | None = None,
) -> ChannelResult:
    # -- the guard, unconditionally, before ANY external side effect (D-41) ----
    #
    # TWO functions, one seam. `enforce_publish_invariants` holds REQ-001 and
    # REQ-002; `enforce_attributes_present` holds REQ-021's before-publish half.
    # They are siblings in the same family rather than one widened function
    # because D-41 marks that signature costly to change (Phase 5's hook is
    # written against it) and the attributes check needs nothing it carries.
    #
    # Here, and only here. This is the single call site both `ops/submit.py`
    # paths -- `run_submit` for a hand-written post and `submit_variant` for a
    # generated one -- reach through `publish_item`, so one wiring covers both.
    # A per-path copy of the check would be the two-readings-of-one-payload
    # failure class D-41 exists to prevent: two call sites that agree today and
    # drift on the day somebody edits one.
    #
    # Order is deliberate: REQ-001 first. An item that already published and
    # also lacks attributes must be reported as already-published, because that
    # is the fact a caller must act on -- "do not post again" outranks "this row
    # was never tagged", and the second is not fixable by retrying anyway.
    try:
        key = enforce_publish_invariants(
            conn,
            content_item_id=content_item_id,
            channel_id=target.channel_id,
            platform=target.platform,
            post_info=target.post_info,
        )
        enforce_attributes_present(
            conn,
            content_item_id=content_item_id,
            channel_id=target.channel_id,
            platform=target.platform,
            idempotency_key=key,
        )
    except PublishRefused as exc:
        # Zero external side effects: no upload, no platform call, no marker, and
        # no publications row either -- nothing was attempted, so there is
        # nothing to record beyond the `publish.refused` event the guard already
        # wrote. Refusing is not failing.
        return ChannelResult(
            target.channel_id, "refused", error=str(exc), reason=exc.reason
        )

    ai_disclosed = True  # proven by the guard; recorded rather than assumed

    # -- recovery (D-14): probe, never retry blind ---------------------------
    # BEFORE the pre-flight, deliberately. A recovery makes no post -- it records
    # one the platform already holds -- and `creator_info` is mandatory before a
    # DIRECT POST, not before a bookkeeping write. Running it first would let a
    # transient pre-flight outage block the record of a post that already exists,
    # leaving the database contradicting the world for the duration of somebody
    # else's incident. That is the exact state REQ-001 exists to prevent, so the
    # ordering is not a detail.
    marker = markers.get(key)
    attempt: str | None = None

    # -- this run's OWN marker is not crash residue --------------------------
    # `approve_and_begin` commits an intent marker for every channel inside the
    # approval transaction (D-39/REQ-001), so by the time we get here a marker
    # exists for a publish that has not been attempted even once. Without this
    # check the recovery branch below fires on the FIRST attempt and asks the
    # adapter "did this already publish?" -- and an adapter with no
    # `published_post_id` probe (which the live `ZernioPublisher` deliberately
    # is, plan 02-04) answers by raising `NeedsOperator`. The result was that
    # nothing could EVER publish through the production adapter: every first
    # post came back needs_operator with the marker left in place.
    #
    # It stayed invisible because every test drove a fake that DOES implement
    # the probe, which answered "no post" and let the flow continue. Found and
    # fixed in plan 02-08, when the real adapter was first wired in as the
    # default (deviation Rule 1).
    #
    # The attempt id is what distinguishes the two cases, and it has to be:
    # `pending_intents` cannot tell a marker written 40ms ago by this approval
    # from one left by a process that died last night. The caller knows, because
    # `approve_and_begin` handed it the attempt ids it just committed.
    if (
        marker is not None
        and fresh_attempt is not None
        and marker.get("attempt_id") == fresh_attempt
    ):
        attempt = fresh_attempt
        marker = None
        if crash_at == "after_marker":
            raise CrashInjected("died with the marker set, before the platform call")

    if marker is not None:
        try:
            existing = _probe_published(adapter, content_item_id, target.channel_id)
        except NeedsOperator as exc:
            log_event(
                conn,
                "publish.needs_operator",
                content_item_id=content_item_id,
                channel_id=target.channel_id,
                platform=target.platform,
                idempotency_key=key,
                reason=str(exc),
                # WR-07. The verb, in the event as well as in the message: an
                # operator reading `intent.stale` in the log is not necessarily
                # holding the exception text, and an alert that names no action
                # is one they learn to scroll past.
                resolve_with="python -m ops.publish_recover --list",
            )
            return ChannelResult(
                target.channel_id, "needs_operator", error=str(exc)
            )
        except Exception as exc:  # noqa: BLE001 -- a failed probe is still uncertain
            # The probe is itself a platform call and can fail. Leave the marker:
            # "we could not find out" is not "it did not happen".
            return _fail_channel(
                conn,
                content_item_id,
                target,
                key,
                f"recovery probe failed: {exc!s}",
                ai_disclosed,
            )
        if existing:
            # The post happened and nothing recorded it. Record it WITHOUT a
            # second platform call -- this is the crash-in-the-dangerous-window
            # case, and it is why the marker is committed before the call.
            clear_intent(
                conn,
                KIND,
                key,
                marker["attempt_id"],
                _apply_publication(content_item_id, target, key, existing, ai_disclosed),
            )
            log_event(
                conn,
                "publish.recovered",
                content_item_id=content_item_id,
                channel_id=target.channel_id,
                platform=target.platform,
                idempotency_key=key,
                platform_post_id=existing,
            )
            return ChannelResult(
                target.channel_id, "published", platform_post_id=existing, recovered=True
            )
        # Probed, no post. The marker stays and this attempt reuses it.
        attempt = marker["attempt_id"]
        if crash_at == "after_marker":
            raise CrashInjected("died with the marker set, before the platform call")

    # -- the mandatory pre-flight, on the path that WILL make a post ---------
    error = _preflight(conn, content_item_id, target, adapter)
    if error is not None:
        return _fail_channel(conn, content_item_id, target, key, error, ai_disclosed)

    if attempt is None:
        attempt = begin_intent(
            conn,
            KIND,
            key,
            payload={
                "content_item_id": content_item_id,
                "channel_id": target.channel_id,
                "platform": target.platform,
            },
            crash_after_begin=(
                _die("died after writing intent, before the platform call")
                if crash_at == "after_marker"
                else None
            ),
        )

    # -- the upload step (D-36), inside the publish path ----------------------
    # After the guard, so a refused payload never reaches storage. Idempotent by
    # construction: the object key is the content UUID (D-35), so a retry
    # overwrites the same object rather than creating a second one.
    try:
        url = public_url()
    except Exception as exc:  # noqa: BLE001 -- an upload failure fails this channel
        # WINDOWS #20. The ONLY site that clears the marker, because it is the
        # only failure that is provably upstream of `adapter.publish`: the
        # upload has not returned a URL, so the platform has not been handed
        # anything and cannot have made a post. "It did not happen" is a fact
        # here, not a guess, so the operator should not be asked to confirm it
        # by hand.
        return _fail_channel(
            conn,
            content_item_id,
            target,
            key,
            f"upload failed: {exc!s}",
            ai_disclosed,
            clear_attempt=attempt,
        )

    # -- the side effect, with NO transaction open ---------------------------
    try:
        response = adapter.publish(
            content_item_id=content_item_id,
            channel_id=target.channel_id,
            asset_path=url,
            post_info=target.post_info,
        )
    except Exception as exc:  # noqa: BLE001 -- we do NOT know whether it landed
        return _fail_channel(
            conn,
            content_item_id,
            target,
            key,
            str(exc),
            ai_disclosed,
            payload=_payload_of(exc),
        )

    if crash_at == "after_post":
        raise CrashInjected("died after the platform accepted the post, before persist")

    post_id = _platform_post_id(response)
    if post_id is None:
        # T-01-13: a 200-shaped body with the id missing. No exception was
        # raised at all, and a caller treating "did not throw" as "succeeded"
        # records a publication that does not exist.
        return _fail_channel(
            conn,
            content_item_id,
            target,
            key,
            "platform returned no post id (partial write, T-01-13)",
            ai_disclosed,
            # The body IS the diagnosis. On 2026-08-31 this branch fired on a
            # post that had actually published, and without the payload there
            # was no way to see the id was sitting at `post._id` -- a shape this
            # module did not know. Logged so the next mismatch takes one look.
            payload=_as_log_text(response),
        )

    clear_intent(
        conn,
        KIND,
        key,
        attempt,
        _apply_publication(content_item_id, target, key, post_id, ai_disclosed),
        crash_before_clear=(
            _die("died inside the transaction, before COMMIT")
            if crash_at == "before_commit"
            else None
        ),
    )
    return ChannelResult(target.channel_id, "published", platform_post_id=post_id)


def publish_item(
    conn: psycopg.Connection,
    content_item_id: int,
    channels: Iterable[ChannelTarget],
    adapters: dict[int, Any],
    upload: Callable[[str, str | None], str],
    crash_at: str | None = None,
    attempts: dict[int, str] | None = None,
) -> list[ChannelResult]:
    """
    Publish one item to each channel, independently (D-40).

    `adapters` is keyed by channel_id: one adapter INSTANCE per (channel,
    account), closing over that account's bridge id (RESEARCH Pattern 2). Not one
    global adapter taking an account argument -- that would mean widening
    `PublisherPort`, which every future direct-Meta or direct-TikTok adapter
    would then have to match.

    `upload` is injected (D-36) and called at most ONCE per invocation, lazily,
    after the first channel clears the guard. Lazily because a payload the guard
    refuses must produce zero external side effects, and once because the object
    key is the content UUID -- uploading it per channel would be the same bytes
    to the same key three times.

    `attempts` is `ApprovalOutcome.attempts` -- channel_id -> the attempt id
    `approve_and_begin` committed moments ago, in this run. Pass it whenever the
    approval and the publish happen in the same call: it is the only thing that
    lets this function tell its OWN write-ahead marker from the residue of a
    process that died. Omit it on a RECOVERY run (a fresh process replaying a
    crashed publish), where every marker found genuinely is residue and must be
    probed. See `_publish_one_channel` for what happens when this is missing.

    Returns one `ChannelResult` per channel and raises nothing for a per-channel
    failure. A caller that wants all-or-nothing does not get it here, and the
    reason is not convenience: the successful channel's post exists on a platform
    and cannot be unpublished, so an exception that discarded its result would
    make the record contradict the world.
    """
    if crash_at is not None and crash_at not in CRASH_POINTS:
        raise ValueError(f"unknown crash_at {crash_at!r}; expected one of {CRASH_POINTS}")

    targets = list(channels)
    content_uuid, asset_path, machine_made = _content_ref(conn, content_item_id)

    # One read of the pending markers for the whole fan-out. Per-channel reads
    # would chatter across a networked Postgres AND write a duplicate
    # `intent.pending_on_startup` event per channel; each key is visited once, so
    # a snapshot cannot go stale in a way that matters here.
    markers = {
        row["intent_key"]: row for row in pending_intents(conn, KIND)
    }

    uploaded: dict[str, str] = {}

    def public_url() -> str:
        if "url" not in uploaded:
            if machine_made:
                _require_provenance(asset_path, content_item_id)
            uploaded["url"] = upload(content_uuid, asset_path)
        return uploaded["url"]

    results: list[ChannelResult] = []
    for target in targets:
        adapter = adapters.get(target.channel_id)
        if adapter is None:
            raise KeyError(
                f"no adapter supplied for channel_id={target.channel_id}; "
                f"one instance per (channel, account) is required"
            )
        results.append(
            _publish_one_channel(
                conn,
                content_item_id,
                target,
                adapter,
                public_url,
                markers,
                crash_at,
                fresh_attempt=(attempts or {}).get(target.channel_id),
            )
        )
    return results
