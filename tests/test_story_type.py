"""
story_type, the seventh categorical attribute (migration 038).

What this file pins, in the order a reel meets it:

  * the schema: a writer that never heard of the column gets `unspecified`;
  * the calendar: story types land on video slots only, `none` on stills;
  * the generation lanes: a lane that cannot build the shape resets it to
    `unspecified` and says so, so the loop never scores a shape nobody built;
  * the prompts: the Art Director and the copywriter are told a real type and
    never a non-level;
  * the learning loop: non-levels are not beliefs, in the fold or the bandit.

The allocator's balance and the audit's video-only pairs are measured in
tests/test_calendar_allocator.py and tests/test_correlation_audit.py.
"""

from __future__ import annotations

import datetime as dt

import pytest

from agents.hypotheses import ChannelVocabulary
from config.story_types import NON_LEVELS, NOT_A_VIDEO, STORY_TYPES, UNSPECIFIED
from generation import compliance
from generation.art_direction import ItemDirection, build_direction_prompt
from generation.copy import build_copy_prompt
from learning import posteriors as posteriors_module
from learning.scoring import _attributes_of, _belief_attributes
from orchestrator.stages import generation_stage
from ops.submit import AttributesIncomplete, _require_attributes
from strategy.allocator import build_week_calendar
from strategy.correlation import CATEGORICAL_COLUMNS
from tests.seeded_strategy import VOCABULARY, seed_strategy_inputs

WEEK_START = dt.datetime(2026, 9, 7, tzinfo=dt.timezone.utc)

SIX = {
    "hook_type": "question",
    "format": "talking_head",
    "topic_cluster": "howto",
    "cta_type": "follow",
    "length_bucket": "short",
    "time_block": "morning",
}


# ---------------------------------------------------------------------------
# The schema
# ---------------------------------------------------------------------------


def test_a_writer_that_never_heard_of_the_column_records_unspecified(clean_b5_tables):
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    item = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'video', 'planned') RETURNING id",
        (seed.asset_id,),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO content_attributes (content_item_id, hook_type, format, "
        " topic_cluster, cta_type, length_bucket, time_block) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (item, *SIX.values()),
    )
    stored = conn.execute(
        "SELECT story_type FROM content_attributes WHERE content_item_id = %s", (item,)
    ).fetchone()[0]
    assert stored == UNSPECIFIED


def test_a_blank_story_type_is_refused_by_the_schema(clean_b5_tables):
    import psycopg

    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    item = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'video', 'planned') RETURNING id",
        (seed.asset_id,),
    ).fetchone()[0]
    with pytest.raises(psycopg.errors.CheckViolation):
        with conn.transaction():
            conn.execute(
                "INSERT INTO content_attributes (content_item_id, hook_type, format, "
                " topic_cluster, cta_type, length_bucket, time_block, story_type) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, '  ')",
                (item, *SIX.values()),
            )


# ---------------------------------------------------------------------------
# The calendar
# ---------------------------------------------------------------------------


def test_a_built_week_writes_story_types_on_video_and_none_on_stills(clean_b5_tables):
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    week = build_week_calendar(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        tactic_id=None,
        week_start=WEEK_START,
        slots=14,
        vocabulary=ChannelVocabulary.model_validate(VOCABULARY),
        floor=0.20,
    )
    rows = conn.execute(
        "SELECT ci.kind, ca.story_type FROM content_items ci "
        "  JOIN content_attributes ca ON ca.content_item_id = ci.id "
        " WHERE ci.id = ANY(%s)",
        (list(week.content_item_ids),),
    ).fetchall()
    assert len(rows) == 14
    kinds = {kind for kind, _ in rows}
    assert kinds == {"image", "video"}, "the fixture must exercise both lanes"
    for kind, story in rows:
        if kind == "video":
            assert story in STORY_TYPES
        else:
            assert story == NOT_A_VIDEO


# ---------------------------------------------------------------------------
# The lanes that cannot build it
# ---------------------------------------------------------------------------


def _video_item(conn, asset_id, story_type):
    item = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'video', 'planned') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO content_attributes (content_item_id, hook_type, format, "
        " topic_cluster, cta_type, length_bucket, time_block, story_type) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        (item, *SIX.values(), story_type),
    )
    return int(item)


def test_a_lane_that_cannot_build_the_shape_resets_it_and_says_which(clean_b5_tables):
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    item = _video_item(conn, seed.asset_id, "listicle")

    generation_stage._story_type_not_built(conn, {"id": item}, lane="cut")

    assert conn.execute(
        "SELECT story_type FROM content_attributes WHERE content_item_id = %s", (item,)
    ).fetchone()[0] == UNSPECIFIED
    event = conn.execute(
        "SELECT detail FROM events WHERE category = 'generation.story_type_not_built' "
        " ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert event is not None
    assert event[0]["planned_story_type"] == "listicle"
    assert event[0]["lane"] == "cut"


def test_a_non_level_is_left_alone_and_logs_nothing(clean_b5_tables):
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    item = _video_item(conn, seed.asset_id, UNSPECIFIED)
    generation_stage._story_type_not_built(conn, {"id": item}, lane="motion")
    assert conn.execute(
        "SELECT count(*) FROM events WHERE category = 'generation.story_type_not_built'"
    ).fetchone()[0] == 0


def test_the_reset_runs_before_every_lane_that_skips_the_art_director():
    """The cut, motion and treated lanes each call it before building."""
    import inspect

    source = inspect.getsource(generation_stage.run_generation_stage)
    for lane, builder in (
        ("cut", "_build_cut_item("),
        ("motion", "_build_motion_item("),
        ("treated", "_build_treated_item("),
    ):
        call = f'_story_type_not_built(conn, item, lane="{lane}")'
        assert call in source, lane
        assert source.index(call) < source.index(builder, source.index(call)), lane


# ---------------------------------------------------------------------------
# The prompts
# ---------------------------------------------------------------------------


def _direction(story_type):
    return ItemDirection(
        content_item_id=42,
        asset_id=6,
        asset_slug="ginrummysuper",
        platform="instagram",
        kind="video",
        is_exploration=False,
        format="reel",
        topic_cluster="rules_education",
        hook_type="question",
        cta_type="comment_prompt",
        length_bucket="short",
        tactic_description="a two-layer caption template",
        tactic_mechanism="hook line then one supporting sentence",
        visual_tactic="one hero object",
        layout_tactic="headline upper third",
        visual_constraints="no money iconography",
        must_never_imply=("that GRS is a casino",),
        may_lean_on=("skill",),
        blocked_terms=("casino",),
        story_type=story_type,
    )


def test_the_art_director_is_told_a_real_story_type():
    prompt = build_direction_prompt(_direction("before_after"))
    assert "- story type: before_after" in prompt
    assert "section G" in prompt


@pytest.mark.parametrize("value", [None, *sorted(NON_LEVELS)])
def test_the_art_director_is_never_told_a_non_level(value):
    assert "story type:" not in build_direction_prompt(_direction(value))


def test_the_copywriter_is_told_a_real_story_type_and_not_a_non_level():
    rules = compliance.load_compliance_rules("ginrummysuper", refresh=True)
    told = build_copy_prompt(
        rules, platform="instagram", occasion_brief="A brief.", story_type="qa"
    )
    assert "Assigned story type: qa." in told
    for value in (None, *NON_LEVELS):
        silent = build_copy_prompt(
            rules, platform="instagram", occasion_brief="A brief.", story_type=value
        )
        assert "Assigned story type" not in silent


# ---------------------------------------------------------------------------
# The learning loop
# ---------------------------------------------------------------------------


def test_non_levels_are_not_beliefs():
    values = tuple(SIX.values())
    for non_level in NON_LEVELS:
        pairs = _belief_attributes((*values, non_level))
        assert [column for column, _ in pairs] == list(CATEGORICAL_COLUMNS[:6])
    pairs = _belief_attributes((*values, "app_demo"))
    assert ("story_type", "app_demo") in pairs


def test_the_scored_attributes_select_names_every_categorical_column_in_order():
    """The trap: a hand-written six-column SELECT zipped silently drops the seventh."""

    class Recorder:
        sql = ""

        def execute(self, sql, params):
            Recorder.sql = sql
            return self

        def fetchone(self):
            return None

    _attributes_of(Recorder(), 1)
    selected = Recorder.sql.split("FROM", 1)[0].removeprefix("SELECT")
    assert [part.strip().removeprefix("a.") for part in selected.split(",")] == list(
        CATEGORICAL_COLUMNS
    )


def test_the_bandit_scores_a_still_on_its_six_columns(monkeypatch):
    found = {(column, value): 5 for column, value in SIX.items()}

    def fake_read(conn, *, scope, attribute, value, asset_id):
        n = found.get((attribute, value))
        return None if n is None else type("Record", (), {"n_obs": n})()

    monkeypatch.setattr(posteriors_module, "read_posterior", fake_read)
    bandit = posteriors_module.ConfidenceBandit(object(), scope="asset", asset_id=1)
    assert bandit({**SIX, "story_type": NOT_A_VIDEO}) == 5.0
    # A real type with no belief yet is the least confident: it explores first.
    assert bandit({**SIX, "story_type": "listicle"}) == 0.0


# ---------------------------------------------------------------------------
# Hand-written posts
# ---------------------------------------------------------------------------


def test_a_hand_written_post_may_omit_the_story_type():
    assert "story_type" not in _require_attributes(dict(SIX))


def test_a_hand_written_story_type_must_be_known():
    assert _require_attributes({**SIX, "story_type": "qa"})["story_type"] == "qa"
    with pytest.raises(AttributesIncomplete, match="not a known story type"):
        _require_attributes({**SIX, "story_type": "unboxing"})


# ---------------------------------------------------------------------------
# The audit, on a calendar with no story-typed videos
# ---------------------------------------------------------------------------


def test_an_image_only_calendar_passes_with_story_pairs_not_applicable(clean_b5_tables):
    from strategy.correlation import NOT_APPLICABLE, audit_calendar_correlation
    from tests.test_correlation_audit import _write_quarter

    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    images = ChannelVocabulary.model_validate(
        {**VOCABULARY, "format_lanes": {f: "image" for f in VOCABULARY["format"]}}
    )
    _write_quarter(conn, seed, slots=10, weeks=13, vocab=images)
    from tests.test_correlation_audit import QUARTER_START

    audit = audit_calendar_correlation(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        vocabulary=images,
        start=QUARTER_START,
        end=QUARTER_START + dt.timedelta(weeks=13),
        ceiling=0.3,
    )
    story = [p for p in audit.pairs if "story_type" in p.pair]
    assert len(story) == 6
    assert all(p.unmeasurable == NOT_APPLICABLE for p in story)
    assert audit.passed, audit.describe()
