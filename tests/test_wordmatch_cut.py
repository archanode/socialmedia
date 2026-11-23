"""
Word Match's video lane (operator, 2026-10-06): the SAME cut as Gin Rummy
Super's -- licensed hook, real gameplay made vertical, QR end card -- read from
`video_cut` in config/assets/word-match.yaml by `generation.grs_cut`.

These mirror tests/test_grs_cut.py against the REAL record and, where it is on
this machine, the REAL hook manifest, so the next edit to either is checked.
"""

from __future__ import annotations

import pathlib

import pytest

from generation import grs_cut

SLUG = "word-match"
REJECTED = ("spin the wheel.mp4", "emotes library how to use.mp4")


def _cfg() -> dict:
    return grs_cut._config(SLUG)


def test_word_match_video_is_built_by_the_cut_lane():
    assert grs_cut.cuts(SLUG, "video")
    assert not grs_cut.cuts(SLUG, "image")


def test_the_record_selects_the_word_match_renderer_preset():
    cfg = _cfg()
    assert cfg["brand"] == "wordmatch"
    # The operator's guide: zoom 1.0-1.1 on the 848x384 captures, never higher.
    assert 1.0 <= float(cfg["zoom"]) <= 1.1
    assert cfg["end_title"] == "Word Match 1v1 - Play Now!"
    logo = grs_cut._path(cfg["logo"])
    assert logo.is_file(), logo


def test_the_word_match_preset_uses_the_brand_kit_colours():
    """The preset once carried a green no Word Match artwork contains."""
    import importlib.util

    import yaml

    spec = importlib.util.spec_from_file_location(
        "grs_video_builder", grs_cut.REPO / "grs_video_builder.py"
    )
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    preset = builder.BRANDS["wordmatch"]
    kit = yaml.safe_load(
        (grs_cut.REPO / "config/assets/brand/word-match/brand.yaml").read_text(
            encoding="utf-8"
        )
    )["palette"]

    def rgb(hex_: str) -> tuple[int, int, int]:
        h = hex_.lstrip("#")
        return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4))

    assert preset["gold"] == rgb(kit["match_yellow"])
    assert preset["red"] == rgb(kit["word_red"])
    assert preset["navy"] == rgb(kit["stroke_cocoa"])
    assert preset["end_ground"][0] == rgb(kit["duel_teal"])
    assert preset["title"] == _cfg()["end_title"]
    # The GRS preset is untouched.
    assert builder.BRANDS["grs"] == dict(
        navy=(18, 32, 84), red=(150, 18, 30), gold=(255, 200, 60),
        title="Gin Rummy Super - Play Now!", prefix="GRS",
    )


def test_every_body_and_story_window_is_inside_the_review():
    for body_id, body in _cfg()["bodies"].items():
        for window in (body, body["story"]):
            start = float(window["start"])
            grs_cut._require_reviewed(
                SLUG, body["file"], start, start + float(window["dur"])
            )


def test_rejected_recordings_are_never_a_body():
    from generation.gameplay import gameplay_config

    config = gameplay_config(SLUG)
    for name in REJECTED:
        assert not config.segments_for(pathlib.Path(name)), name
        assert all(b["file"] != name for b in _cfg()["bodies"].values())
        with pytest.raises(grs_cut.CutUnavailable):
            grs_cut._require_reviewed(SLUG, name, 0, 5)


def test_the_yolo_burst_is_approved_by_the_operator():
    """
    Operator 2026-10-06 ("allow it"): the YOLO burst (54.0-55.0s, 58.4-59.0s)
    is the game's win celebration, approved inside the review, and body B4 ends
    on it.
    """
    grs_cut._require_reviewed(SLUG, "tutorial how to play.mp4", 47.5, 59.0)
    b4 = _cfg()["bodies"]["B4"]
    assert b4["start"] <= 54.0 and b4["start"] + b4["dur"] >= 55.0


def test_story_cuts_land_in_nine_to_twelve_seconds():
    """hook (1.5-2.0s) + body + 3s end card - the two crossfades (0.22 + 0.4)."""
    for body_id, body in _cfg()["bodies"].items():
        dur = float(body["story"]["dur"])
        for hook in (1.5, grs_cut.STORY_HOOK_MAX_S):
            total = hook + dur + 3.0 - 0.62
            assert 9.0 <= total <= 12.0, (body_id, total)


def test_reel_bodies_are_eight_to_fifteen_seconds_and_cuts_twelve_to_twenty_two():
    for body_id, body in _cfg()["bodies"].items():
        assert 8.0 <= float(body["dur"]) <= 15.0, body_id
        for hook in (1.5, 3.0):
            total = hook + float(body["dur"]) + 3.0 - 0.62
            assert 12.0 <= total <= 22.0, (body_id, total)


def test_beats_fall_inside_their_window():
    for body_id, body in _cfg()["bodies"].items():
        for window in (body, body["story"]):
            for beat in window.get("beats") or []:
                assert 0 <= beat["t"] < float(window["dur"]), (body_id, beat)
                assert beat["t"] + beat["d"] <= float(window["dur"]) + 1e-6, (
                    body_id, beat,
                )


def test_no_sub_second_gap_between_beats():
    """
    The headline shows whenever no beat does, so a short gap between two beats
    flashes it back in for a few frames -- it read as a glitch in the first
    Word Match preview (2026-10-06). Beats either abut or leave >= 1s.
    """
    for body_id, body in _cfg()["bodies"].items():
        for window in (body, body["story"]):
            beats = sorted(window.get("beats") or [], key=lambda b: b["t"])
            for a, b in zip(beats, beats[1:]):
                gap = b["t"] - (a["t"] + a["d"])
                assert gap >= -1e-6, (body_id, a, b)
                assert gap < 1e-6 or gap >= 1.0, (body_id, a, b, gap)


def test_default_bodies_name_real_bodies():
    bodies = _cfg()["bodies"]
    assert all(b in bodies for b in _cfg()["default_bodies"])


# ---------------------------------------------------------------------------
# The words. Every hook x body x headline makes a brief the copywriter's gate
# accepts, and nothing on screen names a blocked term.
# ---------------------------------------------------------------------------


def _brief_for(plan) -> str:
    rules_txt = str(_cfg().get("copy_rules") or "")
    return (
        f"{plan.describe()}\n\nWrite the caption only; the on-screen text is "
        f"already set. Follow the operator's caption rules for "
        f"Gin Rummy Super video posts:\n{rules_txt}"
    )


def _hooks():
    try:
        hooks = grs_cut.ready_hooks(SLUG)
    except grs_cut.CutUnavailable:
        hooks = []
    if not hooks:
        pytest.skip("no Word Match hook library on this machine")
    return hooks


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

    rules = compliance.load_compliance_rules(SLUG)
    for hook in _hooks():
        for body_id, body in _cfg()["bodies"].items():
            for fmt in ("reel", "story_video"):
                for index in range(len(body["headlines"])):
                    plan = grs_cut.plan_for(
                        0, SLUG, fmt, f"{body_id}:{hook.hook_id}:{index}"
                    )
                    refuse_blocked_brief(_brief_for(plan), rules)
                    assert plan.game == "Word Match: 1v1 Word Duel"
                    assert "Gin Rummy Super" not in plan.describe()
                    assert "Word Match 1v1 - Play Now!" in plan.describe()


def test_hook_text_is_framing_not_bait():
    """POV/humour/challenge, <=12 words, never a tag/comment/vote ask."""
    import re

    bait = re.compile(
        r"\b(tag|comment|vote|share|drop your|like if|follow)\b", re.IGNORECASE
    )
    for hook in _hooks():
        assert len(hook.text.split()) <= grs_cut.HOOK_TEXT_MAX_WORDS, hook.text
        assert not bait.search(hook.text), hook.text
        # No invented statistics ("Only 1 in 10 ...") and no health claims.
        assert not re.search(r"\d+\s*(in|out of)\s*\d+|%", hook.text), hook.text
        assert not re.search(r"\b(iq|memory|brain health|smarter)\b", hook.text, re.I)


def test_every_hook_clip_is_a_licensed_file_on_disk():
    for hook in _hooks():
        assert hook.path.is_file(), hook.path
        assert 1.5 <= hook.trim_dur <= 3.0


def test_a_word_match_plan_is_deterministic_and_renders_its_plan():
    hooks = _hooks()
    first = grs_cut.plan_for(42, SLUG, "reel")
    assert first == grs_cut.plan_for(42, SLUG, "reel")
    assert first.recording.name == "tutorial how to play.mp4"
    planned = grs_cut.plan_for(1, SLUG, "story_video", f"B2:{hooks[0].hook_id}:1")
    story = _cfg()["bodies"]["B2"]["story"]
    assert planned.story
    assert (planned.body_start, planned.body_dur) == (story["start"], story["dur"])
    assert planned.headline == _cfg()["bodies"]["B2"]["headlines"][1]
    assert planned.hook_dur <= grs_cut.STORY_HOOK_MAX_S


def test_blocked_words_on_screen_refuse_the_plan():
    with pytest.raises(grs_cut.CutUnavailable, match="free spin"):
        grs_cut._require_clean_on_screen(SLUG, ["Grab a FREE SPIN"])
    with pytest.raises(grs_cut.CutUnavailable):
        grs_cut._require_clean_on_screen(SLUG, ["Better than Scrabble"])
    grs_cut._require_clean_on_screen(SLUG, ["Can you beat Monica?"])


# ---------------------------------------------------------------------------
# The renderer job: Word Match gets its preset and zoom; Gin Rummy Super's job
# is exactly what it was before the lane was made asset-agnostic.
# ---------------------------------------------------------------------------


class _FakeBuilder:
    def __init__(self):
        self.jobs: list[dict] = []

    def build(self, job, defaults):
        self.jobs.append(dict(job))
        return {"seconds": 14.0, "hook_s": 2.0, "body_s": 9.0}


def _capture_job(monkeypatch, slug: str, plan) -> dict:
    fake = _FakeBuilder()
    monkeypatch.setattr(grs_cut, "_builder", lambda s: fake)
    monkeypatch.setattr(grs_cut, "verify_qr", lambda *a, **k: None)
    grs_cut.render(plan, asset_slug=slug, link="https://x.test/l", out=pathlib.Path("o.mp4"))
    return fake.jobs[0]


def _fake_plan(**over):
    hook = grs_cut.Hook("H1", "a", pathlib.Path("h.mp4"), 0.0, 2.0, "t", "no")
    base = dict(
        key="B1:H1:0", body_id="B1", story=False, recording=pathlib.Path("r.mp4"),
        body_start=1.0, body_dur=9.0, beats=(), headline="hl", hook=hook,
        hook_dur=2.0, shows="s", angle="a",
    )
    base.update(over)
    return grs_cut.CutPlan(**base)


def test_the_word_match_job_carries_brand_zoom_and_title(monkeypatch):
    job = _capture_job(
        monkeypatch, SLUG,
        _fake_plan(game="Word Match: 1v1 Word Duel", end_title="Word Match 1v1 - Play Now!"),
    )
    assert job["brand"] == "wordmatch"
    assert job["zoom"] == 1.05
    assert job["end_title"] == "Word Match 1v1 - Play Now!"
    assert job["logo"] and job["logo"].endswith("logo.png")


def test_the_gin_rummy_job_is_unchanged(monkeypatch):
    job = _capture_job(monkeypatch, "ginrummysuper", _fake_plan())
    assert job["brand"] == "grs"
    assert "zoom" not in job and "end_title" not in job
    assert set(job) == {
        "hook", "hook_start", "hook_dur", "hook_text", "gameplay", "body_start",
        "body_dur", "headline", "beats", "link", "out", "logo", "transition",
        "brand", "qr",
    }
    # Operator 2026-11-23: no QR on any Facebook/Instagram post.
    assert job["qr"] is False


def test_gin_rummy_plans_still_describe_gin_rummy():
    game, title = grs_cut._game_and_title("ginrummysuper", grs_cut._config("ginrummysuper"))
    assert (game, title) == ("Gin Rummy Super", "Gin Rummy Super - Play Now!")


def test_unplanned_items_never_repeat_a_cut():
    """
    2026-10-08: the item-id arithmetic repeated every 18 items, so item 372 was
    item 354's cut and the duplicate gate refused it. Forty items in a row, each
    seeing the ones before it, must get forty different (body, hook) pairs, and
    a Story only bodies that declare a story cut.
    """
    used: set[str] = set()
    for item_id in range(372, 412):
        t = grs_cut.fresh_template(SLUG, item_id, "reel", used)
        assert t is not None
        assert tuple(t.split(":")[:2]) not in {tuple(u.split(":")[:2]) for u in used}, (item_id, t)
        used.add(t)
        grs_cut.plan_for(item_id, SLUG, "reel", t)        # and it is a valid plan
    s = grs_cut.fresh_template(SLUG, 999, "story_video", set())
    assert _cfg()["bodies"][s.split(":")[0]].get("story")
