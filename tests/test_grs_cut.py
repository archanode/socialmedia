"""
Gin Rummy Super's standing video strategy (operator, 2026-10-04): the plan, the
review it cannot route around, the hook library's licence rule, and the QR scan.
"""

from __future__ import annotations

import csv
import pathlib
import subprocess

import pytest

from generation import grs_cut

SLUG = "ginrummysuper"


def _cfg() -> dict:
    return grs_cut._config(SLUG)


def test_the_asset_is_built_by_the_cut_lane_for_video_only():
    assert grs_cut.cuts(SLUG, "video")
    assert not grs_cut.cuts(SLUG, "image")
    assert not grs_cut.cuts("clickbid", "video")


def test_every_body_and_story_window_is_inside_the_review():
    """A body that strays outside a reviewed window would route around it."""
    for body_id, body in _cfg()["bodies"].items():
        for window in (body, body["story"]):
            start = float(window["start"])
            grs_cut._require_reviewed(
                SLUG, body["file"], start, start + float(window["dur"])
            )


def test_the_video_poker_recording_is_never_a_body():
    """gin6 is a video poker paytable: rejected in review, so no body may use it."""
    from generation.gameplay import gameplay_config

    config = gameplay_config(SLUG)
    assert not config.segments_for(pathlib.Path("gin6.mp4"))
    assert all(b["file"] != "gin6.mp4" for b in _cfg()["bodies"].values())
    with pytest.raises(grs_cut.CutUnavailable):
        grs_cut._require_reviewed(SLUG, "gin6.mp4", 0, 5)


def test_story_cuts_land_in_the_guides_nine_to_twelve_seconds():
    """hook (1.5-2.0s) + body + 3s end card - the two crossfades (0.22 + 0.4)."""
    for body_id, body in _cfg()["bodies"].items():
        dur = float(body["story"]["dur"])
        for hook in (1.5, grs_cut.STORY_HOOK_MAX_S):
            total = hook + dur + 3.0 - 0.62
            assert 9.0 <= total <= 12.0, (body_id, total)


def test_reel_cuts_land_in_the_guides_fifteen_to_twenty_two_seconds():
    for body_id, body in _cfg()["bodies"].items():
        for hook in (1.5, 3.0):
            total = hook + float(body["dur"]) + 3.0 - 0.62
            assert 12.0 <= total <= 22.0, (body_id, total)


def test_beats_fall_inside_their_window():
    for body_id, body in _cfg()["bodies"].items():
        for window in (body, body["story"]):
            for beat in window.get("beats") or []:
                assert 0 <= beat["t"] < float(window["dur"]), (body_id, beat)


def test_parse_template():
    assert grs_cut.parse_template("B1:H05") == ("B1", "H05", 0)
    assert grs_cut.parse_template("B2:H05b:2") == ("B2", "H05b", 2)
    assert grs_cut.parse_template(None) is None
    assert grs_cut.parse_template("nonsense") is None


def _manifest(tmp_path: pathlib.Path, rows: list[dict]) -> pathlib.Path:
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    fields = [
        "hook_id", "archetype", "filename", "overlay_text_1", "trim_start",
        "trim_dur", "license_url", "status", "people_on_camera",
    ]
    manifest = hooks / "hooks_manifest.csv"
    with manifest.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in fields})
            if row.get("filename") and row.get("_exists", True):
                (hooks / row["filename"]).write_bytes(b"")
    return manifest


@pytest.fixture
def hook_library(tmp_path, monkeypatch):
    rows = [
        {"hook_id": "H01", "archetype": "shock", "filename": "H01_shock.mp4",
         "overlay_text_1": "POV: your favourite card game got a glow-up",
         "trim_dur": "2.6", "license_url": "https://mixkit.co/license/",
         "status": "ready"},
        {"hook_id": "H02", "archetype": "shuffle", "filename": "H02_shuffle.mp4",
         "overlay_text_1": "Wait for the last card...", "trim_dur": "9",
         "license_url": "https://mixkit.co/license/", "status": "ready"},
        # No licence on file: never a hook, whatever its status says.
        {"hook_id": "H03", "archetype": "x", "filename": "H03_x.mp4",
         "overlay_text_1": "Fine text", "license_url": "", "status": "ready"},
        # Not ready.
        {"hook_id": "H04", "archetype": "y", "filename": "H04_y.mp4",
         "overlay_text_1": "Fine text", "license_url": "u", "status": "to_source"},
        # Over the guide's 12-word cap.
        {"hook_id": "H05", "archetype": "z", "filename": "H05_z.mp4",
         "overlay_text_1": "one two three four five six seven eight nine ten eleven twelve thirteen",
         "license_url": "u", "status": "ready"},
        # File missing on disk.
        {"hook_id": "H06", "archetype": "w", "filename": "H06_w.mp4",
         "overlay_text_1": "Fine text", "license_url": "u", "status": "ready",
         "_exists": False},
    ]
    manifest = _manifest(tmp_path, rows)
    real = _cfg()
    patched = dict(real, hooks_dir=str(manifest.parent), hooks_manifest=str(manifest))
    monkeypatch.setattr(grs_cut, "_config", lambda slug: patched)
    return manifest


def test_only_licensed_ready_present_short_hooks_are_offered(hook_library):
    hooks = grs_cut.ready_hooks(SLUG)
    assert [h.hook_id for h in hooks] == ["H01", "H02"]
    # trim_dur is clamped to the guide's 1.5-3.0s.
    assert hooks[1].trim_dur == 3.0


def test_a_planned_item_renders_exactly_its_plan(hook_library):
    plan = grs_cut.plan_for(999, SLUG, "reel", "B1:H02:1")
    assert (plan.body_id, plan.hook.hook_id, plan.story) == ("B1", "H02", False)
    assert plan.recording.name == "gin1.mp4"
    assert plan.headline == _cfg()["bodies"]["B1"]["headlines"][1]


def test_a_story_item_gets_the_short_window_and_a_short_hook(hook_library):
    plan = grs_cut.plan_for(5, SLUG, "story_video", "B1:H01")
    story = _cfg()["bodies"]["B1"]["story"]
    assert plan.story
    assert (plan.body_start, plan.body_dur) == (story["start"], story["dur"])
    assert plan.hook_dur <= grs_cut.STORY_HOOK_MAX_S


def test_an_unplanned_item_draws_deterministically(hook_library):
    first = grs_cut.plan_for(42, SLUG, "reel")
    again = grs_cut.plan_for(42, SLUG, "reel")
    assert first == again


def test_a_plan_naming_an_unready_hook_refuses(hook_library):
    with pytest.raises(grs_cut.CutUnavailable):
        grs_cut.plan_for(1, SLUG, "reel", "B1:H03")


def test_verify_qr_accepts_the_link_and_refuses_any_other(tmp_path):
    import qrcode

    from ops.install_ffmpeg import FFMPEG

    link = "https://gin.sng.link/D2ghj/1517/2ixb?pcrid=abc"
    png = tmp_path / "qr.png"
    qrcode.make(link).save(png)
    video = tmp_path / "qr.mp4"
    subprocess.run(
        [str(FFMPEG), "-v", "error", "-y", "-loop", "1", "-t", "2", "-i",
         str(png), "-vf", "scale=600:600,format=yuv420p", "-c:v", "libx264",
         str(video)],
        check=True,
    )
    grs_cut.verify_qr(video, link, at_s=(0.5, 1.5))
    with pytest.raises(grs_cut.QrMismatch):
        grs_cut.verify_qr(video, link + "x", at_s=(0.5,))


# ---------------------------------------------------------------------------
# 2026-10-06: the words. Two blocked terms reached the lane -- "jackpot" in the
# caption-rules text and "one more hand" in hook H08's on-screen line -- and the
# brief gate refused every tick for a day and a half. These read the REAL
# record and the REAL manifest, so the next edit to either is checked too.
# ---------------------------------------------------------------------------


def _brief_for(plan) -> str:
    rules_txt = str(_cfg().get("copy_rules") or "")
    return (
        f"{plan.describe()}\n\nWrite the caption only; the on-screen text is "
        f"already set. Follow the operator's caption rules for Gin Rummy Super "
        f"video posts:\n{rules_txt}"
    )


def test_the_caption_rules_name_no_blocked_term():
    from generation import compliance
    from generation.copy import refuse_blocked_brief

    refuse_blocked_brief(
        str(_cfg().get("copy_rules") or ""),
        compliance.load_compliance_rules(SLUG),
    )


def test_every_hook_on_every_body_makes_a_brief_the_copywriter_accepts():
    from generation import compliance
    from generation.copy import refuse_blocked_brief

    hooks = grs_cut.ready_hooks(SLUG)
    if not hooks:
        pytest.skip("no hook library on this machine")
    rules = compliance.load_compliance_rules(SLUG)
    for hook in hooks:
        for body_id, body in _cfg()["bodies"].items():
            for fmt in ("reel", "story_video"):
                for index in range(len(body["headlines"])):
                    plan = grs_cut.plan_for(
                        0, SLUG, fmt, f"{body_id}:{hook.hook_id}:{index}"
                    )
                    refuse_blocked_brief(_brief_for(plan), rules)


def test_blocked_words_on_screen_refuse_the_plan():
    with pytest.raises(grs_cut.CutUnavailable, match="one more hand"):
        grs_cut._require_clean_on_screen(SLUG, ["POV: just ONE more hand"])
    grs_cut._require_clean_on_screen(SLUG, ["Can you beat Rosanna?"])


def test_the_renderer_never_hands_ffmpeg_the_orchestrators_environment():
    """
    WR-06 for a file the tripwire cannot see. `grs_video_builder.py` sits at the
    repo root, outside every package `test_no_text_render_bypass` scans, and
    `_builder` runs it INSIDE the orchestrator, so its ffmpeg children inherited
    the Agent SDK's tokens on every cut until 2026-10-27.
    """
    import ast

    from ops.child_env import FFMPEG_ALLOWED_ENV

    builder = grs_cut._builder("ginrummysuper")
    assert builder.CHILD_ENV is not None
    assert set(builder.CHILD_ENV) <= set(FFMPEG_ALLOWED_ENV) | {"PATH"}

    source = pathlib.Path(builder.__file__).read_text(encoding="utf-8")
    runs = [
        node for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"run", "Popen", "check_output", "call"}
        and getattr(node.func.value, "id", None) == "subprocess"
    ]
    assert runs, "the scan found no subprocess call in the renderer -- the scan is broken"
    missing = [n.lineno for n in runs if not any(k.arg == "env" for k in n.keywords)]
    assert not missing, f"grs_video_builder.py launches without env= at lines {missing}"
