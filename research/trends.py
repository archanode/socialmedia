"""
Google Trends -- an UNDOCUMENTED endpoint, hand-rolled, optional, and dormant.

MAINTENANCE LIABILITY, STATED FIRST BECAUSE IT IS THE MOST IMPORTANT THING HERE
------------------------------------------------------------------------------
`trends.google.com/trends/api/...` is not a published API. Google documents no
contract for it, offers no versioning, and owes nobody notice before changing
it. **This module WILL break.** Not "may" -- the only open question is when.

`pytrends`, the library everyone reaches for, was ARCHIVED in April 2025. Read
that failure precisely, because the wrong reading leads straight back to the
same place: pytrends did not die because Google blocked it. It ROTTED. The
endpoint drifted, the wrapper stopped matching, and the maintainer stopped
chasing it. The official Trends API exists and is alpha-gated, so there is
currently no supported answer at all.

So this module is hand-rolled deliberately, against 04-RESEARCH's own
"Don't Hand-Roll" rule, and the exception is narrow: hand-roll only where no
supported client exists AND the result is allowed to be worthless. Both hold
here. `research/youtube.py` next door is the opposite case -- an official SDK
exists, so it is used.

THE CORRECT FAILURE MODE, AND IT IS NOT AN ERROR
------------------------------------------------
Every deviation raises `TrendsUnavailable` and **the caller proceeds without
corroboration**. That is the whole contract, and it is `CreditBalanceUnavailable`'s
shape (`generation/higgsfield_cli.py`) applied to a data source: "Trends says
interest is rising" and "we could not ask Trends" are different facts, and only
the first one is data. There is no partial parse, no cached fallback, no
best-effort shorter series -- because a silently-degraded trend reading is worse
than none: it looks like a measurement.

NOTHING DEPENDS ON THIS, STRUCTURALLY
-------------------------------------
Criterion 5's trend velocity is ALREADY delivered, from Creative Center's
`popularityCurve` (04-01, live and proven). Trends corroborates that and never
carries it. `tests/test_trends.py::test_nothing_imports_the_trends_module` scans
`research/`, `orchestrator/` and `worker_scraper/` by AST and fails on any
importer, with an allowlist that is empty and NAMED so 04-06's single optional
hook site has to be added on purpose. If this file were deleted tomorrow,
nothing else in the tree would stop compiling.

THE EGRESS GATE -- WHY THIS MODULE IS DORMANT UNTIL A PURCHASE
--------------------------------------------------------------
This module runs ORCHESTRATOR-SIDE (it is `httpx`, not a browser, so it is not
worker_scraper's business) but on the RESEARCH EGRESS, and that split is the
point. REQ-013 exists because IP clustering ties identities together. A block or
a rate-limit friction earned on this undocumented endpoint would land on this
machine's home address -- **the same address the publishing identity posts
from** -- and the revenue account would inherit a reputation hit earned by a
throwaway trend lookup.

So: no research proxy configured, no request. `TrendsEgressRefused` is raised
before a client is built, mirroring `worker_scraper/proxy.py`'s rule that an
unmeasurable egress is not an egress you take. There is no override parameter to
find later. Until `research_proxy_url` is stored, this module is inert -- which
is why it is safe to ship an undocumented-endpoint client at all.

THE VALUE IS AN INDEX, NOT A COUNT
----------------------------------
`timelineData[].value[0]` is Google's normalised interest index: the series
maximum is 100 and there is no unit. So, exactly as 04-01 concluded for
`popularityCurve`:

* `trend_signals.uses_48h` and `uses_30d` are written NULL, always. There is no
  count anywhere on this surface, and an index in a column named for a count is
  indistinguishable on sight from a real number.
* `velocity_ratio` IS computed from the series and that is legitimate, because
  the ratio is scale-invariant -- the normalisation constant cancels. See
  `research/velocity.py`'s docstring for the algebra.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import pathlib
from collections.abc import Mapping, Sequence
from typing import Any, Callable

import httpx
from pydantic import BaseModel, Field

from db.client import log_event
from research.identity import PROXY_URL_ENTRY
from research.velocity import (
    BASELINE_WINDOW_DAYS,
    VelocityUnmeasurable,
    stage_for,
    velocity_from_daily_series,
)

__all__ = [
    "BASE_URL",
    "DEFAULT_TIMEFRAME",
    "EXPLORE_PATH",
    "FIXTURE_DIR",
    "InterestPoint",
    "InterestSeries",
    "MULTILINE_PATH",
    "PROXY_KEY",
    "PROXY_URL_ENTRY",
    "TrendsEgressRefused",
    "TrendsUnavailable",
    "XSSI_PREFIXES",
    "fetch_interest",
    "snapshot_interest",
    "strip_xssi",
]

logger = logging.getLogger(__name__)

BASE_URL = "https://trends.google.com"
EXPLORE_PATH = "/trends/api/explore"
MULTILINE_PATH = "/trends/api/widgetdata/multiline"

#: The doc-derived fixtures. `[M]` -- see that directory's README for why they
#: cannot be captured here and are not claimed to be.
FIXTURE_DIR = (
    pathlib.Path(__file__).resolve().parents[1]
    / "tests"
    / "fixtures"
    / "research"
    / "google_trends"
)

#: The job-spec / config key carrying the proxy URL. Deliberately the SAME name
#: `worker_scraper/proxy.py` uses, so the orchestrator has one key to fill in
#: and the two egress-gated paths cannot drift apart on it.
PROXY_KEY = "proxy_url"

#: Google's XSSI guards, longest first so the `explore` prefix does not
#: shadow-match the `multiline` one. The two endpoints differ by exactly one
#: character (`)]}',` vs `)]}'`), which is the kind of detail a parser gets
#: wrong once and then works on half the flow.
XSSI_PREFIXES = (")]}',", ")]}'")

#: One month of daily points -- the baseline `research/velocity.py` claims.
#: Requesting three months and then using thirty of it would mean the stored
#: number's baseline and the number's LABEL disagreed, which is 04-01's
#: `baseline_window_incomplete` finding pointing the other way.
DEFAULT_TIMEFRAME = "today 1-m"

#: How much of an unexpected body reaches a message. Truncated per
#: `connectors/tiktok_oauth.py`'s `_scrub` discipline: a block page is HTML by
#: the hundred kilobyte, and an unbounded write into an unattended process's log
#: is its own incident regardless of the content.
BODY_EXCERPT_CHARS = 300

_REQUEST_TIMEOUT = httpx.Timeout(30.0, connect=15.0)

#: Sent because the endpoint is a same-origin XHR from the Trends page. Not to
#: disguise anything: a request shape the server has no handler for is how a
#: perfectly legal call earns a block.
_HEADERS = {
    "accept": "application/json, text/plain, */*",
    "accept-language": "en-US,en;q=0.9",
    "referer": f"{BASE_URL}/trends/explore",
    "user-agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
}


class TrendsUnavailable(RuntimeError):
    """
    Trends could not be read, for any reason.

    ONE type covering refused-egress, unreachable, throttled, framing-changed
    and unparseable, because the caller's correct response to every one of them
    is identical: proceed without corroboration and write no rows. A caller that
    needed to tell them apart would be a caller that DEPENDS on Trends, which
    nothing is allowed to be.
    """


class TrendsEgressRefused(TrendsUnavailable):
    """
    No research proxy is configured, so no request was made.

    A subclass rather than a flag, and a subclass of `TrendsUnavailable` rather
    than a sibling, for `research/identity.py`'s rule: a handler that already
    degrades on "unavailable" must not be able to miss "we refused to even try".
    The distinction exists for the operator's message, never for control flow.
    """


class InterestPoint(BaseModel):
    """
    One day of the normalised interest index. `value` is NOT a search count.
    """

    at: dt.datetime
    value: float


class InterestSeries(BaseModel):
    """A parsed interest-over-time series, with what was asked for."""

    keyword: str
    geo: str = ""
    timeframe: str = DEFAULT_TIMEFRAME
    points: list[InterestPoint] = Field(default_factory=list)

    @property
    def values(self) -> list[float]:
        """The series oldest-first, which is what velocity wants."""
        return [p.value for p in sorted(self.points, key=lambda p: p.at)]


# ---------------------------------------------------------------------------
# Framing
# ---------------------------------------------------------------------------


def _excerpt(text: str) -> str:
    if len(text) <= BODY_EXCERPT_CHARS:
        return text
    return text[:BODY_EXCERPT_CHARS] + f"... [{len(text)} chars total, truncated]"


def strip_xssi(text: str) -> str:
    """
    Remove Google's anti-JSON prefix, or refuse.

    REQUIRING the guard rather than tolerating its absence is deliberate. The
    guard is the cheapest available proof that what arrived is the JSON API
    talking rather than an HTML interstitial, a consent wall, or a block page --
    all of which are HTTP 200 and all of which `json.loads` would reject with a
    message about column 1 that says nothing about what actually happened.
    """
    for prefix in XSSI_PREFIXES:
        if text.startswith(prefix):
            return text[len(prefix) :]
    raise TrendsUnavailable(
        "the Trends response did not carry Google's XSSI guard, so this is not "
        "the JSON surface answering -- most likely an interstitial, a consent "
        f"wall or a block page. Body: {_excerpt(text)}"
    )


def _parse_json(text: str, *, what: str) -> Any:
    body = strip_xssi(text)
    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise TrendsUnavailable(
            f"the Trends {what} response carried the XSSI guard and then did not "
            f"parse as JSON ({exc}). Body: {_excerpt(body)}"
        ) from None


# ---------------------------------------------------------------------------
# The egress gate
# ---------------------------------------------------------------------------


def _read_proxy_secret() -> str | None:
    """
    The research proxy URL from the machine store, or None.

    Split into its own function so the production default path is testable
    without a store, and so there is exactly ONE place a fallback could ever be
    added -- which makes its absence checkable.
    """
    try:
        from ops.secrets import get_secret

        return get_secret(PROXY_URL_ENTRY)
    except Exception:  # pragma: no cover - the store is absent or unreadable
        # Unreadable is UNMEASURED, and unmeasured must never read as "fine".
        # Returning None sends the caller into the refusal below, which is the
        # fail-closed direction.
        return None


def require_research_egress(config: Mapping[str, Any] | None) -> str:
    """
    The proxy URL to route through, or refuse. There is no third outcome.

    Called BEFORE any client is built or any URL is assembled, so "no request
    was attempted" is true of the process and not merely of the happy path.
    """
    source = config if config is not None else {PROXY_KEY: _read_proxy_secret()}
    value = source.get(PROXY_KEY)
    if isinstance(value, str) and value.strip():
        return value.strip()

    raise TrendsEgressRefused(
        "refusing to query Google Trends with no research proxy configured "
        f"(secrets entry {PROXY_URL_ENTRY!r}). This is an UNDOCUMENTED endpoint "
        "with real block risk, and an unproxied request would make it from the "
        "same address the publishing identity posts from -- REQ-013's "
        "IP-clustering hazard, arriving through a side door. Store a proxy with "
        f"`python ops/store_secret.py {PROXY_URL_ENTRY}`. Nothing depends on "
        "Trends, so this refusal costs the caller a corroboration and nothing "
        "else."
    )


def _default_client_factory(proxy_url: str) -> httpx.Client:
    return httpx.Client(
        proxy=proxy_url, timeout=_REQUEST_TIMEOUT, headers=_HEADERS, follow_redirects=False
    )


# ---------------------------------------------------------------------------
# The two-step flow
# ---------------------------------------------------------------------------


def _get(client: httpx.Client, url: str, params: dict[str, str], *, what: str) -> str:
    try:
        response = client.get(url, params=params, headers=_HEADERS)
    except httpx.HTTPError as exc:
        raise TrendsUnavailable(
            f"the Trends {what} request failed at the transport: "
            f"{type(exc).__name__}: {exc}"
        ) from None
    if response.status_code != 200:
        raise TrendsUnavailable(
            f"the Trends {what} request returned HTTP {response.status_code}. "
            f"Body: {_excerpt(response.text)}"
        )
    return response.text


def _timeseries_widget(payload: Any) -> dict[str, Any]:
    widgets = payload.get("widgets") if isinstance(payload, dict) else None
    if not isinstance(widgets, list):
        raise TrendsUnavailable(
            "the Trends explore response carried no `widgets` array; the framing "
            f"has changed. Keys: {sorted(payload)[:20] if isinstance(payload, dict) else type(payload).__name__}"
        )
    for widget in widgets:
        if isinstance(widget, dict) and widget.get("id") == "TIMESERIES":
            if widget.get("token") and widget.get("request") is not None:
                return widget
            raise TrendsUnavailable(
                "the Trends TIMESERIES widget arrived without a token or a "
                "request; step 2 cannot be authorised and is not attempted"
            )
    raise TrendsUnavailable(
        "the Trends explore response contained no TIMESERIES widget "
        f"(saw ids: {[w.get('id') for w in widgets if isinstance(w, dict)]}). "
        "Refusing rather than guessing which widget was meant."
    )


def _timeline_points(payload: Any) -> list[InterestPoint]:
    default = payload.get("default") if isinstance(payload, dict) else None
    timeline = default.get("timelineData") if isinstance(default, dict) else None
    if not isinstance(timeline, list) or not timeline:
        raise TrendsUnavailable(
            "the Trends multiline response carried no `default.timelineData`, or "
            "carried an empty one. An empty series is NOT 'no interest' here -- "
            "it is indistinguishable from a framing change, and this module does "
            "not guess between them."
        )

    points: list[InterestPoint] = []
    for entry in timeline:
        if not isinstance(entry, dict):
            raise TrendsUnavailable("a Trends timeline entry was not an object")
        raw_values = entry.get("value")
        raw_time = entry.get("time")
        if not isinstance(raw_values, list) or not raw_values:
            raise TrendsUnavailable("a Trends timeline entry carried no `value`")
        try:
            at = dt.datetime.fromtimestamp(int(raw_time), tz=dt.timezone.utc)
            value = float(raw_values[0])
        except (TypeError, ValueError):
            raise TrendsUnavailable(
                f"a Trends timeline entry did not parse: time={raw_time!r} "
                f"value={raw_values[0]!r}"
            ) from None
        points.append(InterestPoint(at=at, value=value))
    return points


def fetch_interest(
    keyword: str,
    *,
    geo: str = "",
    timeframe: str = DEFAULT_TIMEFRAME,
    config: Mapping[str, Any] | None = None,
    client: httpx.Client | None = None,
    client_factory: Callable[[str], httpx.Client] | None = None,
) -> InterestSeries:
    """
    Interest over time for one keyword, or refuse.

    The egress gate runs FIRST -- before the client argument is even looked at --
    so an injected client cannot route around it. That ordering is the whole
    guarantee, and `tests/test_trends.py` asserts it against a recording
    transport rather than against the source.

    `client` is for tests. `client_factory` exists so a test can prove the
    configured proxy actually REACHES the transport: a gate that checks for a
    proxy and then builds an unproxied client would satisfy every other test
    here while doing precisely the thing they exist to prevent.
    """
    proxy_url = require_research_egress(config)

    owned = False
    if client is None:
        factory = client_factory or _default_client_factory
        client = factory(proxy_url)
        owned = True

    try:
        explore_request = {
            "comparisonItem": [{"keyword": keyword, "geo": geo, "time": timeframe}],
            "category": 0,
            "property": "",
        }
        explore_text = _get(
            client,
            BASE_URL + EXPLORE_PATH,
            {
                "hl": "en-US",
                "tz": "0",
                "req": json.dumps(explore_request, separators=(",", ":")),
            },
            what="explore",
        )
        widget = _timeseries_widget(_parse_json(explore_text, what="explore"))

        multiline_text = _get(
            client,
            BASE_URL + MULTILINE_PATH,
            {
                "hl": "en-US",
                "tz": "0",
                "req": json.dumps(widget["request"], separators=(",", ":")),
                "token": str(widget["token"]),
            },
            what="multiline",
        )
        points = _timeline_points(_parse_json(multiline_text, what="multiline"))
    finally:
        if owned:
            client.close()

    return InterestSeries(
        keyword=keyword, geo=geo, timeframe=timeframe, points=points
    )


# ---------------------------------------------------------------------------
# Staging a row
# ---------------------------------------------------------------------------


def snapshot_interest(
    conn: Any,
    keyword: str,
    *,
    geo: str = "",
    timeframe: str = DEFAULT_TIMEFRAME,
    config: Mapping[str, Any] | None = None,
    client: httpx.Client | None = None,
    client_factory: Callable[[str], httpx.Client] | None = None,
) -> list[int]:
    """
    Fetch, stage and write one `trend_signals` row. Returns the row ids written.

    Returns `[]` and logs `research.trends_refused` when the series cannot be
    staged -- a refusal, not an error, and NOT a row with a fabricated number in
    it. `TrendsUnavailable` still propagates: "we could not read Trends" is the
    caller's business, while "we read it and it is unmeasurable" is a real
    answer about the keyword.
    """
    series = fetch_interest(
        keyword,
        geo=geo,
        timeframe=timeframe,
        config=config,
        client=client,
        client_factory=client_factory,
    )

    values = _trailing_baseline(series.values)
    try:
        ratio = velocity_from_daily_series(
            values, identifier=keyword, expected_days=BASELINE_WINDOW_DAYS
        )
    except VelocityUnmeasurable as exc:
        log_event(
            conn,
            "research.trends_refused",
            keyword=keyword,
            geo=geo,
            timeframe=timeframe,
            reason=exc.reason,
            series_length=len(values),
        )
        return []

    stage = stage_for(ratio, values)
    row = conn.execute(
        "INSERT INTO trend_signals "
        "(platform, kind, identifier, uses_48h, uses_30d, velocity_ratio, stage) "
        # uses_48h and uses_30d are NULL, deliberately and always: this surface
        # reports a normalised index and no count of any kind. See the module
        # docstring; 04-01 made the identical call for popularityCurve.
        "VALUES ('google', 'topic', %s, NULL, NULL, %s, %s) RETURNING id",
        (keyword, ratio, stage),
    ).fetchone()

    log_event(
        conn,
        "research.trend_staged",
        source="google_trends",
        keyword=keyword,
        row_id=row[0],
        velocity_ratio=ratio,
        stage=stage,
        basis="normalised_interest_index",
        series_length=len(values),
    )
    return [row[0]]


def _trailing_baseline(values: Sequence[float]) -> list[float]:
    """
    The last `BASELINE_WINDOW_DAYS` points, and no more.

    Trimming rather than passing the whole series is what keeps the stored
    number's baseline and its LABEL in agreement: `velocity_ratio` is defined
    against a 30-day baseline, so handing it 90 days would produce a number
    whose claim nobody could reconstruct from the row. A series SHORTER than the
    window is not trimmed up -- it falls through to
    `VelocityUnmeasurable('baseline_window_incomplete')`, because a shorter
    series is a different baseline rather than a noisier one (04-01).
    """
    return list(values[-BASELINE_WINDOW_DAYS:])
