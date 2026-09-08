"""
`GET /` -- the composed home page, and the only route that reads everything.

ROADMAP criterion 2 is not "the data exists"; it is "approve from a phone,
without opening a terminal". Five separate pages behind five separate taps is
not that. This route is where a working publish path, a working graduation
state machine, a spend ledger, a health check and a backup verifier stop being
five subsystems and become one screen.

ONE CONNECTION, NOT FIVE
------------------------
Every section's read runs on the SAME connection inside one `with get_conn()`.
Supabase is across the network (D-01's stated consequence) and this page is
refreshed on a phone over Tailscale, so five separate `get_conn()` blocks would
be five checkouts and five round-trip sets for one render. The per-section
functions each take a connection precisely so this composition is possible;
none of them opens its own.

NO LOGIC LIVES HERE
-------------------
This module calls `queue_context`, `performance_context`, `graduation_context`,
`health_context` and `backups_context` and does nothing else. Every empty state,
every threshold and every piece of copy belongs to the section that owns it, so
the composed page and the standalone page cannot disagree -- which is the same
rule `approvals_row.html` follows for a row, one level up.

A SECTION THAT RAISES MUST NOT BLANK THE PAGE
---------------------------------------------
Each read is wrapped: an exception in the Backups reader must not take the
Approval Queue down with it, because the queue is the one section that blocks
the pipeline and it is the reason the operator opened the page. A failed section
renders its own error line and the rest of the screen still works. That is the
opposite of the usual "fail fast" instinct and it is right here for the same
reason `health_job` swallows: on an unattended box, a page that shows four true
things and one error is strictly more useful than a 500.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from dashboard.auth import csrf_token
from dashboard.routes import approvals, backups, graduation, health, performance
from db.client import get_conn

__all__ = ["home", "router"]

logger = logging.getLogger(__name__)

router = APIRouter()

#: What a section that raised contributes to the page instead of its content.
#:
#: Keyed by the context variable the section's template branches on, so a failed
#: read renders that section's OWN empty state rather than a blank hole -- and
#: the error line above it says which one failed and that the rest is still
#: current.
_FALLBACKS = {
    "approvals": {"queue_rows": []},
    "performance": {"assets": [], "cap_usd": None, "window_days": None},
    "graduation": {"channel_rows": []},
    "health": {"checked": False, "findings": [], "hidden": 0, "total_findings": 0},
    "backups": {"snapshot": None},
}


@router.get("/", response_class=HTMLResponse)
def home(request: Request) -> HTMLResponse:
    """
    All five sections, in 07-UI-SPEC's stated order, on one page.

    The ORDER is the template's (`index.html`), not this function's -- the
    context is a flat dict and could be assembled in any sequence, so putting
    the ordering rule in one place that renders it is what keeps it a design
    decision rather than an accident of dictionary construction.
    """
    from dashboard.app import templates

    context: dict = {"csrf_token": csrf_token(), "nav": "home", "section_errors": []}

    with get_conn() as conn:
        _merge(context, "approvals", lambda: approvals.queue_context(conn))
        _merge(context, "performance", lambda: performance.performance_context(conn))
        _merge(context, "graduation", lambda: graduation.graduation_context(conn))
        _merge(context, "health", lambda: health.health_context(conn))
        # Reads the filesystem, not this connection -- but wrapped identically,
        # because an unreadable backups directory must not blank the queue.
        _merge(context, "backups", lambda: backups.backups_context())

    return templates.TemplateResponse(
        request=request, name="index.html", context=context
    )


def _merge(context: dict, name: str, read) -> None:
    """Run one section's read, or fall back to its empty state and say so."""
    try:
        context.update(read())
    except Exception as exc:
        logger.exception("home page section %r failed to render", name)
        context.update(_FALLBACKS[name])
        context["section_errors"].append(
            f"The {name} section could not be loaded ({type(exc).__name__}). "
            f"Everything else on this page is current."
        )
