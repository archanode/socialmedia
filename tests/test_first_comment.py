"""
D-71: the per-post install link moves to the FIRST COMMENT.

Operator-directed, 2026-09-11, from a supplied Facebook growth guide: no
outbound links in Facebook caption text; the caption points at the comments;
the tracked `/g/<uuid>` link posts as the first comment on BOTH Meta
platforms. The distribution claim behind the tactic is `[M]` -- under test,
never encoded as a fact -- and the machinery honours that in two ways these
tests pin:

* it is SWITCHABLE per platform from the asset record
  (`link_in_first_comment`), defaulting on;
* it FAILS SOFT. `firstComment` is `[CITED]` against Zernio's Instagram docs
  and unobserved live on either platform, so a bridge that rejects the field
  costs the comment, never the post: one retry with the field stripped, and a
  `publish.first_comment_not_placed` event so the operator can place it by
  hand.

What must never move: the REQ-002 disclosure stays in the CAPTION. The guard
reads the caption; a disclosure in a comment is one the platform can fold away
and the guard cannot see.
"""

from __future__ import annotations

import pytest

import ops.submit as submit
from connectors.fakes.fake_zernio import FakeZernioPublisher
from connectors.payload_builders import (
    build_facebook_post_info,
    build_instagram_post_info,
)
from generation.attribution import first_comment_for_post
from ops.submit import LINK_IN_COMMENTS_POINTER, submit_variant
from tests.test_publish_idempotency import (
    ApprovalNotifier,
    RecordingUpload,
    _seed_asset,
    _seed_channel,
    adapter_factory,
)
from tests.test_facebook_submit_payload import UUID, _FakeConn
from tests.test_submit_variant import seed_generated_item

TRACKED_URL = "https://ginrummysuper.app/g/feb792f4-a6ab-4678-afc4-4044cca0652e"
COMMENT = f"Play Now: {TRACKED_URL}"
CAPTION_WITH_LINK = (
    "A calm Sunday hand of gin rummy.\n\n"
    "Made with AI.\n\n"
    f"{COMMENT}\n\n"
    "#ginrummy #cardgames"
)


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def test_instagram_builder_carries_the_first_comment():
    post_info = build_instagram_post_info(caption="hi", first_comment=COMMENT)
    assert post_info["firstComment"] == COMMENT


def test_facebook_builder_carries_the_first_comment():
    post_info = build_facebook_post_info(
        media_items=[{"type": "photo", "url": TRACKED_URL}],
        disclosure_confirmed=True,
        first_comment=COMMENT,
        caption="Made with AI.",
    )
    assert post_info["firstComment"] == COMMENT


def test_no_first_comment_means_no_field():
    """Absence must be absence -- an empty firstComment on the wire would be
    the bridge's problem to interpret, and nobody has observed how it does."""
    assert "firstComment" not in build_instagram_post_info(caption="hi")
    assert "firstComment" not in build_facebook_post_info(
        media_items=[{"type": "photo", "url": TRACKED_URL}],
        disclosure_confirmed=True,
        caption="Made with AI.",
    )


# ---------------------------------------------------------------------------
# The construction site: caption transform is Facebook-only
# ---------------------------------------------------------------------------


def test_facebook_caption_points_at_the_comments(monkeypatch):
    monkeypatch.setattr(submit, "public_url_for", lambda _uuid: TRACKED_URL)
    post_info = submit.post_info_for(
        _FakeConn(False),
        platform="facebook",
        caption=CAPTION_WITH_LINK,
        kind="image",
        content_uuid=UUID,
        first_comment=COMMENT,
    )
    assert post_info["firstComment"] == COMMENT
    assert TRACKED_URL not in post_info["caption"], "the caption kept the link"
    assert LINK_IN_COMMENTS_POINTER in post_info["caption"]
    # REQ-002: the disclosure did not move.
    assert "made with ai" in post_info["caption"].casefold()


def test_instagram_caption_is_untouched(monkeypatch):
    """Instagram captions never carried the link (they do not linkify), so
    there is nothing to replace -- only the comment is added."""
    post_info = submit.post_info_for(
        _FakeConn(False),
        platform="instagram",
        caption="A calm Sunday hand.\n\nMade with AI.",
        kind="image",
        content_uuid=UUID,
        first_comment=COMMENT,
    )
    assert post_info["firstComment"] == COMMENT
    assert post_info["caption"] == "A calm Sunday hand.\n\nMade with AI."


def test_a_facebook_caption_without_the_link_line_is_byte_identical(monkeypatch):
    monkeypatch.setattr(submit, "public_url_for", lambda _uuid: TRACKED_URL)
    caption = "No link anywhere here. Made with AI."
    post_info = submit.post_info_for(
        _FakeConn(False),
        platform="facebook",
        caption=caption,
        kind="image",
        content_uuid=UUID,
        first_comment=COMMENT,
    )
    assert post_info["caption"] == caption


# ---------------------------------------------------------------------------
# The config switch (asset record, not a new file)
# ---------------------------------------------------------------------------


def _record(channels):
    return {
        "attribution": {"base_url": "https://ginrummysuper.app/g/"},
        "channels": channels,
    }


def test_first_comment_defaults_on_for_facebook_in_a_silent_record(monkeypatch):
    monkeypatch.setattr(
        "generation.compliance.load_asset_record",
        lambda _slug: _record([{"platform": "facebook"}, {"platform": "instagram"}]),
    )
    assert first_comment_for_post("x", TRACKED_URL, platform="facebook") == COMMENT
    # Operator 2026-11-23: Instagram never gets a link comment (not clickable;
    # the bio link is enough).
    assert first_comment_for_post("x", TRACKED_URL, platform="instagram") is None


def test_a_record_cannot_switch_the_instagram_comment_back_on(monkeypatch):
    monkeypatch.setattr(
        "generation.compliance.load_asset_record",
        lambda _slug: _record(
            [{"platform": "instagram", "link_in_first_comment": True}]
        ),
    )
    assert first_comment_for_post("x", TRACKED_URL, platform="instagram") is None


def test_an_explicit_false_switches_a_platform_off(monkeypatch):
    monkeypatch.setattr(
        "generation.compliance.load_asset_record",
        lambda _slug: _record(
            [
                {"platform": "facebook", "link_in_first_comment": False},
                {"platform": "instagram"},
            ]
        ),
    )
    assert first_comment_for_post("x", TRACKED_URL, platform="facebook") is None
    assert first_comment_for_post("x", TRACKED_URL, platform="instagram") is None


def test_an_empty_url_is_refused_loudly(monkeypatch):
    monkeypatch.setattr(
        "generation.compliance.load_asset_record",
        lambda _slug: _record([{"platform": "facebook"}]),
    )
    with pytest.raises(ValueError):
        first_comment_for_post("x", "  ", platform="facebook")


# ---------------------------------------------------------------------------
# End to end through the real submit path, against the fake bridge
# ---------------------------------------------------------------------------

GHOST_ASSET = r"C:\nonexistent\first-comment-artifact.jpg"


@pytest.fixture()
def board(clean_b5_tables, clean_capability_probes, monkeypatch):
    conn = clean_b5_tables
    asset_id = _seed_asset(conn, slug="fc-asset")
    ig = _seed_channel(conn, asset_id, "@fc_ig", platform="instagram", account="z-ig")
    fb = _seed_channel(conn, asset_id, "@fc_fb", platform="facebook", account="z-fb")
    item_id, variant_id = seed_generated_item(
        conn, asset_id, asset_path=GHOST_ASSET, caption=CAPTION_WITH_LINK
    )
    conn.execute(
        "UPDATE content_variants SET attribution_url = %s WHERE id = %s",
        (TRACKED_URL, variant_id),
    )
    monkeypatch.setattr(
        "generation.compliance.load_asset_record",
        lambda _slug: _record([{"platform": "facebook"}, {"platform": "instagram"}]),
    )
    return conn, {"instagram": ig, "facebook": fb}, item_id


def test_the_submit_path_places_the_stored_link_in_the_comment(board):
    conn, channels, item_id = board
    adapters = {
        channels["instagram"]: FakeZernioPublisher(platform="instagram"),
        channels["facebook"]: FakeZernioPublisher(platform="facebook"),
    }
    result = submit_variant(
        conn,
        content_item_id=item_id,
        channel_handles=["instagram:@fc_ig", "facebook:@fc_fb"],
        notifier=ApprovalNotifier(decision="approve"),
        adapter_for=adapter_factory(adapters),
        upload=RecordingUpload(),
    )
    assert result.ok

    ig_call = adapters[channels["instagram"]].calls[-1]
    # Operator 2026-11-23: no link comment on Instagram; its caption keeps
    # whatever it had.
    assert "firstComment" not in ig_call["post_info"]
    assert ig_call["post_info"]["caption"] == CAPTION_WITH_LINK

    fb_call = adapters[channels["facebook"]].calls[-1]
    assert fb_call["post_info"]["firstComment"] == COMMENT
    assert TRACKED_URL not in fb_call["post_info"]["caption"]
    assert LINK_IN_COMMENTS_POINTER in fb_call["post_info"]["caption"]
    assert "made with ai" in fb_call["post_info"]["caption"].casefold()


def test_a_bridge_that_rejects_the_field_costs_the_comment_not_the_post(board):
    """
    THE FAIL-SOFT CONTRACT. `firstComment` is unverified live; a 4xx from the
    bridge is the bridge ANSWERING (no post exists), so one retry without the
    field is REQ-001-safe -- and the gap is recorded for a human.
    """
    conn, channels, item_id = board
    rejecting = FakeZernioPublisher(platform="facebook", reject_first_comment=True)
    adapters = {channels["facebook"]: rejecting}
    result = submit_variant(
        conn,
        content_item_id=item_id,
        channel_handles=["facebook:@fc_fb"],
        notifier=ApprovalNotifier(decision="approve"),
        adapter_for=adapter_factory(adapters),
        upload=RecordingUpload(),
    )
    assert result.ok, "a rejected comment field cost the whole post"

    calls = [c for c in rejecting.calls if c["method"] == "publish"]
    assert len(calls) == 2
    assert "firstComment" in calls[0]["post_info"]
    assert "firstComment" not in calls[1]["post_info"]

    count = conn.execute(
        "SELECT count(*) FROM events "
        "WHERE category = 'publish.first_comment_not_placed'"
    ).fetchone()[0]
    assert count == 1


def test_an_item_with_no_stored_link_gets_no_comment(board):
    conn, channels, item_id = board
    conn.execute(
        "UPDATE content_variants SET attribution_url = NULL "
        "WHERE content_item_id = %s",
        (item_id,),
    )
    adapters = {channels["instagram"]: FakeZernioPublisher(platform="instagram")}
    result = submit_variant(
        conn,
        content_item_id=item_id,
        channel_handles=["instagram:@fc_ig"],
        notifier=ApprovalNotifier(decision="approve"),
        adapter_for=adapter_factory(adapters),
        upload=RecordingUpload(),
    )
    assert result.ok
    last = adapters[channels["instagram"]].calls[-1]
    assert "firstComment" not in last["post_info"]


def test_a_store_link_is_tagged_with_the_channel_it_is_posted_on(monkeypatch):
    """
    Blitzmate owner 2026-10-14: "always use the tagged links, one per channel.
    Never post untagged store links." `{channel}` in an extra link's base_url
    becomes the platform the comment is built for.
    """
    play = ("https://play.google.com/store/apps/details?id=com.blitzmate.app&referrer="
            "utm_source%3D{channel}%26utm_medium%3Dsocial%26utm_campaign%3Dprelaunch")
    monkeypatch.setattr(
        "generation.compliance.load_asset_record",
        lambda _slug: {
            "attribution": {
                "provider": "utm",
                "base_url": "https://play.example.co/?utm_source=social",
                "per_post_param": "utm_content",
                "call_to_action": "Play:",
                "extra_links": [{"label": "Android:", "base_url": play, "per_post_param": "none"}],
            },
            "channels": [{"platform": "facebook"}, {"platform": "instagram"}],
        },
    )
    url = "https://play.example.co/?utm_source=social&utm_content=abc"
    comment = first_comment_for_post("x", url, platform="facebook")
    assert "utm_source%3Dfacebook%26" in comment
    assert "{channel}" not in comment
    assert first_comment_for_post("x", url, platform="instagram") is None
