"""
Per-post attribution links (D-51): which POST drove the install, not which page.

The problem this closes
------------------------
The north-star metric is `installs_attributed_to_social`, and the attribution
infrastructure already exists in production: the Facebook page bio CTA is a live
Singular link. But it is ONE link in a bio, so every install it reports is
attributed to "the Facebook page". Stage 6's percentile scoring and Thompson
sampling need to know which CONTENT worked; handed one number for the whole
channel they cannot rank anything, and the learning loop optimises against a
signal with no variance in it.

D-51 moved this onto the critical path from the other direction too: TikTok
waits until the system has produced good results on Meta, and "good results"
is a claim nobody can evaluate without per-post attribution.

Which Singular parameter, and why -- CITED, not guessed
--------------------------------------------------------
Verified 2026-09-03 against Singular's own documentation, "Tracking Link
Parameters", article 360018879491, fetched through the Zendesk Help Center API
(support.singular.net's HTML is behind a bot challenge; the API serves the same
article body):

    https://support.singular.net/hc/en-us/articles/360018879491-Tracking-Link-Parameters

Two findings from that page decided it:

  1. `pcrid` is documented under "Granularity Parameters" as "The ID of the
     creative", and the page maps it to the reporting field `creative_id`. That
     is the dimension Stage 6 will group by, which is the whole requirement --
     a parameter that does not appear as a reporting dimension attributes
     nothing we can read back.

  2. The same page's section on locked short links states that parameters not
     already set in the base link -- "including granularity parameters like
     `pcn`, `pcid`, `pcrn`" -- "can still be appended as new values". So
     appending a granularity parameter to the existing bio link is the
     documented mechanism, not a trick.

`_p`, the "passthrough" parameter, was considered and REJECTED. The plan
suggested defaulting to "Singular's documented passthrough parameter", but the
same doc defines `_p` as feeding Deep Link and Deferred Deep Link configuration
-- "customized to pass things like promo codes or affiliate/influencer names".
It rides into the app; it is not a reporting breakdown. A UUID in `_p` would be
invisible to exactly the report Stage 6 reads.

`pcrn` (Creative NAME, reporting field `creative_name`) is the human-readable
sibling and is deliberately NOT set here. One post is one creative and its
identity is the UUID; a second parameter carrying a prettier version of the same
fact is a second record of it, and the two would drift the first time a caption
was edited.

WHAT IS STILL UNVERIFIED, and must not be read as settled
-----------------------------------------------------------
`[M]` -- that Singular's reporting for THIS account exposes `creative_id` as a
groupable dimension on organic (non-network) link traffic. The parameter is
documented `[V]`; that our specific Singular plan and link type surface it in
the Reporting API is a claim about this account's configuration, and it can only
be confirmed by building a link, clicking it, and reading the report back. That
is a live check with a real install in it, and it belongs to the plan that wires
Stage 6 -- not to a docstring here. Until then this module builds a
documented-correct link and says plainly that the read path is untested.
"""

from __future__ import annotations

import dataclasses
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from generation import compliance

#: Singular's creative-ID granularity parameter. See the module docstring.
DEFAULT_PER_POST_PARAM = "pcrid"

#: The asset-record key this module reads. Named as a constant because
#: `AttributionNotConfigured` quotes it, and an error that names the wrong key
#: sends an operator to the wrong file.
CONFIG_KEY = "attribution"
BASE_URL_KEY = f"{CONFIG_KEY}.base_url"


class AttributionNotConfigured(RuntimeError):
    """
    No usable base link for this asset. Names the config key that is missing.

    Raised rather than returning None. A `None` link has two silent readings --
    "this channel does not want one" and "nobody configured one" -- and the
    second must never render as the first: a post published with no attribution
    is a post Stage 6 cannot score, and it looks identical to a healthy one
    until somebody asks why a whole week has no data.
    """

    def __init__(self, asset_slug: str, key: str, detail: str) -> None:
        self.asset_slug = asset_slug
        self.key = key
        super().__init__(
            f"no attribution base link for asset {asset_slug!r}: {detail}. "
            f"Set `{key}` in the asset record. This is OPERATOR-SUPPLIED -- the "
            f"live link is the one already in the Facebook page bio, found under "
            f"Singular -> Attribution -> Manage Links. Refusing to guess: a "
            f"fabricated tracking link publishes a dead CTA."
        )


#: Platforms whose first comment carries the tracked link when the asset record
#: says nothing either way. D-71 (operator, 2026-09-11): the supplied Facebook
#: growth guide directs the install link OUT of caption text and INTO the first
#: comment, for both Meta platforms. The distribution claim behind the tactic is
#: `[M]` -- operator-directed, under test, never encoded as a fact -- which is
#: why this is a default a channel entry can switch off (`link_in_first_comment:
#: false`) rather than a rule.
DEFAULT_FIRST_COMMENT_PLATFORMS = frozenset({"facebook"})

#: Platforms that NEVER get a link comment, whatever an asset record says.
#: OPERATOR, 2026-11-23, every asset: "on all instagram channels ... no need to
#: put the link in the comment, anyway its not clickable, the link in the bio
#: (same link always) is enough." Enforced here, after the record is read, so
#: a channel entry or `campaign_links.in_first_comment` cannot bring it back.
NO_FIRST_COMMENT_PLATFORMS = frozenset({"instagram"})


@dataclasses.dataclass(frozen=True)
class AttributionConfig:
    """One asset's attribution wiring, read from its record."""

    asset_slug: str
    provider: str
    base_url: str
    per_post_param: str
    #: Platforms whose CAPTION carries the link. Read from the channels block,
    #: not hardcoded: Instagram captions do not linkify, so a URL there is dead
    #: text that costs characters and looks like a mistake.
    caption_link_platforms: frozenset[str]
    #: Platforms whose FIRST COMMENT carries the link (D-71). Read from the
    #: same channels block -- `link_in_first_comment`, defaulting True where
    #: the key is absent -- so switching the tactic off is a record edit, not a
    #: code change. Defaults to `DEFAULT_FIRST_COMMENT_PLATFORMS` when the
    #: record lists no channels at all.
    first_comment_platforms: frozenset[str] = DEFAULT_FIRST_COMMENT_PLATFORMS
    #: The first comment's lead-in for the main link; None means the caption's
    #: own `ATTRIBUTION_CALL_TO_ACTION`. Operator 2026-10-08 (Oliver VIP): the
    #: link said "Play Now" while pointing at the web store.
    call_to_action: str | None = None
    #: Further links in the same first comment, one line each, every one
    #: carrying the SAME per-post id as the main link so a click on any of them
    #: is attributable to the post: ({label, base_url, per_post_param}, ...).
    extra_links: tuple[dict[str, str], ...] = ()
    #: A line the CAPTION carries whenever the link goes in the first comment
    #: and the caption itself has no link, so a reader knows where to look
    #: (operator 2026-10-30, ClickBid: "include in the post text telling the
    #: users to check first comment for the link"). None = no pointer.
    comment_pointer: str | None = None


def load_attribution_config(asset_slug: str) -> AttributionConfig:
    """
    Read the asset record's attribution block, or raise naming what is missing.

    Goes through `compliance.load_asset_record`, which is the single reader of
    that file -- a second `yaml.safe_load` here would be a second reader of one
    document.
    """
    record = compliance.load_asset_record(asset_slug)
    block = record.get(CONFIG_KEY)
    if not isinstance(block, dict):
        raise AttributionNotConfigured(
            asset_slug, CONFIG_KEY, f"the `{CONFIG_KEY}` block is absent"
        )

    base_url = str(block.get("base_url") or "").strip()
    if not base_url:
        raise AttributionNotConfigured(
            asset_slug, BASE_URL_KEY, "it is empty or absent"
        )
    parsed = urlsplit(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        # A scheme-less "gin.sng.link/..." is how the link appears in prose in
        # the record, and `urlsplit` reads it as a PATH -- so the built link
        # would be a relative reference that no caption can click.
        raise AttributionNotConfigured(
            asset_slug,
            BASE_URL_KEY,
            f"{base_url!r} is not an absolute http(s) URL",
        )

    channels = [
        ch
        for ch in (record.get("channels") or ())
        if isinstance(ch, dict) and ch.get("platform")
    ]
    caption_platforms = {
        str(ch["platform"]).strip().lower()
        for ch in channels
        if ch.get("link_in_caption")
    }
    # `link_in_first_comment` defaults TRUE where absent -- D-71 is the
    # operator's standing direction, so silence in the record means "do it",
    # and only an explicit `false` on a channel entry opts that platform out.
    # An asset record with no channels block at all gets the Meta default.
    first_comment_platforms = (
        frozenset(
            str(ch["platform"]).strip().lower()
            for ch in channels
            if ch.get("link_in_first_comment", True)
        )
        if channels
        else DEFAULT_FIRST_COMMENT_PLATFORMS
    ) - NO_FIRST_COMMENT_PLATFORMS

    return AttributionConfig(
        asset_slug=asset_slug,
        provider=str(block.get("provider") or "singular").strip().lower(),
        base_url=base_url,
        per_post_param=str(block.get("per_post_param") or DEFAULT_PER_POST_PARAM),
        caption_link_platforms=frozenset(caption_platforms),
        first_comment_platforms=first_comment_platforms,
        call_to_action=(str(block["call_to_action"]).strip() if block.get("call_to_action") else None),
        extra_links=tuple(
            {"label": str(x["label"]).strip(), "base_url": str(x["base_url"]).strip(),
             "per_post_param": str(x.get("per_post_param") or DEFAULT_PER_POST_PARAM)}
            for x in (block.get("extra_links") or ())
            if isinstance(x, dict) and x.get("label") and x.get("base_url")
        ),
        comment_pointer=(str(block["comment_pointer"]).strip() if block.get("comment_pointer") else None),
    )


def build_attribution_url(
    base_url: str,
    content_uuid: str,
    *,
    param: str | None = None,
) -> str:
    """
    Append the per-post identifier to `base_url`. Deterministic, byte-identical.

    An EXISTING query string is preserved rather than clobbered: the operator's
    bio link may already carry campaign parameters, and dropping them would
    silently re-attribute traffic that already worked. An existing value for
    `param` itself is REPLACED, not duplicated -- two `pcrid`s in one URL is a
    link whose attribution depends on which one the vendor reads last.
    """
    if not content_uuid or not str(content_uuid).strip():
        raise ValueError(
            "content_uuid is required. A per-post link with no post in it is "
            "the channel-level link this function exists to replace."
        )

    # PATH SHAPE (D-70). A base ending in `/` is a prefix waiting for the post's
    # own segment -- `https://host/g/` + `<uuid>` -- which is what the
    # first-party redirector routes on. Returned before the query-parameter
    # machinery below rather than threaded through it: the two shapes share no
    # step, and a single function pretending they do would have a branch in
    # every line of it.
    if str(base_url).rstrip().endswith("/"):
        return f"{str(base_url).rstrip()}{str(content_uuid).strip()}"

    key = param or DEFAULT_PER_POST_PARAM
    parsed = urlsplit(base_url)

    # `keep_blank_values` so an existing `?foo=` survives as `foo=` rather than
    # vanishing -- dropping a parameter the operator set is not this function's
    # decision to make.
    pairs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if k != key
    ]
    pairs.append((key, str(content_uuid).strip()))

    return urlunsplit(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            urlencode(pairs),
            parsed.fragment,
        )
    )


def attribution_for_post(
    asset_slug: str, content_uuid: str, *, platform: str
) -> tuple[str, bool]:
    """
    Return `(url, include_in_caption)` for one post on one channel.

    Both halves always: the URL is recorded on the variant row for EVERY
    channel, because Stage 6 needs the identifier regardless of how the link
    reaches a human. Whether it also goes in the caption is a per-channel
    policy -- Facebook linkifies, Instagram does not, and surfacing it there
    (bio rotation, a story sticker) is a Stage-5/7 concern this function
    deliberately does not decide.
    """
    config = load_attribution_config(asset_slug)
    url = build_attribution_url(
        config.base_url, content_uuid, param=config.per_post_param
    )
    return url, platform.strip().lower() in config.caption_link_platforms


def ensure_cta_link(conn: Any, asset_slug: str, *, source: str = "fb_page_cta") -> str:
    """
    The durable non-post redirector link for a page-level CTA (Stage 1.2).

    Idempotent: `cta_links.source` is UNIQUE, so the first call mints a uuid and
    records it and every later call returns the same one -- the literal URL for a
    Facebook page button (v2 §7.1) never changes once set. The uuid is not a
    post's, so its clicks in `link_clicks` are attributable to the page CTA
    rather than read as an orphan post. Returns the literal, pasteable URL.

    The redirector needs no row to serve this (it redirects any uuid by
    user-agent); the row is the RECORD of what this uuid is, so a click can be
    explained. Uses the SAME base_url the per-post links use, so a later branded
    domain (v2 §0.4) moves both together.
    """
    import uuid as _uuid

    existing = conn.execute(
        "SELECT post_uuid FROM cta_links WHERE source = %s", (source,)
    ).fetchone()
    if existing is not None:
        post_uuid = str(existing[0])
    else:
        post_uuid = str(_uuid.uuid4())
        conn.execute(
            "INSERT INTO cta_links (source, post_uuid) VALUES (%s, %s) "
            "ON CONFLICT (source) DO NOTHING",
            (source, post_uuid),
        )
        # If two callers raced, the loser reads the winner's uuid back.
        post_uuid = str(
            conn.execute(
                "SELECT post_uuid FROM cta_links WHERE source = %s", (source,)
            ).fetchone()[0]
        )

    config = load_attribution_config(asset_slug)
    return build_attribution_url(config.base_url, post_uuid, param=config.per_post_param)


def attribution_url_for_variant(conn: Any, variant_id: int) -> str | None:
    """Read back what was stored. Small, but it keeps the column name in one place."""
    row = conn.execute(
        "SELECT attribution_url FROM content_variants WHERE id = %s", (variant_id,)
    ).fetchone()
    return None if row is None else row[0]


def first_comment_for_post(
    asset_slug: str, attribution_url: str, *, platform: str
) -> str | None:
    """
    The first-comment text for one post on one channel, or None. D-71.

    Returns the STORED per-post link -- the same `/g/<uuid>` URL the variant
    row records for Stage 6 -- wrapped in the caption's own call-to-action
    lead-in, so the operator's "Play Now" phrasing (D-70) reads identically
    whether the link sits in a caption or a comment. The lead-in is imported
    lazily from `generation.copy` rather than restated: two spellings of the
    CTA would drift the first time the operator rewords it.

    None means "this channel does not put the link in a comment" -- a policy
    answer, read from the asset record's `link_in_first_comment` switches. It
    never means "no link exists": a caller with no URL should not be calling
    this at all, and an empty one is refused loudly for
    `build_attribution_url`'s reason.
    """
    if not attribution_url or not str(attribution_url).strip():
        raise ValueError(
            "attribution_url is required. A first comment with no link in it "
            "is not the placement D-71 describes."
        )
    config = load_attribution_config(asset_slug)
    if str(platform).strip().lower() not in config.first_comment_platforms:
        return None
    from urllib.parse import parse_qs, urlsplit

    from generation.copy import ATTRIBUTION_CALL_TO_ACTION

    url = str(attribution_url).strip()
    lines = [f"{config.call_to_action or ATTRIBUTION_CALL_TO_ACTION} {url}"]
    if config.extra_links:
        # The per-post id is read back off the stored link, so every line of
        # the comment carries the same id the variant row recorded.
        post_id = (parse_qs(urlsplit(url).query).get(config.per_post_param) or [None])[0]
        if post_id:
            for extra in config.extra_links:
                # `per_post_param: none` = a plain link (an app-store URL with
                # no SDK to read a parameter: adding one would track nothing).
                # `{channel}` = the platform this comment is for (Blitzmate's
                # owner, 2026-10-14: store links tagged one per channel).
                base = extra["base_url"].replace("{channel}", str(platform).strip().lower())
                link = (base if extra["per_post_param"].lower() == "none"
                        else build_attribution_url(base, post_id, param=extra["per_post_param"]))
                lines.append(f"{extra['label']} {link}")
    return "\n".join(lines)


def caption_with_comment_pointer(asset_slug: str, caption: str, first_comment: str) -> str:
    """
    The caption with the asset's `comment_pointer` line added, or unchanged.

    Unchanged when the asset declares no pointer, when the caption already
    says it, or when the caption still carries the comment's link -- on
    Facebook `ops.submit` swaps that link line for its own pointer, and two
    pointers would be one too many. The line goes before the hashtags, where
    Blitzmate's `caption_pointer` goes.
    """
    pointer = load_attribution_config(asset_slug).comment_pointer
    text = str(caption or "")
    if not pointer or pointer.casefold() in text.casefold():
        return text
    url = next((w for w in str(first_comment).split() if w.startswith("http")), None)
    if url and url in text:
        return text
    return _insert_before_hashtags(text, pointer)


# --------------------------------------------------------------------------- campaign links
#
# OPERATOR, 2026-10-21, Blitzmate's tracking-link instructions: one Singular
# base link PER PLATFORM (Instagram and Facebook never swapped), and every post
# its own link built by appending pcn / pscn / pcrn / pcrid plus utm_* mirrors.
# Every plain value is ^[a-z0-9_]+$, no other parameters, under 2,000 chars.
# Placement: Facebook carries the link in the post text (clickable there);
# Instagram captions are not clickable, so the caption says "Link in bio." and
# the first comment carries an `instagram_comment` link. The bio link itself is
# set ONCE by the operator (operator 2026-10-21: "Set it once, no rotation") --
# nothing here can edit a bio, and the instructions' per-post rotation was
# declined for that reason. `campaign_links` in the asset record switches this
# on; an asset without it keeps the per-post `attribution` link above.

import re as _re

CAMPAIGN_KEY = "campaign_links"
CAMPAIGN_VALUE = _re.compile(r"^[a-z0-9_]+$")
CAMPAIGN_MAX_URL = 2000

#: The instructions' allowed `pscn` values, per platform.
ALLOWED_PSCN = frozenset({
    "instagram_reel", "instagram_post", "instagram_carousel", "instagram_story",
    "instagram_profile", "instagram_comment",
    "facebook_post", "facebook_reel", "facebook_video", "facebook_story",
    "facebook_comment", "facebook_group", "facebook_page_button",
})

#: Calendar format -> the `{platform}_{format}` half of pscn for a post's own text.
_PSCN_FORMAT = {
    "single_image": "post", "carousel": "post", "reel": "reel", "native_video": "video",
    "story_image": "story", "story_video": "story",
}


@dataclasses.dataclass(frozen=True)
class CampaignLinks:
    asset_slug: str
    base_urls: dict[str, str]          # platform -> base link
    caption_platforms: frozenset[str]  # the link goes in the post text
    comment_platforms: frozenset[str]  # the link goes in the first comment
    caption_pointers: dict[str, str]   # platform -> line the caption carries instead
    lead_in: str


def load_campaign_links(asset_slug: str) -> CampaignLinks | None:
    """The asset's `attribution.campaign_links` block, or None when it has none."""
    try:
        record = compliance.load_asset_record(asset_slug)
    except Exception:  # noqa: BLE001 -- no record means no campaign links, not a refusal
        return None
    block = (record.get(CONFIG_KEY) or {}).get(CAMPAIGN_KEY)
    if not isinstance(block, dict):
        return None
    bases = {str(k).lower(): str(v).strip() for k, v in (block.get("base_urls") or {}).items()}
    for platform, url in bases.items():
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.netloc or parsed.query:
            raise AttributionNotConfigured(
                asset_slug, f"{CAMPAIGN_KEY}.base_urls.{platform}",
                f"{url!r} must be a bare https base link with no query")
    return CampaignLinks(
        asset_slug=asset_slug,
        base_urls=bases,
        caption_platforms=frozenset(str(p).lower() for p in block.get("in_caption") or ()),
        comment_platforms=frozenset(str(p).lower() for p in block.get("in_first_comment") or ())
        - NO_FIRST_COMMENT_PLATFORMS,
        caption_pointers={str(k).lower(): str(v) for k, v in (block.get("caption_pointer") or {}).items()},
        lead_in=str(block.get("lead_in") or "Play now:").strip(),
    )


def _slug(value: Any) -> str:
    return _re.sub(r"_+", "_", _re.sub(r"[^a-z0-9]+", "_", str(value or "").lower())).strip("_")


def campaign_link(
    cfg: CampaignLinks,
    *,
    platform: str,
    placement: str,
    item_id: int,
    live_at: Any,
    theme: str,
) -> str:
    """
    One post's link on one platform: the instructions' section 2, exactly.

    pcn  {yyyymm}_{theme}              theme = the post's template family
    pscn {platform}_{format}           `placement` is the format half
    pcrn {yyyymmdd}_{theme}_{id}_a     unique per post: the item id is in it
    pcrid p{item id}                   the internal id the ledger is keyed on
    utm_* mirror the platform, the format, pcn and pcrn.
    Refuses (ValueError) anything the instructions' checklist would refuse.
    """
    platform = platform.strip().lower()
    base = cfg.base_urls.get(platform)
    if not base:
        raise ValueError(f"{cfg.asset_slug} has no campaign base link for {platform}")
    theme = _slug(theme) or "post"
    pcn = f"{live_at:%Y%m}_{theme}"
    pscn = f"{platform}_{placement}"
    pcrn = f"{live_at:%Y%m%d}_{theme}_{int(item_id)}_a"
    params = [("pcn", pcn), ("pscn", pscn), ("pcrn", pcrn), ("pcrid", f"p{int(item_id)}"),
              ("utm_source", platform), ("utm_medium", placement),
              ("utm_campaign", pcn), ("utm_content", pcrn)]
    if pscn not in ALLOWED_PSCN:
        raise ValueError(f"pscn {pscn!r} is not on the allowed list")
    for key, value in params:
        if not CAMPAIGN_VALUE.match(value):
            raise ValueError(f"{key}={value!r} is not ^[a-z0-9_]+$")
    url = f"{base}?{urlencode(params)}"
    if len(url) >= CAMPAIGN_MAX_URL:
        raise ValueError(f"campaign link is {len(url)} characters")
    return url


#: Sentences written under the 2026-10-14 rule ("Links in the first comment"),
#: which no longer holds on a platform that carries the link in its text.
_OLD_POINTER = _re.compile(
    r"[ \t]*\bLinks? (?:are |is )?(?:posted )?in the first comment\.?", _re.IGNORECASE)


def _insert_before_hashtags(caption: str, line: str) -> str:
    text = caption.rstrip()
    paragraphs = text.split("\n\n")
    if len(paragraphs) > 1 and all(w.startswith("#") for w in paragraphs[-1].split()):
        return "\n\n".join(paragraphs[:-1] + [line, paragraphs[-1]])
    return f"{text}\n\n{line}"


def campaign_post_text(
    asset_slug: str,
    *,
    caption: str,
    platform: str,
    content_format: str | None,
    item_id: int,
    live_at: Any,
    template_id: str | None,
    topic_cluster: str | None = None,
) -> tuple[str, str | None] | None:
    """
    `(caption, first_comment)` for one post on one channel, or None when the
    asset uses no campaign links (the caller keeps its per-post link path).
    """
    cfg = load_campaign_links(asset_slug)
    if cfg is None:
        return None
    platform = platform.strip().lower()
    links = dict(campaign_links_for_post(cfg, platform=platform, content_format=content_format,
                                         item_id=item_id, live_at=live_at, template_id=template_id,
                                         topic_cluster=topic_cluster))
    text = _OLD_POINTER.sub("", str(caption or ""))
    text = _re.sub(r"[ \t]+\n", "\n", text)
    if "caption" in links:
        text = _insert_before_hashtags(text, f"{cfg.lead_in} {links['caption']}")
    elif cfg.caption_pointers.get(platform):
        text = _insert_before_hashtags(text, cfg.caption_pointers[platform])
    first_comment = f"{cfg.lead_in} {links['first_comment']}" if "first_comment" in links else None
    return text, first_comment


def campaign_links_for_post(
    cfg: CampaignLinks,
    *,
    platform: str,
    content_format: str | None,
    item_id: int,
    live_at: Any,
    template_id: str | None,
    topic_cluster: str | None = None,
) -> list[tuple[str, str]]:
    """Every link one post carries on one platform, as `(where, url)`. The ledger reads this too."""
    platform = platform.strip().lower()
    parts = str(template_id or "").split(":")
    theme = parts[1] if len(parts) == 3 else (topic_cluster or "post")
    out = []
    if platform in cfg.caption_platforms:
        placement = _PSCN_FORMAT.get(str(content_format or "single_image").lower(), "post")
        out.append(("caption", campaign_link(cfg, platform=platform, placement=placement,
                                             item_id=item_id, live_at=live_at, theme=theme)))
    if platform in cfg.comment_platforms:
        out.append(("first_comment", campaign_link(cfg, platform=platform, placement="comment",
                                                   item_id=item_id, live_at=live_at, theme=theme)))
    return out


def campaign_bio_link(asset_slug: str, *, platform: str, set_on: Any, theme: str = "profile") -> str:
    """The one bio link the operator sets by hand (pscn `{platform}_profile`)."""
    cfg = load_campaign_links(asset_slug)
    if cfg is None:
        raise ValueError(f"{asset_slug} uses no campaign links")
    pcn = f"{set_on:%Y%m}_{_slug(theme)}"
    pcrn = f"bio_{set_on:%Y%m%d}_{_slug(theme)}"
    params = [("pcn", pcn), ("pscn", f"{platform}_profile"), ("pcrn", pcrn),
              ("utm_source", platform), ("utm_medium", "profile"),
              ("utm_campaign", pcn), ("utm_content", pcrn)]
    return f"{cfg.base_urls[platform]}?{urlencode(params)}"
