"""
The Cost & Performance panel: batched, per-asset, and honest about a cold start.

Three things are under test here and only the first is obvious.

1. The panel renders the right numbers. Ordinary.
2. The panel renders the right numbers IN TWO QUERIES, whatever the asset count.
   That is a cost-model property, not a performance nicety -- Supabase is across
   the network and this page is refreshed on a phone over Tailscale -- and it is
   counted through a wrapper rather than eyeballed in the SQL, because "it looks
   like one query" is exactly what a per-asset loop inside a template looks like
   too.
3. The panel's two HALVES are independent. An asset with generation spend and
   nothing published is the normal state of this system today (D-54), and the
   defect this file exists to catch is an all-or-nothing render that hides a
   real spend figure behind a "no data yet" for the whole asset.

Every count assertion below has a NON-VACUITY floor before it. This phase has
already shipped three checks that passed while examining nothing -- a pytest
`-k` filter that collected 0 of 17, a `-m slow` gate that deselected all 9
safety tests, and a CSRF route-table walker that walked 0 routes. A test that
asserts "no asset renders the wrong copy" over an empty asset list is the fourth
one waiting to happen, so the lists are measured before they are judged.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from config import settings
from dashboard.app import app
from dashboard.routes import performance
from learning.scoring import CENTRAL_METRIC_BY_PLATFORM
from metrics.collector import MATURATION_DAYS


def _text(html: str) -> str:
    """
    Rendered copy with runs of whitespace collapsed.

    Same helper and same reason as `test_dashboard_approvals.py`: the
    Copywriting Contract fixes what the OPERATOR READS, and HTML collapses
    whitespace before they read it. Asserting against raw source would make
    every reflow a failure while catching no real copy change.
    """
    return " ".join(html.split())


def _asset_card(html: str, asset_name: str) -> str:
    """
    The `<article>` for ONE asset, so a per-asset claim is checked per asset.

    THIS HELPER EXISTS BECAUSE ITS ABSENCE PRODUCED THIS PHASE'S FOURTH VACUOUS
    CHECK, and the story is worth keeping. The first version of
    `test_spend_renders_even_when_the_asset_has_published_nothing` asserted
    `"$42.50" in body` against the WHOLE page. A revert-check that moved the
    spend tile inside the `has_performance` branch -- i.e. that reintroduced
    exactly the all-or-nothing render the test was written to forbid -- left the
    test GREEN, because the panel's portfolio-total lede prints the same figure
    and, on a one-asset portfolio, the portfolio total IS that asset's spend.

    The generalised rule this phase already learned about loops applies just as
    hard to substring matching: a claim about ONE region of a page, asserted
    over the whole page, is satisfied by any other region that happens to
    contain the same text. So the region is extracted first and the claim is
    made inside it.

    Raises rather than returning "" when the card is absent -- a missing card
    returning an empty string would make every `in` assertion below fail for the
    right reason but every `not in` assertion pass for the wrong one.

    Matched against the card's OWN `<h3 id="asset-...-name">` heading, not
    against the first raw occurrence of `asset_name` anywhere on the page.
    Phase 9's project selector (D-66) added a `<select>` to the nav, before
    `<main>`, listing every asset's name in an `<option>` -- so a bare
    `collapsed.find(asset_name)` now finds the dropdown, not the card, on
    every page that renders the selector. Anchoring on the heading tag is the
    fix that survives text appearing anywhere else on the page, the same
    argument this helper's own docstring makes about substring matching.
    """
    collapsed = _text(html)
    heading_suffix = f">{asset_name}</h3>"
    start = collapsed.find(heading_suffix)
    assert start != -1, f"no asset card heading named {asset_name!r} on the page"
    # Walk back to this card's opening <article>, forward to the next one.
    open_at = collapsed.rfind("<article class=\"asset-card\"", 0, start)
    assert open_at != -1, f"{asset_name!r} heading is not inside an asset card"
    next_at = collapsed.find("<article class=\"asset-card\"", start)
    return collapsed[open_at : next_at if next_at != -1 else len(collapsed)]


# ---------------------------------------------------------------------------
# Seeding
# ---------------------------------------------------------------------------


def _seed_asset(conn, slug, name=None):
    return conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, 'active') "
        "RETURNING id",
        (slug, name or slug.replace("-", " ").title()),
    ).fetchone()[0]


def _seed_channel(conn, asset_id, platform="instagram", handle="@perf_ig"):
    return conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, %s, %s, 'active') RETURNING id",
        (asset_id, platform, handle),
    ).fetchone()[0]


def _seed_spend(conn, asset_id, amount, *, days_ago=0):
    conn.execute(
        "INSERT INTO cost_ledger "
        "(asset_id, agent_role, provider, category, amount_usd, recorded_at) "
        "VALUES (%s, 'art_director', 'higgsfield', 'generation', %s, "
        "now() - make_interval(days => %s))",
        (asset_id, Decimal(str(amount)), days_ago),
    )


def _seed_publication(conn, asset_id, channel_id, *, days_ago, key):
    """One published row, `days_ago` old. Returns its id."""
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image', 'published') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    return conn.execute(
        "INSERT INTO publications "
        "(content_item_id, channel_id, idempotency_key, platform_post_id, "
        " ai_disclosed, status, published_at) "
        "VALUES (%s, %s, %s, %s, true, 'published', "
        "        now() - make_interval(days => %s)) RETURNING id",
        (item_id, channel_id, key, f"post-{key}", days_ago),
    ).fetchone()[0]


def _seed_score(conn, publication_id, *, composite, percentile, breakout=False):
    conn.execute(
        "INSERT INTO post_scores "
        "(publication_id, matured_at, percentile_rank, composite_score, breakout) "
        "VALUES (%s, now(), %s, %s, %s)",
        (publication_id, percentile, composite, breakout),
    )


def _seed_reading(conn, publication_id, platform, value):
    conn.execute(
        "INSERT INTO metrics_timeseries (publication_id, metric_name, value) "
        "VALUES (%s, %s, %s)",
        (publication_id, CENTRAL_METRIC_BY_PLATFORM[platform], value),
    )


class CountingConn:
    """
    A connection that answers exactly like the real one and counts statements.

    Wrapping rather than mocking is deliberate: the query still runs against the
    real Postgres and still has to be valid SQL, so this cannot pass by counting
    calls to something that was never going to work. What it adds is the one
    fact no assertion on the rendered HTML can see -- how many round trips the
    page cost.
    """

    def __init__(self, conn):
        self._conn = conn
        self.statements: list[str] = []

    def execute(self, sql, params=None, *args, **kwargs):
        self.statements.append(" ".join(str(sql).split())[:90])
        if params is None:
            return self._conn.execute(sql, *args, **kwargs)
        return self._conn.execute(sql, params, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._conn, name)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def db(clean_b5_tables):
    return clean_b5_tables


@pytest.fixture()
def client(db, monkeypatch):
    """
    A TestClient whose routes read the SUITE's connection, not a fresh pool one.

    The route calls `get_conn()` for itself in production, which is right. In a
    test the seeded rows live on this fixture's connection, so `get_conn` is
    redirected at the module that imports it -- `dashboard.routes.performance` --
    rather than at `db.client`, so nothing else in the process is affected.
    """
    import contextlib

    @contextlib.contextmanager
    def _conn():
        yield db

    monkeypatch.setattr(performance, "get_conn", _conn)
    return TestClient(app)


# ---------------------------------------------------------------------------
# D-54: the cold start is the DEFAULT render, per asset
# ---------------------------------------------------------------------------


def test_no_assets_at_all_renders_its_own_empty_state(client):
    """
    Zero assets is different news from an asset with no data, and says so.

    A shared "no performance data" for both would tell an operator who has not
    loaded the roster that they are waiting for a maturation window, which is a
    window that will never close because nothing was ever published.
    """
    body = _text(client.get("/performance").text)
    assert "No assets yet" in body
    assert "No performance data yet" not in body


def test_the_cold_start_empty_state_is_per_asset_and_names_the_window(client, db):
    """
    D-54 + REQ-004. Two assets, no publications, TWO empty states -- not one.

    The blanket-panel failure this catches is subtle: a single "no data" for the
    whole panel is not obviously wrong on a one-asset portfolio, and becomes
    wrong silently the day a second asset is added.
    """
    _seed_asset(db, "alpha-asset", "Alpha Asset")
    _seed_asset(db, "beta-asset", "Beta Asset")
    _seed_channel(db, _asset_id(db, "alpha-asset"), "tiktok", "@alpha_tt")
    _seed_channel(db, _asset_id(db, "beta-asset"), "instagram", "@beta_ig")

    body = _text(client.get("/performance").text)

    # NON-VACUITY FLOOR. Without this the two assertions below would both hold
    # over a page that rendered no assets at all.
    assert body.count("No performance data yet") == 2, body

    assert (
        "Alpha Asset has published 0 post(s). Metrics mature "
        f"{MATURATION_DAYS['tiktok']} days after a tiktok post — nothing is "
        "scored before its window closes." in body
    )
    assert (
        "Beta Asset has published 0 post(s). Metrics mature "
        f"{MATURATION_DAYS['instagram']} days after a instagram post — nothing "
        "is scored before its window closes." in body
    )


def test_an_asset_with_no_channels_does_not_invent_a_platform(client, db):
    """
    The one case 07-UI-SPEC's copy does not cover, handled without making a fact.

    The contract sentence names a platform and a window. An asset with no
    channels has neither, and filling the blanks with "instagram / 3 days"
    would be a fabricated claim about a channel that does not exist -- the
    laundering failure CLAUDE.md names, in miniature.
    """
    _seed_asset(db, "no-channel-asset", "No Channel Asset")
    body = _text(client.get("/performance").text)

    assert "No Channel Asset has no channels yet" in body
    assert "Metrics mature 3 days after a" not in body
    assert "Metrics mature 10 days after a" not in body


# ---------------------------------------------------------------------------
# The `partial` UI Consideration: the two halves are independent
# ---------------------------------------------------------------------------


def test_spend_renders_even_when_the_asset_has_published_nothing(client, db):
    """
    07-UI-SPEC's `partial` row, and the defect it names.

    Generation ran, money was spent, nothing has published. The all-or-nothing
    render hides a real spend figure behind a cold-start message -- which is the
    exact opposite of what the operator needs, since the number they cannot see
    is the one being charged to them.

    Asserted INSIDE the asset's own card. Asserting `"$42.50" in body` over the
    whole page passes against the all-or-nothing render, because the panel's
    portfolio-total lede prints the same number -- measured, not supposed; that
    is how this file's first draft shipped a vacuous check. See `_asset_card`.
    """
    asset_id = _seed_asset(db, "spendy", "Spendy Asset")
    _seed_channel(db, asset_id, "tiktok", "@spendy_tt")
    _seed_spend(db, asset_id, "42.50")

    card = _asset_card(client.get("/performance").text, "Spendy Asset")

    assert "Spend, last" in card, "the spend half did not render for this asset"
    assert "$42.50" in card, "the spend figure is missing from the asset's tile"
    assert "Spendy Asset has published 0 post(s)" in card, (
        "the performance half did not render its cold-start copy"
    )


def test_a_published_but_unmatured_post_still_reads_as_cold_start(client, db):
    """
    REQ-004, on screen. A post inside its window is NOT scored, and must not
    look scored.

    One TikTok post published yesterday against a 10-day window: published
    count is 1, scored count is 0, so the panel keeps saying "nothing is scored
    before its window closes" rather than showing an empty performance table
    that reads as a zero result.
    """
    asset_id = _seed_asset(db, "fresh", "Fresh Asset")
    channel_id = _seed_channel(db, asset_id, "tiktok", "@fresh_tt")
    _seed_publication(db, asset_id, channel_id, days_ago=1, key="fresh-1")
    _seed_spend(db, asset_id, "10.00")

    card = _asset_card(client.get("/performance").text, "Fresh Asset")

    assert "Fresh Asset has published 1 post(s)." in card
    assert f"Metrics mature {MATURATION_DAYS['tiktok']} days after a tiktok post" in card
    assert "Spend, last" in card and "$10.00" in card


def test_a_scored_post_renders_the_performance_table(client, db):
    """The populated case, so the empty-state assertions above mean something."""
    asset_id = _seed_asset(db, "mature", "Mature Asset")
    channel_id = _seed_channel(db, asset_id, "tiktok", "@mature_tt")
    publication_id = _seed_publication(
        db, asset_id, channel_id, days_ago=20, key="mature-1"
    )
    _seed_score(db, publication_id, composite=0.75, percentile=0.9)
    _seed_reading(db, publication_id, "tiktok", 12345)

    body = _text(client.get("/performance").text)

    assert "Mature Asset has published" not in body, (
        "a scored asset must not render the cold-start copy"
    )
    assert "@mature_tt" in body
    assert "0.75" in body
    assert "12345" in body


def test_one_asset_scored_and_one_cold_render_side_by_side(client, db):
    """
    The mixed portfolio. Neither half of the panel is allowed to suppress the
    other.

    This is the assertion the `partial` backstop row in 07-UI-SPEC asks for,
    stated across assets rather than within one: a populated asset must not make
    the cold one disappear, and a cold one must not make the populated one
    render as empty.
    """
    hot = _seed_asset(db, "hot-asset", "Hot Asset")
    cold = _seed_asset(db, "cold-asset", "Cold Asset")
    hot_channel = _seed_channel(db, hot, "tiktok", "@hot_tt")
    _seed_channel(db, cold, "instagram", "@cold_ig")
    publication_id = _seed_publication(db, hot, hot_channel, days_ago=30, key="hot-1")
    _seed_spend(db, cold, "5.00")
    _seed_score(db, publication_id, composite=0.5, percentile=0.5)

    html = client.get("/performance").text
    assert _text(html).count("No performance data yet") == 1, html

    hot_card = _asset_card(html, "Hot Asset")
    cold_card = _asset_card(html, "Cold Asset")

    # The populated asset shows a table and no cold-start copy.
    assert "@hot_tt" in hot_card
    assert "No performance data yet" not in hot_card

    # The cold asset shows BOTH halves: a real spend tile AND the cold copy.
    assert "Cold Asset has published 0 post(s)" in cold_card
    assert "Spend, last" in cold_card and "$5.00" in cold_card


# ---------------------------------------------------------------------------
# D-66: the project selector scopes to ONE asset -- proven with TWO assets
# ---------------------------------------------------------------------------


def _no_asset_card(html: str, asset_name: str) -> None:
    """
    The mirror of `_asset_card`: proves NO card renders for `asset_name`.

    Anchored on the same `<h3 id="asset-...-name">...</h3>` heading
    `_asset_card` matches on, for the identical reason -- the nav selector this
    plan adds (D-66) lists every asset's NAME in a `<select>`'s `<option>`,
    before `<main>`, so a bare "name not in body" check would be false by
    construction on a page that renders the selector correctly. What must be
    absent is the DATA CARD -- the actual leak T-09-01 names -- not the
    navigation option that lets an operator switch to it.
    """
    collapsed = _text(html)
    assert f">{asset_name}</h3>" not in collapsed, (
        f"{asset_name!r} has a card heading rendered on a page scoped to a "
        "different asset"
    )


def test_asset_selector_two_asset_containment_html(client, db):
    """
    Criterion 1's control, and the whole reason this plan exists.

    Production has exactly ONE asset (D-63.3), so a one-asset test
    STRUCTURALLY CANNOT detect cross-asset leakage -- it would pass against
    completely broken scoping just as readily as against correct scoping.
    Two seeded, distinguishable assets are the only fixture that can tell
    "correctly scoped" from "coincidentally correct".

    Checked against the DATA -- each asset's own card, its spend figure, its
    channel handle -- never against a bare "name not in body". The nav
    selector legitimately lists every asset's name so the operator can switch
    projects; asserting a name is absent from the WHOLE page would be false by
    design on a correctly-rendered selector, not evidence of a leak. See
    `_no_asset_card`.
    """
    asset_a = _seed_asset(db, "containment-alpha", "Containment Alpha")
    asset_b = _seed_asset(db, "containment-beta", "Containment Beta")
    _seed_channel(db, asset_a, "tiktok", "@alpha_tt")
    _seed_channel(db, asset_b, "instagram", "@beta_ig")
    _seed_spend(db, asset_a, "11.11")
    _seed_spend(db, asset_b, "22.22")

    # NON-VACUITY FLOOR. The seeded fixture must actually be two DIFFERENT
    # assets with two DIFFERENT spend amounts, or every containment assertion
    # below could hold vacuously against a fixture bug rather than against
    # working scoping.
    assert "Containment Alpha" != "Containment Beta"
    assert Decimal("11.11") != Decimal("22.22")

    scoped_to_a = client.get(f"/performance?asset_id={asset_a}").text
    card_a = _asset_card(scoped_to_a, "Containment Alpha")
    assert "$11.11" in card_a, "asset A's own spend did not render in its card"
    _no_asset_card(scoped_to_a, "Containment Beta")
    assert "$22.22" not in _text(scoped_to_a), (
        "asset B's spend figure leaked into a response scoped to asset A"
    )
    assert "@beta_ig" not in _text(scoped_to_a), (
        "asset B's channel handle leaked into a response scoped to asset A"
    )

    scoped_to_b = client.get(f"/performance?asset_id={asset_b}").text
    card_b = _asset_card(scoped_to_b, "Containment Beta")
    assert "$22.22" in card_b, "asset B's own spend did not render in its card"
    _no_asset_card(scoped_to_b, "Containment Alpha")
    assert "$11.11" not in _text(scoped_to_b), (
        "asset A's spend figure leaked into a response scoped to asset B"
    )
    assert "@alpha_tt" not in _text(scoped_to_b), (
        "asset A's channel handle leaked into a response scoped to asset B"
    )


def test_asset_selector_two_asset_containment_rows(db):
    """
    The unit-level companion, direct on `performance_rows` -- no HTTP, no
    template, so a template-layer coincidence (this file's own fourth-vacuous-
    check story, in `_asset_card`'s docstring) cannot produce a false pass
    here. Also the regression proof for the unscoped default: `asset_id=None`
    (or omitted) must still return both assets, unchanged from before this
    plan.
    """
    asset_a = _seed_asset(db, "rows-alpha", "Rows Alpha")
    asset_b = _seed_asset(db, "rows-beta", "Rows Beta")
    _seed_spend(db, asset_a, "5.00")
    _seed_spend(db, asset_b, "9.00")

    scoped = performance.performance_rows(db, asset_id=asset_a)
    assert len(scoped["assets"]) == 1, scoped["assets"]
    assert scoped["assets"][0]["asset_id"] == asset_a

    both = performance.performance_rows(db)
    assert len(both["assets"]) == 2, both["assets"]
    assert {a["asset_id"] for a in both["assets"]} == {asset_a, asset_b}


# ---------------------------------------------------------------------------
# The batching discipline, counted
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("asset_count", [1, 6])
def test_the_whole_portfolio_costs_two_queries_regardless_of_asset_count(
    db, asset_count
):
    """
    The cost model, made a test rather than a comment.

    `ops/submit.py` states the rule: Supabase is across the network and per-row
    chatter is what this project was told to design around. A per-asset loop is
    the natural way to write this view, reads perfectly well, and turns a page
    refresh into 2N round trips over Tailscale.

    Parameterised over two portfolio sizes on purpose -- a single size cannot
    distinguish "two queries" from "two queries per asset" when N is 1.
    """
    for index in range(asset_count):
        asset_id = _seed_asset(db, f"batched-{index}", f"Batched {index}")
        _seed_channel(db, asset_id, "instagram", f"@batched_{index}")
        _seed_spend(db, asset_id, "1.00")

    counting = CountingConn(db)
    result = performance.performance_rows(counting)

    # NON-VACUITY FLOOR, in both directions: the call has to have actually
    # produced the asset rows, or "at most 2 queries" would be satisfied by a
    # function that ran none and returned nothing.
    assert len(result["assets"]) == asset_count, result["assets"]
    assert counting.statements, "no statement was issued at all"

    assert len(counting.statements) == 2, (
        f"{len(counting.statements)} statements for {asset_count} asset(s); the "
        "panel must be batched across the whole portfolio:\n  "
        + "\n  ".join(counting.statements)
    )


# ---------------------------------------------------------------------------
# The cap is READ, never restated
# ---------------------------------------------------------------------------


def test_proximity_to_cap_is_computed_against_the_configured_invariant(db, monkeypatch):
    """
    Changing the invariant changes the number on screen.

    A hardcoded cap would produce a plausible percentage that silently stops
    describing the breaker the moment an operator edits `invariants.yaml` --
    and the operator would be reading a bar that says 40% while the next stage
    launch is refused.
    """
    asset_id = _seed_asset(db, "capped", "Capped Asset")
    _seed_spend(db, asset_id, "150.00")

    monkeypatch.setattr(
        settings, "get_spend_cap", lambda **_: (Decimal("300"), 7)
    )
    at_300 = performance.performance_rows(db)

    monkeypatch.setattr(
        settings, "get_spend_cap", lambda **_: (Decimal("150"), 7)
    )
    at_150 = performance.performance_rows(db)

    assert len(at_300["assets"]) == 1 and len(at_150["assets"]) == 1
    assert round(at_300["assets"][0]["pct_of_cap"]) == 50
    assert round(at_150["assets"][0]["pct_of_cap"]) == 100


def test_the_window_comes_from_the_cap_not_from_a_local_constant(db, monkeypatch):
    """
    `get_spend_cap` returns amount AND window together because $300/7d and
    $300/30d are different breakers wearing the same number. This panel must
    honour the pair, so a spend outside the window is excluded from the tile.
    """
    asset_id = _seed_asset(db, "windowed", "Windowed Asset")
    _seed_spend(db, asset_id, "20.00", days_ago=0)
    _seed_spend(db, asset_id, "80.00", days_ago=14)

    monkeypatch.setattr(settings, "get_spend_cap", lambda **_: (Decimal("300"), 7))
    inside_7 = performance.performance_rows(db)["assets"][0]["spend"]

    monkeypatch.setattr(settings, "get_spend_cap", lambda **_: (Decimal("300"), 30))
    inside_30 = performance.performance_rows(db)["assets"][0]["spend"]

    assert inside_7 == Decimal("20.0000"), inside_7
    assert inside_30 == Decimal("100.0000"), inside_30


def test_the_portfolio_total_equals_the_sum_the_breaker_sees(db, monkeypatch):
    """
    `rolling_spend(None, ...)` sums the WHOLE ledger, and that is what an
    unattributed run is held to. The panel's portfolio figure must be that
    number exactly, or the operator is reading a total the breaker does not use.

    Compared against the real `db.spend_guard.rolling_spend`, not against a
    second sum written here -- a restated sum would agree by construction.
    """
    from db.spend_guard import rolling_spend

    first = _seed_asset(db, "port-a", "Port A")
    second = _seed_asset(db, "port-b", "Port B")
    _seed_spend(db, first, "12.34")
    _seed_spend(db, second, "7.66")

    monkeypatch.setattr(settings, "get_spend_cap", lambda **_: (Decimal("300"), 7))
    result = performance.performance_rows(db)

    assert len(result["assets"]) == 2
    assert result["portfolio_spend"] == rolling_spend(db, None, 7)
    assert result["portfolio_spend"] == Decimal("20.0000")


def test_an_unset_cap_is_reported_as_a_refusal_not_as_an_empty_panel(client, db, monkeypatch):
    """
    REQ-009 fail-closed, on screen.

    With no cap configured every stage launch is ALREADY being refused. A panel
    that rendered a blank tile would describe a stopped system as a quiet one --
    the same defect class as a health panel that cannot tell "0 findings" from
    "never ran".
    """
    _seed_asset(db, "uncapped", "Uncapped Asset")

    def _raise(**_):
        raise settings.InvariantNotSet("spend_cap_usd is null")

    monkeypatch.setattr(settings, "get_spend_cap", _raise)
    body = _text(client.get("/performance").text)

    assert "no spend cap is configured" in body
    assert "every pipeline stage is being refused" in body


# ---------------------------------------------------------------------------
# The panel is a READER
# ---------------------------------------------------------------------------


def test_the_performance_module_declares_no_state_changing_route():
    """
    A report that can also act is a report an operator has to read twice.

    Walked over the router's real route table with a non-vacuity floor, because
    07-01's CSRF walker was green while inspecting an empty list -- the third
    vacuous check this phase produced.
    """
    methods = set()
    routes = [r for r in performance.router.routes if hasattr(r, "methods")]
    assert routes, "the performance router exposes no inspectable route at all"
    for route in routes:
        methods |= set(route.methods)
    assert methods <= {"GET", "HEAD"}, methods


def test_the_maturation_window_is_imported_not_restated():
    """
    REQ-004's numbers live in `metrics/collector.py` and nowhere else.

    A second copy anywhere could drift away from the one the collector obeys,
    and the panel would tell the operator a post was ready to judge before the
    collector agreed.

    Scanned over BOTH files this view is made of -- the reporting query and the
    route -- because moving the SQL into `ops/reporting.py` is exactly the kind
    of refactor that leaves a check pointing at the file the number is no longer
    in, and a scan of the wrong file passes for the wrong reason.
    """
    files = [
        settings.REPO_ROOT / "ops" / "reporting.py",
        settings.REPO_ROOT / "dashboard" / "routes" / "performance.py",
    ]
    assert all(p.is_file() for p in files), files

    for path in files:
        source = path.read_text(encoding="utf-8")
        body = source.split('"""', 2)[2]  # skip the module docstring
        for literal in (str(v) for v in set(MATURATION_DAYS.values())):
            assert f"days => {literal}" not in body, (path, literal)

    reporting = files[0].read_text(encoding="utf-8")
    assert "from metrics.collector import" in reporting
    assert "MATURATION_DAYS" in reporting


def test_the_dashboard_opens_no_sql_of_its_own():
    """
    The rule 07-02 wrote and this plan very nearly broke.

    `dashboard/__init__.py` says the package is a CALLER of the business logic,
    never a home for it, and 07-02's route walker fails on any `execute` call in
    it -- reads included. The first draft of this view put two SELECTs straight
    into the route, and the honest reason the guard is right is that those
    queries DECIDE things: which publications count as matured is REQ-004, which
    spend counts toward the cap is REQ-009's window. A decision made inside a
    route is a decision only the web surface obeys.

    Duplicated here rather than left to `test_dashboard_graduation.py` alone
    because that test's name is about the autonomy column; nobody adding a
    reporting query would think to read it.
    """
    import ast

    paths = sorted((settings.REPO_ROOT / "dashboard").rglob("*.py"))
    assert paths, "the dashboard package scan found no files"

    offenders = []
    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and (
                getattr(node.func, "attr", None) in ("execute", "executemany")
            ):
                offenders.append(f"{path.name}:{node.lineno}")
    assert not offenders, offenders


def _asset_id(conn, slug):
    return conn.execute(
        "SELECT id FROM assets WHERE slug = %s", (slug,)
    ).fetchone()[0]
