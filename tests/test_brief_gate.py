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
