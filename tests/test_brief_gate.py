"""
The script is approved before the footage is paid for.

Operator instruction 2026-09-11: "all videos get approved before being rendered
as videos just based on the instructions and script so we don't have to waste the
video generation budget on non approved videos."

THE ECONOMICS THIS ENCODES. A video is 3-6 Kling clips at ~$0.33 each; the
art-direction call that decides what they show costs a fraction of one clip.
Three videos were refused after generation that day -- garbled ranks, a casino
table, invisible cards -- and every one of them was legible in the shot list
before a credit was spent.
"""

from __future__ import annotations

import pytest

from ops.brief_gate import (
    APPROVED,
    GATED_LANES,
    REJECTED,
    BriefDecisionRequired,
    approve_brief,
    brief_record,
    pending_briefs,
    record_decision,
    store_pending_brief,
)

BRIEF = {
    "occasion_brief": "a hand worth arguing about",
    "scene_prompt": "kitchen table, cards face down",
    "platform": "instagram",
    "job_type": "kling3_0_turbo",
    "kind": "video",
    "clip_prompts": ["shot one", "shot two"],
}


@pytest.fixture()
def item(clean_b5_tables, db_conn):
    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('brief-gate-test', 'Brief Gate', 'hobby', 'active') "
        "ON CONFLICT (slug) DO UPDATE SET status = 'active' RETURNING id"
    ).fetchone()[0]
    item_id = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, is_exploration, status) "
        "VALUES (%s, 'video', false, 'planned') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    db_conn.commit()
    return {"asset_id": asset_id, "item_id": item_id}


def test_a_stored_brief_starts_undecided(item, db_conn):
    store_pending_brief(db_conn, item["item_id"], BRIEF)
    db_conn.commit()
    rec = brief_record(db_conn, item["item_id"])
    assert rec["decision"] is None
    assert rec["brief"]["scene_prompt"] == BRIEF["scene_prompt"]


def test_storing_twice_does_not_replace_a_script_under_review(item, db_conn):
    """
    The operator may already have read it. Silently swapping the text under a
    pending question is how somebody approves one script and gets another.
    """
    store_pending_brief(db_conn, item["item_id"], BRIEF)
    store_pending_brief(
        db_conn, item["item_id"], {**BRIEF, "scene_prompt": "SOMETHING ELSE"}
    )
    db_conn.commit()
    assert brief_record(db_conn, item["item_id"])["brief"]["scene_prompt"] == (
        BRIEF["scene_prompt"]
    )


def test_pending_lists_only_undecided(item, db_conn):
    store_pending_brief(db_conn, item["item_id"], BRIEF)
    db_conn.commit()
    assert [p["content_item_id"] for p in pending_briefs(db_conn, item["asset_id"])] == [
        item["item_id"]
    ]
    approve_brief(db_conn, item["item_id"], author="cmo")
    db_conn.commit()
    assert pending_briefs(db_conn, item["asset_id"]) == []


def test_a_rejection_must_say_why(item, db_conn):
    """
    "Yes" is fully described by itself. "No" is the only signal the next
    art-direction call can learn from, and an unexplained rejection produces the
    same shot list with different adjectives.
    """
    store_pending_brief(db_conn, item["item_id"], BRIEF)
    with pytest.raises(BriefDecisionRequired):
        record_decision(
            db_conn, item["item_id"], decision=REJECTED, author="cmo", notes="  "
        )


def test_an_approval_needs_no_note(item, db_conn):
    store_pending_brief(db_conn, item["item_id"], BRIEF)
    record_decision(db_conn, item["item_id"], decision=APPROVED, author="cmo")
    db_conn.commit()
    assert brief_record(db_conn, item["item_id"])["decision"] == APPROVED


def test_a_decision_is_not_overwritten_by_a_later_one(item, db_conn):
    store_pending_brief(db_conn, item["item_id"], BRIEF)
    record_decision(db_conn, item["item_id"], decision=APPROVED, author="first")
    record_decision(
        db_conn, item["item_id"], decision=REJECTED, author="second", notes="no"
    )
    db_conn.commit()
    assert brief_record(db_conn, item["item_id"])["decision"] == APPROVED


def test_nothing_is_gated_after_the_video_unpause():
    """
    GATED_LANES is empty as of the 2026-09-12 operator directive "unpause video
    too": video now renders and auto-publishes like images, with no script
    pre-approval (the operator accepted losing both the quality read and the
    budget pre-approval -- see the module docstring). Images were never gated
    to begin with. Re-gating is putting a lane name back in this set.
    """
    assert GATED_LANES == frozenset()
    assert "image" not in GATED_LANES


def test_the_stage_checks_the_gate_before_it_spends():
    """
    Structural: the lookup must come BEFORE the copy call and the generation
    call in the loop body, or the saving is imaginary.
    """
    import inspect

    from orchestrator.stages import generation_stage

    src = inspect.getsource(generation_stage.run_generation_stage)
    gate_at = src.index("brief_record(conn, item")
    store_at = src.index("store_pending_brief(")
    copy_at = src.index("write_copy(")
    assert gate_at < store_at < copy_at, (
        "the script gate must precede the copywriter and the generator; "
        "otherwise the expensive calls happen before anybody reads the script"
    )


# ---------------------------------------------------------------------------
# The pending brief must not freeze the queue behind it
# ---------------------------------------------------------------------------
#
# MEASURED, 2026-09-14. Item 37's brief was stored 2026-09-12 21:17 UTC and left
# undecided. `MAX_ITEMS_PER_TICK` is 1, so the loop `continue`ing past it still
# consumed the tick's only slot: ~70 consecutive generation ticks reported
# `awaiting_brief: [37]` and started nothing, the health check said "Healthy",
# and the six items queued behind it -- video and stills alike -- would never
# have rendered. Selection, not the loop body, is where an un-startable item has
# to be excluded; that is why `STATUS_UNDIRECTED` is kept out of
# `GENERATION_INPUT_STATUSES`, and a pending brief needed the same treatment.


@pytest.fixture()
def two_items(clean_b5_tables, db_conn):
    """A video planned first, a still planned after it."""
    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('brief-queue-test', 'Brief Queue', 'hobby', 'active') "
        "ON CONFLICT (slug) DO UPDATE SET status = 'active' RETURNING id"
    ).fetchone()[0]
    first = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, is_exploration, status, "
        "planned_for) VALUES (%s, 'video', false, 'planned', "
        "now() - interval '2 days') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    second = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, is_exploration, status, "
        "planned_for) VALUES (%s, 'image', false, 'planned', "
        "now() - interval '1 day') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    db_conn.commit()
    return {"asset_id": asset_id, "video": first, "image": second}


def test_a_gated_pending_brief_does_not_consume_the_tick(
    two_items, db_conn, monkeypatch
):
    """
    With `video` gated, the waiting video drops OUT of the claim and the still
    behind it is what the tick starts. Before this, at a limit of one, the
    video was claimed, skipped, and the still never generated.
    """
    from orchestrator.stages import generation_stage

    monkeypatch.setattr(generation_stage, "GATED_LANES", frozenset({"video"}))
    store_pending_brief(db_conn, two_items["video"], BRIEF)
    db_conn.commit()

    claimed = generation_stage._claimable_items(
        db_conn, two_items["asset_id"], limit=1
    )
    assert [c["id"] for c in claimed] == [two_items["image"]]


def test_an_ungated_pending_brief_is_still_claimable(
    two_items, db_conn, monkeypatch
):
    """
    Emptying `GATED_LANES` is how the operator unpauses a lane, and it has to
    apply to the briefs ALREADY stored -- otherwise the unpause silently does
    not reach the queued items, which is exactly what happened on 2026-09-12.
    The video is oldest, so it is what the tick claims.
    """
    from orchestrator.stages import generation_stage

    monkeypatch.setattr(generation_stage, "GATED_LANES", frozenset())
    store_pending_brief(db_conn, two_items["video"], BRIEF)
    db_conn.commit()

    claimed = generation_stage._claimable_items(
        db_conn, two_items["asset_id"], limit=1
    )
    assert [c["id"] for c in claimed] == [two_items["video"]]


def test_an_approved_brief_is_claimable_on_a_gated_lane(
    two_items, db_conn, monkeypatch
):
    """The exclusion keys on `decision IS NULL`, not on the brief existing."""
    from orchestrator.stages import generation_stage

    monkeypatch.setattr(generation_stage, "GATED_LANES", frozenset({"video"}))
    store_pending_brief(db_conn, two_items["video"], BRIEF)
    record_decision(
        db_conn, two_items["video"], decision=APPROVED, author="operator"
    )
    db_conn.commit()

    claimed = generation_stage._claimable_items(
        db_conn, two_items["asset_id"], limit=1
    )
    assert [c["id"] for c in claimed] == [two_items["video"]]


def test_a_rejected_brief_is_claimable_so_the_loop_can_decline_it(
    two_items, db_conn, monkeypatch
):
    """
    A REJECTED brief must still be claimed: the loop body is what writes
    `declined` on the item, and excluding it here would leave it at 'planned'
    forever, re-examined by every tick -- the stall this fix exists to remove,
    reintroduced at the other end.
    """
    from orchestrator.stages import generation_stage

    monkeypatch.setattr(generation_stage, "GATED_LANES", frozenset({"video"}))
    store_pending_brief(db_conn, two_items["video"], BRIEF)
    record_decision(
        db_conn,
        two_items["video"],
        decision=REJECTED,
        author="operator",
        notes="casino table again",
    )
    db_conn.commit()

    claimed = generation_stage._claimable_items(
        db_conn, two_items["asset_id"], limit=1
    )
    assert [c["id"] for c in claimed] == [two_items["video"]]


def test_health_only_reports_an_undecided_brief_on_a_GATED_lane(
    two_items, db_conn, monkeypatch
):
    """
    The health check has to agree with `_claimable_items` about what is
    blocked, and the first LIVE run of it proved they disagreed: with video
    ungated, item 37's undecided brief no longer stopped anything -- the stage
    claims it and renders the stored script -- yet the check paged "a post that
    will not be generated". A monitor that pages about work already in flight
    is how a real page stops being read.
    """
    import ops.health as health

    store_pending_brief(db_conn, two_items["video"], BRIEF)
    # Backdate past the threshold; the check only looks at briefs left waiting.
    db_conn.execute(
        "UPDATE content_briefs SET requested_at = now() - make_interval(hours => %s) "
        "WHERE content_item_id = %s",
        (health.BRIEF_UNDECIDED_HOURS + 1, two_items["video"]),
    )
    db_conn.commit()

    monkeypatch.setattr("ops.brief_gate.GATED_LANES", frozenset())
    assert health._undecided_briefs(db_conn) == []

    monkeypatch.setattr("ops.brief_gate.GATED_LANES", frozenset({"video"}))
    findings = health._undecided_briefs(db_conn)
    assert [f.kind for f in findings] == ["brief.undecided"]
    assert two_items["video"] in findings[0].detail["content_item_ids"]


# ---------------------------------------------------------------------------
# PAUSED_LANES -- "image only for now", the cheap way
# ---------------------------------------------------------------------------
#
# Operator directive 2026-09-14, after Higgsfield hit the credit reserve floor
# mid-video: "please move to image only posts for now". A five-clip video is 50
# credits; a still is 2.


def test_a_paused_lane_is_never_started_and_does_not_eat_the_tick(
    two_items, db_conn, monkeypatch
):
    """
    The video is oldest, so before this it was what the tick claimed. Paused,
    it drops out entirely and the still behind it is the work that runs.
    """
    from orchestrator.stages import generation_stage

    monkeypatch.setattr(generation_stage, "PAUSED_LANES", frozenset({"video"}))
    claimed = generation_stage._claimable_items(
        db_conn, two_items["asset_id"], limit=1
    )
    assert [c["id"] for c in claimed] == [two_items["image"]]


def test_pausing_a_lane_costs_nothing_because_no_brief_is_written(
    two_items, db_conn, monkeypatch
):
    """
    The DIFFERENCE from `GATED_LANES`, and the whole reason it is a separate
    set. A gated lane pays for an art-direction call to produce the script that
    then waits; a paused lane never touches the item. Asserted as the absence
    of a `content_briefs` row, which is what an art-direction call would leave.
    """
    from orchestrator.stages import generation_stage

    monkeypatch.setattr(generation_stage, "PAUSED_LANES", frozenset({"video"}))
    generation_stage._claimable_items(db_conn, two_items["asset_id"], limit=5)
    assert brief_record(db_conn, two_items["video"]) is None


def test_an_empty_paused_set_pauses_nothing(two_items, db_conn, monkeypatch):
    """Reopening the lane is emptying the set; the video is claimable again."""
    from orchestrator.stages import generation_stage

    monkeypatch.setattr(generation_stage, "PAUSED_LANES", frozenset())
    monkeypatch.setattr(generation_stage, "PAUSED_ASSET_LANES", {})
    claimed = generation_stage._claimable_items(
        db_conn, two_items["asset_id"], limit=1
    )
    assert [c["id"] for c in claimed] == [two_items["video"]]


def test_a_per_asset_pause_reaches_only_that_asset(two_items, db_conn, monkeypatch):
    """
    Operator 2026-10-02: pause Gin Rummy Super's video, not every asset's.
    The paused asset's video drops out; any other asset id is untouched.
    """
    from orchestrator.stages import generation_stage

    asset_id = two_items["asset_id"]
    monkeypatch.setattr(generation_stage, "PAUSED_LANES", frozenset())
    monkeypatch.setattr(
        generation_stage, "PAUSED_ASSET_LANES", {asset_id: frozenset({"video"})}
    )
    claimed = generation_stage._claimable_items(db_conn, asset_id, limit=1)
    assert [c["id"] for c in claimed] == [two_items["image"]]

    monkeypatch.setattr(
        generation_stage, "PAUSED_ASSET_LANES", {asset_id + 1: frozenset({"video"})}
    )
    claimed = generation_stage._claimable_items(db_conn, asset_id, limit=1)
    assert [c["id"] for c in claimed] == [two_items["video"]]


def test_a_paused_lane_still_finishes_clips_already_paid_for(
    two_items, db_conn, monkeypatch
):
    """
    Pausing gates STARTING, never finishing. Items 37 and 38 held three
    rendered Kling clips between them when the lane was paused, and abandoning
    those would throw away credits already spent. `pending_variants` is the
    resume pass's input and must not consult the pause at all.
    """
    from generation.pipeline import pending_variants
    from orchestrator.stages import generation_stage

    monkeypatch.setattr(generation_stage, "PAUSED_LANES", frozenset({"video"}))
    variant_id = db_conn.execute(
        "INSERT INTO content_variants (content_item_id, label) "
        "VALUES (%s, 'v1') RETURNING id",
        (two_items["video"],),
    ).fetchone()[0]
    db_conn.execute(
        "INSERT INTO generation_jobs (variant_id, provider, model, "
        "request_json, status) VALUES (%s, 'higgsfield', 'kling3_0_turbo', "
        "'{}'::jsonb, 'running')",
        (variant_id,),
    )
    db_conn.commit()

    assert variant_id in pending_variants(db_conn, two_items["asset_id"])
