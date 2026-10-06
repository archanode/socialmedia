"""
The five ports, as structural types.

Protocol, not abc.ABC -- and the reason matters
-----------------------------------------------
An ABC requires nominative subtyping: a fake or a live adapter only counts as
implementing the interface if it explicitly inherits from a shared base. That
models a class hierarchy. What this project actually has is two SIBLINGS -- a
fake built from transcribed API shapes, and a live adapter built from the same
shapes over a real transport -- neither of which is a specialization of the
other. D-10 states the swap between them must be "a transport change and nothing
else", and inheritance from a shared base is not nothing else: it is a coupling
that has to be maintained, and it is exactly the kind of coupling that ends up
with `if isinstance(adapter, FakeBase)` branches in shipped code.

`typing.Protocol` types the shape instead. `@runtime_checkable` is applied so a
test can assert conformance with `isinstance` -- with the caveat, stated here
because it is easy to forget, that runtime_checkable checks only that the
METHOD NAMES exist, never their signatures. `tests/test_fakes.py` therefore
checks the signatures separately with `inspect.signature`; an isinstance pass on
its own would be a weaker claim than it looks.

FailMode is part of the port contract, not a testing afterthought
-----------------------------------------------------------------
D-09: a fake that only does the happy path makes every invariant test
decorative. The precedent is SPIKE-002, where making the mock's rotation and
invalidation behaviour constructor arguments is what exposed the first token
store as wrong -- the happy-path-only version of that mock would have agreed
with the broken design. So the failure vocabulary lives here, next to the ports,
and every fake takes it as a CONSTRUCTOR argument. Not a method argument, not a
module-level flag, not monkeypatching: the caller under test must not be able to
tell the difference between a fake configured to fail and a live adapter having
a bad day.

The four modes are chosen to cover four genuinely different caller obligations:

  timeout        -- the call may or may not have landed. Retry is not free.
  4xx            -- the platform rejected it. Retrying unchanged will fail again.
  network_reset  -- ambiguous, same class as timeout but a different exception
                    type, because callers routinely catch one and not the other.
  partial_write  -- THE NASTY ONE. A 200-shaped body with the id missing. No
                    exception is raised at all. A caller that treats "did not
                    throw" as "succeeded" records a publication that does not
                    exist. This is threat T-01-13.
"""

from __future__ import annotations

from typing import Any, Literal, NamedTuple, Protocol, Sequence, get_args, runtime_checkable

FailMode = Literal["none", "timeout", "4xx", "partial_write", "network_reset"]

# Derived from the Literal rather than retyped, so the two can never drift and
# so a test can parametrize over "every mode" without maintaining its own list.
FAIL_MODES: tuple[str, ...] = get_args(FailMode)

__all__ = [
    "FAIL_MODES",
    "AccountStatusUnavailable",
    "AnalyticsEndpointGone",
    "AnalyticsResult",
    "FailMode",
    "GenerationPort",
    "NotificationPort",
    "PlatformError",
    "PostUnreadable",
    "PublisherPort",
    "RateLimit",
    "ReplyPort",
    "ResearchPort",
]


class PlatformError(RuntimeError):
    """
    A platform rejected the request (the `4xx` fail mode).

    Typed, and carrying the platform's own error body, because the two questions
    a caller has to answer -- "is this worth retrying" and "what do I put in the
    dead-letter row" -- are both answered by the payload, not by the string. A
    bare `RuntimeError("something went wrong")` forces callers to parse
    messages, which is how a message reword becomes a production incident.

    `status` is the HTTP status where the adapter knows it and None where it
    does not. A fake that invented a plausible status for an endpoint whose real
    status nobody has observed would be fabricating evidence (D-08).
    """

    def __init__(
        self,
        message: str,
        *,
        payload: dict[str, Any] | None = None,
        status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.payload = payload or {}
        self.status = status


class AccountStatusUnavailable(PlatformError):
    """
    This platform documents NO account-status endpoint. A recorded absence.

    Defined here, once, because three different layers have to agree on it: the
    fake raises it (`connectors/fakes/fake_zernio.py`), the live client raises it
    (plan 02-04), and the publish driver catches exactly this type to decide
    whether a failed pre-flight is a missing endpoint or a real problem
    (`publish/orchestrator.py`). If any of the three defined its own, the
    orchestrator's `except` would silently stop matching the adapter's raise --
    and the failure mode of that mismatch is a publish blocked forever by an
    endpoint that does not exist.

    Why a TYPE rather than a `None` return or a skipped call
    -------------------------------------------------------
    `PublisherPort.creator_info` exists "so that no adapter can be written that
    structurally cannot make the call" -- SPIKE-002 found TikTok documents it as
    a MANDATORY pre-publish step `[V]`. Zernio documents an equivalent endpoint
    for TikTok and none at all for Instagram or Facebook (COVERAGE.md records
    both as OPT-OUT recorded absences, not as choices). So the caller genuinely
    must distinguish three states, and only a typed signal can:

      * the call succeeded                    -> proceed
      * the endpoint does not exist           -> LOG the skip, then proceed
      * the call failed for any other reason  -> fail that channel closed

    Collapsing the middle case into the first (skip silently) loses the audit
    trail; collapsing it into the third blocks Instagram and Facebook publishing
    permanently on an endpoint nobody ever published. The recorded absence and
    the code path have to agree, and this type is where they meet.

    It carries `PlatformError`'s payload/status because it IS a platform
    response class -- and subclassing means a caller who only knows about
    `PlatformError` still catches it, which fails safe: an adapter written
    against the base class refuses the channel rather than publishing blind.
    """


class PostUnreadable(PlatformError):
    """
    We asked the platform about ONE post and it answered "not here".

    Named for what was OBSERVED -- a per-post refusal -- and deliberately NOT
    named `PostDeleted`, because the cause is UNVERIFIED and this project has a
    rule against promoting an inference to a fact. Three causes produce the same
    answer and nothing in the response distinguishes them:

      * the post was deleted from the platform after we published it,
      * `platform_post_id` is wrong (a `[V]` real failure mode -- WINDOWS #21
        recorded a successful publish as failed because two extractors disagreed
        about where the id lives),
      * the provider is having a bad hour and its edge answers for the resource.

    Zernio's response to an analytics read for a post that no longer exists has
    NEVER been observed. `connectors/fakes/fake_zernio.py` says so at the shape
    it returns, and `connectors/zernio_client.py` says so at the rule that
    raises this. `generation/higgsfield_cli.py::CreditBalanceUnavailable` is the
    idiom being followed: a type whose whole content is "we cannot tell", so the
    caller is forced to handle not-knowing instead of being handed a confident
    default.

    Why it is a TYPE and not a status code the caller re-parses
    -----------------------------------------------------------
    `AccountStatusUnavailable` set this precedent in this file and states the
    reason: three layers have to agree, and the failure mode of disagreement is
    an `except` that silently stops matching a `raise`. Here the layers are the
    Zernio fake, `connectors/zernio_client.py`, and `metrics/collector.py`, which
    catches exactly this to end a publication's retry cadence.

    What the caller MUST NOT do with it
    ------------------------------------
    Treat it as proof of deletion. It ends the AUTOMATED retry and escalates to a
    human ONCE; the human decides what it meant. Treating it as proof would
    silently drop a live post's metrics on a provider blip, and REQ-016 makes
    every un-taken reading permanent loss rather than a delayed one.

    It subclasses `PlatformError` so a caller that only knows the base class
    keeps today's behaviour (retry) rather than acquiring a new terminal path it
    was never written for.
    """


class AnalyticsEndpointGone(PlatformError):
    """
    The provider says the ENDPOINT does not exist. Nothing to do with any post.

    `[V] OBSERVED 2026-08-31]` -- Zernio answers a request it does not route with
    a JSON body whose `error` reads `"No such API endpoint: <METHOD> <path>"`.
    That observation is how `ANALYTICS_PATH` was found wrong: it had been tagged
    `[CITED]`, transcribed from a documentation page of that name, and the live
    API had no such route (WINDOWS #18).

    This is the SIBLING of `PostUnreadable` and it is the one that matters at
    fleet scale. Both arrive as HTTP 404 and today both collapse into a generic
    `PlatformError`, so a dead analytics PATH -- a single fact about the
    transport, affecting every publication at once -- is reported to the operator
    as N separate publications missing their metrics. The cause is invisible in
    the shape of the alert, and the alert repeats per publication per day.

    Terminal for retries in the same sense `PostUnreadable` is (asking again
    cannot help) and terminal in a completely different SCOPE: the remedy is a
    code change, not a decision about one post. A caller must therefore stop the
    whole cycle rather than record a per-post failure.
    """


class RateLimit(NamedTuple):
    """
    What a response's headers said about our remaining budget.

    Lives here rather than in `connectors/zernio_client.py` for
    `AccountStatusUnavailable`'s reason: more than one layer has to agree on it.
    The live client produces it, the Zernio fake produces it, and plan 02-05's
    metrics collector consumes it -- and if the fake invented its own shape, the
    collector's tests would prove something about a shape production never emits.
    That is precisely the "a fake that invents its own shape proves nothing"
    failure D-08 names, arriving through the back door of a return type.

    Every field is optional because a provider may omit any header on any given
    response, and a fabricated default is a number the caller cannot distinguish
    from an observation. `remaining=None` means "not observed", never "zero".
    """

    limit: int | None = None
    remaining: int | None = None
    reset: str | None = None
    retry_after: float | None = None


class AnalyticsResult(NamedTuple):
    """
    A per-post metrics read: the payload, whether it is still syncing, the budget.

    `pending` is a first-class outcome rather than an exception because the
    bridge's analytics endpoint answers HTTP 202 for "accepted, still syncing"
    `[CITED: docs.zernio.com/analytics/get-analytics]` -- the post exists and the
    numbers are not ready yet. Collapsing that into an error would make a
    collector treat "come back later" and "this failed" identically, and D-43's
    gap detector would then record a permanent-looking gap for a reading that was
    merely early.

    `payload` holds the provider's field names VERBATIM. Normalizing here would
    discard the observation, and D-44 is explicit that the raw name is what gets
    stored -- if one platform's "views" later turns out to count something
    different from another's, every historical row would already have asserted
    they were the same.
    """

    payload: dict[str, Any]
    pending: bool
    rate_limit: RateLimit


# ---------------------------------------------------------------------------
# Reading the post id out of a publish response -- ONE derivation
# ---------------------------------------------------------------------------
#
# WINDOWS #21 / WR-09. This lived in two places with two vocabularies and they
# disagreed on the first live publish, 2026-08-31: the post went out to
# Instagram, `ZernioPublisher._extract_post_id` found its id at `post._id`,
# `publish.orchestrator._platform_post_id` did not, and the system recorded a
# `failed` publication for a post that exists. The record and the world
# disagreed, which is the one direction REQ-001 exists to prevent.
#
# An agreement test held the two in step afterwards, but a parity test over two
# hand-maintained lists is a weaker guarantee than one list: it can only catch
# divergence on the shapes somebody thought to enumerate. Two real gaps survived
# it -- the lists were not actually symmetric, and they disagreed on whether a
# falsy-but-present id counts (below).
#
# It lives HERE, in the port contract both sides already depend on, rather than
# in the Zernio adapter: `publish/orchestrator.py` must stay adapter-agnostic
# (D-10) and already imports from this module, so this is a shared contract
# rather than the orchestrator reaching into one provider's transport.
#
# The list is the UNION of what the two extractors accepted, not the narrower
# one. Narrowing to the Zernio adapter's paths would have broken TikTok:
# `connectors/fakes/fake_tiktok` returns `data.publish_id` `[V]`, a shape only
# the orchestrator's side ever handled. That also corrects the review's reading
# that the orchestrator's extra candidates were unreachable -- they are
# unreachable on the ZERNIO path, because the client raises
# `PublishResponseUnrecognised` first, and load-bearing on every other.
POST_ID_PATHS: tuple[tuple[str, ...], ...] = (
    # `[VERIFIED zernio.com/openapi.json v1.0.4]` -- PostCreateResponse wraps the
    # record in `post`, whose own id is `_id`. Confirmed live on 2026-08-31.
    # Spec-verified shapes are searched first.
    ("post", "_id"),
    ("post", "id"),
    ("data", "postId"),
    ("data", "id"),
    ("postId",),
    ("id",),
    # `[V]` TikTok keys its publish id `publish_id` under `data`.
    ("data", "publish_id"),
    ("publish_id",),
    # Remaining spellings the two extractors between them accepted. Retained as
    # fallbacks: this tuple is the one place a WRONG guess becomes a publish
    # recorded with `platform_post_id = None`, so breadth is cheap and narrowness
    # is not.
    ("post", "postId"),
    ("post", "post_id"),
    ("post", "publish_id"),
    ("data", "post_id"),
    ("data", "_id"),
    ("post_id",),
    ("_id",),
)


def extract_post_id(payload: Any) -> Any:
    """
    The platform's post id from a publish response, or None if it is not there.

    Returns the value VERBATIM -- callers that need a string convert it, so this
    stays honest about what the platform actually sent.

    Absent means `None` or `""` and nothing else. The two extractors this
    replaces disagreed here: one accepted a value on `is not None and != ""`,
    the other on a plain truthiness test. An id of integer `0` was therefore
    accepted by one and rejected by the other -- reproducing the exact
    "success recorded as failed" outcome this whole derivation exists to close,
    on a value neither side's tests covered. Zernio's ids are ObjectId strings
    and cannot be `0`, but the next provider's need not be (D-29 keeps the
    adapter swappable), so the rule is pinned rather than left to luck.
    """
    if not isinstance(payload, dict):
        return None
    for path in POST_ID_PATHS:
        node: Any = payload
        for key in path:
            if not isinstance(node, dict):
                node = None
                break
            node = node.get(key)
        if node is not None and node != "":
            return node
    return None


@runtime_checkable
class PublisherPort(Protocol):
    """
    Publishing a finished asset to one channel.

    `creator_info` is on the port rather than tucked inside `publish` because
    SPIKE-002 found TikTok documents it as a MANDATORY pre-publish call for
    UX-guideline compliance `[V]`, and the values it returns (which privacy
    levels this creator may use, whether comments/duet/stitch are disabled) are
    inputs to a decision the caller makes -- not implementation detail the
    publisher can swallow. It is on the port from day one so that no adapter can
    be written that structurally cannot make the call.
    """

    def creator_info(self) -> dict:
        """Query the creator's current posting capabilities. Mandatory before a direct post."""
        ...

    def publish(
        self,
        content_item_id: int,
        channel_id: int,
        asset_path: str,
        post_info: dict,
    ) -> dict:
        """
        Returns the platform's response payload, or raises.

        `post_info` is a REQUIRED parameter, for the same reason `creator_info`
        is a port method rather than an implementation detail: REQ-002 makes the
        platform AI-disclosure flag mandatory on EVERY published item, and a
        contract that leaves it out is a contract an adapter can satisfy while
        omitting it entirely.

        It was previously absent, so the disclosure field lived only in a helper
        on one fake -- meaning the live adapter Phase 2 types against this
        Protocol could have been written, type-checked and reviewed without the
        flag ever appearing in it. Callers build this object with the publisher's
        `build_post_info`, which refuses to let `is_aigc` be turned off.

        Non-disclosure is the ONLY documented distribution penalty in this space
        `[V]`. No platform penalizes content for being AI-generated; TikTok
        penalizes hiding it.
        """
        ...


@runtime_checkable
class GenerationPort(Protocol):
    """
    Asynchronous media generation. Submit returns a handle; poll resolves it.

    Split into two calls rather than one blocking `generate()` because a
    generation job outlives a pipeline stage and must survive the orchestrator
    restarting (REQ-014): a handle can be written to `generation_jobs` and
    polled by a later run, a blocked call cannot.
    """

    def submit(self, request: dict) -> dict: ...

    def poll(self, job_id: str) -> dict: ...


@runtime_checkable
class ResearchPort(Protocol):
    """Read-only retrieval of external signal (competitors, trends, ads libraries)."""

    def fetch(self, query: dict) -> dict: ...


@runtime_checkable
class ReplyPort(Protocol):
    """
    Sending ONE reply to a comment on a post THIS system published.

    The only method, and the only method there will ever be
    ---------------------------------------------------------
    REQ-003 permits replies to comments on our own posts and forbids automated
    liking, following and comment-spraying outright -- not as a risk to weigh,
    as an enforced platform violation. So this port has one method, its name
    leads with `reply_` per the convention `tests/test_permission_discipline.py`
    enforces, and a second method that INITIATED contact would be caught by that
    scanner before it could be implemented by any adapter.

    Why it returns None
    ---------------------
    Because nobody has transcribed a provider's reply RESPONSE shape. Zernio's
    per-account price bundles "inbox (comments + DMs)" and that is the whole of
    what is known; the field names, the id format and the error envelope are all
    `[M]` vendor-page inference. D-08 forbids a fake that invents a shape --
    returning a `reply_id` here would hand a future adapter a contract to code
    against that no server has ever emitted, and the mismatch would surface as a
    live integration bug rather than a test failure.

    So the contract is deliberately the narrowest one that is honest: the call
    either completes or raises. A later plan that transcribes a real response
    widens this ONE signature, and every caller changes with it visibly.

    No live adapter exists in Phase 5 and none may be written from this file
    alone (D-10: the swap is a transport change, and a transport nobody has
    observed is not a transport).
    """

    def reply_to_comment_on_own_post(
        self,
        *,
        publication_id: int,
        platform_comment_id: str,
        text: str,
    ) -> None:
        """
        Post `text` as a reply to `platform_comment_id`.

        `publication_id` is required and is NOT redundant with the comment id:
        it is the row that proves the comment is on something this system
        published, and an adapter that took only a comment id would be an
        adapter capable of replying anywhere. The caller
        (`community/replies.py`) verifies the row before calling; carrying it on
        the signature is what keeps that verification checkable at the boundary
        instead of merely upstream.
        """
        ...


@runtime_checkable
class NotificationPort(Protocol):
    """
    The operator's channel: unattended paging, and human-in-the-loop approval.

    `page` returns None because there is nothing useful to say about a page
    except that it was sent -- and a caller that has to page an operator has
    already failed at whatever it was doing, so giving it a return value to
    branch on invites a second failure inside the failure path.

    The three approval-conversation methods below are on the port because the
    publish path CALLS them (WR-03). Leaving them off made
    `isinstance(notifier, NotificationPort)` true for an object that crashes
    `_await_operator_decision` -- and crashes it after the `approvals` row is
    written, so the cost of the omission was a permanently pending approval
    rather than a clean failure. A port that describes less than its consumers
    require is not a narrower contract, it is a wrong one.
    """

    def page(self, title: str, body: str, **meta: Any) -> None: ...

    def request_approval(
        self,
        text: str,
        content_item_id: int,
        *,
        media_path: str | None = None,
        media_paths: Sequence[str] | None = None,
    ) -> dict: ...

    def poll_updates(self, offset: int | None = None) -> list[dict[str, Any]]: ...

    def answer_callback_query(
        self, callback_query_id: str, text: str | None = None
    ) -> dict: ...

    def from_operator(self, update: dict[str, Any]) -> bool: ...
