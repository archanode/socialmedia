"""
YouTube Data API v3 ingestion -- official, quota-metered, key-gated.

This module is API-tier alongside `research/creative_center.py`: a public HTTPS
surface, in the orchestrator process, with no browser, no proxy and no identity
isolation. Unlike Creative Center it uses a real vendor SDK
(`google-api-python-client`), because YouTube publishes one and 04-RESEARCH's
"Don't Hand-Roll" lesson points exactly the other way from `research/trends.py`:
hand-roll only where no supported client exists.

WHERE THE API KEY TRAVELS, AND WHY IT IS NOT WHERE THE SDK PUTS IT
------------------------------------------------------------------
MEASURED 2026-09-04, not inferred. The obvious call --
`build("youtube", "v3", developerKey=key)` -- puts the key in the QUERY STRING,
and from there it reaches three places at once:

    https://youtube.googleapis.com/youtube/v3/channels?part=id&key=<THE KEY>&alt=json

  * `HttpError.uri`, and therefore `repr(HttpError)`, and therefore every
    traceback that prints the exception -- confirmed by running it;
  * the same string again in `HttpError`'s message body;
  * and `googleapiclient.discovery` logs `"URL being requested: %s %s"` at
    DEBUG **on every successful call**, so the HAPPY PATH writes the key into
    any log an operator turned up to debug a 3am failure. That one is worse
    than the error paths, because nothing has gone wrong when it happens.

Scrubbing all three is a losing game: it is defence keyed to today's logger
names and today's exception formatting. So the key is not put there at all. The
client is built with `developerKey=None` and a `requestBuilder` that injects
`X-goog-api-key` as a REQUEST HEADER, which Google's API-key documentation
lists as an equivalent transport. The URI then carries no credential, so there
is nothing for a traceback, a DEBUG line or a captured fixture to leak.

`_scrub` still exists and every refusal still passes through it. That is
deliberate redundancy, not confusion about which mechanism is load-bearing: the
header is structural and the scrub is the belt, and
`tests/test_youtube.py::test_the_sentinel_key_never_escapes` proves the pair
across the happy path and all four failure paths.

UNVERIFIED, and stated as such: the header transport has NOT been exercised
against the live API, because no key exists on this machine yet. It is `[V]`
against Google's documentation and `[M]` until the operator stores a key and
`test_live_youtube_channels_round_trip` runs. If it turns out YouTube Data API
v3 rejects the header form, the fix is one line (`developerKey=` plus a real
logging filter) -- and the leak-scan test is already there to prove the
replacement.

QUOTA IS ENGINEERED, NOT HOPED (REQ-009's shape, applied to a non-money budget)
------------------------------------------------------------------------------
The free tier is 10,000 units/day. The costs below are from the published quota
reference, and the spread is what makes the design:

    channels.list        1 unit
    playlistItems.list   1 unit
    videos.list          1 unit
    search.list        100 units

So the whole ingestion chain -- resolve the channel, read its uploads playlist,
read the videos' statistics -- costs THREE units per competitor, and a single
`search.list` costs thirty-three times the entire rest of the run. `search.list`
is therefore not in the default flow at all, and an unresolvable handle is
logged and skipped rather than "recovered" by searching for it: spending a third
of a day's realistic budget guessing at a handle somebody typed wrong is not a
recovery.

Every call is charged to a `QuotaLedger` BEFORE it is made, and the charge is
written to the event log, so "what did today cost" is a query rather than an
estimate. The ledger refuses when a run's budget would be exceeded -- refusing
before the spend, which is `db/spend_guard.py`'s ordering and the only ordering
that actually prevents anything.

A 403 `quotaExceeded` from the API is NOT retried. There is no backoff that
helps: the quota resets at midnight Pacific, and a retry inside the same run
spends units the project does not have while making the log look like a
transient blip.

WHAT THIS MODULE DOES NOT DO
----------------------------
It does not score. Rows land in `competitor_posts` with `platform = 'youtube'`
and 04-02's scoring computes their median WITHIN the `(competitor_id, 'youtube')`
partition (migration 006) -- never pooled with a competitor's scraped-platform
posts. `InsufficientHistory` is per-partition, so a competitor's YouTube side
can refuse while its TikTok side scores. Nothing here touches
`competitor_medians`, `outlier_score`, or `competitors.median_views`.

THE TYPE TRAP THE FIXTURES CAUGHT
---------------------------------
`statistics.viewCount` is a JSON **string** (`"90000"`), as is every other count
in the `statistics` part. Written straight through, `captured_json.views` would
be a string, `research/scoring.py::read_views` would reject it as
`not_a_number`, every YouTube post would silently drop out of its own median,
and the partition would then refuse for insufficient history -- a data-volume
symptom with a type-coercion cause. It is coerced at the boundary here, and the
coercion is asserted against the fixtures rather than assumed.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
from typing import Any, Callable

import httplib2
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import HttpRequest
from pydantic import BaseModel, Field

from db.client import log_event

__all__ = [
    "API_KEY_ENTRY",
    "DAILY_QUOTA_UNITS",
    "DEFAULT_RUN_UNIT_BUDGET",
    "IngestResult",
    "MAX_VIDEOS_PER_CHANNEL",
    "NO_KEY_SKIP_REASON",
    "QUOTA_EVENT",
    "QuotaLedger",
    "UNIT_COSTS",
    "YouTubeQuotaExceeded",
    "YouTubeUnavailable",
    "build_youtube_client",
    "get_api_key",
    "video_url",
    "youtube_handle_for",
]

logger = logging.getLogger(__name__)

#: The machine-scoped secret store entry. Named here rather than in a test so
#: the skip reason, the refusal message and `ops/store_secret.py --list` all
#: point at one string.
API_KEY_ENTRY = "youtube_api_key"

#: The exact reason the live test emits while no key is stored. 04-06 and the
#: eventual key both key off this string; "skipped for some reason" is not an
#: instruction anyone can act on, and a skip that reads like a pass is worse
#: than a failure.
NO_KEY_SKIP_REASON = (
    "The live YouTube path is UNVERIFIED: no API key is stored under the "
    f"secrets entry {API_KEY_ENTRY!r}. Create a key restricted to YouTube Data "
    "API v3 in the Google Cloud Console (APIs & Services -> Credentials), then "
    f"store it with `python ops/store_secret.py {API_KEY_ENTRY}` -- never in a "
    ".env file and never in code. This check becomes a live assertion with no "
    "code change once it is stored; until then the doc-grounded fixtures are "
    "the only evidence and they prove parsing, not the surface."
)

#: Published quota costs, per the YouTube Data API v3 quota reference.
#: `search.list`'s 100 is the whole reason this module's flow looks the way it
#: does, so it is listed even though nothing calls it -- an absent constant
#: makes the omission look accidental.
UNIT_COSTS: dict[str, int] = {
    "channels.list": 1,
    "playlistItems.list": 1,
    "videos.list": 1,
    "search.list": 100,
}

#: The free tier's daily allowance.
DAILY_QUOTA_UNITS = 10_000

#: What one ingestion run may spend. A tenth of the day, so a runaway loop over
#: a large competitor roster stops with the day's budget mostly intact rather
#: than discovering the ceiling by hitting it.
DEFAULT_RUN_UNIT_BUDGET = 1_000

#: `videos.list` accepts up to 50 ids in one 1-unit call, and
#: `playlistItems.list` pages at 50. Reading further back per run buys older
#: posts at a linear cost in units for a median that 04-02 windows anyway.
MAX_VIDEOS_PER_CHANNEL = 50

QUOTA_EVENT = "research.youtube_quota"

#: A YouTube channel id: `UC` plus 22 base64url characters, exactly. Strict on
#: purpose -- a loose `startswith("UC")` would send a handle like `UC_acme` down
#: the `id=` path, where it resolves to nothing and looks like a dead channel
#: rather than a mis-routed handle.
_CHANNEL_ID = re.compile(r"^UC[0-9A-Za-z_-]{22}$")

_REQUEST_TIMEOUT_SECONDS = 30

#: How much of a third-party error body reaches a log or a message. Truncated
#: per `connectors/tiktok_oauth.py`'s `_scrub` discipline: an unbounded dump of
#: someone else's payload into an unattended process's log at 3am is its own
#: failure mode, independent of what the payload contains.
BODY_EXCERPT_CHARS = 400


class YouTubeUnavailable(RuntimeError):
    """
    The YouTube Data API could not be read, for any reason.

    One type covering unreachable, refused, mis-shaped and not-configured,
    because the caller's correct response to all four is the same: write no
    rows and let the operator see the refusal. `CreativeCenterUnavailable`'s
    distinction, applied to the second source.

    An EMPTY channel is deliberately NOT this exception. It is a real answer,
    it is logged as `research.youtube_empty_channel`, and conflating the two
    would hide the more interesting failure: a channel that answers 200 with
    nothing in it, week after week.
    """


class YouTubeQuotaExceeded(YouTubeUnavailable):
    """
    Units ran out. `scope` says whose ceiling was hit.

    * `"budget"` -- THIS RUN's allowance would have been exceeded, and the call
      was never made. Nothing was spent; the operator can raise the budget.
    * `"api"`    -- GOOGLE refused with `quotaExceeded`. The day is gone and no
      retry helps; the quota resets at midnight Pacific.

    A subclass rather than a flag so a caller can catch quota specifically --
    "come back tomorrow" is a different operator message from "the API is
    down", even though both stop the run.
    """

    def __init__(self, message: str, *, scope: str) -> None:
        super().__init__(message)
        self.scope = scope


# ---------------------------------------------------------------------------
# The credential
# ---------------------------------------------------------------------------


def _scrub(text: str, key: str | None) -> str:
    """
    Remove the key value from a string, whatever else the string contains.

    Redundant with the header transport by design (see the module docstring):
    the key should never be in any of these strings in the first place. This is
    what makes "should" not be the only thing standing between a credential and
    a log file.
    """
    if not key or not text:
        return text
    return text.replace(key, "[api key redacted]")


def get_api_key(
    *,
    required: bool = True,
    reader: Callable[[str], str | None] | None = None,
) -> str | None:
    """
    Read the key from the machine-scoped store, or refuse.

    `required=False` returns None instead of raising, which is what the live
    test uses to decide between running and skipping -- the SAME code path in
    both cases, so nothing about this module changes when the key appears.

    `reader` is injected rather than imported so a test can drive the
    missing-key refusal without touching the operator's real store. It defaults
    to `ops.secrets.get_secret`; there is no env-var fallback and no file
    fallback, because the store is the only sanctioned home (D-22).
    """
    if reader is None:
        from ops.secrets import get_secret

        reader = get_secret

    key = reader(API_KEY_ENTRY)
    if key:
        return key
    if not required:
        return None
    raise YouTubeUnavailable(
        f"no YouTube API key is stored under {API_KEY_ENTRY!r}. Store one with "
        f"`python ops/store_secret.py {API_KEY_ENTRY}` (machine-scoped DPAPI; "
        "never a .env file, never a repo file, never an environment variable). "
        "Refusing fail-closed rather than proceeding and failing later at a "
        "call site where the cause is harder to see."
    )


def _request_builder(key: str):
    """
    A `requestBuilder` that carries the key in a header, never in the URI.

    `build()` calls this for every method invocation. Injecting here rather
    than at the transport is what keeps the SDK's own request construction --
    and therefore its error raising and its retry policy -- completely
    unmodified.
    """

    def builder(
        http: Any,
        postproc: Any,
        uri: str,
        method: str = "GET",
        body: Any = None,
        headers: dict[str, str] | None = None,
        methodId: str | None = None,
        resumable: Any = None,
    ) -> HttpRequest:
        merged = dict(headers or {})
        merged["X-goog-api-key"] = key
        return HttpRequest(
            http,
            postproc,
            uri,
            method=method,
            body=body,
            headers=merged,
            methodId=methodId,
            resumable=resumable,
        )

    return builder


def build_youtube_client(api_key: str, *, http: Any = None) -> Any:
    """
    A YouTube Data API v3 client. No network at construction.

    `static_discovery=True` uses the discovery document bundled with the
    installed `google-api-python-client` rather than fetching one at runtime.
    Two reasons, and the second is the one that matters at 3am: a runtime
    discovery fetch is an extra network dependency that can fail on its own, and
    a client whose method surface is downloaded is a client whose behaviour can
    change without a version bump.

    `http` is injected for tests (`FakeYouTube.as_http()`). In production it is
    a plain `httplib2.Http` with an explicit timeout -- httplib2's default is
    no timeout at all, which in an unattended scheduler means a hung socket
    holds a pipeline stage open indefinitely.
    """
    transport = http if http is not None else httplib2.Http(
        timeout=_REQUEST_TIMEOUT_SECONDS
    )
    return build(
        "youtube",
        "v3",
        developerKey=None,  # deliberately: see the module docstring
        http=transport,
        static_discovery=True,
        cache_discovery=False,
        requestBuilder=_request_builder(api_key),
    )


# ---------------------------------------------------------------------------
# Quota accounting
# ---------------------------------------------------------------------------


class QuotaLedger:
    """
    Charge units BEFORE the call, log every charge, refuse before overspending.

    The ordering is `db/spend_guard.py`'s and it is the only ordering that
    prevents anything: a ledger written after the call records what was already
    spent, which is bookkeeping, not a control.
    """

    def __init__(
        self,
        conn: Any = None,
        *,
        budget_units: int = DEFAULT_RUN_UNIT_BUDGET,
    ) -> None:
        self.conn = conn
        self.budget_units = budget_units
        self.spent = 0

    def charge(self, endpoint: str, **detail: Any) -> int:
        """Reserve the endpoint's units, or refuse. Returns the units charged."""
        try:
            units = UNIT_COSTS[endpoint]
        except KeyError:
            # An unpriced endpoint is not free -- it is unmeasured, and
            # unmeasured must never read as zero (04-03's rule).
            raise YouTubeUnavailable(
                f"no published unit cost is recorded for {endpoint!r}; refusing "
                "to spend an unmeasured amount of quota"
            ) from None

        if self.spent + units > self.budget_units:
            raise YouTubeQuotaExceeded(
                f"this run's quota budget is {self.budget_units} units, "
                f"{self.spent} are spent, and {endpoint} costs {units}. "
                f"Refusing BEFORE the call. The day's allowance is "
                f"{DAILY_QUOTA_UNITS} units; raise budget_units deliberately "
                "rather than letting a run discover the ceiling.",
                scope="budget",
            )

        self.spent += units
        if self.conn is not None:
            log_event(
                self.conn,
                QUOTA_EVENT,
                endpoint=endpoint,
                units=units,
                run_units_spent=self.spent,
                run_budget_units=self.budget_units,
                daily_quota_units=DAILY_QUOTA_UNITS,
                **detail,
            )
        return units


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------


class IngestResult(BaseModel):
    """What one ingestion run did, in a form a test can assert on."""

    channels_resolved: list[str] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list)
    written_ids: list[int] = Field(default_factory=list)
    skipped_existing: list[str] = Field(default_factory=list)
    empty_channels: list[str] = Field(default_factory=list)
    units_spent: int = 0


def video_url(video_id: str) -> str:
    """The canonical watch URL. One function, so the idempotency key is one shape."""
    return f"https://www.youtube.com/watch?v={video_id}"


def youtube_handle_for(platform_handles: Any) -> str | None:
    """
    The YouTube handle out of `competitors.platform_handles`, or None.

    The column is a JSONB array of `{"platform", "handle"}` objects (migration
    002's own comment: "one competitor, many platform handles"). A competitor
    with no YouTube entry is not an error and costs no units -- it simply is not
    a YouTube competitor.
    """
    if not isinstance(platform_handles, list):
        return None
    for entry in platform_handles:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("platform", "")).lower() != "youtube":
            continue
        handle = entry.get("handle")
        if isinstance(handle, str) and handle.strip():
            return handle.strip()
    return None


# ---------------------------------------------------------------------------
# Calling the API
# ---------------------------------------------------------------------------


def _execute(request: Any, *, endpoint: str, key: str | None) -> dict[str, Any]:
    """
    Run one SDK request, converting every failure into a scrubbed refusal.

    `raise ... from None` throughout, and that is a deliberate loss.
    `raise ... from exc` would attach the original exception as `__cause__`, and
    a printed traceback renders the cause -- so on a `developerKey=`-built
    client the credential would ride out inside `HttpError.uri` through the very
    chaining that exists to make debugging easier. The header transport already
    keeps the key out of that URI; dropping the chain as well means the guarantee
    does not depend on both mechanisms holding at once. What is lost is the
    original traceback, and what replaces it is the status, the reason and a
    truncated body excerpt -- which is what a caller deciding
    retry-or-dead-letter actually reads.
    """
    try:
        return request.execute(num_retries=0)
    except HttpError as exc:
        status = getattr(exc.resp, "status", None)
        reason = _http_error_reason(exc)
        body = _scrub(_excerpt(_error_body_text(exc)), key)
        if reason == "quotaExceeded" or status == 403 and reason == "quotaExceeded":
            raise YouTubeQuotaExceeded(
                f"YouTube refused {endpoint} with quotaExceeded (HTTP {status}). "
                "NOT retried: the daily allowance resets at midnight Pacific, so "
                "a retry inside this run spends units that do not exist and "
                f"makes the log read like a transient blip. Body: {body}",
                scope="api",
            ) from None
        raise YouTubeUnavailable(
            f"YouTube refused {endpoint}: HTTP {status} reason={reason!r}. "
            f"Body: {body}"
        ) from None
    except (TimeoutError, ConnectionError, OSError, httplib2.HttpLib2Error) as exc:
        # `httplib2.HttpLib2Error` is listed EXPLICITLY because it is not an
        # `OSError` -- its MRO is (HttpLib2Error, Exception, BaseException,
        # object), verified against the installed package. The comment that used
        # to stand here claimed it was "caught below by the broad clause"; there
        # is no broad clause below, `_execute` ends at this handler, and the
        # claim was false in the direction that costs a night's run (04 review
        # WR-02).
        #
        # The case that matters is `httplib2.ServerNotFoundError`, which is what
        # httplib2 converts `socket.gaierror` into -- an ordinary DNS failure,
        # the single most common transient in an unattended 3am job. Escaping as
        # a non-`YouTubeUnavailable` meant `run_ingest`'s "a dead source
        # DEGRADES, it does not kill the stage" contract did not hold for the
        # most likely dead-source case: the stage failed, `resume_run` broke,
        # and the digest was lost.
        raise YouTubeUnavailable(
            f"YouTube {endpoint} was unreachable: "
            f"{type(exc).__name__}: {_scrub(str(exc), key)}"
        ) from None


def _http_error_reason(exc: HttpError) -> str | None:
    details = getattr(exc, "error_details", None)
    if isinstance(details, list) and details:
        first = details[0]
        if isinstance(first, dict):
            return first.get("reason")
    return None


def _error_body_text(exc: HttpError) -> str:
    content = getattr(exc, "content", b"") or b""
    if isinstance(content, bytes):
        return content.decode("utf-8", errors="replace")
    return str(content)


def _excerpt(text: str) -> str:
    if len(text) <= BODY_EXCERPT_CHARS:
        return text
    return text[:BODY_EXCERPT_CHARS] + f"... [{len(text)} chars total, truncated]"


def _coerce_count(value: Any) -> int | None:
    """
    `statistics.viewCount` is a STRING. Coerce it, or refuse to guess.

    Returns None rather than 0 for anything unparseable, for
    `research/scoring.py::read_views`'s reason: a zero is a measurement that
    drags a median down and then makes every other post in the partition look
    like a breakout, and nothing afterwards distinguishes a genuine zero-view
    post from an unparsed one.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _parse_published_at(value: Any) -> dt.datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# The flow
# ---------------------------------------------------------------------------


def _resolve_channel(
    client: Any, handle: str, *, ledger: QuotaLedger, key: str | None
) -> dict[str, Any] | None:
    """
    Handle (or channel id) -> the channel resource, or None if it resolves to
    nothing.

    Nothing raises for an unresolvable handle: the API answers HTTP 200 with an
    empty `items` list. `search.list` would find it and costs 100 units, so it
    is not called -- see the module docstring.
    """
    ledger.charge("channels.list", handle=handle)
    if _CHANNEL_ID.match(handle):
        request = client.channels().list(part="snippet,contentDetails", id=handle)
    else:
        # `forHandle` wants the `@name` form; normalise so a roster entry
        # written either way resolves rather than half-resolving.
        request = client.channels().list(
            part="snippet,contentDetails", forHandle="@" + handle.lstrip("@")
        )
    envelope = _execute(request, endpoint="channels.list", key=key)
    items = envelope.get("items") or []
    return items[0] if items else None


def _uploads_video_ids(
    client: Any,
    playlist_id: str,
    *,
    ledger: QuotaLedger,
    key: str | None,
    max_videos: int,
) -> list[str]:
    ledger.charge("playlistItems.list", playlist_id=playlist_id)
    request = client.playlistItems().list(
        part="contentDetails", playlistId=playlist_id, maxResults=min(max_videos, 50)
    )
    envelope = _execute(request, endpoint="playlistItems.list", key=key)
    ids: list[str] = []
    for item in envelope.get("items") or []:
        video_id = (item.get("contentDetails") or {}).get("videoId")
        if isinstance(video_id, str) and video_id:
            ids.append(video_id)
    return ids[:max_videos]


def _video_statistics(
    client: Any, video_ids: list[str], *, ledger: QuotaLedger, key: str | None
) -> list[dict[str, Any]]:
    ledger.charge("videos.list", video_count=len(video_ids))
    request = client.videos().list(part="snippet,statistics", id=",".join(video_ids))
    envelope = _execute(request, endpoint="videos.list", key=key)
    return list(envelope.get("items") or [])


def ingest_youtube_competitors(
    conn: Any,
    *,
    asset_id: int | None = None,
    api_key: str | None = None,
    client: Any = None,
    http: Any = None,
    budget_units: int = DEFAULT_RUN_UNIT_BUDGET,
    max_videos: int = MAX_VIDEOS_PER_CHANNEL,
) -> IngestResult:
    """
    Ingest every configured competitor's recent YouTube uploads.

    Three 1-unit calls per competitor. Rows land in `competitor_posts` with
    `platform = 'youtube'`, `captured_json` carrying the VERBATIM `videos.list`
    item alongside a coerced numeric `views`, and `posted_at` from the item's
    own `publishedAt`. Nothing here scores anything -- see the module docstring
    on the median grain.

    Idempotent on `(competitor_id, url)`, enforced STRUCTURALLY by migration
    008's `uq_competitor_posts_competitor_url` and an `ON CONFLICT DO NOTHING`
    that defers to it.

    This docstring used to claim the guarantee came from an
    `INSERT ... WHERE NOT EXISTS`, "so a re-run cannot interleave with itself
    into a duplicate". That was false: under READ COMMITTED that form is the
    textbook check-then-act race, two concurrent transactions both see no row
    and both insert. The index is what makes the claim true; the statement only
    has to stop turning the index into an exception.
    """
    key = api_key if api_key is not None else get_api_key()
    if client is None:
        client = build_youtube_client(key, http=http)

    ledger = QuotaLedger(conn, budget_units=budget_units)
    result = IngestResult()

    sql = "SELECT id, name, platform_handles FROM competitors"
    params: tuple[Any, ...] = ()
    if asset_id is not None:
        sql += " WHERE asset_id = %s"
        params = (asset_id,)
    sql += " ORDER BY id"
    competitors = conn.execute(sql, params).fetchall()

    try:
        for competitor_id, name, platform_handles in competitors:
            handle = youtube_handle_for(platform_handles)
            if handle is None:
                continue

            channel = _resolve_channel(client, handle, ledger=ledger, key=key)
            if channel is None:
                result.unresolved.append(handle)
                log_event(
                    conn,
                    "research.youtube_handle_unresolved",
                    competitor_id=competitor_id,
                    competitor_name=name,
                    handle=handle,
                    note=(
                        "HTTP 200 with an empty items list. NOT recovered with "
                        "search.list, which costs 100 units."
                    ),
                )
                continue

            channel_id = channel.get("id")
            result.channels_resolved.append(channel_id)
            uploads = (
                (channel.get("contentDetails") or {}).get("relatedPlaylists") or {}
            ).get("uploads")
            if not uploads:
                result.empty_channels.append(channel_id)
                log_event(
                    conn,
                    "research.youtube_empty_channel",
                    competitor_id=competitor_id,
                    channel_id=channel_id,
                    reason="no_uploads_playlist",
                )
                continue

            video_ids = _uploads_video_ids(
                client, uploads, ledger=ledger, key=key, max_videos=max_videos
            )
            if not video_ids:
                result.empty_channels.append(channel_id)
                log_event(
                    conn,
                    "research.youtube_empty_channel",
                    competitor_id=competitor_id,
                    channel_id=channel_id,
                    playlist_id=uploads,
                    reason="uploads_playlist_empty",
                )
                continue

            for item in _video_statistics(client, video_ids, ledger=ledger, key=key):
                _write_post(conn, competitor_id, item, result)

            log_event(
                conn,
                "research.youtube_ingest",
                competitor_id=competitor_id,
                channel_id=channel_id,
                videos_seen=len(video_ids),
                written=len(result.written_ids),
                skipped_existing=len(result.skipped_existing),
                units_spent=ledger.spent,
            )
    except YouTubeQuotaExceeded as exc:
        log_event(
            conn,
            "research.youtube_quota_exceeded",
            scope=exc.scope,
            units_spent=ledger.spent,
            budget_units=ledger.budget_units,
            written=len(result.written_ids),
        )
        raise

    result.units_spent = ledger.spent
    return result


def _write_post(
    conn: Any, competitor_id: int, item: dict[str, Any], result: IngestResult
) -> None:
    video_id = item.get("id")
    if not isinstance(video_id, str) or not video_id:
        return
    url = video_url(video_id)

    views = _coerce_count((item.get("statistics") or {}).get("viewCount"))
    captured: dict[str, Any] = {
        "source": "youtube_data_api_v3",
        # The VERBATIM item body, nested rather than flattened, so what the API
        # said survives independently of what this module made of it.
        "video": item,
    }
    if views is not None:
        # Only when it parsed. An absent key reads as "missing" to
        # `read_views`, which is honest; a 0 would read as a measurement.
        captured["views"] = views

    snippet = item.get("snippet") or {}

    # `caption` is the key `research/tagging.py::tag_posts` reads, and until now
    # this writer did not produce one -- so every YouTube post reached the
    # classifier as `caption: ` and was tagged from an empty string, with the
    # guess stored in `tags_json` as a fact (04 review WR-07).
    #
    # Title plus description is the honest analogue on this platform: it is the
    # text the uploader wrote about the video, which is what a TikTok or
    # Instagram caption is. It is NOT a transcript and does not claim to be --
    # nothing here reads the video.
    #
    # Written only when there is something to write. An empty string would
    # defeat the companion refusal in `tag_posts`, which skips a post with no
    # caption text precisely so an untaggable post stays visibly untagged
    # instead of acquiring a five-layer guess.
    caption = "\n".join(
        part
        for part in (
            str(snippet.get("title") or "").strip(),
            str(snippet.get("description") or "").strip(),
        )
        if part
    )
    if caption:
        captured["caption"] = caption

    posted_at = _parse_published_at(snippet.get("publishedAt"))

    # `ON CONFLICT ... DO NOTHING` against migration 008's
    # `uq_competitor_posts_competitor_url`, NOT `INSERT ... WHERE NOT EXISTS`.
    #
    # The old form was the textbook check-then-act race (04 review WR-05): under
    # READ COMMITTED two concurrent transactions both see no row and both
    # insert. Since migration 008 added the unique index the loser no longer
    # merely duplicates -- it raises `UniqueViolation`, which in psycopg poisons
    # the whole transaction, so every subsequent statement in
    # `ingest_youtube_competitors` including the quota `log_event` rows fails
    # too. Migration 008's own header makes this exact argument ("a
    # check-then-act is correct right up until two things run at once and then
    # it is silently wrong") for the sibling writer, and
    # `scrape_ingest.persist_posts` already does the right thing against the
    # same index.
    #
    # `RETURNING id` still yields no row when the insert was skipped, so the
    # written/skipped bookkeeping below is unchanged.
    row = conn.execute(
        "INSERT INTO competitor_posts "
        "(competitor_id, platform, url, captured_json, posted_at) "
        "VALUES (%s, 'youtube', %s, %s, %s) "
        "ON CONFLICT (competitor_id, url) DO NOTHING RETURNING id",
        (competitor_id, url, json.dumps(captured), posted_at),
    ).fetchone()

    if row is None:
        result.skipped_existing.append(url)
    else:
        result.written_ids.append(row[0])
