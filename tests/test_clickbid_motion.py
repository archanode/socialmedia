"""
ClickBid's motion explainer lane (operator 2026-10-06): the engine, the
fifteen variations in `config/assets/clickbid.yaml`, and the rules they carry.

What is asserted, and why each one is here:

* every variation validates -- the asset's compliance term lists on every
  on-screen word, "$" figures <= $10.00 and never beside a time unit, the
  disclaimer legible >= 2.5s whenever a "$" shows, the 18+ fine print, and a
  layout that fits the Reels safe area -- in every style a repeat may take;
* the validator actually REFUSES each of those (a rule that cannot fail is
  decoration);
* rendering is deterministic, and sampled frames keep every readable element
  inside the safe area;
* phash, at the hash size the lane uses, separates all fifteen (and a repeat
  from its first showing) by more than the duplicate threshold;
* the rotation never repeats the previous variation and spreads all fifteen.

No DB, no vendor. The stage routing tests live in test_generation_stage.py.
"""

from __future__ import annotations

import copy
import datetime as dt
import itertools

import imagehash
import pytest
from PIL import Image

from generation import clickbid_motion as motion
from generation import compliance
from generation.qa_gates import PHASH_DUPLICATE_DISTANCE, PHASH_TEMPLATE_HASH_SIZE

CFG = motion.config("clickbid")
VARIATIONS = list(CFG["variations"]) if CFG else []
IDS = [v["id"] for v in VARIATIONS]
DISCLAIMER = "Earnings depend on which goals you complete. Most people earn small amounts."


def _has_stock(v):
    return any(s.get("type") == "stock" for s in v["scenes"])


def _stock_available():
    try:
        motion.stock_clip(CFG, "H20")
        return True
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------------------
# The configuration
# ---------------------------------------------------------------------------


def test_the_block_is_on_and_holds_fifteen_distinct_variations():
    assert CFG and CFG.get("enabled") is True
    assert IDS == [f"V{n:02d}" for n in range(1, 16)]
    assert len({v["slug"] for v in VARIATIONS}) == 15
    assert len({v["style"] for v in VARIATIONS}) >= 5
    assert len({v["hook_style"] for v in VARIATIONS}) >= 8
    assert len({v["structure"] for v in VARIATIONS}) >= 6
    assert CFG["disclaimer"] == DISCLAIMER
    assert float(CFG["max_figure_usd"]) == 10.0


def test_lengths_cover_reels_long_cuts_and_stories():
    full = {v["id"]: motion.duration(v, CFG) for v in VARIATIONS}
    assert sum(12 <= d <= 20 for d in full.values()) >= 8
    assert sum(d >= 24 for d in full.values()) >= 3
    native_story = [i for i, d in full.items() if 9 <= d <= 12]
    assert len(native_story) >= 3, native_story
    for v in VARIATIONS:
        if motion.is_story_capable(v):
            assert 9 <= motion.duration(v, CFG, story=True) <= 12


@pytest.mark.parametrize("vid", IDS)
def test_every_variation_validates(vid):
    v = motion.variation("clickbid", vid)
    assert motion.validate_variation(v, CFG) == []


@pytest.mark.parametrize("style", sorted(motion.STYLES))
def test_every_variation_lays_out_in_every_repeat_style(style):
    for v in VARIATIONS:
        assert motion.validate_variation(motion.with_style(v, style), CFG) == [], v["id"]


@pytest.mark.parametrize("vid", IDS)
def test_on_screen_text_clears_the_compliance_term_lists(vid):
    """The caption's lists, applied to the pixels: on-screen words are content."""
    rules = compliance.load_compliance_rules("clickbid")
    v = motion.variation("clickbid", vid)
    for story in [False] + ([True] if motion.is_story_capable(v) else []):
        for text in motion.on_screen_text(v, CFG, story=story):
            for term in (*rules.deny_terms, *rules.review_terms):
                assert not compliance.term_pattern(term).search(text), (vid, text, term)
            assert not motion.TIME_UNIT_RE.search(text), (vid, text)
            for m in motion.MONEY_RE.finditer(text):
                assert float(m.group(1)) <= 10.0, (vid, text)


@pytest.mark.parametrize("vid", IDS)
def test_any_variation_showing_a_dollar_shows_the_disclaimer_long_enough(vid):
    v = motion.variation("clickbid", vid)
    for story in [False] + ([True] if motion.is_story_capable(v) else []):
        texts = motion.on_screen_text(v, CFG, story=story)
        assert CFG["fine_print"] in texts
        if any("$" in t for t in texts):
            assert DISCLAIMER in texts, vid
            assert motion.disclaimer_seconds(v, CFG, story=story) >= 2.5, vid


def test_the_operator_decision_is_recorded_in_the_rules_the_safety_gate_reads():
    prose = " ".join(compliance.load_compliance_rules("clickbid").prose_rules)
    assert "OPERATOR DECISION 2026-10-06" in prose
    assert DISCLAIMER in prose
    assert "No earnings figure rendered as a graphic, in any styling." not in prose


# ---------------------------------------------------------------------------
# The validator refuses what it is for
# ---------------------------------------------------------------------------


def _mutated(text_scene_widget):
    v = copy.deepcopy(motion.variation("clickbid", "V07"))
    v["scenes"][0]["widgets"] = [text_scene_widget]
    return v


@pytest.mark.parametrize(
    "widget, needle",
    [
        ({"type": "title", "text": "Get your first win"}, "win"),
        ({"type": "title", "text": "Free money for playing"}, "free money"),
        ({"type": "title", "text": "Earn $25"}, "exceeds"),
        ({"type": "title", "text": "$5 a day"}, "time unit"),
        ({"type": "title", "text": "Up to $9.00"}, "time unit"),
    ],
)
def test_the_validator_refuses_blocked_words_big_figures_and_time_units(widget, needle):
    problems = motion.validate_variation(_mutated(widget), CFG)
    assert any(needle in p for p in problems), problems


def test_a_dollar_figure_gets_the_disclaimer_appended_even_when_the_yaml_forgot():
    v = _mutated({"type": "title", "text": "Minimum $10 to redeem."})
    assert all(w["type"] != "disclaimer" for s in v["scenes"] for w in s["widgets"])
    texts = motion.on_screen_text(v, CFG)
    assert DISCLAIMER in texts
    assert motion.disclaimer_seconds(v, CFG) >= 2.5


def test_an_end_card_too_short_for_the_disclaimer_is_refused():
    v = _mutated({"type": "title", "text": "Minimum $10 to redeem."})
    v["scenes"][-1]["dur"] = 2.0
    v["scenes"][1]["dur"] = 8.0
    problems = motion.validate_variation(v, CFG)
    assert any("disclaimer legible" in p for p in problems), problems


def test_text_that_cannot_fit_is_refused_rather_than_overflowing():
    v = _mutated({"type": "title", "text": "word " * 60, "lines": 2})
    assert any("layout" in p for p in motion.validate_variation(v, CFG))


# ---------------------------------------------------------------------------
# The renderer
# ---------------------------------------------------------------------------


def test_rendering_is_deterministic():
    v = motion.variation("clickbid", "V01")
    a, b = motion.Renderer(v, CFG), motion.Renderer(v, CFG)
    for i in (0, 45, 200, 410, 880):
        assert a.frame(i).tobytes() == b.frame(i).tobytes(), i
    assert motion.particles_for("V01") == motion.particles_for("V01")
    assert motion.particles_for("V01") != motion.particles_for("V02")


@pytest.mark.parametrize("vid", IDS)
def test_sampled_frames_stay_inside_the_safe_area(vid):
    """Twice per drawn scene -- mid-reveal and settled -- in the base style."""
    v = motion.variation("clickbid", vid)
    r = motion.Renderer(v, CFG)
    try:
        for slot in r.slots:
            if slot.scene.get("type") == "stock":
                continue
            for f in (0.45, 0.85):
                r.frame(int((slot.start + slot.dur * f) * motion.FPS))
    finally:
        r.close()
    assert r.problems == []


def test_a_widget_outside_the_safe_area_is_reported():
    fr = motion.Frame(Image.new("RGBA", (motion.W, motion.H)))
    fr.paste(Image.new("RGBA", (300, 80), (255, 255, 255, 255)), 900, 1700, name="x")
    problems: list[str] = []
    motion._check_boxes(fr, 0.0, problems)
    assert problems


# ---------------------------------------------------------------------------
# phash: fifteen layouts that share a vocabulary are still fifteen posts
# ---------------------------------------------------------------------------


def _strip_hash(v, story=False):
    """The lane's phash input, built from engine frames: `gate_times` stacked."""
    r = motion.Renderer(v, CFG, story=story)
    try:
        _, at = motion.gate_times(v, CFG, story=story)
        frames = [r.frame(min(r.n_frames - 1, int(t * motion.FPS))) for t in at]
    finally:
        r.close()
    strip = Image.new("RGB", (motion.W, motion.H * len(frames)))
    for n, f in enumerate(frames):
        strip.paste(f, (0, n * motion.H))
    small = strip.resize((motion.W // 4, motion.H * len(frames) // 4))
    return imagehash.phash(small, hash_size=PHASH_TEMPLATE_HASH_SIZE)


@pytest.mark.skipif(not _stock_available(), reason="licensed hook clips are not on this machine")
def test_phash_separates_all_fifteen_and_a_repeat_from_its_first_showing():
    hashes = {v["id"]: _strip_hash(v) for v in VARIATIONS}
    pairs = {(a, b): hashes[a] - hashes[b] for a, b in itertools.combinations(IDS, 2)}
    closest = min(pairs.items(), key=lambda kv: kv[1])
    assert closest[1] > PHASH_DUPLICATE_DISTANCE, closest
    for v in VARIATIONS:
        repeat = motion.with_style(v, motion.repeat_style(v, 1))
        assert hashes[v["id"]] - _strip_hash(repeat) > PHASH_DUPLICATE_DISTANCE, v["id"]


# ---------------------------------------------------------------------------
# The rotation
# ---------------------------------------------------------------------------


class _History:
    """A conn whose only query is the rotation's history read."""

    def __init__(self, rows):
        self.rows = rows

    def execute(self, sql, params):
        class _R:
            def __init__(self, rows):
                self._rows = rows

            def fetchall(self):
                return self._rows

        return _R(self.rows)


def _run_rotation(n, fmt="reel"):
    t0 = dt.datetime(2026, 10, 7, tzinfo=dt.timezone.utc)
    rows, picks = [], []
    for k in range(n):
        at = t0 + dt.timedelta(hours=12 * k)
        vid, style = motion.choose(
            _History(list(rows)), asset_slug="clickbid", asset_id=8, item_id=1000 + k,
            content_format=fmt, planned_for=at,
        )
        picks.append((vid, style))
        rows.append((motion.template_id(vid, style), at))
    return picks


def test_the_rotation_spreads_all_fifteen_and_never_repeats_the_last():
    picks = _run_rotation(30)
    vids = [p[0] for p in picks]
    assert sorted(vids[:15]) == IDS
    assert all(a != b for a, b in zip(vids, vids[1:]))
    assert all(style is None for _, style in picks[:15])
    # A repeat is drawn in another look, so the phash gate sees a new post.
    assert all(style is not None for _, style in picks[15:])


def test_stories_only_take_a_variation_with_a_nine_to_twelve_second_cut():
    for vid, _ in _run_rotation(20, fmt="story_video"):
        assert motion.is_story_capable(motion.variation("clickbid", vid))


@pytest.mark.slow
def test_generate_motion_variant_writes_a_publishable_zero_cost_row(clean_b5_tables, tmp_path):
    """
    The real render, the real gates (model pinned), C2PA, durable storage: one
    story-native variation end to end. Zero cost, provider local, selected.
    """
    from generation import pipeline
    from generation.brand_kit import load_brand_kit
    from tests.test_treated_lane import CAPTION, _PassingGates

    conn = clean_b5_tables
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('clickbid', 'ClickBid', 'rewards', 'active') RETURNING id"
    ).fetchone()[0]
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) VALUES (%s, 'video', 'planned') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    conn.commit()

    result = pipeline.generate_motion_variant(
        conn,
        content_item_id=item_id,
        brand_kit=load_brand_kit("clickbid"),
        variation=motion.variation("clickbid", "V13"),
        story=True,
        asset_slug="clickbid",
        caption=CAPTION,
        platform="instagram",
        attribution_url="https://clickbid.io?utm_content=x",
        classifier=_PassingGates(),
        sandbox_personas=(),
        work_dir=tmp_path,
    )
    assert result["is_selected"], result["qa_json"]
    assert result["qa_json"]["phash"]["hash_size"] == PHASH_TEMPLATE_HASH_SIZE
    assert result["qa_json"]["motion"]["shows_money"] is True
    assert 9 <= result["duration_s"] <= 12
    provider, cost = conn.execute(
        "SELECT g.provider, g.cost_usd FROM generation_jobs g WHERE g.id = %s",
        (result["generation_job_id"],),
    ).fetchone()
    assert provider == pipeline.LOCAL_PROVIDER and float(cost) == 0.0


def test_template_ids_round_trip():
    assert motion.parse_template_id("mv:V07") == "V07"
    assert motion.parse_template_id("mv:V07:light_clean") == "V07"
    assert motion.parse_style("mv:V07:light_clean") == "light_clean"
    assert motion.parse_style("mv:V07") is None
    assert motion.parse_template_id("tpl:two_option:sort") is None


def test_every_variation_makes_a_brief_the_copywriter_accepts():
    """
    2026-10-06: the first live ClickBid motion post was refused before render --
    the caption rules named 'easy money' to forbid it, and refuse_blocked_brief
    refuses any brief that names a blocked term. GRS hit the same with
    'jackpot' on 2026-10-04. Built exactly as the stage builds it.
    """
    from generation import clickbid_motion, compliance
    from generation.copy import refuse_blocked_brief

    rules = compliance.load_compliance_rules("clickbid", refresh=True)
    cfg = clickbid_motion.config("clickbid")
    for v in clickbid_motion.variations("clickbid"):
        for story in (False, True):
            if story and not clickbid_motion.is_story_capable(v):
                continue
            brief = (
                f"{clickbid_motion.describe(v, cfg, story=story)}\n\nWrite the caption only; "
                f"the on-screen text is already set. Follow the operator's caption rules for "
                f"ClickBid video posts:\n{cfg.get('copy_rules') or ''}"
            )
            refuse_blocked_brief(brief, rules)
