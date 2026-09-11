"""
The Frequency panel: how often a channel posts, and the operator's override.

Plan 09-06's UI half. `strategy/frequency.py` (Plan 09-05) owns the rules; this
module renders them and calls ONE function to set an override.

TWO NUMBERS, NEVER ONE (D-63.2)
---------------------------------
A channel has a cascade frequency -- what the SMM's strategy asked for -- and
possibly an override. This page shows BOTH, always, even when they agree. A
single "posts per week" figure cannot distinguish "the strategy chose 3" from
"the strategy chose 7 and an operator overrode it to 3", and an operator looking
at a short week needs to know which. `run_calendar` carries the same pair in its
per-channel output for the same reason.

WHAT THIS MODULE MUST NOT DO -- `routes/graduation.py`'s rule, pointed at this
chokepoint. The POST below calls `strategy.frequency.set_frequency_override` and
nothing lower. It does not INSERT into `frequency_overrides` here or anywhere:
that function owns the REQ-012 band check, the reason requirement and the
provenance column, and a dashboard-local copy of the INSERT would produce an
override that skipped all three.

THE REFUSALS ARE THE INTERESTING PART, and they are rendered as copy rather than
swallowed. `set_frequency_override` refuses a volume whose exploration share
lands outside REQ-012's band -- at 7 posts a week that is arithmetic, not a bug:
the only reachable shares are 14.3% and 28.6% and neither is in band. An operator
who types 7 deserves that sentence, not a generic failure.

Fragment-not-status, inherited from `routes/approvals.py`: state-changing routes
return HTTP 200 with an HTML fragment and encode the outcome in the markup. The
CSRF refusal is the one real 4xx, because it says the request was not the
operator's at all.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from dashboard.asset_scope import resolve_selected_asset
from dashboard.auth import csrf_token, require_csrf
from db.client import get_conn, log_event
from ops.reporting import channel_frequency_rows, list_assets
from strategy.frequency import (
    FrequencyOverrideReasonRequired,
    FrequencyOverrideUnsatisfiable,
    set_frequency_override,
)

__all__ = ["frequency_context", "router"]

router = APIRouter()

#: Who the event log records when the override arrives through this surface.
#: Distinct from any agent role on purpose: REQ-008 keeps governance numbers out
#: of agent hands, and an override authored by "dashboard" is a human's.
DASHBOARD_AUTHOR = "operator:dashboard"


def frequency_context(conn, *, asset_id: int | None = None) -> dict:
    """Every channel's cascade frequency and its override, if any."""
    return {"channels": channel_frequency_rows(conn, asset_id=asset_id)}


@router.get("/frequency", response_class=HTMLResponse)
def frequency_view(request: Request) -> HTMLResponse:
    """The panel on its own page."""
    from dashboard.app import templates

    with get_conn() as conn:
        assets = list_assets(conn)
        selected_asset = resolve_selected_asset(request, assets)
        context = frequency_context(
            conn, asset_id=selected_asset["asset_id"] if selected_asset else None
        )
    return templates.TemplateResponse(
        request=request,
        name="frequency.html",
        context={
            "csrf_token": csrf_token(),
            "nav": "frequency",
            "assets": assets,
            "selected_asset": selected_asset,
            **context,
        },
    )


@router.post(
    "/frequency/{channel_id}/override",
    response_class=HTMLResponse,
    dependencies=[Depends(require_csrf)],
)
def set_override(
    request: Request,
    channel_id: int,
    posts_per_week: int = Form(...),
    reason: str = Form(""),
) -> HTMLResponse:
    """
    Set one channel's posting frequency, on the operator's own say-so.

    Every refusal `set_frequency_override` can raise is caught and rendered as
    the fragment's own copy, because each carries a sentence the operator needs
    and a 500 would replace all three with the same blank. The one exception is
    CSRF, which `require_csrf` answers with a real 4xx before this body runs.

    INSERT-only by way of that function: a second override for the same channel
    adds a row rather than editing one, so supersession is kept and "what was it
    before, and who changed it" stays answerable.
    """
    from dashboard.app import templates

    error = None
    with get_conn() as conn:
        try:
            override_id = set_frequency_override(
                conn,
                channel_id,
                posts_per_week=posts_per_week,
                reason=reason,
                author=DASHBOARD_AUTHOR,
            )
        except (
            FrequencyOverrideReasonRequired,
            FrequencyOverrideUnsatisfiable,
            ValueError,
        ) as exc:
            # The message IS the product here. `set_frequency_override` writes
            # each of these to explain what an operator has to do next -- pick a
            # different volume, give a reason, or make a REQ-012 band decision --
            # and collapsing them into "invalid input" throws that away.
            error = str(exc)
        else:
            # A second, dashboard-scoped row. `frequency.overridden` says the
            # override exists; this says the request came through the web
            # surface, which is the question an audit of the dashboard asks.
            log_event(
                conn,
                "dashboard.frequency_overridden",
                channel_id=channel_id,
                override_id=override_id,
                posts_per_week=posts_per_week,
            )
            conn.commit()

        rows = channel_frequency_rows(conn, channel_id=channel_id)

    return templates.TemplateResponse(
        request=request,
        name="frequency_row.html",
        context={
            "csrf_token": csrf_token(),
            "channel": rows[0] if rows else None,
            "error": error,
        },
    )
