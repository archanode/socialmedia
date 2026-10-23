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


def test_a_music_only_brand_drops_the_videos_own_audio(tmp_path):
    """Operator 2026-10-23: GRS keeps none of the recording's own music."""
    if not S.tracks_for("ginrummysuper"):
        pytest.skip("music library not on this machine")
    import yaml

    assert "ginrummysuper" in yaml.safe_load(S.CONFIG.read_text(encoding="utf-8"))["music_only"]
    ffmpeg, _ = S._ffmpeg()
    src = tmp_path / "loud.mp4"
    # A loud 1 kHz tone stands in for the game's music.
    subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=320x568:d=6", "-f", "lavfi",
                    "-i", "sine=frequency=1000:sample_rate=48000:duration=6", "-shortest", "-c:v", "libx264",
                    "-c:a", "aac", str(src)], check=True)
    out = tmp_path / "out.mp4"
    info = S.add(src, out, asset_slug="ginrummysuper", seed="t")
    assert info and info["mode"] == "solo" and info["source_audio"] == "dropped"
    # The tone is gone: a narrow band-pass at 1 kHz finds only the music's share.
    err = subprocess.run([ffmpeg, "-hide_banner", "-i", str(out), "-vn", "-af",
                          "bandpass=f=1000:width_type=h:w=20,volumedetect", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    band = float(err.split("mean_volume:")[1].split("dB")[0])
    src_err = subprocess.run([ffmpeg, "-hide_banner", "-i", str(src), "-vn", "-af",
                              "bandpass=f=1000:width_type=h:w=20,volumedetect", "-f", "null", "-"],
                             capture_output=True, text=True).stderr
    src_band = float(src_err.split("mean_volume:")[1].split("dB")[0])
    assert band < src_band - 15, (band, src_band)


def test_a_bed_brand_still_keeps_its_videos_own_audio(tmp_path):
    if not S.tracks_for("clickbid"):
        pytest.skip("music library not on this machine")
    ffmpeg, _ = S._ffmpeg()
    src = tmp_path / "loud.mp4"
    subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=320x568:d=6", "-f", "lavfi",
                    "-i", "sine=frequency=1000:sample_rate=48000:duration=6", "-shortest", "-c:v", "libx264",
                    "-c:a", "aac", str(src)], check=True)
    info = S.add(src, tmp_path / "out.mp4", asset_slug="clickbid", seed="t")
    assert info and info["mode"] == "bed" and info["source_audio"] == "kept"
