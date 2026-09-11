"""
`publish_approved_variant`: honouring a decision without re-asking a human.

The path under test is the tail of the stray-tap flow and of the bounded
auto-retry: an approvals row already says 'approved', so the operator must NOT
be paged again, and the publish must travel the same guard, the same outbox
markers and the same `publish_item` as every other path -- one chokepoint,
one more caller of it (REQ-001).

Also here, because this is the path that made them reachable:

* the D-40 partial retry finally works end to end: a refused channel's FRESH
  intent marker is cleared (pre-platform-safe -- the guard refused before any
  side effect), so it no longer strands a marker that poisoned every
  subsequent approval with `AlreadyInFlight` and paged `intent.stale` forever;
* a healthy publish no longer logs `intent.pending_on_startup` about its own
  forty-millisecond-old markers.
"""

from __future__ import annotations

import pytest

from ops.submit import publish_approved_variant
from publish.orchestrator import ApprovalAlreadyDecided
from connectors.fakes.fake_zernio import FakeZernioPublisher
from tests.test_publish_idempotency import (
    ApprovalNotifier,
    RecordingUpload,
    _seed_asset,
    _seed_channel,
    adapter_factory,
)
from tests.test_submit_variant import seed_generated_item

#: A path that does not exist ON PURPOSE: `_require_provenance` returns early
#: for absent bytes (absence is `upload_asset`'s refusal to make, with the
#: better message), and every test here injects `RecordingUpload`, which
#: uploads nothing -- so the publish path runs end to end without a signed
#: artifact on disk. What is under test is the approval/marker machinery, not
#: provenance; `test_provenance_before_upload.py` owns that.
GHOST_ASSET = r"C:\nonexistent\decided-path-artifact.jpg"


@pytest.fixture()
def decided(clean_b5_tables, clean_capability_probes):
    """One generated item, both Meta channels, and an APPROVED approvals row."""
    conn = clean_b5_tables
    asset_id = _seed_asset(conn, slug="decided-asset")
    ig = _seed_channel(conn, asset_id, "@dp_ig", platform="instagram", account="z-ig")
    fb = _seed_channel(conn, asset_id, "@dp_fb", platform="facebook", account="z-fb")
    item_id, variant_id = seed_generated_item(
        conn, asset_id, asset_path=GHOST_ASSET
    )
    approval_id = conn.execute(
        "INSERT INTO approvals (content_item_id, decision, decided_at, decided_via) "
        "VALUES (%s, 'approved', now(), 'telegram') RETURNING id",
        (item_id,),
    ).fetchone()[0]
    return conn, asset_id, {"instagram": ig, "facebook": fb}, item_id, approval_id


def _adapters(channels):
    return {
        channels["instagram"]: FakeZernioPublisher(platform="instagram"),
        channels["facebook"]: FakeZernioPublisher(platform="facebook"),
    }


def _markers(conn):
    return conn.execute(
        "SELECT intent_key FROM write_ahead_intents WHERE kind = 'publish'"
    ).fetchall()


def test_it_publishes_an_approved_item_without_paging_anyone(decided):
    conn, _asset_id, channels, item_id, _approval_id = decided
    adapters = _adapters(channels)

    result = publish_approved_variant(
        conn,
        content_item_id=item_id,
        channel_handles=["instagram:@dp_ig"],
        adapter_for=adapter_factory(adapters),
        upload=RecordingUpload(),
    )

    assert result.ok
    assert [r.status for r in result.results] == ["published"]
    status = conn.execute(
        "SELECT status FROM content_items WHERE id = %s", (item_id,)
    ).fetchone()[0]
    assert status == "approved"
    row = conn.execute(
        "SELECT status FROM publications WHERE content_item_id = %s", (item_id,)
    ).fetchone()
    assert row == ("published",)
    # And the whole run left no marker behind: begin -> publish -> clear.
    assert _markers(conn) == []


def test_it_refuses_an_item_nobody_approved(decided):
    conn, asset_id, channels, _item_id, _approval_id = decided
    orphan, _variant = seed_generated_item(conn, asset_id, asset_path=GHOST_ASSET)
    with pytest.raises(LookupError):
        publish_approved_variant(
            conn,
            content_item_id=orphan,
            channel_handles=["instagram:@dp_ig"],
            adapter_for=adapter_factory(_adapters(channels)),
            upload=RecordingUpload(),
        )


def test_begin_intents_for_decided_refuses_a_rejected_row(decided):
    from publish.orchestrator import begin_intents_for_decided

    conn, _asset_id, _channels, item_id, approval_id = decided
    conn.execute(
        "UPDATE approvals SET decision = 'rejected' WHERE id = %s", (approval_id,)
    )
    with pytest.raises(ApprovalAlreadyDecided):
        begin_intents_for_decided(conn, approval_id, item_id, [])


def test_the_d40_partial_retry_no_longer_strands_a_marker(decided):
    """
    THE STRANDED-MARKER BUG, end to end. Approval commits a fresh marker per
    channel BEFORE the guard runs; a channel refused post-approval (here:
    already published on the first pass) therefore had a marker for a publish
    that would never be attempted. It poisoned the NEXT approval of the same
    pair with AlreadyInFlight and paged `intent.stale` forever. The refusal
    branch now clears exactly this run's own marker -- pre-platform-safe,
    because a guard refusal proves nothing external happened.
    """
    conn, _asset_id, channels, item_id, _approval_id = decided
    adapters = _adapters(channels)
    upload = RecordingUpload()

    # Pass 1: Instagram only.
    first = publish_approved_variant(
        conn,
        content_item_id=item_id,
        channel_handles=["instagram:@dp_ig"],
        adapter_for=adapter_factory(adapters),
        upload=upload,
    )
    assert first.ok
    assert _markers(conn) == []

    # Pass 2, the D-40 retry: both channels. Instagram is refused by REQ-001's
    # guard (already published); Facebook publishes. The refused channel's
    # fresh marker -- committed by begin_intents_for_decided moments earlier --
    # must be GONE, or the third pass below dies with AlreadyInFlight.
    second = publish_approved_variant(
        conn,
        content_item_id=item_id,
        channel_handles=["instagram:@dp_ig", "facebook:@dp_fb"],
        adapter_for=adapter_factory(adapters),
        upload=upload,
    )
    by_channel = {r.channel_id: r for r in second.results}
    assert by_channel[channels["instagram"]].status == "refused"
    assert by_channel[channels["facebook"]].status == "published"
    assert _markers(conn) == [], "the refused channel stranded its fresh marker"

    # Pass 3: a replay is clean -- both refused, nothing stranded, no
    # AlreadyInFlight, and the Instagram fake was never asked to publish twice.
    third = publish_approved_variant(
        conn,
        content_item_id=item_id,
        channel_handles=["instagram:@dp_ig", "facebook:@dp_fb"],
        adapter_for=adapter_factory(adapters),
        upload=upload,
    )
    assert {r.status for r in third.results} == {"refused"}
    assert _markers(conn) == []
    ig_fake = adapters[channels["instagram"]]
    assert ig_fake.publish_call_count(item_id, channels["instagram"]) == 1


def test_a_healthy_publish_does_not_cry_pending_on_startup(decided):
    """
    Fix for the false alarm: `publish_item` snapshots pending markers AFTER its
    own were committed, so every healthy publish logged
    `intent.pending_on_startup` about itself. The run's own attempt ids are now
    passed as quiet; only genuine residue earns the event.
    """
    conn, _asset_id, channels, item_id, _approval_id = decided
    publish_approved_variant(
        conn,
        content_item_id=item_id,
        channel_handles=["instagram:@dp_ig"],
        adapter_for=adapter_factory(_adapters(channels)),
        upload=RecordingUpload(),
    )
    count = conn.execute(
        "SELECT count(*) FROM events WHERE category = 'intent.pending_on_startup'"
    ).fetchone()[0]
    assert count == 0, "a healthy publish reported its own marker as residue"


def test_genuine_residue_still_earns_the_event(decided):
    """The other direction: quieting our own markers must not quiet a crash's."""
    from db.outbox import pending_intents

    conn, _asset_id, _channels, _item_id, _approval_id = decided
    conn.execute(
        "INSERT INTO write_ahead_intents (kind, intent_key, attempt_id, payload_json) "
        "VALUES ('publish', 'residue:1', gen_random_uuid(), '{}')"
    )
    rows = pending_intents(conn, "publish", quiet_attempt_ids=["not-that-one"])
    assert [r["intent_key"] for r in rows] == ["residue:1"]
    count = conn.execute(
        "SELECT count(*) FROM events WHERE category = 'intent.pending_on_startup'"
    ).fetchone()[0]
    assert count == 1
