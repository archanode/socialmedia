-- 037: beliefs per BRAND, with the portfolio kept as the level above them.
--
-- 2026-10-25. `.planning/PLAN-per-brand-learning.md`, operator "accept all".
--
-- THE DEFECT THIS STARTS TO CLOSE
-- ---------------------------------------------------------------------------
-- `posteriors` has no asset key, so every belief the learning loop has ever
-- written is `scope='global'`: one pool for gin rummy, a word game, two chess
-- apps and a VIP club. The prompts then render the SAME beliefs to every brand,
-- which is why Word Match was shown Gin Rummy Super's hook names. This
-- migration gives a belief somewhere to say WHICH brand it is about. Nothing
-- writes an asset row yet; the fold and the backfill come after it.
--
-- MEASURED READ-ONLY ON PRODUCTION BEFORE WRITING (2026-10-25, 015/016's
-- precedent): posteriors 94 rows, every one scope='global',
-- prior_source='uninformative'; playbook 296 rows (94 live), every one
-- scope='global', asset_id NULL, evidence_source='own'; posterior_folds 238;
-- post_scores 238. No 'platform' or 'channel' row exists, so narrowing the
-- vocabulary below cannot fail, and no asset row exists, so the new unique
-- indexes cannot fail to build. Server: PostgreSQL 17.6.
--
-- THE SCOPE VOCABULARY IS ('global', 'asset') -- 'platform' AND 'channel' GO
-- ---------------------------------------------------------------------------
-- 'platform' cut ACROSS brands (Instagram-for-everyone), which is the pooling
-- this migration exists to stop doing, and it never had a writer. 'channel'
-- never had a writer either, and it never had a CHANNEL KEY: a row saying
-- "scope=channel" could not say which channel, so it was a level nothing could
-- populate honestly. The operator chose (decision 4) to add the channel level
-- when per-channel n supports it -- that will be a migration adding
-- `channel_id` AND the scope word together, which is the only order in which
-- the word means something.
--
-- WHY TWO PARTIAL UNIQUE INDEXES, not one NULLS NOT DISTINCT index
-- ---------------------------------------------------------------------------
-- Both work on 17.6. The partial pair is chosen because each writer then names
-- its conflict target by the predicate that defines its level
-- (`ON CONFLICT (scope, attribute, value) WHERE asset_id IS NULL`), so a
-- global write can never be inferred onto an asset row's index or vice versa.
--
-- THIS IS NOT BACKWARD COMPATIBLE WITH THE PRE-037 WRITER, deliberately. The
-- old `update_posterior` names `ON CONFLICT (scope, attribute, value)` with no
-- predicate, which no partial index can satisfy. The code and this file ship
-- together: apply 037 with the build that knows about it, while no learning run
-- is in progress.
ALTER TABLE posteriors
    ADD COLUMN IF NOT EXISTS asset_id BIGINT REFERENCES assets(id) ON DELETE RESTRICT;

ALTER TABLE posteriors DROP CONSTRAINT IF EXISTS posteriors_scope_check;
ALTER TABLE posteriors DROP CONSTRAINT IF EXISTS posteriors_scope_vocabulary;
ALTER TABLE posteriors
    ADD CONSTRAINT posteriors_scope_vocabulary
        CHECK (scope IN ('global', 'asset'));

-- The key has the shape its scope says it has: a global belief belongs to no
-- brand, an asset belief to exactly one.
ALTER TABLE posteriors DROP CONSTRAINT IF EXISTS posteriors_scope_key_shape;
ALTER TABLE posteriors
    ADD CONSTRAINT posteriors_scope_key_shape
        CHECK ((scope = 'global') = (asset_id IS NULL));

-- An asset row holds that brand's OWN evidence on a Beta(1,1) and nothing
-- else. The portfolio prior it is pooled with is computed at READ time and
-- never stored, and a competitor seed may only ever enter at the global level
-- (06-RESEARCH A3: one door for third-party evidence). Enforced here so a
-- second door cannot be opened by a writer that forgot.
ALTER TABLE posteriors DROP CONSTRAINT IF EXISTS posteriors_asset_rows_uninformative;
ALTER TABLE posteriors
    ADD CONSTRAINT posteriors_asset_rows_uninformative
        CHECK (
            scope = 'global'
            OR (prior_source = 'uninformative' AND prior_alpha = 1 AND prior_beta = 1)
        );

-- 'portfolio' is the provenance a POOLED record reports (`read_pooled_posterior`).
-- It is in the stored vocabulary so the Python constant, this file and the live
-- CHECK agree three ways, as the 014 vocabulary test requires; the rule above
-- keeps it off every stored asset row.
ALTER TABLE posteriors DROP CONSTRAINT IF EXISTS posteriors_prior_source_vocabulary;
ALTER TABLE posteriors
    ADD CONSTRAINT posteriors_prior_source_vocabulary
        CHECK (prior_source IN ('uninformative', 'competitor', 'portfolio'));

DROP INDEX IF EXISTS uq_posteriors_scope_attribute_value;
CREATE UNIQUE INDEX IF NOT EXISTS uq_posteriors_global_key
    ON posteriors (scope, attribute, value) WHERE asset_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_posteriors_asset_key
    ON posteriors (scope, asset_id, attribute, value) WHERE asset_id IS NOT NULL;

-- ---------------------------------------------------------------------------
-- playbook: one live row per belief PER BRAND, and the prior weight travels
-- ---------------------------------------------------------------------------
-- `asset_id` has existed since 002 and nothing has ever set it. The live-row
-- index had no asset dimension, so a second brand's entry for the same
-- hypothesis would have superseded the first brand's -- and the writer's
-- supersede path re-homed the live row onto whichever asset wrote last. Both
-- are closed here and in `learning/playbook.py` together.
ALTER TABLE playbook DROP CONSTRAINT IF EXISTS playbook_scope_key_shape;
ALTER TABLE playbook
    ADD CONSTRAINT playbook_scope_key_shape
        CHECK ((scope = 'asset') = (asset_id IS NOT NULL));

DROP INDEX IF EXISTS uq_playbook_live_scope_hypothesis;
CREATE UNIQUE INDEX IF NOT EXISTS uq_playbook_live_global
    ON playbook (scope, hypothesis)
 WHERE superseded_by IS NULL AND asset_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_playbook_live_asset
    ON playbook (scope, asset_id, hypothesis)
 WHERE superseded_by IS NULL AND asset_id IS NOT NULL;

-- How many observations' worth of OTHER brands' evidence the posterior on this
-- row borrowed. REQ-006 says a belief travels with its n; a pooled belief's n
-- is its own posts only, so without this column "posterior 0.81, n=4" would
-- hide that twenty observations of somebody else's audience are holding it up.
-- 0 for every own-only and every existing row.
ALTER TABLE playbook
    ADD COLUMN IF NOT EXISTS prior_pseudo_obs DOUBLE PRECISION NOT NULL DEFAULT 0;
ALTER TABLE playbook DROP CONSTRAINT IF EXISTS playbook_prior_pseudo_obs_nonnegative;
ALTER TABLE playbook
    ADD CONSTRAINT playbook_prior_pseudo_obs_nonnegative
        CHECK (prior_pseudo_obs >= 0);

ALTER TABLE playbook DROP CONSTRAINT IF EXISTS playbook_evidence_source_vocabulary;
ALTER TABLE playbook
    ADD CONSTRAINT playbook_evidence_source_vocabulary
        CHECK (evidence_source IN ('own', 'competitor_prior', 'blended', 'own_pooled'));

-- ---------------------------------------------------------------------------
-- posterior_folds: when a publication's ASSET level was counted
-- ---------------------------------------------------------------------------
-- NULL = this publication's evidence is in the global row but not yet in its
-- brand's row (every one of the 238 today, until the backfill runs). The
-- backfill sets it, and the fold sets it in the same transaction as both
-- updates from then on, so "counted once at each level" is a column a query
-- can check rather than a property of code nobody re-reads.
ALTER TABLE posterior_folds
    ADD COLUMN IF NOT EXISTS asset_folded_at TIMESTAMPTZ;
