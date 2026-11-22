"""
Blitzmate and E4 Chess Trainer join the cut lane (operator, 2026-10-24): the
Gin Rummy Super cut -- licensed hook, real gameplay made vertical, QR end card,
our music only -- read from each record's `video_cut` block.

Both brands' captures are PORTRAIT, so each body names the source rows the
band shows (`crop`). For Blitzmate that crop is the review: the App Store
previews carry a "POT 1000" header above the board and stake captions below
it, and neither may reach the screen.
"""

from __future__ import annotations

import importlib.util
import pathlib
import re
import subprocess

import pytest

from generation import grs_cut

SLUGS = ("blitzmate", "e4-chess-trainer")


def _cfg(slug: str) -> dict:
    return grs_cut._config(slug)


def _builder():
    spec = importlib.util.spec_from_file_location(
        "grs_video_builder", grs_cut.REPO / "grs_video_builder.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _hooks(slug: str):
    try:
        hooks = grs_cut.ready_hooks(slug)
    except grs_cut.CutUnavailable:
        hooks = []
    if not hooks:
        pytest.skip(f"no {slug} hook library on this machine")
    return hooks


@pytest.mark.parametrize("slug", SLUGS)
def test_video_is_built_by_the_cut_lane_and_mixed_with_images(slug):
    import yaml

    assert grs_cut.cuts(slug, "video")
    record = yaml.safe_load((grs_cut.REPO / f"config/assets/{slug}.yaml").read_text(encoding="utf-8"))
    assert record["lane_mix"]["video"] > 0 and record["lane_mix"]["image"] > 0


@pytest.mark.parametrize("slug", SLUGS)
def test_every_window_is_inside_the_review_and_every_body_is_cropped(slug):
    cfg = _cfg(slug)
    for body_id, body in cfg["bodies"].items():
        assert body.get("crop") or cfg.get("crop"), body_id
        for window in (body, body["story"]):
            start = float(window["start"])
            grs_cut._require_reviewed(slug, body["file"], start, start + float(window["dur"]))


def test_the_blitzmate_crop_keeps_the_pot_header_and_captions_off_screen():
    """Header rows end ~200 and the captions start ~1780 in the 886x1920 capture."""
    y, h = _cfg("blitzmate")["crop"]
    assert y >= 210 and y + h <= 1700


def test_the_e4_crop_drops_the_status_bar():
    for body in _cfg("e4-chess-trainer")["bodies"].values():
        assert body["crop"][0] >= 50, body


@pytest.mark.parametrize("slug", SLUGS)
def test_cut_lengths_fit_the_guide(slug):
    for body_id, body in _cfg(slug)["bodies"].items():
        assert 8.0 <= float(body["dur"]) <= 15.0, body_id
        for hook in (1.5, grs_cut.STORY_HOOK_MAX_S):
            total = hook + float(body["story"]["dur"]) + 3.0 - 0.62
            assert 9.0 <= total <= 12.0, (body_id, total)


@pytest.mark.parametrize("slug", SLUGS)
def test_beats_fit_their_window_and_never_flash_the_headline(slug):
    for body_id, body in _cfg(slug)["bodies"].items():
        for window in (body, body["story"]):
            beats = sorted(window.get("beats") or [], key=lambda b: b["t"])
            for beat in beats:
                assert 0 <= beat["t"] and beat["t"] + beat["d"] <= float(window["dur"]) + 1e-6
                # Longer than this wraps to a second line over the board.
                assert len(beat["text"]) <= 14, beat
            for a, b in zip(beats, beats[1:]):
                gap = b["t"] - (a["t"] + a["d"])
                assert gap < 1e-6 or gap >= 1.0, (body_id, a, b)


@pytest.mark.parametrize("slug", SLUGS)
def test_every_hook_on_every_body_plans_and_makes_an_acceptable_brief(slug):
    from generation import compliance
    from generation.copy import refuse_blocked_brief

    rules = compliance.load_compliance_rules(slug)
    cfg = _cfg(slug)
    refuse_blocked_brief(str(cfg["copy_rules"]), rules)
    for hook in _hooks(slug):
        assert hook.path.is_file()
        assert not re.search(r"\b(tag|comment|vote|share|follow)\b", hook.text, re.I)
        for body_id, body in cfg["bodies"].items():
            for fmt in ("reel", "story_video"):
                for index in range(len(body["headlines"])):
                    plan = grs_cut.plan_for(0, slug, fmt, f"{body_id}:{hook.hook_id}:{index}")
                    assert plan.crop is not None
                    assert "Gin Rummy" not in plan.describe()
                    refuse_blocked_brief(plan.describe(), rules)


def test_blitzmate_on_screen_text_refuses_wagering_words():
    with pytest.raises(grs_cut.CutUnavailable):
        grs_cut._require_clean_on_screen("blitzmate", ["Winner takes the pot"])


def test_the_presets_fit_wide_logos_and_e4_never_says_download():
    builder = _builder()
    for name in ("blitzmate", "e4"):
        assert builder.BRANDS[name]["logo_lockup"]
    builder.apply_brand("e4")
    assert "download" not in builder.END_SCAN.lower()
    builder.apply_brand("grs")
    assert builder.END_SCAN == "Scan to download" and not builder.LOGO_LOCKUP


def test_the_job_carries_the_body_crop_and_zoom(monkeypatch):
    class Fake:
        jobs: list = []

        def build(self, job, defaults):
            self.jobs.append(dict(job))
            return {"seconds": 14.0, "hook_s": 2.0, "body_s": 9.0}

    fake = Fake()
    monkeypatch.setattr(grs_cut, "_builder", lambda s: fake)
    monkeypatch.setattr(grs_cut, "verify_qr", lambda *a, **k: None)
    hook = _hooks("e4-chess-trainer")[0]
    plan = grs_cut.plan_for(0, "e4-chess-trainer", "reel", f"B1:{hook.hook_id}:0")
    grs_cut.render(plan, asset_slug="e4-chess-trainer", link="https://x.test/l",
                   out=pathlib.Path("o.mp4"))
    job = fake.jobs[0]
    body = _cfg("e4-chess-trainer")["bodies"]["B1"]
    assert job["crop"] == body["crop"] and job["zoom"] == body["zoom"]
    assert job["brand"] == "e4" and job["end_bio"] == "Link in bio"


def test_a_portrait_band_fits_between_the_headline_and_the_qr(tmp_path):
    """A tall crop is scaled down whole and centred, never squashed or overlapped."""
    from ops.install_ffmpeg import FFMPEG, FFPROBE

    builder = _builder()
    builder.FFMPEG_BIN, builder.FFPROBE_BIN = str(FFMPEG), str(FFPROBE)
    builder.apply_brand("blitzmate")
    src = tmp_path / "portrait.mp4"
    # Grey footage with a green line down each side edge: in the output the
    # sharp band shows them at its own edges; the blurred fill smears them out.
    subprocess.run([str(FFMPEG), "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=886x1920:d=2",
                    "-vf", "drawbox=x=0:y=0:w=8:h=ih:color=lime:t=fill,"
                           "drawbox=x=878:y=0:w=8:h=ih:color=lime:t=fill",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src)], check=True)
    font = builder.find_font(None)
    out, dur = builder.seg_body(str(tmp_path), str(src), 0, 1.5, 1.0, [], "", "", font,
                                0.5, 0.9, crop=(220, 1190))
    frame = tmp_path / "f.png"
    subprocess.run([str(FFMPEG), "-v", "error", "-ss", "0.5", "-i", out, "-frames:v", "1", str(frame)],
                   check=True)
    from PIL import Image

    img = Image.open(frame).convert("RGB")
    assert img.size == (1080, 1920)
    def green(p):
        return p[1] > 180 and p[0] < 120 and p[2] < 120

    edges = [x for x in range(40, 1040) if green(img.getpixel((x, 900)))]
    # 1190 rows at full width would be 1450 tall; capped at 860 it is ~640 wide.
    width = edges[-1] - edges[0] + 1
    assert 600 <= width <= 680, width
    assert abs((edges[0] + edges[-1]) / 2 - 540) < 6
    rows = [y for y in range(1920) if green(img.getpixel((edges[0] + 2, y)))]
    assert rows[0] >= 210 + 200 and rows[-1] <= 1920 - 320 - 250 - 50 + 5, (rows[0], rows[-1])


@pytest.mark.parametrize("slug", SLUGS)
def test_a_long_run_of_unplanned_cuts_never_shows_a_recent_hook(slug):
    """
    2026-11-22: Blitzmate exhausted B1 x 14 hooks and the planner fell back to
    `B1:B12:1` right after `B1:B12:0` -- a headline the beat captions hide, so
    the pHash gate saw the same picture and refused it. Over a long run (more
    items than there are pairs) no cut may reuse a hook from the last
    RECENT_HOOK_CUTS cuts, and no pair repeats until every pair has been used.
    """
    history: list[str] = []                    # most recent first
    cfg = _cfg(slug)
    n_pairs = len(cfg["default_bodies"]) * len(_hooks(slug))
    seen_pairs: list[tuple[str, str]] = []
    for item_id in range(1000, 1000 + n_pairs + 15):
        key = grs_cut.fresh_template(slug, item_id, "reel", history)
        assert key is not None
        body, hook, _ = key.split(":")
        # Round-robin: a hook returns only after every other hook has shown.
        recent = {k.split(":")[1] for k in history[: len(_hooks(slug)) - 1]}
        assert hook not in recent, (item_id, key, history[:5])
        seen_pairs.append((body, hook))
        grs_cut.plan_for(item_id, slug, "reel", key)
        history.insert(0, key)
    # Pairs are spent almost completely before any repeats: the only early
    # repeats allowed are the ones that keep a just-shown hook off screen.
    first_cycle = seen_pairs[:n_pairs]
    assert len(set(first_cycle)) == n_pairs


def test_stories_are_their_own_pair_space():
    """A Story cuts a different window, so Reel history does not use up Story pairs."""
    slug = "blitzmate"
    reels = [f"B1:{h.hook_id}:0" for h in _hooks(slug)] + [f"B2:{h.hook_id}:0" for h in _hooks(slug)]
    key = grs_cut.fresh_template(slug, 5, "story_video", reels)
    body, hook, _ = key.split(":")
    # Not a stale-pair reuse: with only Reel history every Story pair is fresh.
    assert f"{body}s:{hook}:0" not in reels


def test_blitzmate_has_two_bodies_and_nineteen_hooks():
    assert _cfg("blitzmate")["default_bodies"] == ["B1", "B2"]
    assert len(_hooks("blitzmate")) >= 19


def test_e4_has_two_bodies_and_twenty_hooks():
    """2026-11-22: E4 got the Blitzmate treatment -- 7 more reviewed GRS clips (E14-E20)."""
    assert _cfg("e4-chess-trainer")["default_bodies"] == ["B1", "B2"]
    hooks = _hooks("e4-chess-trainer")
    assert len(hooks) >= 20
    assert len({h.hook_id for h in hooks}) == len(hooks)
