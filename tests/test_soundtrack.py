"""
Operator 2026-10-08: a soundtrack under every video post, every brand.
"""

from __future__ import annotations

import pathlib
import subprocess

import pytest

from generation import soundtrack as S


def test_every_track_records_its_licence_and_every_brand_has_music():
    import yaml

    cfg = yaml.safe_load(S.CONFIG.read_text(encoding="utf-8"))
    for t in cfg["tracks"]:
        assert t["license_url"].startswith("https://") and t["source_url"].startswith("https://"), t
    for brand in ("ginrummysuper", "oliver-vip-gin", "word-match", "clickbid"):
        assert brand in cfg["brands"]


def test_the_pick_is_deterministic_and_stays_inside_the_track():
    if not S.tracks_for("clickbid"):
        pytest.skip("music library not on this machine")
    a = S.pick("clickbid", "item-1", 30.0)
    assert a == S.pick("clickbid", "item-1", 30.0)
    track, start = a
    assert 0 <= start <= track.seconds - 30.0


def test_an_unlisted_brand_gets_no_soundtrack(tmp_path):
    assert S.pick("no-such-brand", "x", 10.0) is None


def test_a_silent_video_gets_music_as_its_audio(tmp_path):
    if not S.tracks_for("clickbid"):
        pytest.skip("music library not on this machine")
    ffmpeg, _ = S._ffmpeg()
    src = tmp_path / "silent.mp4"
    subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=320x568:d=6", "-f", "lavfi",
                    "-i", "anullsrc=r=48000:cl=stereo", "-shortest", "-c:v", "libx264", "-c:a", "aac", str(src)],
                   check=True)
    info = S.add(src, tmp_path / "out.mp4", asset_slug="clickbid", seed="t")
    assert info and info["mode"] == "solo"
    duration, has_audio, mean = S._probe(tmp_path / "out.mp4")
    assert has_audio and mean > -40 and abs(duration - 6) < 0.3
