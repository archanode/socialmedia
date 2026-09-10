"""
The ONE seam every per-asset scoped view copies (D-66).

This module resolves "which asset is the operator looking at" and filters an
ALREADY-FETCHED list of rows down to it. It contains no SQL and never will --
`tests/test_dashboard_performance.py::test_the_dashboard_opens_no_sql_of_its_own`
walks the whole `dashboard/` package for any `execute`/`executemany` call and
fails on one here exactly as it would in a route. Deciding WHICH rows belong to
an asset is not this module's job either: `ops/reporting.py::list_assets` and
its siblings already return correctly-shaped, asset-attributed rows, and this
module only picks a subset of what they returned.

Route-layer Python filtering, never `WHERE asset_id = %s`
-----------------------------------------------------------
`ops/reporting.py::asset_spend_rows` and `channel_performance_rows` stay
portfolio-wide at the SQL layer on purpose: the composed home page's "two
queries, whole portfolio" cost discipline (`ops/reporting.py`'s own docstring)
depends on it. Scoping happens here, in Python, over rows the caller already
paid to fetch -- never by adding a filter to the query itself, which would
silently change what the unscoped callers (`dashboard/routes/home.py`) get back.

`None` always means "whole portfolio"
--------------------------------------
A stale bookmark, a hand-edited URL, or an `asset_id` for an asset that has
since been deleted must never 500 a page the operator is reading on a phone
over Tailscale (D-57). `resolve_selected_asset` degrades every unrecognised
input to `None` rather than raising -- matching the ONLY state `/performance`
(and every other unscoped view) has ever rendered before this phase.
"""

from __future__ import annotations

from fastapi import Request

__all__ = ["resolve_selected_asset", "scope_by_asset"]


def resolve_selected_asset(request: Request, assets: list[dict]) -> dict | None:
    """
    The selected asset's own dict from `assets`, or `None` for "whole portfolio".

    Reads `request.query_params.get("asset_id")`. Absent, non-numeric, or naming
    an asset not in `assets` all degrade to `None` -- never raise. T-09-03: an
    `asset_id` query parameter is untrusted input from any device on the
    tailnet, and the safe direction for anything this function cannot make
    sense of is the portfolio-wide default, not an error page.
    """
    raw = request.query_params.get("asset_id")
    if raw is None or raw == "":
        return None
    try:
        asset_id = int(raw)
    except (TypeError, ValueError):
        return None
    for asset in assets:
        if asset.get("asset_id") == asset_id:
            return asset
    return None


def scope_by_asset(
    rows: list[dict], asset_id: int | None, *, key: str = "asset_id"
) -> list[dict]:
    """
    `rows` unchanged when `asset_id is None`; otherwise only the rows whose
    `row[key] == asset_id`.

    Filters an ALREADY-FETCHED Python list. T-09-01: this is the one place that
    stands between a query result carrying every asset's rows and a response
    scoped to one -- the two-asset containment test in
    `tests/test_dashboard_performance.py` asserts a second asset's rows are
    ABSENT after this filter runs, not merely that the first asset's rows are
    present.
    """
    if asset_id is None:
        return rows
    return [row for row in rows if row.get(key) == asset_id]
