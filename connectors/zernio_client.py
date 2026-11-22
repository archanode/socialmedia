"""
The live Zernio bridge transport: a hand-written narrow httpx client (D-33).

Why hand-written, when a vendor SDK exists
-------------------------------------------
`zernio-sdk` was published on PyPI the same day this phase's research ran, with
unknown download counts and a marketing site rather than a code host as its
"repository" -- verdict SUS (02-RESEARCH Package Legitimacy Audit). But the
supply-chain signal is the SECOND reason, not the first.

The first is REQ-003. Zernio's per-account price bundles "inbox (comments +
DMs)", so the API key this module carries *can* engage: like, follow, comment on
someone else's post, send a DM. Our client structurally cannot, because those
methods are not written. An SDK would put every one of them in the process one
import away, and REQ-003's tripwire would then pass only because it had been
told to ignore a module -- the "governance model is decorative" failure REQ-008
exists to prevent. Here the tripwire passes because the methods do not exist.

That is why this module is a deliberate exception to the project's usual
"don't hand-roll" rule, and why the exception does not generalise: the reason is
a governance invariant, not a technical judgement about HTTP clients.

Exactly three public request surfaces exist and no fourth may be added:
`creator_info`, `publish`, `get_analytics` (D-33, COVERAGE.md's Zernio table).
`tests/test_permission_discipline.py::test_no_platform_client_exposes_engagement_methods`
asserts the absence against this module's AST, permanently, with a negative
control proving the scanner has teeth.

What is CITED here, and what is ASSUMED
----------------------------------------
  `[CITED]` docs.zernio.com/platforms/tiktok  --
            `GET /accounts/{accountId}/tiktok/creator-info` returning
            `privacyLevels`, `postingLimits`, `commercialContentTypes`.
            This endpoint is why Zernio was chosen and Ayrshare rejected (D-30).
  `[CITED]` docs.zernio.com/analytics/get-analytics --
            `GET /analytics/get-analytics?postId=...`; `postId` accepts Zernio's
            own post id OR the platform's external post id; HTTP 202 means
            "sync pending"; HTTP 424 means "all platforms failed".
  `[CITED]` docs.zernio.com/guides/rate-limits -- `X-RateLimit-*` / `Retry-After`.
  `[ASSUMED]` the API base URL, the publish endpoint path, the auth header shape
            (02-RESEARCH Assumption A4 / Common Pitfalls #9), the publish
            response envelope and the error envelope (Open Question 7).

Every `[ASSUMED]` value below is tagged inline at its definition. **Plan 02-07's
first live authenticated call confirms or corrects them.** None of them can fail
silently: a wrong base URL or auth header is a connection error or a 401 on call
one, and a wrong response envelope raises `PublishResponseUnrecognised` rather
than returning a post id nobody ever received. Guessing quietly is what D-08
forbids; guessing loudly, and saying so, is what an unverifiable value permits.

The `[M]` that is NOT settled by this module
---------------------------------------------
Zernio's blog claims it "handles the TikTok side... no separate approval
required". That is a vendor claiming how TikTok treats its own client, and D-29's
whole premise rests on it. Nothing here promotes it. This module publishes
whatever `post_info` it is handed; `publish/guard.py` is what keeps TikTok pinned
to `SELF_ONLY` until D-32's logged-out visibility probe records an observation.

One instance per (account, platform) -- never a shared singleton
----------------------------------------------------------------
`PublisherPort.creator_info()` takes zero parameters, and D-31 needs one adapter
class serving many accounts. Resolved by construction, not by widening the
Protocol (02-RESEARCH names that as an anti-pattern -- it would ripple into every
fake, every test and Phase 5's tool wrapper). Each instance closes over one
Zernio `accountId` and one platform. The `accountId` is NOT a secret: it lives in
`accounts.credential_ref` as plain text (RESEARCH Pattern 3). Only the one shared
API key goes in the machine-scoped store, and it is fetched at CALL time inside
each request method, never cached on the instance (D-22).

The recovery probe, deliberately absent -- read this before adding one
----------------------------------------------------------------------
`publish/orchestrator.py` looks up an OPTIONAL `published_post_id(content_item_id,
channel_id)` capability with `getattr` to answer "did the crashed publish
actually land?" (D-14; `db/outbox.py` ships no `recover()` on purpose). Plan
02-01 left the question of whether this client can implement it explicitly
unresolved.

**Resolved here: it cannot, so it is not implemented.** The probe has to be keyed
on something we know BEFORE the platform call, because after a crash there is no
response and no post id -- which leaves only our own `(content_item_id,
channel_id)` pair. Zernio's documented surface offers no lookup by a
caller-supplied external reference:

  * `GET /analytics/get-analytics?postId=` accepts Zernio's own post id or the
    PLATFORM's external post id `[CITED]` -- both of which are values a
    successful publish RESPONSE would have carried. After the crash this probe
    exists for, we hold neither. It answers "how did that post do", not "does a
    post exist for this content item".
  * No other read surface is documented; COVERAGE.md's Zernio table records the
    absence explicitly rather than leaving it as an unexamined gap.

So `getattr` misses, `_probe_published` raises `NeedsOperator`, the write-ahead
marker is left in place and nothing is retried. That is the honest outcome. A
probe that guessed -- for instance by treating "an analytics call for an id we
reconstructed returned something" as proof -- would convert a known-uncertain
state into a confidently wrong one, and the wrong direction here is a double
post REQ-001 exists to make structurally impossible.

If Zernio later ships a lookup by external reference: add `published_post_id`
here, delete this section, and update COVERAGE.md's recorded-absence row. Do not
add it against an endpoint that answers a different question.

Secrets in logs
---------------
`notify/telegram.py` needs a redacting filter on httpx's logger because Telegram's
token is a URL PATH SEGMENT and httpx logs every request line at INFO (T-01-22,
observed). Zernio's key rides in a HEADER under Assumption A4, and httpx logs the
request line only -- not headers -- so no filter is installed here. That is a
REASONED ABSENCE, recorded so nobody later reads it as an oversight, and it is
not left to the reasoning alone: `tests/test_fake_zernio.py` drives all three
methods through a mock transport and asserts the key never appears in a request
URL. If A4 turns out to be wrong and the key rides in a query parameter, that
test fails and the filter becomes mandatory.
"""

from __future__ import annotations

import hashlib
import json
import logging
import datetime as dt
from typing import Any

import httpx

from connectors.ports import (
    POST_ID_PATHS,
    AccountStatusUnavailable,
    AnalyticsEndpointGone,
    AnalyticsResult,
    PlatformError,
    PostUnreadable,
    RateLimit,
    extract_post_id,
)
from ops.secrets import get_secret

__all__ = [
    "ANALYTICS_PATH",
    "DAILY_METRICS_PATH",
    "API_BASE",
    "API_KEY_ENTRY",
    "CREATOR_INFO_PATH",
    "NO_ACCOUNT_STATUS_ENDPOINT",
    "PLATFORMS",
    "PUBLISH_PATH",
    "RATE_LIMIT_HEADERS",
    "TIMEOUT_SECONDS",
    "NO_SUCH_ENDPOINT_PREFIX",
    "AllPlatformsFailed",
    "PublishResponseUnrecognised",
    "RateLimited",
    "UrlOwnershipUnverified",
    "ZernioNotConfigured",
    "ZernioPublisher",
]

logger = logging.getLogger(__name__)

_REDACTION = "<redacted>"

#: `[VERIFIED zernio.com/openapi.json v1.0.4, fetched 2026-08-31]` -- `servers[0].url`, corroborated by the spec's own
#: readme ("Base URL: https://zernio.com/api/v1").
#:
#: CORRECTED 2026-08-31 from the [ASSUMED] `https://api.zernio.com`. That guess
#: is worth remembering rather than just deleting: it ANSWERED, and answered with
#: a genuine Zernio JSON error envelope, so a smoke test that only checked "did
#: we reach something Zernio-shaped" would have passed on the wrong host. What
#: caught it was reading the spec, not calling the API. See WINDOWS #18.
API_BASE = "https://zernio.com/api"

#: `[CITED]` docs.zernio.com/platforms/tiktok. The D-30 disqualification-gate
#: endpoint: Ayrshare exposes no equivalent, which is what disqualified it.
CREATOR_INFO_PATH = "/v1/accounts/{account_id}/tiktok/creator-info"

#: `[VERIFIED zernio.com/openapi.json v1.0.4, fetched 2026-08-31]` -- `POST /v1/posts`. The collection shape was guessed
#: correctly; the `/v1` prefix was missing, which alone would have 404'd every
#: publish. Plan 02-07 corrected it, as the original tag said it would.
PUBLISH_PATH = "/v1/posts"

#: `[VERIFIED zernio.com/openapi.json v1.0.4, fetched 2026-08-31]` -- `GET /v1/analytics`, which takes `postId` as a query
#: parameter.
#:
#: CORRECTED 2026-08-31, and this correction matters more than the others because
#: the old value was tagged `[CITED]`, not `[ASSUMED]`. It was transcribed from
#: docs.zernio.com/analytics/get-analytics and the live API answers
#: `{"error": "No such API endpoint: GET /analytics/get-analytics"}`. Documented
#: and true are different claims; only the live call distinguished them. The
#: `postId` PARAMETER name did survive, so the citation was not worthless -- just
#: not sufficient.
ANALYTICS_PATH = "/v1/analytics"

#: The per-account, per-day analytics endpoint `[V OBSERVED live 2026-09-12]`.
#:
#: This is the endpoint that actually WORKS. The per-post `ANALYTICS_PATH`
#: (`/v1/analytics?postId=`) answered HTTP 202 "still syncing" for every post for
#: 12 days while the Zernio DASHBOARD showed real numbers -- the dashboard reads
#: a session-authed `/api/analytics/posts/by-ids` (401 to an API key), and the
#: public per-post sync is broken on Zernio's side. `daily-metrics`, by contrast,
#: returns real reach/impressions/likes/comments per account per day (measured:
#: instagram 2026-09-11 reach 133, facebook 2026-09-10 reach 23). D-72, 2026-09-12.
#:
#: The trade this accepts, recorded rather than hidden: it is per-DAY per-ACCOUNT,
#: so on a day with more than one post on a channel the row is the SUM and cannot
#: be split per post. At the current ~1-post-per-day-per-channel cadence that is
#: effectively per-post; above it, `postCount` says when to distrust the split.
DAILY_METRICS_PATH = "/v1/analytics/daily-metrics"

#: The machine-scoped secret entry (D-22), registered in `ops/store_secret.py`.
API_KEY_ENTRY = "zernio_api_key"

#: Platforms one Zernio adapter carries (D-31), lowercase to match the
#: `channels.platform` convention.
PLATFORMS = ("instagram", "facebook", "tiktok")

#: Platforms for which Zernio documents NO account-status endpoint. COVERAGE.md
#: records both as OPT-OUT *recorded absences* -- facts about the provider, not
#: choices we made. The live client and the fake must agree here or the
#: orchestrator's graceful-skip path would be exercised by tests and never by
#: production, which is the worst of both.
NO_ACCOUNT_STATUS_ENDPOINT = ("instagram", "facebook")

#: `[CITED]` docs.zernio.com/guides/rate-limits. Surfaced so plan 02-05's
#: collector can back off BEFORE a 429 rather than discovering the limit by
#: hitting it (D-45: the requirement's intent, on the path the bridge left us).
#: OBSERVED live 2026-08-31, and the observation needed a second look.
#:
#: On an UNAUTHENTICATED 401 or a 404 the API sends only `x-ratelimit-limit` and
#: `x-ratelimit-window`. On an AUTHENTICATED 200 it sends `x-ratelimit-limit`,
#: `x-ratelimit-remaining` and `x-ratelimit-reset`. The first reading suggested
#: `remaining` was never sent -- which would have meant D-45's proactive backoff
#: in `metrics/collector.py` could never fire -- and that conclusion was WRONG.
#: It was drawn from error responses only. The real API supplies `remaining` on
#: exactly the calls the collector makes, so the proactive half works.
#:
#: Recorded here because the near-miss is instructive: a header survey run
#: against failures describes failures, not the path in production.
#:
#: `X-RateLimit-Window` is listed although nothing reads it yet.
#: `_rate_limit_from` tolerates absence by design ("a header we cannot parse is
#: a header we did not observe"), so a listed-but-unsent header costs nothing
#: while an unlisted-but-sent one is silently ignored. Header lookup is
#: case-insensitive through httpx, so the lowercase wire names match these.
RATE_LIMIT_HEADERS = (
    "X-RateLimit-Limit",
    "X-RateLimit-Remaining",
    "X-RateLimit-Reset",
    "X-RateLimit-Window",
    "Retry-After",
)

TIMEOUT_SECONDS = 30.0

#: The publish POST alone waits longer. Measured 2026-10-30: eleven publishes
#: between 10-09 and 10-29 died on "The read operation timed out" at 30s --
#: Zernio fetches the media from Storage before it answers, and a reel takes
#: longer than a still. Each one became a failed publication and a stale
#: write-ahead intent waiting on a human.
PUBLISH_TIMEOUT_SECONDS = 120.0

#: [ASSUMED] Where a post id might live in a publish response. Zernio's publish
#: envelope was not found in the docs fetched 2026-08-27 (Open Question 7).
#:
#: `postId` is the least-invented key available rather than a free guess: it is
#: the parameter name Zernio's analytics endpoint accepts `[CITED]`, so it is the
#: provider's own word for this value. The WRAPPER around it is not claimed --
#: hence several candidate paths rather than one asserted shape.
#:
#: A response matching none of them raises `PublishResponseUnrecognised`. That is
#: the whole point: T-02-02 is a 200 whose post id we failed to find, and the
#: dangerous outcome is recording `platform_post_id = None` as a success. Loud
#: beats plausible.
#:
#: ALIAS, not a second list (WINDOWS #21 / WR-09). The paths and the
#: absence rule now live once, in `connectors/ports`, because this module and
#: `publish/orchestrator` each used to own a copy and the copies disagreed on the
#: first live publish -- recording `failed` for a post that had gone out. The
#: name is kept because this module's error message names it and because it reads
#: correctly at the call site; it is the same object.
PUBLISH_POST_ID_PATHS: tuple[tuple[str, ...], ...] = POST_ID_PATHS

#: [ASSUMED] Markers of a 200 that is actually a failure. Zernio's error envelope
#: was not found either (Open Question 7), so this is a deliberately WIDE net
#: assembled from the two shapes this codebase has already met in the wild --
#: Telegram's `ok: false` on a 200 (observed) and TikTok's non-empty `error`
#: object (observed). A false positive here is a loud refusal somebody
#: investigates; a false negative is a publish reported as delivered that never
#: happened. Those costs are not symmetric.
_ERROR_ENVELOPE_KEYS = ("error", "errors")

#: `[CITED]` developers.tiktok.com content-posting API reference. The diagnostic
#: signature of 02-RESEARCH Pitfall 5: TikTok requires the source URL's domain be
#: verified in the developer portal, and our Supabase-hosted asset URL is on a
#: domain we cannot register pre-audit (D-34/D-35). Assumption A1 says Zernio
#: probably fetches and re-uploads from its own verified domain, which would make
#: this moot -- but A1 is an inference from a chunk-size coincidence, so the code
#: recognises the failure rather than assuming it cannot occur.
URL_OWNERSHIP_UNVERIFIED = "url_ownership_unverified"


#: `[V] OBSERVED live 2026-08-31]` -- the prefix Zernio puts in the `error` field
#: of a JSON body when it does not ROUTE the request at all:
#: `{"error": "No such API endpoint: GET /analytics/get-analytics",
#:   "details": {"openapi": <link>}}`, HTTP 404.
#:
#: This is not a transcription and not an inference. It is the body this project
#: actually received while `ANALYTICS_PATH` was wrong, and `details.openapi` is
#: the link WINDOWS #16 followed to reach the API index. The `details` VALUE was
#: not recorded verbatim, so nothing below reads it -- only `error` is matched,
#: and only by prefix, because the trailing `<METHOD> <path>` varies per call.
#:
#: Matched case-insensitively on a prefix rather than compared for equality: the
#: cost of a miss is this failure collapsing back into a generic retry (the
#: defect being fixed), and the cost of a false positive is a loud, specific
#: refusal an operator investigates. Those are not symmetric.
NO_SUCH_ENDPOINT_PREFIX = "no such api endpoint"

#: The one key `ZernioPublisher._parse` uses for a body that was NOT JSON -- an
#: HTML 502 page, a CDN error, an edge appliance answering for the origin. Its
#: PRESENCE is the evidence that a 404 did not come from Zernio's own
#: application layer, and that distinction is load-bearing below.
_NON_JSON_BODY_KEY = "_raw"


class ZernioNotConfigured(RuntimeError):
    """The Zernio API key is absent from the machine-scoped secret store."""


#: `RateLimit` and `AnalyticsResult` are imported from `connectors/ports.py`
#: rather than defined here. They are a CONTRACT between three layers -- this
#: client, the Zernio fake, and plan 02-05's collector -- and a shape defined in
#: the live module would either force the fake to import the live client (a
#: coupling D-10's sibling design exists to avoid) or force it to invent its own,
#: which is the "a fake that invents its own shape proves nothing" failure D-08
#: names. `AccountStatusUnavailable` set the precedent in that same file.


class RateLimited(PlatformError):
    """
    HTTP 429. Carries `retry_after` so the caller can honour it rather than guess.

    A subclass of `PlatformError` so a caller that only knows the base class
    still treats it as a platform refusal -- which fails safe, because the
    fallback behaviour (do not retry immediately) is the correct one.
    """

    def __init__(
        self,
        message: str,
        *,
        payload: dict[str, Any] | None = None,
        status: int | None = None,
        retry_after: float | None = None,
        rate_limit: RateLimit | None = None,
    ) -> None:
        super().__init__(message, payload=payload, status=status)
        self.retry_after = retry_after
        self.rate_limit = rate_limit or RateLimit(retry_after=retry_after)


class AllPlatformsFailed(PlatformError):
    """HTTP 424 from the analytics endpoint: every platform sync failed `[CITED]`."""


class UrlOwnershipUnverified(PlatformError):
    """
    A 4xx whose payload carries TikTok's `url_ownership_unverified` code.

    Typed rather than left as a generic rejection because the remedy is specific
    and non-obvious: it means the asset URL's domain is not verified for the
    caller TikTok sees, which under Assumption A1 should not be possible via the
    bridge. Seeing this exception is the empirical answer to Open Question 4, and
    a generic `PlatformError` would leave that answer buried in a payload dump.
    """


class PublishResponseUnrecognised(PlatformError):
    """
    A publish returned 200 but no post id could be located in the body.

    Threat T-02-02. "Did not raise" is not "succeeded": a caller writing
    `publications.platform_post_id` from an absent value records a post that does
    not exist. Because Zernio's envelope is [ASSUMED] (Open Question 7), this is
    also the exception that will fire on the first live call if the assumption is
    wrong -- which is the designed way for a guess to announce itself.
    """


def _scrub(text: str, *secrets: str | None) -> str:
    """Replace every occurrence of each secret with a redaction marker."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, _REDACTION)
    return text


def _dig(payload: Any, path: tuple[str, ...]) -> Any:
    node = payload
    for key in path:
        if not isinstance(node, dict):
            return None
        node = node.get(key)
    return node


#: Keys the builders put in `post_info` that are TOP-LEVEL on the wire, not
#: per-platform settings. Everything else in `post_info` is platform data.
#:
#: `[VERIFIED zernio.com/openapi.json v1.0.4]` -- `content` is the post caption
#: and `mediaItems` is the top-level media array; `platformSpecificData` is the
#: per-platform union (InstagramPlatformData et al) hanging off each entry of
#: `platforms`.
_TOP_LEVEL_FROM_POST_INFO = {"caption": "content", "mediaItems": "mediaItems"}

#: `MediaItem.type` is an enum: image | video | gif | document `[VERIFIED]`.
#: NOT "photo" -- that word belongs to `capability_probes` and TikTok, and the
#: two vocabularies meet here. Mapping rather than renaming either side, because
#: the probe table's "photo" rows are an operator's recorded observations and
#: rewriting their vocabulary to suit a transport would be the tail wagging the
#: dog.
_MEDIA_TYPE_ON_THE_WIRE = {"photo": "image", "image": "image", "video": "video"}


def _publish_body(
    *, account_id: str, platform: str, asset_path: str, post_info: dict
) -> dict:
    """
    The `POST /v1/posts` request body. `[VERIFIED zernio.com/openapi.json v1.0.4]`

    Rewritten 2026-08-31. The previous envelope was `{accountId, platform,
    mediaUrl, settings, draft}` and every one of those keys was wrong; the API
    takes `{content, mediaItems, platforms[{platform, accountId,
    platformSpecificData}], publishNow, isDraft}`.

    The reason this is a function rather than a dict literal is the disclosure
    flag. `isAiGenerated` is a member of `InstagramPlatformData`, so it must land
    inside `platforms[0].platformSpecificData`. Nested under the old `settings`
    key -- which the API does not read -- it was silently dropped, and an
    Instagram post would have gone out UNLABELLED while `publications
    .ai_disclosed` recorded True. REQ-002 violated in a way the forensic log
    calls compliant. Splitting the payload is therefore an invariant-bearing
    step, and it gets a named function and a test rather than being inlined.

    `post_info` still arrives from `connectors/payload_builders.py` unchanged --
    that module remains REQ-029's sole enforcement point and REQ-002's
    construction site. This function only RELOCATES its keys onto the wire
    format; it adds nothing, removes nothing, and refuses to guess.
    """
    settings = dict(post_info)

    content = settings.pop("caption", None)
    # POPPED, like `caption` and `mediaItems`, so it can never reach
    # `platformSpecificData`. It describes the media, it is not platform data,
    # and the pass-through below would otherwise put an invented key on the wire.
    media_type = str(settings.pop("mediaType", "") or "").strip().lower()
    media_items = settings.pop("mediaItems", None)
    if media_items is None:
        # The single-asset path: the orchestrator uploaded one file and passes
        # its public URL separately. Facebook supplies its own list (built by
        # `build_facebook_post_info`, which needs the media at BUILD time for
        # REQ-029); Instagram does not.
        #
        # THE TYPE WAS HARDCODED "image" HERE AND IT COST A REEL. On 2026-09-11
        # an approved video reel was refused by the bridge with "Instagram Image
        # 1: Failed to validate Instagram image: unrecognized file format" --
        # Zernio had been told the mp4 was a photo, so it validated it as one.
        # The operator had already approved the post; the failure landed on the
        # far side of a human decision, which is the worst place for it.
        #
        # It cannot be sniffed from the path: `asset_path` is the PUBLIC URL,
        # and D-35 makes that key the bare content uuid with no extension. So
        # the kind travels from `content_items.kind` through `post_info_for`,
        # and an absent or unrecognised value falls back to "image" -- the
        # pre-2026-09-11 behaviour, so a caller that has not been updated
        # publishes exactly what it published before rather than nothing.
        media_items = [{"type": media_type or "image", "url": asset_path}]

    normalised = []
    for item in media_items:
        entry = dict(item)
        raw = str(entry.get("type", "")).strip().lower()
        entry["type"] = _MEDIA_TYPE_ON_THE_WIRE.get(raw, raw)
        entry.setdefault("url", asset_path)
        normalised.append(entry)

    target: dict[str, Any] = {"platform": platform, "accountId": account_id}
    if settings:
        # Whatever the builder produced that is not top-level IS platform data --
        # isAiGenerated, provenance_info, privacy_level, contentType. Passed
        # through rather than allowlisted: an allowlist here would silently drop
        # a field a builder deliberately set, which is the exact failure being
        # fixed.
        target["platformSpecificData"] = settings

    body: dict[str, Any] = {
        "mediaItems": normalised,
        "platforms": [target],
        # `publishNow` + `isDraft: False`. Provider-side scheduling stays an
        # explicit OPT-OUT (COVERAGE.md): APScheduler and the pipeline state
        # machine own timing, and a provider-side schedule would be a second
        # source of truth for publish state.
        "publishNow": True,
        "isDraft": False,
    }
    if content is not None:
        body["content"] = content
    return body


def _rate_limit_from(headers: Any) -> RateLimit:
    """Read `X-RateLimit-*` / `Retry-After` `[CITED]`, tolerating absence."""

    def _int(name: str) -> int | None:
        raw = headers.get(name) if headers is not None else None
        try:
            return int(raw) if raw is not None else None
        except (TypeError, ValueError):
            # A header we cannot parse is a header we did not observe. Returning
            # None says so; returning 0 would claim we are out of budget.
            return None

    def _float(name: str) -> float | None:
        raw = headers.get(name) if headers is not None else None
        try:
            return float(raw) if raw is not None else None
        except (TypeError, ValueError):
            return None

    return RateLimit(
        limit=_int("X-RateLimit-Limit"),
        remaining=_int("X-RateLimit-Remaining"),
        reset=(headers.get("X-RateLimit-Reset") if headers is not None else None),
        retry_after=_float("Retry-After"),
    )


def _error_envelope(payload: Any) -> str | None:
    """
    A 200 that is actually a failure. Returns a description, or None.

    The precedent is not theoretical: `notify/telegram.py` found Telegram returns
    `ok: false` inside a 200, and `connectors/tiktok_oauth.py` found TikTok nests
    a non-empty `error` object in one. Both were real bugs waiting for a caller
    that trusted the status code.
    """
    if not isinstance(payload, dict):
        return None
    for key in _ERROR_ENVELOPE_KEYS:
        value = payload.get(key)
        if value:
            return f"{key}={value!r}"
    for key in ("ok", "success"):
        if payload.get(key) is False:
            return f"{key}=False"
    return None


class ZernioPublisher:
    """
    `PublisherPort` over the Zernio bridge, for ONE (account, platform) pair.

    Satisfies the Protocol structurally, not by inheritance (D-10: the fake and
    the live adapter are siblings, neither a specialization of the other). The
    parameter names on `creator_info` and `publish` are copied verbatim from
    `connectors/ports.py` -- `tests/test_fake_zernio.py` compares them with
    `inspect.signature`, because a Protocol's `isinstance` check verifies method
    NAMES and nothing else.

    `transport` exists solely so tests can hand in an `httpx.MockTransport`.
    There is deliberately no way to inject the API key: it is fetched from the
    machine-scoped store at call time (D-22), so no caller can supply one from an
    environment variable, and no instance holds one in memory between calls.
    """

    def __init__(
        self,
        account_id: str,
        platform: str,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if platform not in PLATFORMS:
            # Loud, mirroring the fake. A typo'd platform would otherwise produce
            # a client that silently never takes the recorded-absence branch.
            raise ValueError(
                f"unknown platform {platform!r}; expected one of {PLATFORMS}"
            )
        if not account_id or not str(account_id).strip():
            raise ValueError(
                "account_id is required: one ZernioPublisher speaks for exactly "
                "one Zernio account (RESEARCH Pattern 2). A shared instance with "
                "a call-time account id would need PublisherPort widened."
            )
        self.account_id = str(account_id).strip()
        self.platform = platform
        self._transport = transport

    # -- secret, fetched at call time and never stored -----------------------

    def _api_key(self) -> str:
        value = get_secret(API_KEY_ENTRY)
        if not value:
            raise ZernioNotConfigured(
                f"No {API_KEY_ENTRY!r} in the machine-scoped secret store. "
                f"Store it with:  .venv\\Scripts\\python.exe -m ops.store_secret "
                f"{API_KEY_ENTRY}"
            )
        return value.strip()

    def _headers(self, api_key: str) -> dict[str, str]:
        """
        [ASSUMED -- 02-RESEARCH Assumption A4 / Common Pitfalls #9]

        Neither `docs.zernio.com/guides/authentication` nor the community n8n
        node's source resolved to a confirmed header shape this session; only
        "an API key from the Zernio dashboard" was confirmed generically. The
        alternative candidate is a custom `X-API-Key` header.

        A wrong choice here fails as a 401 on the very first live call and cannot
        fail silently, which is why shipping it tagged is acceptable where
        shipping it untagged would not be. Plan 02-07 confirms or corrects it.

        The key goes in a HEADER and never in the URL -- see the module
        docstring's note on why no httpx redacting filter is installed, and the
        test that keeps that reasoning honest.
        """
        return {
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
        }

    # -- Instagram audio catalogue (read-only) --------------------------------

    def instagram_audio(self, *, audio_type: str = "music", query: str | None = None) -> list[dict[str, Any]]:
        """
        Tracks from Instagram's audio catalogue; TRENDING when `query` is None.

        [CITED] docs.zernio.com/platforms/instagram: `GET /v1/accounts/{id}/
        instagram/audio?audioType=music[&q=]`, returning `{"audio": [{audioId,
        title, audioType, durationInMs, displayArtist, ...}]}`. Requires the
        account to be connected with Facebook Login; otherwise a 400 (measured
        2026-10-08: GRS and Word Match qualify, ClickBid does not). Read-only.
        """
        params: dict[str, Any] = {"audioType": audio_type}
        if query:
            params["q"] = query
        payload, _status, _rl = self._request(
            "GET", f"/v1/accounts/{self.account_id}/instagram/audio", params=params
        )
        return [a for a in (payload.get("audio") or []) if isinstance(a, dict) and a.get("audioId")]

    # -- the one transport method every request surface goes through ---------

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float = TIMEOUT_SECONDS,
    ) -> tuple[dict[str, Any], int, RateLimit]:
        """
        Returns (payload, status, rate_limit) or raises a typed PlatformError.

        `raise_for_status()` is deliberately NOT used: 202 and 424 are meaningful
        outcomes on the analytics endpoint `[CITED]` and 429 carries a
        `Retry-After` worth keeping, so the status is classified here instead of
        being collapsed into one exception class by httpx.
        """
        # Fetched OUTSIDE the try, telegram-style: a missing secret is a
        # configuration error and must surface as ZernioNotConfigured rather than
        # being rewritten into a transport failure by the handler below.
        api_key = self._api_key()
        url = f"{API_BASE}{path}"

        try:
            with httpx.Client(transport=self._transport) as client:
                response = client.request(
                    method,
                    url,
                    json=json_body,
                    params=params,
                    headers={**self._headers(api_key), **(headers or {})},
                    timeout=timeout,
                )
        except Exception as exc:  # noqa: BLE001 -- deliberately broad
            # Broad on purpose, for `notify/telegram.py:271-282`'s reason: the
            # point is not to classify the failure but to guarantee no exception
            # carrying request detail escapes this module. `from None` rather
            # than `from exc` because the chained httpx exception holds the
            # request -- chaining would restore exactly what this line removes.
            raise PlatformError(
                f"Zernio {method} {path} failed: {_scrub(str(exc), api_key)}"
            ) from None

        rate_limit = _rate_limit_from(response.headers)
        payload = self._parse(response, method, path, api_key)
        self._raise_for_status(response, payload, method, path, api_key, rate_limit)

        # Length and endpoint only. Never the body (it can quote a payload),
        # never the key.
        logger.info(
            "zernio %s %s -> %s (%d bytes)",
            method,
            path,
            response.status_code,
            len(response.content or b""),
        )
        return payload, response.status_code, rate_limit

    @staticmethod
    def _parse(
        response: httpx.Response, method: str, path: str, api_key: str
    ) -> dict[str, Any]:
        try:
            parsed = response.json()
        except Exception:  # noqa: BLE001 -- any body that is not JSON
            parsed = None
        if isinstance(parsed, dict):
            return parsed
        if response.is_success:
            raise PlatformError(
                f"Zernio {method} {path} returned a non-object body "
                f"(status {response.status_code})",
                status=response.status_code,
            )
        # A non-JSON error body (an HTML 502 page, say) still has to reach the
        # caller as a payload rather than being dropped -- scrubbed, and
        # truncated so a whole error page does not land in a log line.
        return {"_raw": _scrub(response.text, api_key)[:500]}

    def _raise_for_status(
        self,
        response: httpx.Response,
        payload: dict[str, Any],
        method: str,
        path: str,
        api_key: str,
        rate_limit: RateLimit,
    ) -> None:
        status = response.status_code

        if status == 429:
            raise RateLimited(
                f"Zernio {method} {path} rate limited",
                payload=payload,
                status=status,
                retry_after=rate_limit.retry_after,
                rate_limit=rate_limit,
            )

        if status == 424:
            # `[CITED]` analytics: "all platforms failed". Typed distinctly from
            # a plain 4xx so the collector can tell "this post's syncs all
            # failed" from "we asked wrongly".
            raise AllPlatformsFailed(
                f"Zernio {method} {path}: all platforms failed (424)",
                payload=payload,
                status=status,
            )

        if status >= 400:
            if URL_OWNERSHIP_UNVERIFIED in str(payload):
                raise UrlOwnershipUnverified(
                    f"Zernio {method} {path} rejected with "
                    f"{URL_OWNERSHIP_UNVERIFIED!r}: the asset URL's domain is not "
                    f"verified for the client TikTok sees (02-RESEARCH Pitfall 5 / "
                    f"Open Question 4). Assumption A1 predicted this could not "
                    f"happen via the bridge; it just did.",
                    payload=payload,
                    status=status,
                )
            if status == 404:
                # AFTER the url-ownership check, deliberately: that code is a
                # SPECIFIC diagnosis and this dispatch is a classification of
                # what is left. Putting it first would let a 404 carrying
                # `url_ownership_unverified` be typed as an unreadable post,
                # burying the one answer 02-RESEARCH Open Question 4 is waiting
                # for. `_raise_for_404` returns without raising for the one case
                # it refuses to classify, which falls through to the generic
                # error below and is retried exactly as it is today.
                self._raise_for_404(payload, method, path, status)
            # RECORDED, NOT FIXED -- the third instance of this same collapse.
            #
            # 401 and 403 still land in the generic error below, so a REVOKED
            # API key is indistinguishable from a momentarily rejected one. The
            # consequence is `AnalyticsEndpointGone`'s exactly: every
            # publication in the fleet gets the identical answer, the collector
            # records it per publication, retries daily to day 90 and pages on
            # the way, and the alert's shape says "N posts lost their metrics"
            # when the truth is "one credential is dead".
            #
            # Not fixed here because the evidence is not there yet and this
            # module does not guess. What IS observed (plan 02-07, 2026-08-31)
            # is that `X-API-Key` and no-auth both answer 401 -- controls proving
            # the 200 meant authentication, not a survey of what a revoked key
            # returns. Nobody has revoked a key and looked. Without that, a
            # `CredentialRejected` type could only key on the status, which is
            # exactly the reasoning `_raise_for_404` refuses.
            #
            # `ZernioNotConfigured` already covers the adjacent case (the secret
            # is absent or unreadable) and the collector already treats it as
            # per-account rather than fatal (WR-02), so the gap is specifically
            # "the store had a key and the provider rejected it".
            #
            # To close it: revoke a key in the Zernio dashboard, call
            # `get_analytics`, transcribe the body, and give it the
            # `AnalyticsEndpointGone` treatment -- cycle-fatal, one finding
            # subject'd on the credential, no publication marked.
            raise PlatformError(
                f"Zernio {method} {path} returned {status}",
                payload=payload,
                status=status,
            )

        described = _error_envelope(payload)
        if described is not None:
            # A 200 carrying an error envelope is still a failure. Precedent:
            # Telegram's `ok: false`, observed in Phase 1.
            raise PlatformError(
                f"Zernio {method} {path} returned {status} with an error "
                f"envelope: {_scrub(described, api_key)}",
                payload=payload,
                status=status,
            )

    @staticmethod
    def _raise_for_404(
        payload: dict[str, Any], method: str, path: str, status: int
    ) -> None:
        """
        Split HTTP 404 into the three genuinely different things it can mean.

        THE DEFECT THIS EXISTS TO CLOSE (live, 2026-08-31 to 2026-09-06)
        ----------------------------------------------------------------
        Every `status >= 400` that was not 429/424/url-ownership raised a bare
        `PlatformError`. `metrics/collector.py` catches `PlatformError`, records
        `metrics.fetch_failed`, and leaves the publication in the retry set --
        so D-42's cadence retried it daily to window close and then weekly to
        `RETENTION_DAYS = 90`. The operator published two posts, deleted them
        from the accounts, and the collector asked about them every day and paged
        every day. `metrics.paged` five times; `metrics.terminal_loss` twice.

        WHAT IS ACTUALLY KNOWN, AND WHAT IS NOT
        ----------------------------------------
        `[V]` A 404 from Zernio's ROUTER carries `error: "No such API endpoint:
              <METHOD> <path>"` in a JSON body. Observed 2026-08-31, and it is
              how `ANALYTICS_PATH` was found wrong (WINDOWS #18). That is a fact
              about the TRANSPORT and says nothing about any post.

        UNVERIFIED
              What Zernio returns for an analytics read whose `postId` names a
              post that no longer exists. Nobody has observed it -- not in the
              docs fetched 2026-08-27, not in `zernio.com/openapi.json` v1.0.4,
              not in plan 02-07's live session. So NOTHING below claims to
              recognise a deletion. `PostUnreadable` is raised for what WAS seen
              (a per-post 404 from Zernio's application layer) and its docstring
              says the cause is unknown. Naming it `PostDeleted` would be an
              `[M]` laundered into a fact, on the one inference this module is
              least entitled to make.

        THE NARROWEST DEFENSIBLE RULE
        ------------------------------
        1. JSON body whose `error` begins "No such API endpoint" -> the router
           answered. `AnalyticsEndpointGone`. Cycle-fatal, never post-fatal.
        2. NON-JSON body (`_raw` present -- an HTML error page, a CDN, an edge
           appliance) -> this did not come from Zernio's application layer at
           all. Generic `PlatformError`, RETRIED, unchanged from today. This is
           the "a provider outage returning 404 at the edge" case, and it is
           deliberately excluded from the terminal path: guessing terminal here
           would silently lose a live post's metrics, which REQ-016 makes
           permanent rather than delayed.
        3. Any other JSON 404 -> Zernio's application layer refused this one
           `postId`. `PostUnreadable`. Terminal for the automated retry, and
           escalated to a human ONCE, who decides what it meant.

        Rules 1 and 2 are grounded in observations. Rule 3 is the residue, and
        it is typed as "we cannot tell" rather than as a cause.
        """
        error = payload.get("error")
        if isinstance(error, str) and error.strip().lower().startswith(
            NO_SUCH_ENDPOINT_PREFIX
        ):
            raise AnalyticsEndpointGone(
                f"Zernio {method} {path} is not routed: {error!r}. This is a "
                f"fact about the TRANSPORT, not about any post -- the path is "
                f"wrong or the API moved. Retrying cannot help and every other "
                f"call on this path will answer the same. Precedent: "
                f"ANALYTICS_PATH was tagged [CITED] and 404'd exactly like this "
                f"on 2026-08-31 (WINDOWS #18).",
                payload=payload,
                status=status,
            )

        if _NON_JSON_BODY_KEY in payload:
            # Not Zernio's application layer. Falls through to the generic
            # PlatformError below, which the collector retries -- deliberately.
            return

        raise PostUnreadable(
            f"Zernio {method} {path} returned 404 for this post. The CAUSE IS "
            f"UNVERIFIED: Zernio's response to a read for a post that no longer "
            f"exists has never been observed, so this is equally consistent with "
            f"the post having been deleted, with a wrong platform_post_id, and "
            f"with a provider-side fault. Retrying cannot distinguish them; a "
            f"human can.",
            payload=payload,
            status=status,
        )

    # -- request surface 1 of 3: the pre-flight ------------------------------

    def creator_info(self) -> dict:
        """
        `GET /accounts/{accountId}/tiktok/creator-info` `[CITED]` -- TikTok only.

        Mandatory before a direct post `[V]` (SPIKE-002), and the D-30
        disqualification gate: a bridge without it cannot satisfy
        `PublisherPort.creator_info`, which is precisely why Ayrshare was
        rejected.

        For Instagram and Facebook this raises `AccountStatusUnavailable` WITHOUT
        making a request, because Zernio documents no account-status endpoint for
        either -- a recorded absence in COVERAGE.md, not a choice. The type is
        imported from `connectors/ports.py`, where plan 02-01 defined it once for
        exactly this reason: the fake raises it, this client raises it, and
        `publish/orchestrator.py` catches this precise type to distinguish a
        missing endpoint (log the skip, publish anyway) from a real pre-flight
        failure (fail that channel closed). Three layers, one definition; a local
        redefinition here would make the orchestrator's `except` silently stop
        matching, and the failure mode of that mismatch is Instagram blocked
        forever on an endpoint that does not exist.
        """
        if self.platform in NO_ACCOUNT_STATUS_ENDPOINT:
            raise AccountStatusUnavailable(
                f"Zernio documents no account-status endpoint for "
                f"{self.platform!r} (recorded absence, COVERAGE.md). This is not "
                f"a failure -- the caller logs the skip and proceeds.",
                payload={},
            )

        payload, _status, _rate = self._request(
            "GET", CREATOR_INFO_PATH.format(account_id=self.account_id)
        )
        return payload

    # -- request surface 2 of 3: the publish ---------------------------------

    def publish(
        self,
        content_item_id: int,
        channel_id: int,
        asset_path: str,
        post_info: dict,
    ) -> dict:
        """
        Publish one item to this instance's account and platform.

        Parameter names are the Protocol's, verbatim -- D-10 says swapping the
        fake for this must be a transport change and nothing else, and a renamed
        parameter is not nothing else.

        `asset_path` carries a PUBLIC URL rather than a filesystem path: Zernio's
        Instagram docs require media URLs be "publicly accessible (no
        authentication required)" `[CITED]` and expose no direct upload endpoint,
        which is the whole reason D-34 puts assets in Supabase Storage.

        This method does NOT re-check the disclosure flag. `publish/guard.py`
        holds REQ-002's enforcement for our own path and the Zernio FAKE keeps an
        independent boundary copy; adding a third enforcement point here would
        put the invariant in a module a caller can bypass by constructing the
        client directly, while making the guard look optional. What this method
        DOES refuse is a response it cannot read a post id out of -- because that
        is the failure only the transport can see.
        """
        body = _publish_body(
            account_id=self.account_id,
            platform=self.platform,
            asset_path=asset_path,
            post_info=post_info,
        )
        # `[CITED]` docs.zernio.com/posts/create-post: an `Idempotency-Key`
        # makes a retry after a timeout replay the original post (24h window)
        # instead of creating a second one. Derived from REQ-001's identity
        # (item, channel) plus the body, so a re-POST of the SAME payload
        # replays while the fallback that drops `firstComment` -- a different
        # body, which Zernio would answer 422 under a reused key -- gets its own.
        digest = hashlib.sha256(
            json.dumps(body, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()[:24]
        payload, _status, _rate = self._request(
            "POST",
            PUBLISH_PATH,
            json_body=body,
            headers={
                "Idempotency-Key": f"media-{content_item_id}-{channel_id}-{digest}"
            },
            timeout=PUBLISH_TIMEOUT_SECONDS,
        )

        post_id = self._extract_post_id(payload)
        if post_id is None:
            # T-02-02. Absence of an exception is not success: writing
            # `platform_post_id = None` here would record a post that may or may
            # not exist, which is exactly the ambiguity the outbox marker is
            # there to preserve rather than resolve by optimism.
            raise PublishResponseUnrecognised(
                f"Zernio publish returned a success status but no post id was "
                f"found at any of {PUBLISH_POST_ID_PATHS}. The envelope is "
                f"[ASSUMED] (02-RESEARCH Open Question 7) -- if this is the first "
                f"live call, transcribe the real shape and correct "
                f"PUBLISH_POST_ID_PATHS rather than widening the search.",
                payload=payload,
            )
        return payload

    @staticmethod
    def _extract_post_id(payload: dict[str, Any]) -> Any:
        # Delegates to the ONE derivation in `connectors/ports` (WINDOWS #21).
        # Kept as a method because callers and tests name it, and because the
        # adapter is the layer that decides what an unreadable response MEANS --
        # here, a loud `PublishResponseUnrecognised` rather than a silent None.
        return extract_post_id(payload)

    # -- the post's public link (read-only) ----------------------------------

    def platform_post_url(self, post_id: str) -> str | None:
        """
        The platform's own URL for a published post, or None if Zernio has none.

        `[VERIFIED live 2026-10-29]` `GET /v1/posts/{zernio_id}` returns
        `post.platforms[].platformPostUrl` once that platform entry is
        `published`. Measured on one Facebook video
        (`https://www.facebook.com/watch/?v=<id>`) and one image post
        (`https://www.facebook.com/<pageid>_<postid>`). The two shapes differ,
        which is why the share queue stores what this returns and never builds
        a URL itself. Read-only; the share queue's only reason to call it.
        """
        payload, _status, _rl = self._request("GET", f"/v1/posts/{post_id}")
        post = payload.get("post") if isinstance(payload.get("post"), dict) else payload
        for entry in post.get("platforms") or ():
            if not isinstance(entry, dict) or entry.get("platform") != self.platform:
                continue
            url = entry.get("platformPostUrl")
            if isinstance(url, str) and url.startswith("https://"):
                return url
        return None

    # -- request surface 3 of 3: the metrics read ----------------------------

    def get_analytics(self, post_id: str) -> AnalyticsResult:
        """
        `GET /v1/analytics?postId=...` `[VERIFIED zernio.com/openapi.json v1.0.4]`.

        The path was corrected 2026-08-31. It had been `/analytics/get-analytics`
        tagged `[CITED]`, transcribed from the docs page of that name, and the
        live API returns "No such API endpoint" for it. The `postId` PARAMETER
        survived the correction, so the citation was partly right -- which is the
        useful lesson: transcription from documentation is not verification, and
        a `[CITED]` tag says where a claim came from, never that it is true.

        `postId` accepts Zernio's own post id or the platform's external post id,
        auto-resolved `[CITED]`. Results are cached ~60 minutes server-side, so a
        daily cadence (D-42) never fights the cache.

        Returns the payload, whether the sync is still pending (HTTP 202), and
        the rate-limit budget the response headers reported. The budget is
        returned on the SUCCESS path deliberately: D-45's whole point is backing
        off before a 429, and headers read only when a call fails arrive one call
        too late.

        Field names are NOT normalized here. D-44 stores the provider's raw field
        name platform-prefixed, because normalizing on write would discard the
        observation -- and if TikTok's "views" later turns out to count something
        different from Instagram's, every historical row would already assert
        they were the same. That is the `[M]`-laundered-into-fact failure this
        project names as its most likely way to fail.
        """
        payload, status, rate_limit = self._request(
            "GET", ANALYTICS_PATH, params={"postId": post_id}
        )
        return AnalyticsResult(
            payload=payload,
            # 202 is "accepted, still syncing" `[CITED]` -- a real state, not an
            # error and not an empty success.
            pending=(status == 202),
            rate_limit=rate_limit,
        )

    def _per_post_metrics(self, post_id: str) -> AnalyticsResult | None:
        """
        This post's own numbers, or None when the per-post read cannot give them.

        Prefers the `platformAnalytics[]` entry for THIS client's platform (a
        multi-platform Zernio post would otherwise hand back a cross-platform
        aggregate), then the top-level `analytics`. A block is used only when
        `syncStatus` is `synced` and at least one value is numeric: an all-null
        block is "not yet", never zeros.
        """
        try:
            result = self.get_analytics(post_id)
        except RateLimited:
            raise
        except PlatformError:
            # PostUnreadable / AnalyticsEndpointGone included: the per-day read
            # behaves exactly as it did before this method existed.
            return None
        if result.pending or not isinstance(result.payload, dict):
            return None
        payload = result.payload
        block: Any = None
        for entry in payload.get("platformAnalytics") or ():
            if isinstance(entry, dict) and entry.get("platform") == self.platform:
                if entry.get("syncStatus", "synced") != "synced":
                    return None
                block = entry.get("analytics")
                break
        if block is None:
            if payload.get("syncStatus", "synced") != "synced":
                return None
            block = payload.get("analytics")
        if not isinstance(block, dict) or not any(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in block.values()
        ):
            return None
        return AnalyticsResult(payload=block, pending=False, rate_limit=result.rate_limit)

    def get_analytics_for_day(
        self, day: dt.date, platform_post_id: str | None = None
    ) -> AnalyticsResult:
        """
        A post's metrics via the per-day account endpoint that actually works.

        `platform_post_id` is accepted for interface parity with the fake (which
        records it) and is IGNORED here: the per-day endpoint is keyed on the
        account and the date, not the post. The live source is the account, so
        the post id has no place in the request.

        `GET /v1/analytics/daily-metrics?accountId=&fromDate=&toDate=`
        `[V OBSERVED live 2026-09-12]` -- see `DAILY_METRICS_PATH`. Returns the
        row for `day`'s `platformMetrics[self.platform]` as the payload, in the
        SAME `AnalyticsResult` shape `get_analytics` returns, so the collector's
        write path (`_observations`, the pending branch) is unchanged.

        `pending=True` when there is no row for `day` yet (the platform has not
        reported that day to Zernio) -- the honest analogue of the per-post 202,
        and the collector treats it identically: come back next cycle. A row that
        exists but whose platform block is empty is also pending, not zeros:
        writing zeros would invent observations.

        `day` is the publication's OWN publish date. Re-querying on later cycles
        returns the same row with its numbers grown, which is exactly the
        maturation-window series the collector records.

        **2026-11-22: per-post FIRST, this per-day read only as the fallback.**
        `platform_post_id` is no longer ignored. The per-post endpoint that
        answered 202 forever in 2026-09 now answers 200 `syncStatus: synced` with
        real per-post numbers `[V OBSERVED live 2026-11-22]`, for FB and IG alike.
        D-72's recorded trade ("on a day with more than one post the row is the
        SUM") had stopped being a trade: at 2+ posts/channel/day every post of a
        day was credited the whole day's total -- GRS IG 2026-11-14 recorded reach
        57 for three posts whose own reach was 15, 26 and 19 -- so the learning
        loop could not tell same-day posts apart. Anything the per-post read
        cannot answer (202, no numbers, 404, a 4xx/5xx) falls through to the
        per-day read, so this can only add resolution, never lose a reading.
        `RateLimited` is NOT swallowed: D-45 stops the cycle on it.
        """
        if platform_post_id:
            per_post = self._per_post_metrics(platform_post_id)
            if per_post is not None:
                return per_post
        iso = day.isoformat()
        payload, _status, rate_limit = self._request(
            "GET",
            DAILY_METRICS_PATH,
            params={"accountId": self.account_id, "fromDate": iso, "toDate": iso},
        )
        rows = payload.get("dailyData") if isinstance(payload, dict) else None
        block: dict[str, Any] | None = None
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict) and str(row.get("date")) == iso:
                    platform_metrics = row.get("platformMetrics")
                    if isinstance(platform_metrics, dict):
                        candidate = platform_metrics.get(self.platform)
                        if isinstance(candidate, dict):
                            block = candidate
                    break
        # A day row summed over several posts is NOT this post's reading, and
        # writing it would re-open the contamination the per-post read closed
        # (2026-11-22 rescore). Pending instead: the per-post read is retried next
        # cycle. A single-post day (postCount 1) IS that post's numbers.
        if block and platform_post_id:
            try:
                shared = float(block.get("postCount") or 0) > 1
            except (TypeError, ValueError):
                shared = False
            if shared:
                return AnalyticsResult(payload={}, pending=True, rate_limit=rate_limit)
        # An empty/absent block is pending, never an all-zero reading.
        return AnalyticsResult(
            payload=block or {},
            pending=not block,
            rate_limit=rate_limit,
        )
