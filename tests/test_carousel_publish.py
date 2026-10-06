r"""
Instagram carousel publishing: one item, 2..10 signed slides, one post.

The contract (2026-10-06, migration 036)
-----------------------------------------
A carousel is ONE `content_items` row, kind='image', whose calendar format is
`carousel`. Its selected variant keeps `asset_path` = slide 1 (the cover) and
carries `media_paths` = the ordered slide paths, with media_paths[0] ==
asset_path. Every slide is C2PA-signed. Instagram only.

What this file pins
--------------------
1. End to end through the fake Zernio bridge: three signed slides become ONE
   Instagram post whose `mediaItems` name the three slide objects in order;
   Facebook is refused `format_not_supported` before anything is built for it
   and its adapter is never called; the idempotency key is the unchanged
   (content, channel) key; the operator is shown every slide.
2. REQ-002 before upload: an unsigned slide 2 refuses the post with NO slide
   uploaded -- not even the valid cover.
3. The payload and the upload must name the same objects, in order, or nothing
   is published, and the marker is cleared (no platform call happened).
4. REQ-001: a crash between the platform call and the local record replays to
   exactly one post.
5. Single media is untouched: the approval fingerprint is byte-identical.
6. The contract's refusals, at the database and at `_publishable_variant`.
"""

from __future__ import annotations

import functools
import hashlib
import json
import pathlib

import psycopg
import pytest
from PIL import Image

import ops.submit as submit_module
from connectors.fakes.fake_zernio import FakeZernioPublisher
from connectors.payload_builders import build_instagram_post_info
from connectors.ports import PlatformError
from db.outbox import CrashInjected, pending_intents
from generation import c2pa_embed
from ops.submit import CarouselMediaInvalid, _fingerprint, _publishable_variant, submit_variant
from publish.guard import idempotency_key_for
from publish.orchestrator import KIND, ChannelTarget, publish_item
from publish.upload import slide_key, upload_asset
from tests.test_publish_idempotency import (
    ApprovalNotifier,
    _seed_asset,
    _seed_channel,
    adapter_factory,
    restart,
)
from tests.test_submit_variant import StorageStub, passing_verdicts

CAPTION = "Three rooms of Gin Rummy Super, one swipe each. Made with AI."


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def signing_dir(tmp_path_factory) -> pathlib.Path:
    """A throwaway signer -- never the machine store (`test_c2pa_embed.py`)."""
    return tmp_path_factory.mktemp("c2pa-signer-carousel")


def _signed_slide(work: pathlib.Path, index: int, signing_dir) -> str:
    raw = work / f"raw-{index}.jpg"
    Image.new("RGB", (1080, 1350), (20 + 40 * index, 64, 44)).save(raw, quality=92)
    return str(
        c2pa_embed.embed_manifest(
            raw,
            work / f"slide-{index + 1}.jpg",
            model="grs_drawn_template",
            prompt_digest=c2pa_embed.digest_prompt(f"carousel slide {index + 1}"),
            signing_dir=signing_dir,
        )
    )


@pytest.fixture()
def slides(tmp_path, signing_dir) -> list[str]:
    return [_signed_slide(tmp_path, i, signing_dir) for i in range(3)]


@pytest.fixture()
def storage(monkeypatch) -> StorageStub:
    """
    The Supabase client, and nothing above it. `post_info_for` derives slide
    URLs through `public_url_for` before approval; pointing it at the same stub
    the upload uses is what makes "the payload names what the upload returns"
    a real comparison rather than two fakes agreeing.
    """
    client = StorageStub()
    from publish import upload as upload_module

    monkeypatch.setattr(
        submit_module,
        "public_url_for",
        lambda key: upload_module.public_url_for(key, client=client),
    )
    return client


def _seed_carousel(conn, asset_id, slides, *, fmt="carousel", media_paths="same"):
    item_id, item_uuid = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image', 'generated') RETURNING id, uuid::text",
        (asset_id,),
    ).fetchone()
    conn.execute(
        "INSERT INTO content_attributes (content_item_id, hook_type, format, "
        "topic_cluster, cta_type, length_bucket, time_block) "
        "VALUES (%s, 'question', %s, 'card_strategy', 'comment_prompt', "
        "'short', 'evening')",
        (item_id, fmt),
    )
    paths = slides if media_paths == "same" else media_paths
    variant_id = conn.execute(
        "INSERT INTO content_variants (content_item_id, label, asset_path, "
        "media_paths, caption_text, qa_json, is_selected) "
        "VALUES (%s, 'v1', %s, %s::jsonb, %s, %s, TRUE) RETURNING id",
        (
            item_id,
            slides[0],
            None if paths is None else json.dumps(paths),
            CAPTION,
            json.dumps(passing_verdicts()),
        ),
    ).fetchone()[0]
    job_id = conn.execute(
        "INSERT INTO generation_jobs (variant_id, provider, model, status) "
        "VALUES (%s, 'drawn', 'grs_drawn_template', 'completed') RETURNING id",
        (variant_id,),
    ).fetchone()[0]
    conn.execute(
        "UPDATE content_variants SET generation_job_id = %s WHERE id = %s",
        (job_id, variant_id),
    )
    return item_id, item_uuid, variant_id


@pytest.fixture()
def carousel(clean_b5_tables, clean_capability_probes, slides, storage):
    conn = clean_b5_tables
    asset_id = _seed_asset(conn, slug="carousel-asset")
    channels = {
        "instagram": _seed_channel(
            conn, asset_id, "@car", platform="instagram", account="zernio-ig"
        ),
        "facebook": _seed_channel(
            conn, asset_id, "@car", platform="facebook", account="zernio-fb"
        ),
    }
    item_id, item_uuid, variant_id = _seed_carousel(conn, asset_id, slides)
    return conn, asset_id, channels, item_id, item_uuid, variant_id


def _published_post_info(fake, item_id, channel_id):
    calls = [
        c
        for c in fake.calls
        if c["method"] == "publish"
        and c["content_item_id"] == item_id
        and c["channel_id"] == channel_id
    ]
    return calls


# ---------------------------------------------------------------------------
# 1. End to end
# ---------------------------------------------------------------------------


def test_three_signed_slides_become_one_ordered_instagram_post(carousel, storage, slides):
    conn, _asset_id, channels, item_id, item_uuid, _variant = carousel
    ig, fb = channels["instagram"], channels["facebook"]
    ig_fake = FakeZernioPublisher(platform="instagram")
    fb_fake = FakeZernioPublisher(platform="facebook")
    notifier = ApprovalNotifier()

    result = submit_variant(
        conn,
        content_item_id=item_id,
        channel_handles=["instagram:@car", "facebook:@car"],
        notifier=notifier,
        adapter_for=adapter_factory({ig: ig_fake, fb: fb_fake}),
        upload=functools.partial(upload_asset, client=storage),
    )

    by_channel = {r.channel_id: r for r in result.results}
    assert by_channel[ig].status == "published", by_channel[ig].error
    assert by_channel[fb].status == "refused"
    assert by_channel[fb].reason == "format_not_supported"
    assert fb_fake.calls == [], "Facebook must never be handed a carousel"

    # Every slide uploaded once, under its slide key, carrying its own bytes.
    keys = [slide_key(item_uuid, i) for i in range(3)]
    assert keys == [item_uuid, f"{item_uuid}-2", f"{item_uuid}-3"]
    assert [u[0] for u in storage.uploads] == keys
    assert [u[1] for u in storage.uploads] == [
        pathlib.Path(s).read_bytes() for s in slides
    ]

    # ONE platform post, three ordered mediaItems, cover as asset_path.
    calls = _published_post_info(ig_fake, item_id, ig)
    assert len(calls) == 1
    urls = [storage.get_public_url(k) for k in keys]
    assert [m["url"] for m in calls[0]["post_info"]["mediaItems"]] == urls
    assert {m["type"] for m in calls[0]["post_info"]["mediaItems"]} == {"image"}
    assert calls[0]["asset_path"] == urls[0]
    assert calls[0]["post_info"]["isAiGenerated"] is True
    assert "contentType" not in calls[0]["post_info"], "a carousel is a feed post"

    # REQ-001's key is the unchanged (content, channel) key -- one per post,
    # not one per slide.
    rows = conn.execute(
        "SELECT channel_id, idempotency_key, status FROM publications "
        "WHERE content_item_id = %s",
        (item_id,),
    ).fetchall()
    assert rows == [(ig, idempotency_key_for(item_id, ig), "published")]

    # The operator was shown every slide, not just the cover.
    assert notifier.requests[0]["media_paths"] == slides


def test_the_dashboard_path_refuses_facebook_too(carousel):
    """
    `resolve_pending_approval` builds its handles from EVERY active channel, so
    the format refusal has to live in the shared channel walk, not in the tick.
    """
    conn, _asset_id, channels, item_id, _uuid, _variant = carousel
    item = _publishable_variant(conn, item_id)
    resolved = [
        (channels["instagram"], "instagram", "zernio-ig"),
        (channels["facebook"], "facebook", "zernio-fb"),
    ]
    refusals, _adapters, publishable = submit_module._variant_channel_plan(
        conn,
        content_item_id=item_id,
        item=item,
        resolved=resolved,
        privacy_level="SELF_ONLY",
        adapter_for=lambda target, ref: FakeZernioPublisher(platform=target.platform),
    )
    assert [t.platform for t in publishable] == ["instagram"]
    assert refusals[channels["facebook"]].reason == "format_not_supported"


def test_a_story_video_is_refused_on_facebook_by_the_same_walk():
    """The rule is about the catalogue, not about carousels specifically."""
    assert submit_module._format_unsupported_on("facebook", "story_video")
    assert submit_module._format_unsupported_on("instagram", "story_video") is None
    # Free-text formats no catalogue knows pass, as they did before.
    assert submit_module._format_unsupported_on("facebook", "static_image") is None
    assert submit_module._format_unsupported_on("facebook", None) is None


# ---------------------------------------------------------------------------
# 2. Provenance on EVERY slide, before ANY upload
# ---------------------------------------------------------------------------


def test_an_unsigned_second_slide_uploads_nothing(carousel, storage, slides):
    conn, _asset_id, channels, item_id, _uuid, _variant = carousel
    ig = channels["instagram"]
    Image.new("RGB", (1080, 1350), (200, 10, 10)).save(slides[1], quality=92)
    ig_fake = FakeZernioPublisher(platform="instagram")

    result = submit_variant(
        conn,
        content_item_id=item_id,
        channel_handles=["instagram:@car"],
        notifier=ApprovalNotifier(),
        adapter_for=adapter_factory({ig: ig_fake}),
        upload=functools.partial(upload_asset, client=storage),
    )

    assert [r.status for r in result.results] == ["failed"]
    assert "no readable C2PA manifest" in (result.results[0].error or "")
    assert storage.uploads == [], (
        "not even the valid cover may reach the public bucket when a later "
        "slide fails provenance"
    )
    assert ig_fake.publish_call_count(item_id, ig) == 0
    assert pending_intents(conn, KIND) == [], "upload-side failure clears the marker"


# ---------------------------------------------------------------------------
# 3. Payload and upload name the same objects, in order
# ---------------------------------------------------------------------------


class ReorderingUpload:
    """Returns slide 3's URL for slide 2 and vice versa -- the disagreement."""

    def __init__(self, client):
        self.client = client
        self.calls: list[str] = []

    def __call__(self, key, path):
        self.calls.append(key)
        swapped = {"-2": "-3", "-3": "-2"}
        for suffix, other in swapped.items():
            if key.endswith(suffix):
                key = key[: -len(suffix)] + other
                break
        return self.client.get_public_url(key)


def test_uploaded_urls_out_of_order_publish_nothing(carousel, storage):
    conn, _asset_id, channels, item_id, _uuid, _variant = carousel
    ig = channels["instagram"]
    ig_fake = FakeZernioPublisher(platform="instagram")

    result = submit_variant(
        conn,
        content_item_id=item_id,
        channel_handles=["instagram:@car"],
        notifier=ApprovalNotifier(),
        adapter_for=adapter_factory({ig: ig_fake}),
        upload=ReorderingUpload(storage),
    )

    assert [r.status for r in result.results] == ["failed"]
    assert "do not match" in (result.results[0].error or "")
    assert ig_fake.publish_call_count(item_id, ig) == 0
    assert pending_intents(conn, KIND) == []


def test_a_payload_missing_a_slide_uploads_nothing(carousel, storage):
    """The count is checked before any upload -- it needs no URL to know."""
    conn, _asset_id, channels, item_id, item_uuid, _variant = carousel
    ig = channels["instagram"]
    ig_fake = FakeZernioPublisher(platform="instagram")
    two_only = build_instagram_post_info(
        caption=CAPTION,
        media_items=[
            {"type": "image", "url": storage.get_public_url(slide_key(item_uuid, i))}
            for i in range(2)
        ],
    )
    results = publish_item(
        conn,
        item_id,
        [ChannelTarget(channel_id=ig, platform="instagram", post_info=two_only)],
        {ig: ig_fake},
        functools.partial(upload_asset, client=storage),
    )
    assert [r.status for r in results] == ["failed"]
    assert "3-slide carousel" in (results[0].error or "")
    assert storage.uploads == []
    assert ig_fake.publish_call_count(item_id, ig) == 0


# ---------------------------------------------------------------------------
# 4. REQ-001: crash in the dangerous window replays to exactly one post
# ---------------------------------------------------------------------------


def test_a_crash_after_the_platform_call_replays_to_exactly_one_carousel(
    carousel, storage, slides
):
    conn, _asset_id, channels, item_id, item_uuid, _variant = carousel
    ig = channels["instagram"]
    ig_fake = FakeZernioPublisher(platform="instagram")
    upload = functools.partial(upload_asset, client=storage)

    with pytest.raises(CrashInjected):
        submit_variant(
            conn,
            content_item_id=item_id,
            channel_handles=["instagram:@car"],
            notifier=ApprovalNotifier(),
            adapter_for=adapter_factory({ig: ig_fake}),
            upload=upload,
            crash_at="before_commit",
        )
    assert ig_fake.publish_call_count(item_id, ig) == 1
    assert len(pending_intents(conn, KIND)) == 1

    with restart(conn) as fresh:
        post_info = submit_module.post_info_for(
            fresh,
            platform="instagram",
            caption=CAPTION,
            kind="image",
            content_uuid=item_uuid,
            content_format="carousel",
            media_paths=slides,
        )
        results = publish_item(
            fresh,
            item_id,
            [ChannelTarget(channel_id=ig, platform="instagram", post_info=post_info)],
            {ig: ig_fake},
            upload,
        )
        assert [r.status for r in results] == ["published"]
        assert results[0].recovered is True
        assert ig_fake.publish_call_count(item_id, ig) == 1, "double-posted"
        rows = fresh.execute(
            "SELECT count(*) FROM publications WHERE content_item_id = %s "
            "AND status = 'published'",
            (item_id,),
        ).fetchone()[0]
        assert rows == 1
        assert pending_intents(fresh, KIND) == []


# ---------------------------------------------------------------------------
# 5. Single media is untouched: the fingerprint is byte-identical
# ---------------------------------------------------------------------------


def _state(**extra):
    state = {
        "content_item_id": 7,
        "content_uuid": "00000000-0000-4000-8000-000000000007",
        "kind": "image",
        "variant_id": 70,
        "caption_text": "caption. Made with AI.",
        "asset_path": r"C:\work\final.jpg",
        "channels": [
            {"channel_id": 4, "platform": "instagram", "autonomy_level": "gated"}
        ],
    }
    state.update(extra)
    return state


def test_a_single_media_fingerprint_is_byte_identical_to_before():
    """
    The material as `_fingerprint` built it before migration 036, re-derived
    here by hand: a pending approval rendered yesterday must still match.
    """
    state = _state(media_paths=None)
    material = {
        "content_item_id": state["content_item_id"],
        "content_uuid": state["content_uuid"],
        "kind": state["kind"],
        "variant_id": state["variant_id"],
        "caption": state["caption_text"],
        "asset_path": state["asset_path"],
        "channels": [[4, "instagram", "gated"]],
    }
    legacy = hashlib.sha256(
        json.dumps(material, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
    assert _fingerprint(state) == legacy
    assert _fingerprint(_state()) == legacy, "an absent key reads as single media"


def test_a_carousel_fingerprint_covers_every_slide_and_their_order():
    slides = [r"C:\w\s1.jpg", r"C:\w\s2.jpg", r"C:\w\s3.jpg"]
    base = _fingerprint(_state(media_paths=slides))
    assert base != _fingerprint(_state(media_paths=None))
    assert base != _fingerprint(_state(media_paths=[slides[0], slides[2], slides[1]]))
    assert base == _fingerprint(_state(media_paths=list(slides)))


def test_the_approval_state_reads_media_paths(carousel, slides):
    from ops.submit import _approval_states

    conn, _asset_id, _channels, item_id, _uuid, _variant = carousel
    conn.execute("INSERT INTO approvals (content_item_id) VALUES (%s)", (item_id,))
    (state,) = _approval_states(conn)
    assert state["media_paths"] == slides


# ---------------------------------------------------------------------------
# 6. The contract's refusals
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("count", [1, 11])
def test_the_database_refuses_a_slide_count_outside_2_to_10(clean_b5_tables, count):
    conn = clean_b5_tables
    asset_id = _seed_asset(conn, slug="carousel-check")
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image', 'generated') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    with pytest.raises(psycopg.errors.CheckViolation):
        with conn.transaction():
            conn.execute(
                "INSERT INTO content_variants (content_item_id, label, asset_path, "
                "media_paths) VALUES (%s, 'v1', 'x.jpg', %s::jsonb)",
                (item_id, json.dumps([f"s{i}.jpg" for i in range(count)])),
            )


def test_the_database_refuses_a_non_array(clean_b5_tables):
    conn = clean_b5_tables
    asset_id = _seed_asset(conn, slug="carousel-check-obj")
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image', 'generated') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    with pytest.raises(psycopg.errors.CheckViolation):
        with conn.transaction():
            conn.execute(
                "INSERT INTO content_variants (content_item_id, label, asset_path, "
                "media_paths) VALUES (%s, 'v1', 'x.jpg', %s::jsonb)",
                (item_id, json.dumps({"slides": ["a", "b"]})),
            )


def _refusal(conn, asset_id, slides, **kw):
    item_id, _uuid, _variant = _seed_carousel(conn, asset_id, slides, **kw)
    with pytest.raises(CarouselMediaInvalid) as caught:
        _publishable_variant(conn, item_id)
    return str(caught.value)


def test_a_carousel_with_no_slides_is_refused(carousel, slides):
    conn, asset_id, *_ = carousel
    assert "media_paths is NULL" in _refusal(conn, asset_id, slides, media_paths=None)


def test_slides_on_a_non_carousel_item_are_refused(carousel, slides):
    conn, asset_id, *_ = carousel
    assert "carousel nobody planned" in _refusal(
        conn, asset_id, slides, fmt="single_image"
    )


def test_a_cover_that_is_not_slide_one_is_refused(carousel, slides):
    conn, asset_id, *_ = carousel
    reordered = [slides[1], slides[0], slides[2]]
    assert "must be slide 1" in _refusal(conn, asset_id, slides, media_paths=reordered)


def test_a_missing_slide_file_is_refused_before_the_operator_is_asked(
    carousel, slides, tmp_path
):
    conn, asset_id, *_ = carousel
    gone = str(tmp_path / "never-written.jpg")
    assert "do not exist" in _refusal(
        conn, asset_id, slides, media_paths=[slides[0], gone]
    )


def test_a_carousel_refusal_is_a_variant_refusal():
    """`except VariantNotPublishable` in the tick and dashboard must catch it."""
    from ops.submit import VariantNotPublishable

    assert issubclass(CarouselMediaInvalid, VariantNotPublishable)
    assert CarouselMediaInvalid.reason == "carousel_media_invalid"


def test_a_single_media_item_reads_media_paths_as_none(carousel, slides):
    conn, asset_id, *_ = carousel
    item_id, _uuid, _variant = _seed_carousel(
        conn, asset_id, slides, fmt="single_image", media_paths=None
    )
    assert _publishable_variant(conn, item_id)["media_paths"] is None


# ---------------------------------------------------------------------------
# 7. Payload builder and fake bridge bounds
# ---------------------------------------------------------------------------


def _items(n):
    return [{"type": "image", "url": f"https://x.invalid/{i}"} for i in range(n)]


def test_the_builder_refuses_more_than_ten_items():
    build_instagram_post_info(media_items=_items(10))
    with pytest.raises(PlatformError, match="at most 10"):
        build_instagram_post_info(media_items=_items(11))


def test_the_builder_refuses_a_multi_item_story():
    build_instagram_post_info(content_type="story", media_items=_items(1))
    with pytest.raises(PlatformError, match="Story is one frame"):
        build_instagram_post_info(content_type="story", media_items=_items(2))


def test_post_info_for_refuses_slides_for_facebook(clean_b5_tables, storage):
    with pytest.raises(PlatformError, match="Instagram only"):
        submit_module.post_info_for(
            clean_b5_tables,
            platform="facebook",
            caption=CAPTION,
            kind="image",
            content_uuid="00000000-0000-4000-8000-000000000001",
            media_paths=["a.jpg", "b.jpg"],
        )


@pytest.mark.parametrize("count", [0, 11])
def test_the_fake_bridge_bounds_instagram_media_items(count):
    fake = FakeZernioPublisher(platform="instagram")
    with pytest.raises(PlatformError, match="1 to 10"):
        fake.publish(
            content_item_id=1,
            channel_id=1,
            asset_path="https://x.invalid/0",
            post_info={"isAiGenerated": True, "mediaItems": _items(count)},
        )


def test_the_fake_bridge_refuses_a_cover_that_is_not_slide_one():
    fake = FakeZernioPublisher(platform="instagram")
    with pytest.raises(PlatformError, match="same object"):
        fake.publish(
            content_item_id=1,
            channel_id=1,
            asset_path="https://x.invalid/elsewhere",
            post_info={"isAiGenerated": True, "mediaItems": _items(3)},
        )
    fake.publish(
        content_item_id=1,
        channel_id=1,
        asset_path="https://x.invalid/0",
        post_info={"isAiGenerated": True, "mediaItems": _items(3)},
    )
