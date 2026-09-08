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

import json

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from dashboard.auth import csrf_token
from db.client import get_conn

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

#: The last completed check and every finding that belongs to it, in ONE query.
#:
#: "Belongs to it" is an id RANGE, not a timestamp window, and that is the only
#: reading that is correct here. `check_health` writes its findings first and
#: its `health.checked` marker LAST, so a run's findings are exactly the
#: `health.finding` rows between the previous marker and the latest one. A
#: `ts > now() - interval` window would be wrong twice: it would sweep in the
#: previous run's findings on a fast cadence, and it would show an EMPTY panel
#: for a system whose last check was yesterday -- which reads as "all clear" and
#: is the precise failure this module exists to prevent.
#:
#: ZERO ROWS MEANS NEVER CHECKED, and one row with a NULL finding means checked
#: with nothing wrong. The distinction is carried by the LEFT JOIN rather than
#: by a second query, so the two states cannot be read inconsistently by a
#: reader that got one of them from a stale connection.
_HEALTH_SQL = """
WITH checks AS (
    SELECT id, ts, detail,
           lag(id) OVER (ORDER BY id) AS prev_id
      FROM events
     WHERE category = 'health.checked'
),
latest AS (
    SELECT * FROM checks ORDER BY id DESC LIMIT 1
)
SELECT latest.id       AS checked_id,
       latest.ts       AS checked_at,
       latest.detail   AS checked_detail,
       f.id            AS finding_id,
       f.detail        AS finding_detail
  FROM latest
  LEFT JOIN events f
    ON f.category = 'health.finding'
   AND f.id > COALESCE(latest.prev_id, 0)
   AND f.id < latest.id
 ORDER BY f.id
"""


def _as_dict(detail) -> dict:
    """`events.detail` is JSONB; psycopg may hand it back parsed or as text."""
    if isinstance(detail, str):
        return json.loads(detail)
    return detail or {}


def health_context(conn, *, limit: int | None = FINDING_DISPLAY_LIMIT) -> dict:
    """
    Everything the Health panel renders, in one query.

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
    rows = conn.execute(_HEALTH_SQL).fetchall()

    if not rows:
        return {
            "checked": False,
            "checked_at": None,
            "findings": [],
            "hidden": 0,
            "total_findings": 0,
        }

    checked_at = rows[0][1]
    findings = []
    for _checked_id, _checked_at, _checked_detail, finding_id, finding_detail in rows:
        if finding_id is None:
            # The LEFT JOIN's "checked, nothing wrong" row. Not a finding.
            continue
        detail = _as_dict(finding_detail)
        severity = (detail.get("severity") or _UNKNOWN_SEVERITY).lower()
        presentation = SEVERITY_PRESENTATION.get(
            severity, SEVERITY_PRESENTATION[_UNKNOWN_SEVERITY]
        )
        findings.append(
            {
                "event_id": int(finding_id),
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
        context={"csrf_token": csrf_token(), **context},
    )
