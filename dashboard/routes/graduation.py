"""
The autonomy panel: which channels publish without asking, and one way to stop.

Read-only except for a single action, and the asymmetry is deliberate rather
than a scope limit. There is a Force-to-Gated button and there is NO
Force-to-Unattended button, because the two directions are not mirror images:
gating a channel makes the system ask a human more often, and raising one lets
it publish to a live brand page without asking. The protective direction is a
click; the permissive direction has to be earned across a window of cycles that
`ops.graduation.evaluate_promotion` judges against numbers no agent can reach.
A "promote now" button would make REQ-028's whole graduation machinery optional.

WHAT THIS MODULE MUST NOT DO -- the same rule `routes/approvals.py` states for
the publish chokepoint, pointed at the governance one. The POST below calls
`ops.graduation.demote` and nothing lower. It does not `UPDATE channels SET
autonomy_level`, here or anywhere: that write is the one place the event log
entry, the idempotency and the `from_level` capture live, and a dashboard-local
copy of it would produce a channel that changed level with no forensic record of
who did it or when. `tests/test_dashboard_graduation.py::test_the_route_never_
writes_the_autonomy_column_itself` walks this package to keep it that way.

Fragment-not-status, inherited from `routes/approvals.py`: state-changing routes
return HTTP 200 with an HTML fragment and encode the outcome in the markup. The
CSRF refusal is the one real 4xx, and it is meant to be -- it says the request
was not the operator's at all.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from dashboard.asset_scope import resolve_selected_asset, scope_by_asset
from dashboard.auth import csrf_token, require_csrf
from db.client import get_conn, log_event
from ops.graduation import DEMOTED_BY_OPERATOR, channel_autonomy_rows, demote
from ops.reporting import list_assets

__all__ = ["router"]

router = APIRouter()


def _templates():
    """Imported lazily to break the app <-> router import cycle."""
    from dashboard.app import templates

    return templates


def _render(request: Request, name: str, **context) -> HTMLResponse:
    return _templates().TemplateResponse(
        request=request,
        name=name,
        context={"csrf_token": csrf_token(), **context},
    )


def _row_for(conn, channel_id: int):
    """
    One channel's panel row, re-read from the same function the panel uses.

    Re-reading rather than mutating a row in memory is what makes the swapped
    fragment and a fresh page load agree: the operator who reloads after a
    force-gate must not see something different from what the swap just showed
    them. It costs one query on an action a human performs by hand.
    """
    for row in channel_autonomy_rows(conn):
        if int(row["channel_id"]) == int(channel_id):
            return row
    return None


def graduation_context(conn, *, asset_id: int | None = None) -> dict:
    """
    Every channel, its level and its last transition, in ONE query.

    Takes a connection rather than opening one so `routes/home.py` can render
    all five sections of the composed page on a single checkout.

    `asset_id`, keyword-only, defaults to `None` -- the whole-portfolio render
    `routes/home.py`'s existing unscoped `graduation_context(conn)` call keeps
    getting with zero edits to that module. When given, `channel_autonomy_rows`
    still runs unscoped and `dashboard.asset_scope.scope_by_asset` filters the
    ALREADY-FETCHED rows before this function returns them (D-66: the same
    route-layer-Python discipline `performance_rows` established, now that
    `channel_autonomy_rows` finally carries `asset_id` per row).
    """
    return {"channel_rows": scope_by_asset(channel_autonomy_rows(conn), asset_id)}


@router.get("/graduation", response_class=HTMLResponse)
def panel(request: Request) -> HTMLResponse:
    """
    The panel on its own page. Also the third section of the composed home page.

    The empty state is the honest default here for the same reason it is on the
    approval queue (D-54): a portfolio with no channels configured yet renders a
    sentence saying so, not a bare table that is indistinguishable from a page
    that failed to load.

    `asset_id` is resolved from `?asset_id=` via `dashboard.asset_scope`, on
    `routes/performance.py::performance_view`'s exact pattern -- any stale,
    non-numeric or unknown value degrades to `None`, the whole-portfolio render
    this page has always produced. `assets` and `selected_asset` are passed
    alongside the panel's own context so `base.html`'s nav can render the
    selector and `graduation.html`'s heading can name what is currently scoped.
    """
    with get_conn() as conn:
        assets = list_assets(conn)
        selected_asset = resolve_selected_asset(request, assets)
        context = graduation_context(
            conn, asset_id=selected_asset["asset_id"] if selected_asset else None
        )
    return _render(
        request,
        "graduation.html",
        nav="graduation",
        assets=assets,
        selected_asset=selected_asset,
        **context,
    )


@router.post(
    "/graduation/{channel_id}/gate",
    response_class=HTMLResponse,
    dependencies=[Depends(require_csrf)],
)
def force_gate(request: Request, channel_id: int) -> HTMLResponse:
    """
    Pull one channel back to gated, on the operator's own say-so.

    `reason="operator_forced"` is what separates this from the two automatic
    causes in the event log. The distinction is not cosmetic: an operator
    reviewing why a channel is gated needs to tell "the safety gate caught
    something" from "I did this myself last Tuesday", and a shared reason string
    would make those two the same row.

    The demotion runs through `ops.graduation.demote` -- the same function the
    safety gate and the rejection path call -- so it is idempotent, it records
    `from_level`, and a channel that was already gated comes back with a row
    saying the level did not move rather than with a pretend transition.
    """
    with get_conn() as conn:
        demote(conn, channel_id, reason=DEMOTED_BY_OPERATOR)
        # A second, dashboard-scoped row. `graduation.demoted` says the level
        # moved; this says the request came through the web surface, which is
        # the question an audit of the dashboard itself asks (T-07-05's shape,
        # matching `dashboard.approved`).
        log_event(conn, "dashboard.force_gated", channel_id=channel_id)
        row = _row_for(conn, channel_id)

    if row is None:
        # A channel id that resolves to nothing -- a stale page after a channel
        # was removed. `demote` already logged it and changed nothing. Reported
        # in the fragment rather than as a 404, because a 404 would leave the
        # operator's row showing stale state with no explanation.
        return _render(
            request,
            "graduation_row.html",
            row=None,
            channel_id=channel_id,
            error=(
                "That channel no longer exists. Nothing was changed. Reload to "
                "see the current list."
            ),
        )

    return _render(request, "graduation_row.html", row=row, forced=True)
