"""
The autonomy panel, and the one action on it.

WHY THIS FILE EXISTS AT ALL is worth stating, because the plan did not ask for
it. 07-02's Task 3 names `pytest tests/test_dashboard_approvals.py -q` as its
verification -- a module written by 07-01 that imports nothing from
`dashboard/routes/graduation.py` and would pass identically if this route had
never been written. That is the same defect Wave 1 found in this phase's
criterion-1 gate (`tests/test_outbox.py -k approve`, which selects zero tests
and reports PASS): a command that is green whether or not the work happened.
So the plan's command is still run, as a regression gate on the router
registration, and THIS file is the actual evidence.

What it asserts, in pairs, on `test_dashboard_approvals.py`'s own pattern:

  * the force-gate worked (the column moved, the event exists), and
  * it worked THROUGH `ops.graduation.demote` rather than through a
    dashboard-local UPDATE -- which is what
    `test_the_route_never_writes_the_autonomy_column_itself` and the
    `reason='operator_forced'` assertion are for. Without them, a route that
    carefully reimplemented the level write with no event row would pass
    everything else here.
"""

from __future__ import annotations

import ast
import pathlib

import pytest
from fastapi.testclient import TestClient

from dashboard.app import app
from dashboard.auth import CSRF_HEADER, csrf_token
from ops.graduation import (
    DEMOTED_BY_OPERATOR,
    GATED,
    UNATTENDED,
    autonomy_level_for,
    channel_autonomy_rows,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent

SAME_ORIGIN = "http://testserver"


def _seed_asset(conn, slug="autonomy-asset"):
    return conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) RETURNING id",
        (slug, "Autonomy Asset", "active"),
    ).fetchone()[0]


def _seed_channel(
    conn,
    asset_id,
    *,
    handle="@auto_ig",
    platform="instagram",
    autonomy_level=None,
    status="active",
):
    return conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status, autonomy_level) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (asset_id, platform, handle, status, autonomy_level),
    ).fetchone()[0]


def _force_gate(client, channel_id):
    return client.post(
        f"/graduation/{channel_id}/gate",
        headers={CSRF_HEADER: csrf_token(), "Origin": SAME_ORIGIN},
    )


@pytest.fixture()
def portfolio(clean_b5_tables):
    """One asset, one unattended channel and one gated channel."""
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    raised = _seed_channel(
        conn, asset_id, handle="@raised", platform="instagram",
        autonomy_level=UNATTENDED,
    )
    still_gated = _seed_channel(
        conn, asset_id, handle="@waiting", platform="facebook",
        autonomy_level=GATED,
    )
    return conn, asset_id, raised, still_gated


# ---------------------------------------------------------------------------
# The read
# ---------------------------------------------------------------------------


def test_the_panel_shows_every_channels_level(portfolio):
    """
    The operator can see the state of the whole portfolio, per channel (D-58).

    Both words are asserted, not just the colour classes: severity is never
    colour alone, so a badge that lost its text would be unreadable in greyscale
    and to a screen reader while still passing a class-name check.
    """
    with TestClient(app) as client:
        body = client.get("/graduation").text

    assert "@raised" in body
    assert "@waiting" in body
    assert "Unattended" in body
    assert "Gated" in body
    assert "badge-unattended" in body
    assert "badge-gated" in body


def test_an_unattended_badge_discloses_that_the_behaviour_is_not_wired_yet(
    portfolio,
):
    """
    WINDOWS #45 and #46, disclosed on the screen instead of only in a ledger.

    The badge says "Unattended". Today that is a STORED LEVEL WITH NO BEHAVIOUR
    BEHIND IT: `ops.submit.submit_variant` routes every channel through
    `approve_and_begin`, so an unattended channel still waits for a human, and
    `ops.graduation.review_channel` has no scheduled caller, so nothing promotes
    a channel that has earned it.

    Both gaps are fail-CLOSED and neither is dangerous. What makes them worth
    rendering is that they are otherwise INVISIBLE from this panel -- an
    operator reading "Unattended" beside a system that keeps asking concludes
    the machinery is broken, which is the same screen-and-system disagreement
    `channel_autonomy_rows` already refuses to produce for the stored-vs-
    effective case, one level up.

    07-06 did NOT close them: wiring unattended publishing is a change to the
    single most safety-critical path in the system (REQ-001/002/010), and this
    plan ran unattended with no operator to review it. Disclosing is what a
    plan that cannot responsibly fix something owes the person who can.
    """
    with TestClient(app) as client:
        body = " ".join(client.get("/graduation").text.split())

    assert "badge-unattended" in body, "fixture assumption broken"
    assert "unattended publishing is not wired yet" in body
    assert "every post still waits for your approval" in body


def test_a_fully_gated_portfolio_is_not_warned_about_a_gap_it_does_not_have(
    clean_b5_tables,
):
    """
    The caveat above appears only where it applies.

    A permanent warning nobody is affected by is a warning everybody learns to
    skip -- and this dashboard's whole severity discipline depends on the
    operator still reading the amber ones.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    _seed_channel(conn, asset_id, handle="@only_gated", autonomy_level=GATED)

    with TestClient(app) as client:
        body = client.get("/graduation").text

    assert "@only_gated" in body, "fixture assumption broken"
    assert "not wired yet" not in body


def test_the_panel_renders_the_designed_empty_state(clean_b5_tables):
    """
    D-54's default. A bare table with no rows is indistinguishable from a page
    that failed to load, and this system has no asset roster yet.
    """
    with TestClient(app) as client:
        body = client.get("/graduation").text

    assert "No channels configured yet" in body
    assert "<table" not in body


def test_the_panel_shows_the_effective_level_not_the_stored_column(clean_b5_tables):
    """
    The row that makes this panel honest rather than merely present.

    `'UNATTENDED'` is treated as GATED by every code path in this system
    (`autonomy_level_for` matches exactly, deliberately). A panel that rendered
    the raw column would tell the operator the channel is unattended while the
    publish path keeps asking them to approve every post -- a screen and a
    system disagreeing while both behave exactly as written, which is the
    hardest class of bug to diagnose from the outside.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (asset_id, "instagram", "@typo", "active"),
    ).fetchone()[0]
    # Written past the CHECK constraint the way a hand-run UPDATE at 2am on a
    # database that has not seen 017 would: the reader is the enforcement there.
    conn.execute(
        "ALTER TABLE channels DROP CONSTRAINT IF EXISTS channels_autonomy_level_check"
    )
    try:
        conn.execute(
            "UPDATE channels SET autonomy_level = %s WHERE id = %s",
            ("UNATTENDED", channel_id),
        )
        assert autonomy_level_for(conn, channel_id) == GATED

        with TestClient(app) as client:
            body = client.get("/graduation").text

        assert "badge-gated" in body
        assert "badge-unattended" not in body
        # ...and it SAYS so, rather than quietly rendering the safe answer. An
        # operator who believes this channel is unattended needs to find out
        # why nothing is publishing on its own.
        assert "WARNING" in body
        assert "UNATTENDED" in body
    finally:
        # Repair the row BEFORE re-attaching the constraint. `ADD CONSTRAINT`
        # validates every existing row, so leaving the malformed value in place
        # would make the restore fail and leave the shared test database without
        # 017's constraint for every later test -- a cleanup that quietly
        # disables the thing it was cleaning up after.
        conn.execute(
            "UPDATE channels SET autonomy_level = %s WHERE id = %s",
            (GATED, channel_id),
        )
        conn.execute(
            "ALTER TABLE channels ADD CONSTRAINT channels_autonomy_level_check "
            "CHECK (autonomy_level IN ('gated', 'unattended'))"
        )


def test_no_force_gate_control_is_offered_on_an_already_gated_channel(portfolio):
    """
    07-UI-SPEC forbids dead controls: an action that would change nothing
    observable is not offered, it is absent. A button that appears to do
    something and does not is how an operator stops trusting the panel.
    """
    conn, _asset_id, raised, still_gated = portfolio
    with TestClient(app) as client:
        body = client.get("/graduation").text

    assert f'action="/graduation/{raised}/gate"' in body
    assert f'action="/graduation/{still_gated}/gate"' not in body


def test_a_hostile_handle_is_escaped(clean_b5_tables):
    """
    T-07-04. Channel handles are operator-entered and asset-roster-sourced, and
    this panel is the first surface that renders them. Autoescaping is on and
    nothing in these templates turns it off; this is the runtime witness.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    _seed_channel(
        conn, asset_id, handle="<script>alert(1)</script>", autonomy_level=UNATTENDED
    )
    with TestClient(app) as client:
        body = client.get("/graduation").text

    assert "<script>alert(1)</script>" not in body
    assert "&lt;script&gt;" in body


# ---------------------------------------------------------------------------
# D-66: the project selector scopes to ONE asset -- proven with TWO assets
# ---------------------------------------------------------------------------


def test_channel_autonomy_rows_carries_asset_id(clean_b5_tables):
    """
    T-09-07's SQL fix. `_AUTONOMY_PANEL_SQL` did not select `c.asset_id` before
    this plan, so `channel_autonomy_rows` could not be scoped by asset at all --
    the one read D-66 flagged as needing a schema-level change first.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    channel_id = _seed_channel(conn, asset_id)

    row = next(r for r in channel_autonomy_rows(conn) if r["channel_id"] == channel_id)
    assert row["asset_id"] == asset_id


def test_graduation_context_scopes_rows_by_asset_id(clean_b5_tables):
    """
    The unit-level companion, direct on `graduation_context` -- no HTTP, no
    template, so a template-layer coincidence cannot produce a false pass here.
    Also the regression proof for the unscoped default: omitting `asset_id`
    must still return every channel, unchanged from before this plan.
    """
    from dashboard.routes.graduation import graduation_context

    conn = clean_b5_tables
    asset_a = _seed_asset(conn, slug="rows-alpha")
    asset_b = _seed_asset(conn, slug="rows-beta")
    _seed_channel(conn, asset_a, handle="@rows_alpha_ig", platform="instagram")
    _seed_channel(conn, asset_b, handle="@rows_beta_fb", platform="facebook")

    scoped = graduation_context(conn, asset_id=asset_a)["channel_rows"]
    assert len(scoped) == 1, scoped
    assert scoped[0]["asset_id"] == asset_a

    both = graduation_context(conn)["channel_rows"]
    assert len(both) == 2, both
    assert {r["asset_id"] for r in both} == {asset_a, asset_b}


def test_the_panel_scopes_to_asset_id_with_two_asset_containment(clean_b5_tables):
    """
    Criterion T-09-07's control. Production has exactly one asset (D-63.3), so
    a one-asset test structurally cannot detect cross-asset leakage -- it would
    pass against completely broken scoping just as readily as against correct
    scoping. Two seeded, distinguishable assets are the only fixture that can
    tell "correctly scoped" from "coincidentally correct".
    """
    conn = clean_b5_tables
    asset_a = _seed_asset(conn, slug="autonomy-alpha")
    asset_b = _seed_asset(conn, slug="autonomy-beta")
    channel_a = _seed_channel(
        conn, asset_a, handle="@alpha_ig", platform="instagram",
        autonomy_level=UNATTENDED,
    )
    channel_b = _seed_channel(
        conn, asset_b, handle="@beta_fb", platform="facebook",
        autonomy_level=GATED,
    )

    # NON-VACUITY FLOOR. The seeded fixture must actually be two DIFFERENT
    # assets with two DIFFERENT channels, or every containment assertion below
    # could hold vacuously.
    assert channel_a != channel_b
    assert asset_a != asset_b

    with TestClient(app) as client:
        scoped_to_a = client.get(f"/graduation?asset_id={asset_a}").text
        scoped_to_b = client.get(f"/graduation?asset_id={asset_b}").text

    assert "@alpha_ig" in scoped_to_a, "asset A's own channel did not render"
    assert "@beta_fb" not in scoped_to_a, (
        "asset B's channel handle leaked into a response scoped to asset A"
    )

    assert "@beta_fb" in scoped_to_b, "asset B's own channel did not render"
    assert "@alpha_ig" not in scoped_to_b, (
        "asset A's channel handle leaked into a response scoped to asset B"
    )


# ---------------------------------------------------------------------------
# The one action
# ---------------------------------------------------------------------------


def test_force_to_gated_demotes_through_the_real_graduation_function(portfolio):
    """
    Both halves: the level moved, AND it moved through `ops.graduation.demote`.

    The second half is carried by the event assertions. A dashboard-local
    `UPDATE channels SET autonomy_level` would satisfy the first assertion
    perfectly and leave no forensic record of who gated the channel or when --
    which is exactly the state an operator reviewing a quiet channel next month
    cannot recover from.
    """
    conn, _asset_id, raised, _still_gated = portfolio

    with TestClient(app) as client:
        response = _force_gate(client, raised)

    assert response.status_code == 200
    assert autonomy_level_for(conn, raised) == GATED

    detail = conn.execute(
        "SELECT detail FROM events WHERE category = 'graduation.demoted' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    assert detail["channel_id"] == raised
    assert detail["from_level"] == UNATTENDED
    assert detail["reason"] == DEMOTED_BY_OPERATOR
    assert detail["changed"] is True

    # The dashboard-scoped row too: `graduation.demoted` says the level moved,
    # this says the request came through the web surface (T-07-05's shape).
    assert (
        conn.execute(
            "SELECT count(*) FROM events WHERE category = 'dashboard.force_gated'"
        ).fetchone()[0]
        == 1
    )


def test_the_operators_own_demotion_is_distinguishable_from_an_automatic_one(
    portfolio,
):
    """
    `operator_forced`, never a shared reason string.

    An operator reviewing why a channel is gated needs to tell "the safety gate
    caught something" from "I did this myself last Tuesday". A single reason
    vocabulary for both would make those the same row, and the answer to the
    only question worth asking would be unrecoverable.
    """
    conn, _asset_id, raised, _still_gated = portfolio
    with TestClient(app) as client:
        body = _force_gate(client, raised).text

    assert DEMOTED_BY_OPERATOR != "safety_gate_failed"
    row = next(r for r in channel_autonomy_rows(conn) if r["channel_id"] == raised)
    assert row["last_transition"] == "graduation.demoted"
    assert row["last_transition_reason"] == DEMOTED_BY_OPERATOR

    # The returned fragment is the row, re-read -- so a reload shows the same
    # thing the swap just showed.
    assert "badge-gated" in body
    assert "badge-demoted" in body


def test_the_swapped_fragment_says_the_operator_did_it(portfolio):
    """
    Fragment-not-status: the outcome lives in the markup, never the status line.
    """
    conn, _asset_id, raised, _still_gated = portfolio
    with TestClient(app) as client:
        response = _force_gate(client, raised)

    assert response.status_code == 200
    assert "Gated by you" in response.text
    assert "@raised" in response.text


def test_a_forged_force_gate_is_refused_and_writes_nothing(portfolio):
    """
    D-57's primary threat, at the new route.

    Both halves asserted, because only the second protects the channel: a 403
    returned AFTER the level had already changed would satisfy a status-code
    check while having already altered the governance state. `require_csrf` is a
    dependency, so it runs before the handler body -- this is the witness.
    """
    conn, _asset_id, raised, _still_gated = portfolio

    with TestClient(app) as client:
        response = client.post(f"/graduation/{raised}/gate")

    assert response.status_code == 403
    assert autonomy_level_for(conn, raised) == UNATTENDED
    assert (
        conn.execute(
            "SELECT count(*) FROM events WHERE category = 'graduation.demoted'"
        ).fetchone()[0]
        == 0
    )


def test_force_gating_a_channel_that_no_longer_exists_reports_it_in_the_fragment(
    clean_b5_tables,
):
    """
    A stale page after a channel was removed. 200 with an explanation, not a
    404: a 404 leaves the operator's row showing stale state with no account of
    why, which is the failure fragment-not-status exists to prevent.
    """
    with TestClient(app) as client:
        response = _force_gate(client, 987654321)

    assert response.status_code == 200
    assert "no longer exists" in response.text
    assert "Nothing was changed" in response.text


# ---------------------------------------------------------------------------
# Structural -- the rule a later plan's new route inherits without reading this
# ---------------------------------------------------------------------------


def test_the_route_never_writes_the_autonomy_column_itself():
    """
    The governance analogue of `test_the_dashboard_layer_never_writes_
    publications_itself`.

    `ops.graduation.demote` is the one place the event row, the idempotency and
    the `from_level` capture live. A route that wrote the column directly would
    change a live channel's autonomy with no forensic record -- and it would
    pass every behavioural test in this file except this one.

    Walks the whole `dashboard/` package, not just this route, so a later
    plan's new surface inherits the rule.
    """
    offenders = []
    for path in sorted((REPO_ROOT / "dashboard").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        relative = path.relative_to(REPO_ROOT).as_posix()
        for line_number, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if "autonomy_level" in stripped and (
                "UPDATE" in stripped.upper() or "INSERT" in stripped.upper()
            ):
                offenders.append(f"{relative}:{line_number}")

        for node in ast.walk(ast.parse(text)):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = getattr(func, "attr", None) or getattr(func, "id", None)
            if name in ("execute", "executemany"):
                offenders.append(
                    f"{relative}:{node.lineno} -- the dashboard opens no SQL of "
                    f"its own; read through ops/, write through ops/"
                )

    assert not offenders, (
        "the dashboard layer touches channel state directly: " + "; ".join(offenders)
    )


def test_the_force_gate_route_is_registered_and_carries_the_csrf_dependency():
    """
    Walks the LIVE route table rather than the source text.

    A router that was written but never `include_router`'d would pass a grep of
    `dashboard/app.py` and serve nothing; a POST decorated without the
    dependency would pass a grep for `require_csrf` appearing in the file.

    Uses `test_dashboard_csrf.api_routes` rather than iterating `app.routes`
    directly, and that is not a style choice: under fastapi 0.141.1 the naive
    walk sees only opaque `_IncludedRouter` wrappers and finds nothing. Writing
    this assertion is what surfaced that the 07-01 CSRF walker had been vacuous
    since the day it was written -- see that function's docstring.
    """
    from dashboard.auth import require_csrf
    from tests.test_dashboard_csrf import api_routes

    routes = {route.path: route for route in api_routes(app)}
    assert "/graduation" in routes
    assert "/graduation/{channel_id}/gate" in routes

    gate = routes["/graduation/{channel_id}/gate"]
    assert gate.methods == {"POST"}
    assert require_csrf in {
        getattr(d, "call", None) for d in gate.dependant.dependencies
    }, "the force-gate route does not carry the shared CSRF dependency"
