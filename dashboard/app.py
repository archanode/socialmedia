"""
The FastAPI application object and the template environment.

First of its kind in this repository -- there was no web framework here before
Phase 7, so this file establishes a convention rather than following one
(07-PATTERNS.md's "No Analog Found" table says so plainly).

THIS IS THE ONE PLACE LATER PLANS ADD ROUTERS. 07-02 (graduation) and 07-06
(performance, health, backups) each add an `include_router` line below and
nothing else here. They are sequential waves, not this one.

Autoescaping
------------
`Jinja2Templates` enables autoescaping for `.html` by default and nothing in
this file turns it off. That is load-bearing rather than incidental: captions
rendered by this app are MODEL-WRITTEN text, and this project has already
shipped this exact bug class once, in `notify/telegram.py::format_page`, where
an unescaped `<class 'RuntimeError'>` reached the operator. T-07-04.

Because "we did not disable it" has no positive runtime signal to assert,
`tests/test_dashboard_csrf.py::test_the_app_never_disables_jinja_autoescaping`
checks this file's source for an explicit `autoescape=False` and for `|safe`.
"""

from __future__ import annotations

import pathlib

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from dashboard.routes import (
    advisory,
    approvals,
    backups,
    campaigns,
    frequency,
    graduation,
    health,
    home,
    performance,
    posts,
    shares,
    strategy,
    team,
)

__all__ = ["app", "templates"]

_HERE = pathlib.Path(__file__).resolve().parent

#: Absolute, not relative. The service runs as LocalSystem under NSSM, whose
#: working directory is not this package -- a relative path here would resolve
#: against `C:\Windows\system32` and fail at the first render, in production
#: only, at whatever hour the operator first opened the page.
templates = Jinja2Templates(directory=str(_HERE / "templates"))

app = FastAPI(
    title="Media System Dashboard",
    # No interactive API docs. They serve no operator need and would publish a
    # complete, executable inventory of every state-changing route to anything
    # that can reach the port -- which, under D-57, is every device on the
    # tailnet.
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

app.mount("/static", StaticFiles(directory=str(_HERE / "static")), name="static")

#: `home` first: it owns `GET /`, the composed five-section page 07-06 made the
#: operator's actual entry point. Order does not affect matching here (the paths
#: are disjoint) -- it is listed first because it is the page, and the four
#: below are the individual surfaces it composes.
app.include_router(home.router)
app.include_router(approvals.router)
app.include_router(graduation.router)
app.include_router(performance.router)
app.include_router(health.router)
app.include_router(backups.router)
app.include_router(advisory.router)
app.include_router(posts.router)
app.include_router(strategy.router)
app.include_router(frequency.router)
app.include_router(team.router)
app.include_router(campaigns.router)
app.include_router(shares.router)
