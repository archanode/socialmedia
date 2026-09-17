"""
TikTok Creative Center ingestion -- the no-login, no-browser, no-proxy source.

This module is API-tier, not scraper-tier (04-RESEARCH "Architectural
Responsibility Map"). It is plain `httpx` against a public HTTPS surface, the
same trust tier as the YouTube client, and it deliberately shares nothing with
`worker_scraper`: no browser, no residential proxy, no identity isolation, no
`nodriver`. That is why Phase 4 builds it first -- it proves the whole research
spine end to end while every operator-blocked purchase is still unmade.

The endpoint, and why the documented one is wrong
------------------------------------------------
Measured 2026-09-04, not inherited. The `creative_radar_api` family that every
public write-up (and this plan's own task description) names has been RETIRED
for anonymous callers:

    GET https://ads.tiktok.com/creative_radar_api/v1/popular_trend/hashtag/list
      -> HTTP 200, body {"code":40101,"msg":"no permission","request_id":"..."}

Note the failure mode: HTTP **200** with a refusal in the body. A client that
branched on `response.status_code` would have read that as success and ingested
nothing, forever, silently -- the `fake_research` docstring's stall hazard
arriving through the front door. The envelope is captured under
`tests/fixtures/research/creative_center/` for exactly that reason.

The live surface is a Modern.js BFF route, discovered by walking the trends
page's own route manifest and its lazily-loaded chunk
(`static/js/async/2424.*.js`, which contains the request builder verbatim):

    POST https://ads.tiktok.com/CreativeOne/KnowledgeAPI/GetHashtagList
    body {"timeRange": 7|30|90, "countryCode": "US", "industryID": ..., "page": 1, "limit": N}
    -> {"BaseResp": {"StatusCode": 0, "StatusMessage": ""},
        "items": [...],
        "pagination": {"page": 1, "limit": 3, "totalCount": 3, "hasMore": false}}

`timeRange` is an enum of literally 7, 30 and 90 (from the bundle's own
`SevenDays=7, ThirtyDays=30, NinetyDays=90`); anything else returns an empty
`items` list with `StatusCode: 0`, i.e. another 200-shaped nothing.

Measured limits of the anonymous surface, stated as measured
------------------------------------------------------------
* Requesting `limit: 20` came back with three items and `pagination.limit`
  rewritten to 3. Requesting `limit: 2` came back with two. So the surface
  honours a limit BELOW three and clamps anything above it -- three rows per
  call is the anonymous ceiling, not a coincidence of how many hashtags happen
  to be trending. `[V]`, measured; the login-gated surface is out of scope.
* `pagination.totalCount` reports the clamped page size, not a population
  count, so it is NOT a "how many exist" figure and nothing here treats it as
  one.
* No rate limit is documented and none was observed -- because this module
  deliberately did not go looking for one. See "Rate limiting" below.

Two quantities, and only one of them is a count
------------------------------------------------
Each item carries `publishCnt` (an integer: posts using the hashtag within the
requested window) and `popularityCurve` (a daily series whose values are a
NORMALISED POPULARITY INDEX -- the window maximum is 100.0, and the values are
floats). These are not the same kind of thing, and the difference decides what
may be written to which column:

* `trend_signals.uses_30d` gets `publishCnt` from a 30-day request. That is
  genuinely a 30-day count of uses, which is exactly what the column name says.
* `trend_signals.uses_48h` is left NULL by this module, always, and the reason
  is worth stating because the obvious shortcut is wrong. Differencing two
  daily snapshots of `publishCnt` does NOT yield a 48-hour count: `publishCnt`
  is a TRAILING-WINDOW total, so `publishCnt(t) - publishCnt(t-2d)` equals
  (posts added in the last two days) minus (posts that fell off the back of the
  30-day window), and those two terms are not separable from the outside. The
  result would look like a 48-hour count, would be stored in a column named for
  one, and would be neither. There is no honest 48-hour COUNT on this surface,
  so none is written.
* `velocity_ratio` is computed from the curve instead, which is legitimate
  because the ratio is scale-invariant -- the normalisation constant cancels.
  See `research/velocity.py`'s module docstring for the algebra.

The row is therefore self-describing about its own provenance without needing a
schema change: a `trend_signals` row from this module has `uses_30d` set,
`uses_48h` NULL, and a `velocity_ratio` derived from the popularity curve. The
`research.trend_staged` event records `basis` explicitly for anyone querying.

Rate limiting (D-45, and where the precedent does not reach)
------------------------------------------------------------
`metrics/collector.py` implements D-45 as "stop BEFORE the 429, not after it",
which it can do because the platform sends a remaining-quota header to stop on.
This surface sends no such header -- there is nothing to be proactive ABOUT.
So the proactive half of D-45 is implemented as CADENCE: `SNAPSHOT_CADENCE_HOURS
= 24`, one call per country per day, chosen conservatively because the real
limit is unknown and this module refuses to discover it by probing. Deliberately
NOT invented: there is no "we can do N requests per hour" number anywhere in
this file, because nobody measured one.

The reactive half is implemented in full: `Retry-After` is parsed (both the
seconds form and the HTTP-date form) and honoured on 429 and 403, with a single
bounded backoff-and-retry, and the backoff is written to the event log so a
throttle that starts happening nightly is visible rather than merely survived.
"""

from __future__ import annotations

import datetime as dt
import email.utils
import json
import logging
import time
from collections.abc import Callable, Sequence
from typing import Any

import httpx
from pydantic import BaseModel, Field, field_validator

from db.client import log_event
from research.velocity import (
    BASELINE_WINDOW_DAYS,
    VelocityUnmeasurable,
    stage_for,
    velocity_from_daily_series,
)

__all__ = [
    "BASE_URL",
    "CreativeCenterRateLimited",
    "CreativeCenterUnavailable",
    "GAMES_INDUSTRY_ID",
    "HASHTAG_LIST_PATH",
    "RawEnvelope",
    "SNAPSHOT_CADENCE_HOURS",
    "SnapshotResult",
    "TrendingHashtag",
    "fetch_trending_hashtags",
    "parse_hashtag_envelope",
    "parse_retry_after",
    "snapshot_trends",
]

logger = logging.getLogger(__name__)

BASE_URL = "https://ads.tiktok.com"
HASHTAG_LIST_PATH = "/CreativeOne/KnowledgeAPI/GetHashtagList"

#: The page the browser is on when it issues this call. Sent because the BFF is
#: a same-origin route and a bare request with no Referer/Origin is a shape the
#: surface has never seen from a real client -- not to disguise anything, but
#: because looking like something the server has no handler for is how a
#: perfectly legal request earns a block.
TRENDS_REFERER = f"{BASE_URL}/creative/creativeCenter/trends/hashtag"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

#: One snapshot per country per day. See "Rate limiting" in the module
#: docstring: this IS the proactive control, because the surface exposes no
#: quota header to be proactive with.
SNAPSHOT_CADENCE_HOURS = 24

#: The only `timeRange` values the surface accepts (from its own bundle enum).
#: Anything else is answered with an empty list and StatusCode 0.
VALID_PERIOD_DAYS = (7, 30, 90)

#: Longest backoff this module will sit through before giving up and refusing.
#: A `Retry-After` longer than this is not something an unattended daily job
#: should sleep on -- it is a signal to stop and let tomorrow's run try.
MAX_BACKOFF_SECONDS = 120.0

#: How much of an unexpected body reaches the log. Truncated, per
#: `connectors/tiktok_oauth.py`'s `_scrub` discipline: nothing secret flows
#: through this surface, but a full dump of a third-party body into the log is
#: how an unbounded write lands in an unattended process at 3am.
BODY_EXCERPT_CHARS = 500

_REQUEST_TIMEOUT = httpx.Timeout(30.0, connect=15.0)


class CreativeCenterUnavailable(RuntimeError):
    """
    The Creative Center surface could not be read, for any reason.

    One type covering unreachable, blocked, refused-in-a-200-body, and
    shape-changed, because the caller's correct response to all four is the
    same: write no rows and let the operator see the refusal. This is
    `CreditBalanceUnavailable`'s distinction applied to a data source -- "the
    trending list is empty" and "we could not read the trending list" are
    different facts, and only the first one is data.

    An empty-but-successful response is deliberately NOT this exception. It is
    a real answer, it is handled by the caller as `research.empty_ingest`, and
    conflating it with unreachability would hide the more interesting failure:
    a surface that answers 200 with nothing in it, week after week.
    """


class CreativeCenterRateLimited(CreativeCenterUnavailable):
    """
    The surface throttled us. Carries `retry_after` in seconds when signalled.

    A subclass rather than a flag so a caller can catch it specifically -- a
    throttle means "come back later", which is a different operator message
    from "this endpoint has changed shape", even though both stop the run.
    """

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class CurvePoint(BaseModel):
    """One day of the normalised popularity index. `value` is NOT a count."""

    timestamp: int
    value: float


class TrendingHashtag(BaseModel):
    """
    One row of the observed `items` array.

    Field names and types are bound to what the captured envelopes actually
    carry (`tests/fixtures/research/creative_center/`), not to what a schema
    or a blog post says they should. `hashtagID` and `hashtagName` arrive as
    strings, `publishCnt`/`vv`/`rankIndex` as integers, and `popularityCurve`
    timestamps as STRINGS holding epoch seconds -- Pydantic coerces the last
    one, which is why the coercion is worth naming here rather than leaving as
    a surprise.

    `model_config` is left at its default (ignore unknown keys) on purpose. The
    surface adds fields without notice; failing an ingest because TikTok
    shipped a new key would turn their release into our outage. The opposite
    direction -- a key we depend on DISAPPEARING -- is caught, because these
    fields are required.
    """

    hashtag_id: str = Field(alias="hashtagID")
    name: str = Field(alias="hashtagName")
    rank: int = Field(alias="rankIndex")
    publish_count: int = Field(alias="publishCnt")
    view_count: int = Field(alias="vv")
    curve: list[CurvePoint] = Field(default_factory=list, alias="popularityCurve")
    industry_ids: list[str] = Field(default_factory=list, alias="industryIDs")

    @field_validator("industry_ids", mode="before")
    @classmethod
    def _stringify_industry_ids(cls, value: Any) -> Any:
        """
        `industryIDs` arrives as JSON NUMBERS, not strings. Measured, not guessed.

        The first draft of this model declared `list[str]` and the very first
        run against a captured envelope failed on
        `industryIDs: [22000000000]` -- Pydantic v2 does not silently coerce int
        to str, which is the correct default and is why this surfaced at all.
        The site's own bundle does the same conversion
        (`(e.industryIDs||[]).map(e=>String(e))`), so string is the right
        internal type; it just is not the wire type.

        Worth keeping as a comment rather than a silent `list[int | str]`: this
        is a small, live instance of exactly what the fixtures exist for. A fake
        built from a guessed shape would have emitted strings, the grounding
        test would have passed against it, and the mismatch would have waited
        for production.
        """
        if isinstance(value, list):
            return [str(v) for v in value]
        return value

    @property
    def daily_values(self) -> list[float]:
        """The curve as a plain oldest-first series, which is what velocity wants."""
        return [p.value for p in sorted(self.curve, key=lambda p: p.timestamp)]


class RawEnvelope(BaseModel):
    """
    One response, kept both parsed and as the exact bytes that arrived.

    `text` exists so the slow live test can write fixtures that are VERBATIM.
    An earlier draft captured `json.dumps(parsed)` instead, which is a recording
    of this parser rather than of the surface: key order, whitespace, integer
    formatting and any duplicate key all vanish through a round-trip, and every
    one of those is a thing a captured envelope is supposed to preserve. The
    fixtures' README claims the bodies are verbatim; this is what makes the
    claim true rather than approximately true.
    """

    payload: dict[str, Any]
    text: str
    status_code: int
    #: Rate-limit headers observed on this response, for the capture manifest.
    #: Empty is a finding, not a gap -- see the fixtures' README.
    rate_limit_headers: dict[str, str] = Field(default_factory=dict)


class SnapshotResult(BaseModel):
    """What one `snapshot_trends` run did, in a form a test can assert on."""

    fetched: int = 0
    written_ids: list[int] = Field(default_factory=list)
    skipped_existing: list[str] = Field(default_factory=list)
    refused: list[tuple[str, str]] = Field(default_factory=list)
    empty: bool = False


# ---------------------------------------------------------------------------
# Rate-limit signal parsing
# ---------------------------------------------------------------------------


def parse_retry_after(value: str | None, *, now: float | None = None) -> float | None:
    """
    Parse a `Retry-After` header. Returns seconds, or None if unusable.

    RFC 9110 allows two forms and platforms use both: a delta in seconds
    ("120") and an HTTP-date ("Wed, 21 Oct 2026 07:28:00 GMT"). Handling only
    the first is the common bug, and it fails in the worse direction -- an
    unparsed date reads as "no delay signalled", so the client retries
    immediately into the throttle it was just told about.

    A negative or unparseable value returns None rather than 0.0, because
    "the server told us to wait no time at all" and "the server told us
    nothing" should not be the same instruction to a retry loop.
    """
    if not value:
        return None
    raw = value.strip()
    try:
        seconds = float(raw)
    except ValueError:
        pass
    else:
        return seconds if seconds >= 0 else None
    try:
        parsed = email.utils.parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        # `parsedate_to_datetime` RAISES on an unparseable string rather than
        # returning None -- true on Python 3.14, and the docs' older wording
        # says otherwise. An uncaught ValueError here would take down a whole
        # nightly ingest over a malformed header on a response we were already
        # going to give up on, which is the worst possible trade.
        return None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    reference = now if now is not None else time.time()
    delta = parsed.timestamp() - reference
    return delta if delta >= 0 else None


def _excerpt(text: str) -> str:
    if len(text) <= BODY_EXCERPT_CHARS:
        return text
    return text[:BODY_EXCERPT_CHARS] + f"... [{len(text)} chars total, truncated]"


# ---------------------------------------------------------------------------
# Envelope parsing -- separated from transport so fixtures can drive it
# ---------------------------------------------------------------------------


def parse_hashtag_envelope(payload: Any) -> list[TrendingHashtag]:
    """
    Turn one observed response body into typed rows, or refuse.

    Split out from `fetch_trending_hashtags` so that every captured envelope in
    `tests/fixtures/research/creative_center/` can be driven through the exact
    parser production uses, with no HTTP anywhere near the test. The three
    refusals below are each grounded in an envelope that was actually observed,
    not in an imagined failure:

    * a dict without `items` (observed: POST with an empty body) -- the shape
      changed, or the request was rejected in a way that dropped the payload;
    * `BaseResp.StatusCode != 0` -- the surface's in-band error channel;
    * the retired endpoint's `{"code": 40101, "msg": "no permission"}`, which
      arrives with HTTP 200 and no `items` key at all.

    An `items` list that is present and EMPTY is not a refusal -- it returns
    `[]` and the caller logs `research.empty_ingest`. That distinction is the
    whole point of this function existing separately.
    """
    if not isinstance(payload, dict):
        raise CreativeCenterUnavailable(
            f"expected a JSON object from Creative Center, got "
            f"{type(payload).__name__}: {_excerpt(str(payload))}"
        )

    # The retired endpoint's refusal shape, and any sibling that uses it.
    if "code" in payload and payload.get("code") not in (0, None):
        raise CreativeCenterUnavailable(
            f"Creative Center refused in-band: code={payload.get('code')!r} "
            f"msg={payload.get('msg')!r}. HTTP status was not the signal -- this "
            f"body arrived with 200."
        )

    base = payload.get("BaseResp")
    if isinstance(base, dict) and base.get("StatusCode") not in (0, None):
        raise CreativeCenterUnavailable(
            f"Creative Center BaseResp.StatusCode="
            f"{base.get('StatusCode')!r} StatusMessage={base.get('StatusMessage')!r}"
        )

    if "items" not in payload:
        raise CreativeCenterUnavailable(
            "Creative Center response carried no `items` key -- the endpoint "
            f"shape has changed. Body excerpt: {_excerpt(json.dumps(payload))}"
        )

    items = payload.get("items")
    if items is None:
        # `items: null` is a shape change, not an empty result. A caller that
        # treated it as empty would log a benign `empty_ingest` for what is
        # actually a broken contract.
        raise CreativeCenterUnavailable(
            "Creative Center returned `items: null`, which is not an empty "
            "list -- treating it as one would file a contract break as a quiet day."
        )
    if not isinstance(items, list):
        raise CreativeCenterUnavailable(
            f"Creative Center `items` was {type(items).__name__}, expected a list"
        )

    parsed: list[TrendingHashtag] = []
    for raw in items:
        try:
            parsed.append(TrendingHashtag.model_validate(raw))
        except Exception as exc:  # pydantic.ValidationError and friends
            raise CreativeCenterUnavailable(
                f"a Creative Center item failed schema validation ({exc.__class__.__name__}); "
                f"item excerpt: {_excerpt(json.dumps(raw, default=str))}"
            ) from None
    return parsed


# ---------------------------------------------------------------------------
# Transport
# ---------------------------------------------------------------------------


def _post(
    client: httpx.Client,
    body: dict[str, Any],
    *,
    sleeper: Callable[[float], None],
    conn: Any | None,
) -> httpx.Response:
    """One POST, with a single bounded Retry-After-honouring retry."""
    headers = {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Content-Type": "application/json",
        "Origin": BASE_URL,
        "Referer": TRENDS_REFERER,
        "User-Agent": USER_AGENT,
    }
    url = BASE_URL + HASHTAG_LIST_PATH

    for attempt in (1, 2):
        try:
            response = client.post(url, json=body, headers=headers, timeout=_REQUEST_TIMEOUT)
        except httpx.HTTPError as exc:
            raise CreativeCenterUnavailable(
                f"Creative Center request failed at the transport layer: "
                f"{exc.__class__.__name__}: {exc}"
            ) from None

        if response.status_code not in (429, 403):
            return response

        retry_after = parse_retry_after(response.headers.get("Retry-After"))
        if conn is not None:
            log_event(
                conn,
                "research.rate_limited",
                status=response.status_code,
                retry_after=retry_after,
                attempt=attempt,
                body_excerpt=_excerpt(response.text),
            )
        logger.warning(
            "Creative Center throttled (HTTP %s, Retry-After=%s) on attempt %s",
            response.status_code,
            retry_after,
            attempt,
        )

        if attempt == 2:
            break
        if retry_after is None:
            # No delay signalled. Retrying immediately is how a throttle
            # becomes a retry storm, and this module has a whole day before it
            # is due to run again -- so it stops instead of guessing a number.
            break
        if retry_after > MAX_BACKOFF_SECONDS:
            raise CreativeCenterRateLimited(
                f"Creative Center asked for {retry_after:.0f}s of backoff, beyond "
                f"this job's {MAX_BACKOFF_SECONDS:.0f}s ceiling. Stopping so the "
                f"next daily run can try, rather than holding a process open.",
                retry_after=retry_after,
            )
        sleeper(retry_after)

    raise CreativeCenterRateLimited(
        f"Creative Center throttled this client (HTTP {response.status_code}) "
        f"and the retry did not clear it.",
        retry_after=parse_retry_after(response.headers.get("Retry-After")),
    )


def fetch_trending_hashtags(
    *,
    period_days: int = BASELINE_WINDOW_DAYS,
    country_code: str = "US",
    limit: int = 20,
    page: int = 1,
    industry_id: int | None = None,
    client: httpx.Client | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    conn: Any | None = None,
) -> tuple[list[TrendingHashtag], RawEnvelope]:
    """
    Fetch the anonymous trending-hashtag list. Returns (typed rows, raw envelope).

    The raw envelope comes back alongside the typed rows -- carrying the exact
    response TEXT, not just the parsed dict -- so the slow live test can write
    `tests/fixtures/research/creative_center/` VERBATIM. A fixture
    re-serialised from a parsed model would be a recording of this parser
    rather than of the surface, which is the failure WINDOWS #4 is the ledger
    entry for.

    `client` is injectable so tests drive it through `httpx.MockTransport` with
    the captured envelopes -- there is no test-mode branch anywhere in the
    production path, per the project's standing rule. `conn` is optional and
    only used to write rate-limit events; the fetch works without a database.
    """
    if period_days not in VALID_PERIOD_DAYS:
        raise ValueError(
            f"period_days must be one of {VALID_PERIOD_DAYS} (the surface's own "
            f"enum); got {period_days!r}. Other values are answered with an "
            f"empty list and StatusCode 0, i.e. a silent nothing."
        )

    if industry_id is not None and not isinstance(industry_id, int):
        # REFUSED HERE rather than sent, for `period_days`' reason one line up.
        # The surface answers a string with HTTP 400, which this module turns
        # into `CreativeCenterUnavailable` -- so a caller passing "25000000000"
        # would take the whole source down and read it as the surface being
        # unavailable. Measured 2026-09-16: `expected int, actual value:
        # 25000000000 (string)`.
        raise ValueError(
            f"industry_id must be an int; got {industry_id!r} "
            f"({type(industry_id).__name__}). The REQUEST field `industryID` "
            f"is an integer, unlike the RESPONSE field `industryIDs` whose "
            f"values are coerced to strings by this module's parser -- the "
            f"two are not the same value space."
        )

    body: dict[str, Any] = {
        "timeRange": period_days,
        "countryCode": country_code,
        "page": page,
        "limit": limit,
    }
    if industry_id is not None:
        body["industryID"] = industry_id

    owned = client is None
    http = client or httpx.Client(follow_redirects=True)
    try:
        response = _post(http, body, sleeper=sleeper, conn=conn)
    finally:
        if owned:
            http.close()

    if response.status_code >= 400:
        raise CreativeCenterUnavailable(
            f"Creative Center returned HTTP {response.status_code}. Body excerpt: "
            f"{_excerpt(response.text)}"
        )

    try:
        payload = response.json()
    except ValueError:
        raise CreativeCenterUnavailable(
            f"Creative Center returned non-JSON with HTTP {response.status_code}. "
            f"Body excerpt: {_excerpt(response.text)}"
        ) from None

    envelope = RawEnvelope(
        payload=payload,
        text=response.text,
        status_code=response.status_code,
        rate_limit_headers={
            k: v
            for k, v in response.headers.items()
            if "ratelimit" in k.lower() or k.lower() == "retry-after"
        },
    )
    return parse_hashtag_envelope(payload), envelope


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

PLATFORM = "tiktok"
KIND = "hashtag"

#: The Creative Center industry filter for THIS system's niche: mobile games.
#:
#: The request builder supports `industryID` (`[V]` -- read out of the trends
#: page's own bundle, see the module docstring), and an unfiltered snapshot
#: returns the three most popular hashtags on all of TikTok -- generic
#: entertainment noise a card-game asset can do nothing with. Filtering to the
#: Games industry is what makes the three-row anonymous ceiling worth having.
#:
#: VERIFIED LIVE 2026-09-16: 25000000000, and the TYPE was wrong.
#:
#: Two things were found by probing the surface, and the second is why setting
#: this constant as the old TODO described would have BROKEN the source rather
#: than filtered it.
#:
#: 1. `industryID` IS AN INT IN THE REQUEST. It was annotated `str` here and
#:    passed through to the JSON body as a string, which the surface refuses
#:    outright: `HTTP 400 {"code":"InvalidRequest","message":"... industryID:
#:    invalid request value, expected int, actual value: 25000000000
#:    (string)"}`. That 400 raises `CreativeCenterUnavailable`, so the one
#:    source that works today would have gone dark the moment anyone filled
#:    this in. The response field `industryIDs` IS a list of numbers -- the
#:    pydantic-coercion note above is about that field -- and the request field
#:    simply is not the same value space, which is exactly the trap of naming
#:    them almost the same thing.
#:
#: 2. THE ID WAS IDENTIFIED BY CONTENT, NEVER BY A LIST. Enumerating N * 1e9
#:    found fifteen live industries; 25000000000 returned `ocarinaoftime`,
#:    `marvelrivals`, `2k27`, `mw4`, `fpl` and `goplay` across four independent
#:    windows (7d/30d x US/GB). Its neighbours are unmistakably something else:
#:    20000000000 is apps (`hypic`, `capcutpioneer`, `chatgptprompts`) and
#:    22000000000 is fashion (`nyfw`, `ootdinspo`, `autumnfashion`). That
#:    cross-window agreement is the evidence, and it is the standard this
#:    comment previously demanded: a wrong id answers 200 with an empty list,
#:    so "the number looked plausible" proves nothing.
#:
#: PER-ASSET FROM THE RECORD, via `strategy.directives.research_industry_id_for`
#: reading each asset's `research_industry_id`. BUILT 2026-09-17 -- until then
#: this comment described that reader in the present tense and no such reader
#: existed anywhere, while `research_stage` called `snapshot_trends(conn)` with
#: no argument. So this constant WAS the per-asset value, for every asset. It
#: was invisible because both assets in the portfolio are mobile games, which
#: is precisely the shape of the bug that put gin rummy tactics in a word game
#: (6a9cf95) and gin rummy search terms in its research (b21360f).
#:
#: THE DEFAULT BELOW IS FOR DIRECT AND MANUAL CALLS ONLY. The production path
#: in `research_stage` passes `industry_id=` explicitly and records a named
#: skip when the asset declares none -- it never falls back to this value. A
#: tripwire test holds that call site to it. A non-game asset MUST declare its
#: own; ClickBid is not a game.
GAMES_INDUSTRY_ID: int | None = 25_000_000_000

#: THE INDUSTRY MAP, enumerated and identified BY CONTENT on 2026-09-17.
#:
#: Recorded because deriving it costs ~60 live calls and three sessions have now
#: needed one id from it. Every label below is read off what the id RETURNED
#: across independent windows (7d/US, 30d/US, 7d/GB) -- never from a published
#: list, because TikTok publishes none and a wrong id answers HTTP 200 with an
#: EMPTY LIST rather than an error. Ids not listed returned nothing at all.
#:
#:   10e9  Education           school, september2026
#:   11e9  Holidays / events   happylaborday, september112001
#:   12e9  Baby & maternity    babylist, babytime, newbornnights
#:   13e9  FINANCIAL SERVICES  interestrates, stocks, moneygoals, memecoins
#:   14e9  Beauty & personal   hygienetok, fallnails
#:   15e9  Consumer electronics iphone18promax, iphone18pro, apple
#:   16e9  Home appliances     bissell, sharkvacuum, cordlessvacuum
#:   17e9  News & travel       krakatau, 911memorial
#:   18e9  Home & living       pinkbedroom, fallhome, tiktokshopbacktoschoolsale
#:   19e9  Pets                chimpanzee, perrostiktok
#:   20e9  Apps & software     hypic, capcut, dynamicwallpaper, tiktoktutorial
#:   21e9  DIY / home improv.  toolupgrade, girlsbedroom
#:   22e9  Fashion             nyfw, fdoc
#:   23e9  Entertainment       dollyparton, haydenpanettiere, timcurry
#:   24e9  BUSINESS & CAREERS  linkedin, working9to5, businessowner, corporatelife
#:   25e9  Games               valorantclips, marvelrivals, 2k27
#:   27e9  Local events        mnstatefair
#:   28e9  Sports              chadpowers, marruecos
#:   29e9  Health & medical    erdoctor, hpv
#:
#: 23e9 is worth noting: `#dollyparton` and `#haydenpanettiere`, the two
#: hashtags b2f1606 was written to stop reaching a card game, are Entertainment.
#: An UNFILTERED request returns the most popular hashtags on all of TikTok,
#: which is why it looked like a random celebrity feed.
#:
#: THERE IS NO REWARDS, COUPONS, LOYALTY OR GPT INDUSTRY. Measured, not
#: assumed -- all 19 live ids are above. An asset in that category has no
#: correct value to declare, and the two that look closest are ACTIVE HAZARDS
#: rather than approximations:
#:
#:   * 13e9 Financial Services returns `memecoins`, `aistocks`, `moneygoals`.
#:     A rewards platform must NEVER be positioned as an investment or
#:     financial product -- it is a different and far worse ad-policy regime.
#:   * 24e9 Business & Careers returns `working9to5`, `businessowner`. A GPT
#:     platform must NEVER be positioned as employment or gig work; that is
#:     where FTC business-opportunity exposure begins.
#:
#: A trend feed is an INPUT TO STRATEGY. Pointing one of those at such an asset
#: would put the two framings most likely to cost it its ad accounts in front of
#: the CMO every week, labelled as evidence about its own market. The absence is
#: the correct state, and `research_industry_id_for` returning None produces a
#: named skip rather than a wrong feed.



def _existing_today(conn: Any, identifiers: Sequence[str]) -> set[str]:
    """
    Which of these identifiers already have a row for today (idempotency).

    One query for the whole batch rather than one per identifier: D-01's
    consequence list opens with "network latency per query -- batch reads, do
    not chatter per row", and a per-identifier existence check over the Session
    Pooler is exactly the chatter it warns about.
    """
    if not identifiers:
        return set()
    rows = conn.execute(
        "SELECT identifier FROM trend_signals "
        "WHERE platform = %s AND kind = %s AND identifier = ANY(%s) "
        "AND detected_at >= date_trunc('day', now())",
        (PLATFORM, KIND, list(identifiers)),
    ).fetchall()
    return {r[0] for r in rows}


def snapshot_trends(
    conn: Any,
    *,
    period_days: int = BASELINE_WINDOW_DAYS,
    country_code: str = "US",
    limit: int = 20,
    industry_id: int | None = GAMES_INDUSTRY_ID,
    client: httpx.Client | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    items: Sequence[TrendingHashtag] | None = None,
) -> SnapshotResult:
    """
    Fetch, stage, and persist one day's trending hashtags. Idempotent per day.

    `industry_id` narrows the feed to one Creative Center industry and
    defaults to `GAMES_INDUSTRY_ID`, verified live on 2026-09-16 (see that
    constant for how, and for the int-vs-str bug that would have made setting
    it break the source). Unfiltered, this endpoint returns the three most
    popular hashtags on all of TikTok -- which is how `#dollyparton` and
    `#haydenpanettiere` came to be filed as research findings for a card
    game.

    `items` short-circuits the fetch so tests can drive persistence from a
    captured envelope without HTTP. It is not a test-mode flag -- it is the
    seam that lets the same staging logic serve a future caller that already
    holds rows (a replayed snapshot, a backfill).

    Three outcomes are recorded rather than swallowed, and each has its own
    event category, because they fail in different directions and an operator
    reading the log needs to tell them apart:

    * `research.empty_ingest` -- the surface answered with an empty list. This
      is the `connectors/fakes/fake_research.py` hazard verbatim: "a scrape
      whose selectors broke returns 200 with nothing in it, and a caller that
      treats empty-as-normal silently stops learning". So it is loud.
    * `research.velocity_refused` -- one identifier could not be staged
      honestly. NO row is written for it. Writing a row with a NULL stage is
      not an option even if the column allowed it, because a downstream reader
      cannot distinguish "not yet staged" from "refused".
    * `research.trend_staged` -- a row was written, with the basis named.
    """
    result = SnapshotResult()

    if items is None:
        items, _raw = fetch_trending_hashtags(
            period_days=period_days,
            country_code=country_code,
            limit=limit,
            industry_id=industry_id,
            client=client,
            sleeper=sleeper,
            conn=conn,
        )
    result.fetched = len(items)

    if not items:
        result.empty = True
        log_event(
            conn,
            "research.empty_ingest",
            source="creative_center",
            platform=PLATFORM,
            kind=KIND,
            country_code=country_code,
            period_days=period_days,
            note=(
                "the surface answered successfully with zero trending hashtags; "
                "this is a data outcome, not an error, and it is logged because "
                "an ingest that quietly stops returning rows looks identical to "
                "a quiet week"
            ),
        )
        return result

    already = _existing_today(conn, [i.name for i in items])

    for item in items:
        if item.name in already:
            result.skipped_existing.append(item.name)
            continue

        series = item.daily_values
        try:
            ratio = velocity_from_daily_series(
                series, identifier=item.name, expected_days=period_days
            )
        except VelocityUnmeasurable as exc:
            result.refused.append((item.name, exc.reason))
            log_event(
                conn,
                "research.velocity_refused",
                platform=PLATFORM,
                kind=KIND,
                identifier=item.name,
                reason=exc.reason,
                detail=str(exc),
                series_length=len(series),
                expected_days=period_days,
            )
            continue

        stage = stage_for(ratio, series)
        row = conn.execute(
            "INSERT INTO trend_signals "
            "(platform, kind, identifier, uses_48h, uses_30d, velocity_ratio, stage) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (
                PLATFORM,
                KIND,
                item.name,
                # NULL, deliberately and always. See "Two quantities, and only
                # one of them is a count" in the module docstring: this surface
                # exposes no honest 48-hour count, and a column named for one
                # must not be filled with something else.
                None,
                item.publish_count if period_days == BASELINE_WINDOW_DAYS else None,
                ratio,
                stage,
            ),
        ).fetchone()
        result.written_ids.append(row[0])
        log_event(
            conn,
            "research.trend_staged",
            row_id=row[0],
            platform=PLATFORM,
            kind=KIND,
            identifier=item.name,
            stage=stage,
            velocity_ratio=ratio,
            basis="popularity_curve",
            basis_note=(
                "velocity from the source's normalised daily popularity index, "
                "not from a count delta -- the ratio is scale-invariant so the "
                "normalisation cancels; uses_48h is NULL because no honest "
                "48-hour count exists on this surface"
            ),
            period_days=period_days,
            rank=item.rank,
        )

    return result


def compute_velocity_for(item: TrendingHashtag, *, expected_days: int = BASELINE_WINDOW_DAYS) -> float:
    """Convenience wrapper kept next to the model it reads. Raises the same refusal."""
    return velocity_from_daily_series(
        item.daily_values, identifier=item.name, expected_days=expected_days
    )
