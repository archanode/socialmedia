"""
The dashboard's only request-level defence, and why it carries more weight here
than the usual CSRF boilerplate.

D-57: **Tailscale is the only authentication. There is no app login, no session,
no cookie.** That decision is deliberate and it inverts the standard advice.
The usual reasoning says CSRF matters *because* you hold a session cookie the
browser attaches automatically, and `SameSite` mostly handles it. Here there is
no cookie for `SameSite` to protect, and the server trusts the NETWORK rather
than the REQUEST -- so any page the operator happens to open in a browser on any
tailnet device can POST to this app's address, and without the checks below the
server cannot tell it from the operator's own tab. The forged request publishes
to a live brand page.

So CSRF is this phase's PRIMARY threat (T-07-01), not a checkbox.

Two independent barriers, both required
---------------------------------------
1. **A synchronizer token.** Issued once per process, sent by the page via
   `hx-headers` at `<body>` level, checked on every state-changing route.
2. **An origin check.** `Origin` and `Referer`, when present, must name this
   app's own host.

Neither is redundant. The token alone is sufficient only while it cannot leak,
and it can -- a screenshot, a log line, a surface that renders the page
somewhere else. The origin check cannot be replayed, because a browser sets
`Origin` itself and page script cannot override it. Conversely the origin check
alone is not sufficient because a non-browser client simply omits both headers.
Each one covers the other's blind spot.

ONE SCHEME, APPLIED UNIFORMLY -- D-57's words, and 07-RESEARCH's Don't-Hand-Roll
table says the same. `require_csrf` is a single dependency that every
state-changing route in this package attaches, and later plans (07-02's
force-gate, 07-06's backup verify) attach the SAME one rather than a per-route
variant. `tests/test_dashboard_csrf.py::test_every_state_changing_route_carries_
the_csrf_dependency` walks the live route table so a new unprotected POST fails
on the day it is added.
"""

from __future__ import annotations

import secrets
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

__all__ = ["CSRF_HEADER", "SAFE_METHODS", "csrf_token", "require_csrf"]

#: The header the page sends. Matches 07-UI-SPEC's Interaction Contract.
#:
#: A CUSTOM header rather than a form field is itself part of the defence: a
#: browser will not send a custom header cross-origin without a successful CORS
#: preflight, and this app grants no CORS. That makes the simplest forgery -- a
#: bare `<form method="post">` on a hostile page -- structurally unable to
#: carry it, before any comparison happens.
CSRF_HEADER = "X-CSRF-Token"

#: Methods that change nothing and therefore need no token. GET is on this list
#: because the page is where the token COMES FROM: gating it would make the
#: dashboard unreachable on the operator's first request.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})

#: One token per PROCESS, not per session -- because there are no sessions
#: (D-57). Generated at import so it exists before the first request and never
#: changes while the service runs; a dashboard restart invalidates any page left
#: open, which is the correct direction to fail.
#:
#: `secrets.token_urlsafe(32)` is 256 bits of OS entropy. Not `random`, which is
#: seeded predictably and would make this decorative.
_TOKEN = secrets.token_urlsafe(32)


def csrf_token() -> str:
    """The token this process expects. Rendered into the page by the templates."""
    return _TOKEN


def _host_of(url: str) -> str:
    """The netloc of an absolute URL, lowercased. Empty string if unparseable."""
    try:
        return urlsplit(url).netloc.lower()
    except ValueError:
        return ""


def require_csrf(request: Request) -> None:
    """
    Refuse any state-changing request that is not provably the operator's own.

    A FastAPI dependency: attach with `dependencies=[Depends(require_csrf)]` at
    the router or route level. It returns `None` on success and raises
    `HTTPException(403)` otherwise -- deliberately BEFORE the handler body runs,
    so a refused request reaches no database write at all. That ordering is the
    property `tests/test_dashboard_csrf.py` asserts on every forged request: a
    403 returned *after* the row was decided would satisfy a status-code check
    while having already published the post.

    FAILS CLOSED ON ABSENCE. A missing token takes the same path as a wrong one.
    A scheme that rejected only MISMATCHED tokens would let the simplest
    possible forgery -- one that sends no custom header at all -- straight
    through, which is the T-06-15 defect restated for HTTP.
    """
    if request.method.upper() in SAFE_METHODS:
        return

    supplied = request.headers.get(CSRF_HEADER)
    # `secrets.compare_digest` rather than `==`: the comparison is against a
    # long-lived process secret, and an early-exit compare leaks its prefix a
    # byte at a time to anything that can time requests.
    if not supplied or not secrets.compare_digest(supplied, _TOKEN):
        raise HTTPException(status_code=403, detail="csrf_token_invalid")

    # `Origin`/`Referer` are checked WHEN PRESENT. Absence is not treated as a
    # pass on its own -- the token check above has already run and is what
    # covers a client that sends neither.
    own_host = (request.headers.get("host") or "").lower()
    for header in ("origin", "referer"):
        raw = request.headers.get(header)
        if not raw:
            continue
        # A literal "null" Origin is what a sandboxed iframe or a
        # privacy-stripped navigation sends. It names no host, so it cannot be
        # shown to match ours, and it is refused rather than skipped.
        if raw.lower() == "null" or _host_of(raw) != own_host:
            raise HTTPException(status_code=403, detail="csrf_origin_mismatch")
