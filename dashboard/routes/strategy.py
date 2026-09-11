"""
The Strategy view: what the cascade decided, and who stopped it.

Named as missing in HANDOFF for three days -- "there is no page showing what the
CMO wrote, the hypotheses in it, or the critics' verdicts; /team shows agents,
not strategy."

WHY A RUN IS THE UNIT, NOT A STRATEGY ROW
-------------------------------------------
A cascade is ONE decision taken at four levels: the CMO's portfolio constraints,
the SMM's narrowing at the asset level, and one channel row per channel. Listing
`strategies` flat reads as eight independent strategies where there have been
two cascades, and it hides the only structure that matters -- which level
narrowed what, and whether the whole tree activated or none of it did.

WHY THE CRITIQUE IS THE HEADLINE
----------------------------------
Every strategy this system has ever written sits at `draft`, and until this page
the reason lived in `pipeline_stages.output_json` for the run's
`strategy_critique` stage -- reachable only by querying JSON by hand. So the
system's most consequential recurring event, the governance layer refusing its
own chief strategist, was invisible on every surface an operator looks at.

Three cascades have now been blocked on five distinct objections, and every one
of them was correct: a laundered constant, an undefined human control, a
hypothesis whose threshold and baseline disagreed, an ambiguous "hold the task"
under REQ-010, and a constraints object that forbade new formats while
presupposing them. That is the system working, and it reads as "nothing ever
activates" unless the reasons are on the page.

APPROVED, BLOCKED AND UNREVIEWED ARE THREE STATES
---------------------------------------------------
`approved` is None when no critique round has completed for a run. "The critics
said no" and "nobody has reviewed it" both leave every level in `draft`, and
rendering them the same would report a reviewed rejection that never happened --
the same distinction `dashboard/routes/health.py` exists to keep.

READ-ONLY, STRUCTURALLY
-------------------------
No state-changing verb and no CSRF dependency. It opens no SQL of its own --
`ops.reporting.strategy_cascade_rows` is the reader -- so
`tests/test_dashboard_writer.py`'s walk of this package keeps meaning what it
says. Activation is emphatically NOT offered here: `strategy/cascade.py`
::activate_strategy owns REQ-005's boundary, and a button that promoted a draft
past its critics would put the governance model behind a click.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from agents.roster import critic_roles
from dashboard.asset_scope import resolve_selected_asset
from dashboard.auth import csrf_token
from db.client import get_conn
from ops.reporting import list_assets, strategy_cascade_rows

__all__ = ["router", "strategy_context"]

router = APIRouter()

#: How many cascades the page shows. The cascade is monthly with an emergency
#: re-run, so eight is well over a year of them.
STRATEGY_PAGE_LIMIT = 8


def strategy_context(conn, *, asset_id: int | None = None) -> dict:
    """
    Every cascade in scope, plus the counts the heading needs.

    `blocked_count` and `unreviewed_count` are separate for the reason the
    module docstring gives: both leave a cascade at `draft` and they mean
    opposite things about whether anybody looked.
    """
    runs = strategy_cascade_rows(conn, asset_id=asset_id, limit=STRATEGY_PAGE_LIMIT)
    return {
        "cascades": runs,
        # DERIVED, not written into the copy. The lede said "five specialists"
        # within an hour of the Designer making it six -- a number restated in
        # prose is a number that goes stale silently, and this page exists to
        # explain the critique round rather than to misdescribe it.
        "critic_count": len(critic_roles()),
        "cascade_count": len(runs),
        "blocked_count": sum(1 for r in runs if r["approved"] is False),
        "unreviewed_count": sum(1 for r in runs if r["approved"] is None),
        "activated_count": sum(1 for r in runs if r["activated"]),
        "strategy_limit": STRATEGY_PAGE_LIMIT,
    }


@router.get("/strategy", response_class=HTMLResponse)
def strategy_view(request: Request) -> HTMLResponse:
    """
    The panel on its own page.

    `asset_id` is resolved from `?asset_id=` via `dashboard.asset_scope`, on
    `team.team_view`'s exact pattern: any stale, non-numeric or unknown value
    degrades to `None`, the whole-portfolio render.
    """
    from dashboard.app import templates

    with get_conn() as conn:
        assets = list_assets(conn)
        selected_asset = resolve_selected_asset(request, assets)
        context = strategy_context(
            conn, asset_id=selected_asset["asset_id"] if selected_asset else None
        )
    return templates.TemplateResponse(
        request=request,
        name="strategy.html",
        context={
            "csrf_token": csrf_token(),
            "nav": "strategy",
            "assets": assets,
            "selected_asset": selected_asset,
            **context,
        },
    )
