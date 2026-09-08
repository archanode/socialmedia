"""
D-57's PRIMARY threat, not a checkbox: cross-site request forgery with no session.

The usual CSRF advice assumes a session cookie and tells you `SameSite` mostly
handles it. This dashboard inverts that assumption and the inversion is the
whole point:

    Tailscale is the only authentication. There is no app login, no session,
    no cookie. The server trusts the NETWORK rather than the REQUEST.

So any page the operator happens to open in a browser on any tailnet device can
issue a cross-origin POST to the dashboard's address, and the server -- absent
these checks -- has no way to tell it from the operator's own tab. There is no
cookie for `SameSite` to protect and no credential for the attacker to lack.
The forged request would publish to a live brand channel.

Every assertion below therefore comes in two halves: the request is REFUSED
(403), **and no write happened**. The second half is the one that matters. A
403 returned after the row was already decided would satisfy a status-code
assertion while having published the post, which is precisely the bug this file
exists to make impossible.

T-07-01 in the phase threat register.
"""

from __future__ import annotations

import ast
import pathlib
import re

import pytest
from fastapi.testclient import TestClient

from dashboard.app import app
from dashboard.auth import CSRF_HEADER, csrf_token
from tests.conftest import seed_generated_item, seed_pending_approval

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent

#: `{# ... #}`, non-greedy, across lines. Jinja comments are removed from a
#: template before the autoescape scan reads it, so a comment EXPLAINING that
#: `| safe` is forbidden is not itself a violation. The negative control beside
#: the scan proves this does not also remove the real filter.
_JINJA_COMMENT = re.compile(r"\{#.*?#\}", re.DOTALL)


def _strip_jinja_comments(source: str) -> str:
    return _JINJA_COMMENT.sub("", source)

#: TestClient's own origin. Same-origin requests carry this; a forged request
#: carries anything else.
SAME_ORIGIN = "http://testserver"
EVIL_ORIGIN = "http://evil.example"


def api_routes(application):
    """
    Every real `APIRoute` an app serves, however deeply the framework nests it.

    THIS FUNCTION EXISTS BECAUSE THE OBVIOUS VERSION WAS VACUOUS. Until 07-02,
    `test_every_state_changing_route_carries_the_csrf_dependency` iterated
    `app.routes` directly and read each entry's `.methods`. Under fastapi
    0.141.1 -- the version this project pinned in 07-01, the same commit that
    wrote the test -- `include_router` does not splice the child routes into
    `app.routes`. It appends ONE opaque `fastapi.routing._IncludedRouter` per
    call, which exposes neither `.path`, nor `.methods`, nor `.routes`; the real
    `APIRoute` objects hang off `.original_router.routes`.

    So the walk saw a `Mount` and two wrappers, matched nothing against
    `{"POST", ...}`, collected no offenders, and passed. A test written
    specifically so that "a new unprotected POST fails on the day it is added"
    would have reported a completely unprotected app as compliant -- the same
    shape as this phase's `pytest tests/test_outbox.py -k approve` gate, which
    deselected all 17 tests and exited 0. Both are green commands that assert
    nothing, and neither announces itself.

    The `original_router` traversal is version-specific by nature, so callers
    pair it with a non-vacuity assertion (a known-nonzero route count) and
    `test_the_route_walker_would_catch_an_unprotected_post`. The traversal may
    break again on a future FastAPI; the point is that it must break LOUDLY.
    """
    from fastapi.routing import APIRoute

    found = []
    seen: set[int] = set()

    def walk(routes):
        for route in routes or ():
            if id(route) in seen:
                continue
            seen.add(id(route))
            if isinstance(route, APIRoute):
                found.append(route)
                continue
            nested = getattr(route, "routes", None)
            if nested is None:
                original = getattr(route, "original_router", None)
                nested = getattr(original, "routes", None)
            if nested:
                walk(nested)

    walk(getattr(application, "routes", None))
    return found


@pytest.fixture()
def queued(clean_b5_tables, tmp_path):
    """
    One pending approval, ready to be forged against.

    The bytes are a plain file rather than a c2pa-signed artifact: every test in
    THIS module asserts the request is refused before any publish machinery
    runs, so provenance never comes into it. `test_dashboard_approvals.py` is
    where a real publish needs real signed bytes.
    """
    conn = clean_b5_tables
    asset_path = tmp_path / "queued.jpg"
    asset_path.write_bytes(b"\xff\xd8\xff\xe0not-really-a-jpeg")
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) RETURNING id",
        ("csrf-asset", "CSRF Asset", "active"),
    ).fetchone()[0]
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status, autonomy_level) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (asset_id, "instagram", "@csrf_ig", "active", None),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO accounts (channel_id, credential_ref, status) VALUES (%s, %s, %s)",
        (channel_id, "zernio-acct", "active"),
    )
    item_id, _variant_id = seed_generated_item(conn, asset_id, asset_path=str(asset_path))
    approval_id = seed_pending_approval(conn, item_id)
    return conn, approval_id, item_id


def _still_pending(conn, approval_id) -> bool:
    row = conn.execute(
        "SELECT decision, decided_at, decided_via FROM approvals WHERE id = %s",
        (approval_id,),
    ).fetchone()
    return row == (None, None, None)


def _publication_count(conn) -> int:
    return conn.execute("SELECT count(*) FROM publications").fetchone()[0]


def _assert_nothing_happened(conn, approval_id):
    """The half of every assertion that actually protects the brand channel."""
    assert _still_pending(conn, approval_id), (
        "the approval was DECIDED by a request that was refused -- the 403 was "
        "returned after the write, which is worse than no check at all"
    )
    assert _publication_count(conn) == 0, (
        "a refused request reached the publish chokepoint"
    )


# ---------------------------------------------------------------------------
# The forged requests
# ---------------------------------------------------------------------------


def test_a_post_with_no_token_is_refused(queued):
    """
    Fail CLOSED on absence.

    This is the T-06-15 shape restated for HTTP: a missing credential must take
    the same path as a wrong one. A scheme that only rejects MISMATCHED tokens
    lets the simplest possible forgery -- a bare `<form>` on a hostile page,
    which sends no custom header at all -- straight through.
    """
    conn, approval_id, _ = queued
    with TestClient(app) as client:
        response = client.post(f"/approvals/{approval_id}/approve")
    assert response.status_code == 403
    _assert_nothing_happened(conn, approval_id)


def test_a_post_with_a_wrong_token_is_refused(queued):
    conn, approval_id, _ = queued
    with TestClient(app) as client:
        response = client.post(
            f"/approvals/{approval_id}/approve",
            headers={CSRF_HEADER: "not-the-token"},
        )
    assert response.status_code == 403
    _assert_nothing_happened(conn, approval_id)


def test_a_post_with_an_empty_token_is_refused(queued):
    """
    An empty string is not "no opinion", it is a wrong token.

    Called out separately because `if token:` and `if token is not None:` differ
    exactly here, and the second one admits `X-CSRF-Token: ` as valid.
    """
    conn, approval_id, _ = queued
    with TestClient(app) as client:
        response = client.post(
            f"/approvals/{approval_id}/approve", headers={CSRF_HEADER: ""}
        )
    assert response.status_code == 403
    _assert_nothing_happened(conn, approval_id)


def test_a_cross_origin_post_is_refused_even_with_a_correct_token(queued):
    """
    Both checks are required, and this test is why neither is redundant.

    The token alone would be sufficient if it could never leak. It can: a token
    printed into a page that some other tailnet-reachable surface can read, an
    accidental log line, a screenshot. Origin-checking is the second, cheap,
    independent barrier -- and unlike the token it cannot be replayed, because
    a browser sets `Origin` itself and script cannot override it.
    """
    conn, approval_id, _ = queued
    with TestClient(app) as client:
        response = client.post(
            f"/approvals/{approval_id}/approve",
            headers={CSRF_HEADER: csrf_token(), "Origin": EVIL_ORIGIN},
        )
    assert response.status_code == 403
    _assert_nothing_happened(conn, approval_id)


def test_a_cross_origin_referer_is_refused_even_with_a_correct_token(queued):
    """
    `Referer` is checked too, because `Origin` is not always sent.

    Some browsers omit `Origin` on same-site navigations and older ones on
    certain form posts. Checking only `Origin` means a request that simply
    omits it skips the check entirely -- absence reading as permission, again.
    """
    conn, approval_id, _ = queued
    with TestClient(app) as client:
        response = client.post(
            f"/approvals/{approval_id}/approve",
            headers={
                CSRF_HEADER: csrf_token(),
                "Referer": f"{EVIL_ORIGIN}/some/page",
            },
        )
    assert response.status_code == 403
    _assert_nothing_happened(conn, approval_id)


def test_a_same_origin_tokened_post_is_not_refused_by_csrf(queued):
    """
    The gate opens for the operator's own tab.

    A CSRF check that refused everything would pass every test above and make
    the dashboard useless, so this is the control. It asserts only NOT-403: what
    the handler then does with the request is `test_dashboard_approvals.py`'s
    subject, and asserting a publish here would couple the security test to the
    publish path's fixtures for no gain.
    """
    conn, approval_id, _ = queued
    with TestClient(app) as client:
        response = client.post(
            f"/approvals/{approval_id}/approve",
            headers={CSRF_HEADER: csrf_token(), "Origin": SAME_ORIGIN},
            data={"fingerprint": "deliberately-stale"},
        )
    assert response.status_code != 403, (
        "a correctly-tokened same-origin request was refused by the CSRF gate"
    )


def test_the_queue_get_is_not_csrf_gated(queued):
    """
    Safe methods stay reachable without a token.

    The operator's first request of the session has no token to send -- the page
    is where the token comes FROM. Gating GET would make the dashboard
    unreachable, and gating it "just to be safe" is how a scheme gets quietly
    disabled later by someone fixing that.
    """
    with TestClient(app) as client:
        response = client.get("/")
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# The scheme itself
# ---------------------------------------------------------------------------


def test_the_token_is_not_guessable(queued):
    """
    Length and alphabet, checked rather than assumed.

    D-57 says pick ONE scheme and apply it uniformly; it does not say the token
    may be a constant. A hardcoded or short token would satisfy every
    request-level test in this file while being forgeable by anyone who reads
    the source.
    """
    token = csrf_token()
    assert isinstance(token, str)
    assert len(token) >= 32, f"token is only {len(token)} chars; too short to resist guessing"
    assert token.strip() == token
    assert token not in ("", "token", "csrf", "changeme")


def test_every_state_changing_route_carries_the_csrf_dependency():
    """
    D-57's "apply it uniformly" made structural, so a LATER plan cannot forget.

    07-02 and 07-06 both add POST routes to this app (graduation force-gate,
    backup verify). A per-route check that each of them remembers to write is a
    check each of them can omit; walking the app's own route table means a new
    unprotected POST fails THIS test on the day it is added, in a module whose
    name says why.

    Checked against the live route table rather than the source text, because
    that is what actually serves traffic -- a decorator that was written but not
    registered would pass a grep and still be unprotected.
    """
    from dashboard.auth import require_csrf

    unsafe = {"POST", "PUT", "PATCH", "DELETE"}
    state_changing = [
        route
        for route in api_routes(app)
        if (getattr(route, "methods", None) or set()) & unsafe
    ]

    # NON-VACUITY FIRST, and it is not decoration -- see `api_routes`. This
    # walker previously found ZERO routes and passed, for months, while
    # asserting nothing about the threat this whole file is named after. Any
    # future change that hides the route table again fails HERE, with a message
    # that says the walker broke rather than that the app is clean.
    assert len(state_changing) >= 2, (
        f"the route walker found {len(state_changing)} state-changing route(s); "
        f"this app has at least two (approve, force-gate). A walker that sees "
        f"no routes reports every unprotected POST as compliant."
    )

    offenders = []
    for route in state_changing:
        deps = getattr(getattr(route, "dependant", None), "dependencies", [])
        calls = {getattr(d, "call", None) for d in deps}
        if require_csrf not in calls:
            offenders.append(
                f"{sorted((route.methods or set()) & unsafe)} {route.path}"
            )
    assert not offenders, (
        f"state-changing routes missing the shared CSRF dependency: {offenders}. "
        f"Add `dependencies=[Depends(require_csrf)]` -- never a per-route variant."
    )


def test_the_route_walker_would_catch_an_unprotected_post():
    """
    Negative control for the test above. A scanner that never fires is
    indistinguishable from a codebase that is clean, and only one of those is
    worth trusting -- `test_permission_discipline.py` carries the same pairing
    for its SQL scanner, and this walker is the one that turned out to need it.

    Builds a throwaway app with a deliberately unprotected POST, runs the same
    walk over it, and asserts the route is found and flagged.
    """
    from fastapi import APIRouter, FastAPI

    from dashboard.auth import require_csrf

    router = APIRouter()

    @router.post("/unprotected")
    def _unprotected():  # pragma: no cover - never called
        return {}

    sample = FastAPI()
    sample.include_router(router)

    found = [
        route
        for route in api_routes(sample)
        if (getattr(route, "methods", None) or set()) & {"POST"}
    ]
    assert [r.path for r in found] == ["/unprotected"], (
        "the walker cannot see a route it was pointed straight at"
    )
    deps = {
        getattr(d, "call", None) for d in found[0].dependant.dependencies
    }
    assert require_csrf not in deps


def test_the_app_never_disables_jinja_autoescaping():
    """
    T-07-04, checked at the source.

    This project has already shipped this exact bug class once, in
    `notify/telegram.py::format_page`, where an unescaped `<class 'RuntimeError'>`
    reached the operator. Captions on this dashboard are model-written text
    rendered into HTML; autoescaping is what stands between that and script
    execution in the operator's browser.

    Asserted structurally because autoescaping is ON BY DEFAULT in
    `Jinja2Templates` -- there is no positive runtime signal to check, only the
    absence of someone turning it off.

    TWO SURFACES, and the second is the one that matters. The first version of
    this test scanned `app.py` for `|safe`, which was the wrong file: `|safe` is
    a TEMPLATE filter, so app.py could never contain a real one -- only prose
    about it, which is exactly what tripped it. A per-field escape bypass would
    live in the templates, so that is where it is looked for.

    AND THE SAME MISTAKE, ONE LAYER IN. 07-06 hit it again: the scan below read
    `| safe` inside a Jinja COMMENT explaining that `| safe` must never be used,
    and failed two templates for documenting the rule they obey. A check that
    forbids talking about the thing it forbids is a check somebody eventually
    deletes -- and deleting it takes the real guard with it. Comments are
    stripped first now, and the negative control below proves the stripper does
    not eat the real filter along with them.
    """
    source = (REPO_ROOT / "dashboard" / "app.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "autoescape":
            assert not (
                isinstance(node.value, ast.Constant) and node.value.value is False
            ), "autoescaping is explicitly disabled in dashboard/app.py"

    templates = sorted((REPO_ROOT / "dashboard" / "templates").rglob("*.html"))
    # NON-VACUITY FLOOR. Three checks in this phase passed while examining
    # nothing; a loop over a mistyped glob would make this the fourth.
    assert templates, "the template scan found no templates -- the scan is broken"

    offenders = []
    for template in templates:
        body = _strip_jinja_comments(template.read_text(encoding="utf-8"))
        for bypass in ("|safe", "| safe", "autoescape false", "{% autoescape off"):
            if bypass in body:
                offenders.append(f"{template.name}: {bypass}")
    assert not offenders, (
        f"a template bypasses autoescaping: {offenders}. Captions rendered here "
        f"are model-written text (T-07-04)."
    )


def test_the_autoescape_scan_would_catch_a_planted_safe_filter(tmp_path):
    """
    Negative control for the scan above, running the REAL comment stripper.

    Plants both shapes at once: a comment that merely MENTIONS the filter, which
    must be ignored, and a real filter, which must not. Without this, stripping
    comments could silently widen into stripping everything and the scan would
    pass over any template at all.
    """
    planted = tmp_path / "planted.html"
    planted.write_text(
        "{# this comment says | safe and must be ignored #}\n"
        "<p>{{ finding.body | safe }}</p>\n",
        encoding="utf-8",
    )
    stripped = _strip_jinja_comments(planted.read_text(encoding="utf-8"))

    assert "| safe" in stripped, "the stripper ate the real filter"
    assert "must be ignored" not in stripped, "the comment was not stripped"

    comment_only = tmp_path / "comment_only.html"
    comment_only.write_text("{# no | safe here #}\n<p>{{ x }}</p>", encoding="utf-8")
    assert "safe" not in _strip_jinja_comments(
        comment_only.read_text(encoding="utf-8")
    )
