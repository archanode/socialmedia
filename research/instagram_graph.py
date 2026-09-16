"""
Competitor posts from the Instagram Graph API's `business_discovery` edge.

WHY THIS EXISTS, 2026-09-16. Competitor research had produced exactly zero rows
since the system was built: `competitor_posts` was empty, all fifteen seeded
competitors had `last_scraped_at IS NULL`, and the `research_scrape` sub-stage
refused every run with the same message -- no residential proxy is stored, and
REQ-013 forbids opening a browser session without one for ANY target. That
refusal is correct and is not what this module works around.

THE POINT IS THAT THIS IS NOT SCRAPING. `business_discovery` is Meta's own
sanctioned read of another Instagram BUSINESS or CREATOR account's public
posts: an authenticated Graph API call, made from our app, against an endpoint
built for exactly this purpose. No browser, no proxy, no fingerprint surface,
and nothing that violates a platform's terms -- which is the whole difference
from the browser route, where the request would originate on the same network
as the publishing identity and the ad account, tying a terms violation to an
identified account rather than an address.

WHAT IT CAN AND CANNOT SEE, stated up front because the limits shape what the
learning loop may conclude:

  * BUSINESS AND CREATOR ACCOUNTS ONLY. A competitor on a personal account is
    invisible here and is not an error -- it is a competitor this source cannot
    answer for. The refusal is recorded per competitor, never swallowed, so a
    thin week reads as "three of eight were unreachable" rather than as "three
    of eight posted nothing".
  * PUBLIC FIELDS ONLY: caption, media type, permalink, timestamp, like and
    comment counts. No reach, no impressions, no saves, no shares. So an
    outlier computed here is an outlier ON ENGAGEMENT COUNTS, and nothing
    downstream may quietly read it as reach.
  * NO HISTORY BEYOND WHAT THE EDGE RETURNS. This is a snapshot of recent
    media, so a post's counts are as of the moment we asked -- an early read on
    a young post, which REQ-004's maturation argument applies to just as much
    for competitors as for our own.

IT DOES NOT SCORE. Rows land in `competitor_posts` with `platform =
'instagram'` and a null `outlier_score`, exactly as `research/youtube.py`
leaves them. `research_score` computes the outlier against the competitor's own
median afterwards, which is the operator's chosen use for this data and the
reason the plumbing was already there and starved.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

from db.client import log_event

__all__ = [
    "ACCOUNT_ID_ENTRY",
    "TOKEN_ENTRY",
    "InstagramGraphUnavailable",
    "IngestResult",
    "MEDIA_FIELDS",
    "entry_names",
    "get_credentials",
    "ingest_instagram_competitors",
    "instagram_handle_for",
    "parse_business_discovery",
]

#: Machine-scoped secret entries. Two, not one: the token authenticates and the
#: account id is WHO the query is made as -- `business_discovery` is an edge on
#: our own IG Business account, not a global lookup, so both are required and
#: neither has a sane default.
TOKEN_ENTRY = "instagram_graph_token"
ACCOUNT_ID_ENTRY = "instagram_business_account_id"

#: Graph API version. PINNED, never "latest": Meta deprecates versions on a
#: published schedule, and an unpinned call silently changes shape underneath a
#: parser. Bumping this is a deliberate edit with a fixture recapture.
API_VERSION = "v21.0"

GRAPH_BASE = f"https://graph.facebook.com/{API_VERSION}"

#: The media fields requested per competitor post.
#:
#: `like_count` and `comments_count` are the only engagement numbers this edge
#: exposes and they are what the outlier score is computed from. Deliberately
#: NOT requested: anything that does not exist here. Asking for `reach` or
#: `impressions` returns an error rather than a null, and a caller that catches
#: that error and proceeds is how a missing metric becomes a zero.
MEDIA_FIELDS = (
    "caption",
    "like_count",
    "comments_count",
    "media_type",
    "media_url",
    "permalink",
    "timestamp",
)

#: How many recent posts to pull per competitor. A bound, not a preference: the
#: edge pages, and an unbounded walk over a prolific competitor would spend the
#: app's rate budget on history the median does not need.
MEDIA_LIMIT = 25


class InstagramGraphUnavailable(RuntimeError):
    """
    This source could not answer. Carries `.scope` so the caller can tell a
    whole-source outage (no token, expired token, app-level rate limit) from
    one competitor being unreachable, which degrade differently: the first
    should stop the sub-stage, the second is a recorded per-competitor skip.
    """

    def __init__(self, message: str, *, scope: str) -> None:
        super().__init__(message)
        self.scope = scope


@dataclass
class IngestResult:
    """What one ingest run actually did. Every list is named in the output."""

    written: list[str] = field(default_factory=list)
    skipped_existing: list[str] = field(default_factory=list)
    #: Competitors with no Instagram handle. Not an error; not a competitor
    #: this source covers.
    no_handle: list[str] = field(default_factory=list)
    #: Reached the API and were refused -- personal accounts, renamed handles,
    #: deleted accounts. NAMED, because "unreachable" and "posted nothing" look
    #: identical in a row count and mean opposite things.
    unreachable: list[dict[str, str]] = field(default_factory=list)
    #: Answered, but with an empty media list.
    empty: list[str] = field(default_factory=list)

    def as_output(self) -> dict[str, Any]:
        return {
            "written": len(self.written),
            "skipped_existing": len(self.skipped_existing),
            "no_handle": self.no_handle,
            "unreachable": self.unreachable,
            "empty": self.empty,
        }


def instagram_handle_for(platform_handles: Any) -> str | None:
    """
    The Instagram username out of `competitors.platform_handles`, bare.

    STRIPS A LEADING `@`, and that is not cosmetic. The seeded rows are
    inconsistent about it -- `@ginrummystars` and `wordscapes.game` sit in the
    same column -- because an operator writing handles by hand writes them the
    way the platform displays them. `business_discovery.username()` wants the
    bare username, and passing `@name` returns a "not found" that reads
    exactly like a competitor who deleted their account.
    """
    if not isinstance(platform_handles, list):
        return None
    for entry in platform_handles:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("platform", "")).lower() != "instagram":
            continue
        handle = entry.get("handle")
        if isinstance(handle, str) and handle.strip():
            return handle.strip().lstrip("@").strip()
    return None


def entry_names(asset_slug: str | None) -> tuple[str, str]:
    """
    The two secret entry names for one asset, or the portfolio-wide pair.

    `instagram_graph_token__ginrummysuper` when a slug is given, plain
    `instagram_graph_token` when it is not. A double underscore because a slug
    may contain a single one (`word-match` does not, but nothing stops one),
    and a separator that can occur inside the thing it separates is a parser
    waiting to be wrong.
    """
    if not asset_slug:
        return TOKEN_ENTRY, ACCOUNT_ID_ENTRY
    suffix = f"__{asset_slug.strip()}"
    return TOKEN_ENTRY + suffix, ACCOUNT_ID_ENTRY + suffix


def get_credentials(
    *,
    asset_slug: str | None = None,
    required: bool = True,
    reader: Callable[[str], str | None] | None = None,
) -> tuple[str, str] | None:
    """
    (page token, ig business account id) for one asset, or portfolio-wide.

    PER-ASSET FIRST, PORTFOLIO-WIDE SECOND, and the fallback is deliberate
    here in a way it explicitly was NOT for `research_terms_for` two commits
    ago. That fallback was a defect because it silently substituted ANOTHER
    ASSET'S DATA -- a word game corroborated against a card game, producing
    findings indistinguishable from real ones. This one substitutes another
    asset's QUERYING IDENTITY, which is a different thing entirely:
    `business_discovery` returns the same public numbers about a target
    regardless of which business account asks, so a shared credential changes
    who made the call and nothing about the answer.

    That claim is the crux and it is checkable rather than assumed: the
    verification probe in `ops/discover_instagram_ids.py` queries a seeded
    competitor from whatever account the operator chose, so a portfolio-wide
    credential that cannot read another asset's competitors fails there, at
    setup, rather than silently returning less.

    WHEN TO USE WHICH. One credential for the whole portfolio is the simpler
    and usually correct choice -- the identity is invisible to the target, and
    one token is one thing to renew. Per-asset is for when the assets live
    under DIFFERENT Meta apps or Business portfolios, which is the case the
    moment an asset is not owned by the same entity. Rate limits also meter
    per app and per account, so an asset with many competitors can be given
    its own budget by giving it its own identity.

    Returns None when `required=False` and nothing is stored, so the ingest
    and the live test take the same code path either way.
    """
    if reader is None:
        from ops.secrets import get_secret

        reader = get_secret

    token_entry, account_entry = entry_names(asset_slug)
    token = reader(token_entry)
    account_id = reader(account_entry)

    if (token and account_id) or asset_slug is None:
        # A COMPLETE per-asset pair wins. An incomplete one falls through to
        # the portfolio-wide pair rather than half-using itself: a token from
        # one app with an account id from another is the error this whole
        # function exists to make impossible, and it would fail at the call
        # with an error about the account rather than about the setup.
        if token and account_id:
            return token, account_id

    if asset_slug is not None:
        token = reader(TOKEN_ENTRY)
        account_id = reader(ACCOUNT_ID_ENTRY)
        if token and account_id:
            return token, account_id

    if not required:
        return None

    tried = [token_entry, account_entry]
    if asset_slug is not None:
        tried += [TOKEN_ENTRY, ACCOUNT_ID_ENTRY]
    raise InstagramGraphUnavailable(
        f"no complete Instagram Graph credential pair is stored for "
        f"{asset_slug or 'the portfolio'}. Looked for {tried}. Store one with "
        f"`python -m ops.discover_instagram_ids"
        + (f" --asset {asset_slug}" if asset_slug else "")
        + "`, which derives the page token and the account id rather than "
        "having anyone identify them by eye. Refusing fail-closed rather than "
        "calling and failing where the cause is harder to see.",
        scope="source",
    )


def _excerpt(text: str, limit: int = 300) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit] + "..."


def parse_business_discovery(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """
    The media list out of a `business_discovery` envelope.

    Shape-tolerant about the ENVELOPE and strict about nothing else: this
    returns the raw media dicts verbatim so `_write_post` stores what the API
    said rather than what this parser made of it, the same discipline
    `research/youtube.py` applies to its `video` body.
    """
    discovery = payload.get("business_discovery")
    if not isinstance(discovery, dict):
        return []
    media = discovery.get("media")
    if not isinstance(media, dict):
        return []
    data = media.get("data")
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def _parse_timestamp(value: Any) -> dt.datetime | None:
    """`2026-09-16T10:40:07+0000` -> aware datetime, or None."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    # Graph emits +0000; fromisoformat wants +00:00 before 3.11 and tolerates
    # both after. Normalised rather than relied on.
    if len(text) >= 5 and (text[-5] in "+-") and text[-3] != ":":
        text = text[:-2] + ":" + text[-2:]
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.timezone.utc)


def _coerce_count(value: Any) -> int | None:
    """A count, or None when absent. Never 0 for missing -- that reads as a
    measurement, and `like_count` is genuinely absent on some media."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _write_post(
    conn: Any, competitor_id: int, item: dict[str, Any], result: IngestResult
) -> None:
    permalink = item.get("permalink")
    if not isinstance(permalink, str) or not permalink.strip():
        # No stable URL means no idempotency key. Skipped rather than stored
        # under a synthesised one, which would duplicate on the next run.
        return

    captured: dict[str, Any] = {
        "source": f"instagram_graph_{API_VERSION}_business_discovery",
        # VERBATIM, nested, for `research/youtube.py::_write_post`'s reason:
        # what the API said survives independently of what this module made
        # of it.
        "media": item,
    }

    caption = item.get("caption")
    if isinstance(caption, str) and caption.strip():
        # The key `research/tagging.py::tag_posts` reads. Written only when
        # there is something to write: an empty string defeats that module's
        # companion refusal, which skips an untaggable post precisely so it
        # stays visibly untagged rather than acquiring a five-layer guess.
        captured["caption"] = caption.strip()

    likes = _coerce_count(item.get("like_count"))
    comments = _coerce_count(item.get("comments_count"))
    if likes is not None:
        captured["like_count"] = likes
    if comments is not None:
        captured["comments_count"] = comments
    if likes is not None or comments is not None:
        # The number the outlier score is computed from, named so no reader
        # has to re-derive it -- and named ENGAGEMENT, not reach: this edge
        # exposes no reach and a reader that assumed otherwise would be
        # comparing competitors on a metric nobody measured.
        captured["engagement"] = (likes or 0) + (comments or 0)

    media_type = item.get("media_type")
    if isinstance(media_type, str) and media_type.strip():
        captured["media_type"] = media_type.strip()

    posted_at = _parse_timestamp(item.get("timestamp"))

    # `ON CONFLICT DO NOTHING` against migration 008's
    # `uq_competitor_posts_competitor_url`, never check-then-act: under READ
    # COMMITTED two concurrent transactions both see no row and both insert,
    # and since 008 the loser raises `UniqueViolation`, which in psycopg
    # poisons the whole transaction and takes every later statement in this
    # ingest with it. Same argument as the sibling YouTube writer.
    row = conn.execute(
        "INSERT INTO competitor_posts "
        "(competitor_id, platform, url, captured_json, posted_at, scraped_at) "
        "VALUES (%s, 'instagram', %s, %s, %s, now()) "
        "ON CONFLICT (competitor_id, url) DO NOTHING "
        "RETURNING id",
        (competitor_id, permalink, json.dumps(captured), posted_at),
    ).fetchone()

    if row is None:
        result.skipped_existing.append(permalink)
    else:
        result.written.append(permalink)


def ingest_instagram_competitors(
    conn: Any,
    asset_id: int,
    *,
    fetch: Callable[..., dict[str, Any]] | None = None,
    credentials: tuple[str, str] | None = None,
    media_limit: int = MEDIA_LIMIT,
) -> IngestResult:
    """
    One `business_discovery` call per competitor with an Instagram handle.

    `fetch` is the transport seam -- `(username, token, account_id, limit) ->
    envelope`. It is a parameter with a production default rather than a
    test-mode branch, per this project's standing rule: a branch is where the
    tested path and the real path begin to disagree. The contract-grounded fake
    in `connectors/fakes/fake_instagram_graph.py` satisfies the same signature.

    ONE COMPETITOR'S FAILURE DOES NOT STOP THE NEXT (D-40's rule, applied
    inside a source rather than across assets). A competitor on a personal
    account is refused by the edge, and that refusal is recorded against that
    competitor and the loop continues -- eight competitors must not go
    unqueried because the third one switched to a personal account. A
    SOURCE-scoped failure (no token, expired token, app rate limit) raises,
    because retrying the remaining seven would just spend the same budget
    reproducing the same error.
    """
    result = IngestResult()

    if credentials is None:
        slug_row = conn.execute(
            "SELECT slug FROM assets WHERE id = %s", (asset_id,)
        ).fetchone()
        credentials = get_credentials(
            asset_slug=str(slug_row[0]) if slug_row else None
        )
    token, account_id = credentials

    if fetch is None:
        fetch = _fetch_business_discovery

    rows = conn.execute(
        "SELECT id, name, platform_handles FROM competitors "
        " WHERE asset_id = %s ORDER BY id",
        (asset_id,),
    ).fetchall()

    for competitor_id, name, platform_handles in rows:
        username = instagram_handle_for(platform_handles)
        if username is None:
            result.no_handle.append(str(name))
            continue

        try:
            payload = fetch(
                username=username,
                token=token,
                account_id=account_id,
                limit=media_limit,
            )
        except InstagramGraphUnavailable as exc:
            if exc.scope == "source":
                raise
            result.unreachable.append(
                {"competitor": str(name), "username": username,
                 "reason": _excerpt(str(exc))}
            )
            log_event(
                conn,
                "research.instagram_competitor_unreachable",
                asset_id=asset_id,
                competitor_id=int(competitor_id),
                username=username,
                reason=_excerpt(str(exc)),
            )
            continue

        media = parse_business_discovery(payload)
        if not media:
            # LOUD, for `research/creative_center.py::snapshot_trends`'s
            # reason: "a scrape whose selectors broke returns 200 with nothing
            # in it, and a caller that treats empty-as-normal silently stops
            # learning". An account that genuinely posted nothing and an edge
            # that quietly changed shape are the same row count.
            result.empty.append(username)
            log_event(
                conn,
                "research.instagram_competitor_empty",
                asset_id=asset_id,
                competitor_id=int(competitor_id),
                username=username,
            )
            continue

        for item in media:
            _write_post(conn, int(competitor_id), item, result)

        conn.execute(
            "UPDATE competitors SET last_scraped_at = now() WHERE id = %s",
            (int(competitor_id),),
        )

    log_event(
        conn,
        "research.instagram_ingest_completed",
        asset_id=asset_id,
        **result.as_output(),
    )
    return result


def _fetch_business_discovery(
    *, username: str, token: str, account_id: str, limit: int
) -> dict[str, Any]:
    """
    The live Graph call. Imported lazily so this module has no hard httpx
    dependency for callers driving it through a fake.

    The token goes in the QUERY STRING because that is the only place Graph
    accepts it for this edge; the refusal text below is scrubbed of it before
    anything is raised or logged, which is the same care
    `research/youtube.py::_scrub` takes for its key.
    """
    import httpx

    fields = (
        f"business_discovery.username({username})"
        f"{{followers_count,media_count,media.limit({limit})"
        f"{{{','.join(MEDIA_FIELDS)}}}}}"
    )
    url = f"{GRAPH_BASE}/{account_id}"
    params = {"fields": fields, "access_token": token}

    try:
        with httpx.Client(timeout=30, follow_redirects=True) as client:
            response = client.get(url, params=params)
    except Exception as exc:  # transport, DNS, TLS
        raise InstagramGraphUnavailable(
            f"Instagram Graph request failed before a response: "
            f"{type(exc).__name__}: {_excerpt(str(exc)).replace(token, '***')}",
            scope="source",
        ) from None

    body = response.text.replace(token, "***")

    if response.status_code == 200:
        try:
            return response.json()
        except ValueError:
            raise InstagramGraphUnavailable(
                f"Instagram Graph returned non-JSON with HTTP 200: "
                f"{_excerpt(body)}",
                scope="source",
            ) from None

    # Meta encodes the REASON in the error body, and the two scopes fail
    # differently: a bad username is one competitor, a bad token is the source.
    scope = "competitor"
    try:
        error = (response.json() or {}).get("error") or {}
    except ValueError:
        error = {}
    code = error.get("code")
    if code in (190, 102, 4, 17, 32, 613):
        # 190/102: auth. 4/17/32/613: app or user rate limits. All of these
        # will answer identically for every remaining competitor, so there is
        # nothing to gain by continuing the loop.
        scope = "source"

    raise InstagramGraphUnavailable(
        f"Instagram Graph returned HTTP {response.status_code} for "
        f"{username!r}: {_excerpt(body)}",
        scope=scope,
    )
