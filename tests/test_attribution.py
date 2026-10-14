"""
Per-post attribution links (D-51): deterministic, non-clobbering, configured.

What is being defended
-----------------------
Stage 6 ranks CONTENT. It can only do that if each post carries an identifier
that comes back in the attribution report, so the three properties that matter
are: the same post always produces the same link (or two reports disagree about
one post), the identifier appears exactly once (or the vendor picks one and
nobody knows which), and an existing query string on the operator's base link
survives (or traffic that already worked is silently re-attributed).

The fourth is the absence case, and it is the one with teeth: an unconfigured
base link must RAISE, not return None. A None that renders as "this channel
does not want a link" is indistinguishable from "nobody configured one", and
the second failure looks exactly like a healthy week with no data in it.

Tests run against a synthetic https base. The real link is operator-supplied.
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import pytest

from generation import attribution
from generation.attribution import (
    DEFAULT_PER_POST_PARAM,
    AttributionNotConfigured,
    attribution_for_post,
    build_attribution_url,
    load_attribution_config,
)

BASE = "https://test.invalid.sng.link/AAAAA/1111/bbbb"
UUID = "3f2a91c4-7d61-4b0e-9a55-0d2c8e1f4b77"

ASSET = "ginrummysuper"


# ---------------------------------------------------------------------------
# 1. Determinism and shape
# ---------------------------------------------------------------------------


def test_the_url_is_byte_identical_across_calls():
    """
    Not merely equivalent -- IDENTICAL. Two runs that produce URLs differing
    only in parameter order are two strings the vendor reports separately, and
    one post then appears as two creatives with half the installs each.
    """
    first = build_attribution_url(BASE, UUID)
    assert all(build_attribution_url(BASE, UUID) == first for _ in range(5))


def test_the_uuid_appears_exactly_once_under_the_configured_parameter():
    url = build_attribution_url(BASE, UUID)
    assert url.count(UUID) == 1
    query = parse_qs(urlsplit(url).query)
    assert query[DEFAULT_PER_POST_PARAM] == [UUID]


def test_the_parameter_is_singulars_documented_creative_id():
    """
    `pcrid`, verified 2026-09-03 against Singular's "Tracking Link Parameters"
    (support.singular.net article 360018879491): listed under "Granularity
    Parameters" as the creative ID, mapping to the reporting field
    `creative_id`, and explicitly appendable to a short link.

    A test rather than a comment because the tempting edit is to swap it for
    something that "looks more like an id", and the consequence -- a parameter
    absent from the reporting dimensions -- is invisible until someone tries to
    read a report months later.
    """
    assert DEFAULT_PER_POST_PARAM == "pcrid"


def test_the_passthrough_parameter_is_deliberately_not_used():
    """
    `_p` was considered and rejected: the same vendor doc defines it as feeding
    Deep Link configuration ("promo codes or affiliate/influencer names"). It
    rides into the app rather than into the report, so a UUID there is
    invisible to Stage 6. The reasoning is pinned so a later reader does not
    "fix" this back.
    """
    url = build_attribution_url(BASE, UUID)
    assert "_p=" not in url
    assert "passthrough" in attribution.__doc__.lower()


def test_different_posts_get_different_links():
    """Non-vacuity: a builder returning a constant satisfies determinism."""
    a = build_attribution_url(BASE, "post-one")
    b = build_attribution_url(BASE, "post-two")
    assert a != b


# ---------------------------------------------------------------------------
# 2. The operator's base link is not damaged
# ---------------------------------------------------------------------------


def test_an_existing_query_string_is_preserved_not_clobbered():
    """
    The bio link may already carry campaign parameters. Dropping them silently
    re-attributes traffic that was already working, and the loss is invisible --
    the link still resolves.
    """
    base = f"{BASE}?pcn=always_on&utm_source=facebook"
    url = build_attribution_url(base, UUID)
    query = parse_qs(urlsplit(url).query)
    assert query["pcn"] == ["always_on"]
    assert query["utm_source"] == ["facebook"]
    assert query[DEFAULT_PER_POST_PARAM] == [UUID]


def test_an_existing_value_for_the_same_parameter_is_replaced_not_duplicated():
    """
    Two `pcrid`s in one URL is a link whose attribution depends on which one the
    vendor reads last -- and that is a vendor implementation detail, not a
    decision we get to make.
    """
    base = f"{BASE}?{DEFAULT_PER_POST_PARAM}=stale-value"
    url = build_attribution_url(base, UUID)
    assert url.count(f"{DEFAULT_PER_POST_PARAM}=") == 1
    assert "stale-value" not in url


def test_a_blank_existing_parameter_survives():
    """
    `?foo=` is a parameter the operator set. Dropping it is not this function's
    decision, and `parse_qsl` discards it by default -- which is exactly the
    kind of library default that quietly changes a URL.
    """
    url = build_attribution_url(f"{BASE}?foo=", UUID)
    assert "foo=" in url


def test_the_path_and_fragment_survive():
    """Singular encodes the link identity in the PATH; losing it loses the link."""
    url = build_attribution_url(f"{BASE}#deeplink", UUID)
    parsed = urlsplit(url)
    assert parsed.path == "/AAAAA/1111/bbbb"
    assert parsed.fragment == "deeplink"
    assert parsed.netloc == "test.invalid.sng.link"


def test_a_uuid_needing_encoding_is_encoded():
    url = build_attribution_url(BASE, "a b&c=d")
    assert " " not in urlsplit(url).query
    assert parse_qs(urlsplit(url).query)[DEFAULT_PER_POST_PARAM] == ["a b&c=d"]


@pytest.mark.parametrize("empty", ["", "   ", None])
def test_an_empty_content_uuid_is_refused(empty):
    """A per-post link with no post in it is the channel link we are replacing."""
    with pytest.raises(ValueError, match="content_uuid is required"):
        build_attribution_url(BASE, empty)


# ---------------------------------------------------------------------------
# 3. Configuration: absence is loud
# ---------------------------------------------------------------------------


def test_the_real_asset_record_is_configured():
    """
    REVERTED to Singular 2026-09-13, operator decision. D-70 had moved `base_url`
    onto the first-party /g redirector (path shape); the operator has chosen
    per-post SINGULAR attribution instead, accepting the 30-day short-link expiry
    and the loss of first-party click counts. The base is now a bare host+path
    Singular link (no trailing slash), which `build_attribution_url` reads as the
    QUERY shape and completes with `?pcrid=<uuid>` -- a distinct link per post.
    """
    config = load_attribution_config(ASSET)
    assert config.provider == "singular"
    assert config.per_post_param == DEFAULT_PER_POST_PARAM
    assert config.base_url.startswith("https://")
    assert "sng.link" in config.base_url, "the base is the Singular tracking link"
    # No trailing slash -> the QUERY shape, so the builder appends ?pcrid=.
    assert not config.base_url.endswith("/"), (
        "a bare Singular host+path takes the per-post id as ?pcrid=; a trailing "
        "slash would wrongly select the /g path shape"
    )


@pytest.mark.parametrize(
    "block,expected_key",
    [
        # No block at all -- the whole thing is absent, so name the block.
        (None, "attribution"),
        # A block that IS there but empty names the specific missing key
        # instead. That is the more actionable message and the reason the two
        # cases report differently: "add an attribution block" and "your
        # attribution block has no base_url in it" send an operator to
        # different edits.
        ({}, "attribution.base_url"),
        ({"provider": "singular"}, "attribution.base_url"),
        ({"base_url": ""}, "attribution.base_url"),
        ({"base_url": "   "}, "attribution.base_url"),
    ],
)
def test_a_missing_base_link_raises_naming_the_config_key(
    monkeypatch, block, expected_key
):
    record = {"channels": []}
    if block is not None:
        record["attribution"] = block
    monkeypatch.setattr(
        attribution.compliance, "load_asset_record", lambda slug, **kw: record
    )

    with pytest.raises(AttributionNotConfigured) as excinfo:
        load_attribution_config("someasset")

    assert excinfo.value.key == expected_key
    assert expected_key in str(excinfo.value)


def test_a_scheme_less_base_link_is_refused(monkeypatch):
    """
    The record writes the link as prose: `gin.sng.link/D2ghj/1517/2ixb`.
    `urlsplit` reads that as a PATH, so the built link would be a relative
    reference -- which no caption can click, and which looks entirely fine in a
    log line. This is the realistic way the value gets configured wrong.
    """
    monkeypatch.setattr(
        attribution.compliance,
        "load_asset_record",
        lambda slug, **kw: {
            "attribution": {"base_url": "gin.sng.link/D2ghj/1517/2ixb"},
            "channels": [],
        },
    )
    with pytest.raises(AttributionNotConfigured, match="absolute http"):
        load_attribution_config("someasset")


def test_the_error_tells_the_operator_where_to_look(monkeypatch):
    monkeypatch.setattr(
        attribution.compliance, "load_asset_record", lambda slug, **kw: {}
    )
    with pytest.raises(AttributionNotConfigured) as excinfo:
        load_attribution_config("someasset")
    message = str(excinfo.value)
    assert "Manage Links" in message
    assert "Refusing to guess" in message


# ---------------------------------------------------------------------------
# 4. Per-channel caption policy
# ---------------------------------------------------------------------------


def test_facebook_carries_the_link_in_the_caption():
    url, in_caption = attribution_for_post(ASSET, UUID, platform="facebook")
    assert in_caption is True
    assert UUID in url


def test_every_channel_carries_the_link_and_every_channel_records_it():
    """
    D-70 reversed D-51 for Instagram, and the reason is NOT that Instagram
    changed.

    Instagram captions still do not linkify; a URL there is still dead text that
    costs characters. What changed is the operator's instruction -- "every post
    in whatever channel should always include a tracked link" -- and the link
    itself, which is now a first-party `/g/<uuid>` a reader can type, rather
    than a Singular link with a 36-character uuid in its query string.

    The BUILD half is unchanged and was never the question: the URL is recorded
    on the variant row for every channel because Stage 6 needs the identifier
    however it reaches a human.
    """
    for platform in ("instagram", "facebook"):
        url, in_caption = attribution_for_post(ASSET, UUID, platform=platform)
        assert in_caption is True, platform
        assert UUID in url, platform


def test_the_caption_policy_is_read_from_the_record_not_hardcoded():
    """
    A platform the record does not mark stays out of captions by default, and
    marking one is a yaml edit rather than a code change.

    That property is what made D-70 a one-line config change instead of a code
    change, which is the whole point of reading it from the record -- so the set
    is asserted by MEMBERSHIP rather than by equality: a third channel added to
    the asset should not turn this red for existing somewhere.
    """
    config = load_attribution_config(ASSET)
    assert {"facebook", "instagram"} <= config.caption_link_platforms
    # Non-vacuity: a platform nobody marked is still absent.
    assert "tiktok" not in config.caption_link_platforms


# ---------------------------------------------------------------------------
# 5. The column exists and round-trips
# ---------------------------------------------------------------------------


def test_migration_005_added_the_column(db_conn):
    row = db_conn.execute(
        "SELECT data_type, is_nullable FROM information_schema.columns "
        "WHERE table_name = 'content_variants' AND column_name = 'attribution_url'"
    ).fetchone()
    assert row is not None, "migration 005 did not apply"
    assert row[0] == "text"
    assert row[1] == "YES", (
        "the column must be nullable: a variant for a channel with no "
        "configured link genuinely has no URL, and an empty string would be a "
        "value that looks like a link and is not"
    )


def test_the_column_round_trips_the_built_url(clean_b5_tables, db_conn):
    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('attr-asset', 'Attr', 'mobile gaming', 'active') RETURNING id"
    ).fetchone()[0]
    item_id = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image_post', 'planned') RETURNING id",
        (asset_id,),
    ).fetchone()[0]

    url = build_attribution_url(f"{BASE}?pcn=always_on", UUID)
    variant_id = db_conn.execute(
        "INSERT INTO content_variants (content_item_id, label, attribution_url) "
        "VALUES (%s, 'v1', %s) RETURNING id",
        (item_id, url),
    ).fetchone()[0]

    assert attribution.attribution_url_for_variant(db_conn, variant_id) == url


def test_migration_005_is_idempotent(db_conn):
    """
    `ADD COLUMN IF NOT EXISTS`. The suite's session fixture has already applied
    it once; applying the file again must be a no-op rather than an error, which
    is what makes a re-run of `python -m db.migrate` safe.
    """
    import pathlib

    sql = (
        pathlib.Path("db/migrations/005_attribution_url.sql")
        .read_text(encoding="utf-8")
    )
    with db_conn.transaction():
        db_conn.execute(sql)
    row = db_conn.execute(
        "SELECT count(*) FROM information_schema.columns "
        "WHERE table_name = 'content_variants' AND column_name = 'attribution_url'"
    ).fetchone()
    assert row[0] == 1


# ---------------------------------------------------------------------------
# 6. End to end through the copywriter
# ---------------------------------------------------------------------------


def _asset_row(db_conn):
    return db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES (%s, 'Gin Rummy Super', 'mobile gaming', 'active') RETURNING id",
        (ASSET,),
    ).fetchone()[0]


def _stub(prompt, schema, **_kwargs):
    return schema.model_validate(
        {
            "hook": "Deal yourself in",
            "caption": "Deal, meld, knock. Gin Rummy Super is free to play.",
            "cta": "Play free today",
            "hashtags": ["ginrummy"],
        }
    )


def test_a_facebook_caption_carries_the_per_post_link(clean_b5_tables, db_conn):
    from generation.copy import generate_copy

    _asset_row(db_conn)
    result = generate_copy(
        db_conn,
        asset_slug=ASSET,
        platform="facebook",
        occasion_brief="Grandparents Day is Sunday.",
        content_uuid=UUID,
        model_call=_stub,
    )
    from generation.copy import ATTRIBUTION_CALL_TO_ACTION

    assert UUID in result.caption
    # Singular reversal 2026-09-13: the post identifier is `?pcrid=<uuid>` on the
    # Singular tracking link, a distinct link per post.
    assert f"pcrid={UUID}" in result.caption
    assert "gin.sng.link" in result.caption
    assert ATTRIBUTION_CALL_TO_ACTION in result.caption
    # And the disclosure is still there -- the link must not displace D-49.
    assert "made with ai" in result.caption.casefold()


def test_an_instagram_caption_now_carries_the_tracked_link(clean_b5_tables, db_conn):
    """
    D-70. This test asserted the OPPOSITE until 2026-09-11, under D-51.

    Kept as a reversal rather than deleted, because the reasoning it encoded is
    still true and still worth a reader knowing: Instagram does not linkify, so
    these characters buy a URL somebody has to type. The operator weighed that
    against never being able to attribute an Instagram post and chose the link.
    """
    from generation.copy import ATTRIBUTION_CALL_TO_ACTION, generate_copy

    _asset_row(db_conn)
    result = generate_copy(
        db_conn,
        asset_slug=ASSET,
        platform="instagram",
        occasion_brief="Grandparents Day is Sunday.",
        content_uuid=UUID,
        model_call=_stub,
    )
    assert UUID in result.caption
    assert ATTRIBUTION_CALL_TO_ACTION in result.caption
    # Singular reversal 2026-09-13: the per-post Singular tracking link is what a
    # post points at again -- `gin.sng.link/...?pcrid=<uuid>`, distinct per post.
    assert "gin.sng.link" in result.caption
    assert f"pcrid={UUID}" in result.caption


def test_the_link_does_not_trip_the_compliance_filter(clean_b5_tables, db_conn):
    """
    A tracking URL is a string full of tokens, and the blocked-term matcher runs
    over the whole assembled caption. If a link ever DID trip a term, the post
    would dead-end for a reason no operator could diagnose from the verdict --
    so this is worth pinning rather than assuming.
    """
    from generation.copy import generate_copy

    _asset_row(db_conn)
    result = generate_copy(
        db_conn,
        asset_slug=ASSET,
        platform="facebook",
        occasion_brief="Grandparents Day is Sunday.",
        content_uuid=UUID,
        model_call=_stub,
    )
    assert result.caption  # reaching here at all means compliance passed


def test_the_migration_is_not_numbered_004(tmp_path):
    """
    The plan specifies `004_attribution_url.sql`, but 004 is already
    `004_capability_probes.sql` from Phase 2. `db/migrate.py` applies files in
    LEXICAL order and tracks them by filename, so two 004s would apply in an
    order decided by the rest of the name -- confusing rather than broken, which
    is the worse kind of wrong.
    """
    import pathlib

    names = sorted(p.name for p in pathlib.Path("db/migrations").glob("*.sql"))
    prefixes = [n.split("_", 1)[0] for n in names]
    assert len(prefixes) == len(set(prefixes)), f"duplicate migration numbers: {names}"
    assert "005_attribution_url.sql" in names


def test_oliver_comment_carries_play_now_and_the_store_offer_with_one_post_id():
    """
    Operator 2026-10-08: Oliver's comment said "Play Now" over a store link.
    Now line 1 is the game's Singular link under "Play now:", line 2 the web
    store under the operator's own offer line, both with the same post id.
    """
    from generation.attribution import attribution_for_post, first_comment_for_post

    uuid = "11111111-2222-3333-4444-555555555555"
    url, _ = attribution_for_post("oliver-vip-gin", uuid, platform="facebook")
    lines = first_comment_for_post("oliver-vip-gin", url, platform="facebook").split("\n")
    assert lines[0] == f"Play now: https://gin.sng.link/D2ghj/1517/2ixb?pcrid={uuid}"
    assert lines[1].startswith("Get 30% less on all prices: https://store.ginrummysuper.com/shop?")
    assert lines[1].endswith(f"&utm_content={uuid}")
    # Every other asset keeps its single-line comment.
    gin, _ = attribution_for_post("ginrummysuper", uuid, platform="facebook")
    assert "\n" not in first_comment_for_post("ginrummysuper", gin, platform="facebook")


def test_blitzmate_comment_tracks_the_browser_game_and_tags_store_links_per_channel():
    """
    2026-10-13: no MMP in the app -- the browser game is the tracked path.
    2026-10-14, owner: store links tagged one per channel, never untagged.
    App Store provider id 128781918 from the operator's Apple campaign link.
    """
    from generation.attribution import attribution_for_post, first_comment_for_post

    uuid = "11111111-2222-3333-4444-555555555555"
    url, in_caption = attribution_for_post("blitzmate", uuid, platform="instagram")
    assert url.startswith("https://play.blitzmate.co/?") and url.endswith(f"&utm_content={uuid}")
    assert in_caption is False
    for platform in ("instagram", "facebook"):
        comment = first_comment_for_post("blitzmate", url, platform=platform)
        lines = comment.splitlines()
        assert lines == [
            f"Play in your browser: {url}",
            f"iPhone: https://apps.apple.com/app/apple-store/id6786650208?pt=128781918&ct={platform}&mt=8",
            "Android: https://play.google.com/store/apps/details?id=com.blitzmate.app&referrer="
            f"utm_source%3D{platform}%26utm_medium%3Dsocial%26utm_campaign%3Dprelaunch",
        ]
        assert "{channel}" not in comment
