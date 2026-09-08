"""
Cost & Performance: what each asset has spent, and what it earned for it.

READ-ONLY. There is no state-changing route in this module and there must never
be one -- everything here is a report, and a report that can also act is a
report an operator has to read twice.

Two queries, always, for the whole portfolio
--------------------------------------------
`ops/submit.py` states the discipline this module is bound by: "Supabase is
across the network... per-row chatter is the cost model this project was told to
design around". A per-asset loop issuing one query per asset is the natural way
to write this view and it is the wrong one -- with ten assets it is twenty round
trips over Tailscale for a page the operator refreshes on a phone.

So there are exactly two statements here regardless of how many assets exist,
and `tests/test_dashboard_performance.py::test_the_whole_portfolio_costs_two_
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

import json
from decimal import Decimal

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from config import settings
from dashboard.auth import csrf_token
from db.client import get_conn
from learning.scoring import CENTRAL_METRIC_BY_PLATFORM
from metrics.collector import DEFAULT_MATURATION_DAYS, MATURATION_DAYS

__all__ = ["performance_view", "router"]

router = APIRouter()


# ---------------------------------------------------------------------------
# The two statements
# ---------------------------------------------------------------------------

#: Every asset with its rolling spend. LEFT JOIN so an asset that has spent
#: nothing still appears -- an asset missing from this list would read as "not
#: configured" when it means "has not cost anything yet", and those are opposite
#: pieces of news.
#:
#: The window predicate is `recorded_at > now() - interval`, matching
#: `db.spend_guard.rolling_spend` EXACTLY. A `>=` here would report a spend the
#: breaker does not count.
_SPEND_SQL = """
SELECT a.id,
       a.slug,
       a.name,
       a.status,
       COALESCE(SUM(c.amount_usd), 0) AS spend
  FROM assets a
  LEFT JOIN cost_ledger c
    ON c.asset_id = a.id
   AND c.recorded_at > now() - make_interval(days => %s)
 GROUP BY a.id, a.slug, a.name, a.status
 ORDER BY a.name, a.id
"""

#: Every channel with its published/matured/scored counts, driven FROM
#: `channels` rather than from `publications`.
#:
#: That direction is load-bearing for the cold start. Driving from
#: `publications` would make a channel that has never published invisible, and
#: an invisible channel cannot appear in the empty-state copy that names which
#: platform's window the operator is waiting on -- which is the entire content
#: of that copy.
#:
#: The maturation map and the central-metric map arrive as JSONB parameters
#: rather than being interpolated into the statement, so this stays one literal
#: string with bound parameters and adding a platform to either dict changes no
#: SQL at all.
_PERFORMANCE_SQL = """
SELECT ch.asset_id,
       ch.id                                        AS channel_id,
       ch.platform,
       ch.handle,
       COALESCE((%s::jsonb ->> ch.platform)::int, %s) AS maturation_days,
       count(p.id)                                  AS published,
       count(p.id) FILTER (
           WHERE p.published_at IS NOT NULL
             AND p.published_at
                 <= now() - make_interval(
                        days => COALESCE((%s::jsonb ->> ch.platform)::int, %s))
       )                                            AS matured,
       count(ps.publication_id) FILTER (
           WHERE ps.matured_at IS NOT NULL
       )                                            AS scored,
       avg(ps.composite_score) FILTER (
           WHERE ps.matured_at IS NOT NULL
       )                                            AS avg_score,
       max(ps.percentile_rank) FILTER (
           WHERE ps.matured_at IS NOT NULL
       )                                            AS best_percentile,
       count(p.id) FILTER (WHERE ps.breakout)       AS breakouts,
       sum(reading.value)                           AS reach
  FROM channels ch
  LEFT JOIN publications p
    ON p.channel_id = ch.id
   AND p.status = 'published'
  LEFT JOIN post_scores ps
    ON ps.publication_id = p.id
  LEFT JOIN LATERAL (
      SELECT max(m.value) AS value
        FROM metrics_timeseries m
       WHERE m.publication_id = p.id
         AND m.metric_name = (%s::jsonb ->> ch.platform)
  ) reading ON true
 GROUP BY ch.asset_id, ch.id, ch.platform, ch.handle
 ORDER BY ch.platform, ch.handle, ch.id
"""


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


def performance_rows(conn) -> dict:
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

    Raises:
        settings.InvariantNotSet: no cap is configured. Deliberately NOT caught
            here. An unset cap is not an unlimited cap, and a panel that
            rendered "-- %" against a missing invariant would report the
            governance hole as a formatting quirk. The route above turns it into
            a visible refusal instead.
    """
    cap_usd, window_days = settings.get_spend_cap()

    maturation = json.dumps(MATURATION_DAYS)
    central_metric = json.dumps(CENTRAL_METRIC_BY_PLATFORM)

    spend_rows = conn.execute(_SPEND_SQL, (window_days,)).fetchall()
    channel_rows = conn.execute(
        _PERFORMANCE_SQL,
        (
            maturation,
            DEFAULT_MATURATION_DAYS,
            maturation,
            DEFAULT_MATURATION_DAYS,
            central_metric,
        ),
    ).fetchall()

    by_asset: dict[int, list[dict]] = {}
    for row in channel_rows:
        by_asset.setdefault(int(row[0]), []).append(
            {
                "channel_id": int(row[1]),
                "platform": row[2],
                "handle": row[3],
                "maturation_days": int(row[4]),
                "published": int(row[5]),
                "matured": int(row[6]),
                "scored": int(row[7]),
                "avg_score": row[8],
                "best_percentile": row[9],
                "breakouts": int(row[10]),
                "reach": row[11],
            }
        )

    assets = []
    portfolio_spend = Decimal("0")
    for asset_id, slug, name, status, spend in spend_rows:
        spend = Decimal(spend)
        portfolio_spend += spend
        channels = by_asset.get(int(asset_id), [])
        published = sum(c["published"] for c in channels)
        scored = sum(c["scored"] for c in channels)
        assets.append(
            {
                "asset_id": int(asset_id),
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


def performance_context(conn) -> dict:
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
        return performance_rows(conn)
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
    """The panel on its own page. Composed into `/` by `templates/index.html`."""
    from dashboard.app import templates

    with get_conn() as conn:
        context = performance_context(conn)
    return templates.TemplateResponse(
        request=request,
        name="performance.html",
        context={"csrf_token": csrf_token(), **context},
    )
