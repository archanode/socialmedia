"""
Cost & Performance: what each asset has spent, and what it earned for it.

READ-ONLY. There is no state-changing route in this module and there must never
be one -- everything here is a report, and a report that can also act is a
report an operator has to read twice.

A CALLER, with no SQL of its own
-------------------------------
The two statements this view needs live in `ops/reporting.py`, not here.
`dashboard/__init__.py` states the rule -- "this package is a CALLER of the
business logic, never a home for it" -- and
`tests/test_dashboard_graduation.py::test_the_route_never_writes_the_autonomy_
column_itself` walks the whole package and fails on ANY `execute` call, reads
included.

That looked strict for a SELECT until this plan wrote one. The queries DECIDE
things: which publications count as matured is REQ-004, which spend counts
toward the cap is REQ-009's window. A decision made inside a route is a decision
only the web surface obeys, and the next caller -- a CLI report, a Telegram
digest -- would arrive at its own answer.

Two queries, always, for the whole portfolio
--------------------------------------------
`ops/submit.py` states the discipline this view is bound by: "Supabase is across
the network... per-row chatter is the cost model this project was told to design
around". A per-asset loop issuing one query per asset is the natural way to write
this and it is the wrong one -- with ten assets it is twenty round trips over
Tailscale for a page the operator refreshes on a phone.

So there are exactly two statements regardless of how many assets exist, and
`tests/test_dashboard_performance.py::test_the_whole_portfolio_costs_two_
queries_regardless_of_asset_count` counts them through a wrapper rather than
inspecting the SQL by eye. A third query added later fails that test on the day
it is added.

The two halves of an asset are independent
------------------------------------------
07-UI-SPEC's `partial` row: an asset with generation spend and nothing published
yet is the NORMAL state of this system today, not an edge case. Its spend tile
must render at full fidelity while its performance table renders the cold-start
copy -- never an all-or-nothing "no data for this asset" that hides a real
number the operator is paying for.

Numbers this module refuses to invent
-------------------------------------
* The cap comes from `config.settings.get_spend_cap()`, never a literal here.
  It returns the amount AND the window together because $300/7d and $300/30d are
  different circuit breakers wearing the same number, and this view compares
  against exactly the pair `db/spend_guard.py` enforces -- including its `>`
  boundary, so the percentage on screen is the percentage the breaker sees.
* The maturation windows come from `metrics.collector.MATURATION_DAYS`
  (REQ-004). A second copy of "10 days TikTok, 3 days Instagram" in this file
  would be a number that could drift away from the one the collector obeys, and
  the operator would be told a post was ready to judge before it was.
* The headline reach figure is read through
  `learning.scoring.CENTRAL_METRIC_BY_PLATFORM` -- the ONE documented place the
  cross-platform "views" mapping lives (D-44). This module does not decide that
  TikTok views and Instagram reach are the same thing; it asks the module that
  already owns the question.
"""

from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from config import settings
from dashboard.asset_scope import resolve_selected_asset, scope_by_asset
from dashboard.auth import csrf_token
from db.client import get_conn
from ops.reporting import asset_spend_rows, channel_performance_rows, list_assets

__all__ = ["performance_view", "router"]

router = APIRouter()


def _pct_of_cap(spend: Decimal, cap: Decimal) -> float:
    """
    Spend as a percentage of the cap. Never divides by zero, never caps at 100.

    Not clamped on purpose: a cap of 0 is a stopped system and a spend ABOVE the
    cap is a real state (the breaker refuses the next launch, it does not
    reverse the spend already recorded). Showing 118% is the honest render;
    showing 100% would hide the overshoot behind a full bar.
    """
    if cap <= 0:
        return 0.0
    return float(spend / cap * 100)


def performance_rows(conn, *, asset_id: int | None = None) -> dict:
    """
    Everything the Cost & Performance panel renders, in two round trips.

    Returns a dict with `assets`, `cap_usd`, `window_days`, `portfolio_spend`
    and `portfolio_pct`. The portfolio total is summed in PYTHON rather than
    asked for in a third query, and that is exact rather than a shortcut:
    `cost_ledger.asset_id` is NOT NULL, so the sum of the per-asset sums IS the
    whole ledger -- the same number `db.spend_guard.rolling_spend(None, ...)`
    returns for an unattributed run. Decimal throughout; a float sum here would
    put binary rounding error into the one number that decides whether this
    system is allowed to keep spending money.

    `asset_id`, keyword-only, defaults to `None` -- the whole-portfolio render
    that `dashboard/routes/home.py`'s existing `performance_context(conn)` call
    keeps getting with zero edits to that module. When given, the two queries
    still run unscoped (D-66: scoping the SQL itself would change the composed
    home page's "two queries, whole portfolio" contract) and
    `dashboard.asset_scope.scope_by_asset` filters the ALREADY-FETCHED rows
    before this function sums or groups anything -- so `portfolio_spend` and
    `portfolio_pct`, despite the name, become that one asset's totals when
    scoped. The template distinguishes scope via `selected_asset`, not via
    renamed keys.

    Raises:
        settings.InvariantNotSet: no cap is configured. Deliberately NOT caught
            here. An unset cap is not an unlimited cap, and a panel that
            rendered "-- %" against a missing invariant would report the
            governance hole as a formatting quirk. The route above turns it into
            a visible refusal instead.
    """
    cap_usd, window_days = settings.get_spend_cap()

    spend_rows = scope_by_asset(asset_spend_rows(conn, window_days), asset_id)
    by_asset: dict[int, list[dict]] = {}
    for row in scope_by_asset(channel_performance_rows(conn), asset_id):
        by_asset.setdefault(row["asset_id"], []).append(row)

    assets = []
    portfolio_spend = Decimal("0")
    for row in spend_rows:
        asset_id, name, slug, status = (
            row["asset_id"], row["name"], row["slug"], row["status"]
        )
        spend = row["spend"]
        portfolio_spend += spend
        channels = by_asset.get(asset_id, [])
        published = sum(c["published"] for c in channels)
        scored = sum(c["scored"] for c in channels)
        assets.append(
            {
                "asset_id": asset_id,
                "slug": slug,
                "name": name,
                "status": status,
                # The spend half. ALWAYS rendered, whatever the other half
                # says -- 07-UI-SPEC's `partial` row.
                "spend": spend,
                "pct_of_cap": _pct_of_cap(spend, cap_usd),
                # The performance half, independently.
                "channels": channels,
                "published": published,
                "scored": scored,
                "has_performance": scored > 0,
                "soonest": _soonest_window(channels),
            }
        )

    return {
        "assets": assets,
        "cap_usd": cap_usd,
        "window_days": window_days,
        "portfolio_spend": portfolio_spend,
        "portfolio_pct": _pct_of_cap(portfolio_spend, cap_usd),
    }


def _soonest_window(channels: list[dict]) -> dict | None:
    """
    The channel whose maturation window closes first, or None if there are none.

    The empty-state copy names ONE platform and ONE number, and this picks which
    one honestly: the soonest window is the date on which the operator can next
    expect the panel to change. Naming the longest instead would tell somebody
    watching a 3-day Instagram post to come back in 10 days.
    """
    if not channels:
        return None
    return min(channels, key=lambda c: (c["maturation_days"], c["platform"]))


def performance_context(conn, *, asset_id: int | None = None) -> dict:
    """
    `performance_rows`, with an unset spend cap turned into something renderable.

    The refusal is SURFACED, not softened. `get_spend_cap` fails closed because
    an unset cap is not an unlimited cap (REQ-009), and every stage launch is
    already being refused by the time this panel notices. So the panel prints
    that -- in the Warning role, naming the file and the two keys -- rather than
    rendering a blank tile the operator would read as "nothing spent yet".

    This is also why the exception is caught HERE and not inside
    `performance_rows`: the query function stays a function that either answers
    or raises, and the presentation layer decides what a missing invariant looks
    like on a screen.
    """
    try:
        return performance_rows(conn, asset_id=asset_id)
    except settings.InvariantNotSet as exc:
        return {
            "assets": [],
            "cap_usd": None,
            "window_days": None,
            "portfolio_spend": Decimal("0"),
            "portfolio_pct": 0.0,
            "cap_unset": str(exc),
        }


@router.get("/performance", response_class=HTMLResponse)
def performance_view(request: Request) -> HTMLResponse:
    """
    The panel on its own page. Composed into `/` by `templates/index.html`.

    `asset_id` is resolved from `?asset_id=` via `dashboard.asset_scope`, which
    degrades any stale, non-numeric or unknown value to `None` -- the whole-
    portfolio render this page has ALWAYS produced before this phase. `assets`
    (the full roster, for the selector control) and `selected_asset` (the
    resolved dict or `None`) are passed alongside the existing context keys so
    `base.html`'s nav can render the selector and `performance.html`'s heading
    can name what is currently scoped.
    """
    from dashboard.app import templates

    with get_conn() as conn:
        assets = list_assets(conn)
        selected_asset = resolve_selected_asset(request, assets)
        context = performance_context(
            conn, asset_id=selected_asset["asset_id"] if selected_asset else None
        )
    return templates.TemplateResponse(
        request=request,
        name="performance.html",
        context={
            "csrf_token": csrf_token(),
            "nav": "performance",
            "assets": assets,
            "selected_asset": selected_asset,
            **context,
        },
    )
