"""
The Health panel: what the orchestrator's last check found, and whether it ran.

THE ONE DISTINCTION THIS FILE EXISTS FOR. "Zero findings" and "the check has
never run" produce the same absence of `health.finding` rows and mean opposite
things. 07-UI-SPEC calls telling them apart "the single most important
empty-state decision in this phase", and it is right: a dashboard that shows a
green All-clear because nothing has ever been checked is worse than no dashboard,
because it actively reports health it has no evidence for.

The two are separated by the `health.checked` marker `ops/health.py` writes at
the END of every run, findings or not. Its presence is the evidence; its absence
is the unknown. Success-green for the first, Warning-amber for the second --
never the same shade, never the same words.

A READER, and structurally so
-----------------------------
This module does NOT import `ops.health` and must not. That is enforced, not
merely intended: `tests/test_health.py::test_build_identity_is_not_reachable_
from_the_dashboard_process` walks this whole package for the import. D-56 runs
the dashboard as its own NSSM service beside the orchestrator, so a health check
executed here would be checking THIS process -- reporting the dashboard's git
sha as "the current build" while the pipeline ran an hour-old one, which is the
exact confusion the process split exists to make impossible.

Everything below therefore comes from the event stream, including the SEVERITY:
`ops/health.py` writes `severity`, `title` and `body` onto each `health.finding`
row at check time. The panel renders the tier the check assigned rather than
re-deriving one from a second copy of `SEVERITY_BY_KIND` that could disagree
with the first about how loud a real problem is.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from dashboard.auth import csrf_token
from db.client import get_conn
from ops.reporting import latest_health_run

__all__ = ["health_context", "health_view", "router"]

router = APIRouter()

#: How many findings are rendered before the rest collapse behind a link.
#:
#: 07-UI-SPEC leaves this `⚠ unresolved` and asks the planner to pick a default
#: and record it as an assumption rather than pretend the spec decided it: "this
#: phase has never run with more than a handful of findings in production, so
#: there is no real volume to design against yet". Ten is the spec's own
#: suggested default, taken as-is.
#:
#: ASSUMPTION, not evidence. Recorded in 07-06-SUMMARY.md. The first time a real
#: incident produces more than ten concurrent findings is the observation that
#: settles it -- and because Critical sorts to the top, the ten that survive the
#: cut are the ten worth reading even if this number turns out to be wrong.
FINDING_DISPLAY_LIMIT = 10

#: Severity order for display. Critical FIRST regardless of timestamp -- one of
#: the three redundant channels 07-UI-SPEC requires (shape, text, POSITION), so
#: a scan of the first row is a scan of the worst problem.
_SEVERITY_RANK = {"critical": 0, "warning": 1, "ok": 2}

#: What a finding written before `ops/health.py` recorded severity resolves to.
#:
#: `critical`, matching `ops.health.severity_for`'s own loud-by-default rule. A
#: reader that quietly downgraded an unlabelled finding to Warning would take
#: the safe direction away from exactly the rows nobody has classified.
_UNKNOWN_SEVERITY = "critical"

#: Icon and label per tier. SHAPE and TEXT, the other two of the three channels:
#: a distinct glyph per tier (not one glyph re-tinted) and the tier's own word
#: printed, so the panel survives greyscale, a screen reader, and the ~8% of
#: male operators with a colour-vision deficiency.
SEVERITY_PRESENTATION = {
    "critical": {"icon": "alert-octagon", "label": "CRITICAL", "css": "critical"},
    "warning": {"icon": "alert-triangle", "label": "WARNING", "css": "warning"},
    "ok": {"icon": "check-circle", "label": "OK", "css": "success"},
}

def health_context(conn, *, limit: int | None = FINDING_DISPLAY_LIMIT) -> dict:
    """
    Everything the Health panel renders, in one query.

    The query itself is `ops.reporting.latest_health_run` -- this module opens
    no SQL of its own, because `tests/test_dashboard_graduation.py` walks the
    whole `dashboard/` package and fails on any `execute` call, reads included.
    That is right rather than strict: "which findings belong to the last run" is
    the `health.checked` marker's semantics, and a decision made inside a route
    is a decision only the web surface obeys.

    Returns `checked` (False when no run is on record), `checked_at`,
    `findings` (already sorted and capped) and `hidden` (how many the cap
    dropped). `checked=False` with `findings=[]` is the UNKNOWN state;
    `checked=True` with `findings=[]` is the GOOD one, and the template renders
    two different colours and two different sentences for them.

    `limit=None` returns every finding. That is what the standalone `/health`
    page passes, and it is what makes the composed home page's "Show all N"
    link tell the truth -- a link to a page capped at the same ten would be a
    promise the destination does not keep.
    """
    run = latest_health_run(conn)

    if not run["checked"]:
        return {
            "checked": False,
            "checked_at": None,
            "findings": [],
            "hidden": 0,
            "total_findings": 0,
        }

    checked_at = run["checked_at"]
    findings = []
    for detail in run["findings"]:
        severity = (detail.get("severity") or _UNKNOWN_SEVERITY).lower()
        presentation = SEVERITY_PRESENTATION.get(
            severity, SEVERITY_PRESENTATION[_UNKNOWN_SEVERITY]
        )
        findings.append(
            {
                "event_id": detail["event_id"],
                "kind": detail.get("kind") or "unknown",
                "subject": detail.get("subject") or "",
                # Titles and bodies are MODEL-ADJACENT text -- a body can carry
                # a raw exception string, which is how this project shipped an
                # unescaped `<class 'RuntimeError'>` to the operator once
                # already (notify/telegram.py::format_page, T-07-19). They are
                # passed through as plain strings and escaped by Jinja2; no
                # template in this package uses `| safe`.
                "title": detail.get("title") or detail.get("kind") or "Finding",
                "body": detail.get("body") or "",
                "severity": severity,
                **presentation,
            }
        )

    # POSITION is the third redundant severity channel. Sorted by tier first and
    # by event id second, so ordering inside a tier stays stable rather than
    # shuffling between refreshes for no reason the operator can see.
    findings.sort(key=lambda f: (_SEVERITY_RANK.get(f["severity"], 0), f["event_id"]))

    total = len(findings)
    shown = findings if limit is None else findings[:limit]
    return {
        "checked": True,
        "checked_at": checked_at,
        "findings": shown,
        "hidden": total - len(shown),
        "total_findings": total,
    }


@router.get("/health", response_class=HTMLResponse)
def health_view(request: Request) -> HTMLResponse:
    """
    The panel on its own page, UNCAPPED. Composed into `/` capped, by
    `templates/index.html`.
    """
    from dashboard.app import templates

    with get_conn() as conn:
        context = health_context(conn, limit=None)
    return templates.TemplateResponse(
        request=request,
        name="health.html",
        context={"csrf_token": csrf_token(), "nav": "health", **context},
    )
