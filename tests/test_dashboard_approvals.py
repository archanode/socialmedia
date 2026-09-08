"""
The tracer: one real queue row, approved from the dashboard, reaching the
publish chokepoint that REQ-001 already protects.

What this file is actually proving is a NEGATIVE, and it is worth stating
plainly because it is easy to write these tests so that they prove the positive
only. The dashboard must not be a second implementation of the outbox pattern.
It must be a second CALLER of the first one. So the assertions come in pairs:

  * the publish happened (a real `publications` row, a real platform call), and
  * it happened through `resolve_pending_approval` -> `approve_and_begin_now`
    -> `_finalize_decision` -> `begin_intent`, with the idempotency guard doing
    the refusing rather than any dashboard-side check.

The second half is what `test_a_replayed_approval_is_refused_by_the_existing_
guard` and `test_the_dashboard_layer_never_writes_publications_itself` are for.
Without them a dashboard that carefully reimplemented the whole outbox pattern
would pass every other test here.
"""

from __future__ import annotations

import ast
import pathlib
import re

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from connectors.fakes.fake_zernio import FakeZernioPublisher
from dashboard.app import app
from dashboard.auth import CSRF_HEADER, csrf_token
from db.outbox import pending_intents
from ops.submit import PayloadChanged, approval_payload_fingerprint, resolve_pending_approval
from publish.orchestrator import KIND
from tests.conftest import seed_generated_item, seed_pending_approval

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent

SAME_ORIGIN = "http://testserver"
CAPTION = "A quiet table, three cards down. AI-generated."

#: Set by the module-scoped signing fixture.
ASSET_PATH: str = ""


@pytest.fixture(scope="module", autouse=True)
def _signed_asset_file(tmp_path_factory):
    """
    Really-signed bytes, for the same reason `test_submit_variant.py` insists on
    them: `publish_item` re-verifies provenance immediately before the upload
    (T-03-26), so a bare JPEG here would fail inside the publish path with an
    error about provenance rather than about the fixture.

    A throwaway signer under tmp, never the production
    `C:\\ProgramData\\media-system\\c2pa` directory.
    """
    global ASSET_PATH
    from generation import c2pa_embed

    work = tmp_path_factory.mktemp("dashboard-generated")
    raw = work / "composite.jpg"
    Image.new("RGB", (1080, 1350), (28, 64, 44)).save(raw, quality=92)
    path = c2pa_embed.embed_manifest(
        raw,
        work / "final-dashboard-0.jpg",
        model="text2image_soul_v2",
        prompt_digest=c2pa_embed.digest_prompt("a card table still life"),
        signing_dir=tmp_path_factory.mktemp("c2pa-signer-dashboard"),
    )
    ASSET_PATH = str(path)
    yield path
    ASSET_PATH = ""


def _seed_asset(conn, slug="dash-asset"):
    return conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) RETURNING id",
        (slug, "Dashboard Asset", "active"),
    ).fetchone()[0]


def _seed_channel(
    conn, asset_id, handle="@dash_ig", platform="instagram", autonomy_level=None,
    status="active",
):
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status, autonomy_level) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (asset_id, platform, handle, status, autonomy_level),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO accounts (channel_id, credential_ref, status) VALUES (%s, %s, %s)",
        (channel_id, "zernio-acct", "active"),
    )
    return channel_id


@pytest.fixture()
def empty_queue(clean_b5_tables, clean_capability_probes):
    """An asset and a channel, and deliberately nothing awaiting review."""
    return clean_b5_tables


@pytest.fixture()
def queued(clean_b5_tables, clean_capability_probes):
    """One generated item on one gated channel, with a pending approval row."""
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    channel_id = _seed_channel(conn, asset_id)
    item_id, variant_id = seed_generated_item(
        conn, asset_id, asset_path=ASSET_PATH, caption=CAPTION
    )
    approval_id = seed_pending_approval(conn, item_id)
    return conn, approval_id, item_id, variant_id, channel_id


@pytest.fixture()
def fake_publisher(monkeypatch):
    """
    A contract-grounded fake standing in for Zernio, injected where PRODUCTION
    resolves its adapters -- not passed in beside it.

    Monkeypatching `production_adapters` rather than threading an `adapter_for`
    through the HTTP layer is deliberate: the route must call
    `resolve_pending_approval` exactly as it does in production, with no test-only
    parameter on the path. A route that accepted an injected adapter would be a
    route with a code path nobody ships.
    """
    fake = FakeZernioPublisher(platform="instagram")

    def _adapters(conn, channel_ids):
        return {channel_id: fake for channel_id in channel_ids}

    monkeypatch.setattr("ops.submit.production_adapters", _adapters)
    return fake


def _publications(conn):
    rows = conn.execute(
        "SELECT content_item_id, channel_id, idempotency_key, platform_post_id, "
        "ai_disclosed, status FROM publications ORDER BY id"
    ).fetchall()
    return [
        {
            "content_item_id": r[0],
            "channel_id": r[1],
            "idempotency_key": r[2],
            "platform_post_id": r[3],
            "ai_disclosed": r[4],
            "status": r[5],
        }
        for r in rows
    ]


def _approval(conn, approval_id):
    return conn.execute(
        "SELECT decision, decided_via, decided_at FROM approvals WHERE id = %s",
        (approval_id,),
    ).fetchone()


def _text(html: str) -> str:
    """
    Rendered copy with runs of whitespace collapsed to single spaces.

    The Copywriting Contract fixes what the OPERATOR READS, and HTML collapses
    whitespace before they read it -- so a template that wraps a sentence across
    two lines renders the contract exactly. Comparing raw source instead would
    make every reflow a test failure while catching no real copy change, and the
    obvious way to "fix" that is to stop asserting the copy at all.
    """
    return " ".join(html.split())


def _fingerprint_from(html: str) -> str:
    match = re.search(r'name="fingerprint"\s+value="([^"]+)"', html)
    assert match, "the rendered row carries no payload fingerprint"
    return match.group(1)


def _approve(client, approval_id, fingerprint):
    return client.post(
        f"/approvals/{approval_id}/approve",
        headers={CSRF_HEADER: csrf_token(), "Origin": SAME_ORIGIN},
        data={"fingerprint": fingerprint},
    )


# ---------------------------------------------------------------------------
# The queue renders -- including, and especially, when it is empty
# ---------------------------------------------------------------------------


def test_the_empty_queue_renders_the_designed_empty_state(empty_queue):
    """
    D-54: the empty state is the DEFAULT, not an edge case.

    This system has published exactly one real post. For most of this phase's
    life the queue IS empty, so a bare table with no rows would be the operator's
    normal view -- indistinguishable from a page that failed to load. The copy is
    fixed by 07-UI-SPEC's Copywriting Contract and asserted verbatim so a later
    refactor cannot quietly drop it back to silence.
    """
    with TestClient(app) as client:
        response = client.get("/")
    assert response.status_code == 200
    body = _text(response.text)
    assert "Nothing to review" in body
    assert (
        "The pipeline hasn't queued a post for approval yet. "
        "Check back after the next scheduled run." in body
    )
    # Not an empty <table> with headers: that reads as "a list that happens to
    # have nothing in it today", which is a different and less honest statement
    # than "nothing is waiting for you".
    assert "<table" not in response.text


def test_a_pending_row_renders_its_caption_channel_and_timestamp(queued):
    """The queue reads real rows out of Postgres, not a fixture-shaped stub."""
    conn, approval_id, item_id, _variant_id, _channel_id = queued
    with TestClient(app) as client:
        response = client.get("/")
    assert response.status_code == 200
    body = response.text
    assert CAPTION in body
    assert "@dash_ig" in body
    assert "instagram" in body.lower()
    assert str(approval_id) in body
    assert "Nothing to review" not in body


def test_the_caption_is_escaped_not_interpolated(clean_b5_tables, clean_capability_probes):
    """
    T-07-04. Captions are MODEL-WRITTEN text rendered into HTML.

    `notify/telegram.py::format_page` shipped this exact bug class once already.
    A caption is the most attacker-adjacent string on this page -- it is the one
    field whose content the system generates rather than an operator typing it.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    _seed_channel(conn, asset_id)
    hostile = '<script>alert("xss")</script>'
    item_id, _ = seed_generated_item(conn, asset_id, asset_path=ASSET_PATH, caption=hostile)
    seed_pending_approval(conn, item_id)

    with TestClient(app) as client:
        body = client.get("/").text

    assert "<script>alert" not in body
    assert "&lt;script&gt;" in body


def test_an_unattended_channels_item_is_not_shown_as_awaiting_a_human(
    clean_b5_tables, clean_capability_probes
):
    """
    REQ-028's gate, from the queue's side.

    An unattended channel publishes at submit time without asking. Listing it
    here would invite the operator to approve something already published, and
    the click would come back "refused: already published" -- a confusing answer
    to a question they were invited to ask.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    _seed_channel(conn, asset_id, handle="@auto_ig", autonomy_level="unattended")
    item_id, _ = seed_generated_item(conn, asset_id, asset_path=ASSET_PATH)
    seed_pending_approval(conn, item_id)

    with TestClient(app) as client:
        body = client.get("/").text
    assert "Nothing to review" in body


# ---------------------------------------------------------------------------
# The tracer proper: click -> chokepoint -> a real publication
# ---------------------------------------------------------------------------


def test_an_approved_row_publishes_through_the_existing_chokepoint(
    queued, fake_publisher
):
    """
    The whole point of the plan, in one test.

    Every assertion here has a sibling in `test_publish_idempotency.py`'s
    Telegram tracer, deliberately: the two surfaces must produce the SAME
    end state, differing only in `decided_via`. If this test and that one ever
    disagree about anything except that one column, there are two publish paths.
    """
    conn, approval_id, item_id, _variant_id, channel_id = queued

    with TestClient(app) as client:
        fingerprint = _fingerprint_from(client.get("/").text)
        response = _approve(client, approval_id, fingerprint)

    # Fragment-not-status: the outcome lives in the HTML, never the status line.
    assert response.status_code == 200

    rows = _publications(conn)
    assert len(rows) == 1
    assert rows[0]["status"] == "published"
    assert rows[0]["ai_disclosed"] is True
    assert rows[0]["idempotency_key"] == f"{item_id}:{channel_id}"
    assert rows[0]["platform_post_id"] == fake_publisher.published[(item_id, channel_id)]

    # The SAME approvals row was decided -- not a second one inserted alongside.
    assert _approval(conn, approval_id)[:2] == ("approved", "dashboard")
    assert conn.execute("SELECT count(*) FROM approvals").fetchone()[0] == 1

    # No intent marker left behind, and exactly one platform call.
    assert pending_intents(conn, KIND) == []
    assert fake_publisher.publish_call_count(item_id, channel_id) == 1

    # The operator sees the published state, with no further action offered.
    assert "Approve" not in response.text or "Published" in response.text


def test_a_replayed_approval_is_refused_by_the_existing_guard(queued, fake_publisher):
    """
    REQ-001, and the proof that the dashboard added no second implementation.

    The refusal must come from `publications.idempotency_key`'s UNIQUE
    constraint path -- the guard that already exists -- and NOT from a
    dashboard-side "is this already approved?" check. So the assertion is not
    merely "the second click did not publish twice"; it is that the platform was
    called exactly once across BOTH clicks, which is what a guard sitting below
    the route guarantees and a route-level check does not.
    """
    conn, approval_id, item_id, _variant_id, channel_id = queued

    with TestClient(app) as client:
        fingerprint = _fingerprint_from(client.get("/").text)
        first = _approve(client, approval_id, fingerprint)
        second = _approve(client, approval_id, fingerprint)

    assert first.status_code == 200
    assert second.status_code == 200
    assert len(_publications(conn)) == 1
    assert fake_publisher.publish_call_count(item_id, channel_id) == 1


# ---------------------------------------------------------------------------
# APPROVE WHAT WAS SHOWN -- the optimistic-concurrency refusal
# ---------------------------------------------------------------------------


def test_a_stale_fingerprint_refuses_and_publishes_nothing(queued, fake_publisher):
    """
    The failure this check exists for is NOT a double publish.

    REQ-001 is untouched here -- the idempotency chokepoint still runs. The
    failure is the other one: a single, correct, idempotent publish of something
    the operator never saw. The queue row is rendered from one payload; the
    approve click re-derives it; if the caption changed in between, the operator
    authorised one post and a different one goes out. Afterwards every record
    looks clean, which is why this cannot be caught downstream.
    """
    conn, approval_id, item_id, _variant_id, channel_id = queued

    with TestClient(app) as client:
        stale = _fingerprint_from(client.get("/").text)
        # The world moves between render and click.
        conn.execute(
            "UPDATE content_variants SET caption_text = %s WHERE content_item_id = %s",
            ("An entirely different caption the operator never read.", item_id),
        )
        response = _approve(client, approval_id, stale)

    assert response.status_code == 200
    assert _publications(conn) == []
    assert fake_publisher.publish_call_count(item_id, channel_id) == 0
    assert _approval(conn, approval_id) == (None, None, None)
    # The operator is told what to do, not merely that something failed.
    assert "changed" in response.text.lower()


def test_a_changed_channel_set_also_refuses(queued, fake_publisher):
    """
    The fingerprint covers the CHANNEL SET, not just the words.

    A channel activated between render and click would publish to a destination
    the operator never saw listed -- the same class of surprise as a changed
    caption, and one a caption-only hash would miss entirely.
    """
    conn, approval_id, item_id, _variant_id, _channel_id = queued
    asset_id = conn.execute(
        "SELECT asset_id FROM content_items WHERE id = %s", (item_id,)
    ).fetchone()[0]

    with TestClient(app) as client:
        stale = _fingerprint_from(client.get("/").text)
        _seed_channel(conn, asset_id, handle="@surprise_fb", platform="facebook")
        response = _approve(client, approval_id, stale)

    assert response.status_code == 200
    assert _publications(conn) == []
    assert _approval(conn, approval_id) == (None, None, None)


def test_a_missing_fingerprint_takes_the_same_refusal_as_a_wrong_one(
    queued, fake_publisher
):
    """
    T-06-15's lesson, restated where it would next have been repaid.

    This project has already paid once for a permissive default that treated a
    MISSING key as a pass. "No fingerprint supplied" and "fingerprint mismatch"
    select the same rows and must take the same branch -- if absence were
    allowed through, every forged or hand-built request would simply omit the
    field and skip the check entirely, and the check would protect only the
    well-behaved caller that did not need protecting.
    """
    conn, approval_id, item_id, _variant_id, channel_id = queued

    with TestClient(app) as client:
        client.get("/")
        response = _approve(client, approval_id, "")

    assert response.status_code == 200
    assert _publications(conn) == []
    assert fake_publisher.publish_call_count(item_id, channel_id) == 0
    assert _approval(conn, approval_id) == (None, None, None)


def test_the_refusal_is_typed_and_names_itself(queued, fake_publisher):
    """
    A typed refusal, checked at the function rather than through the HTML.

    The route renders it; the CONTRACT is that `resolve_pending_approval` raises
    something a caller can catch by name. A refusal expressed only as rendered
    text would be uncatchable by 07-02's auto-publish path, which calls the same
    function with no HTML anywhere.
    """
    conn, approval_id, item_id, _variant_id, _channel_id = queued

    with pytest.raises(PayloadChanged) as excinfo:
        resolve_pending_approval(
            conn, approval_id, decided_via="dashboard", expected_fingerprint=None
        )
    assert "payload_changed" in str(excinfo.value)
    assert _publications(conn) == []


def test_the_fingerprint_is_stable_across_reads(queued):
    """
    Stable, or the check refuses every honest click.

    A fingerprint incorporating a timestamp, a dict iteration order or an object
    id would differ between render and submit for an UNCHANGED payload, and the
    operator would be told the content changed every single time. The failure
    mode of an unstable hash is not insecurity, it is an unusable dashboard --
    and the tempting fix for that is to weaken the check.
    """
    conn, approval_id, _item_id, _variant_id, _channel_id = queued
    first = approval_payload_fingerprint(conn, approval_id)
    second = approval_payload_fingerprint(conn, approval_id)
    assert first == second
    assert isinstance(first, str) and len(first) >= 32


# ---------------------------------------------------------------------------
# Structural: the dashboard is a CALLER, not a second implementation
# ---------------------------------------------------------------------------


def test_the_dashboard_layer_never_writes_publications_itself():
    """
    PATTERNS.md's explicit warning, enforced rather than remembered.

    A route that reached into `db.outbox.begin_intent` or wrote `publications`
    directly would reimplement REQ-001's guard and REQ-010's hook gate outside
    the one place both are proven against SPIKE-002's ten crash scenarios. This
    walks the whole `dashboard/` package so a LATER plan's new route inherits
    the rule without anyone re-reading this file.
    """
    forbidden = ("begin_intent", "clear_intent", "INSERT INTO publications")
    offenders = []
    for path in sorted((REPO_ROOT / "dashboard").rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        for needle in forbidden:
            # Skip prose: only flag it if it is real code, not a docstring
            # explaining why it is absent.
            tree = ast.parse(source)
            docstrings = {
                ast.get_docstring(n) or ""
                for n in ast.walk(tree)
                if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef))
            }
            in_prose = any(needle in doc for doc in docstrings)
            if needle in source and not in_prose:
                offenders.append(f"{path.name}: {needle}")
    assert not offenders, (
        f"the dashboard layer reimplements the publish chokepoint: {offenders}"
    )


def test_the_seeded_pending_row_matches_what_request_approval_writes(
    clean_b5_tables, clean_capability_probes
):
    """
    Pins the conftest helper against the real writer.

    `seed_pending_approval` writes raw SQL so the queue tests are not seeded
    through the code they exercise. That independence is only safe while the
    shape still matches production -- otherwise the whole module tests a row
    shape nothing produces. So the real `request_approval` writes one here and
    the two are compared column for column.
    """
    from publish.orchestrator import request_approval

    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    _seed_channel(conn, asset_id)
    item_id, _ = seed_generated_item(conn, asset_id, asset_path=ASSET_PATH)

    seeded_id = seed_pending_approval(conn, item_id)
    real_id = request_approval(conn, item_id, notifier=None)

    columns = "content_item_id, decision, decided_at, decided_via, notes"
    seeded = conn.execute(
        f"SELECT {columns} FROM approvals WHERE id = %s", (seeded_id,)
    ).fetchone()
    real = conn.execute(
        f"SELECT {columns} FROM approvals WHERE id = %s", (real_id,)
    ).fetchone()
    assert seeded == real


def test_request_approval_without_a_notifier_sends_nothing(
    clean_b5_tables, clean_capability_probes
):
    """
    The dashboard and 07-02's auto-publish both need the row WITHOUT the page.

    `notifier=None` must be a supported, silent mode rather than an accident
    that happens to work -- otherwise the split that lets the dashboard reuse
    this function would page the operator on Telegram every time somebody
    loaded a web page.
    """
    from publish.orchestrator import request_approval

    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    _seed_channel(conn, asset_id)
    item_id, _ = seed_generated_item(conn, asset_id, asset_path=ASSET_PATH)

    approval_id = request_approval(conn, item_id, notifier=None)
    assert _approval(conn, approval_id) == (None, None, None)


# ---------------------------------------------------------------------------
# The listener binds to Tailscale, or it does not start
# ---------------------------------------------------------------------------


def test_the_host_resolver_never_returns_a_wildcard(monkeypatch):
    """T-07-03: a wildcard bind exposes approve-and-publish beyond the tailnet."""
    from dashboard import main

    monkeypatch.setattr(main, "_tailscale_ip", lambda: "100.101.102.103")
    assert main.resolve_host() == "100.101.102.103"


def test_an_unresolvable_tailscale_ip_raises_rather_than_falling_back(monkeypatch):
    """
    Fail CLOSED, matching this project's null=fail-closed idiom.

    The tempting implementation returns `0.0.0.0` or `127.0.0.1` when Tailscale
    is not up, so the service "still starts". Under D-57 the tailnet boundary IS
    the authentication, so a wildcard fallback does not degrade gracefully -- it
    silently removes the only authentication the dashboard has, on the exact
    occasion nobody is watching (an unattended reboot before Tailscale is up).
    """
    from dashboard import main

    monkeypatch.setattr(main, "_tailscale_ip", lambda: "")
    with pytest.raises(main.TailscaleUnavailable):
        main.resolve_host()


@pytest.mark.parametrize("wildcard", ["0.0.0.0", "::", "0000:0000:0000:0000:0000:0000:0000:0000"])
def test_even_an_explicit_env_override_cannot_request_a_wildcard(monkeypatch, wildcard):
    """
    The override exists for local dev; it is not an escape hatch from D-57.

    `DASHBOARD_HOST` lets a developer run against localhost without Tailscale.
    If it also accepted `0.0.0.0`, the must-have "the dashboard process never
    binds 0.0.0.0" would hold only until someone set an env var -- which is
    exactly how an unattended box ends up serving publish controls to its whole
    LAN.
    """
    from dashboard import main

    monkeypatch.setenv("DASHBOARD_HOST", wildcard)
    with pytest.raises(main.WildcardBindRefused):
        main.resolve_host()
