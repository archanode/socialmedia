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
    """
    post_info = submit.post_info_for(
        _FakeConn(False),
        platform="instagram",
        caption="hi",
        kind="image",
        content_uuid=UUID,
    )
    assert post_info == {"isAiGenerated": True, "caption": "hi"}


def test_facebook_still_refuses_without_a_disclosure_probe(derived_url):
    """
    REQ-002 is NOT what WINDOWS #12 was about, and must survive its fix.

    Making Facebook buildable by making it undisclosed would look exactly like
    success from the CLI, which is why this is asserted rather than assumed.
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


def test_facebook_builds_once_the_probe_exists(derived_url):
    post_info = submit.post_info_for(
        _FakeConn(True),
        platform="facebook",
        caption="Knock at the right moment. Made with AI.",
        kind="image",
        content_uuid=UUID,
    )
    assert post_info["mediaItems"] == [{"type": "photo", "url": derived_url}]
    # REQ-002: both sub-fields, per WR-01 -- a half-object passes every check we
    # own and still reaches Meta undisclosed.
    assert post_info["provenance_info"]["is_gen_ai"] is True
    assert post_info["provenance_info"]["provenance_type"]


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
