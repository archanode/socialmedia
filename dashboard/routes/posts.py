"""
The Posts view: everything this system has actually put on a platform.

Asked for by the operator on 2026-09-10, the day the first fully generated posts
went out: "please add another section to the dashboard titled: Posts, that will
show all the posts that the system is posting."

WHY IT IS BUILT ON `publications` AND NOT ON `content_items`
-------------------------------------------------------------
A `content_items` row is something the calendar PLANNED, and most of them are
plans -- on the day this was written the asset had seventeen items and four
publications. A page titled "Posts" that counted plans would answer a question
nobody asked and would read as four times more active than the brand actually
is. `publications` is the record of a thing that exists in the world under the
brand's name, which is what somebody opening this page is counting.

FAILED ROWS ARE SHOWN
-----------------------
`published_post_rows` returns every status and this template renders them
apart. A Posts page that listed only successes would report a clean feed on a
day when half the attempts failed, which is the same class of lie
`dashboard/routes/health.py` was built to prevent: there, an absence of findings
and an absence of checking render identically unless something makes them
differ. Here it is the status column.

READ-ONLY, STRUCTURALLY
-------------------------
No `@router.post`, no `@router.put`, no `@router.patch`, no `@router.delete`,
and no `Depends(require_csrf)` import -- the absence of a CSRF dependency is
itself part of the evidence that nothing changes state through this surface
(D-63.1). It opens no SQL of its own either: it calls
`ops.reporting.published_post_rows`, on `dashboard/routes/team.py`'s and
`health.py`'s exact pattern, so `tests/test_dashboard_writer.py`'s walk of this
package for a reach into a writer keeps meaning what it says.

THE IMAGE IS NOT SERVED FROM HERE
-----------------------------------
`asset_path` is a path on the machine that generated the post, and this view
reports it as text rather than rendering it. Serving arbitrary paths off a
column would be a file-read primitive reachable by anything on the tailnet
(D-57), keyed on a value the pipeline writes -- and the bytes are already in
Supabase storage, which is where a future thumbnail should come from.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from dashboard.asset_scope import resolve_selected_asset
from dashboard.auth import csrf_token
from db.client import get_conn
from ops.reporting import boost_candidate_rows, list_assets, published_post_rows

__all__ = ["posts_context", "router"]

router = APIRouter()

#: How many rows the page shows. A bound rather than everything, for the reason
#: every other reader here is bounded: this renders on a phone over Tailscale,
#: and an unbounded list is an unbounded render as soon as the system has been
#: posting for a month.
POSTS_PAGE_LIMIT = 100


def posts_context(conn, *, asset_id: int | None = None) -> dict:
    """
    Every published post in scope, plus the counts the heading needs.

    Takes a connection rather than opening one, matching
    `health.health_context` and `team.team_context`, so the composed page can
    render this section on the same checkout as everything else.

    The counts are computed HERE from the rows already fetched rather than by a
    second COUNT query: the rows are bounded and in memory, and a separate
    aggregate could disagree with the list underneath it, which is the sort of
    inconsistency an operator notices and cannot explain.
    """
    rows = published_post_rows(conn, asset_id=asset_id, limit=POSTS_PAGE_LIMIT)
    return {
        "posts": rows,
        "published_count": sum(1 for r in rows if r["status"] == "published"),
        "failed_count": sum(1 for r in rows if r["status"] == "failed"),
        "undisclosed_count": sum(
            1 for r in rows if r["status"] == "published" and not r["ai_disclosed"]
        ),
        "posts_limit": POSTS_PAGE_LIMIT,
        # Operator-directed boost surface: posts 24-72h old clearing the
        # operator's [M] engagement bar, for MANUAL boosting in Meta Ads
        # Manager. A read-only list -- the decision and the spend are the
        # operator's, and `ops.reporting.boost_candidate_rows` documents why
        # this early read is REQ-004-legal (reporting, never a score).
        "boost_candidates": boost_candidate_rows(conn, asset_id=asset_id),
    }


@router.get("/posts", response_class=HTMLResponse)
def posts_view(request: Request) -> HTMLResponse:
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
        context = posts_context(
            conn, asset_id=selected_asset["asset_id"] if selected_asset else None
        )

    return templates.TemplateResponse(
        request=request,
        name="posts.html",
        context={
            "csrf_token": csrf_token(),
            "nav": "posts",
            "assets": assets,
            "selected_asset": selected_asset,
            **context,
        },
    )
