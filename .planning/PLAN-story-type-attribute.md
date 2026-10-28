# story_type as a tracked content attribute — pre-plan

Status: NOT STARTED. Operator decision 2026-10-28: build it as a planned piece of work in its own session,
after the Meta Reels guide, caption cap and all-lane SFX shipped.

## Goal

Every reel carries a `story_type` (`content_attributes.story_type`). The calendar assigns one per video
slot, exploration slots rotate through them, and the learning loop scores them PER BRAND like hook_type
and format. The Art Director already has the craft for each type (`config/assets/guides/_shared/reels.md`
section G); this work makes it an experiment rather than guidance.

Values (match reels.md G exactly): `listicle`, `before_after`, `photo_dump`, `qa`, `day_in_the_life`,
`app_demo`, `mockumentary`, `product_showcase`. Non-video posts: `none`. Rows written before this: the
column default. NOT offered: testimonial, street interview (a generated person never testifies), unboxing.

## Decisions already made by the code's constraints (from the 2026-10-28 touchpoint map)

1. **DDL**: `038_content_attributes_story_type.sql` with `ADD COLUMN story_type TEXT NOT NULL DEFAULT
   'unspecified'`, and extend `content_attributes_categoricals_not_blank`. Bare NOT NULL fails: production
   has rows (238 post_scores on 2026-10-25). Precedent: 034, 035. The operator applies it, like 037.
2. **Vocabulary**: `ChannelVocabulary.story_type` must be OPTIONAL with a default. A required field makes
   `strategy/cascade.py::plan_from_constraints` raise `CascadeFailed` for every stored channel strategy
   (the `time_block_hour` precedent, `agents/hypotheses.py` ~676/706). `columns()` and
   `strategy/correlation.py::declared_levels` then need a path for vocabularies that predate it.
3. **Format conditioning**: the allocator's balanced design is not format-aware, so images would get story
   types. Non-video slots must get `none`.
4. **Bandit cold start**: `ConfidenceBandit` scores 0 when any constituent has no belief, so exploration
   placement falls back to design order until story_type beliefs exist. Acceptable, but expect it.
5. **Not borrowed across brands**: leave story_type out of `learning/playbook.py::BRAND_NEUTRAL_ATTRIBUTES`
   (same as hook_type, topic_cluster).

## Traps

- `learning/scoring.py::_attributes_of` (~2733) is a HARD-CODED six-column SELECT zipped against
  `CATEGORICAL_COLUMNS`. Add the column to the constant only and `zip` silently drops it: nothing scored.
  Build the SELECT from the constant.
- `publish/guard.py::enforce_attributes_present` refuses NULL/blank in every `CATEGORICAL_COLUMNS` column,
  so the default must exist before the constant changes, or planned posts stop publishing.
- The correlation audit raises on undeclared levels (`UnknownAttributeLevel`) and on old vocabularies
  (`VocabularyNotDeclared`); both are caught and logged as `learning.correlation_audit_skipped`.
- `posterior_folds` means already-folded publications are never re-folded: beliefs start from zero.

## Change list (file:line from the 2026-10-28 map)

- Restated column lists: `strategy/correlation.py:182-189` (CATEGORICAL_COLUMNS; 15 pairs -> 21).
- Hand-written INSERT/SELECT: `strategy/allocator.py:740-757`, `ops/submit.py:980-993` (+ `--attr` help
  2851), `ops/regenerate.py:216-245`, `strategy/cross_promo.py:45-50,134-139`,
  `ops/schedule_grs_videos.py:157-214`, `ops/rebuild_treated.py:291-312` + `generation/treatment.py:116-162`,
  `ops/test_campaign.py:121-134`, `learning/scoring.py:2733-2741`.
- Cascade prompt text: `strategy/cascade.py:960-963` ("exactly these SEVEN keys") and `:988-990`.
- Prompts: `generation/art_direction.py` ItemDirection (254-305), `load_direction` SQL (620-677, positional
  indices shift), "What you are given" (1333-1341); `generation/copy.py` optional STORY_TYPE_GUIDANCE and
  `_attribute_learnings` (857-860); `orchestrator/stages/generation_stage.py` ItemBrief (337-346, 3289) and
  the per-lane SELECTs (1767, 1938, 2149).
- Pinning tests: `tests/test_hypotheses.py:447-503,597`, `tests/test_calendar_allocator.py:1384` + measured
  decorrelation (~790-892, re-measure on seven columns), `tests/test_correlation_audit.py` (pair counts
  579/728/981, 1193), `tests/test_strategy_cycle.py:746`, `tests/test_learning_loop_closure.py:162`,
  `tests/test_attributes_before_publish.py:71-80,968-984` (reads migration 011 only),
  `tests/test_schema_port.py` (ADDED_AFTER_THE_BRIEF), fixtures with six-column INSERTs (conftest 637-672,
  seeded_learning 532, and about a dozen test files).
- Docs: art_direction docstring 56-58, docs/SKILL_ROUTING.md tags table, MEDIA_SYSTEM_BRIEF.md §B5 note,
  CLAUDE.md.

## Done when

Full suite green with `-m "not slow"`; migration applied; one calendar build writes story types on video
slots and `none` on others; a published reel's fold writes an `asset`-scope `story_type` posterior.

## Design settled at build time (2026-10-28, second session)

The pre-plan left three things open; the code forced an answer to each.

1. **One source for the values.** `config/story_types.py`, a dependency-free leaf, holds `STORY_TYPES`
   plus the two NON-LEVELS `none` (not a video) and `unspecified` (written before 038, or by a writer
   that does not know). `agents/hypotheses.py` and `strategy/correlation.py` both import it; neither can
   import the other.
2. **story_type is NESTED in the video lane, so it is not one more design column.** Putting it in the
   six-column greedy design would hand story types to stills. The allocator runs the six-column design
   unchanged, then assigns story types over the cycle's VIDEO positions with their own pairwise-balanced
   greedy pass (balanced against all six), and `none` everywhere else. Deterministic per cycle like the
   rest, and done before the bandit ranks, so the bandit sees the full combination.
3. **The correlation audit measures story_type pairs on video rows only.** Measured over every row,
   `format x story_type` is a functional relationship by construction (every still is `none`) and would
   breach any ceiling. Pairs that involve story_type drop rows whose story_type is a non-level; each
   pair already carries its own `n`.
4. **Non-levels are not beliefs.** The fold does not tally `story_type in {none, unspecified}`, and the
   bandit skips them when scoring a combination, so images score exactly as before and no
   `story_type=none` posterior pretends to be a finding about stills.
5. **Hand-written writers** (submit, regenerate, cross-promo, test campaign, GRS schedule, treated
   rebuild) carry the source row's story_type where they copy one, accept it where they take
   attributes, and otherwise write `none` for an image item and `unspecified` for a video.
6. **The SMM may narrow it.** `ChannelVocabulary.story_type` is optional and defaults to all eight;
   when given it must be a subset of `STORY_TYPES`. Old stored strategies validate unchanged.
