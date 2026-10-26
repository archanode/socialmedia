# PLAN — Per-brand learning with hierarchical partial pooling

Status: PROPOSAL, 2026-10-22, planning only. Operator approved the direction (per-brand beliefs,
portfolio as fallback). Every pooling number below is [ASSUMED] standard empirical-Bayes, not
measured — a prior the system tests, never a fact.

**Build status, 2026-10-26:**
- Stages 1-3 SHIPPED. Merged to main (6c3b7be) and applied in the operator window on 2026-10-26:
  037 migrated, backfill applied (238 historic posts: Word Match 95, GRS 99, ClickBid 39, Oliver 5;
  122 brand beliefs; audit clean), learning trigger back on (a4d2395). All 122 brand judgements
  refused `insufficient_evidence` -- REQ-005 working, not a fault.
- Stage 1 (66f2d31): migration 037, posteriors/playbook writers and readers, pooling with the
  genre discount (`pooling_cross_genre_factor: 0.25`, OPERATOR-CONFIRMED 2026-10-26).
- Stage 2 (2a1bc49, fix 93d9f18): per-brand scoring sweep, two-level fold (brand row + portfolio
  row, one transaction, per-brand winsorization), `AssetBackfillPending` refusal until the backfill
  has run, pooled brand playbook entries (`refresh_brand_playbook`), genre map (`learning_genre:`),
  `ops/backfill_asset_posteriors.py`. **Deviation from section 5 step 3:** the backfill groups
  history by `run_id` and pools each group WHOLE before splitting by brand, because that is how
  the portfolio rows were counted; a per-(run, brand) recount would disagree with them wherever
  the shared 5% cap changed a success flag.
- Stage 4 (branch `feat/per-brand-learning-stage4`): readers switched. `learning.playbook.
  brand_beliefs` is the one decision -- a brand reads its own entries only; a brand with none
  borrows portfolio entries for `BRAND_NEUTRAL_ATTRIBUTES` only, under `BORROWED_HEADER`
  (decision 2); `asset_id=None` is the portfolio only. `playbook_prompt_region`,
  `attribute_beliefs_region` and `creative_intel` go through it. Both strategy bandit sites build
  `scope='asset'` for the run's brand (one per brand in the weekly tick).

## 0. Verified current state (code-read 2026-10-22)

- `orchestrator/stages/learning_stage.py::run_posteriors` writes every playbook entry
  `scope="global"`, `asset_id` NULL. Its docstring names the schema limit: `posteriors` has no
  asset key.
- `learning/scoring.py::fold_scored_publications` calls `update_posterior(scope="global")`;
  `build_reward_pool` winsorizes over the mixed-brand batch; `_unscored_candidates` has no asset
  filter, so the FIRST asset's weekly run scores the whole portfolio and the rest score 0
  (measured in runs 6245-6248, 7685-7690).
- `posteriors` (002): `scope CHECK IN ('global','platform','channel')`; 014 added
  `prior_source/prior_alpha/prior_beta`; 015 unique `(scope, attribute, value)`.
- `posterior_folds` (016) keyed on `publication_id`; `run_id` nullable forensic column.
- `playbook` (002/014/029) already HAS `asset_id`. Live uniqueness
  `uq_playbook_live_scope_hypothesis(scope, hypothesis) WHERE superseded_by IS NULL` — no asset
  dimension. **Latent bug:** `write_playbook_entry`'s supersede path does
  `UPDATE ... SET asset_id = %s`, which would re-home a live GLOBAL row onto an asset if ever
  called with an asset_id. Must be fixed before any asset-scoped write.
- `config/invariants.yaml`: `pooling_shrinkage_k: 20`, `competitor_prior_weight: 3`, both pinned
  in `tests/test_governance_baseline.py`.
- `ConfidenceBandit` reads `n_obs` at `CONFIDENCE_SCOPE="global"`; the weekly tick
  (`strategy_stage.py` ~L1567) builds ONE bandit for all assets; the cascade path one at ~L1428.
- `playbook_prompt_region`, `attribute_beliefs_region`, `creative_intel._entries` all include
  `asset_id IS NULL` entries for every asset — today that is everything, which is why GRS and
  Word Match render identical beliefs with each other's hook names.
- Rules W/R/D (`tests/test_playbook_writer.py`): only `learning/posteriors.py` and
  `learning/playbook.py` may touch the statistical columns. The backfill script must go through
  their functions and contain no SQL on `posteriors`/`playbook`.

## 1. Hierarchy

**portfolio (`global`) → asset (`asset`)** now. A channel is already asset × platform, so the
third level is the existing `channel` scope keyed by `channel_id` — DEFERRED: ~205 scores over 4
assets is ~3-5 observations per channel × attribute × value, i.e. almost pure prior.
`composite_score` is already a within-channel percentile, so platform effects are largely
normalised away. Trigger to add it: most of an asset's attribute values reach own `n_obs >= k`
on at least one channel.

The `platform` scope (cross-brand, per platform) cuts ACROSS asset rather than nesting under it.
Drop it from the scope chain and from the CHECK (0 rows today).

## 2. Migration `db/migrations/037_per_asset_posteriors.sql` (sketch)

```sql
-- posteriors: asset key + scope vocabulary
ALTER TABLE posteriors ADD COLUMN IF NOT EXISTS asset_id BIGINT REFERENCES assets(id) ON DELETE RESTRICT;
ALTER TABLE posteriors DROP CONSTRAINT IF EXISTS posteriors_scope_check;   -- verify actual name first
ALTER TABLE posteriors ADD CONSTRAINT posteriors_scope_vocabulary
  CHECK (scope IN ('global','asset','channel'));
ALTER TABLE posteriors ADD CONSTRAINT posteriors_scope_key_shape
  CHECK ((scope = 'global' AND asset_id IS NULL) OR (scope IN ('asset','channel') AND asset_id IS NOT NULL));
-- asset rows are own-evidence only; competitor seeds live at global only
ALTER TABLE posteriors ADD CONSTRAINT posteriors_asset_rows_uninformative
  CHECK (scope = 'global' OR prior_source = 'uninformative');
-- uniqueness: two partial indexes (PG13-safe; ON CONFLICT infers via WHERE)
DROP INDEX IF EXISTS uq_posteriors_scope_attribute_value;
CREATE UNIQUE INDEX uq_posteriors_global_key ON posteriors (scope, attribute, value) WHERE asset_id IS NULL;
CREATE UNIQUE INDEX uq_posteriors_asset_key  ON posteriors (scope, asset_id, attribute, value) WHERE asset_id IS NOT NULL;
ALTER TABLE posteriors DROP CONSTRAINT posteriors_prior_source_vocabulary;
ALTER TABLE posteriors ADD CONSTRAINT posteriors_prior_source_vocabulary
  CHECK (prior_source IN ('uninformative','competitor','portfolio'));

-- playbook: live-row uniqueness per asset; prior weight travels with the number
DROP INDEX IF EXISTS uq_playbook_live_scope_hypothesis;
CREATE UNIQUE INDEX uq_playbook_live_global ON playbook (scope, hypothesis)
  WHERE superseded_by IS NULL AND asset_id IS NULL;
CREATE UNIQUE INDEX uq_playbook_live_asset  ON playbook (scope, asset_id, hypothesis)
  WHERE superseded_by IS NULL AND asset_id IS NOT NULL;
ALTER TABLE playbook ADD COLUMN IF NOT EXISTS prior_pseudo_obs DOUBLE PRECISION NOT NULL DEFAULT 0;
ALTER TABLE playbook DROP CONSTRAINT <evidence_source check>;  -- add 'own_pooled'
ALTER TABLE playbook ADD CONSTRAINT playbook_evidence_source_vocabulary
  CHECK (evidence_source IN ('own','competitor_prior','blended','own_pooled'));

-- fold ledger: record when a publication's ASSET level was counted
ALTER TABLE posterior_folds ADD COLUMN IF NOT EXISTS asset_folded_at TIMESTAMPTZ;   -- NULL = backfill pending
```

Header comment records pre-migration row counts measured read-only on the day (015/016
precedent). No asset rows exist yet, so the new indexes cannot fail to build.

## 3. Pooling math

For asset `a`, belief `attribute=value`:

- **Stored asset row (own only):** `alpha_a = 1 + s_a`, `beta_a = 1 + f_a`, `n_a = s_a + f_a`,
  prior Beta(1,1).
- **Stored global row:** own mass `S = alpha_g - prior_alpha_g`, `F = beta_g - prior_beta_g`,
  `N = n_g`. Invariant: `S = Σ s_a`, `F = Σ f_a`.
- **Leave-one-out:** `S₋a = S - s_a`, `F₋a = F - f_a`, `N₋a = N - n_a`,
  `p₋a = (prior_alpha_g + S₋a) / (prior_alpha_g + prior_beta_g + N₋a)`.
- **Prior strength:** `m = min(k, N₋a)`, `k = pooling_shrinkage_k` (20, already pinned).
- **Pooled prior:** `prior_alpha = 1 + m·p₋a`, `prior_beta = 1 + m·(1 − p₋a)`,
  `prior_source = 'portfolio'`.
- **Pooled posterior (computed at READ time, never stored):** `alpha = prior_alpha + s_a`,
  `beta = prior_beta + f_a`, `n_obs = n_a`. Mean ≈ `w·own + (1−w)·p₋a`, `w = n_a/(n_a+m)` —
  REQ-022's existing `shrunk_rate` formula, so both tell one story.

Why:
- **Leave-one-out:** otherwise a brand's own posts count twice (prior + likelihood); for GRS,
  which dominates the pool, that is pooling toward itself.
- **Cap at k:** uncapped empirical-Bayes sets `m ≈ N₋a` (~150 obs, mostly GRS) and chess would
  need ~150 posts before its own data outweighed gin rummy. Capping makes the prior worth one
  evidence-threshold of data (REQ-005 is ~20-30); after `k` own posts the brand weighs its own
  data equally, and dominates from then on; the prior does not tighten as brands are added.
- **`m ≤ N₋a`:** a prior never claims more evidence than exists; `N₋a = 0` → `m = 0`.
- Diagnostic only: method-of-moments between-asset dispersion `m̂` recorded in stage output,
  not used (four assets make it noise). Could become `m = min(k, m̂)` at 6+ assets.

**REQ-006 holds unchanged:** `learning/evidence.py::own_evidence` already subtracts
`prior_alpha/prior_beta`, so borrowed mass never counts toward validation and `n_obs` stays
own-only. `evidence.py` stays the ONE subtraction site.

## 4. Code changes

**`learning/posteriors.py`**
- `POSTERIOR_SCOPES = ("global","asset","channel")`; `SCOPE_CHAIN = ("channel","asset","global")`.
- `PRIOR_SOURCE_PORTFOLIO = "portfolio"`; `PosteriorRecord.asset_id`.
- `read_posterior(..., asset_id=None)` with `asset_id IS NOT DISTINCT FROM %s`; refuse a
  scope/asset_id mismatch.
- `update_posterior(..., asset_id=None)`: two plain literal SQL strings (Rule D), one per partial
  index, `FOR UPDATE` kept.
- `seed_prior`: refuse non-global scope (`PriorScopeRefused`).
- New `read_pooled_posterior(conn, *, asset_id, attribute, value, k=None)` → record + `m`,
  `p₋a`, `N₋a`, `own_n`; `None` when the asset row is absent (missing is not zero).
- New `audit_hierarchy(conn)` → per-key Σ asset own mass vs global own mass discrepancies.
- New `backfill_asset_level(conn, tallies, *, run_tag)`: the only backfill write path; refuses if
  any asset row exists for a key (one-way door, like `seed_prior`).
- `shrunk_rate`: walk asset → global, drop the platform walk.
- `ConfidenceBandit(conn, *, asset_id)`: reads the asset row's OWN `n_obs`, never pooled mass
  (T-06-11); cache key `(asset_id, attr, value)`; `as_output` includes `asset_id`.

**`learning/scoring.py`**
- `_unscored_candidates(conn, asset_id=None)`: join channels/assets;
  `AND (%s::bigint IS NULL OR c.asset_id = %s OR a.status <> 'active')` (orphan sweep for
  paused assets).
- `fold_scored_publications`: resolve each publication's asset; `build_reward_pool` PER ASSET
  partition (per-brand winsorization); tally `(asset_id, attr, value)`; in the one existing
  transaction update asset row then global row; ledger sets `asset_folded_at = now()`;
  `BeliefUpdate.asset_id`.

**`orchestrator/stages/learning_stage.py`**
- `run_scoring` passes `_run_asset_id`. `run_posteriors`: sweep filtered to the run's asset +
  inactive assets; per asset update → `read_pooled_posterior` → CI on the pooled Beta →
  `write_playbook_entry(scope="asset", asset_id=a, posterior_prob=pooled.mean, n_obs=own_n,
  prior_pseudo_obs=m, evidence_source="own_pooled")` → judge with `own_evidence(pooled)`.
  Global entries written and judged exactly as today (portfolio level). Output adds `by_asset`,
  `orphans_scored`, `pooling`. Rewrite the docstring's "SCHEMA LIMIT" paragraph.

**`learning/playbook.py`**
- `EVIDENCE_SOURCE_OWN_POOLED`; `PlaybookEntry.prior_pseudo_obs`.
- `write_playbook_entry`: live lookup on `scope`, `asset_id IS NOT DISTINCT FROM`, `hypothesis`;
  **remove `asset_id = %s` from the supersede UPDATE** (re-homing bug).
- `judge_playbook_entry(..., asset_id=None)`.
- `playbook_prompt_region(conn, *, asset_id)`: asset entries only; `asset_id=None` → global only,
  never all assets. `attribute_beliefs_region`: asset entries only.
- `render_for_agent_context`: `n_obs=4 own; prior worth 20 obs from other brands (portfolio)` —
  posterior, CI, n AND borrowed weight travel together.

**Other**
- `learning/creative_intel.py::_entries`: `e.asset_id == asset_id`; optional separately labelled
  "portfolio-wide (other brands)" section for brand-neutral attributes only.
- `orchestrator/stages/strategy_stage.py`: bandit per asset at ~L1428 and inside the asset loop
  at ~L1567.
- `generation/copy.py::_attribute_learnings`: no signature change; inherits asset-only.
- `strategy/`: untouched (seam rule — strings/callables only).
- New `ops/backfill_asset_posteriors.py` (no governed-table SQL).
- Audit `ops/learning_readiness.py`, `learning/team_view.py`, dashboard for per-asset `n_obs`.

## 5. Backfill

1. Pre-flight (read-only): count `post_scores` (expect 205), `posterior_folds`, global
   `posteriors`, playbook (expect 245, all `asset_id` NULL). No learning run running.
   Operator disables `learning_trigger_enabled` for the window. `ops/backup.py`.
2. Apply 037 via `db.migrate`.
3. `python -m ops.backfill_asset_posteriors --dry-run`: group folded publications by
   `(posterior_folds.run_id, asset_id)`; `build_reward_pool` per group (same veto, same
   winsorization); tally per `(asset, attr, value)`; report recomputed-global vs stored-global
   diff for every key. Expected 0 — **measure, do not assume**.
4. `--apply`, one transaction: `backfill_asset_level`, set `asset_folded_at`, write asset
   playbook entries as `hypothesis` then judge. Abort on any non-zero diff or any
   `audit_hierarchy` discrepancy. Idempotent via `asset_folded_at`.
5. Verify: `audit_hierarchy` empty; `own_evidence` passes on every asset/pooled record;
   `creative_intel refresh` differs for GRS vs Word Match and WM shows no GRS hooks; weekly-tick
   bandit reports per-asset `posteriors_found`.
6. Existing global rows stay as the portfolio level, still folded and judged, no longer shown in
   asset prompts.
7. Re-enable the trigger.

## 6. Tests

New (`tests/test_per_asset_pooling.py`, `tests/test_backfill_asset_posteriors.py`):
- Closed-form pooled mean/CI on hand values (GRS s=120 f=30, chess s=6 f=24, k=20).
- Chess not drowned: GRS 150 obs @0.8, chess 30 obs @0.2 → chess pooled mean < 0.5.
- `m ≤ k`, `m ≤ N₋a`, `N₋a = 0 → m = 0`; leave-one-out never includes own counts.
- `own_evidence(pooled)` = `1+s_a, 1+f_a, n_a`; a zero-post brand refuses on sufficiency even
  with pooled mean > 0.8.
- `seed_prior` refuses asset scope; DB CHECK refuses an informative asset row.
- Fold writes both levels atomically; interrupted re-entry double-counts neither;
  `audit_hierarchy` stays empty.
- Scoring per asset (A scores A + orphans; B scores B).
- Asset write never touches the global live row or another asset's (re-homing bug).
- WM prompt region contains no GRS-only values; `asset_id=None` renders global only.
- Bandit ranks on asset own `n_obs`; one weekly tick builds a bandit per asset.
- Backfill dry-run reproduces stored global exactly on constructed history; apply idempotent.
- Vocabulary three-way agreement for `'portfolio'`/`'own_pooled'` (Python, 037 text, live CHECK).

Existing tests likely affected:
- `tests/test_posteriors.py` (SCOPE_CHAIN literal, parent-scope, platform-walk, uniqueness,
  racing insert, bandit/signal tests ~L941-1124, `__all__` ~L906)
- `tests/test_schema_port.py` (posteriors +`asset_id`, playbook +`prior_pseudo_obs`)
- `tests/test_playbook_lifecycle.py` (index name, supersede, region tests ~L274+)
- `tests/test_playbook_writer.py` (vocabulary tests reading 014's CHECK)
- `tests/test_learning_cycle.py`, `tests/test_learning_loop_closure.py`,
  `tests/test_learning_scoring.py`, `tests/test_learning_evidence.py`,
  `tests/test_calendar_allocator.py`, `tests/test_strategy_stage_full.py`,
  `tests/test_creative_intel.py`, `tests/test_dashboard_performance.py`,
  `tests/test_dashboard_team.py`, `tests/test_spend_guard.py`, `tests/test_strategy_cycle.py`,
  `tests/seeded_learning.py`
- Must stay green unchanged: `tests/test_governance_baseline.py` (if `k` is reused), the
  strategy-imports-nothing-from-learning seam test, the no-model-call scan, Rules W/R/D.

## 7. Rollout and risk

Order: (1) 037 + writer/reader changes behind tests → (2) fold/scoring changes (global level
unchanged in value) → (3) backfill in a paused window → (4) switch prompt, creative-intel and
bandit readers to asset level LAST. If (3) aborts, global behaviour is unchanged and asset readers
fall back to "no brand learnings yet".

- Bandit: smaller per-asset `n_obs` → more combinations score 0, more weeks `declined`. Honest.
  REQ-012's slot count is untouched.
- Fewer validations: asset own `n` ≈ ¼ of pooled `n`. Correct direction.
- Global rows are touched by every asset fold; runs are sequential and `FOR UPDATE` serialises.
- Laundering risk: a pooled mean near 0.80 could validate an asset rule partly on other brands'
  outcomes → open question 1.

## 8. Open questions for the operator

1. Validating an asset rule: must its OWN-only mean also clear `playbook_rule_threshold`?
   Recommended: require both.
2. A brand with no posts (chess at launch): recommended to show portfolio beliefs only for
   brand-neutral attributes (`format`, `length_bucket`, `time_block`, `cta_type`), labelled as
   other brands' data — never `hook_type`/`topic_cluster`.
3. Discount the prior across genres (chess vs card/word games)? E.g. a genre level, or a
   relatedness factor on `m`.
4. Add `channel_id`/the channel level now (cheaper schema churn) or when data supports it?
5. Reuse `pooling_shrinkage_k` (20) as the prior cap, or a separately pinned key?
6. Winsorization unit becomes per-brand per run — confirm that is the intended reading of REQ-019.
7. Check the Supabase server version for `NULLS NOT DISTINCT` (optional; partial indexes work).

### Decisions (operator 2026-10-25: "accept all")

1. **Both.** An asset rule is `validated` only when the pooled posterior AND the asset's own-only
   posterior each clear `playbook_rule_threshold`.
2. **Neutral attributes only.** A zero-post brand sees portfolio beliefs for `format`,
   `length_bucket`, `time_block` and `cta_type`, labelled as other brands' data; never
   `hook_type` or `topic_cluster`.
3. **Discount across genres.** A relatedness factor on `m`: full weight within a genre (card:
   ginrummysuper, oliver-vip-gin; word: word-match; chess: blitzmate, e4-chess-trainer),
   reduced across genres. The factor itself is a prior to test, not a fact.
4. **Channel level later**, when per-channel n supports it; the schema leaves room for it.
5. Settled in the build: reuse `pooling_shrinkage_k` (20) as the prior cap.
6. Settled in the build: winsorize per brand per run (the REQ-019 reading).
7. Settled: the server is Postgres 17.6, so `NULLS NOT DISTINCT` is available.
