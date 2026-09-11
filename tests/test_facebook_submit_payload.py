"""
WINDOWS #12: Facebook is publishable through `ops/submit.py`, without loosening anything.

The gap
-------
`build_facebook_post_info` requires `mediaItems` as `{type, url}` at BUILD time --
that is how REQ-029 is enforced, by knowing there is real media and what kind --
but the upload runs INSIDE the publish path, deliberately after the guard, so no
URL exists when the payload is built. Those two facts contradicted each other and
Facebook was unpublishable through the CLI entirely, for a reason unrelated to
its disclosure gate. Recorded as WINDOWS #12; closed here.

The fix, and why it needs no reordering
----------------------------------------
The object key IS the content UUID (D-35), the UUID exists the moment the
`content_items` row does -- before any payload is built -- and `get_public_url`
is a local string construction, not a network call. So `publish.upload
.public_url_for` derives the URL the later upload will return, without uploading.
Nothing moves: a refused channel still reaches storage never, and the operator is
still asked only about posts that can actually happen.

What these tests are really guarding
-------------------------------------
Two non-regressions matter more than the feature:

1. **Facebook's disclosure gate is untouched.** The fix removes a STRUCTURAL
   blocker; REQ-002's gate is not structural and must still refuse. A fix that
   made Facebook publishable by making it undisclosed would be the exact thing
   CLAUDE.md forbids, and it would look like success.

2. **Instagram's payload is byte-identical.** `build_instagram_post_info`
   appends `mediaItems` whenever it is given any, and Instagram's payload is
   currently built without them. Deriving media items in `run_submit` rather
   than inside the Facebook branch would have silently changed what goes on the
   wire for the one channel about to make a real post.
"""

from __future__ import annotations

import pytest

import ops.submit as submit
import publish.upload as upload
from connectors.ports import PlatformError

UUID = "feb792f4-a6ab-4678-afc4-4044cca0652e"
BASE = "https://proj.supabase.co/storage/v1/object/public/content-assets/"


class _FakeConn:
    """`capability_probe_passed` reads one row; answer it per scenario."""

    def __init__(self, probe_present: bool):
        self.probe_present = probe_present

    def execute(self, *_a, **_k):
        present = self.probe_present

        class _Result:
            def fetchone(self):
                return (1,) if present else None

            def fetchall(self):
                return [(1,)] if present else []

        return _Result()


class _FakeStorage:
    def get_public_url(self, key):
        return BASE + key

    def upload(self, **_kwargs):
        return None


class _FakeClient:
    storage = type("_S", (), {"from_": staticmethod(lambda _b: _FakeStorage())})()


@pytest.fixture()
def derived_url(monkeypatch):
    """Pin the derived URL so the payload assertions are exact, not shape-only."""
    monkeypatch.setattr(submit, "public_url_for", lambda _uuid: BASE + UUID)
    return BASE + UUID


def test_instagram_payload_is_unchanged_by_the_facebook_fix(derived_url):
    """
    The load-bearing non-regression. Instagram must not gain `mediaItems`.

    If this fails, the media-item derivation leaked out of the Facebook branch
    and Instagram's live payload changed -- on the one channel that is about to
    make a real post.

    `mediaType` joined the dict on 2026-09-11 and is NOT a violation of that
    rule: `zernio_client._publish_body` POPS it before anything reaches the
    wire, and for an image it resolves to the same `type: "image"` the
    single-asset fallback always sent -- asserted wire-level by
    `test_an_instagram_image_still_goes_on_the_wire_as_image` below. What it
    fixes is the VIDEO half, where the hardcoded fallback cost a reel.
    """
    post_info = submit.post_info_for(
        _FakeConn(False),
        platform="instagram",
        caption="hi",
        kind="image",
        content_uuid=UUID,
    )
    assert post_info == {"isAiGenerated": True, "caption": "hi", "mediaType": "photo"}


def test_an_instagram_video_reaches_the_wire_as_video(derived_url):
    """
    THE REEL BUG, wire-level. Commit 900cace taught `_publish_body` to read
    `mediaType` off `post_info`; nothing ever put it there, so every approved
    Instagram video was validated by the bridge as an IMAGE and refused with
    "unrecognized file format" -- after the operator's yes. The kind must
    travel from `content_items.kind` all the way onto `mediaItems[0].type`.
    """
    from connectors.zernio_client import _publish_body

    post_info = submit.post_info_for(
        _FakeConn(False),
        platform="instagram",
        caption="a reel. Made with AI.",
        kind="video",
        content_uuid=UUID,
    )
    body = _publish_body(
        account_id="acct-1",
        platform="instagram",
        asset_path=derived_url,
        post_info=post_info,
    )
    assert body["mediaItems"] == [{"type": "video", "url": derived_url}]
    # And the popped key must not leak into platform data as an invented field.
    assert "mediaType" not in body["platforms"][0].get("platformSpecificData", {})


def test_an_instagram_image_still_goes_on_the_wire_as_image(derived_url):
    """The non-regression half: an image payload is byte-identical on the wire."""
    from connectors.zernio_client import _publish_body

    post_info = submit.post_info_for(
        _FakeConn(False),
        platform="instagram",
        caption="hi",
        kind="image",
        content_uuid=UUID,
    )
    body = _publish_body(
        account_id="acct-1",
        platform="instagram",
        asset_path=derived_url,
        post_info=post_info,
    )
    assert body["mediaItems"] == [{"type": "image", "url": derived_url}]


def test_facebook_refuses_an_undisclosed_caption(derived_url):
    """
    REQ-002 is NOT what WINDOWS #12 was about, and must survive its fix.

    Renamed from `..._without_a_disclosure_probe`, because the old name was a
    lie after D-49 and the lie is why the bug below survived. It passed a
    caption of "hi" AND an absent probe row and asserted a refusal, so it could
    not tell which of the two did the refusing -- and the answer had changed.
    """
    with pytest.raises(PlatformError) as excinfo:
        submit.post_info_for(
            _FakeConn(False),
            platform="facebook",
            caption="hi",
            kind="image",
            content_uuid=UUID,
        )
    assert "REQ-002" in str(excinfo.value)


def test_facebook_builds_with_a_disclosed_caption_and_NO_probe_row(derived_url):
    """
    The regression this file was missing, and it cost the largest channel.

    `publish/guard.py` has `test_facebook_no_longer_needs_a_probe_row`, written
    so nobody "restores" the probe gate they remember. Nobody wrote the twin for
    the PAYLOAD CONSTRUCTION SITE, and that is precisely where the pre-D-49 half
    survived: `ops.submit._facebook_disclosure_confirmed` went on reading
    `capability_probes` for `provenance_info` pass-through -- a mechanism D-49
    resolved NEGATIVE, so no probe could ever legitimately exist. Every Facebook
    publish was therefore refused before approval, and it read as a correct
    fail-closed default rather than as the bug it was. D-49's own summary is
    "Facebook publishes again... this unblocked the LARGEST channel: 35K
    followers against Instagram's 1,885."

    `_FakeConn(False)` is the whole point: NO probe row of any kind, and the
    payload must still build.
    """
    post_info = submit.post_info_for(
        _FakeConn(False),
        platform="facebook",
        caption="Knock at the right moment. Made with AI.",
        kind="image",
        content_uuid=UUID,
    )
    assert post_info["mediaItems"] == [{"type": "photo", "url": derived_url}]
    # REQ-002: both sub-fields, per WR-01 -- a half-object passes every check we
    # own and still reaches Meta undisclosed. Still sent because Meta documents
    # it [V]; it is simply not what discloses on our path.
    assert post_info["provenance_info"]["is_gen_ai"] is True
    assert post_info["provenance_info"]["provenance_type"]


def test_a_probe_row_does_not_rescue_an_undisclosed_facebook_caption(derived_url):
    """
    The other direction, and the one that would be dangerous to get wrong.

    If the probe were still consulted anywhere, a recorded row could make an
    undisclosed caption build -- publishing undisclosed AI content to a 35K
    page while every check reported green. The caption is the only thing that
    decides, so a probe row must change nothing at all.
    """
    with pytest.raises(PlatformError) as excinfo:
        submit.post_info_for(
            _FakeConn(True),
            platform="facebook",
            caption="no disclosure anywhere in this one",
            kind="image",
            content_uuid=UUID,
        )
    assert "REQ-002" in str(excinfo.value)


def test_video_kind_derives_the_video_media_type(derived_url):
    """
    A video post must ask for the VIDEO probe, not the photo one.

    Meta documents `provenance_info` on the Page `/photos` edge and nowhere in
    `/videos` or Reels, so the two are genuinely different claims. A derivation
    that hardcoded "photo" would let a photo observation authorise a video post.
    """
    post_info = submit.post_info_for(
        _FakeConn(True),
        platform="facebook",
        caption="Knock at the right moment. Made with AI.",
        kind="video",
        content_uuid=UUID,
    )
    assert post_info["mediaItems"] == [{"type": "video", "url": derived_url}]


def test_an_explicit_media_items_list_is_not_overridden(derived_url):
    """
    A caller who supplies media items keeps them -- Phase 3's generator will.

    The derivation is a fallback for the CLI, which has no way to express a
    carousel; it must not quietly replace a real list with a single-item one.
    """
    supplied = [
        {"type": "photo", "url": BASE + "a"},
        {"type": "photo", "url": BASE + "b"},
    ]
    post_info = submit.post_info_for(
        _FakeConn(True),
        platform="facebook",
        caption="Knock at the right moment. Made with AI.",
        kind="image",
        media_items=supplied,
        content_uuid=UUID,
    )
    assert post_info["mediaItems"] == supplied


def test_the_derived_url_equals_what_the_upload_returns():
    """
    The whole fix rests on these two agreeing. If they ever diverge, a Facebook
    payload names an object the upload never creates, and the post references a
    404 on the far side of an approval -- so this is asserted against both real
    functions rather than trusted to a shared comment.
    """
    derived = upload.public_url_for(UUID, client=_FakeClient())
    uploaded = upload.upload_asset(UUID, __file__, client=_FakeClient())
    assert derived == uploaded == BASE + UUID


def test_public_url_for_refuses_an_empty_uuid():
    """Same refusal as `upload_asset`, because it is the same `_object_key`."""
    with pytest.raises(upload.UploadRefused):
        upload.public_url_for("   ", client=_FakeClient())


def test_public_url_for_uploads_nothing():
    """
    Deriving a URL must create no object. A refused channel leaves no artifact
    behind, which is what makes D-35's permanent public URLs an acceptable risk.
    """
    calls = []

    class _RecordingStorage(_FakeStorage):
        def upload(self, **kwargs):
            calls.append(kwargs)

    class _RecordingClient:
        storage = type(
            "_S", (), {"from_": staticmethod(lambda _b: _RecordingStorage())}
        )()

    upload.public_url_for(UUID, client=_RecordingClient())
    assert calls == [], "public_url_for uploaded something"
