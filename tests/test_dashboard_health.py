"""
The Health and Backups panels.

The single most important assertion in this file is that "zero findings" and
"the check has never run" render DIFFERENTLY. 07-UI-SPEC says so plainly, and
the reason survives restating: a dashboard that cannot tell those apart shows
green for a system nobody has looked at, which is worse than showing nothing at
all -- it manufactures confidence out of an absence of evidence.

The second is that the Backups panel's Verify-now button calls the REAL
`ops.backup.verify_restore`. A button that reported success without restoring
anything would be `restore_verified: true` earned by theatre, which 07-04's own
docstring names as worse than a false flag "because somebody will believe it".
"""

from __future__ import annotations

import json
import pathlib

import pytest
from fastapi.testclient import TestClient

from dashboard.app import app
from dashboard.auth import CSRF_HEADER, csrf_token
from dashboard.routes import backups as backups_route
from dashboard.routes import health as health_route

SAME_ORIGIN = "http://testserver"


def _text(html: str) -> str:
    return " ".join(html.split())


# ---------------------------------------------------------------------------
# Seeding the event stream the panel reads
# ---------------------------------------------------------------------------


def _log(conn, category, **detail):
    conn.execute(
        "INSERT INTO events (category, detail) VALUES (%s, %s) RETURNING id",
        (category, json.dumps(detail)),
    )


def _finding(conn, kind, subject, severity, title, body="Something to read."):
    _log(
        conn,
        "health.finding",
        kind=kind,
        subject=subject,
        severity=severity,
        title=title,
        body=body,
        detail={},
    )


def _checked(conn, findings=0, kinds=()):
    _log(conn, "health.checked", last_event_id=0, findings=findings, kinds=list(kinds))


@pytest.fixture()
def db(clean_ops_tables):
    return clean_ops_tables


@pytest.fixture()
def client(db, monkeypatch):
    import contextlib

    @contextlib.contextmanager
    def _conn():
        yield db

    monkeypatch.setattr(health_route, "get_conn", _conn)
    monkeypatch.setattr(backups_route, "get_conn", _conn)
    return TestClient(app)


# ---------------------------------------------------------------------------
# D-66: Health and Backups are legitimately portfolio-wide, and SAY SO
# ---------------------------------------------------------------------------


def test_the_standalone_health_page_carries_the_portfolio_wide_label(client, db):
    """
    T-09-09. `ops.health.Finding` has no asset field -- a stalled pipeline is a
    system fact, not one project's -- so this panel is never scoped by the
    project selector. Rendered under a selector with no label, a portfolio-wide
    number reads as the selected project's own; the label is the whole fix.
    """
    body = _text(client.get("/health").text)
    assert "Portfolio-wide" in body
    assert "not scoped to a selected project" in body


def test_the_standalone_backups_page_carries_the_portfolio_wide_label(
    client, backup_root
):
    """The same label, on the other legitimately portfolio-wide section."""
    body = _text(client.get("/backups").text)
    assert "Portfolio-wide" in body
    assert "not scoped to a selected project" in body


# ---------------------------------------------------------------------------
# The distinction the whole panel exists for
# ---------------------------------------------------------------------------


def test_never_checked_renders_the_unknown_state_not_the_good_one(client, db):
    """
    Absence of data is not evidence of health, and the panel must not say it is.

    With no `health.checked` event ever written, the honest render is amber and
    says so in words -- explicitly contrasting itself with "all clear", because
    an operator glancing at a green panel does not read the fine print.
    """
    body = _text(client.get("/health").text)

    assert "Health has not been checked yet" in body
    assert "No health run is on record." in body
    assert "This is different from “all clear”" in body
    assert "All systems healthy" not in body


def test_zero_findings_renders_the_good_state_distinctly(client, db):
    """
    The other half of the same distinction. A check that RAN and found nothing
    is a positive statement and gets the Success role plus the time it ran.
    """
    _checked(db, findings=0)

    body = _text(client.get("/health").text)

    assert "All systems healthy" in body
    assert "No open findings as of" in body
    assert "Health has not been checked yet" not in body


def test_the_two_empty_states_do_not_share_a_single_word_of_copy(client, db):
    """
    Guards the distinction against a refactor that merges the two branches.

    Both states are "no findings" in the data, so the tempting simplification is
    one template branch with a variable heading -- and the tempting next step is
    one heading. This asserts the two renders are actually different documents,
    not the same document with a swapped adjective.
    """
    unknown = _text(client.get("/health").text)
    _checked(db, findings=0)
    good = _text(client.get("/health").text)

    assert unknown != good
    assert "alert-triangle" in unknown, "the unknown state lost its Warning icon"
    assert "check-circle" in good, "the good state lost its Success icon"
    assert "check-circle" not in unknown


# ---------------------------------------------------------------------------
# Severity: three redundant channels, and position is one of them
# ---------------------------------------------------------------------------


def test_findings_sort_critical_first_regardless_of_timestamp(client, db):
    """
    POSITION is the third severity channel (07-UI-SPEC), so a scan of the first
    row is a scan of the worst problem.

    The warning is logged FIRST here on purpose: sorting by event id -- the
    obvious implementation -- would put it on top and quietly remove the one
    severity channel that survives both greyscale and a screen reader skimming
    headings.
    """
    _finding(db, "asset_bucket", "content-assets", "warning", "Bucket is missing")
    _finding(db, "pipeline.stalled", "42", "critical", "Run 42 is stalled")
    _checked(db, findings=2)

    body = _text(client.get("/health").text)

    critical_at = body.find("Run 42 is stalled")
    warning_at = body.find("Bucket is missing")
    assert critical_at != -1 and warning_at != -1, body
    assert critical_at < warning_at, "Critical did not sort above Warning"


def test_every_finding_carries_shape_and_text_not_only_colour(client, db):
    """
    SEVERITY IS NEVER COLOUR ALONE. Each row prints its tier's word and
    references a tier-specific glyph -- not one glyph re-tinted.
    """
    _finding(db, "pipeline.stalled", "1", "critical", "Critical thing")
    _finding(db, "ffmpeg_toolchain", "ffmpeg", "warning", "Warning thing")
    _checked(db, findings=2)

    body = _text(client.get("/health").text)

    assert "CRITICAL" in body and "WARNING" in body
    assert "icons.svg#alert-octagon" in body, "Critical has no distinct glyph"
    assert "icons.svg#alert-triangle" in body, "Warning has no distinct glyph"


def test_a_finding_with_no_recorded_severity_is_loud_not_quiet(client, db):
    """
    `ops.health.severity_for` is loud by default -- an unmapped kind is
    `critical`, never silently downgraded. A reader has to inherit that rule,
    because rows written before severity was recorded have no tier at all and a
    quiet default would take the safe direction away from exactly the findings
    nobody has classified.
    """
    _log(db, "health.finding", kind="mystery.kind", subject="x", detail={})
    _checked(db, findings=1)

    body = _text(client.get("/health").text)

    assert "CRITICAL" in body
    assert "WARNING" not in body


def test_a_finding_body_carrying_markup_is_escaped_not_rendered(client, db):
    """
    T-07-19, and it is not hypothetical here.

    A finding's `body` is assembled from event detail that legitimately contains
    raw exception strings -- and this project has already shipped that exact bug
    once, when an unescaped `<class 'RuntimeError'>` reached the operator through
    `notify/telegram.py::format_page`. The health panel is the surface most
    likely to repeat it, because a body is the one field whose whole purpose is
    to carry whatever went wrong.

    Found the honest way: an earlier version of this file asserted on a title
    containing an apostrophe and failed, because Jinja2 had escaped it. That
    failure was the autoescaping working, so it is pinned here rather than
    worked around.
    """
    _finding(
        db,
        "pipeline.stalled",
        "1",
        "critical",
        "<class 'RuntimeError'>",
        body="<script>alert(1)</script> & <b>bold</b>",
    )
    _checked(db, findings=1)

    raw = client.get("/health").text

    assert "<script>alert(1)</script>" not in raw, "a finding body reached the DOM"
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in raw
    assert "&lt;class &#39;RuntimeError&#39;&gt;" in raw


def test_only_the_latest_runs_findings_are_shown(client, db):
    """
    A finding that a later, cleaner run did not reproduce is CLOSED, and showing
    it would be a panel that only ever accumulates.

    The boundary is an id RANGE between markers rather than a time window,
    because `check_health` writes its findings before its marker -- a window
    would sweep in the previous run on a fast cadence and, worse, would render
    an EMPTY panel for a system last checked yesterday, which reads as all-clear.
    """
    _finding(db, "pipeline.stalled", "old", "critical", "Yesterday problem")
    _checked(db, findings=1)
    _finding(db, "ffmpeg_toolchain", "ffmpeg", "warning", "Today problem")
    _checked(db, findings=1)

    body = _text(client.get("/health").text)

    assert "Today problem" in body
    assert "Yesterday problem" not in body
    assert "1 open finding(s) as of" in body


def test_a_clean_run_after_a_dirty_one_reads_as_all_clear(client, db):
    """The same boundary from the other side: a fixed problem stops showing."""
    _finding(db, "pipeline.stalled", "old", "critical", "Yesterday problem")
    _checked(db, findings=1)
    _checked(db, findings=0)

    body = _text(client.get("/health").text)

    assert "All systems healthy" in body
    assert "Yesterday problem" not in body


# ---------------------------------------------------------------------------
# Overflow -- 07-UI-SPEC's one unresolved row, defaulted and recorded
# ---------------------------------------------------------------------------


def test_the_panel_caps_at_ten_and_says_what_it_hid(client, db):
    """
    The composed panel shows ten; the standalone page shows all.

    A "show all N" link pointing at a page capped at the same ten would be a
    promise the destination does not keep -- which is why `health_context` takes
    a limit rather than baking one in.
    """
    for index in range(14):
        _finding(db, "ffmpeg_toolchain", str(index), "warning", f"Finding {index}")
    _checked(db, findings=14)

    capped = health_route.health_context(db)
    uncapped = health_route.health_context(db, limit=None)

    # NON-VACUITY FLOOR: the seeding has to have produced findings at all, or
    # both length assertions below hold over two empty lists.
    assert capped["total_findings"] == 14, capped
    assert len(capped["findings"]) == health_route.FINDING_DISPLAY_LIMIT
    assert capped["hidden"] == 4
    assert len(uncapped["findings"]) == 14
    assert uncapped["hidden"] == 0


def test_the_hidden_findings_are_always_the_least_severe(client, db):
    """
    The cap is only defensible because Critical sorts first: collapsing the tail
    hides the quietest news, never the loudest. If the sort were removed, this
    cap would start hiding Criticals behind a link.
    """
    for index in range(12):
        _finding(db, "ffmpeg_toolchain", str(index), "warning", f"Warning {index}")
    _finding(db, "pipeline.stalled", "late", "critical", "Critical arrived last")
    _checked(db, findings=13)

    capped = health_route.health_context(db)

    assert capped["hidden"] == 3
    assert capped["findings"][0]["title"] == "Critical arrived last"
    assert all(f["severity"] == "critical" for f in capped["findings"][:1])
    assert "Critical" not in [f["title"] for f in capped["findings"][10:]]


# ---------------------------------------------------------------------------
# The dashboard is a READER of health, structurally
# ---------------------------------------------------------------------------


def test_the_health_panel_declares_no_state_changing_route():
    """
    D-56. Re-running a check from here would check the DASHBOARD's process --
    reporting its git sha as "the current build" while the pipeline ran another.

    Walked over the router's real route table with a non-vacuity floor, because
    07-01's CSRF walker was green while inspecting an empty list.
    """
    routes = [r for r in health_route.router.routes if hasattr(r, "methods")]
    assert routes, "the health router exposes no inspectable route at all"
    methods = set()
    for route in routes:
        methods |= set(route.methods)
    assert methods <= {"GET", "HEAD"}, methods


def test_the_severity_the_panel_shows_is_the_one_the_check_recorded(db):
    """
    The panel must not keep a second copy of `SEVERITY_BY_KIND`.

    A reader-side map is a second severity policy that can disagree with the
    first about how loud a real problem is, and `tests/test_health.py` forbids
    the dashboard from importing `ops.health` at all -- so the tier travels in
    the event. Proven by writing a severity the kind's real mapping does NOT
    have: if the panel were re-deriving, it would override this and show
    `critical`.
    """
    from ops.health import SEVERITY_BY_KIND

    assert SEVERITY_BY_KIND["pipeline.stalled"] == "critical", (
        "fixture assumption broken: this test needs a kind mapped to critical"
    )
    _finding(db, "pipeline.stalled", "1", "warning", "Recorded as warning")
    _checked(db, findings=1)

    context = health_route.health_context(db)

    assert len(context["findings"]) == 1
    assert context["findings"][0]["severity"] == "warning"


# ---------------------------------------------------------------------------
# Backups
# ---------------------------------------------------------------------------


@pytest.fixture()
def backup_root(tmp_path, monkeypatch):
    """
    An empty snapshot root, pointed at tmp.

    Patched at `ops.backup.BACKUP_ROOT` rather than passed in, because the route
    takes no root parameter in production and a route with a test-only argument
    is a route nobody ships.
    """
    root = tmp_path / "backups"
    root.mkdir()
    monkeypatch.setattr(backups_route.backup, "BACKUP_ROOT", root)
    return root


def _write_snapshot(root, name, **manifest_overrides):
    directory = root / name
    directory.mkdir()
    manifest = {
        "taken_at": "2026-09-08T04:00:00Z",
        "tables": 12,
        "rows": {"assets": 1},
        "total_rows": 1,
        "restore_verified": False,
        "restore_verification_phase": 7,
    }
    manifest.update(manifest_overrides)
    (directory / "manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    return directory


def test_no_manifest_on_disk_renders_the_designed_empty_state(client, backup_root):
    body = _text(client.get("/backups").text)

    assert "No backup on record" in body
    assert "A backup has not run yet." in body
    assert "Verify now" not in body, (
        "there is nothing to verify, so the trigger must not be offered"
    )


def test_an_unverified_manifest_renders_the_warning_badge(client, backup_root):
    """
    D-60: every manifest this system has written ships `restore_verified: false`
    and the panel says so rather than leaving it blank. Warning-amber -- the
    honest state, not a bug.
    """
    _write_snapshot(backup_root, "20260908T040000Z")

    body = _text(client.get("/backups").text)

    assert "NOT VERIFIED" in body
    assert "Exit status is not verification." in body
    assert "tier-warning" in body
    # Asserted on the CSS role, not on the word: "VERIFIED" is a substring of
    # "NOT VERIFIED", so a naive `"VERIFIED" in body` passes on the unverified
    # render and would have made this test vacuous.
    assert "tier-success" not in body


def test_a_verified_manifest_renders_the_success_badge(client, backup_root):
    """The other boolean, read from the manifest rather than assumed."""
    _write_snapshot(
        backup_root,
        "20260908T040000Z",
        restore_verified=True,
        restore_verified_at="2026-09-08T05:00:00Z",
    )

    body = _text(client.get("/backups").text)

    assert "tier-success" in body
    assert "NOT VERIFIED" not in body
    assert "2026-09-08T05:00:00Z" in body


def test_the_newest_snapshot_is_the_one_reported(client, backup_root):
    """Two snapshots, one panel. The stale one must not be what is shown."""
    _write_snapshot(backup_root, "20260901T040000Z", taken_at="2026-09-01T04:00:00Z")
    _write_snapshot(backup_root, "20260908T040000Z", taken_at="2026-09-08T04:00:00Z")

    body = _text(client.get("/backups").text)

    assert "20260908T040000Z" in body
    assert "20260901T040000Z" not in body


def test_a_snapshot_with_an_unreadable_manifest_is_not_reported_as_absent(
    client, backup_root
):
    """
    A broken backup and a missing backup are different problems with different
    fixes. Reporting the first as the second sends the operator looking for a
    scheduling fault that does not exist.
    """
    directory = backup_root / "20260908T040000Z"
    directory.mkdir()
    (directory / "manifest.json").write_text("{not json", encoding="utf-8")

    body = _text(client.get("/backups").text)

    assert "has no readable manifest" in body
    assert "No backup on record" not in body


def test_verify_now_with_no_snapshot_reports_it_in_the_fragment(client, backup_root):
    """
    Fragment-not-status. A 404 here would leave the operator's panel showing
    stale state with no explanation, which is the exact failure the
    fragment-encoded-outcome rule exists to prevent.
    """
    response = client.post(
        "/backups/verify",
        headers={CSRF_HEADER: csrf_token(), "Origin": SAME_ORIGIN},
    )

    assert response.status_code == 200
    assert "There is no snapshot to verify yet." in _text(response.text)


def test_verify_now_refuses_without_a_csrf_token(client, backup_root):
    """
    T-07-18. The SAME dependency every other state-changing route uses, applied
    here without variation -- and it fails closed on ABSENCE, not only on
    mismatch, because a forgery that sends no custom header at all is the
    simplest one there is.
    """
    response = client.post("/backups/verify")
    assert response.status_code == 403


def test_verify_now_reports_a_failure_without_blaming_the_backup(
    client, backup_root, monkeypatch
):
    """
    07-UI-SPEC's error copy: the failure is in the VERIFICATION step unless
    stated otherwise. An operator who reads "your backup is broken" during an
    incident makes different and worse decisions than one who reads "we could
    not check it".
    """
    _write_snapshot(backup_root, "20260908T040000Z")

    def _boom(directory, **kwargs):
        raise backups_route.backup.RestoreVerificationFailed("row counts disagree")

    monkeypatch.setattr(backups_route.backup, "verify_restore", _boom)

    response = client.post(
        "/backups/verify",
        headers={CSRF_HEADER: csrf_token(), "Origin": SAME_ORIGIN},
    )
    body = _text(response.text)

    assert response.status_code == 200
    assert "Restore verification failed: row counts disagree." in body
    assert "The last known-good backup is still 20260908T040000Z." in body
    # The panel still renders its facts beside the error, not instead of them.
    assert "NOT VERIFIED" in body


def test_the_route_calls_the_real_verify_restore_and_nothing_lower(
    client, backup_root, monkeypatch
):
    """
    The route is a CALLER of 07-04's restore path, never a second copy of it.

    Asserted by intercepting `ops.backup.verify_restore` itself: if the route
    reimplemented the restore -- opened a scratch connection, chose a schema,
    decided what "verified" means -- this spy would never fire, and the weaker
    guard would be the one reachable over HTTP.
    """
    directory = _write_snapshot(backup_root, "20260908T040000Z")
    calls = []

    def _spy(target, **kwargs):
        calls.append((pathlib.Path(target), kwargs))
        manifest_path = pathlib.Path(target) / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["restore_verified"] = True
        manifest["restore_verified_at"] = "2026-09-08T06:00:00Z"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        return {"rows": {"assets": 1}, "checked_rows": 3, "verified": True}

    monkeypatch.setattr(backups_route.backup, "verify_restore", _spy)

    response = client.post(
        "/backups/verify",
        headers={CSRF_HEADER: csrf_token(), "Origin": SAME_ORIGIN},
    )
    body = _text(response.text)

    assert calls, "verify_restore was never called -- the route did its own thing"
    assert calls[0][0] == directory
    # No schema was chosen by the route: it cannot name a wrong one.
    assert "schema" not in calls[0][1]
    assert response.status_code == 200
    assert "tier-success" in body, "the panel did not re-read the flipped flag"


def test_the_backups_module_never_opens_its_own_scratch_connection():
    """
    Structural, walked over the module's source with a non-vacuity floor.

    07-04's guard refuses a target that could be production BEFORE any SQL runs.
    A dashboard-side connection would be a second restore path reachable over
    HTTP with that guard skipped.
    """
    import ast

    from config import settings

    path = settings.REPO_ROOT / "dashboard" / "routes" / "backups.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

    called = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            called.add(func.id if isinstance(func, ast.Name) else getattr(func, "attr", ""))

    assert called, "the AST walk found no calls at all -- the scan is broken"
    for forbidden in ("connect_scratch", "drop_scratch_schema", "restore_backup"):
        assert forbidden not in called, forbidden
    assert "verify_restore" in called, (
        "the route no longer calls verify_restore -- this scan would then be "
        "guarding a module that does nothing"
    )


@pytest.mark.slow
def test_verify_now_runs_the_real_restore_against_the_scratch_schema(
    client, backup_root, db_conn
):
    """
    The real thing, end to end: a real snapshot, a real restore into
    `restore_scratch`, and the manifest flag flipped by 07-04's own function.

    `slow` because it is a full restore of every table. NOT `-k`-filtered by
    anything: this phase has already shipped a `-m slow` gate that deselected
    all nine scratch-target safety tests, so passing it asserted nothing about
    the guard keeping a restore off production. A marker that EXCLUDES this test
    from a run is fine; a run that silently collected zero of these is not, and
    the collection count is read rather than assumed.
    """
    from ops import backup as real_backup

    directory = real_backup.run_backup(db_conn, root=backup_root)["directory"]
    assert pathlib.Path(directory).is_dir()

    response = client.post(
        "/backups/verify",
        headers={CSRF_HEADER: csrf_token(), "Origin": SAME_ORIGIN},
    )
    body = _text(response.text)

    manifest = json.loads(
        (pathlib.Path(directory) / "manifest.json").read_text(encoding="utf-8")
    )

    if manifest["restore_verified"]:
        assert "tier-success" in body
        assert manifest.get("restore_verified_at")
    else:
        # 07-04's third condition: a referential check that ran over zero rows
        # is a FAILURE, not a pass. On an empty test database that is the
        # CORRECT outcome, and the panel must report it as a verification
        # failure rather than as a success.
        assert "Restore verification failed" in body
        assert "tier-success" not in body
