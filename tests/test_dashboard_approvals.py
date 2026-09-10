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
import subprocess

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from connectors.fakes.fake_zernio import FakeZernioPublisher
from dashboard.app import app
from dashboard.auth import CSRF_HEADER, csrf_token
from db.outbox import pending_intents
from ops.submit import (
    ApprovalAlreadyDecided,
    PayloadChanged,
    approval_payload_fingerprint,
    resolve_pending_approval,
)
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
    conn, asset_id, handle="@dash_ig", platform="instagram", autonomy_level="gated",
    status="active",
):
    """
    A channel as MIGRATION 017 leaves one, which is `gated` and not NULL.

    The default was `None` until 2026-09-08, and that was a fixture telling a
    small lie about production. 017 sets `DEFAULT 'gated'` AND backfills every
    existing NULL, so no production row holds NULL today. Both read as gated
    (`autonomy_level_for` resolves NULL and every unrecognised string that way),
    so nothing about behaviour changed -- but the stored VALUE is in the payload
    fingerprint, and a fixture seeded NULL makes the rejection demotion look
    like a payload change when in production it is a no-op. That difference is
    the whole of CR-02: seeded NULL, the bug hides behind `PayloadChanged`.
    """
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
# D-66: the project selector scopes to ONE asset -- proven with TWO assets
# ---------------------------------------------------------------------------


def test_queue_context_scopes_rows_by_asset_id(
    clean_b5_tables, clean_capability_probes
):
    """
    The unit-level companion, direct on `queue_context` -- no HTTP, no
    template, so a template-layer coincidence cannot produce a false pass here.
    Also the regression proof for the unscoped default: omitting `asset_id`
    must still return every pending row, unchanged from before this plan.
    """
    from dashboard.routes.approvals import queue_context

    conn = clean_b5_tables
    asset_a = _seed_asset(conn, slug="rows-alpha")
    asset_b = _seed_asset(conn, slug="rows-beta")
    _seed_channel(conn, asset_a, handle="@rows_alpha_ig")
    _seed_channel(conn, asset_b, handle="@rows_beta_ig")
    item_a, _ = seed_generated_item(conn, asset_a, asset_path=ASSET_PATH)
    item_b, _ = seed_generated_item(conn, asset_b, asset_path=ASSET_PATH)
    seed_pending_approval(conn, item_a)
    seed_pending_approval(conn, item_b)

    scoped = queue_context(conn, asset_id=asset_a)["queue_rows"]
    assert len(scoped) == 1, scoped
    assert scoped[0]["asset_id"] == asset_a

    both = queue_context(conn)["queue_rows"]
    assert len(both) == 2, both
    assert {r["asset_id"] for r in both} == {asset_a, asset_b}


def test_the_queue_scopes_to_asset_id_with_two_asset_containment(
    clean_b5_tables, clean_capability_probes
):
    """
    T-09-08's control, on `test_dashboard_performance.py`'s exact discipline.

    Production has exactly one asset (D-63.3), so a one-asset test structurally
    cannot detect cross-asset leakage -- it would pass against completely
    broken scoping just as readily as against correct scoping. Two seeded,
    distinguishable assets, each with its own pending approval, are the only
    fixture that can tell "correctly scoped" from "coincidentally correct".
    """
    conn = clean_b5_tables
    asset_a = _seed_asset(conn, slug="approvals-alpha")
    asset_b = _seed_asset(conn, slug="approvals-beta")
    _seed_channel(conn, asset_a, handle="@alpha_ig")
    _seed_channel(conn, asset_b, handle="@beta_ig")

    caption_a = "A quiet table for asset alpha. AI-generated."
    caption_b = "A quiet table for asset beta. AI-generated."
    item_a, _ = seed_generated_item(
        conn, asset_a, asset_path=ASSET_PATH, caption=caption_a
    )
    item_b, _ = seed_generated_item(
        conn, asset_b, asset_path=ASSET_PATH, caption=caption_b
    )
    seed_pending_approval(conn, item_a)
    seed_pending_approval(conn, item_b)

    # NON-VACUITY FLOOR. Two DIFFERENT assets with two DIFFERENT captions, or
    # every containment assertion below could hold vacuously.
    assert asset_a != asset_b
    assert caption_a != caption_b

    with TestClient(app) as client:
        scoped_to_a = client.get(f"/approvals?asset_id={asset_a}").text
        scoped_to_b = client.get(f"/approvals?asset_id={asset_b}").text

    assert caption_a in scoped_to_a, "asset A's own pending post did not render"
    assert caption_b not in scoped_to_a, (
        "asset B's caption leaked into a response scoped to asset A"
    )

    assert caption_b in scoped_to_b, "asset B's own pending post did not render"
    assert caption_a not in scoped_to_b, (
        "asset A's caption leaked into a response scoped to asset B"
    )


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


def test_a_replayed_approval_is_refused_and_does_not_rewrite_the_audit_row(
    queued, fake_publisher
):
    """
    REQ-001, and the proof that the dashboard added no second implementation.

    The property is that the platform was called exactly once across BOTH
    clicks -- not merely that the second click did not publish twice. A
    route-level "is this already approved?" check does not give that; a guard
    below the route does.

    RENAMED AND STRENGTHENED, 2026-09-08 (CR-02/WR-10). It was
    `..._refused_by_the_existing_guard`, and named the guard it expected:
    `publications.idempotency_key`'s UNIQUE constraint, reached by letting the
    replay travel the whole path. That refusal still exists and still works, but
    it is no longer the FIRST thing the replay meets -- `resolve_pending_
    approval` now refuses a row that is not pending, because the
    already-published replay was only ever one of three ways a decided approval
    could be re-approved, and the other two (a REJECTED row, and an approved row
    whose publish crashed before any `publications` row existed) had no guard at
    all. Reaching the refusal one layer earlier changes nothing this test
    protects: the assertions below are unchanged and one is added.

    The added assertion is WR-10. `_finalize_decision`'s UPDATE had no
    `WHERE decision IS NULL`, so a dashboard replay of a TELEGRAM approval moved
    `decided_at` to now() and rewrote `decided_via` to `'dashboard'` -- the
    audit answer to "who approved this, and how", quietly destroyed by a second
    tap that correctly published nothing.
    """
    conn, approval_id, item_id, _variant_id, channel_id = queued

    with TestClient(app) as client:
        fingerprint = _fingerprint_from(client.get("/").text)
        first = _approve(client, approval_id, fingerprint)
        after_first = _approval(conn, approval_id)
        second = _approve(client, approval_id, fingerprint)

    assert first.status_code == 200
    assert second.status_code == 200
    assert len(_publications(conn)) == 1
    assert fake_publisher.publish_call_count(item_id, channel_id) == 1

    # The decision record is exactly what the FIRST click wrote -- same
    # decision, same channel, same timestamp to the microsecond.
    assert _approval(conn, approval_id) == after_first


# ---------------------------------------------------------------------------
# CR-02: a REJECTION is a decision, and the payload fingerprint does not carry it
# ---------------------------------------------------------------------------


def _reject_as_telegram_does(conn, approval_id, channel_ids):
    """
    Reproduce `publish.orchestrator.approve_and_begin`'s reject branch exactly.

    Not `approve_and_begin` itself: that path needs a notifier and a poll loop,
    and what this test is about is the STATE a rejection leaves behind, not how
    Telegram produced it. The two writes it makes are copied verbatim from
    `publish/orchestrator.py` -- the decision row, and REQ-028's demotion of
    every channel the post was aimed at.

    The demotion is included precisely because it is a no-op here, and that is
    the point of the bug: after migration 017 every channel is `gated` by
    default, so demoting an already-gated channel changes no value the payload
    fingerprint hashes.
    """
    from ops.graduation import DEMOTED_BY_REJECTION, demote

    conn.execute(
        "UPDATE approvals SET decision = %s, decided_at = now(), "
        "decided_via = %s WHERE id = %s",
        ("rejected", "telegram", approval_id),
    )
    for channel_id in channel_ids:
        demote(conn, channel_id, reason=DEMOTED_BY_REJECTION)


def test_a_rejected_approval_cannot_be_published_from_a_stale_dashboard_tab(
    queued, fake_publisher
):
    """
    CR-02. The human's "no", and the click that used to overwrite it.

    The sequence is entirely on the operator's own devices and needs no
    attacker: the queue is open on a phone, Telegram pages them for the same
    item, they tap **Reject**, and then they tap **Approve** on the tab that was
    already open. Before the fix that published the rejected post to a live
    brand channel AND rewrote `decision='rejected'` to `'approved',
    decided_via='dashboard'` -- so afterwards nothing in the record said a human
    had ever said no.

    Nothing downstream refused it. `AlreadyPublished` needs a `publications`
    row and a rejection leaves none. `_publishable_variant` reads the variant
    and its gates, never the decision. And the fingerprint -- asserted below
    rather than argued -- is byte-identical across the rejection, because it
    hashes the payload and the channels' autonomy levels and a rejection's
    demotion is a no-op on an already-gated channel.
    """
    conn, approval_id, item_id, _variant_id, channel_id = queued

    with TestClient(app) as client:
        fingerprint = _fingerprint_from(client.get("/").text)

        _reject_as_telegram_does(conn, approval_id, [channel_id])
        rejected_row = _approval(conn, approval_id)
        assert rejected_row[:2] == ("rejected", "telegram")

        # The fingerprint does not save you. Asserted, because the whole finding
        # rests on it: "approve what was shown" guards the payload, and the
        # payload did not change -- the DECISION did.
        assert approval_payload_fingerprint(conn, approval_id) == fingerprint

        response = _approve(client, approval_id, fingerprint)

    assert response.status_code == 200

    # Nothing published, and no platform call at all.
    assert _publications(conn) == []
    assert fake_publisher.publish_call_count(item_id, channel_id) == 0
    assert pending_intents(conn, KIND) == [], "no intent marker may survive"

    # The human's decision is still the record, untouched -- decision,
    # decided_via and decided_at all exactly as the rejection left them.
    assert _approval(conn, approval_id) == rejected_row

    # And the operator is told the truth: nothing failed, nothing published,
    # the decision stands. No Retry button (07-UI-SPEC removes an action that
    # cannot safely be taken, rather than disabling it).
    body = _text(response.text)
    assert "Nothing was published" in body
    assert "rejected" in body.lower()
    assert "Retry" not in body


def test_the_decision_refusal_is_typed_and_names_itself(queued, fake_publisher):
    """
    The same contract `test_the_refusal_is_typed_and_names_itself` asserts for
    the fingerprint: a caller with no HTML anywhere -- 07-02's auto-publish path
    -- must be able to catch this by name rather than parse rendered text.
    """
    conn, approval_id, _item_id, _variant_id, channel_id = queued
    fingerprint = approval_payload_fingerprint(conn, approval_id)
    _reject_as_telegram_does(conn, approval_id, [channel_id])

    with pytest.raises(ApprovalAlreadyDecided) as excinfo:
        resolve_pending_approval(
            conn,
            approval_id,
            decided_via="dashboard",
            expected_fingerprint=fingerprint,
        )
    assert "already_decided" in str(excinfo.value)
    assert excinfo.value.decision == "rejected"
    assert _publications(conn) == []


@pytest.mark.parametrize(
    "decision",
    [
        "rejected",
        "approved",
        # A vocabulary this code has not been taught. `approvals.decision` is
        # plain TEXT with no CHECK (002_full_schema.sql:401), deliberately -- so
        # an unrecognised value is a state the database can really hold, not a
        # hypothetical.
        "deferred",
        "REJECTED",
    ],
)
def test_every_decision_that_is_not_pending_takes_the_same_refusal(
    queued, fake_publisher, decision
):
    """
    T-06-15's lesson, at the one place it had not yet been applied.

    The guard is an ALLOWLIST: `decision IS NULL` is the only value that
    proceeds. Written the tempting way round -- `if decision == "rejected"` --
    a casing difference, a future vocabulary or another writer's value would
    each restore exactly the permissive default this project has already paid
    for once, and the failure would be a live publish rather than a bad report.

    `'REJECTED'` and `'deferred'` are in here for that reason and not for
    completeness: they are the spellings a denylist would let through.
    """
    conn, approval_id, item_id, _variant_id, channel_id = queued
    fingerprint = approval_payload_fingerprint(conn, approval_id)
    conn.execute(
        "UPDATE approvals SET decision = %s, decided_at = now(), "
        "decided_via = %s WHERE id = %s",
        (decision, "telegram", approval_id),
    )
    before = _approval(conn, approval_id)

    with pytest.raises(ApprovalAlreadyDecided):
        resolve_pending_approval(
            conn,
            approval_id,
            decided_via="dashboard",
            expected_fingerprint=fingerprint,
        )

    assert _publications(conn) == []
    assert fake_publisher.publish_call_count(item_id, channel_id) == 0
    assert _approval(conn, approval_id) == before


def test_an_unreadable_decision_refuses_exactly_as_a_rejection_does(monkeypatch):
    """
    A decision that could not be READ must not read as "not yet decided".

    The two are indistinguishable under a bare `state["decision"]`-with-a-
    default, and only one of them is safe to publish. This is the same asymmetry
    as the fingerprint's "absence and mismatch take the same branch", and the
    same one `context_report`'s `ran_under_service` had to be rewritten for: an
    absence is not evidence of a pass.

    Driven by removing the key from what `_approval_states` returns -- i.e. the
    query stopped selecting the column, which is exactly how this regresses.
    """
    from ops import submit

    logged = []
    monkeypatch.setattr(
        submit, "log_event", lambda conn, category, **detail: logged.append(detail)
    )
    monkeypatch.setattr(
        submit,
        "_approval_states",
        lambda conn, **kw: [
            {
                "approval_id": 1,
                "requested_at": None,
                "content_item_id": 7,
                "content_uuid": "u",
                "kind": "image",
                "asset_id": 1,
                "variant_id": 1,
                "caption_text": "c",
                "asset_path": "p",
                # no "decision" key at all
                "channels": [],
            }
        ],
    )

    with pytest.raises(ApprovalAlreadyDecided) as excinfo:
        submit.resolve_pending_approval(
            object(), 1, decided_via="dashboard", expected_fingerprint="anything"
        )
    assert "unreadable" in str(excinfo.value)
    assert logged and logged[0]["reason"] == "already_decided"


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
# CR-03: `needs_operator` is not a failure, and must not be offered a Retry
# ---------------------------------------------------------------------------


def _outcome(monkeypatch, *results):
    """
    Drive the route with a chosen set of `ChannelResult`s.

    The publish layer is replaced, NOT the classification: the real route, the
    real template and the real copy all run. What is stubbed is only the thing
    a test cannot otherwise produce here -- a `needs_operator` result arriving
    at the route.

    That it cannot otherwise be produced is itself worth writing down.
    `needs_operator` needs a STALE intent marker (one whose attempt id is not
    this run's), and `_finalize_decision` calls `begin_intent` for every channel
    before `publish_item` ever runs -- so a stale marker raises `AlreadyInFlight`
    out of the approval transaction first, and the route never reaches the
    classification at all. The review's stated route (approve -> crash ->
    Retry) therefore lands on WR-09's uncaught 500 today rather than on this
    branch. The branch is still wrong, and is still the production adapter's own
    outcome: `ZernioPublisher` implements no `published_post_id` probe by design
    (`publish/orchestrator.py:944-948`), so the moment WR-09 is caught, or a
    second entry point calls `publish_item` with a marker present, this is what
    the operator reads.
    """
    from ops.submit import SubmitResult

    monkeypatch.setattr(
        "dashboard.routes.approvals.resolve_pending_approval",
        lambda conn, approval_id, **kw: SubmitResult(
            content_item_id=1,
            content_uuid="00000000-0000-0000-0000-000000000000",
            approval=None,
            results=list(results),
        ),
    )


def test_an_unknown_publish_state_is_not_reported_as_a_failure(queued, monkeypatch):
    """
    CR-03. The one status that means "we do not know", rendered as a definite no.

    `ChannelResult.status` documents four values and says of this one: "known-
    uncertain. The marker is still set and nothing automatic will touch this
    channel again." The route split on `r.status != "published"`, so it landed
    in `failed`, was rendered `Publish failed: {reason}` in Critical-red, and
    carried a **Retry** button.

    Both halves of that are dangerous in the same direction. The operator is
    told a post did not go out when it may be live on a brand page, and is
    handed the one action that duplicates it. When Retry refuses, the next move
    is to post it by hand -- REQ-001's failure, re-entered through the copy
    rather than through the code.
    """
    from publish.orchestrator import ChannelResult

    conn, approval_id, _item_id, _variant_id, channel_id = queued
    _outcome(
        monkeypatch,
        ChannelResult(channel_id, "needs_operator", error="no probe available"),
    )

    with TestClient(app) as client:
        response = _approve(client, approval_id, "irrelevant")

    body = _text(response.text)
    assert response.status_code == 200

    # It is named as unknown, not as a failure.
    assert "UNKNOWN" in body
    assert "may or may not be live" in body
    assert "Publish failed" not in body
    assert "did not publish" not in body

    # Warning-amber, not Critical-red: absence of evidence is not a negative
    # result, and red reads as one.
    assert "warning-line" in response.text
    assert "error-line" not in response.text

    # And the operator is pointed at the tool that resolves it, not at a button.
    assert "publish_recover" in body
    assert "Retry" not in body
    assert "repost it by hand" in body


def test_a_mixed_outcome_offers_no_retry_while_any_channel_is_unknown(
    queued, monkeypatch
):
    """
    The mixed case is the one a third branch beside the old two would miss.

    Channel A unknown, channel B genuinely failed. A Retry offered for B is a
    Retry offered on a row where A may already be live -- and the operator
    cannot see which channel the button applies to. Uncertainty outranks
    failure for exactly this reason.
    """
    from publish.orchestrator import ChannelResult

    conn, approval_id, _item_id, _variant_id, channel_id = queued
    _outcome(
        monkeypatch,
        ChannelResult(channel_id, "needs_operator", error="no probe available"),
        ChannelResult(channel_id + 1, "failed", error="the platform returned 502"),
    )

    with TestClient(app) as client:
        response = _approve(client, approval_id, "irrelevant")

    body = _text(response.text)
    # Both facts are reported, each in its own words and its own severity.
    assert "UNKNOWN" in body
    assert "did not publish" in body
    # And no retry, because one of the two channels must not be re-attempted.
    assert "Retry" not in body


def test_a_genuine_all_channel_failure_still_says_so_and_offers_no_dead_button(
    queued, monkeypatch
):
    """
    The other side of the same split: a real failure must NOT be softened.

    Splitting `needs_operator` out is only correct if what remains still reads
    as the definite negative it is -- UI-SPEC's `Publish failed: {reason}.
    {next step}`. The Retry button goes because by this point the approval is
    decided and CR-02's guard would refuse the second POST: a button that cannot
    act is worse on this screen than no button, because the move after a dead
    button is to post by hand.
    """
    from publish.orchestrator import ChannelResult

    conn, approval_id, _item_id, _variant_id, channel_id = queued
    _outcome(
        monkeypatch,
        ChannelResult(channel_id, "failed", error="the platform returned 502"),
    )

    with TestClient(app) as client:
        response = _approve(client, approval_id, "irrelevant")

    body = _text(response.text)
    assert "Publish failed: the platform returned 502" in body
    assert "UNKNOWN" not in body
    assert "Retry" not in body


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


# ---------------------------------------------------------------------------
# Finding the CLI at all -- the half the stubs above cannot see
# ---------------------------------------------------------------------------
#
# EVERY TEST ABOVE REPLACES `_tailscale_ip` WHOLESALE, so none of them exercises
# the subprocess lookup -- and that is exactly how a real defect survived to
# production. The original lookup ran `["tailscale", "ip", "-4"]`, the bare
# name, justified by "the CLI CLAUDE.md already names as installed". Installed
# it is; on PATH it is not. The Windows installer puts `tailscale.exe` in
# `C:\Program Files\Tailscale\` and adds nothing to PATH, so the bare name
# raised FileNotFoundError -> "" -> TailscaleUnavailable -> refuse to start.
#
# Every layer did precisely what it was designed to do, the failure was
# fail-closed and loud, and the dashboard still could not run on the only
# machine this project has. Measured 2026-09-10 with Tailscale up and healthy
# on 100.81.27.81. The tests below drive the search itself.


def test_the_cli_search_falls_back_past_a_bare_name_that_is_not_on_path(monkeypatch):
    """
    A PATH miss must CONTINUE the search, not end it.

    This is the regression for the shipped defect. `tailscale` raises
    FileNotFoundError exactly as it does on a stock Windows box; the Program
    Files path answers. A resolver that gives up on the first OSError returns
    "" here and the test goes red.
    """
    from dashboard import main

    tried: list[str] = []

    def fake_run(argv, **kwargs):
        tried.append(argv[0])
        if argv[0] == "tailscale":
            raise FileNotFoundError(argv[0])
        return subprocess.CompletedProcess(argv, 0, stdout="100.81.27.81\n", stderr="")

    monkeypatch.delenv("TAILSCALE_BIN", raising=False)
    monkeypatch.setattr(main.subprocess, "run", fake_run)

    assert main._tailscale_ip() == "100.81.27.81"
    # NON-VACUITY: the bare name really was attempted first, so this proves a
    # fallback rather than a resolver that only ever looks in Program Files.
    assert tried[0] == "tailscale", tried
    assert len(tried) > 1, tried


def test_the_cli_search_prefers_path_and_stops_on_the_first_answer(monkeypatch):
    """
    PATH first, and no further probing once something answers.

    The order is the compatibility guarantee: a Linux box, or an operator who
    put the CLI on PATH, must keep the behaviour it had before the fallback
    existed -- one call, to `tailscale`.
    """
    from dashboard import main

    tried: list[str] = []

    def fake_run(argv, **kwargs):
        tried.append(argv[0])
        return subprocess.CompletedProcess(argv, 0, stdout="100.64.0.1\n", stderr="")

    monkeypatch.delenv("TAILSCALE_BIN", raising=False)
    monkeypatch.setattr(main.subprocess, "run", fake_run)

    assert main._tailscale_ip() == "100.64.0.1"
    assert tried == ["tailscale"], tried


def test_the_cli_search_returns_empty_when_nothing_answers_anywhere(monkeypatch):
    """
    Exhausting every candidate is still "no address", which still refuses.

    The fallback widened where we LOOK. It must not have widened what counts as
    success -- `resolve_host` refusing to start is the D-57 guarantee, and a
    search that eventually guessed an address would dismantle it.
    """
    from dashboard import main

    def fake_run(argv, **kwargs):
        raise FileNotFoundError(argv[0])

    monkeypatch.delenv("TAILSCALE_BIN", raising=False)
    monkeypatch.setattr(main.subprocess, "run", fake_run)

    assert main._tailscale_ip() == ""
    with pytest.raises(main.TailscaleUnavailable):
        main.resolve_host()


def test_tailscale_bin_overrides_the_search_entirely(monkeypatch):
    """
    A non-standard install is one env var, and it REPLACES the list rather than
    prepending to it -- an operator who names a binary should not silently get
    a different one when theirs is broken.
    """
    from dashboard import main

    tried: list[str] = []

    def fake_run(argv, **kwargs):
        tried.append(argv[0])
        return subprocess.CompletedProcess(argv, 0, stdout="100.99.99.99\n", stderr="")

    monkeypatch.setenv("TAILSCALE_BIN", r"D:\ts\tailscale.exe")
    monkeypatch.setattr(main.subprocess, "run", fake_run)

    assert main._tailscale_ip() == "100.99.99.99"
    assert tried == [r"D:\ts\tailscale.exe"], tried


def test_a_nonzero_exit_continues_the_search_rather_than_accepting_stdout(monkeypatch):
    """
    `tailscale ip -4` exits non-zero while the daemon is still coming up, and
    can print a diagnostic to stdout while doing it. That text is not an
    address, and taking it would hand `resolve_host` a bind target made of an
    error message.
    """
    from dashboard import main

    def fake_run(argv, **kwargs):
        if argv[0] == "tailscale":
            return subprocess.CompletedProcess(argv, 1, stdout="not logged in\n", stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="100.81.27.81\n", stderr="")

    monkeypatch.delenv("TAILSCALE_BIN", raising=False)
    monkeypatch.setattr(main.subprocess, "run", fake_run)

    assert main._tailscale_ip() == "100.81.27.81"


def _unspecified_spellings() -> list[str]:
    """
    Every way to write "every interface", GENERATED from the IPv6 text grammar
    and then filtered by an INDEPENDENT oracle -- never copied from
    `dashboard.main`.

    CR-04 is why this function exists. The test it replaces parametrized over
    `["0.0.0.0", "::", "0000:0000:...:0000"]` -- three of the five strings the
    implementation's own `_WILDCARDS` frozenset already listed. A test that
    enumerates the implementation's list can only ever confirm the entries that
    are there; it is structurally incapable of finding the ones that are
    missing, and two were: `DASHBOARD_HOST='::0'` bound `::`, and
    `'::ffff:0.0.0.0'` bound the mapped IPv4 wildcard.

    So the spellings are DERIVED instead. `::` compresses any run of zero
    groups and each written group may be padded to 1-4 hex digits, so the
    grammar is enumerable even though the resulting string set is not something
    anyone would write out by hand. `ipaddress` -- which is not the code under
    test and does not import it -- then decides which of the candidates really
    are the unspecified address. The implementation is never consulted.
    """
    import ipaddress

    candidates = {"0.0.0.0"}
    for left in range(0, 8):
        for right in range(0, 8 - left):
            for width in (1, 2, 4):
                group = "0" * width
                candidates.add(
                    ":".join([group] * left) + "::" + ":".join([group] * right)
                )
    for width in (1, 2, 4):
        candidates.add(":".join(["0" * width] * 8))
    # The IPv4-mapped forms, which are a second address family's wildcard
    # wearing an IPv6 costume.
    candidates.update(
        {"::ffff:0.0.0.0", "::ffff:0:0", "0:0:0:0:0:ffff:0:0", "::ffff:0000:0000"}
    )

    spellings = []
    for candidate in sorted(candidates):
        try:
            address = ipaddress.ip_address(candidate)
        except ValueError:
            continue
        mapped = getattr(address, "ipv4_mapped", None)
        if address.is_unspecified or (mapped is not None and mapped.is_unspecified):
            spellings.append(candidate)
    return spellings


UNSPECIFIED_SPELLINGS = _unspecified_spellings()


def test_the_generated_wildcard_spellings_are_not_a_vacuous_set():
    """
    The floor this phase has now paid for seven times.

    A generator that produced nothing would make every parametrized case below
    vanish silently, and pytest would report a green run over zero assertions --
    which is the failure this phase has hit with a `-k` filter selecting 0 of
    17, a `-m slow` gate deselecting all 9 safety tests, and a CSRF walker over
    0 routes. So the set is asserted to be large AND to contain, by name, the
    two spellings that were actually getting through.
    """
    assert len(UNSPECIFIED_SPELLINGS) > 50, (
        f"the spelling generator produced only {len(UNSPECIFIED_SPELLINGS)} "
        f"candidates -- the grammar walk is broken and every case below is vacuous"
    )
    for measured_hole in ("::0", "0::0", "::0000", "::ffff:0.0.0.0"):
        assert measured_hole in UNSPECIFIED_SPELLINGS


@pytest.mark.parametrize("spelling", UNSPECIFIED_SPELLINGS)
def test_every_spelling_of_the_unspecified_address_is_a_wildcard(spelling):
    """
    The PROPERTY: the resolved address must not be unspecified. Not a denylist.

    Under D-57 the tailnet boundary is the dashboard's only authentication, so
    a spelling that slips through does not expose a little more of the
    dashboard -- it serves approve-and-publish to the whole LAN with no
    authentication at all. IPv6 has an unbounded number of ways to write zero,
    so a set of strings can never be complete and its incompleteness is
    invisible; `ipaddress` normalises all of them to one object, which is why
    the check is now a question about the address rather than about the text.
    """
    from dashboard import main

    assert main.is_wildcard(spelling), (
        f"{spelling!r} is the unspecified address -- ipaddress says so -- and "
        f"is_wildcard let it through"
    )


@pytest.mark.parametrize("spelling", ["", "*"])
def test_the_non_address_spellings_of_every_interface_are_also_refused(spelling):
    """
    `""` is uvicorn's own "bind everything" and `"*"` is the spelling an
    operator reaches for by analogy with a firewall rule. Neither parses as an
    address, so neither can be settled by the property check -- they are the
    whole of what is left to enumerate, and they are enumerated deliberately
    rather than by accident.
    """
    from dashboard import main

    assert main.is_wildcard(spelling)


@pytest.mark.parametrize(
    "address", ["100.101.102.103", "127.0.0.1", "::1", "192.168.1.10", "fe80::1"]
)
def test_a_specific_address_is_not_mistaken_for_a_wildcard(address):
    """
    The negative control, without which the whole property could be satisfied by
    `return True` -- and every one of the refusal tests above would still pass
    while the dashboard refused to start at all.
    """
    from dashboard import main

    assert not main.is_wildcard(address)


@pytest.mark.parametrize(
    "spelling",
    # A representative slice rather than all 114: this case boots the whole
    # resolver per parameter, and the property itself is already covered
    # exhaustively above. These four are the ones that MEASURABLY got through
    # the old frozenset, plus the two it did catch, so the case is anchored on
    # real holes rather than on a sample.
    ["0.0.0.0", "::", "::0", "0::0", "::0000", "::ffff:0.0.0.0"],
)
def test_even_an_explicit_env_override_cannot_request_a_wildcard(monkeypatch, spelling):
    """
    The override exists for local dev; it is not an escape hatch from D-57.

    `DASHBOARD_HOST` lets a developer run against localhost without Tailscale.
    If it also accepted a wildcard, the must-have "the dashboard process never
    binds 0.0.0.0" would hold only until someone set an env var -- which is
    exactly how an unattended box ends up serving publish controls to its whole
    LAN. `resolve_host`, not just `is_wildcard`: the predicate being right is
    worth nothing if the caller stops asking it.
    """
    from dashboard import main

    monkeypatch.setenv("DASHBOARD_HOST", spelling)
    with pytest.raises(main.WildcardBindRefused):
        main.resolve_host()


def test_a_wildcard_from_tailscale_itself_is_refused_too(monkeypatch):
    """
    The second caller of the same predicate.

    `resolve_host` checks the env override AND whatever `tailscale ip -4`
    printed. Only the first had a test, so the second could have been left on
    the old membership check indefinitely -- and it is the path that runs on the
    unattended box, where nobody is reading the output.
    """
    from dashboard import main

    monkeypatch.delenv("DASHBOARD_HOST", raising=False)
    monkeypatch.setattr(main, "_tailscale_ip", lambda: "::0")
    with pytest.raises(main.TailscaleUnavailable):
        main.resolve_host()
