"""
Operator 2026-10-08: trending Instagram audio on Reels, through Zernio's
catalogue. Fail-soft everywhere: a track never costs a post.
"""

from __future__ import annotations

import pytest

from connectors.payload_builders import with_instagram_audio
from connectors.ports import PlatformError


class _Adapter:
    account_id = "acct-1"

    def __init__(self, tracks):
        self.tracks = tracks
        self.calls = 0

    def instagram_audio(self):
        self.calls += 1
        return self.tracks


class _Conn:
    def execute(self, *a, **k):
        class R:
            def fetchone(self):
                return None
        return R()


def test_a_reel_payload_gets_the_track_and_keeps_the_disclosure():
    out = with_instagram_audio({"isAiGenerated": True}, {"audioId": "48", "audioVolume": 100, "videoVolume": 0})
    assert out["audioConfiguration"] == {"audioId": "48", "audioVolume": 100, "videoVolume": 0}
    assert out["isAiGenerated"] is True


def test_a_story_never_gets_catalogue_audio():
    with pytest.raises(PlatformError):
        with_instagram_audio({"isAiGenerated": True, "contentType": "story"}, {"audioId": "48"})


def test_the_lookup_is_reels_only_deterministic_and_soft(monkeypatch):
    from ops import submit

    monkeypatch.setattr(submit, "log_event", lambda *a, **k: None)
    submit._AUDIO_CACHE.clear()
    tracks = [{"audioId": str(i), "audioType": "music", "title": f"t{i}"} for i in range(10)]
    a = _Adapter(tracks)
    first = submit._trending_audio_for(_Conn(), adapter=a, platform="instagram", content_format="reel", seed="u-1")
    again = submit._trending_audio_for(_Conn(), adapter=a, platform="instagram", content_format="reel", seed="u-1")
    assert first == again and first["videoVolume"] == 0 and a.calls == 1          # cached
    assert submit._trending_audio_for(_Conn(), adapter=a, platform="instagram", content_format="story_video", seed="u") is None
    assert submit._trending_audio_for(_Conn(), adapter=a, platform="facebook", content_format="reel", seed="u") is None
    assert submit._trending_audio_for(_Conn(), adapter=object(), platform="instagram", content_format="reel", seed="u") is None

    class Broken(_Adapter):
        account_id = "acct-2"

        def instagram_audio(self):
            raise RuntimeError("400 needs Facebook Login")

    assert submit._trending_audio_for(_Conn(), adapter=Broken([]), platform="instagram", content_format="reel", seed="u") is None


def test_a_refused_track_is_stripped_on_the_retry():
    from publish.orchestrator import _OPTIONAL_FIELDS, _first_comment_retryable

    class E(Exception):
        status = 400

    assert "audioConfiguration" in _OPTIONAL_FIELDS
    assert _first_comment_retryable(E(), {"audioConfiguration": {"audioId": "1"}})
    assert not _first_comment_retryable(E(), {"isAiGenerated": True})


def test_an_instagram_login_reel_gets_a_named_sound_instead():
    """2026-10-13: Blitzmate and ClickBid cannot use the catalogue; their Reels name their own sound."""
    from connectors.payload_builders import with_instagram_audio_name
    from generation.soundtrack import instagram_audio_name
    from publish.orchestrator import _OPTIONAL_FIELDS

    assert instagram_audio_name("blitzmate") == "Blitzmate · Think fast. Mate faster."
    assert instagram_audio_name("ginrummysuper") is None        # it gets catalogue audio
    out = with_instagram_audio_name({"isAiGenerated": True}, "Blitzmate · Think fast. Mate faster.")
    assert out["audioName"].startswith("Blitzmate") and out["isAiGenerated"] is True
    with pytest.raises(PlatformError):
        with_instagram_audio_name({"contentType": "story"}, "x")
    assert "audioName" in _OPTIONAL_FIELDS
