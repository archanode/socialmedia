"""
Beat sound effects on UGC videos (operator 2026-10-26; generation/sfx.py).

Holds: the manifest's licence trail, the brand palettes' integrity, the cue
timing rule, determinism, the filter graph's shape, that effects are scoped to
the families the manifest lists, and that the pipeline mixes them AFTER the
soundtrack (a `music_only` soundtrack drops a video's own audio).
"""

from __future__ import annotations

import inspect
import re

import pytest
import yaml

from generation import sfx

CFG = yaml.safe_load(sfx.CONFIG.read_text(encoding="utf-8"))

#: Sounds that would say "gambling" with no word at all.
_CASINO = re.compile(r"casino|slot|coin|payout|jackpot|cash|bling|reward\s+payout", re.I)


def test_every_sound_carries_its_licence_and_source():
    assert CFG["sounds"], "no sounds in the manifest"
    for s in CFG["sounds"]:
        assert s.get("license_url", "").startswith("https://"), s["id"]
        assert s.get("source_url", "").startswith("https://"), s["id"]
        assert s.get("license"), s["id"]
        assert s["cue"] in sfx.CUES, s["id"]


def test_no_casino_coded_sound_is_in_the_library():
    for s in CFG["sounds"]:
        assert not _CASINO.search(s.get("title", "")), s


def test_every_brand_palette_names_sounds_that_exist_for_that_cue():
    known = {(s["cue"], s["id"]) for s in CFG["sounds"]}
    for brand, palette in CFG["brands"].items():
        for cue, ids in palette.items():
            assert cue in sfx.CUES, (brand, cue)
            for i in ids:
                assert (cue, i) in known, (brand, cue, i)


def test_card_game_brands_get_no_transition_effects():
    # Their video playbook: "avoid sound effects on every cut".
    for brand in ("ginrummysuper", "oliver-vip-gin"):
        assert CFG["brands"][brand]["transition"] == []


def test_no_brand_draws_a_win_coded_sound():
    # A sound titled for winning says "win" whatever the caption avoids; GRS's
    # payoff used "Winning chimes" until 2026-10-28.
    titles = {s["id"]: s["title"].lower() for s in CFG["sounds"]}
    for brand, palette in CFG["brands"].items():
        for cue, ids in palette.items():
            for i in ids:
                assert "win" not in titles[i], (brand, cue, i, titles[i])


def test_effects_are_scoped_to_the_listed_families():
    listed = {**CFG, "families": ["ugc"]}
    assert sfx.applies_to("ugc", listed)
    for other in (None, "", "B1:H05", "tpl:cross_promo:x", "mv:3:a"):
        assert not sfx.applies_to(other, listed)


def test_every_video_lane_gets_effects_since_2026_10_28():
    """Operator, after Meta's Reels playbook: effects on every brand's reels."""
    assert CFG["families"] == ["*"]
    for family in ("ugc", None, "", "B1:H05", "mv:3:a"):
        assert sfx.applies_to(family, CFG)
    for brand in ("ginrummysuper", "oliver-vip-gin", "word-match", "blitzmate",
                  "e4-chess-trainer", "clickbid"):
        assert brand in CFG["brands"], brand


def test_each_lane_hands_its_own_segments_to_the_cues():
    from types import SimpleNamespace

    from generation import pipeline

    plan = SimpleNamespace(hook_dur=2.8, body_dur=12.0)
    segs = pipeline._cut_segments({"hook_s": 2.8, "body_s": 12.0, "end_s": 3.0}, plan)
    assert segs == [2.8, 9.0, 3.0, 3.0]
    names = [c for c, _ in sfx.cues(segs, cfg=CFG)]
    assert names == ["hook", "transition", "payoff", "cta"]
    assert pipeline._open_and_close(14.0) == [11.5, 2.5]
    assert pipeline._open_and_close(0) == []


@pytest.mark.parametrize(
    "durations, expected",
    [
        ([5, 5, 5, 5], [("hook", 0.0), ("transition", 4.85), ("payoff", 10.25), ("cta", 15.1)]),
        ([5, 5, 5], [("hook", 0.0), ("payoff", 5.25), ("cta", 10.1)]),
        ([5, 5], [("hook", 0.0), ("cta", 5.1)]),
        ([5], [("hook", 0.0)]),
        ([], []),
    ],
)
def test_cue_timing_follows_the_shots(durations, expected):
    cfg = {"transition_lead_s": 0.15, "payoff_offset_s": 0.25, "cta_offset_s": 0.10}
    assert sfx.cues(durations, cfg=cfg) == expected


def test_six_shots_get_three_transitions_and_times_stay_inside_the_cut():
    got = sfx.cues([5] * 6, total_s=30, cfg={})
    assert [c for c, _ in got].count("transition") == 3
    assert all(0 <= t < 30 for _, t in got)


def test_the_plan_is_deterministic_per_seed():
    # Built on the in-manifest palette; files may be absent in CI, so the
    # palette is constructed from the manifest directly.
    a = [(c.cue, c.sound.id) for c in sfx.plan("blitzmate", "42", [5, 5, 5, 5])]
    b = [(c.cue, c.sound.id) for c in sfx.plan("blitzmate", "42", [5, 5, 5, 5])]
    assert a == b


def test_an_unlisted_brand_gets_nothing():
    assert sfx.plan("no-such-brand", "1", [5, 5, 5, 5]) == []


def test_the_filter_graph_delays_each_effect_and_limits_the_sum():
    snd = sfx.Sound("hook", "x", sfx.REPO / "x.mp3", 1.0)
    planned = [sfx.Cue("hook", 0.0, snd, -4.0), sfx.Cue("cta", 15.1, snd, -6.0)]
    with_audio = sfx.filter_graph(planned, has_audio=True, duration_s=20, base_gain_db=-4)
    assert "[0:a]" in with_audio and "volume=-4.0dB[base]" in with_audio
    assert "adelay=15100|15100" in with_audio and "adelay=0|0" in with_audio
    assert "amix=inputs=3" in with_audio and "normalize=0" in with_audio
    assert "alimiter=limit=0.95" in with_audio
    silent = sfx.filter_graph(planned, has_audio=False, duration_s=20)
    assert "anullsrc" in silent and "[0:a]" not in silent


def test_the_pipeline_mixes_effects_after_the_soundtrack():
    from generation import pipeline

    src = inspect.getsource(pipeline.generate_variant)
    assert src.index("_with_soundtrack(") < src.index("_with_sfx(")
    assert src.index("_with_sfx(") < src.index("qa_gates.run_gates(")


# ---------------------------------------------------------------------------
# Meta Sound Collection tracks: Meta products only (generation/soundtrack.py)
# ---------------------------------------------------------------------------


def test_a_meta_only_track_never_reaches_a_brand_with_a_non_meta_channel(monkeypatch):
    from generation import soundtrack

    meta_only = {"platforms": ["instagram", "facebook"]}
    channels = {
        "meta-brand": frozenset({"instagram", "facebook"}),
        "tiktok-brand": frozenset({"instagram", "facebook", "tiktok"}),
        "unknown": None,
    }
    monkeypatch.setattr(soundtrack, "_asset_platforms", lambda slug: channels.get(slug))
    assert soundtrack.platform_allowed(meta_only, "meta-brand")
    assert not soundtrack.platform_allowed(meta_only, "tiktok-brand")
    assert not soundtrack.platform_allowed(meta_only, "unknown")
    # An unrestricted (Mixkit) track goes everywhere.
    assert soundtrack.platform_allowed({}, "tiktok-brand")
    assert soundtrack.platform_allowed({"platforms": []}, "unknown")


def test_every_restricted_track_in_the_manifest_names_its_licence():
    import yaml as _yaml

    from generation import soundtrack

    music = _yaml.safe_load(soundtrack.CONFIG.read_text(encoding="utf-8"))
    for t in music.get("tracks") or ():
        if t.get("platforms"):
            assert t.get("license") and t.get("license_url"), t.get("id")
