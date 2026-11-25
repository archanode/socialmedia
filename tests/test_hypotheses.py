"""
REQ-011's gate, tested as a gate: narrative cannot become a strategy object.

What these tests are actually defending
----------------------------------------
The requirement's wording is "fails schema validation ... rather than failing
review". That is a claim about WHERE the refusal happens, and the only way to
test it is to try to CONSTRUCT the bad object and watch the construction fail --
not to build one and then assert a checker rejects it. Every test below calls
`model_validate` on a payload shaped exactly like something a model could
plausibly return, and asserts the payload never becomes an object at all.

The three narrative-only shapes are tested separately on purpose. A model asked
for hypotheses and having none to offer has three ways to say so -- an empty
list, an omitted key, and a sentence -- and they fail through three different
Pydantic mechanisms (`min_length`, `missing`, `list_type`). One test covering
"the empty case" would leave two live.

Why `narrative` exists as a field at all
------------------------------------------
`StrategyOutput` carries an optional `narrative`, and it is here so that the
rejection in `test_a_strategy_that_is_only_narrative_...` is attributable to the
MISSING HYPOTHESIS rather than to `extra="forbid"` tripping over an unexpected
key. Without it, the narrative-only payload would be refused for having a field
nobody declared -- a true refusal for the wrong reason, and one that would keep
passing if `min_length=1` were deleted tomorrow. Each of those tests asserts on
the error's field location, so a rejection that moved to a different cause would
turn the test red.
"""

from __future__ import annotations

import json
import math
import pathlib
import re
import typing

import pytest
from pydantic import ValidationError

from agents.hypotheses import (
    KPI_VOCABULARY,
    AgentRole,
    ChannelVocabulary,
    CritiqueVerdict,
    Hypothesis,
    StrategyOutput,
    TacticOutput,
    TargetKPI,
)
from config import settings
from config.story_types import STORY_TYPES

MIGRATION = (
    settings.REPO_ROOT / "db" / "migrations" / "002_full_schema.sql"
)


def valid_hypothesis(**overrides) -> dict:
    payload = {
        "claim": "Question hooks lift the median post above its channel baseline.",
        "target_kpi": "percentile_rank",
        "predicted_direction": "increase",
        "threshold": 0.60,
        "evaluation_window_days": 30,
        "baseline_ref": "channel:tiktok:trailing-90d",
    }
    payload.update(overrides)
    return payload


def valid_strategy(**overrides) -> dict:
    payload = {
        "constraints": {"posts_per_week": 5, "primary_platform": "tiktok"},
        "hypotheses": [valid_hypothesis()],
    }
    payload.update(overrides)
    return payload


def valid_tactic(**overrides) -> dict:
    payload = {
        "owner_agent": "copywriter",
        "target_kpi": "percentile_rank",
        "mechanism": "Open every caption with a question naming the reader's problem.",
        "eval_window_days": 30,
    }
    payload.update(overrides)
    return payload


def valid_vocabulary(**overrides) -> dict:
    payload = {
        "hook_type": ["question", "statement", "stat"],
        "format": ["talking_head", "b_roll"],
        "topic_cluster": ["howto", "behind_the_scenes"],
        "cta_type": ["follow", "comment"],
        "length_bucket": ["short", "medium"],
        "time_block": ["morning", "evening"],
        # Two formats, two DIFFERENT lanes. A helper where both were "video"
        # would let `columns()` and the allocator's derivation pass while
        # collapsed to a constant -- the shape of the defect this field exists
        # to stop.
        "format_lanes": {"talking_head": "video", "b_roll": "image"},
    }
    payload.update(overrides)
    return payload


def valid_verdict(**overrides) -> dict:
    payload = {"agent_role": "growth_analytics", "approves": True, "conflicts": []}
    payload.update(overrides)
    return payload


def error_locations(exc: ValidationError) -> set[tuple]:
    return {tuple(e["loc"]) for e in exc.errors(include_url=False)}


# ---------------------------------------------------------------------------
# Criterion 2: the three narrative-only shapes
# ---------------------------------------------------------------------------


def test_a_strategy_that_is_only_narrative_with_an_empty_list_is_rejected():
    payload = valid_strategy(
        hypotheses=[],
        narrative=(
            "This quarter we will double down on authentic storytelling, lean "
            "into the community, and build a distinctive brand voice that "
            "resonates with our audience across every surface."
        ),
    )
    with pytest.raises(ValidationError) as caught:
        StrategyOutput.model_validate(payload)
    # Attributable to the hypotheses field, not to an unexpected key.
    assert ("hypotheses",) in error_locations(caught.value)


def test_a_strategy_omitting_hypotheses_entirely_is_rejected():
    payload = valid_strategy()
    del payload["hypotheses"]
    payload["narrative"] = "We will win by being remarkable and consistent."
    with pytest.raises(ValidationError) as caught:
        StrategyOutput.model_validate(payload)
    errors = caught.value.errors(include_url=False)
    assert any(
        e["loc"] == ("hypotheses",) and e["type"] == "missing" for e in errors
    ), errors


def test_a_strategy_whose_hypotheses_are_prose_is_rejected():
    payload = valid_strategy(
        hypotheses="We believe question hooks will perform better than statements."
    )
    with pytest.raises(ValidationError) as caught:
        StrategyOutput.model_validate(payload)
    errors = caught.value.errors(include_url=False)
    assert any(
        e["loc"] == ("hypotheses",) and e["type"] == "list_type" for e in errors
    ), errors


def test_a_strategy_with_empty_constraints_is_rejected():
    # Constraints are the BINDING half the cascade propagates. An empty dict is
    # a strategy that constrains nothing, which is narrative wearing a schema.
    with pytest.raises(ValidationError) as caught:
        StrategyOutput.model_validate(valid_strategy(constraints={}))
    assert ("constraints",) in error_locations(caught.value)


# ---------------------------------------------------------------------------
# The closed KPI vocabulary
# ---------------------------------------------------------------------------


def test_the_kpi_vocabulary_has_exactly_one_spelling():
    # Derived from the Literal, never restated. If the two ever disagree, the
    # vocabulary is not closed -- it is two vocabularies with the same name.
    assert KPI_VOCABULARY == typing.get_args(TargetKPI)
    assert KPI_VOCABULARY == (
        "percentile_rank",
        "composite_score",
        "breakout_rate",
    )


def test_every_kpi_in_the_vocabulary_is_grounded_in_a_measured_column():
    """
    The vocabulary is 'already-measured' or it is unfalsifiable by omission.

    `percentile_rank` and `composite_score` are `post_scores` columns verbatim.
    `breakout_rate` is the POPULATION metric REQ-020 names, whose per-post
    ingredient is the `breakout` boolean column -- so the column checked here is
    `breakout`, and the difference is the reason this test names it explicitly
    rather than looping over the vocabulary blindly.
    """
    sql = MIGRATION.read_text(encoding="utf-8")
    start = sql.index("CREATE TABLE IF NOT EXISTS post_scores")
    body = sql[start : sql.index(");", start)]
    for column in ("percentile_rank", "composite_score", "breakout"):
        assert column in body, f"{column} is not a post_scores column"


@pytest.mark.parametrize(
    "invented",
    ["engagement_rate", "reach", "followers", "virality", "PERCENTILE_RANK", ""],
)
def test_a_kpi_outside_the_vocabulary_is_rejected(invented):
    with pytest.raises(ValidationError) as caught:
        Hypothesis.model_validate(valid_hypothesis(target_kpi=invented))
    assert ("target_kpi",) in error_locations(caught.value)


def test_a_tactic_kpi_outside_the_vocabulary_is_rejected():
    with pytest.raises(ValidationError) as caught:
        TacticOutput.model_validate(valid_tactic(target_kpi="engagement_rate"))
    assert ("target_kpi",) in error_locations(caught.value)


# ---------------------------------------------------------------------------
# The threshold: a number that means something, for every KPI
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kpi", KPI_VOCABULARY)
@pytest.mark.parametrize("threshold", [-0.0001, -1.0, 1.0001, 42.0, -999999.0])
def test_an_out_of_range_threshold_is_rejected_for_every_kpi(kpi, threshold):
    with pytest.raises(ValidationError) as caught:
        Hypothesis.model_validate(
            valid_hypothesis(target_kpi=kpi, threshold=threshold)
        )
    message = str(caught.value)
    assert kpi in message, message
    assert str(threshold) in message or repr(threshold) in message, message


@pytest.mark.parametrize("kpi", KPI_VOCABULARY)
@pytest.mark.parametrize(
    "threshold", [float("nan"), float("inf"), float("-inf")]
)
def test_a_non_finite_threshold_is_rejected_for_every_kpi(kpi, threshold):
    with pytest.raises(ValidationError) as caught:
        Hypothesis.model_validate(
            valid_hypothesis(target_kpi=kpi, threshold=threshold)
        )
    assert kpi in str(caught.value)


@pytest.mark.parametrize("kpi", KPI_VOCABULARY)
@pytest.mark.parametrize(
    "threshold", [float("nan"), float("inf"), float("-inf")]
)
def test_the_non_finite_refusal_is_explicit_and_not_incidental(kpi, threshold):
    """
    Added because a mutation SURVIVED.

    Disabling `if not math.isfinite(...)` and leaving the range check alone
    left the whole file green: `0.0 <= nan <= 1.0` is False, so the range
    check happens to reject nan too. That makes the explicit check look like
    dead code -- and the next person to "simplify" the range check into the
    equally-readable `if threshold < low or threshold > high` ships a gate
    that accepts nan, because nan compares False against both bounds. That
    exact pair of mutations, applied together, was verified red.

    So this test pins the refusal to its OWN message rather than to the fact
    that something raised. Deleting `isfinite` now turns a test red on its own,
    without depending on a second mutation to expose it.
    """
    with pytest.raises(ValidationError) as caught:
        Hypothesis.model_validate(
            valid_hypothesis(target_kpi=kpi, threshold=threshold)
        )
    assert "not a finite number" in str(caught.value), str(caught.value)


def test_every_kpi_in_the_vocabulary_has_a_named_measurement_site():
    """
    Added because a mutation nearly survived the test that should have caught it.

    Widening the Literal with an invented fourth KPI turned
    `test_the_kpi_vocabulary_has_exactly_one_spelling` red -- but
    `test_every_kpi_in_the_vocabulary_is_grounded_in_a_measured_column` stayed
    green, because it loops over three column names it hardcodes rather than
    over the vocabulary. It therefore proves the three known KPIs are grounded
    and proves nothing at all about a fourth.

    This test derives its work from `KPI_VOCABULARY`, so a KPI added to the
    Literal without a stated measurement site fails HERE, on the property that
    actually matters: a KPI nobody measures is unfalsifiable by omission.
    """
    from agents.hypotheses import KPI_MEASUREMENT_SITES

    assert set(KPI_MEASUREMENT_SITES) == set(KPI_VOCABULARY)
    sql = MIGRATION.read_text(encoding="utf-8")
    start = sql.index("CREATE TABLE IF NOT EXISTS post_scores")
    body = sql[start : sql.index(");", start)]
    for kpi, column in KPI_MEASUREMENT_SITES.items():
        assert column in body, (
            f"{kpi} claims to be measured at post_scores.{column}, which is "
            f"not a column of that table"
        )


@pytest.mark.parametrize("kpi", KPI_VOCABULARY)
@pytest.mark.parametrize("threshold", [0.0, 0.5, 1.0])
def test_an_in_range_threshold_is_accepted_for_every_kpi(kpi, threshold):
    model = Hypothesis.model_validate(
        valid_hypothesis(target_kpi=kpi, threshold=threshold)
    )
    assert model.threshold == threshold
    assert math.isfinite(model.threshold)


# ---------------------------------------------------------------------------
# The window, the direction, and the closed shape
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("days", [0, -1, -30, 181, 365])
def test_an_out_of_band_evaluation_window_is_rejected(days):
    with pytest.raises(ValidationError) as caught:
        Hypothesis.model_validate(valid_hypothesis(evaluation_window_days=days))
    assert ("evaluation_window_days",) in error_locations(caught.value)


def test_a_hypothesis_without_a_predicted_direction_is_rejected():
    payload = valid_hypothesis()
    del payload["predicted_direction"]
    with pytest.raises(ValidationError) as caught:
        Hypothesis.model_validate(payload)
    assert ("predicted_direction",) in error_locations(caught.value)


@pytest.mark.parametrize("direction", ["up", "down", "flat", "", "INCREASE"])
def test_an_unrecognised_direction_is_rejected(direction):
    with pytest.raises(ValidationError) as caught:
        Hypothesis.model_validate(valid_hypothesis(predicted_direction=direction))
    assert ("predicted_direction",) in error_locations(caught.value)


@pytest.mark.parametrize("claim", ["too short", "", "x" * 281])
def test_a_claim_outside_its_length_band_is_rejected(claim):
    with pytest.raises(ValidationError) as caught:
        Hypothesis.model_validate(valid_hypothesis(claim=claim))
    assert ("claim",) in error_locations(caught.value)


def test_a_hypothesis_without_a_baseline_reference_is_rejected():
    with pytest.raises(ValidationError) as caught:
        Hypothesis.model_validate(valid_hypothesis(baseline_ref=""))
    assert ("baseline_ref",) in error_locations(caught.value)


@pytest.mark.parametrize(
    "model, payload",
    [
        (Hypothesis, valid_hypothesis()),
        (StrategyOutput, valid_strategy()),
        (TacticOutput, valid_tactic()),
        (CritiqueVerdict, valid_verdict()),
        (ChannelVocabulary, valid_vocabulary()),
    ],
)
def test_every_model_forbids_an_invented_field(model, payload):
    with pytest.raises(ValidationError):
        model.model_validate({**payload, "confidence_vibes": "high"})


# ---------------------------------------------------------------------------
# The happy path, and the exact JSON the strategies row stores
# ---------------------------------------------------------------------------


def test_a_fully_specified_hypothesis_validates():
    model = Hypothesis.model_validate(valid_hypothesis())
    assert model.target_kpi == "percentile_rank"
    assert model.predicted_direction == "increase"
    assert model.evaluation_window_days == 30


def test_a_strategy_round_trips_into_the_shape_hypotheses_json_stores():
    model = StrategyOutput.model_validate(valid_strategy())
    stored = json.loads(model.model_dump_json())["hypotheses"]
    assert stored == [
        {
            "claim": (
                "Question hooks lift the median post above its channel baseline."
            ),
            "target_kpi": "percentile_rank",
            "predicted_direction": "increase",
            "threshold": 0.60,
            "evaluation_window_days": 30,
            "baseline_ref": "channel:tiktok:trailing-90d",
        }
    ]
    # And the list survives a JSONB-shaped round trip unchanged, because that is
    # what `strategies.hypotheses_json` will actually hold.
    assert json.loads(json.dumps(stored)) == stored


# ---------------------------------------------------------------------------
# TacticOutput
# ---------------------------------------------------------------------------


def test_a_tactic_without_a_target_kpi_is_rejected():
    payload = valid_tactic()
    del payload["target_kpi"]
    with pytest.raises(ValidationError) as caught:
        TacticOutput.model_validate(payload)
    assert ("target_kpi",) in error_locations(caught.value)


@pytest.mark.parametrize(
    "field", ["owner_agent", "mechanism", "eval_window_days"]
)
def test_a_tactic_missing_a_required_field_is_rejected(field):
    payload = valid_tactic()
    del payload[field]
    with pytest.raises(ValidationError) as caught:
        TacticOutput.model_validate(payload)
    assert (field,) in error_locations(caught.value)


def test_a_tactic_owned_by_an_unknown_agent_is_rejected():
    with pytest.raises(ValidationError) as caught:
        TacticOutput.model_validate(valid_tactic(owner_agent="ghostwriter"))
    assert ("owner_agent",) in error_locations(caught.value)


def test_a_valid_tactic_maps_onto_the_tactics_columns():
    model = TacticOutput.model_validate(valid_tactic())
    dumped = model.model_dump()
    # Every field must have a home in the tactics table (002_full_schema.sql).
    sql = MIGRATION.read_text(encoding="utf-8")
    start = sql.index("CREATE TABLE IF NOT EXISTS tactics")
    body = sql[start : sql.index(");", start)]
    for field in dumped:
        assert field in body, f"TacticOutput.{field} has no tactics column"


# ---------------------------------------------------------------------------
# ChannelVocabulary -- the allocator must never invent a vocabulary
# ---------------------------------------------------------------------------


ATTRIBUTE_COLUMNS = (
    "hook_type",
    "format",
    "topic_cluster",
    "cta_type",
    "length_bucket",
    "time_block",
    "story_type",
)

#: Migration 038 added `story_type`; the other six are in the CREATE TABLE.
STORY_TYPE_MIGRATION = MIGRATION.parent / "038_content_attributes_story_type.sql"


@pytest.mark.parametrize("column", ATTRIBUTE_COLUMNS)
def test_an_empty_value_list_for_any_attribute_is_rejected(column):
    with pytest.raises(ValidationError) as caught:
        ChannelVocabulary.model_validate(valid_vocabulary(**{column: []}))
    assert (column,) in error_locations(caught.value)


@pytest.mark.parametrize(
    "column", [c for c in ATTRIBUTE_COLUMNS if c != "story_type"]
)
def test_every_attribute_column_is_required(column):
    # story_type is the one optional column (it defaults to every type, so
    # strategies stored before 038 still validate); pinned in
    # test_the_vocabulary_exposes_its_columns_as_a_mapping.
    payload = valid_vocabulary()
    del payload[column]
    with pytest.raises(ValidationError) as caught:
        ChannelVocabulary.model_validate(payload)
    assert (column,) in error_locations(caught.value)


@pytest.mark.parametrize("column", ATTRIBUTE_COLUMNS)
def test_a_blank_vocabulary_value_is_rejected(column):
    with pytest.raises(ValidationError):
        ChannelVocabulary.model_validate(valid_vocabulary(**{column: ["   "]}))


def test_the_vocabulary_columns_are_exactly_the_categorical_attribute_columns():
    vocabulary = ChannelVocabulary.model_validate(valid_vocabulary())
    # `model_dump()` carries every field; `columns()` carries the ATTRIBUTE
    # fields. They stopped being the same set when `format_lanes` was added --
    # it is metadata ABOUT the format vocabulary, not a seventh category to
    # decorrelate, and handing a Mapping to the pairwise design would be a
    # category whose "levels" are its keys.
    #
    # `time_block_hour` joined it on 2026-09-15 and is the same kind of thing:
    # metadata ABOUT the time_block vocabulary (what hour each of the agent's
    # own labels means), not an eighth category. This tripwire caught it --
    # the field was added without touching `_NON_COLUMN_FIELDS` and the
    # pairwise design raised `KeyError: 0` trying to index a Mapping's levels.
    # Widening this set is the RATIFICATION of that decision, not a way past
    # the alarm.
    #
    # `hook_family` / `topic_family` joined 2026-11-25 (family pooling): the
    # family each hook/topic label belongs to -- metadata about two vocabularies,
    # read by learning/families.py, never categories the design balances. Both
    # are in `_NON_COLUMN_FIELDS`; this widening ratifies that.
    assert tuple(vocabulary.columns()) == ATTRIBUTE_COLUMNS
    assert set(vocabulary.model_dump()) - set(ATTRIBUTE_COLUMNS) == {
        "format_lanes",
        "time_block_hour",
        "hook_family",
        "topic_family",
    }, (
        "a NEW field reached ChannelVocabulary without a decision about "
        "whether it is an attribute column; see columns() and _NON_COLUMN_FIELDS"
    )
    sql = MIGRATION.read_text(encoding="utf-8")
    start = sql.index("CREATE TABLE IF NOT EXISTS content_attributes")
    body = sql[start : sql.index(");", start)]
    for column in ATTRIBUTE_COLUMNS:
        if column == "story_type":
            assert "ADD COLUMN IF NOT EXISTS story_type" in STORY_TYPE_MIGRATION.read_text(
                encoding="utf-8"
            )
            continue
        assert column in body, f"{column} is not a content_attributes column"


def test_the_vocabulary_exposes_its_columns_as_a_mapping():
    vocabulary = ChannelVocabulary.model_validate(valid_vocabulary())
    columns = vocabulary.columns()
    assert set(columns) == set(ATTRIBUTE_COLUMNS)
    assert columns["hook_type"] == ("question", "statement", "stat")
    # Omitted by the payload, so every story type: the default old stored
    # strategies validate to.
    assert columns["story_type"] == STORY_TYPES
    assert "story_type" not in vocabulary.design_columns()


def test_story_type_may_narrow_the_known_types_but_never_add_one():
    narrowed = ChannelVocabulary.model_validate(
        {**valid_vocabulary(), "story_type": ["listicle", "qa"]}
    )
    assert narrowed.story_type == ("listicle", "qa")
    for bad in (["unboxing"], ["testimonial"], ["listicle", "listicle"], ["none"]):
        with pytest.raises(ValidationError):
            ChannelVocabulary.model_validate({**valid_vocabulary(), "story_type": bad})


def test_the_story_types_match_the_reels_guide_section_g():
    """`config/story_types.py` and reels.md G are one list in two places."""
    guide = (
        pathlib.Path(__file__).resolve().parent.parent
        / "config" / "assets" / "guides" / "_shared" / "reels.md"
    ).read_text(encoding="utf-8")
    section = guide[guide.index("## G. Story types") : guide.index("## H.")]
    offered = section[: section.index("deliberately NOT offered")]
    named = re.findall(r"^- \*\*([a-z_]+)\.\*\*", offered, flags=re.M)
    assert tuple(named) == STORY_TYPES


# ---------------------------------------------------------------------------
# CritiqueVerdict
# ---------------------------------------------------------------------------


def test_a_verdict_from_an_unknown_agent_is_rejected():
    with pytest.raises(ValidationError) as caught:
        CritiqueVerdict.model_validate(valid_verdict(agent_role="reviewer"))
    assert ("agent_role",) in error_locations(caught.value)


def test_a_verdict_without_an_approval_is_rejected():
    payload = valid_verdict()
    del payload["approves"]
    with pytest.raises(ValidationError) as caught:
        CritiqueVerdict.model_validate(payload)
    assert ("approves",) in error_locations(caught.value)


def test_a_verdict_cannot_carry_more_than_ten_conflicts():
    with pytest.raises(ValidationError) as caught:
        CritiqueVerdict.model_validate(
            valid_verdict(conflicts=[f"conflict {i}" for i in range(11)])
        )
    assert ("conflicts",) in error_locations(caught.value)


def test_a_verdict_defaults_to_no_conflicts():
    payload = valid_verdict()
    del payload["conflicts"]
    assert CritiqueVerdict.model_validate(payload).conflicts == ()


def test_the_agent_role_literal_covers_the_eight_standing_agents():
    # The roster imports THIS literal rather than restating the roles, so the
    # count is asserted here where the vocabulary is defined. EIGHT since
    # 2026-09-10, when the operator added the Designer (agents/roster.py, and
    # agents/TEAM.md maps all eight); this assertion said 7 until 2026-09-12 --
    # a stale count that outlived the role it forgot, exactly what it exists to
    # catch, and it had been red on main since the Designer landed.
    assert len(typing.get_args(AgentRole)) == 8


# ---------------------------------------------------------------------------
# Phase 6.1: the channel level's content-attribute predicate (REQ-011)
# ---------------------------------------------------------------------------
#
# Producer-side enforcement of the contract the promotion gate's
# `_attribute_predicate` (orchestrator/stages/learning_stage.py) already
# enforces on the way out. Criterion 1's wording -- "fails validation at the
# cascade rather than at the promotion gate" -- is a claim about WHERE the
# refusal happens, so these tests construct the bad payload and watch the
# construction fail, exactly like the REQ-011 tests above.

from agents.hypotheses import (  # noqa: E402 -- section-local, like the file's style
    CONTENT_ATTRIBUTE_COLUMNS,
    ChannelStrategyOutput,
    validate_content_attributes,
)


def valid_channel_strategy(**overrides) -> dict:
    payload = valid_strategy()
    payload["constraints"] = {
        "posts_per_week": 5,
        "primary_platform": "tiktok",
        "vocabulary": valid_vocabulary(),
        "content_attributes": {"hook_type": "question"},
    }
    payload.update(overrides)
    return payload


def test_the_predicate_columns_are_the_vocabulary_models_columns():
    """
    Derived, not restated: the six predicate columns are exactly
    `ChannelVocabulary`'s six attribute fields, which
    `tests/test_correlation_audit.py` in turn pins against
    `strategy.correlation.CATEGORICAL_COLUMNS` -- so all three spellings of
    the six names are transitively one spelling.
    """
    from strategy.correlation import CATEGORICAL_COLUMNS

    assert tuple(CONTENT_ATTRIBUTE_COLUMNS) == tuple(CATEGORICAL_COLUMNS)


def test_a_channel_strategy_without_a_predicate_is_rejected():
    payload = valid_channel_strategy()
    del payload["constraints"]["content_attributes"]
    with pytest.raises(ValidationError) as caught:
        ChannelStrategyOutput.model_validate(payload)
    assert "content_attributes" in str(caught.value)


def test_an_empty_or_non_object_predicate_is_rejected():
    for bad in ({}, [], "hook_type=question", 3):
        payload = valid_channel_strategy()
        payload["constraints"]["content_attributes"] = bad
        with pytest.raises(ValidationError):
            ChannelStrategyOutput.model_validate(payload)


def test_a_predicate_naming_an_unknown_column_is_rejected_by_name():
    payload = valid_channel_strategy()
    payload["constraints"]["content_attributes"] = {"vibe": "good"}
    with pytest.raises(ValidationError) as caught:
        ChannelStrategyOutput.model_validate(payload)
    assert "vibe" in str(caught.value)


def test_a_predicate_value_outside_the_declared_vocabulary_is_rejected():
    """
    Pitfall 3 / decision D4, closed at the one place holding both objects:
    a syntactically valid predicate the allocator could never match would
    produce an always-empty holdout that reads as "nothing matured yet".
    """
    payload = valid_channel_strategy()
    payload["constraints"]["content_attributes"] = {"hook_type": "curiosity_gap"}
    with pytest.raises(ValidationError) as caught:
        ChannelStrategyOutput.model_validate(payload)
    assert "curiosity_gap" in str(caught.value)


def test_a_valid_predicate_survives_and_a_partial_key_conjunction_is_enough():
    output = ChannelStrategyOutput.model_validate(valid_channel_strategy())
    assert output.constraints["content_attributes"] == {"hook_type": "question"}

    two = valid_channel_strategy()
    two["constraints"]["content_attributes"] = {
        "hook_type": "question",
        "format": "talking_head",
    }
    assert ChannelStrategyOutput.model_validate(two)


def test_the_base_strategy_output_still_accepts_predicate_free_constraints():
    """
    D2's whole point: the obligation is channel-level. The portfolio and
    asset levels keep the shared base schema, and a validator that reached
    them would force the CMO to name a content predicate nothing consumes.
    """
    assert StrategyOutput.model_validate(valid_strategy())


def test_the_producer_contract_matches_the_promotion_gates_consumer_contract():
    """
    The two halves of T-06-15's contract agree, checked mechanically: every
    payload the producer validator accepts is accepted by the gate's
    `_attribute_predicate`, and the two refuse the same malformed shapes.
    The gate side was built and tested first (Phase 6); this pins the
    producer to it so neither can drift without a red test.
    """
    from orchestrator.stages import learning_stage

    accepted = [
        {"content_attributes": {"hook_type": "question"}},
        {"content_attributes": {"format": "b_roll", "time_block": "morning"}},
        {"content_attributes": {"cta_type": "  comment  "}},  # stripped
    ]
    for constraints in accepted:
        assert validate_content_attributes(
            constraints
        ) == learning_stage._attribute_predicate(constraints)

    refused = [
        {},
        {"content_attributes": None},
        {"content_attributes": {}},
        {"content_attributes": {"vibe": "good"}},
        {"content_attributes": {"hook_type": ""}},
        {"content_attributes": {"hook_type": 3}},
    ]
    for constraints in refused:
        with pytest.raises(ValueError):
            validate_content_attributes(constraints)
        with pytest.raises(ValueError):
            learning_stage._attribute_predicate(constraints)
