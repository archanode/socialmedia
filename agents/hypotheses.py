"""
REQ-011's mechanical gate: a strategy with no falsifiable claim cannot exist.

Why this is a schema and not a checker
---------------------------------------
REQ-011's wording is precise and unusual: a narrative-only strategy "fails
schema validation" -- *rejected by the schema, not by review*. That is a claim
about WHERE the refusal happens, and it is only true if a caller cannot obtain
the bad object at all. Both call paths in this system satisfy that structurally:
`orchestrator.agent_stage.run_agent_stage` calls `schema.model_validate()` and
returns `None` (dead-lettering the stage) when it fails, and
`run_structured_call` raises `StructuredCallFailed`. Neither can hand back an
unvalidated object, so the `strategies` INSERT downstream is unreachable for a
strategy that is only prose.

The `strategies_active_needs_evidence` CHECK in `db/migrations/002_full_schema
.sql` is a DIFFERENT and narrower guarantee -- it constrains `evidence_refs` at
`status='active'` only, and says nothing about `hypotheses_json` at any status.
It does not substitute for this file, and this file does not substitute for it.

What makes a hypothesis mechanically disconfirmable
-----------------------------------------------------
Four properties, not three. Stage 6 (Phase 6) has to be able to evaluate a
hypothesis without a human deciding what the words meant:

  target_kpi              a metric drawn from a CLOSED vocabulary that is
                          already measured. This is the property the roadmap's
                          "KPI-tied" wording does not spell out and that the
                          schema cannot do without: a hypothesis tied to a KPI
                          nobody measures is not disconfirmable, it is
                          unfalsifiable BY OMISSION. A free-text KPI field lets
                          a model invent `"brand_resonance"` and produce a
                          hypothesis that reads rigorous and can never come out
                          false.
  predicted_direction     which way, so a result can contradict it.
  threshold               how much, range-checked -- see below.
  evaluation_window_days  by when, so "not yet" stops being an answer.

Where each KPI is measured
----------------------------
`percentile_rank` and `composite_score` are `post_scores` columns verbatim
(`db/migrations/002_full_schema.sql`, the `post_scores` CREATE TABLE).
`breakout_rate` is not a column: it is the POPULATION metric REQ-020 names
("% of posts exceeding the 90th percentile of trailing history"), whose
per-post ingredient is the `post_scores.breakout` boolean. The vocabulary names
the metric a hypothesis can be tested against, which for breakout is the rate,
not the flag. `tests/test_hypotheses.py` asserts all three against the
migration text so this paragraph cannot quietly stop being true.

Why the threshold is range-checked for ALL THREE, composite_score included
----------------------------------------------------------------------------
A bounded direction and a window are not enough on their own. `threshold:
-999999` against `composite_score` is falsifiable in FORM and vacuous in
SUBSTANCE -- schema-valid narrative wearing a number, which is precisely the
"trendslop" failure REQ-011 exists to stop. `percentile_rank` and
`breakout_rate` are proportions by definition, so [0,1] is not a judgement call
for them. `composite_score` is a harder case and the bound is recorded here as
a CONTRACT rather than a measurement: REQ-020 defines the score as
percentile-relative (the log transform and winsorization apply to raw counts
BEFORE the percentile is taken), so a [0,1] scale is what that definition
implies -- but nothing implements the scorer yet, so nothing has measured it.
This validator is the single place that changes if Phase 6 ratifies a different
scale, and it is deliberately a hard refusal rather than a warning so that
ratification is a code change somebody reviews.

Non-finite thresholds are refused for the same reason and separately, because
`nan` passes every comparison-based range check ever written: `0.0 <= nan <=
1.0` is `False`, so it happens to be caught here, but `nan >= 0.0` is also
`False`, so a validator written the other way round would let it through. The
refusal is explicit rather than incidental.

Trust boundary, and what this module does NOT do
--------------------------------------------------
The free text on these models (`claim`, `narrative`, `mechanism`,
`baseline_ref`, `conflicts`) originates from a model whose prompt contained
third-party research text (T-05-01). It is sanitized ON THE WAY IN, at the
prompt boundary in `strategy/cmo.py`, following the `research/digest.py`
`SingleLine` precedent. It is deliberately NOT re-sanitized here: this module is
a leaf that both `agents/` and `strategy/` import, `research/digest.py` owns the
canonical fold, and a second copy of a security control is the "two readings of
one payload" defect this project has already paid for. Nothing in Phase 5
renders these fields into a line-oriented operator artifact; anything that
later does must route them through `research.digest.SingleLine` rather than
adding a second implementation here.

No DB access, no imports from `strategy/`. This is a leaf.
"""

from __future__ import annotations

import math
from typing import Annotated, Any, ClassVar, Literal, Mapping, get_args

from pydantic import Field, StringConstraints, model_validator

from agents.schemas import StageOutput
from config.story_types import STORY_TYPES

__all__ = [
    "AGENT_ROLE_VOCABULARY",
    "AgentRole",
    "CASCADE_MECHANICAL_KEYS",
    "CONSTRAINT_DOMAINS",
    "CONTENT_ATTRIBUTE_COLUMNS",
    "ChannelStrategyOutput",
    "PLATFORM_FORMATS",
    "formats_for",
    "is_plannable",
    "plannable_formats_for",
    "unplannable_format_names",
    "ChannelVocabulary",
    "CritiqueVerdict",
    "Hypothesis",
    "KPI_MEASUREMENT_SITES",
    "KPI_VOCABULARY",
    "MAX_CITED_FINDINGS",
    "NARRATIVE_MAX_CHARS",
    "StrategyOutput",
    "TacticOutput",
    "TargetKPI",
    "THRESHOLD_RANGE",
    "validate_content_attributes",
]


#: The closed KPI vocabulary, as a Literal so BOTH a static checker and the
#: runtime agree on it.
#:
#: Written as an explicit Literal rather than `Literal[KPI_VOCABULARY]`: the
#: tuple-subscript form the phase research sketches works at runtime but is
#: invisible to static analysis, and a vocabulary that two tools disagree about
#: is not closed. The tuple is derived FROM the Literal below, so there is
#: exactly one spelling of these three strings in the codebase.
TargetKPI = Literal["percentile_rank", "composite_score", "breakout_rate"]

#: The two generation lanes. `content_items.kind` takes one of these, and it
#: selects WHICH GENERATOR RUNS -- Nano Banana at ~2 credits an image, or Kling
#: at ~8 credits per 5 seconds. Written as a Literal so a vocabulary naming a
#: third lane is refused at parse time rather than reaching the stage that
#: would have to decide what to do with it.
Lane = Literal["image", "video"]

#: Runtime view of `TargetKPI`. Derived, never restated.
KPI_VOCABULARY: tuple[str, ...] = get_args(TargetKPI)

#: Where each KPI in the vocabulary is actually measured, as a `post_scores`
#: column name.
#:
#: This mapping exists so that "the vocabulary is closed AND already measured"
#: is one checkable fact rather than a paragraph of prose. A KPI added to
#: `TargetKPI` without an entry here fails `tests/test_hypotheses.py`, which
#: derives its work from `KPI_VOCABULARY` -- so a future KPI cannot be admitted
#: on the strength of sounding measurable.
#:
#: `breakout_rate` maps to the `breakout` boolean deliberately: the rate is the
#: population metric REQ-020 names, and the boolean is its per-post ingredient.
#: The two are different things and this is the only place that says so.
KPI_MEASUREMENT_SITES: dict[str, str] = {
    "percentile_rank": "percentile_rank",
    "composite_score": "composite_score",
    "breakout_rate": "breakout",
}

#: The seven standing agents. Defined HERE rather than in `agents/roster.py`
#: because this module is the leaf both `agents/` and `strategy/` import, and
#: `CritiqueVerdict`/`TacticOutput` need the vocabulary. `roster.py` derives
#: `AGENT_ROLES` from this literal, so the roles also have one spelling.
AgentRole = Literal[
    "cmo",
    "smm",
    "copywriter",
    "art_director",
    "designer",
    "video_producer",
    "growth_analytics",
    "community_manager",
]

AGENT_ROLE_VOCABULARY: tuple[str, ...] = get_args(AgentRole)

#: Which specialist owns which top-level key of a strategy's `constraints`.
#:
#: This is the CONSTRAINTS CONTRACT, and it lives here rather than in
#: `strategy/critique.py` for the reason `AgentRole` lives here rather than in
#: `agents/roster.py`: the critique slicer and the charters that instruct a
#: model to produce these keys are two readings of one convention, and a
#: convention with two spellings is one that drifts. `StrategyOutput.constraints`
#: is a free-form object by necessity -- the cascade could not narrow anything
#: if the schema fixed its shape -- so this mapping is the only place that says
#: what its keys MEAN.
#:
#: Many-to-one is deliberate. `kpi` and `measurement` both belong to Growth &
#: Analytics because a model asked for measurement constraints spells the key
#: either way, and a slicer that recognised only one of them would hand Growth
#: an empty slice and call that an approval.
#:
#: `cmo` and `smm` own NOTHING here, and that is the rule rather than an
#: omission: the CMO wrote the draft and the SMM narrowed it, so neither
#: reviews it. Same shape as REQ-007's "agents never grade themselves", applied
#: one level up.
CONSTRAINT_DOMAINS: dict[str, str] = {
    "copy": "copywriter",
    "visual": "art_director",
    # Added 2026-09-10 with the `designer` role. The split against `visual` is
    # the one the CMO drew when the operator asked what the team was missing:
    # `visual` is what the picture SHOWS and is decided before generation;
    # `layout` is how the copy block and the brand mark SIT on it. Compositing
    # ran off fixed templates with no reviewer, which is why a call-to-action
    # shipped in green over a busy photograph and the operator noticed before
    # any agent did.
    "layout": "designer",
    "video": "video_producer",
    "kpi": "growth_analytics",
    "measurement": "growth_analytics",
    "community": "community_manager",
}

#: What each platform can actually PUBLISH, and what each format costs to make.
#:
#: The operator, 2026-09-10: "the system should generate all kinds of social
#: media content, in different types relevant to the channel and not just
#: regular posts, but also stories, reels, carousels, videos -- i want the
#: system to use the full potential of each social channel."
#:
#: Before this, the SMM INVENTED its `format` vocabulary from nothing and
#: happened to return `["single_image", "carousel", "reel"]` for Instagram and
#: `["single_image"]` for Facebook -- so the Facebook channel, which is the
#: larger audience by an order of magnitude, was silently limited to stills
#: because one model call did not think of anything else. A vocabulary invented
#: per run is also a vocabulary that drifts between runs, which is the thing
#: REQ-021's attribute analysis cannot survive.
#:
#: WHY THIS IS A CATALOGUE AND NOT A PREFERENCE. Each entry says three things
#: the rest of the system needs and cannot infer:
#:   * `lane`      -- which generator makes it, and the two differ by ~20x in
#:                    price (a still is ~$0.07, a four-shot video ~$1.32).
#:   * `placement` -- what the PUBLISH payload has to say. Instagram takes
#:                    `contentType: "story"` for Stories and omits it for feed
#:                    and reels (`connectors/payload_builders.py`), so a format
#:                    whose placement nobody recorded cannot be posted correctly
#:                    however well it is generated.
#:   * `aspect`    -- mechanical, not art direction. A Story or Reel is 9:16 or
#:                    it is letterboxed; a feed still is 4:5.
#:
#: NOT A CLAIM ABOUT WHAT THE BRIDGE HAS BEEN OBSERVED DOING. `contentType` and
#: `shareToFeed` are documented in the payload builder from Zernio's own docs
#: and neither has been exercised on a live post. The first Story published
#: through this is the measurement, and it should be watched rather than
#: assumed -- the same discipline the Facebook disclosure probe is held to.
#: `carousel` was REMOVED from instagram and facebook on 2026-09-11, and the
#: reason still stands for most assets. It had been offered from the day this
#: catalogue existed, and nothing in the generation pipeline could produce one:
#: every lane rendered exactly ONE artifact -- a single still through Nano
#: Banana or a single video through the video lane -- and a carousel is a
#: MULTI-image post. An SMM that chose `carousel` planned a slot no generator
#: could fill, and worse, polluted the `format` attribute vocabulary with a
#: value whose posts (if they published at all) were actually single stills
#: wearing a different label -- attribute POLLUTION, which REQ-021's analysis
#: cannot survive: a belief keyed on `format=carousel` would be a belief about
#: mislabelled singles.
#:
#: RESTORED FOR INSTAGRAM ONLY, 2026-10-06, and NOT PLANNABLE. A multi-image
#: lane now exists -- but only for assets whose generator can actually build
#: one (Gin Rummy Super's drawn-template lane, which writes the slides to
#: `content_variants.media_paths`, migration 036). The vendor lane still
#: refuses a carousel by name (`generation/pipeline.UNSUPPORTED_FORMATS`), and
#: that is correct: it still renders one artifact. So the 2026-09-11 hazard is
#: alive for every asset except the one with the drawn lane, and offering the
#: format to the strategy SMM would re-open it for all of them at once.
#:
#: `plannable: False` is how one entry says both things. The ROUTING readers --
#: `ops/publish_tick._targets_for` and `ops/submit.py`'s format-vs-platform
#: refusal -- read the whole catalogue, because a carousel that EXISTS must be
#: routed to Instagram and refused everywhere else. The PLANNING readers --
#: `strategy/cascade.py`, through `plannable_formats_for` -- never see it, and
#: the cascade refuses an SMM vocabulary that names it anyway. An entry with no
#: `plannable` key is plannable, so every other format reads exactly as before.
#:
#: FACEBOOK STAYS WITHOUT ONE. The contract the generator honours is Instagram
#: only; a Facebook multi-photo post is a different payload nobody has
#: transcribed, and `ops/submit._variant_channel_plan` refuses a carousel there
#: as `format_not_supported` before the operator is asked.
#:
#: TikTok's `photo_carousel` is KEPT, and the asymmetry is deliberate rather
#: than an oversight: removing it would leave the platform video-only (its one
#: other format), collapsing the two-lane invariant the catalogue test asserts,
#: and the TikTok channel is not connected at all (D-51) -- nothing can plan a
#: slot on it. The generation backstop covers it the day that changes.
PLATFORM_FORMATS: dict[str, dict[str, dict[str, Any]]] = {
    "instagram": {
        "single_image": {"lane": "image", "placement": "feed", "aspect": "4:5"},
        "reel": {"lane": "video", "placement": "reel", "aspect": "9:16"},
        "story_image": {"lane": "image", "placement": "story", "aspect": "9:16"},
        "story_video": {"lane": "video", "placement": "story", "aspect": "9:16"},
        # Routable, never offered to the SMM -- see the note above.
        "carousel": {
            "lane": "image",
            "placement": "feed",
            "aspect": "4:5",
            "plannable": False,
        },
    },
    "facebook": {
        "single_image": {"lane": "image", "placement": "feed", "aspect": "4:5"},
        "native_video": {"lane": "video", "placement": "feed", "aspect": "9:16"},
        "reel": {"lane": "video", "placement": "reel", "aspect": "9:16"},
        "story_image": {"lane": "image", "placement": "story", "aspect": "9:16"},
    },
    "tiktok": {
        "video": {"lane": "video", "placement": "feed", "aspect": "9:16"},
        "photo_carousel": {"lane": "image", "placement": "feed", "aspect": "9:16"},
    },
}


def formats_for(platform: str) -> dict[str, dict[str, Any]]:
    """
    Every format one platform can publish, or `{}` for a platform we do not know.

    `{}` rather than a raise, and the caller decides: the cascade uses this to
    TELL the SMM what is available, and a platform with no catalogue entry
    should degrade to the old behaviour -- the SMM choosing for itself -- rather
    than stopping a strategy run for a channel somebody added this morning.

    This is the ROUTING view and includes `plannable: False` entries, because a
    carousel that exists must still be routed to the platform that can take it.
    A planner-facing caller wants `plannable_formats_for`.
    """
    return dict(PLATFORM_FORMATS.get(str(platform or "").strip().lower(), {}))


def is_plannable(spec: Mapping[str, Any]) -> bool:
    """An entry is plannable unless it says otherwise. No key -> plannable."""
    return spec.get("plannable", True) is not False


def plannable_formats_for(platform: str) -> dict[str, dict[str, Any]]:
    """
    The formats a STRATEGY may plan on one platform: `formats_for` minus every
    entry marked `plannable: False`.

    2026-10-06. The split exists because "this platform can publish it" and
    "every asset's generator can make it" stopped being the same statement the
    day the first asset-specific lane (Gin Rummy Super's drawn carousels)
    arrived. The SMM plans for every asset, so it may only be offered what every
    asset can fill -- see the `PLATFORM_FORMATS` note for what an offered
    carousel did on 2026-09-11.
    """
    return {
        name: spec
        for name, spec in formats_for(platform).items()
        if is_plannable(spec)
    }


def unplannable_format_names() -> frozenset[str]:
    """Every format name some platform marks `plannable: False`."""
    return frozenset(
        name
        for catalogue in PLATFORM_FORMATS.values()
        for name, spec in catalogue.items()
        if not is_plannable(spec)
    )


#: Constraint keys the cascade reads MECHANICALLY, owned by no critic.
#:
#: `posts_per_week` sizes the calendar loop, `vocabulary` is the closed
#: attribute value set the allocator draws from, `primary_platform` and
#: `topic_priorities` route the cascade. None of them is a domain opinion, so
#: none of them is reviewable by a domain specialist -- and they are named here
#: so that "this key reached no critic" can be distinguished from "this key
#: reached no critic AND nobody knows what it is". The second is a finding; the
#: first is the design.
CASCADE_MECHANICAL_KEYS: tuple[str, ...] = (
    "posts_per_week",
    "primary_platform",
    "topic_priorities",
    "vocabulary",
    # Phase 6.1's producer half. `content_attributes` is the CHANNEL strategy's
    # experiment predicate -- which attribute combination this strategy is a
    # claim ABOUT -- read mechanically by the promotion gate
    # (`orchestrator.stages.learning_stage._attribute_predicate`), never by a
    # domain critic. `vocabulary_retirements` is the continuity ledger for the
    # attribute vocabulary: a value present last period that vanishes without an
    # entry here fails validation at the cascade, because a silently renamed
    # value fragments every posterior keyed on the old string.
    "content_attributes",
    "vocabulary_retirements",
)

#: The inclusive threshold band. See the module docstring for why it covers
#: `composite_score` as a contract rather than as a measurement.
THRESHOLD_RANGE = (0.0, 1.0)

#: Upper bound on `StrategyOutput.cited_finding_ids`.
#:
#: A bound rather than a limit anyone should reach: `strategy/cmo.py` shows the
#: CMO at most `FINDINGS_LIMIT` findings, so a citation list longer than this is
#: a model padding a field, not a strategy resting on more evidence. It is
#: stated here rather than imported from `strategy/cmo.py` because this module
#: is the leaf both `agents/` and `strategy/` import and must not import back;
#: `tests/test_hypotheses.py` asserts the two agree, so the pair cannot drift.
MAX_CITED_FINDINGS = 20

#: Upper bound on `StrategyOutput.narrative`, in characters.
#:
#: NAMED 2026-09-15 after it killed a whole cascade. It was an inline
#: `max_length=4000` on the field, stated nowhere the model could read it
#: BEFORE answering, and a CMO call came back at 4119 -- 3% over -- on all five
#: structured-output attempts. Each retry was told the length after the fact
#: and regenerated prose of much the same size, which is the predictable
#: outcome: a budget a writer learns only by exceeding it is not a budget.
#:
#: The cost of that trade is what makes it wrong rather than merely unlucky.
#: `narrative` is OPTIONAL, explicitly never binding, and persisted to no
#: `strategies` column at all -- it survives only in
#: `pipeline_stages.output_json`. So an entire multi-call cascade, with its
#: real spend, was thrown away over 119 characters of prose that nothing
#: downstream reads.
#:
#: The number is unchanged. What changed is that the prompts now STATE it --
#: `strategy.cmo.build_cmo_prompt` and `strategy.cascade`'s levels both read
#: this constant, so there is one source of truth and the model is told the
#: budget while it still has a choice about how to spend it.
NARRATIVE_MAX_CHARS = 4000

#: Free text that must be present and must not be whitespace. `strip_whitespace`
#: before `min_length` is what makes `"   "` a refusal rather than a value.
NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Hypothesis(StageOutput):
    """One disconfirmable, KPI-tied, time-bounded claim (REQ-011)."""

    claim: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=10, max_length=280)
    ] = Field(
        description=(
            "The claim in one sentence. Must be something a measurement could "
            "contradict."
        )
    )
    target_kpi: TargetKPI = Field(
        description=(
            "Which measured KPI decides this. One of percentile_rank, "
            "composite_score, breakout_rate -- no other value exists."
        )
    )
    predicted_direction: Literal["increase", "decrease"]
    threshold: float = Field(
        description=(
            "The value the KPI must reach for the claim to hold, in [0,1]."
        )
    )
    evaluation_window_days: int = Field(ge=1, le=180)
    baseline_ref: NonBlank = Field(
        description="What population this is measured against."
    )

    @model_validator(mode="after")
    def _threshold_is_a_meaningful_number_for_its_kpi(self) -> "Hypothesis":
        """
        Refuse a threshold that cannot decide anything.

        Two refusals, in this order, and the order matters: a non-finite value
        has to be caught by an explicit `isfinite` check rather than by the
        range comparison, because `nan` compares False against everything --
        it happens to fail `0.0 <= nan <= 1.0`, but it would silently PASS a
        range check written as `if threshold < 0 or threshold > 1: raise`, and
        the two forms look equivalent to a reader.

        Both messages name the KPI and the offending value, because the caller
        that sees this is `run_agent_stage`'s dead-letter payload and an
        operator reading it needs to know which of several hypotheses in one
        strategy was the bad one.
        """
        low, high = THRESHOLD_RANGE
        if not math.isfinite(self.threshold):
            raise ValueError(
                f"{self.target_kpi} threshold {self.threshold!r} is not a finite "
                f"number. A hypothesis whose threshold is nan or infinity can "
                f"never be evaluated -- it is unfalsifiable in substance while "
                f"looking falsifiable in form."
            )
        if not (low <= self.threshold <= high):
            raise ValueError(
                f"{self.target_kpi} threshold {self.threshold!r} is outside "
                f"[{low}, {high}]. percentile_rank and breakout_rate are "
                f"proportions by definition; composite_score is bounded by the "
                f"same contract because REQ-020 defines it as percentile-"
                f"relative. An out-of-band threshold is a claim nothing could "
                f"ever disconfirm."
            )
        return self


class StrategyOutput(StageOutput):
    """
    What the CMO and every SMM cascade level must return.

    `constraints` is the BINDING half -- the object the next cascade level
    receives and is bound by. It is required non-empty because a strategy that
    constrains nothing propagates nothing, and the cascade would then be
    passing narrative downward under a typed name.

    `narrative` is optional, unconstrained prose, and it exists for a specific
    reason: without it, a model that returns only prose is refused by
    `extra="forbid"` for using an undeclared key -- a true refusal for the wrong
    reason, which would keep passing if `min_length=1` on `hypotheses` were
    ever deleted. Declaring the field makes the refusal attributable to the
    missing hypothesis, which is the property REQ-011 actually asserts. It is
    not persisted to any `strategies` column (there is none); it survives in
    `pipeline_stages.output_json`, which `run_agent_stage` writes from
    `model_dump()`.

    `cited_finding_ids` and why it is OPTIONAL here and CHECKED there
    ------------------------------------------------------------------
    WR-02. `build_cmo_prompt` asked the CMO to "cite the ones you actually
    used" and there was no field to answer in, so the answer was discarded and
    `evidence_refs` was written as every id the model had been SHOWN. Since
    `load_findings` has no recency window and no status filter, that meant a
    quarter after research stalls, the same twenty stale rows were attached to
    every strategy as its evidence, and `strategies_active_needs_evidence`
    passed on all of them. An `evidence_refs` column that means "the twenty
    newest rows in the table at prompt time" is a governance defect in a
    project whose top stated failure mode is laundering weak evidence into
    fact.

    The field defaults to empty because this schema is ALSO the SMM's, at the
    asset and channel levels, and those levels are shown no findings at all --
    a required citation there would make every SMM call invent ids. The
    obligation therefore lives at the one level that is shown findings:
    `strategy/cmo.py::run_cmo_cascade` refuses an id that was not shown (a
    fabricated citation is exactly the laundering event) and writes what
    remains as `evidence_refs`. A CMO that cites nothing is not refused there
    -- it produces an empty `evidence_refs`, which `activate_strategy` already
    refuses to promote with `reason="no_evidence"`, so the strategy stays a
    reviewable draft rather than dead-lettering a monthly session.
    """

    constraints: dict[str, Any] = Field(
        min_length=1,
        description=(
            "Binding constraints the next cascade level must obey. At least one."
        ),
    )
    hypotheses: list[Hypothesis] = Field(
        min_length=1,
        description=(
            "At least one disconfirmable, KPI-tied, time-bounded hypothesis. "
            "A strategy without one is rejected outright (REQ-011)."
        ),
    )
    narrative: str | None = Field(
        default=None,
        max_length=NARRATIVE_MAX_CHARS,
        description=(
            f"Optional reasoning. Never binding, never a substitute. HARD "
            f"LIMIT {NARRATIVE_MAX_CHARS} characters -- over it, the whole "
            f"answer is rejected."
        ),
    )
    cited_finding_ids: tuple[int, ...] = Field(
        default=(),
        max_length=MAX_CITED_FINDINGS,
        description=(
            "The `research_findings` row ids this strategy actually rests on, "
            "drawn only from the ids shown in the prompt. Cite what you used, "
            "not everything you were shown."
        ),
    )


class TacticOutput(StageOutput):
    """
    One specialist's tactic. Maps field-for-field onto the `tactics` columns.

    Tactics carry the falsifiability discipline too: `target_kpi` is the same
    closed Literal and `eval_window_days` is required. A tactic with no KPI is
    an intention, and Stage 6 cannot grade an intention.
    """

    owner_agent: AgentRole
    description: str | None = Field(
        default=None,
        max_length=2500,
        description=(
            "Optional supplementary detail. Keep it under ~1500 characters and "
            "concise -- `mechanism` carries the substance, this is context. "
            "Raised from a 2000 hard cap to 2500 on 2026-09-12 after the Opus "
            "video_producer repeatedly landed at ~2030 and could not trim the "
            "last 30 chars under retry pressure, failing the tactics stage; the "
            "tactics.description column is TEXT, so the cap is a discipline "
            "bound, not a storage one."
        ),
    )
    target_kpi: TargetKPI
    mechanism: NonBlank = Field(
        description="Concretely, what changes in the work. Not why."
    )
    eval_window_days: int = Field(ge=1, le=180)


class CritiqueVerdict(StageOutput):
    """
    One specialist's rubric-bound verdict on its OWN domain slice.

    No shared conversation and no rebuttal: this is one bounded call whose
    prompt contains only that agent's slice of `constraints_json`. `conflicts`
    is capped because an unbounded list is how a critique becomes a monologue.
    """

    agent_role: AgentRole
    approves: bool
    conflicts: tuple[NonBlank, ...] = Field(default=(), max_length=10)


class ChannelVocabulary(StageOutput):
    """
    The closed value set the calendar allocator may draw attributes from.

    One field per CATEGORICAL `content_attributes` column. Every list is
    required and required non-empty, which is the point of the model: without
    it the allocator would have to invent values when a channel supplied none,
    and an invented vocabulary makes the attribute-level analysis in Brief §A5
    read variation that was never designed.

    `uses_trend_audio` and `template_id` are absent deliberately -- the first is
    a boolean (no vocabulary to draw from) and the second is an identifier, not
    a category.
    """

    hook_type: tuple[NonBlank, ...] = Field(min_length=1)
    format: tuple[NonBlank, ...] = Field(min_length=1)
    topic_cluster: tuple[NonBlank, ...] = Field(min_length=1)
    cta_type: tuple[NonBlank, ...] = Field(min_length=1)
    length_bucket: tuple[NonBlank, ...] = Field(min_length=1)
    time_block: tuple[NonBlank, ...] = Field(min_length=1)
    story_type: tuple[NonBlank, ...] = Field(default=STORY_TYPES, min_length=1)
    """
    Which reel STORY TYPES this channel may plan (`config/story_types.py`).

    The seventh categorical column, and the only one the SMM does not invent:
    the values are a closed list because each one names a shape the Art
    Director has written craft for (reels.md G), and a type with no craft is a
    label the generator cannot act on. The SMM may NARROW it; it may not add.

    OPTIONAL with every type as the default, for `time_block_hour`'s reason:
    `strategy.cascade.plan_from_constraints` re-validates stored constraints on
    every calendar build, so a required field would fail every channel strategy
    written before 2026-10-28.

    Nested in the video lane. The allocator assigns these to video slots only
    and writes `none` on stills, so this is not one more column of the
    six-column balanced design (see `design_columns`).
    """

    format_lanes: Mapping[NonBlank, Lane] = Field(min_length=1)
    """
    Which GENERATION LANE each `format` value is made on -- image or video.

    THE AGENT THAT INVENTS A FORMAT DECLARES ITS LANE. `format` is free text by
    design: the SMM agent names the shapes a channel actually posts, and a
    closed enum here would stop it describing a channel honestly. But `format`
    and `content_items.kind` are different things -- one is a learnable
    attribute, the other selects which generator runs -- and nothing connected
    them.

    OBSERVED 2026-09-10, on the first real calendar this system ever produced.
    `strategy/allocator.py` wrote `DEFAULT_KIND = "video"` for all seven planned
    posts, a tracer placeholder whose own comment said plan 05-02 would replace
    it from the channel's platform. 05-02 never landed and nothing ever passed
    `kind=`. Five of the seven carried formats that are not video --
    `single_image`, `static_image`, `text_graphic`, and two `carousel` -- and
    would have gone to Kling at 8 credits per 5 seconds instead of Nano Banana
    at 2 credits an image. Four times the price, to render a video for a post
    specified as a still.

    WHY THE MAP AND NOT A DERIVATION. Reading the lane off the format string --
    `"image" in value` -- works for exactly the six values that exist today and
    breaks silently the first time an agent writes `story_poll`, `duet` or
    `carousel_v2`. Guessing a lane from plausible-looking text is the shape
    this codebase refuses everywhere else, and it would be refusing it here at
    the one place where the wrong answer spends four times the money.

    Deriving from the PLATFORM was 05-02's plan and cannot work either:
    Instagram takes both stills and video, so the platform decides nothing.

    The validator below requires this to cover `format` EXACTLY -- every value
    mapped, nothing extra. A partial map would leave the allocator to default
    for the remainder, which is the behaviour being removed.
    """

    time_block_hour: Mapping[NonBlank, int] = Field(default_factory=dict)
    """
    What hour of the AUDIENCE'S clock each `time_block` value means.

    THE AGENT THAT INVENTS A TIME BLOCK DECLARES ITS HOUR -- `format_lanes`'
    argument, applied to the other free-text vocabulary that drives machinery.
    `time_block` is free text by design so the SMM can describe a channel's
    rhythm honestly, and until 2026-09-15 the clock hour came from a module
    constant naming five English words (`morning`, `midday`, `afternoon`,
    `evening`, `night`). Anything else fell to `DEFAULT_BLOCK_LOCAL_HOUR`.

    OBSERVED on the word-match calendar the same day. The SMM had named its
    blocks `weekday_morning`, `weekday_evening` and `weekend_midday` -- better
    descriptions of a real posting rhythm than the five words, and none of them
    in the map. Every one silently became 13:00 local, so a post the loop
    records as `weekday_evening` was scheduled for one in the afternoon. That
    is precisely the failure `slot_planned_for` was written to END -- the
    attribute the learning loop measures disagreeing with when the post truly
    ran, "an observation about nothing" -- reintroduced through the door of an
    unrecognised name rather than a missing feature.

    A PRIOR, NOT A FINDING, and the distinction is load-bearing. The agent is
    anchoring its own labels to a clock, not asserting when engagement peaks:
    "best time to post" numbers are [F] folklore and are not encoded anywhere
    in this system. Which block actually performs is REQ-021's question, and
    only measured `post_scores` answer it. Keeping `time_block` a closed
    CATEGORICAL is what leaves that question answerable -- a free clock time
    per post would make the attribute continuous and there would be nothing to
    compare.

    OPTIONAL, and only because it arrived after strategies were already in
    force. `strategy.cascade.plan_from_constraints` re-validates stored
    constraints through this model on every calendar build, so a required field
    would have failed every channel strategy written before today and stopped
    the live asset posting. Absent, the named-word map still applies. The
    cascade prompt asks for it, so new strategies carry it; when they do, the
    validator below holds it to the same exactness as `format_lanes`.
    """

    hook_family: Mapping[NonBlank, NonBlank] = Field(default_factory=dict)
    """
    Which FAMILY each `hook_type` value belongs to, from the closed list in
    `config/learning_families.yaml` (operator 2026-11-25).

    THE AGENT THAT INVENTS A HOOK LABEL DECLARES ITS FAMILY -- `format_lanes`'
    argument once more. Cross-brand pooling matched exact labels only, and the
    SMM writes `question`, `question_first` and `challenge_question` for what is
    plausibly one idea, so they never pooled. Only the inventor knows what its
    label means; `strategy.insert_strategy` stores the answer in
    `attribute_families`, and `read_pooled_posterior` borrows from family
    siblings at `pooling_family_factor`. A PRIOR, not a finding: the family
    never counts as evidence. OPTIONAL for `time_block_hour`'s reason (stored
    strategies re-validate on every calendar build); when given it must cover
    `hook_type` exactly.
    """

    topic_family: Mapping[NonBlank, NonBlank] = Field(default_factory=dict)
    """The same as `hook_family`, for `topic_cluster`."""

    @model_validator(mode="after")
    def _families_cover_labels_exactly(self) -> "ChannelVocabulary":
        from learning.families import family_definitions

        for field, column in (("hook_family", "hook_type"), ("topic_family", "topic_cluster")):
            declared_map = getattr(self, field)
            if not declared_map:
                continue
            declared = set(declared_map)
            labels = set(getattr(self, column))
            missing = sorted(labels - declared)
            extra = sorted(declared - labels)
            if missing or extra:
                raise ValueError(
                    f"{field}, when given, must name a family for every "
                    f"{column} and nothing else. "
                    + (f"No family declared for: {missing}. " if missing else "")
                    + (f"Family declared for absent label(s): {extra}. " if extra else "")
                )
            closed = family_definitions(column)
            unknown = sorted(
                f"{label}={family}" for label, family in declared_map.items()
                if family not in closed
            )
            if unknown:
                raise ValueError(
                    f"{field} may only use the families {sorted(closed)}; "
                    f"unknown: {unknown}. A new family is an operator edit to "
                    f"config/learning_families.yaml first."
                )
        return self

    @model_validator(mode="after")
    def _story_types_are_known(self) -> "ChannelVocabulary":
        unknown = sorted(set(self.story_type) - set(STORY_TYPES))
        if unknown:
            raise ValueError(
                f"story_type may only narrow the known story types "
                f"{list(STORY_TYPES)}; unknown: {unknown}. Each type is a shape "
                f"the Art Director has craft for, so a new one is a guide change "
                f"first and a vocabulary value second."
            )
        if len(set(self.story_type)) != len(self.story_type):
            raise ValueError(f"story_type repeats a value: {list(self.story_type)}")
        return self

    @model_validator(mode="after")
    def _block_hours_cover_blocks_exactly(self) -> "ChannelVocabulary":
        if not self.time_block_hour:
            return self
        declared = set(self.time_block_hour)
        blocks = set(self.time_block)
        missing = sorted(blocks - declared)
        extra = sorted(declared - blocks)
        if missing or extra:
            raise ValueError(
                "time_block_hour, when given, must name an hour for every "
                "time_block and nothing else. "
                + (f"No hour declared for: {missing}. " if missing else "")
                + (f"Hour declared for absent block(s): {extra}. " if extra else "")
                + "A partially anchored vocabulary is worse than none: the "
                "blocks it covers post when you meant, the rest fall back to "
                "a default, and nothing in the record says which is which."
            )
        bad = sorted(
            block
            for block, hour in self.time_block_hour.items()
            if not isinstance(hour, int) or isinstance(hour, bool)
            or not 0 <= hour <= 23
        )
        if bad:
            raise ValueError(
                f"time_block_hour must be an hour of the audience's day, 0-23. "
                f"Out of range or not an integer: {bad}."
            )
        return self

    @model_validator(mode="after")
    def _lanes_cover_formats_exactly(self) -> "ChannelVocabulary":
        declared = set(self.format_lanes)
        formats = set(self.format)
        missing = sorted(formats - declared)
        extra = sorted(declared - formats)
        if missing or extra:
            raise ValueError(
                "format_lanes must name a lane for every format and nothing "
                "else. "
                + (f"No lane declared for: {missing}. " if missing else "")
                + (f"Lane declared for absent format(s): {extra}. " if extra else "")
                + "A format with no lane cannot be planned -- the allocator "
                "refuses rather than defaulting, because the default it used "
                "to take sent stills to the video generator at 4x the cost."
            )
        return self

    #: Fields that are NOT `content_attributes` columns. `format_lanes` and
    #: `time_block_hour` are metadata ABOUT a vocabulary, not further
    #: attributes to decorrelate -- and `columns()` iterates `model_fields`,
    #: so without this the maps themselves would be handed to the pairwise
    #: design as categories. Adding `time_block_hour` and forgetting this line
    #: raised `KeyError: 0` out of the design loop, which is the failure mode
    #: this set exists to prevent, demonstrated.
    _NON_COLUMN_FIELDS = frozenset(
        {"format_lanes", "time_block_hour", "hook_family", "topic_family"}
    )

    #: Columns assigned OUTSIDE the six-column balanced design. `story_type`
    #: is nested in the video lane, so balancing it across every slot would
    #: hand story types to stills; the allocator assigns it in its own pass.
    NESTED_COLUMNS: ClassVar[tuple[str, ...]] = ("story_type",)

    def columns(self) -> dict[str, tuple[str, ...]]:
        """The vocabulary keyed by `content_attributes` column name."""
        return {
            name: getattr(self, name)
            for name in type(self).model_fields
            if name not in self._NON_COLUMN_FIELDS
        }

    def design_columns(self) -> dict[str, tuple[str, ...]]:
        """The columns the six-column balanced design draws, in schema order."""
        return {
            name: levels
            for name, levels in self.columns().items()
            if name not in self.NESTED_COLUMNS
        }

    def lane_for(self, format_value: str) -> str:
        """
        The generation lane for one assigned format. Raises if undeclared.

        The validator makes this unreachable for a vocabulary built through
        the model, which is the point: this raise is for a vocabulary
        assembled some other way -- a hand-written fixture, a future loader --
        so the refusal exists at the point of USE as well as of construction.
        """
        try:
            return str(self.format_lanes[format_value])
        except KeyError:
            raise ValueError(
                f"format {format_value!r} has no declared lane; refusing to "
                f"guess between image and video. Declared: "
                f"{sorted(self.format_lanes)}"
            ) from None


# ---------------------------------------------------------------------------
# Phase 6.1: the content-attribute predicate, validated where it is PRODUCED
# ---------------------------------------------------------------------------

#: The seven categorical `content_attributes` columns, DERIVED from
#: `ChannelVocabulary` rather than restated.
#:
#: `strategy/correlation.py::CATEGORICAL_COLUMNS` spells the same seven names,
#: and this module cannot import it -- this is the leaf both `agents/` and
#: `strategy/` import, and an import back up would be a cycle. Deriving the
#: tuple from `ChannelVocabulary.model_fields` (minus the metadata fields)
#: means the two spellings share a source anyway: the vocabulary model IS the
#: schema of those columns, one field per column, and a test asserts the two
#: tuples agree so a column added to one side without the other is a red test
#: rather than a predicate no row can answer.
CONTENT_ATTRIBUTE_COLUMNS: tuple[str, ...] = tuple(
    name
    for name in ChannelVocabulary.model_fields
    if name not in ChannelVocabulary._NON_COLUMN_FIELDS.default  # type: ignore[attr-defined]
)


def validate_content_attributes(constraints: Mapping[str, Any]) -> dict[str, str]:
    """
    The `content_attributes` predicate off a constraints object, or ValueError.

    THE PRODUCER-SIDE HALF OF T-06-15's CONTRACT. The consumer half is
    `orchestrator.stages.learning_stage._attribute_predicate` (Phase 6, built
    and tested first), which refuses, by name, any challenger whose
    `constraints_json` carries no such predicate -- because "no predicate" and
    "every post on the channel" select the same population, and that population
    is the laundering defect. This function enforces the SAME shape at the
    point the object is produced, so Criterion 1's "fails validation at the
    cascade rather than at the promotion gate" is literally where the failure
    happens: `ChannelStrategyOutput`'s validator calls this inside
    `schema.model_validate`, which `run_structured_call` cannot skip.

    The contract, verbatim from the consumer: a non-empty JSON object whose
    keys are any subset (size >= 1) of the seven categorical
    `content_attributes` columns and whose values are non-blank strings. A
    partial-key conjunction -- `{"hook_type": "question"}` alone satisfies it.

    Kept as a module-level function rather than folded into the model so the
    challenger-designation path in `strategy/` can hold a raw
    `constraints_json` dict read back from the database to the same contract
    without re-instantiating a Pydantic model around it. One reading, two
    call sites, zero drift.
    """
    if not isinstance(constraints, Mapping):
        raise ValueError(
            "constraints is not an object, so it names no content_attributes "
            "predicate and there is nothing to select this strategy's "
            "evidence by"
        )
    raw = constraints.get("content_attributes")
    if raw is None:
        raise ValueError(
            "constraints name no 'content_attributes' predicate. A channel "
            "strategy must say, in the content_attributes columns, which "
            "attribute combination it is a claim about -- without one, its "
            "held-out evidence would be every scored post on the channel, "
            "which is evidence about the channel presented as evidence about "
            "the strategy (T-06-15)."
        )
    if not isinstance(raw, Mapping) or not raw:
        raise ValueError(
            "the 'content_attributes' predicate is not a non-empty object; "
            f"got {type(raw).__name__}"
        )
    unknown = sorted(set(raw) - set(CONTENT_ATTRIBUTE_COLUMNS))
    if unknown:
        raise ValueError(
            f"the 'content_attributes' predicate names {unknown}, which are "
            f"not content_attributes columns; the columns are "
            f"{list(CONTENT_ATTRIBUTE_COLUMNS)}"
        )
    predicate: dict[str, str] = {}
    for column, value in raw.items():
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                f"the 'content_attributes' predicate gives {column!r} a "
                f"non-string or blank value"
            )
        predicate[str(column)] = value.strip()
    return predicate


class ChannelStrategyOutput(StrategyOutput):
    """
    What the CHANNEL level of the cascade must return. Nothing else uses this.

    A SUBTYPE rather than a validator on `StrategyOutput` (Phase 6.1 decision
    D2, option b): `StrategyOutput` is shared by the portfolio, asset and
    channel levels, and only the channel level carries the calendar's
    mechanical keys today (`posts_per_week`, `vocabulary`). The predicate is
    the same class of key -- required at exactly one level -- so an
    unconditional validator on the base class would force the CMO's portfolio
    constraints to name a content predicate nothing consumes at that level.
    The subtype keeps the base contract intact and puts the new obligation
    where the obligation exists.

    Enforced HERE rather than at calendar-build time, deliberately: copying
    `vocabulary`'s lazy validation (`plan_from_constraints`) would fail LATER
    than the cascade, and Criterion 1's whole point is moving the failure
    earlier -- `run_structured_call` calls `schema.model_validate`, so a
    channel answer without a predicate produces no object and no row.
    """

    @model_validator(mode="after")
    def _carries_a_content_attribute_predicate(self) -> "ChannelStrategyOutput":
        """
        Refuse a channel strategy that names no experiment predicate -- and
        refuse one whose predicate points outside its own vocabulary.

        The second refusal is Phase 6.1 decision D4, resolved toward checking
        because this is the one place that holds both objects at once: a
        predicate value the channel's own declared `vocabulary` never included
        can never match a `content_attributes` row (the allocator only writes
        values drawn FROM the vocabulary), so its holdout is ALWAYS empty --
        and an always-empty holdout surfaces much later, as
        `reason="no_holdout"`, indistinguishable from "no exploration slots
        have matured yet". The cross-check is deliberately tolerant of a
        malformed vocabulary: `plan_from_constraints` owns full vocabulary
        validation, and duplicating it here would be a second reading of one
        contract. Only a column that IS present as a list is checked.
        """
        predicate = validate_content_attributes(self.constraints)
        vocabulary = self.constraints.get("vocabulary")
        if isinstance(vocabulary, Mapping):
            for column, value in predicate.items():
                declared = vocabulary.get(column)
                if isinstance(declared, (list, tuple)) and value not in [
                    str(item) for item in declared
                ]:
                    raise ValueError(
                        f"content_attributes names {column}={value!r}, which "
                        f"is not in this channel's own declared vocabulary "
                        f"for {column!r} ({list(declared)}). The calendar "
                        f"only ever writes attribute values drawn from the "
                        f"vocabulary, so this predicate could never match a "
                        f"single row -- its evidence set would be empty "
                        f"forever and the emptiness would read as 'nothing "
                        f"has matured yet'."
                    )
        return self
