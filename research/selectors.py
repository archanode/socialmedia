"""
REQ-017's deterministic half: run a stored selector, and say precisely what went
wrong when it stops working.

Why the selector runs here and not in the worker
-------------------------------------------------
04-RESEARCH's Architectural Responsibility Map puts deterministic selector
execution INSIDE `worker_scraper/`. Plan 04-04 supersedes that deliberately: the
worker fetches and returns raw HTML, and `extract()` runs orchestrator-side.

The reason is the heal path. A heal candidate MUST be re-run against the page
that triggered the failure and validated by the schema that flagged it, and both
the model call and the database live orchestrator-side -- so heal-time
re-extraction runs here no matter what. Running first extraction in the worker
too would mean TWO copies of selector execution across a process boundary,
which would drift, and the drift would show up as "the heal validated but the
worker still returns nothing". One code path, used twice.

The worker's privilege set is unchanged either way: it still holds no database
connection, no model key and no publishing token (REQ-013). It fetches bytes.
Nothing in this module imports psycopg or a browser driver at file scope, and a
test asserts that, because this module sits on the boundary.

The failure taxonomy, which is the whole point
-----------------------------------------------
Criterion 2 requires that "a malformed-but-non-empty response also triggers heal
rather than being ingested". That is only checkable if "malformed" has a
machine-applicable definition. Here it has exactly one -- the extracted records
failed the page template's Pydantic schema:

    OK                          every record validated. Ingest.
    EMPTY / no_nodes            the selector matched nothing at all.
    EMPTY / no_records          it matched a container holding no items.
    MALFORMED / schema_violation   records were produced and at least one
                                   failed the schema. THE literal criterion-2
                                   case, and the reason the schema is strict.
    MALFORMED / unshapeable        it matched non-empty content the template's
                                   accessor could read no records out of.
    MALFORMED / in_band_refusal    the content is a platform refusal that
                                   arrived inside a 200.

Every non-OK outcome routes to heal. None of them is ever ingested. The
distinction between them is not decoration: `no_records` may be an account that
posted nothing, `no_nodes` is a selector that stopped matching, and
`in_band_refusal` is a target that will refuse a healed selector exactly as
happily as the old one -- three different things for an operator to do.

`in_band_refusal` is the one a status-code check cannot see, and 04-01 MEASURED
it on TikTok: HTTP 200 carrying `{"code":40101,"msg":"no permission"}`. A
scraper that reads that as "no posts this week" ingests an empty week forever,
raises nothing, and the operator reads the digest as fact. It is classified
MALFORMED rather than EMPTY for that reason: heal will fail on it, and a failed
heal is a dead letter and a page, which is the outcome that gets it noticed.

Nothing here decides what to do about any of it. `research/scrape_ingest.py`
routes; `research/selector_heal.py` repairs. This module only observes.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import enum
import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, ValidationError, field_validator

__all__ = [
    "CompetitorPostExtract",
    "DEFAULT_SELECTORS",
    "ExtractionOutcome",
    "FacebookPagePostExtract",
    "MalformedReason",
    "OutcomeKind",
    "PageTemplate",
    "SelectorNotExecutable",
    "SelectorNotStored",
    "StoredSelector",
    "TEMPLATES",
    "extract",
    "in_band_refusal",
    "load_selector",
    "normalize_count",
    "persist_selector",
    "seed_default_selectors",
]

#: How much of a matched node's content travels with a failed outcome. The heal
#: prompt needs enough to describe the page and the event log needs enough to
#: diagnose it; neither needs a megabyte of minified JSON, and an unbounded
#: excerpt is an unbounded prompt, which is an unbounded bill.
RAW_EXCERPT_CHARS = 600

#: Selector kinds this module can actually execute. Mirrored by the CHECK
#: constraint in db/migrations/007_selector_store.sql, so a third value cannot
#: be persisted and then silently never run.
SELECTOR_KINDS = ("css", "xpath")


# ---------------------------------------------------------------------------
# Outcomes
# ---------------------------------------------------------------------------


class OutcomeKind(enum.Enum):
    OK = "ok"
    EMPTY = "empty"
    MALFORMED = "malformed"


class MalformedReason(enum.StrEnum):
    """
    Why a non-empty extraction is not ingestible.

    `StrEnum` so an event detail, a JSONB column and an `==` against a plain
    string all agree without a conversion nobody would remember to write.
    """

    SCHEMA_VIOLATION = "schema_violation"
    UNSHAPEABLE = "unshapeable"
    IN_BAND_REFUSAL = "in_band_refusal"


class EmptyReason(enum.StrEnum):
    NO_NODES = "no_nodes"
    NO_RECORDS = "no_records"


@dataclasses.dataclass(frozen=True)
class ExtractionOutcome:
    """
    What one selector run produced. A tagged union, not a nullable list.

    A function returning `list[Row]` says "empty" and "the page refused" with
    the same value, and every caller then invents its own way of telling them
    apart -- which is how the two eventually stop being told apart at all.

    `raw` and `error` are carried on the failure paths because they are what the
    heal prompt describes and what the event log records. An outcome that threw
    the evidence away would force heal to re-fetch the page it already has, over
    the proxy, at cost, and against a page that may have changed in between --
    at which point the candidate is being validated against different bytes from
    the ones that failed, and criterion 2's "the SAME page" is quietly untrue.
    """

    kind: OutcomeKind
    reason: str
    matched_nodes: int
    rows: tuple[BaseModel, ...] = ()
    raw: tuple[Any, ...] = ()
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.kind is OutcomeKind.OK

    @property
    def needs_heal(self) -> bool:
        """Every non-OK outcome. There is no third answer and no soft pass."""
        return self.kind is not OutcomeKind.OK


class SelectorNotExecutable(ValueError):
    """
    The selector is not a runnable CSS/XPath expression.

    Distinct from a MALFORMED outcome on purpose: a malformed outcome means the
    page changed, and this means the selector is not a selector. Heal candidates
    can never reach here -- `research/selector_heal.py` grammar-checks and
    compiles them before execution -- so this firing means a stored or seeded
    selector is broken, which is a defect and not an operating condition.
    """


class _Unshapeable(Exception):
    """Internal: the accessor could not read records out of matched content."""


class _InBandRefusal(Exception):
    """Internal: the matched content is a platform refusal carried in a 200."""


# ---------------------------------------------------------------------------
# The schema. It IS the definition of "malformed".
# ---------------------------------------------------------------------------


class CompetitorPostExtract(BaseModel):
    """
    What a successful extraction of one competitor post must look like.

    `strict=True` is load-bearing and not a style choice. Without it Pydantic
    coerces `"1200000"` into `1200000`, and the entire malformed taxonomy
    collapses: a selector that drifted onto a display string would validate,
    be ingested, and become a median denominator. Strict mode is what makes a
    type change a detectable event.

    `extra="forbid"` for the mirror-image reason. A page whose payload grew a
    field is a shape change, and a shape change is exactly what heal exists to
    notice; silently ignoring unknown keys is how a rewritten payload goes on
    looking fine while the fields we read stop meaning what they meant.
    """

    model_config = ConfigDict(strict=True, extra="forbid")

    #: Stored, and never fetched. T-04-15: nothing in this phase derives a
    #: follow-up request from a scraped value. This is an identifier for
    #: idempotency on (competitor_id, url) and a link for the operator's digest.
    url: str = Field(min_length=1)

    #: PositiveInt, so a zero is a failure rather than a datum. A selector that
    #: drifted onto a hidden or absent count produces 0 or None, and both are
    #: the absence of a measurement, not a measurement of zero.
    views: PositiveInt

    caption: str = Field(min_length=1)

    posted_at_iso: str = Field(min_length=1)

    @field_validator("posted_at_iso")
    @classmethod
    def _must_parse(cls, value: str) -> str:
        """
        A string that is present is not a date. `min_length=1` alone would admit
        "Yesterday", "3d ago" and "" + a space -- all of which a drifted
        selector produces and none of which a window query can compare.
        """
        try:
            dt.datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"posted_at_iso is not an ISO timestamp: {value!r}") from exc
        return value

    @field_validator("url")
    @classmethod
    def _must_be_https(cls, value: str) -> str:
        if not value.startswith("https://"):
            raise ValueError(f"url is not an https URL: {value!r}")
        return value


class FacebookPagePostExtract(CompetitorPostExtract):
    """
    One public Facebook Page post. `CompetitorPostExtract` with an OPTIONAL
    view count, and the option is the honest part.

    Facebook shows a public play count on VIDEO posts and no view-like number
    at all on photo/status posts -- what those show publicly is reactions,
    which are a DIFFERENT UNIT. Writing a reaction count into `views` would be
    the wrong-unit laundering `research/scoring.py`'s `VIEW_KEY` comment names
    ("a RIGHT guess for the wrong unit reads as views and is not"), so this
    schema refuses to: `views` carries a genuine play count when the page
    surfaced one and is absent otherwise.

    The scoring consequence is accepted and stated rather than hidden:
    `read_views` skips a views-less post (logged `research.views_unusable`),
    so the Facebook partition's outlier medians rest on video posts only, and
    a page that posts no video contributes patterns and captions -- the tagging
    lane -- but no outlier scores. That is a smaller loss than a score built
    on a number that is not views.
    """

    views: PositiveInt | None = None


# ---------------------------------------------------------------------------
# Display-count normalisation
# ---------------------------------------------------------------------------

_COUNT_SUFFIXES = {"": 1, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000}
_COUNT_RE = re.compile(r"^(\d+(?:\.\d+)?)([KMB]?)$")


def normalize_count(value: Any) -> Any:
    """
    Turn a platform's display count into an integer, or leave it exactly alone.

    THE PASS-THROUGH IS THE DESIGN. An unparseable value comes back UNCHANGED so
    that `CompetitorPostExtract` rejects the record and the outcome is
    `malformed`. The tempting alternative -- return 0, or None, for anything
    unrecognised -- writes a measured-looking number into a median denominator
    for a count that was never read. A zero reads as a measurement; a hidden
    count is the absence of one. Same distinction 04-03 made for the unmeasured
    leg of `EgressProof` and 03-06 for `CreditBalanceRefusal.balance`.

    It also refuses to round a count into existence: `"1.2345K"` is 1234.5, not
    a number of views, so it passes through rather than becoming 1234.

    WHAT THE OUTPUT IS, HONESTLY: `"1.2M"` becomes 1_200_000, and the real value
    is some number in [1.15M, 1.25M). The integer is a DISPLAY APPROXIMATION,
    not a measurement, and it is only ever used where the platform gave us
    nothing better. Where an integer count is available -- TikTok's rehydration
    container carries `playCount` as an int -- the template deliberately has NO
    normalizer, so a display string there is a genuine shape change and gets
    treated as one instead of being laundered into a plausible number.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if not isinstance(value, str):
        return value

    cleaned = value.strip().replace(",", "").replace(" ", "").replace(" ", "")
    match = _COUNT_RE.match(cleaned.upper())
    if match is None:
        return value

    number, suffix = match.groups()
    try:
        scaled = Decimal(number) * _COUNT_SUFFIXES[suffix]
    except (InvalidOperation, KeyError):
        return value
    if scaled != scaled.to_integral_value():
        return value
    return int(scaled)


# ---------------------------------------------------------------------------
# In-band refusals: a 200 that says no
# ---------------------------------------------------------------------------


def in_band_refusal(payload: Any) -> str | None:
    """
    Describe the refusal this payload carries, or `None` if it carries none.

    The shapes are the ones this project has actually seen or that its own
    sources document, not an imagined catalogue:

    * `{"code": <nonzero>, "msg": ...}` -- MEASURED by 04-01 against TikTok's
      retired Creative Radar endpoint, arriving with HTTP 200.
      `research/creative_center.py` refuses on the identical shape in the API
      lane; this is the same check moved into the scrape lane.
    * `{"status": "fail", "message": ...}` -- the Instagram/Meta web surfaces'
      in-band error envelope `[M]`.
    * `{"errors": [...]}` -- the GraphQL convention, which the doc_id surface
      is `[M]` reported to use.
    * `BaseResp.StatusCode` -- TikTok's other in-band error channel, also from
      04-01's captures.

    Two edges are where a naive check inverts the meaning, and both are tested:
    `code: 0` is SUCCESS, and an `errors` list that is present and EMPTY is not
    an error. `if "code" in payload` would refuse every good response.
    """
    if not isinstance(payload, Mapping):
        return None

    code = payload.get("code")
    if code is not None and code != 0:
        return f"in-band refusal: code={code!r} msg={payload.get('msg')!r}"

    status = payload.get("status")
    if isinstance(status, str) and status.lower() in {"fail", "failed", "error"}:
        return f"in-band refusal: status={status!r} message={payload.get('message')!r}"

    errors = payload.get("errors")
    if isinstance(errors, list) and errors:
        return f"in-band refusal: errors={errors[:2]!r}"

    base = payload.get("BaseResp")
    if isinstance(base, Mapping) and base.get("StatusCode") not in (0, None):
        return (
            f"in-band refusal: BaseResp.StatusCode={base.get('StatusCode')!r} "
            f"StatusMessage={base.get('StatusMessage')!r}"
        )

    return None


# ---------------------------------------------------------------------------
# Nodes: one shape over two parsers
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class MatchedNode:
    """
    One matched element, independent of which parser found it.

    bs4 Tags and lxml Elements have incompatible APIs, and a template accessor
    written against one silently stops working when a heal returns a selector of
    the other kind -- which is a thing heal is explicitly allowed to do, since
    `SelectorFix` carries its own `selector_kind`. Normalising here means an
    accessor is written once and a css->xpath heal is a non-event.
    """

    text: str
    attrs: Mapping[str, str]

    def attr(self, name: str) -> str | None:
        return self.attrs.get(name)


def _match_css(html: str, selector: str) -> list[MatchedNode]:
    from bs4 import BeautifulSoup  # local: keeps the module import cheap
    from soupsieve import SelectorSyntaxError

    soup = BeautifulSoup(html, "lxml")
    try:
        found = soup.select(selector)
    except SelectorSyntaxError as exc:
        raise SelectorNotExecutable(f"not a CSS selector: {selector!r} ({exc})") from exc
    return [
        MatchedNode(
            text=node.get_text(),
            attrs={k: " ".join(v) if isinstance(v, list) else str(v)
                   for k, v in node.attrs.items()},
        )
        for node in found
    ]


def _match_xpath(html: str, selector: str) -> list[MatchedNode]:
    from lxml import etree, html as lxml_html

    try:
        compiled = etree.XPath(selector)
    except etree.XPathSyntaxError as exc:
        raise SelectorNotExecutable(f"not an XPath expression: {selector!r} ({exc})") from exc

    tree = lxml_html.fromstring(html)
    try:
        found = compiled(tree)
    except etree.XPathEvalError as exc:
        raise SelectorNotExecutable(f"XPath did not evaluate: {selector!r} ({exc})") from exc

    if not isinstance(found, list):
        # A string() or count() expression. Not a node set, so not something an
        # accessor can read records out of -- one node carrying the value.
        found = [found]

    nodes: list[MatchedNode] = []
    for item in found:
        if hasattr(item, "text_content"):
            nodes.append(
                MatchedNode(text=item.text_content(), attrs=dict(item.attrib))
            )
        else:
            nodes.append(MatchedNode(text=str(item), attrs={}))
    return nodes


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------

Accessor = Callable[[Sequence[MatchedNode]], list[dict[str, Any]]]


@dataclasses.dataclass(frozen=True)
class PageTemplate:
    """
    One page shape: what to validate against, and how to read records out of
    whatever the selector matched.

    The SELECTOR is not here -- it lives in `selector_store`, because it changes
    by itself every 2-4 weeks `[V]` and a constant would make every rotation a
    deploy. Everything in this dataclass is stable across a selector rotation:
    the payload's internal field names move far more slowly than the container
    they arrive in.
    """

    template_id: str
    platform: str
    schema: type[BaseModel]
    accessor: Accessor
    #: Applied to the `views` field of every raw record before validation, or
    #: `None` where the platform gives an integer. `None` is the deliberate
    #: choice, not the unset default -- see `normalize_count`.
    count_normalizer: Callable[[Any], Any] | None
    #: The fixture in tests/fixtures/research/pages/ that documents this page
    #: shape. Named here so a test can prove the seeded selector actually works
    #: against it rather than shipping a store that is broken on arrival.
    happy_fixture: str


def _json_from(node: MatchedNode) -> Any:
    text = node.text.strip()
    if not text:
        raise _Unshapeable("matched node carried no text")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise _Unshapeable(f"matched content is not JSON: {exc}") from exc


def _first_dict_list(payload: Any, depth: int = 0) -> list[dict[str, Any]] | None:
    """
    The first list-of-dicts within a few levels of the payload root.

    This is the LENIENT read, and it exists to make a drifted selector's output
    VISIBLE rather than absent. When a selector widens onto a neighbouring
    JSON block -- a `ld+json` BreadcrumbList, say, which real TikTok profile
    pages carry next to the rehydration container -- the payload parses, holds a
    genuine list of genuine dicts, and none of them are posts. Reading records
    out of them through the template's field map produces rows of Nones, the
    schema rejects them, and the outcome is `schema_violation` carrying the raw.

    The alternative -- returning nothing when the documented path is absent --
    would classify that as EMPTY, which reads as "the account posted nothing"
    and is the exact silent-garbage direction REQ-017 is written against.

    Depth-bounded because an unbounded walk over a hostile page's JSON is a
    denial-of-service on our own orchestrator.
    """
    if depth > 3:
        return None
    if isinstance(payload, list):
        dicts = [item for item in payload if isinstance(item, dict)]
        return dicts or None
    if isinstance(payload, Mapping):
        for value in payload.values():
            found = _first_dict_list(value, depth + 1)
            if found:
                return found
    return None


def _epoch_to_iso(value: Any) -> Any:
    """
    Epoch seconds to an ISO string, or the value untouched.

    Untouched, not None, for `normalize_count`'s reason: an unrecognised value
    must reach the schema so the schema can reject it. Swallowing it here would
    turn a shape change into a missing field, and a missing field into a
    validation error that names the wrong cause.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        return value
    try:
        return dt.datetime.fromtimestamp(value, dt.UTC).isoformat()
    except (OverflowError, OSError, ValueError):
        return value


def _tiktok_profile_records(nodes: Sequence[MatchedNode]) -> list[dict[str, Any]]:
    """
    Read posts out of TikTok's rehydration container.

    `[M]` throughout: the container name, the `__DEFAULT_SCOPE__` key, and the
    `itemList` / `stats.playCount` / `desc` / `createTime` field names are all
    vendor-blog and community sourced (SPIKE-003), never captured live from this
    machine, because live scraping is gated on a proxy nobody has bought.

    Every read is a `.get`. Nothing here raises on a missing field -- the field
    arrives as `None`, and `CompetitorPostExtract` is what refuses it. That is
    deliberate: an accessor that raised on a missing key would report
    `unshapeable` for a page that is merely one field different, and the
    operator would be told the accessor broke rather than the schema noticed.
    """
    records: list[dict[str, Any]] = []
    for node in nodes:
        payload = _json_from(node)
        refusal = in_band_refusal(payload)
        if refusal is not None:
            raise _InBandRefusal(refusal)

        scope = payload.get("__DEFAULT_SCOPE__") if isinstance(payload, Mapping) else None
        detail = scope.get("webapp.user-detail") if isinstance(scope, Mapping) else None

        handle = None
        if isinstance(detail, Mapping):
            user_info = detail.get("userInfo")
            if isinstance(user_info, Mapping):
                user = user_info.get("user")
                if isinstance(user, Mapping):
                    handle = user.get("uniqueId")

        items = detail.get("itemList") if isinstance(detail, Mapping) else None
        if not isinstance(items, list):
            items = _first_dict_list(payload) or []

        for item in items:
            if not isinstance(item, Mapping):
                continue
            stats = item.get("stats")
            post_id = item.get("id")
            records.append(
                {
                    "url": (
                        f"https://www.tiktok.com/@{handle}/video/{post_id}"
                        if handle and post_id
                        else None
                    ),
                    "views": stats.get("playCount") if isinstance(stats, Mapping) else None,
                    "caption": item.get("desc"),
                    "posted_at_iso": _epoch_to_iso(item.get("createTime")),
                }
            )
    return records


def _instagram_post_records(nodes: Sequence[MatchedNode]) -> list[dict[str, Any]]:
    """
    Read one post out of the logged-out GraphQL `doc_id` payload.

    `[M]`, same provenance caveat as the TikTok accessor. `video_view_count`
    arrives as a DISPLAY STRING on this surface, which is why this template
    carries `normalize_count` and the TikTok one does not.
    """
    records: list[dict[str, Any]] = []
    for node in nodes:
        payload = _json_from(node)
        refusal = in_band_refusal(payload)
        if refusal is not None:
            raise _InBandRefusal(refusal)

        data = payload.get("data") if isinstance(payload, Mapping) else None
        media = data.get("xdt_shortcode_media") if isinstance(data, Mapping) else None
        candidates: Iterable[Any]
        if isinstance(media, Mapping):
            candidates = [media]
        else:
            candidates = _first_dict_list(payload) or []

        for item in candidates:
            if not isinstance(item, Mapping):
                continue
            shortcode = item.get("shortcode")
            caption_edges = None
            caption_block = item.get("edge_media_to_caption")
            if isinstance(caption_block, Mapping):
                caption_edges = caption_block.get("edges")
            caption = None
            if isinstance(caption_edges, list) and caption_edges:
                first = caption_edges[0]
                if isinstance(first, Mapping) and isinstance(first.get("node"), Mapping):
                    caption = first["node"].get("text")
            records.append(
                {
                    "url": (
                        f"https://www.instagram.com/p/{shortcode}/" if shortcode else None
                    ),
                    "views": item.get("video_view_count"),
                    "caption": caption,
                    "posted_at_iso": _epoch_to_iso(item.get("taken_at_timestamp")),
                }
            )
    return records


#: How deep `_facebook_story_dicts` walks a payload, and how many stories one
#: page may yield. Facebook's script payloads nest far deeper than TikTok's
#: rehydration container (measured on community captures at 8-12 levels), so
#: `_first_dict_list`'s depth of 3 cannot reach them -- but an unbounded walk
#: over a hostile page's JSON is a denial-of-service on our own orchestrator,
#: so both bounds exist and both are constants a reader can find.
_FB_WALK_MAX_DEPTH = 16
_FB_MAX_STORIES_PER_PAGE = 50


def _facebook_story_dicts(payload: Any, depth: int = 0) -> list[Mapping[str, Any]]:
    """
    Every story-shaped mapping in the payload, depth-bounded.

    "Story-shaped" means it carries a `creation_time` -- the one field every
    documented variant of the surface agrees on `[M]` -- plus at least one of
    the text/link fields the record builder reads. Collecting by SHAPE rather
    than by path is deliberate: the container paths around these objects are
    exactly what Facebook rotates, while the story object's own field names
    move far more slowly (the same container-versus-contents observation the
    module docstring makes for the other two platforms).
    """
    if depth > _FB_WALK_MAX_DEPTH:
        return []
    found: list[Mapping[str, Any]] = []
    if isinstance(payload, Mapping):
        if "creation_time" in payload and (
            "message" in payload or "wwwURL" in payload or "url" in payload
        ):
            found.append(payload)
        for value in payload.values():
            found.extend(_facebook_story_dicts(value, depth + 1))
    elif isinstance(payload, list):
        for item in payload:
            found.extend(_facebook_story_dicts(item, depth + 1))
    return found[:_FB_MAX_STORIES_PER_PAGE]


def _facebook_page_records(nodes: Sequence[MatchedNode]) -> list[dict[str, Any]]:
    """
    Read posts out of a public Page's embedded JSON script blocks.

    `[M]` throughout, worn openly: the `data-sjs` script blocks, the story
    fields (`wwwURL` / `url`, `message.text`, `creation_time`, `play_count`)
    are community-documented shapes for the logged-out mobile surface, never
    captured live from this machine -- live fetching is gated on the proxy
    nobody has bought. The committed fixture documents the shape this accessor
    is built against; REQ-017's heal path owns the live drift, which is the
    same posture the other two templates ship under.

    TWO deliberate asymmetries with the sibling accessors:

    * A matched node that is NOT JSON is SKIPPED, not `unshapeable`. The
      seeded selector matches every `data-sjs` script on the page, most of
      which are config blobs; on this surface "some matched nodes carry no
      stories" is the documented normal case, not drift. Drift shows up as
      ZERO nodes carrying stories, which returns no records and classifies
      EMPTY/no_records -- still routed to heal, still never ingested.
    * A story with no message TEXT is skipped rather than emitted for the
      schema to refuse. A caption-less photo post is a routine Facebook shape;
      emitting it would make every real page `schema_violation` and burn a
      heal on a page that is not broken. The skip is a shape decision made
      here, in one narrated place -- the schema still refuses every emitted
      record that is missing or malformed in any OTHER way.

    `views` is a genuine play count or absent -- see `FacebookPagePostExtract`
    for why a reaction count must never stand in for it.
    """
    records: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for node in nodes:
        text = node.text.strip()
        if not text:
            continue
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            continue  # a config blob, not the payload -- see the docstring
        refusal = in_band_refusal(payload)
        if refusal is not None:
            raise _InBandRefusal(refusal)

        for story in _facebook_story_dicts(payload):
            url = story.get("wwwURL") or story.get("url")
            if not isinstance(url, str) or url in seen_urls:
                continue

            message = story.get("message")
            if isinstance(message, Mapping):
                caption = message.get("text")
            elif isinstance(message, str):
                caption = message
            else:
                caption = None
            if not isinstance(caption, str) or not caption.strip():
                continue  # caption-less photo/status post: routine, untaggable

            views = None
            for key in ("play_count", "video_view_count"):
                candidate = story.get(key)
                if isinstance(candidate, int) and not isinstance(candidate, bool):
                    views = candidate
                    break

            seen_urls.add(url)
            records.append(
                {
                    "url": url,
                    "views": views,
                    "caption": caption,
                    "posted_at_iso": _epoch_to_iso(story.get("creation_time")),
                }
            )
    return records


TEMPLATES: dict[str, PageTemplate] = {
    "tiktok-profile": PageTemplate(
        template_id="tiktok-profile",
        platform="tiktok",
        schema=CompetitorPostExtract,
        accessor=_tiktok_profile_records,
        count_normalizer=None,  # the container carries integers; see normalize_count
        happy_fixture="tiktok_profile_ok.html",
    ),
    "instagram-post": PageTemplate(
        template_id="instagram-post",
        platform="instagram",
        schema=CompetitorPostExtract,
        accessor=_instagram_post_records,
        count_normalizer=normalize_count,  # the surface carries display strings
        happy_fixture="instagram_post_ok.html",
    ),
    "facebook-page": PageTemplate(
        template_id="facebook-page",
        platform="facebook",
        schema=FacebookPagePostExtract,
        accessor=_facebook_page_records,
        # No normalizer: the documented play_count is an integer, so a display
        # string arriving there is a genuine shape change -- normalize_count's
        # own reasoning for the TikTok template.
        count_normalizer=None,
        happy_fixture="facebook_page_ok.html",
    ),
}


# ---------------------------------------------------------------------------
# extract
# ---------------------------------------------------------------------------


def _excerpt(value: Any) -> Any:
    if isinstance(value, str) and len(value) > RAW_EXCERPT_CHARS:
        return value[:RAW_EXCERPT_CHARS] + f"... [+{len(value) - RAW_EXCERPT_CHARS} chars]"
    return value


def extract(
    html: str,
    selector: str,
    kind: str,
    *,
    template: PageTemplate,
) -> ExtractionOutcome:
    """
    Run one selector over one page and classify what came back.

    Never raises for a page problem -- a page problem is a RETURN VALUE, because
    the caller's job is to route it to heal and an exception would make "the
    page changed" indistinguishable from "the code is broken". The one thing it
    does raise for is a selector that is not a selector
    (`SelectorNotExecutable`), which is a defect.

    Called twice per heal: once on the original selector, which produced the
    failure, and once inside `validate_and_persist` on the candidate against the
    SAME html. One function, so the two readings cannot disagree.
    """
    if kind not in SELECTOR_KINDS:
        raise SelectorNotExecutable(
            f"unknown selector kind {kind!r}; this module runs {SELECTOR_KINDS}"
        )

    nodes = _match_css(html, selector) if kind == "css" else _match_xpath(html, selector)

    if not nodes:
        return ExtractionOutcome(
            kind=OutcomeKind.EMPTY,
            reason=EmptyReason.NO_NODES,
            matched_nodes=0,
            error=f"selector {selector!r} ({kind}) matched no nodes",
        )

    node_texts = tuple(_excerpt(node.text.strip()) for node in nodes)

    try:
        raw_records = template.accessor(nodes)
    except _InBandRefusal as exc:
        return ExtractionOutcome(
            kind=OutcomeKind.MALFORMED,
            reason=MalformedReason.IN_BAND_REFUSAL,
            matched_nodes=len(nodes),
            raw=node_texts,
            error=str(exc),
        )
    except _Unshapeable as exc:
        return ExtractionOutcome(
            kind=OutcomeKind.MALFORMED,
            reason=MalformedReason.UNSHAPEABLE,
            matched_nodes=len(nodes),
            raw=node_texts,
            error=str(exc),
        )

    if template.count_normalizer is not None:
        for record in raw_records:
            record["views"] = template.count_normalizer(record.get("views"))

    if not raw_records:
        return ExtractionOutcome(
            kind=OutcomeKind.EMPTY,
            reason=EmptyReason.NO_RECORDS,
            matched_nodes=len(nodes),
            error=(
                f"selector {selector!r} ({kind}) matched {len(nodes)} node(s) "
                "carrying no records"
            ),
        )

    rows: list[BaseModel] = []
    for index, record in enumerate(raw_records):
        try:
            rows.append(template.schema.model_validate(record))
        except ValidationError as exc:
            # The FIRST failure ends it. Ingesting the records that happened to
            # validate while discarding the ones that did not would write a
            # partial week and call it a week -- and the partial-ness would be
            # invisible downstream, since a short list looks exactly like a
            # quiet account.
            return ExtractionOutcome(
                kind=OutcomeKind.MALFORMED,
                reason=MalformedReason.SCHEMA_VIOLATION,
                matched_nodes=len(nodes),
                raw=tuple(raw_records),
                error=(
                    f"record {index} failed {template.schema.__name__}: "
                    f"{exc.errors(include_url=False)}"
                ),
            )

    return ExtractionOutcome(
        kind=OutcomeKind.OK,
        reason="ok",
        matched_nodes=len(nodes),
        rows=tuple(rows),
        raw=tuple(raw_records),
    )


# ---------------------------------------------------------------------------
# The store
# ---------------------------------------------------------------------------


class SelectorNotStored(LookupError):
    """
    No selector row exists for this template.

    Raised rather than falling back to `DEFAULT_SELECTORS`, and the difference
    matters: a silent fallback would mean anything that cleared the row -- a
    restore from an old backup, a bad migration, a test fixture -- silently
    REVERTS a heal, and the next run re-pays for the same repair against a page
    that has not changed since. Seeding is an explicit, idempotent call.
    """


@dataclasses.dataclass(frozen=True)
class StoredSelector:
    template_id: str
    selector: str
    selector_kind: str
    schema_name: str
    updated_at: dt.datetime
    heal_count: int
    last_healed_at: dt.datetime | None


@dataclasses.dataclass(frozen=True)
class DefaultSelector:
    selector: str
    selector_kind: str
    schema_name: str


#: The starting point, and the ONLY place a starting selector is written down.
#:
#: db/migrations/007_selector_store.sql deliberately contains no seed INSERT:
#: one fact, one home. `seed_default_selectors` writes these ON CONFLICT DO
#: NOTHING, so a healed row is never reverted by a re-seed.
#:
#: Both are `[M]` -- constructed against the page shapes SPIKE-003's sources
#: describe, verified only against the committed fixtures. Whether they match
#: the live 2026 DOM is unknown and unknowable until the proxy exists. That is
#: not a gap this plan can close; it is the condition the self-heal path is
#: built for, since the answer changes every 2-4 weeks regardless `[V]`.
DEFAULT_SELECTORS: dict[str, DefaultSelector] = {
    "tiktok-profile": DefaultSelector(
        selector="script#__UNIVERSAL_DATA_FOR_REHYDRATION__",
        selector_kind="css",
        schema_name="CompetitorPostExtract",
    ),
    "instagram-post": DefaultSelector(
        selector="script#__IG_POST_DATA__",
        selector_kind="css",
        schema_name="CompetitorPostExtract",
    ),
    # `[M]`, same provenance caveat as its siblings: the logged-out mobile
    # surface ships its payload in `data-sjs` JSON script blocks. The selector
    # matches ALL of them on purpose -- the accessor collects stories by shape,
    # because the block that holds them rotates while the story fields do not.
    "facebook-page": DefaultSelector(
        selector='script[type="application/json"][data-sjs]',
        selector_kind="css",
        schema_name="FacebookPagePostExtract",
    ),
}


def load_selector(conn: Any, template_id: str) -> StoredSelector:
    """Read the selector currently in force. Raises `SelectorNotStored`."""
    row = conn.execute(
        "SELECT template_id, selector, selector_kind, schema_name, updated_at, "
        "heal_count, last_healed_at FROM selector_store WHERE template_id = %s",
        (template_id,),
    ).fetchone()
    if row is None:
        raise SelectorNotStored(
            f"no selector stored for template {template_id!r}. Call "
            f"seed_default_selectors(conn) at ingest start; a missing row is "
            f"not an instruction to use a built-in default."
        )
    return StoredSelector(*row)


def persist_selector(
    conn: Any,
    template_id: str,
    *,
    selector: str,
    selector_kind: str,
    schema_name: str,
    healed: bool,
) -> None:
    """
    Write the selector in force, bumping heal metadata only for a heal.

    `healed` is a REQUIRED keyword with no default. A default of `False` would
    make the heal path's most important side effect -- the thing that tells an
    operator a page is churning -- depend on a caller remembering to pass an
    argument, and the failure would be invisible: the selector would still work,
    and `heal_count` would just quietly stay at zero forever.

    THIS FUNCTION DOES NOT VALIDATE. It is the last step of
    `research/selector_heal.validate_and_persist`, which has already re-run the
    candidate against the triggering page and validated the output against the
    schema that flagged the failure. Do not call it directly with a model's
    output.
    """
    if selector_kind not in SELECTOR_KINDS:
        raise ValueError(
            f"selector_kind {selector_kind!r} is not one of {SELECTOR_KINDS}"
        )
    conn.execute(
        """
        INSERT INTO selector_store
            (template_id, selector, selector_kind, schema_name,
             updated_at, heal_count, last_healed_at)
        VALUES (%s, %s, %s, %s, now(), %s, CASE WHEN %s THEN now() END)
        ON CONFLICT (template_id) DO UPDATE SET
            selector       = EXCLUDED.selector,
            selector_kind  = EXCLUDED.selector_kind,
            schema_name    = EXCLUDED.schema_name,
            updated_at     = now(),
            heal_count     = selector_store.heal_count
                             + CASE WHEN %s THEN 1 ELSE 0 END,
            last_healed_at = CASE WHEN %s THEN now()
                                  ELSE selector_store.last_healed_at END
        """,
        (
            template_id,
            selector,
            selector_kind,
            schema_name,
            1 if healed else 0,
            healed,
            healed,
            healed,
        ),
    )


def seed_default_selectors(conn: Any) -> None:
    """
    Put the starting selectors in place. Idempotent, and never a revert.

    `ON CONFLICT DO NOTHING` is the whole contract: a row that exists is the
    truth, whatever `DEFAULT_SELECTORS` says. Run at the start of every ingest
    run so a fresh database (or a truncated test one) has a store, without any
    run being able to undo a heal that already happened.
    """
    for template_id, default in DEFAULT_SELECTORS.items():
        conn.execute(
            "INSERT INTO selector_store "
            "(template_id, selector, selector_kind, schema_name) "
            "VALUES (%s, %s, %s, %s) ON CONFLICT (template_id) DO NOTHING",
            (
                template_id,
                default.selector,
                default.selector_kind,
                default.schema_name,
            ),
        )
