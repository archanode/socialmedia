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

import logging
from typing import Any, NamedTuple

import httpx

from connectors.ports import AccountStatusUnavailable, PlatformError
from ops.secrets import get_secret

__all__ = [
    "ANALYTICS_PATH",
    "API_BASE",
    "API_KEY_ENTRY",
    "CREATOR_INFO_PATH",
    "NO_ACCOUNT_STATUS_ENDPOINT",
    "PLATFORMS",
    "PUBLISH_PATH",
    "RATE_LIMIT_HEADERS",
    "TIMEOUT_SECONDS",
    "AllPlatformsFailed",
    "AnalyticsResult",
    "PublishResponseUnrecognised",
    "RateLimit",
    "RateLimited",
    "UrlOwnershipUnverified",
    "ZernioNotConfigured",
    "ZernioPublisher",
]

logger = logging.getLogger(__name__)

_REDACTION = "<redacted>"

#: [ASSUMED] The API base URL is not in the docs fetched 2026-08-27 -- only the
#: relative paths below are. Wrong value fails loudly on call one (DNS or 404),
#: never silently. Confirmed or corrected by plan 02-07's first live call.
API_BASE = "https://api.zernio.com"

#: `[CITED]` docs.zernio.com/platforms/tiktok. The D-30 disqualification-gate
#: endpoint: Ayrshare exposes no equivalent, which is what disqualified it.
CREATOR_INFO_PATH = "/accounts/{account_id}/tiktok/creator-info"

#: [ASSUMED] The publish endpoint's path was not transcribed. `POST` to a
#: collection is the shape every documented example implies, but the path itself
#: is a guess and is tagged as one. Plan 02-07 corrects it.
PUBLISH_PATH = "/posts"

#: `[CITED]` docs.zernio.com/analytics/get-analytics.
ANALYTICS_PATH = "/analytics/get-analytics"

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
RATE_LIMIT_HEADERS = (
    "X-RateLimit-Limit",
    "X-RateLimit-Remaining",
    "X-RateLimit-Reset",
    "Retry-After",
)

TIMEOUT_SECONDS = 30.0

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
PUBLISH_POST_ID_PATHS: tuple[tuple[str, ...], ...] = (
    ("data", "postId"),
    ("data", "id"),
    ("postId",),
    ("id",),
)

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


class ZernioNotConfigured(RuntimeError):
    """The Zernio API key is absent from the machine-scoped secret store."""


class RateLimit(NamedTuple):
    """
    What the response headers said about our remaining budget.

    Carried on every successful analytics read AND on `RateLimited`, so a caller
    can back off proactively instead of waiting to be refused (D-45). Every field
    is optional because a provider is free to omit a header on any given response
    and a fabricated default would be a number the caller could not distinguish
    from an observation.
    """

    limit: int | None = None
    remaining: int | None = None
    reset: str | None = None
    retry_after: float | None = None


class AnalyticsResult(NamedTuple):
    """
    A per-post analytics read.

    `pending` is a first-class outcome rather than an error, because HTTP 202
    means Zernio accepted the request and is still syncing `[CITED]` -- the post
    exists, the numbers are not ready. Collapsing that into an exception would
    make plan 02-05's collector treat "come back later" and "this failed" the
    same way, and D-43's gap detector would then record a gap for a reading that
    was merely early.
    """

    payload: dict[str, Any]
    pending: bool
    rate_limit: RateLimit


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

    # -- the one transport method every request surface goes through ---------

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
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
                    headers=self._headers(api_key),
                    timeout=TIMEOUT_SECONDS,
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
        body = {
            # [ASSUMED] the request envelope's key names. The `post_info`
            # CONTENTS are cited per platform (`connectors/payload_builders.py`
            # transcribes those); the wrapper around them is not, hence the tag.
            "accountId": self.account_id,
            "platform": self.platform,
            "mediaUrl": asset_path,
            "settings": dict(post_info),
            # `draft: False` always. Provider-side scheduling is an explicit
            # OPT-OUT in COVERAGE.md: APScheduler plus the pipeline state machine
            # own timing, and a provider-side schedule would be a second source
            # of truth for publish state.
            "draft": False,
        }
        payload, _status, _rate = self._request("POST", PUBLISH_PATH, json_body=body)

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
        for path in PUBLISH_POST_ID_PATHS:
            value = _dig(payload, path)
            if value is not None and value != "":
                return value
        return None

    # -- request surface 3 of 3: the metrics read ----------------------------

    def get_analytics(self, post_id: str) -> AnalyticsResult:
        """
        `GET /analytics/get-analytics?postId=...` `[CITED]`.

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
