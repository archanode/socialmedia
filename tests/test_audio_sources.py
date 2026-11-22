"""
Soundza + Openverse as library sources (2026-11-21).

What must hold: only admissible licences enter, casino-coded / vocal / wrong-length
sounds are refused before download, the overlay a tool writes is what the
renderers play for a listed brand, and a brand whose overlay resolves to nothing
on disk keeps its curated sounds (never silence).
"""

from __future__ import annotations

import json

import httpx
import pytest

from connectors import audio_sources
from connectors.audio_sources import Candidate, Openverse, Soundza
from generation import sfx, soundtrack
from ops import audio_library


def _c(title="Soft Pop", seconds=1.0, tags=(), description="", source="openverse"):
    return Candidate(source=source, source_id="abc123", title=title, seconds=seconds,
                     download_url="https://x/y.mp3", page_url="https://p", license="CC CC0",
                     license_url="https://creativecommons.org/publicdomain/zero/1.0/",
                     tags=tuple(tags), description=description)


# -- gates ----------------------------------------------------------------------

@pytest.mark.parametrize("title,tags", [
    ("Slot machine spin", ()), ("Coin pickup", ()), ("Bright chime", ("jackpot",)),
    ("Victory", ("win",)), ("Cash register", ()),
])
def test_casino_coded_sounds_are_refused(title, tags):
    assert "casino-coded" in audio_library.blocked_reason(_c(title, tags=tags), "sfx")


def test_innocent_words_containing_a_blocked_word_pass():
    # whole-word match: "wind" is not "win", "window" is not "win"
    assert audio_library.blocked_reason(_c("Wind through a window"), "sfx") is None


def test_music_beds_must_be_instrumental_and_long_enough():
    assert "instrumental" in audio_library.blocked_reason(_c("Pop song", 120, tags=("vocals",)), "music")
    assert "too short" in audio_library.blocked_reason(_c("Loop", 20), "music")
    assert audio_library.blocked_reason(_c("Acoustic bed", 120), "music") is None


def test_each_cue_has_a_length_ceiling():
    assert audio_library.cue_too_long(_c(seconds=2.0), "transition")
    assert not audio_library.cue_too_long(_c(seconds=0.5), "transition")


# -- Openverse ------------------------------------------------------------------

def _ov_transport(results, seen):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"results": results})
    return httpx.MockTransport(handler)


def test_openverse_asks_only_for_public_domain_and_drops_anything_else():
    seen: list[httpx.Request] = []
    results = [
        {"id": "a", "title": "ok", "duration": 500, "url": "https://f/a.mp3", "license": "cc0",
         "license_url": "https://creativecommons.org/publicdomain/zero/1.0/", "foreign_landing_url": "https://l/a"},
        {"id": "b", "title": "needs credit", "duration": 500, "url": "https://f/b.mp3", "license": "by"},
        {"id": "c", "title": "mature", "duration": 500, "url": "https://f/c.mp3", "license": "cc0", "mature": True},
    ]
    got = Openverse(transport=_ov_transport(results, seen)).search("pop", length="shortest")
    assert [c.source_id for c in got] == ["a"]
    assert got[0].seconds == 0.5
    q = seen[0].url.params
    assert q["license"] == "cc0,pdm" and q["mature"] == "false" and "category" not in q


# -- Soundza --------------------------------------------------------------------

def test_soundza_search_parses_licence_and_ai_flag(monkeypatch):
    monkeypatch.setattr(audio_sources, "get_secret", lambda name: None)
    body = {"sounds": [{"id": "s1", "url": "https://soundza.com/sound/x", "title": "Bed", "duration": 90.5,
                        "tags": ["upbeat"], "ai_content": "ai",
                        "license": {"name": "Soundza Standard License", "url": "https://soundza.com/license"}}]}
    t = httpx.MockTransport(lambda r: httpx.Response(200, json=body))
    (c,) = Soundza(transport=t).search("upbeat", kind="music")
    assert (c.source_id, c.seconds, c.generated, c.license_url) == ("s1", 90.5, True, "https://soundza.com/license")


def test_soundza_download_without_a_key_names_the_fix(monkeypatch):
    monkeypatch.setattr(audio_sources, "get_secret", lambda name: None)
    with pytest.raises(audio_sources.SoundzaNotConfigured, match="soundza.com/developers/keys"):
        Soundza().download("s1")


def test_a_generation_response_without_a_file_fails_loudly():
    with pytest.raises(audio_sources.AudioSourceError):
        audio_sources._urls_in({"id": "g1", "status": "done"})
    assert audio_sources._urls_in({"takes": [{"id": "t1", "download_url": "https://cdn/x.wav"}]}) == [
        ("t1", "https://cdn/x.wav")]


# -- overlays reach the renderers -------------------------------------------------

@pytest.fixture()
def fake_repo(tmp_path, monkeypatch):
    (tmp_path / "creatives" / "music" / "sz-calm").mkdir(parents=True)
    (tmp_path / "creatives" / "music" / "uplifting").mkdir(parents=True)
    (tmp_path / "creatives" / "sfx" / "hook").mkdir(parents=True)
    for f in ("creatives/music/sz-calm/sz-1.mp3", "creatives/music/uplifting/mk-1.mp3",
              "creatives/sfx/hook/ov-1.mp3", "creatives/sfx/hook/mk-h.mp3"):
        (tmp_path / f).write_bytes(b"x")
    monkeypatch.setattr(soundtrack, "REPO", tmp_path)
    monkeypatch.setattr(sfx, "REPO", tmp_path)
    monkeypatch.setattr(soundtrack, "_config", lambda: {
        "music_dir": "creatives/music", "brands": {"b": ["uplifting"]},
        "tracks": [{"id": "mk-1", "file": "uplifting/mk-1.mp3", "mood": "uplifting", "seconds": 100,
                    "license_url": "u"}]})
    monkeypatch.setattr(soundtrack, "platform_allowed", lambda t, a: True)
    return tmp_path


def _music_overlay(monkeypatch, brands, file="sz-calm/sz-1.mp3"):
    monkeypatch.setattr(soundtrack, "_overlay", lambda: {
        "brands": brands,
        "tracks": [{"id": "sz-1", "file": file, "mood": "sz-calm", "seconds": 90, "license_url": "u"}]})


def test_a_brand_listed_in_the_music_overlay_plays_the_new_tracks(fake_repo, monkeypatch):
    _music_overlay(monkeypatch, {"b": ["sz-calm"]})
    assert [t.id for t in soundtrack.tracks_for("b")] == ["sz-1"]


def test_an_overlay_with_nothing_on_disk_keeps_the_curated_music(fake_repo, monkeypatch):
    _music_overlay(monkeypatch, {"b": ["sz-calm"]}, file="sz-calm/missing.mp3")
    assert [t.id for t in soundtrack.tracks_for("b")] == ["mk-1"]


def test_an_unlisted_brand_is_untouched_by_the_music_overlay(fake_repo, monkeypatch):
    _music_overlay(monkeypatch, {"other": ["sz-calm"]})
    assert [t.id for t in soundtrack.tracks_for("b")] == ["mk-1"]


def test_sfx_overlay_replaces_per_cue_and_falls_back_per_cue(fake_repo):
    cfg = {
        "sfx_dir": "creatives/sfx",
        "brands": {"b": {"hook": ["mk-h"], "cta": []}},
        "sounds": [{"cue": "hook", "id": "mk-h", "file": "hook/mk-h.mp3", "license_url": "u"}],
        "_sourced": {
            "brands": {"b": {"hook": ["ov-1"], "cta": ["ov-missing"]}},
            "sounds": [{"cue": "hook", "id": "ov-1", "file": "hook/ov-1.mp3", "license_url": "u"},
                       {"cue": "cta", "id": "ov-missing", "file": "cta/none.mp3", "license_url": "u"}],
        },
    }
    p = sfx.palette("b", cfg)
    assert [s.id for s in p["hook"]] == ["ov-1"]
    assert p["cta"] == []


def test_record_is_idempotent_and_assigns_brands(tmp_path, monkeypatch):
    monkeypatch.setattr(audio_library, "SFX_OVERLAY", tmp_path / "sfx_sourced.yaml")
    row = {"id": "ov-1", "file": "hook/ov-1.mp3", "cue": "hook", "license_url": "u"}
    audio_library.record("sfx", row, ["b"])
    audio_library.record("sfx", row, ["b", "c"])
    import yaml

    data = yaml.safe_load((tmp_path / "sfx_sourced.yaml").read_text(encoding="utf-8"))
    assert len(data["sounds"]) == 1
    assert data["brands"] == {"b": {"hook": ["ov-1"]}, "c": {"hook": ["ov-1"]}}


def test_one_sound_can_serve_two_cues(tmp_path, monkeypatch):
    monkeypatch.setattr(audio_library, "SFX_OVERLAY", tmp_path / "sfx_sourced.yaml")
    audio_library.record("sfx", {"id": "sz-1", "file": "cta/sz-1.mp3", "cue": "cta", "license_url": "u"}, ["b"])
    audio_library.record("sfx", {"id": "sz-1", "file": "hook/sz-1.mp3", "cue": "hook", "license_url": "u"}, ["b"])
    import yaml

    data = yaml.safe_load((tmp_path / "sfx_sourced.yaml").read_text(encoding="utf-8"))
    assert sorted(r["cue"] for r in data["sounds"]) == ["cta", "hook"]


def test_a_music_job_response_yields_the_full_file_not_the_preview():
    data = {"id": "j1", "status": "succeeded",
            "track": {"url": "https://soundza.com/g/abc", "preview_url": "https://soundza.com/g/abc?format=mp3"}}
    assert audio_sources._urls_in(data) == [("j1", "https://soundza.com/g/abc")]
