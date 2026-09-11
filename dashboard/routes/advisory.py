"""
The Advisory view: what the synthetic audience said about each post.

Asked for by the operator on 2026-09-11: "add to the dashboard a tab called
Advisory, in it i want to see the feedback from the Sandbox synthetic users to
each post, their recommended and if they advised to block it or whatever
feedback."

WHY THIS PAGE EARNED ITS KEEP ON THE DAY IT WAS BUILT
-------------------------------------------------------
The sandbox had been writing fifteen verdicts per post into a table nobody
rendered. The first video generated was rejected by all fifteen personas at mean
rank 0.11, and that was read -- by me, in writing, to the operator -- as the
panel catching a defect the five QA gates had missed.

The first render of this page showed what the personas had actually written: "I
cannot view MP4 video files, so I have no idea what this post is about." The
panel was BLIND, not critical. It had been handed an mp4 it could not open, and
every rejection was an artifact. `generation/pipeline.py` now reduces a video to
its cover still before the panel sees it.

That is the argument for this page in one paragraph: an aggregate score is a
number you can believe anything about, and the reasons underneath it are the
only thing that tells you whether the number means what you think.

READ-ONLY, STRUCTURALLY
-------------------------
No state-changing verb and no CSRF dependency, on `dashboard/routes/team.py`'s
pattern. It opens no SQL of its own -- `ops.reporting.sandbox_advisory_rows` is
the reader -- so `tests/test_dashboard_writer.py`'s walk of this package keeps
meaning what it says. REQ-007 also applies in spirit: this surface reports what
an evaluator said and can change nothing about it.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from dashboard.asset_scope import resolve_selected_asset
from dashboard.auth import csrf_token
from db.client import get_conn
from ops.reporting import list_assets, sandbox_advisory_rows

__all__ = ["advisory_context", "router"]

router = APIRouter()

#: How many judged posts the page shows. Bounded like every other reader here:
#: this renders on a phone over Tailscale, and each row carries fifteen
#: paragraphs of persona reasoning behind it.
ADVISORY_PAGE_LIMIT = 25


def advisory_context(conn, *, asset_id: int | None = None) -> dict:
    """
    Every judged post in scope, plus the counts the heading needs.

    Takes a connection rather than opening one, matching `team.team_context`
    and `posts.posts_context`.

    `blocked_count` counts posts the panel actually STOPPED (D-69), which is a
    different and much smaller number than `rejected_count` -- the panel returns
    a rejecting verdict on a majority and blocks only on unanimity, and only on
    the video lane. Reporting one as the other would make the sandbox look far
    more powerful than it is.
    """
    rows = sandbox_advisory_rows(conn, asset_id=asset_id, limit=ADVISORY_PAGE_LIMIT)
    return {
        "judged": rows,
        "judged_count": len(rows),
        "rejected_count": sum(1 for r in rows if r["verdict"] == "reject"),
        "blocked_count": sum(1 for r in rows if r["blocked"]),
        "rejudged_count": sum(1 for r in rows if r["attempts"] > 1),
        "advisory_limit": ADVISORY_PAGE_LIMIT,
    }


@router.get("/advisory", response_class=HTMLResponse)
def advisory_view(request: Request) -> HTMLResponse:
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
        context = advisory_context(
            conn, asset_id=selected_asset["asset_id"] if selected_asset else None
        )
    return templates.TemplateResponse(
        request=request,
        name="advisory.html",
        context={
            "csrf_token": csrf_token(),
            "nav": "advisory",
            "assets": assets,
            "selected_asset": selected_asset,
            **context,
        },
    )
