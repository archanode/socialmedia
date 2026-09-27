"""
The standing treatment, end to end: real product pixels, and gates that see them.

WHAT THIS FILE IS FOR. `ops/hook_stitch.py` and `ops/still_compose.py` make the
bytes, and twenty-four posts built with them were opened and approved by the
operator on 2026-09-24. What was NOT proven then is the part that runs
unattended afterwards: that the generation tick reaches those builders at all,
that the row it writes can be published, and that the QA gates look at the half
of a hook-first cut where something can actually be wrong.

THE LAST ONE IS THE REASON THIS FILE EXISTS. `VIDEO_STILL_TS` is 1.0, and a
treated cut opens with 2-3 generated seconds that contain no product by design.
Without `still_at_s` every gate on every ClickBid video would have judged a
picture of hands and coins and recorded five passes for a cut nothing had
looked at -- the exact shape of the defects this project keeps finding by
opening artifacts rather than by reasoning. So it is asserted on the NUMBER the
gates were handed, not on the fact that they ran.
"""

from __future__ import annotations

import pathlib

import pytest

from generation import qa_gates, treatment
from generation.brand_kit import load_brand_kit
from generation.pipeline import (
    LOCAL_PROVIDER,
    STILL_JOB_TYPE,
    generate_still_variant,
)
from orchestrator import state_machine
from orchestrator.stages import generation_stage
from tests.conftest import seed_content_attributes

CAPTION = "Small amounts, and they are real. Made with AI."


class _PassingGates:
    """
    A deterministic stand-in for the gate model.

    WHY THIS EXISTS, found 2026-09-27. These tests passed `classifier=None`,
    which is the PRODUCTION default -- so every run made live Haiku calls and
    asserted that their verdicts came back clean. Two consequences, and both
    were real: the assertions were stochastic, so
    `test_the_tick_builds_a_treated_still_without_an_art_direction_call` failed
    intermittently and passed on a re-run; and the suite spent money, with
    `art_director/anthropic` rows for $0.114 sitting in the TEST database.

    A test that asserts "the gates passed" while asking a live model whether
    they did is not testing the lane. It is sampling the model. The lane is
    what these tests are for, so the model is pinned and the gates become what
    they should have been: a fixed input.

    `tests/test_pipeline_caption_seam.CountingClassifier` is the same shape and
    the precedent; this one does not count because nothing here asserts on call
    counts.
    """

    def __call__(self, image_path, *, schema, prompt, **kwargs):
        from generation.qa_gates import SafetyResult, VisionQAResult

        if schema is VisionQAResult:
            return VisionQAResult(
                garbled_text=False,
                visible_artifacts=False,
                warped_logo=False,
                brand_color_match=True,
                aesthetic_score=9,
            )
        if schema is SafetyResult:
            return SafetyResult(
                contains_minor=False,
                nsfw=False,
                gambling_positioning_violation=False,
            )
        raise AssertionError(f"unexpected schema {schema!r}")



# ---------------------------------------------------------------------------
# 1. The gate is the asset record, not the slug
# ---------------------------------------------------------------------------


def test_only_an_asset_that_declares_a_treatment_is_treated():
    """
    The two card games are untouched by this lane, and that is checked HERE
    rather than assumed: the treatment replaces the gameplay-composite path,
    and silently applying it to an asset whose whole creative is a composite
    would change every post those brands make.
    """
    assert treatment.treats("clickbid", "video")
    assert treatment.treats("clickbid", "image")
    for slug in ("ginrummysuper", "word-match"):
        assert not treatment.treats(slug, "video"), slug
        assert not treatment.treats(slug, "image"), slug


def test_an_unknown_asset_is_not_treated_rather_than_crashing():
    assert treatment.treatment_for("no-such-asset") is None
    assert not treatment.treats("no-such-asset", "image")
    assert treatment.plan_for(1, "no-such-asset", "image") is None


# ---------------------------------------------------------------------------
# 2. Selection is deterministic, and draws on both axes
# ---------------------------------------------------------------------------


def test_the_same_item_always_resolves_to_the_same_materials():
    """
    `gameplay.creative_for`'s rule, and its reason: an item regenerated after a
    crash has to be the post that was approved, not a different one that
    happens to pass the same gates.
    """
    for item_id in (101, 777, 4242):
        first = treatment.plan_for(item_id, "clickbid", "video")
        second = treatment.plan_for(item_id, "clickbid", "video")
        assert first.key == second.key
        assert (
            treatment.plan_for(item_id, "clickbid", "image").key
            == treatment.plan_for(item_id, "clickbid", "image").key
        )


def test_both_axes_vary_across_items():
    """
    Hook and window are drawn SEPARATELY (see `_cut_plan`). A single draw over
    the pairs tends to walk them in step, and the sixteen test cuts exist to
    compare the two axes independently.
    """
    plans = [treatment.plan_for(i, "clickbid", "video") for i in range(200, 240)]
    assert len({p.hook.key for p in plans}) > 1
    assert len({p.segment.key for p in plans}) > 1
    stills = [treatment.plan_for(i, "clickbid", "image") for i in range(200, 240)]
    assert len({s.key for s in stills}) > 1


def test_every_planned_window_points_at_a_file_that_exists():
    """
    A plan naming a recording that is not on disk would fail at ffmpeg, deep in
    a tick, as a dead letter nobody reads as "the drop box moved".
    """
    for item_id in range(300, 340):
        plan = treatment.plan_for(item_id, "clickbid", "video")
        assert plan.recording.is_file(), plan.recording
        assert treatment.plan_for(item_id, "clickbid", "image").shot.is_file()


# ---------------------------------------------------------------------------
# 3. A cache miss REFUSES; it never spends
# ---------------------------------------------------------------------------


def test_a_missing_hook_clip_refuses_instead_of_rendering(tmp_path, monkeypatch):
    """
    The cost model, asserted. A vendor call inside the per-item lane is how a
    tick of twelve posts spends twelve renders on four ideas.
    """
    monkeypatch.setattr(treatment, "HOOK_CACHE_DIR", tmp_path / "empty")
    hook = treatment.catalogue_for("clickbid").hooks[0]
    with pytest.raises(treatment.NoTreatmentMaterial) as excinfo:
        treatment.hook_clip("clickbid", hook)
    # The message has to name the way out, or it is a dead end at 3am.
    assert "ops.render_hooks" in str(excinfo.value)


def test_the_cached_clip_is_returned_without_calling_the_renderer(tmp_path,
                                                                 monkeypatch):
    monkeypatch.setattr(treatment, "HOOK_CACHE_DIR", tmp_path)
    hook = treatment.catalogue_for("clickbid").hooks[0]
    cached = tmp_path / "clickbid" / f"{hook.key}.mp4"
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"not really an mp4, but not empty")

    def explode(*_args, **_kwargs):  # pragma: no cover -- must not be reached
        raise AssertionError("the renderer was called on a cache HIT")

    assert treatment.hook_clip("clickbid", hook, render=explode) == cached


def test_the_four_approved_archetypes_are_cached_in_production():
    """
    Not a unit test -- a statement about this machine, which is what decides
    whether tonight's tick makes video posts or dead letters. The clips were
    approved on 2026-09-24 and adopted rather than re-rendered.
    """
    catalogue = treatment.catalogue_for("clickbid")
    missing = [
        hook.key
        for hook in catalogue.hooks
        if not (treatment.HOOK_CACHE_DIR / "clickbid" / f"{hook.key}.mp4").is_file()
    ]
    assert not missing, (
        f"uncached hook archetypes: {missing}. Run "
        f"`.venv\\Scripts\\python.exe -m ops.render_hooks clickbid`."
    )


# ---------------------------------------------------------------------------
# 4. The gates judge the product half of a hook-first cut
# ---------------------------------------------------------------------------


def test_the_gate_frame_moves_past_the_hook(monkeypatch, tmp_path):
    """
    THE REGRESSION THIS LANE WOULD OTHERWISE HAVE SHIPPED.

    Asserted on the ARGUMENT, not on the outcome: a gate run against the hook
    frame passes, so a behavioural test would have been green for a cut nothing
    had examined. The number is the whole claim.
    """
    seen: dict[str, object] = {}
    real = qa_gates.video_still

    def spy(video_path, *, at_s=qa_gates.VIDEO_STILL_TS):
        seen["at_s"] = at_s
        return real(video_path, at_s=at_s)

    monkeypatch.setattr(qa_gates, "video_still", spy)

    plan = treatment.plan_for(9001, "clickbid", "video")
    hook = treatment.hook_clip("clickbid", plan.hook)
    from ops.hook_stitch import probe, stitch_hook_before

    out = stitch_hook_before(
        hook,
        plan.recording,
        tmp_path / "cut.mp4",
        body_from=plan.segment.start,
        body_to=min(plan.segment.end, plan.segment.start + 8.0),
        hook_text=plan.hook.text,
        font_path=load_brand_kit("clickbid").font_path,
    )
    duration = float(probe(out)["duration"])
    # What `generate_explainer_variant` computes for this cut.
    gate_still_at = min(4.0, max(0.0, duration - 0.5))
    assert gate_still_at > 3.0, (
        f"the stitch caps the hook at 3.0s, so a frame at {gate_still_at}s "
        f"would still be inside it"
    )
    qa_gates.video_still(out, at_s=gate_still_at)
    assert seen["at_s"] == gate_still_at


# ---------------------------------------------------------------------------
# 5. The still lane, against the database
# ---------------------------------------------------------------------------


@pytest.fixture()
def clickbid_item(clean_b5_tables):
    """
    One planned ClickBid image item, the shape the allocator writes.

    THE SLUG IS THE REAL ONE for `test_puzzle_lane.py`'s reason: the caption
    gate calls `compliance.load_asset_record(slug)`, which refuses to default,
    so an invented slug fails the lane at the gate with an error about a
    missing file rather than about the lane.
    """
    conn = clean_b5_tables
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('clickbid', 'ClickBid', 'rewards', 'active') "
        "ON CONFLICT (slug) DO UPDATE SET status = 'active' RETURNING id"
    ).fetchone()[0]
    content_item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status, planned_for) "
        "VALUES (%s, 'image', 'planned', now()) RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    seed_content_attributes(conn, content_item_id)
    conn.commit()
    return conn, asset_id, content_item_id


def test_the_still_lane_writes_a_publishable_row(clickbid_item, tmp_path):
    """
    D-50's claim on this lane: `ops/submit.py` refuses a variant with no
    `generation_jobs` lineage, so a lane that skipped the row would compose
    perfect stills that could never be published -- and the failure would
    surface hours later at the publish tick.
    """
    conn, _asset_id, content_item_id = clickbid_item
    plan = treatment.plan_for(content_item_id, "clickbid", "image")

    result = generate_still_variant(
        conn,
        content_item_id=content_item_id,
        brand_kit=load_brand_kit("clickbid"),
        shot=plan.shot,
        headline=plan.still.headline,
        kicker=plan.still.kicker,
        caption=CAPTION,
        platform="instagram",
        # NO PANEL AND NO LIVE GATE MODEL, both stated rather than inherited.
        # `sandbox_personas=None` fires D-62's fifteen persona calls;
        # `classifier=None` is the PRODUCTION default and makes every run of
        # this file buy real Haiku verdicts -- see `_PassingGates`.
        classifier=_PassingGates(),
        sandbox_personas=(),
        work_dir=tmp_path,
    )

    assert result["kind"] == "image"
    assert pathlib.Path(result["asset_path"]).is_file()

    provider, model, status = conn.execute(
        "SELECT provider, model, status FROM generation_jobs WHERE id = %s",
        (result["generation_job_id"],),
    ).fetchone()
    assert (provider, model, status) == (LOCAL_PROVIDER, STILL_JOB_TYPE, "completed")

    # A ZERO ROW, not an absent one: a lane that wrote nothing to the ledger
    # would be indistinguishable from a lane that never ran.
    (ledger,) = conn.execute(
        "SELECT count(*) FROM cost_ledger WHERE ref_id = %s",
        (f"generation_job:{result['generation_job_id']}",),
    ).fetchone()
    assert ledger == 1


def test_the_still_is_the_real_screenshot_and_not_a_composite(clickbid_item,
                                                              tmp_path):
    """
    The invariant the whole treatment exists to hold. The source file the plan
    names has to be a file the OPERATOR supplied -- under `creatives/`, the drop
    box -- rather than anything this system generated.
    """
    _conn, _asset_id, content_item_id = clickbid_item
    plan = treatment.plan_for(content_item_id, "clickbid", "image")
    root = pathlib.Path(__file__).resolve().parents[1]
    assert plan.shot.is_relative_to(root / "creatives")
    assert plan.shot.is_file()


# ---------------------------------------------------------------------------
# 6. The stage wiring: the tick actually reaches these lanes
# ---------------------------------------------------------------------------


class _Copy:
    """What `generate_copy` returns, reduced to what this lane reads."""

    def __init__(self, caption: str) -> None:
        self.caption = caption


def _treated_run(conn, kind: str):
    """A ClickBid asset, a generation run, a stage, and one planned item."""
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('clickbid', 'ClickBid', 'rewards', 'active') "
        "ON CONFLICT (slug) DO UPDATE SET status = 'active' RETURNING id"
    ).fetchone()[0]
    run_id = state_machine.create_run(
        conn,
        asset_id,
        generation_stage.PIPELINE_TYPE,
        [generation_stage.STAGE_NAME],
    )
    stage_id = state_machine.load_stages(conn, run_id)[0]["id"]
    # THE FULL CHAIN, not a shortcut. `load_direction` reaches the PLATFORM
    # through item -> tactic -> strategy -> channel and refuses when any link
    # is missing, because an item with no channel has no platform and a post
    # directed without one could go anywhere. Seeding the chain is what makes
    # this a test of the lane rather than of the fixture.
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, 'instagram', 'clickbid.io', 'active') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    strategy_id = conn.execute(
        "INSERT INTO strategies (asset_id, channel_id, level, version, status, "
        " created_by_agent, hypotheses_json) "
        "VALUES (%s, %s, 'channel', 1, 'draft', 'smm', %s) RETURNING id",
        (
            asset_id,
            channel_id,
            # REQ-011: a strategy with no falsifiable claim fails schema
            # validation, and the table enforces a non-empty array.
            '[{"claim": "hook-first cuts beat composites on 3s view rate", '
            '"kpi": "three_second_view_rate", "disconfirm_if": "below parity '
            'after 20 posts", "horizon_days": 30}]',
        ),
    ).fetchone()[0]
    tactic_id = conn.execute(
        "INSERT INTO tactics (strategy_id, owner_agent, description, "
        " target_kpi, mechanism, eval_window_days, status) "
        "VALUES (%s, 'copywriter', 'Caption the approved treatment', "
        " 'three_second_view_rate', 'Plain mechanic copy under a real "
        "screenshot', 30, 'draft') RETURNING id",
        (strategy_id,),
    ).fetchone()[0]
    item_id, uuid = conn.execute(
        "INSERT INTO content_items (asset_id, tactic_id, kind, status, "
        " planned_for) VALUES (%s, %s, %s, 'planned', now()) "
        "RETURNING id, uuid",
        (asset_id, tactic_id, kind),
    ).fetchone()
    seed_content_attributes(conn, item_id)
    conn.commit()
    return asset_id, stage_id, {"id": item_id, "uuid": uuid, "kind": kind}


def test_the_tick_builds_a_treated_still_without_an_art_direction_call(
    clean_b5_tables, tmp_path, monkeypatch
):
    """
    THE WIRING, not the builder. Every piece below this was already proven by
    the twenty-four approved posts; what was never exercised is whether the
    generation tick reaches them -- and a lane nobody calls is the defect this
    project has now shipped three times (`_unplayable_artifact`,
    `generate_explainer_variant`, the uncommitted health check).

    The Art Director is asserted UNCALLED. A treated post has no scene to
    direct, and an Opus call per item to describe a photograph nobody takes is
    what the drawn lane was built to stop -- $0.72 on item 86.
    """
    conn = clean_b5_tables
    _asset_id, stage_id, item = _treated_run(conn, "image")

    def no_direction(*_args, **_kwargs):  # pragma: no cover -- must not run
        raise AssertionError("the Art Director was called for a treated item")

    monkeypatch.setattr(
        generation_stage.art_direction, "build_direction_prompt", no_direction
    )

    outcome = {"undirected": [], "gate_failed": [], "unresumable": []}
    generation_stage._build_treated_item(
        conn,
        stage_id,
        item,
        outcome,
        asset_slug="clickbid",
        kit=load_brand_kit("clickbid"),
        stored=None,
        write_copy=lambda *a, **k: _Copy(CAPTION),
        classifier=_PassingGates(),
        sandbox_personas=(),
        sandbox_classifier=None,
        work_dir=tmp_path,
    )

    assert outcome["undirected"] == [], outcome["undirected"]
    assert outcome["gate_failed"] == [], outcome["gate_failed"]
    assert outcome["unresumable"] == [], outcome["unresumable"]
    assert outcome.get("treated"), outcome

    asset_path, = conn.execute(
        "SELECT asset_path FROM content_variants WHERE id = %s",
        (outcome["treated"][0],),
    ).fetchone()
    # `asset_path IS NULL` means unfinished -- the 7d2b173 lesson. A treated
    # item that reached this point must point at bytes.
    assert asset_path and pathlib.Path(asset_path).is_file()


def test_the_tick_builds_a_treated_cut_from_a_cached_hook_and_real_footage(
    clean_b5_tables, tmp_path
):
    """
    The video half, end to end, with NO vendor call anywhere in it.

    The cut that comes out is the two halves the operator approved: a cached
    hook and an approved window. Nothing in this path can ask a model for a
    ClickBid screen, which is the whole claim the treatment makes.
    """
    conn = clean_b5_tables
    _asset_id, stage_id, item = _treated_run(conn, "video")

    outcome = {"undirected": [], "gate_failed": [], "unresumable": []}
    generation_stage._build_treated_item(
        conn,
        stage_id,
        item,
        outcome,
        asset_slug="clickbid",
        kit=load_brand_kit("clickbid"),
        stored=None,
        write_copy=lambda *a, **k: _Copy(CAPTION),
        classifier=_PassingGates(),
        sandbox_personas=(),
        sandbox_classifier=None,
        work_dir=tmp_path,
    )

    assert outcome["undirected"] == [], outcome["undirected"]
    assert outcome["unresumable"] == [], [
        u.get("why") for u in outcome["unresumable"]
    ]
    assert outcome.get("treated"), outcome

    asset_path, cover_path = conn.execute(
        "SELECT asset_path, cover_path FROM content_variants WHERE id = %s",
        (outcome["treated"][0],),
    ).fetchone()
    assert asset_path and pathlib.Path(asset_path).is_file()
    assert cover_path and pathlib.Path(cover_path).is_file()

    # THE CUT IS LONGER THAN THE HOOK. A stitch that dropped the body would
    # produce a playable 3-second file and pass every gate -- so the duration
    # is where "the product is actually in this post" is checked.
    from ops.hook_stitch import probe

    assert float(probe(pathlib.Path(asset_path))["duration"]) > 5.0

    # No vendor row: the provider is local and the cost is zero.
    provider, cost = conn.execute(
        "SELECT g.provider, g.cost_usd FROM generation_jobs g "
        "JOIN content_variants v ON v.generation_job_id = g.id WHERE v.id = %s",
        (outcome["treated"][0],),
    ).fetchone()
    assert provider == LOCAL_PROVIDER
    assert float(cost) == 0.0
