"""
The Test Campaign tab: posts generated to be looked at, never to be published.

NAMED `campaigns.py`, NOT `test_campaign.py`. The obvious filename makes a
production module look like a test file -- pytest collected
`dashboard/routes/test_campaign.py::test_campaign_context` as a test case, and
it would have errored for want of a fixture the moment anyone ran pytest over
this package. The URL is still /test-campaign; only the module is renamed.

Operator, 2026-09-24: "see the result means seeing them on a tab on dashboard
that says test campaign - not published, if i approve them after seeing i have
there button that says push campaign that enables me to push the tested posts
into schedule earlier instead of existing scheduled posts."

WHY THIS TAB CANNOT PUBLISH ANYTHING, structurally rather than by intention.
Every row here is a `content_items` row with `is_test` set, and all three
selection queries in `ops/publish_tick.py` exclude that column by name. So the
publish path cannot reach these posts even if this page is wrong, and the
guarantee does not depend on the dashboard behaving.

That mattered more than it first looked. The obvious encoding for "not
scheduled" is an empty `planned_for`, and the publish tick offers anything
matching `planned_for IS NULL OR planned_for <= now()` -- so the intuitive
design would have made every test post due IMMEDIATELY. The flag exists
because the absence of a schedule reads as its own opposite.

THE PUSH BUTTON IS THE ONLY WRITE, and it does not publish either: it assigns a
calendar slot and clears the flag. What goes out, and when, stays the publish
tick's decision and the approval queue's -- promotion just puts the post in the
line.

THE IMAGE IS REPORTED AS A PATH, NOT SERVED. `dashboard/routes/posts.py` makes
the argument and it is unchanged here: serving arbitrary paths off a column
would be a file-read primitive reachable by anything on the tailnet.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse

from dashboard.asset_scope import scope_by_asset
from dashboard.auth import csrf_token, require_csrf
from db.client import get_conn
from ops.test_campaign import NoSlotToTake, NotATestItem, list_test_items, promote

router = APIRouter()


def _templates():
    """Lazy, to break the app <-> router import cycle. Same as every sibling."""
    from dashboard.app import templates

    return templates


def _render(request: Request, name: str, **context) -> HTMLResponse:
    return _templates().TemplateResponse(
        request=request,
        name=name,
        context={"csrf_token": csrf_token(), **context},
    )


def campaign_context(conn, *, asset_id: int | None = None) -> dict:
    """
    The rows, plus where each could be pushed to.

    `channels` is per asset so the push button knows which channel it is
    talking about. An asset with no channel is still listed -- the post exists
    and the operator should see it -- but it has nowhere to be promoted, which
    the template renders as a disabled button rather than a missing row.
    """
    rows = scope_by_asset(list_test_items(conn), asset_id)
    channels = {}
    for row in rows:
        aid = row["asset_id"]
        if aid in channels:
            continue
        channels[aid] = [
            {"id": r[0], "platform": r[1], "handle": r[2]}
            for r in conn.execute(
                "SELECT id, platform, handle FROM channels "
                "WHERE asset_id = %s AND status = 'active' ORDER BY id",
                (aid,),
            ).fetchall()
        ]
    return {"test_rows": rows, "test_channels": channels}


@router.get("/test-campaign", response_class=HTMLResponse)
def tab(request: Request) -> HTMLResponse:
    """The tab on its own page."""
    with get_conn() as conn:
        context = campaign_context(conn)
    return _render(request, "test_campaign.html", **context)


@router.post(
    "/test-campaign/{content_item_id}/push",
    response_class=HTMLResponse,
    dependencies=[Depends(require_csrf)],
)
def push(
    request: Request,
    content_item_id: int,
    channel_id: int = Form(...),
) -> HTMLResponse:
    """
    Push one tested post into the schedule, ahead of what is queued.

    NOTHING IS DECLINED BY THIS. The post that held the slot moves to the one
    behind it and so on down the line -- the operator's rule, and the right one:
    a bumped post has already cost a brief, a render and its gate calls, and the
    SLOT is the scarce thing rather than the content.

    Refusals are rendered into the tab rather than raised as a 500. Both of
    them are ordinary operator situations -- promoting something that is not a
    test, or promoting when the calendar has planned nothing to go in front of
    -- and a stack trace answers neither.
    """
    error = None
    with get_conn() as conn:
        try:
            promote(conn, content_item_id, channel_id=channel_id, author="operator")
            conn.commit()
        except (NotATestItem, NoSlotToTake) as exc:
            conn.rollback()
            error = str(exc)
        context = campaign_context(conn)
    return _render(request, "test_campaign_section.html", error=error, **context)
