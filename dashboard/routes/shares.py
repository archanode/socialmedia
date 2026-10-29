"""
The Share queue panel: Facebook group shares waiting for the operator, and the
group roster they rotate through.

`publish/share_queue.py` owns every rule; this module renders and calls ONE
function per action (`record_share_outcome`, `update_group`), the
`routes/frequency.py` chokepoint discipline. Nothing here posts to Facebook:
the buttons open Facebook in the operator's own browser, and the operator
shares by hand (the plan's "why a queue and not a bot").

Fragment-not-status, inherited from `routes/approvals.py`: state-changing
routes return 200 with an HTML fragment carrying the outcome. CSRF is the one
real 4xx.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from dashboard.asset_scope import resolve_selected_asset
from dashboard.auth import csrf_token, require_csrf
from db.client import get_conn
from ops.reporting import list_assets
from publish.share_queue import (
    PROMO_RULES,
    ROSTER_STATUSES,
    SHARE_VERBS,
    record_share_outcome,
    roster_rows,
    share_queue_rows,
    update_group,
)

__all__ = ["router", "shares_context"]

router = APIRouter()

DASHBOARD_AUTHOR = "operator:dashboard"


def shares_context(conn, *, asset_id: int | None = None) -> dict:
    return {
        "tasks": share_queue_rows(conn, asset_id=asset_id),
        "groups": roster_rows(conn, asset_id=asset_id),
        "promo_rules": PROMO_RULES,
        "roster_statuses": ROSTER_STATUSES,
    }


@router.get("/shares", response_class=HTMLResponse)
def shares_view(request: Request) -> HTMLResponse:
    from dashboard.app import templates

    with get_conn() as conn:
        assets = list_assets(conn)
        selected_asset = resolve_selected_asset(request, assets)
        context = shares_context(
            conn, asset_id=selected_asset["asset_id"] if selected_asset else None
        )
    return templates.TemplateResponse(
        request=request,
        name="shares.html",
        context={
            "csrf_token": csrf_token(),
            "nav": "shares",
            "assets": assets,
            "selected_asset": selected_asset,
            **context,
        },
    )


@router.post(
    "/shares/tasks/{task_id}/{verb}",
    response_class=HTMLResponse,
    dependencies=[Depends(require_csrf)],
)
def task_outcome(request: Request, task_id: int, verb: str) -> HTMLResponse:
    from dashboard.app import templates

    outcome = SHARE_VERBS.get(verb)
    with get_conn() as conn:
        message = (
            record_share_outcome(conn, task_id, outcome, via="dashboard")
            if outcome
            else f"Unknown action {verb!r}"
        )
    return templates.TemplateResponse(
        request=request,
        name="share_task_done.html",
        context={"task_id": task_id, "message": message},
    )


@router.post(
    "/shares/groups/{group_id}",
    response_class=HTMLResponse,
    dependencies=[Depends(require_csrf)],
)
def group_update(
    request: Request,
    group_id: int,
    status: str = Form(""),
    promo_rule: str = Form(""),
) -> HTMLResponse:
    """Set a group's promotion rule and/or lifecycle status, as a human."""
    from dashboard.app import templates

    error = None
    with get_conn() as conn:
        try:
            update_group(
                conn,
                group_id,
                status=status or None,
                promo_rule=promo_rule or None,
                verified_by=DASHBOARD_AUTHOR,
            )
        except ValueError as exc:
            error = str(exc)
        rows = roster_rows(conn, group_id=group_id)
    return templates.TemplateResponse(
        request=request,
        name="share_group_row.html",
        context={
            "csrf_token": csrf_token(),
            "group": rows[0] if rows else None,
            "error": error,
            "promo_rules": PROMO_RULES,
        },
    )
