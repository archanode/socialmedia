"""
The Team view: what each of the seven agents decided, the scorecard Growth
wrote for it, and the critique it received (D-63.1, Criterion 2).

READ-ONLY, STRUCTURALLY. There is no `@router.post`, no `@router.put`, no
`@router.patch`, no `@router.delete` anywhere in this file, and no
`Depends(require_csrf)` import -- the absence of a CSRF dependency is itself
part of the evidence that nothing changes state through this surface (D-63.1).
REQ-007 makes Growth & Analytics the single writer of `agent_scorecards`;
this module is a CALLER of `learning.team_view.read_team` and opens no SQL of
its own, on `dashboard/routes/health.py`'s exact pattern.
`tests/test_dashboard_writer.py` (Plan 09-01) walks this whole package for a
reach into `agent_scorecards`/`post_scores`/`posteriors`/`playbook`, by raw
SQL or by a named call to their writer functions, and fails on either.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from dashboard.asset_scope import resolve_selected_asset
from dashboard.auth import csrf_token
from db.client import get_conn
from learning.team_view import read_team
from ops.reporting import list_assets

__all__ = ["router", "team_context"]

router = APIRouter()


def team_context(conn, *, asset_id: int | None = None) -> dict:
    """
    Every agent's row, in one call. `dashboard/routes/health.py::health_context`'s
    exact shape: takes a connection rather than opening one, so a future
    composed page could render this section on the same checkout as everything
    else, and returns a plain dict rather than the dataclass tuple directly --
    `learning.team_view.TeamMemberSummary` stays the typed contract between
    this module and the reader; the dict is what the template actually walks.
    """
    return {"members": read_team(conn, asset_id=asset_id)}


@router.get("/team", response_class=HTMLResponse)
def team_view(request: Request) -> HTMLResponse:
    """
    The panel on its own page.

    `asset_id` is resolved from `?asset_id=` via `dashboard.asset_scope`, on
    `dashboard/routes/performance.py::performance_view`'s exact pattern: any
    stale, non-numeric or unknown value degrades to `None`, the whole-
    portfolio render. `assets` and `selected_asset` are passed alongside this
    view's own context so `base.html`'s nav renders the selector and
    `team.html`'s heading can name what is currently scoped.
    """
    from dashboard.app import templates

    with get_conn() as conn:
        assets = list_assets(conn)
        selected_asset = resolve_selected_asset(request, assets)
        context = team_context(
            conn, asset_id=selected_asset["asset_id"] if selected_asset else None
        )
    return templates.TemplateResponse(
        request=request,
        name="team.html",
        context={
            "csrf_token": csrf_token(),
            "nav": "team",
            "assets": assets,
            "selected_asset": selected_asset,
            **context,
        },
    )
