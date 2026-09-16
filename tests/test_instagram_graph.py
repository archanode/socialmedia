"""
Competitor posts via Instagram's sanctioned `business_discovery` edge.

WHY THIS SOURCE EXISTS AT ALL. Competitor research had produced zero rows since
the system was built: `competitor_posts` empty, all fifteen seeded competitors
with `last_scraped_at IS NULL`, and `research_scrape` refusing every run because
no residential proxy is stored and REQ-013 forbids a browser session without
one. That refusal is correct. This source does not work around it -- it does
not open a browser at all. `business_discovery` is Meta's own authenticated
read of another BUSINESS or CREATOR account's public media, which is why it
needs no proxy and violates no terms.

The operator's chosen use is OUTLIER DETECTION, so what these tests protect is
the property that makes an outlier computable and honest: that a competitor
who could not be READ is distinguishable from one who posted NOTHING. Those two
are the same row count and mean opposite things, and a median computed over a
silently-thinned set is wrong in a direction nobody can see.

Nothing here proves Meta still sends this shape. The fake is doc-grounded
(`[V]` against the published field set, `[M]` against the live surface) and
says so; the live test at the bottom upgrades that claim the moment credentials
are stored.
"""

from __future__ import annotations

import json

import pytest

from connectors.fakes import FakeInstagramGraph
from research.instagram_graph import (
    ACCOUNT_ID_ENTRY,
    TOKEN_ENTRY,
    InstagramGraphUnavailable,
    entry_names,
    get_credentials,
    ingest_instagram_competitors,
    instagram_handle_for,
    parse_business_discovery,
)

CREDS = ("fake-token", "17841400000000000")


@pytest.fixture()
def asset(clean_b5_tables, db_conn):
    row = db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('ig-graph-test', 'IG Graph Test', 'hobby', 'active') "
        "ON CONFLICT (slug) DO UPDATE SET status = 'active' RETURNING id"
    ).fetchone()
    db_conn.commit()
    return int(row[0])


def add_competitor(conn, asset_id, name, handles):
    return int(
        conn.execute(
            "INSERT INTO competitors (asset_id, name, platform_handles) "
            "VALUES (%s, %s, %s) RETURNING id",
            (asset_id, name, json.dumps(handles)),
        ).fetchone()[0]
    )


# ---------------------------------------------------------------------------
# The handle
# ---------------------------------------------------------------------------


def test_a_leading_at_is_stripped_because_the_edge_wants_a_bare_username():
    """
    Not cosmetic. The seeded rows are inconsistent -- `@ginrummystars` and
    `wordscapes.game` sit in the same column, because an operator writing
    handles by hand writes them the way the platform displays them. Passing
    `@name` to `business_discovery.username()` returns a not-found that reads
    exactly like a competitor who deleted their account.
    """
    assert instagram_handle_for(
        [{"platform": "instagram", "handle": "@ginrummystars"}]
    ) == "ginrummystars"
    assert instagram_handle_for(
        [{"platform": "instagram", "handle": "wordscapes.game"}]
    ) == "wordscapes.game"


def test_a_competitor_with_no_instagram_entry_is_not_an_error():
    assert instagram_handle_for(
        [{"platform": "facebook", "handle": "GinRummyPlus"}]
    ) is None
    assert instagram_handle_for(None) is None


# ---------------------------------------------------------------------------
# Credentials
# ---------------------------------------------------------------------------


def test_missing_credentials_refuse_fail_closed_and_name_what_is_missing():
    with pytest.raises(InstagramGraphUnavailable) as refusal:
        get_credentials(reader=lambda entry: None)
    assert TOKEN_ENTRY in str(refusal.value)
    assert ACCOUNT_ID_ENTRY in str(refusal.value)
    assert refusal.value.scope == "source"


def test_a_token_without_an_account_id_is_still_a_refusal():
    """
    `business_discovery` is an edge on OUR OWN business account, not a global
    lookup, so the account id is not optional and a half-configured store must
    not read as configured.
    """
    with pytest.raises(InstagramGraphUnavailable):
        get_credentials(
            reader=lambda entry: "tok" if entry == TOKEN_ENTRY else None
        )


def test_required_false_returns_none_on_the_same_code_path():
    assert get_credentials(required=False, reader=lambda e: None) is None


# ---------------------------------------------------------------------------
# Ingest
# ---------------------------------------------------------------------------


def test_media_land_in_competitor_posts_unscored(asset, db_conn):
    """
    UNSCORED on purpose. `research_score` computes the outlier against the
    competitor's own median afterwards -- the plumbing that already existed and
    has been starved of rows since it was written.
    """
    cid = add_competitor(
        db_conn, asset, "Gin Rummy Stars",
        [{"platform": "instagram", "handle": "@ginrummystars"}],
    )
    fake = FakeInstagramGraph()

    result = ingest_instagram_competitors(
        db_conn, asset,
        fetch=fake.fetch_business_discovery, credentials=CREDS,
    )

    assert len(result.written) == 3
    rows = db_conn.execute(
        "SELECT platform, url, captured_json, posted_at, outlier_score "
        "  FROM competitor_posts WHERE competitor_id = %s ORDER BY url",
        (cid,),
    ).fetchall()
    assert len(rows) == 3
    assert {r[0] for r in rows} == {"instagram"}
    assert all(r[4] is None for r in rows), "ingest must not score"
    assert all(r[3] is not None for r in rows), "posted_at must parse"


def test_the_verbatim_media_body_survives_alongside_our_reading_of_it(
    asset, db_conn
):
    """
    `research/youtube.py::_write_post`'s discipline: what the API said survives
    independently of what this module made of it.
    """
    add_competitor(
        db_conn, asset, "Stars",
        [{"platform": "instagram", "handle": "ginrummystars"}],
    )
    ingest_instagram_competitors(
        db_conn, asset,
        fetch=FakeInstagramGraph().fetch_business_discovery, credentials=CREDS,
    )
    captured = db_conn.execute(
        "SELECT captured_json FROM competitor_posts ORDER BY id LIMIT 1"
    ).fetchone()[0]
    assert "media" in captured, "the raw item must be stored"
    assert captured["media"]["permalink"].startswith("https://")
    assert captured["source"].startswith("instagram_graph_")


def test_engagement_is_named_engagement_and_not_reach(asset, db_conn):
    """
    This edge exposes likes and comments and NOTHING about reach. The stored
    key says so, because an outlier read as a reach outlier is a claim about a
    number nobody measured.
    """
    add_competitor(
        db_conn, asset, "Stars",
        [{"platform": "instagram", "handle": "ginrummystars"}],
    )
    ingest_instagram_competitors(
        db_conn, asset,
        fetch=FakeInstagramGraph().fetch_business_discovery, credentials=CREDS,
    )
    captured = db_conn.execute(
        "SELECT captured_json FROM competitor_posts "
        " ORDER BY (captured_json->>'engagement')::int DESC LIMIT 1"
    ).fetchone()[0]
    assert captured["engagement"] == 1740 + 210
    assert "reach" not in captured
    assert "impressions" not in captured


def test_the_caption_key_is_the_one_the_tagger_reads(asset, db_conn):
    """
    `research/tagging.py::tag_posts` reads `caption`. The YouTube writer once
    produced none, so every post reached the classifier as an empty string and
    the guess was stored in `tags_json` as a fact (04 review WR-07).
    """
    add_competitor(
        db_conn, asset, "Stars",
        [{"platform": "instagram", "handle": "ginrummystars"}],
    )
    ingest_instagram_competitors(
        db_conn, asset,
        fetch=FakeInstagramGraph().fetch_business_discovery, credentials=CREDS,
    )
    captions = [
        r[0]["caption"]
        for r in db_conn.execute(
            "SELECT captured_json FROM competitor_posts"
        ).fetchall()
    ]
    assert all(c.strip() for c in captions)


def test_re_running_writes_nothing_new(asset, db_conn):
    """Idempotent on the competitor+url unique index, not check-then-act."""
    add_competitor(
        db_conn, asset, "Stars",
        [{"platform": "instagram", "handle": "ginrummystars"}],
    )
    first = ingest_instagram_competitors(
        db_conn, asset,
        fetch=FakeInstagramGraph().fetch_business_discovery, credentials=CREDS,
    )
    second = ingest_instagram_competitors(
        db_conn, asset,
        fetch=FakeInstagramGraph().fetch_business_discovery, credentials=CREDS,
    )
    assert len(first.written) == 3
    assert len(second.written) == 0
    assert len(second.skipped_existing) == 3


# ---------------------------------------------------------------------------
# The distinction the outlier score depends on
# ---------------------------------------------------------------------------


def test_an_unreadable_competitor_is_NAMED_not_counted_as_silent(
    asset, db_conn
):
    """
    THE ASSERTION THIS FILE EXISTS FOR. `business_discovery` sees business and
    creator accounts only, and a competitor can switch to personal at any time
    without telling anyone -- error 110, which is not a 404. "Could not be
    read" and "posted nothing" are the same row count and mean opposite things,
    and a median computed over a silently-thinned set is wrong in a direction
    nobody can see.
    """
    add_competitor(
        db_conn, asset, "Went Personal",
        [{"platform": "instagram", "handle": "goneprivate"}],
    )
    result = ingest_instagram_competitors(
        db_conn, asset,
        fetch=FakeInstagramGraph("4xx").fetch_business_discovery,
        credentials=CREDS,
    )
    assert result.written == []
    assert len(result.unreachable) == 1
    assert result.unreachable[0]["competitor"] == "Went Personal"
    assert result.empty == [], "unreachable must not be filed as empty"


def test_an_account_that_answers_with_nothing_is_LOUD(asset, db_conn):
    """
    The 200-shaped nothing `research/creative_center.py` calls out by name: "a
    scrape whose selectors broke returns 200 with nothing in it, and a caller
    that treats empty-as-normal silently stops learning".
    """
    add_competitor(
        db_conn, asset, "Quiet",
        [{"platform": "instagram", "handle": "quietaccount"}],
    )
    result = ingest_instagram_competitors(
        db_conn, asset,
        fetch=FakeInstagramGraph("partial_write").fetch_business_discovery,
        credentials=CREDS,
    )
    assert result.empty == ["quietaccount"]
    assert result.unreachable == []
    logged = db_conn.execute(
        "SELECT count(*) FROM events "
        " WHERE category = 'research.instagram_competitor_empty'"
    ).fetchone()[0]
    assert logged == 1


def test_one_unreachable_competitor_does_not_stop_the_others(asset, db_conn):
    """
    D-40's rule applied inside a source. Eight competitors must not go
    unqueried because the third one switched to a personal account.
    """
    add_competitor(
        db_conn, asset, "Bad",
        [{"platform": "instagram", "handle": "goneprivate"}],
    )
    add_competitor(
        db_conn, asset, "Good",
        [{"platform": "instagram", "handle": "ginrummystars"}],
    )

    calls = {"n": 0}

    def flaky(**kwargs):
        calls["n"] += 1
        if kwargs["username"] == "goneprivate":
            raise InstagramGraphUnavailable("code 110", scope="competitor")
        return FakeInstagramGraph().fetch_business_discovery(**kwargs)

    result = ingest_instagram_competitors(
        db_conn, asset, fetch=flaky, credentials=CREDS
    )
    assert calls["n"] == 2
    assert len(result.unreachable) == 1
    assert len(result.written) == 3


def test_an_expired_token_STOPS_the_run_instead_of_blaming_competitors(
    asset, db_conn
):
    """
    The scope distinction, and why it is a separate flag on the fake rather
    than a fail_mode. Error 190 answers identically for every remaining
    competitor, so continuing would spend the same budget reproducing the same
    error and file eight "unreachable" entries against accounts that are fine.
    """
    add_competitor(
        db_conn, asset, "A",
        [{"platform": "instagram", "handle": "ginrummystars"}],
    )
    add_competitor(
        db_conn, asset, "B",
        [{"platform": "instagram", "handle": "solitaire_cash"}],
    )
    fake = FakeInstagramGraph(auth_expired=True)

    with pytest.raises(InstagramGraphUnavailable) as refusal:
        ingest_instagram_competitors(
            db_conn, asset,
            fetch=fake.fetch_business_discovery, credentials=CREDS,
        )
    assert refusal.value.scope == "source"
    assert len(fake.calls) == 1, "it must stop at the first, not try both"


def test_a_competitor_with_no_instagram_handle_is_recorded_not_queried(
    asset, db_conn
):
    add_competitor(
        db_conn, asset, "FB Only",
        [{"platform": "facebook", "handle": "GinRummyPlus"}],
    )
    fake = FakeInstagramGraph()
    result = ingest_instagram_competitors(
        db_conn, asset,
        fetch=fake.fetch_business_discovery, credentials=CREDS,
    )
    assert result.no_handle == ["FB Only"]
    assert fake.calls == [], "no handle must cost no call"


def test_last_scraped_at_is_stamped_only_for_competitors_that_answered(
    asset, db_conn
):
    good = add_competitor(
        db_conn, asset, "Good",
        [{"platform": "instagram", "handle": "ginrummystars"}],
    )
    bad = add_competitor(
        db_conn, asset, "Bad",
        [{"platform": "facebook", "handle": "nothere"}],
    )
    ingest_instagram_competitors(
        db_conn, asset,
        fetch=FakeInstagramGraph().fetch_business_discovery, credentials=CREDS,
    )
    stamps = dict(
        db_conn.execute(
            "SELECT id, last_scraped_at FROM competitors WHERE id = ANY(%s)",
            ([good, bad],),
        ).fetchall()
    )
    assert stamps[good] is not None
    assert stamps[bad] is None


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def test_a_missing_business_discovery_block_parses_to_nothing_not_a_crash():
    assert parse_business_discovery({}) == []
    assert parse_business_discovery({"business_discovery": {}}) == []
    assert parse_business_discovery({"business_discovery": {"media": {}}}) == []


def test_a_post_with_no_permalink_is_skipped_rather_than_given_a_fake_key(
    asset, db_conn
):
    """
    The permalink IS the idempotency key. A synthesised one would duplicate the
    post on every subsequent run.
    """
    add_competitor(
        db_conn, asset, "Odd",
        [{"platform": "instagram", "handle": "odd"}],
    )
    fake = FakeInstagramGraph(
        media=[{"caption": "no permalink", "like_count": 5,
                "timestamp": "2026-09-12T14:03:11+0000"}]
    )
    result = ingest_instagram_competitors(
        db_conn, asset,
        fetch=fake.fetch_business_discovery, credentials=CREDS,
    )
    assert result.written == []
    assert db_conn.execute(
        "SELECT count(*) FROM competitor_posts"
    ).fetchone()[0] == 0


# ---------------------------------------------------------------------------
# Live
# ---------------------------------------------------------------------------


def test_live_business_discovery_round_trip(db_conn):
    """
    SKIPS UNTIL CREDENTIALS EXIST, and upgrades the fake's grounding when they
    do. Everything above proves this client parses the shape Meta DOCUMENTS;
    only this proves Meta still sends it.
    """
    creds = get_credentials(required=False)
    if creds is None:
        pytest.skip(
            f"no Instagram Graph credentials stored ({TOKEN_ENTRY}, "
            f"{ACCOUNT_ID_ENTRY}); this is the missing-purchase path, not a "
            f"failure"
        )
    from research.instagram_graph import _fetch_business_discovery

    token, account_id = creds
    envelope = _fetch_business_discovery(
        username="ginrummystars", token=token, account_id=account_id, limit=5
    )
    media = parse_business_discovery(envelope)
    assert media, "the live edge answered with no media"
    assert "permalink" in media[0]
    assert "like_count" in media[0] or "comments_count" in media[0]


# ---------------------------------------------------------------------------
# One credential, or one per asset
# ---------------------------------------------------------------------------


GLOBAL_STORE = {
    "instagram_graph_token": "GLOBAL_TOKEN",
    "instagram_business_account_id": "GLOBAL_ACCOUNT",
}


def test_entry_names_are_suffixed_per_asset():
    """
    A DOUBLE underscore, because a slug may contain a single one and a
    separator that can occur inside the thing it separates is a parser waiting
    to be wrong.
    """
    assert entry_names("word-match") == (
        "instagram_graph_token__word-match",
        "instagram_business_account_id__word-match",
    )
    assert entry_names(None) == (TOKEN_ENTRY, ACCOUNT_ID_ENTRY)


def test_a_per_asset_pair_beats_the_portfolio_wide_one():
    store = dict(
        GLOBAL_STORE,
        **{
            "instagram_graph_token__word-match": "WM_TOKEN",
            "instagram_business_account_id__word-match": "WM_ACCOUNT",
        },
    )
    assert get_credentials(asset_slug="word-match", reader=store.get) == (
        "WM_TOKEN",
        "WM_ACCOUNT",
    )


def test_an_asset_with_no_pair_of_its_own_uses_the_portfolio_one():
    """
    THE FALLBACK IS DELIBERATE HERE, unlike `research_terms_for`'s, and the
    difference is what is being substituted. That one silently swapped in
    another asset's DATA -- a word game corroborated against a card game,
    producing findings indistinguishable from real ones. This swaps in another
    asset's QUERYING IDENTITY, and `business_discovery` returns the same public
    numbers about a target no matter who asks.
    """
    assert get_credentials(
        asset_slug="ginrummysuper", reader=GLOBAL_STORE.get
    ) == ("GLOBAL_TOKEN", "GLOBAL_ACCOUNT")


def test_a_HALF_configured_asset_pair_is_not_mixed_with_the_global_one():
    """
    A token from one app with an account id from another is the error this
    whole function exists to make impossible: it fails at the call site with a
    message about the ACCOUNT, sending the operator to look at Instagram for a
    problem that is in the secret store.
    """
    store = dict(GLOBAL_STORE, **{"instagram_graph_token__clickbid": "HALF"})
    assert get_credentials(asset_slug="clickbid", reader=store.get) == (
        "GLOBAL_TOKEN",
        "GLOBAL_ACCOUNT",
    )


def test_the_refusal_names_every_entry_it_looked_for():
    with pytest.raises(InstagramGraphUnavailable) as refusal:
        get_credentials(asset_slug="clickbid", reader=lambda e: None)
    message = str(refusal.value)
    assert "instagram_graph_token__clickbid" in message
    assert TOKEN_ENTRY in message
    assert "--asset clickbid" in message, "the fix should be copy-pasteable"


def test_the_ingest_resolves_credentials_by_the_assets_own_slug(
    asset, db_conn, monkeypatch
):
    """
    End to end: the ingest must look the asset up, not take whatever is
    global. Otherwise a portfolio under two Meta apps silently researches
    everything through one of them.
    """
    seen = {}

    def spy(*, asset_slug=None, required=True, reader=None):
        seen["slug"] = asset_slug
        return CREDS

    monkeypatch.setattr(
        "research.instagram_graph.get_credentials", spy
    )
    add_competitor(
        db_conn, asset, "Stars",
        [{"platform": "instagram", "handle": "ginrummystars"}],
    )
    ingest_instagram_competitors(
        db_conn, asset, fetch=FakeInstagramGraph().fetch_business_discovery
    )
    assert seen["slug"] == "ig-graph-test"
