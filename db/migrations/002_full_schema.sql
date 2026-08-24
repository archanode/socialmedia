-- 002_full_schema.sql
--
-- The remainder of MEDIA_SYSTEM_BRIEF.md §B5, ported to Postgres. Migration 001
-- shipped the ops group (pipeline_runs, pipeline_stages, dead_letter, events);
-- this file ports everything else: assets/channels/accounts, the research group,
-- the versioned strategy group, content, publish & measure, learning, and the
-- two remaining ops tables (agent_runs, cost_ledger).
--
-- =========================================================================
-- PORTING RULES APPLIED HERE (D-06 -- the brief stays readable as docs)
-- =========================================================================
--
--   * Table and column names are EXACTLY as §B5 writes them. Nothing is
--     renamed for tidiness. If the brief says `uuid`, the column is `uuid`.
--
--   * `BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY` replaces SQLite's
--     implicit rowid. GENERATED ALWAYS (not BY DEFAULT) makes an accidental
--     explicit-id INSERT an error rather than a silent sequence desync.
--     Two tables -- content_attributes and post_scores -- are written in §B5
--     WITHOUT an `id`, keyed on their parent instead; that is faithful, so
--     they get a natural PK on the parent id rather than an invented one.
--
--   * REAL is split BY MEANING, never ported mechanically. This is the single
--     highest-value catch of the schema research:
--        - money        -> NUMERIC(10,4)      exact decimal, no drift
--        - statistics   -> DOUBLE PRECISION   genuinely continuous
--     A ledger summed in binary floating point drifts, and the spend cap is
--     the circuit breaker the whole system's autonomy rests on. The money
--     columns are cost_ledger.amount_usd, generation_jobs.cost_usd and
--     agent_runs.cost_usd. tests/test_schema_port.py asserts the split from
--     information_schema so a later "cleanup" cannot quietly reintroduce it.
--
--   * Every timestamp is TIMESTAMPTZ, never bare TIMESTAMP -- this machine,
--     Supabase's servers and any future collaborator are not guaranteed to
--     share a timezone.
--
--   * `*_json` columns and the other collection-shaped columns (evidence_refs,
--     tags, platform_handles, kpi_json, design_json, ...) are JSONB, not JSON:
--     indexable, containment-queryable, stored decomposed.
--
--   * Enum-flavoured columns are TEXT + CHECK, not native ENUM -- ALTER TYPE
--     ... ADD VALUE has sharp edges, a CHECK constraint is a one-line swap.
--
--     A CHECK is added ONLY where §B5 actually writes the vocabulary in its
--     `col[a|b|c]` shorthand. Columns the brief leaves open -- assets.status,
--     channels.status, channels.follower_tier, channels.autonomy_level,
--     accounts.status, tactics.status, content_items.status,
--     generation_jobs.status, experiments.status, playbook.scope,
--     approvals.decision -- are plain TEXT. Inventing a vocabulary for them
--     here would fabricate governance that no requirement has defined yet and
--     would need a data migration to correct. `autonomy_level` in particular
--     belongs to REQ-028 (Phase 7), which is where the graduation ladder is
--     specified; its CHECK lands there, with the code that drives it.
--     (publications.status is the one exception: its vocabulary comes from
--     the phase research DDL, not from §B5's shorthand.)
--
--   * Ordering: tables are created in §B5's own order so this file reads
--     alongside the brief. The three foreign keys that point BACKWARDS in that
--     order (pipeline_runs -> assets, research_findings -> agent_runs,
--     content_variants -> generation_jobs) are attached in one clearly marked
--     section at the bottom rather than by shuffling the tables.

-- ===========================================================================
-- ASSETS, CHANNELS, ACCOUNTS
-- ===========================================================================

-- assets(id, slug, name, vertical, audience, goal, voice_ref, status, created_at)
CREATE TABLE IF NOT EXISTS assets (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    -- UNIQUE is an addition beyond §B5's literal text. A slug is a natural
    -- key -- two assets sharing one makes every per-asset spend sum, strategy
    -- lookup and config file ambiguous. Recorded here as an addition rather
    -- than left to look like it was in the brief.
    slug       TEXT NOT NULL UNIQUE,

    name       TEXT NOT NULL,
    vertical   TEXT,
    audience   TEXT,
    goal       TEXT,
    voice_ref  TEXT,
    status     TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- channels(id, asset_id, platform, handle, follower_tier, autonomy_level, status)
CREATE TABLE IF NOT EXISTS channels (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    asset_id       BIGINT NOT NULL REFERENCES assets(id) ON DELETE RESTRICT,
    platform       TEXT NOT NULL,
    handle         TEXT NOT NULL,
    follower_tier  TEXT,

    -- REQ-028 owns this column's vocabulary and its transitions (Phase 7).
    -- Whatever reads it must treat an unrecognised value as the GATED state,
    -- never as unattended -- the unsafe direction must not be the default.
    autonomy_level TEXT,

    status         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_channels_asset ON channels (asset_id);

-- accounts(id, channel_id, credential_ref, token_expires_at, status)
CREATE TABLE IF NOT EXISTS accounts (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    channel_id       BIGINT NOT NULL REFERENCES channels(id) ON DELETE RESTRICT,

    -- A REFERENCE to a credential, never the credential. Tokens live in
    -- Windows Credential Manager (D-22); this column holds the keyring entry
    -- name that locates them. Anything that writes an actual secret here has
    -- moved the secret into a database the service-role key reads freely.
    credential_ref   TEXT NOT NULL,

    token_expires_at TIMESTAMPTZ,
    status           TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_accounts_channel ON accounts (channel_id);

-- ===========================================================================
-- RESEARCH
-- ===========================================================================

-- competitors(id, asset_id, name, platform_handles, median_views, last_scraped_at)
CREATE TABLE IF NOT EXISTS competitors (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    asset_id         BIGINT NOT NULL REFERENCES assets(id) ON DELETE RESTRICT,
    name             TEXT NOT NULL,

    -- Plural in the brief: one competitor, many platform handles. JSONB rather
    -- than a delimited TEXT blob nobody can query.
    platform_handles JSONB NOT NULL DEFAULT '[]',

    -- Statistic, not money.
    median_views     DOUBLE PRECISION,

    last_scraped_at  TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_competitors_asset ON competitors (asset_id);

-- competitor_posts(id, competitor_id, platform, url, captured_json,
--                  outlier_score, tags_json, posted_at, scraped_at)
CREATE TABLE IF NOT EXISTS competitor_posts (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    competitor_id BIGINT NOT NULL REFERENCES competitors(id) ON DELETE RESTRICT,
    platform      TEXT NOT NULL,
    url           TEXT NOT NULL,
    captured_json JSONB NOT NULL DEFAULT '{}',
    outlier_score DOUBLE PRECISION,
    tags_json     JSONB NOT NULL DEFAULT '[]',
    posted_at     TIMESTAMPTZ,
    scraped_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_competitor_posts_competitor
    ON competitor_posts (competitor_id, posted_at DESC);

-- research_findings(id, asset_id, source_type, source_url, summary, tags,
--                   confidence, discovered_at, agent_run_id)
CREATE TABLE IF NOT EXISTS research_findings (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    -- Nullable: portfolio-level research is not attributable to one asset.
    asset_id      BIGINT REFERENCES assets(id) ON DELETE RESTRICT,

    source_type   TEXT NOT NULL,
    source_url    TEXT,
    summary       TEXT,
    tags          JSONB NOT NULL DEFAULT '[]',

    -- Statistic (a 0..1 confidence), not money.
    confidence    DOUBLE PRECISION,

    discovered_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    -- FK attached at the bottom of this file: agent_runs is created later, in
    -- §B5's own ordering.
    agent_run_id  BIGINT
);

CREATE INDEX IF NOT EXISTS idx_research_findings_asset
    ON research_findings (asset_id, discovered_at DESC);

-- trend_signals(id, platform, kind[sound|hashtag|format|topic], identifier,
--               uses_48h, uses_30d, velocity_ratio, stage[rising|peak|saturated],
--               detected_at)
CREATE TABLE IF NOT EXISTS trend_signals (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    platform       TEXT NOT NULL,
    kind           TEXT NOT NULL
                   CHECK (kind IN ('sound','hashtag','format','topic')),
    identifier     TEXT NOT NULL,
    uses_48h       BIGINT,
    uses_30d       BIGINT,

    -- Statistic: a ratio of two counts.
    velocity_ratio DOUBLE PRECISION,

    stage          TEXT NOT NULL
                   CHECK (stage IN ('rising','peak','saturated')),
    detected_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_trend_signals_lookup
    ON trend_signals (platform, kind, detected_at DESC);

-- ===========================================================================
-- STRATEGY (versioned) -- REQ-027
-- ===========================================================================

-- strategies(id, asset_id, channel_id NULL, level[portfolio|asset|channel|domain],
--            version, parent_version_id, constraints_json, hypotheses_json,
--            status[draft|challenger|active|superseded|rolled_back],
--            created_by_agent, evidence_refs, created_at)
--
-- This table carries REQ-027's whole verification contract, and both halves of
-- it are enforced HERE rather than in application code:
--
--   1. "the parent chain is walkable to root" -- parent_version_id is a real
--      self-referencing FK, so a chain can only ever point at rows that exist.
--      The walk itself is a recursive CTE (see tests/test_strategies_schema.py).
--
--   2. "evidence_refs is non-empty for any strategy in `active` status" -- a
--      CHECK constraint, not a validation function someone can forget to call.
--      An unevidenced active strategy is the exact failure the requirement
--      exists to prevent, so the database refuses to hold one at all.
--
-- ON DELETE RESTRICT is deliberate. Nothing in the requirements ever hard-
-- deletes a strategy -- rollback is a status transition (REQ-023), not a
-- delete -- so RESTRICT should never fire in practice. Its job is to turn an
-- accidental DELETE from a silent orphaning of history into a loud error.
CREATE TABLE IF NOT EXISTS strategies (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    asset_id          BIGINT NOT NULL REFERENCES assets(id) ON DELETE RESTRICT,

    -- NULL for portfolio- and asset-level strategies, per §B5's `channel_id NULL`.
    channel_id        BIGINT REFERENCES channels(id) ON DELETE RESTRICT,

    level             TEXT NOT NULL
                      CHECK (level IN ('portfolio','asset','channel','domain')),
    version           INT NOT NULL,
    parent_version_id BIGINT REFERENCES strategies(id) ON DELETE RESTRICT,
    constraints_json  JSONB NOT NULL DEFAULT '{}',
    hypotheses_json   JSONB NOT NULL DEFAULT '[]',
    status            TEXT NOT NULL
                      CHECK (status IN ('draft','challenger','active',
                                        'superseded','rolled_back')),
    created_by_agent  TEXT NOT NULL,
    evidence_refs     JSONB NOT NULL DEFAULT '[]',
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),

    -- Split into two constraints on purpose. jsonb_array_length() RAISES on a
    -- non-array input rather than returning 0, so folding the shape check into
    -- the emptiness check would surface REQ-027's violation as an obscure
    -- "cannot get array length of a scalar" instead of a named constraint.
    CONSTRAINT strategies_evidence_refs_is_array
        CHECK (jsonb_typeof(evidence_refs) = 'array'),

    CONSTRAINT strategies_active_needs_evidence
        CHECK (status <> 'active' OR jsonb_array_length(evidence_refs) > 0)
);

-- The recursive CTE walks parent_version_id upward one row at a time; without
-- this the walk is a sequential scan per level.
CREATE INDEX IF NOT EXISTS idx_strategies_parent
    ON strategies (parent_version_id);

CREATE INDEX IF NOT EXISTS idx_strategies_asset_status
    ON strategies (asset_id, status, version DESC);

-- tactics(id, strategy_id, owner_agent, description, target_kpi, mechanism,
--         eval_window_days, status, created_at)
CREATE TABLE IF NOT EXISTS tactics (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    strategy_id      BIGINT NOT NULL REFERENCES strategies(id) ON DELETE RESTRICT,
    owner_agent      TEXT NOT NULL,
    description      TEXT,
    target_kpi       TEXT,
    mechanism        TEXT,
    eval_window_days INT,
    status           TEXT NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_tactics_strategy ON tactics (strategy_id);

-- ===========================================================================
-- CONTENT
-- ===========================================================================

-- content_items(id, asset_id, tactic_id, uuid UNIQUE, kind, planned_for,
--               is_exploration BOOL, status, created_at)
CREATE TABLE IF NOT EXISTS content_items (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    asset_id       BIGINT NOT NULL REFERENCES assets(id) ON DELETE RESTRICT,
    tactic_id      BIGINT REFERENCES tactics(id) ON DELETE RESTRICT,

    -- gen_random_uuid() is core Postgres since 13 -- no pgcrypto extension
    -- needed on the 17.6 server this runs against. Defaulted rather than
    -- supplied by the caller so the stable external identifier exists from the
    -- instant the row does; REQ-001's idempotency work builds on it.
    uuid           UUID NOT NULL DEFAULT gen_random_uuid() UNIQUE,

    kind           TEXT NOT NULL,
    planned_for    TIMESTAMPTZ,
    is_exploration BOOLEAN NOT NULL DEFAULT false,
    status         TEXT NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_content_items_asset
    ON content_items (asset_id, planned_for);

-- The exploration floor (an invariant) is audited by counting these.
CREATE INDEX IF NOT EXISTS idx_content_items_exploration
    ON content_items (asset_id, created_at)
    WHERE is_exploration;

-- content_attributes(content_item_id, hook_type, format, topic_cluster,
--                    cta_type, length_bucket, time_block, uses_trend_audio,
--                    template_id)              -- written BEFORE publish
--
-- §B5 gives this table no `id` -- it is one row per content item, so
-- content_item_id IS the primary key. Keeping it that way (rather than adding a
-- surrogate id and a UNIQUE) is both faithful and stronger: the schema cannot
-- hold two attribute rows for one item.
--
-- "written BEFORE publish" is the load-bearing part: attributes recorded after
-- the fact would be chosen knowing the outcome, which is what makes the causal
-- analysis in Brief §A5 valid rather than retrofitted.
CREATE TABLE IF NOT EXISTS content_attributes (
    content_item_id  BIGINT PRIMARY KEY
                     REFERENCES content_items(id) ON DELETE RESTRICT,
    hook_type        TEXT,
    format           TEXT,
    topic_cluster    TEXT,
    cta_type         TEXT,
    length_bucket    TEXT,
    time_block       TEXT,
    uses_trend_audio BOOLEAN NOT NULL DEFAULT false,
    template_id      TEXT
);

-- content_variants(id, content_item_id, label, asset_path, caption_text,
--                  generation_job_id, qa_json, is_selected)
CREATE TABLE IF NOT EXISTS content_variants (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    content_item_id   BIGINT NOT NULL
                      REFERENCES content_items(id) ON DELETE RESTRICT,
    label             TEXT NOT NULL,
    asset_path        TEXT,
    caption_text      TEXT,

    -- FK attached at the bottom: content_variants and generation_jobs
    -- reference each other, so one direction has to be added after both exist.
    generation_job_id BIGINT,

    qa_json           JSONB NOT NULL DEFAULT '{}',
    is_selected       BOOLEAN NOT NULL DEFAULT false
);

CREATE INDEX IF NOT EXISTS idx_content_variants_item
    ON content_variants (content_item_id);

-- generation_jobs(id, variant_id, provider, model, request_json, cost_usd,
--                 status, started_at, completed_at, error)
CREATE TABLE IF NOT EXISTS generation_jobs (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    variant_id   BIGINT NOT NULL REFERENCES content_variants(id) ON DELETE RESTRICT,
    provider     TEXT NOT NULL,
    model        TEXT,
    request_json JSONB NOT NULL DEFAULT '{}',

    -- MONEY. NUMERIC, never DOUBLE PRECISION.
    cost_usd     NUMERIC(10,4) CHECK (cost_usd >= 0),

    status       TEXT NOT NULL,
    started_at   TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    error        TEXT
);

CREATE INDEX IF NOT EXISTS idx_generation_jobs_variant
    ON generation_jobs (variant_id);

-- ===========================================================================
-- PUBLISH & MEASURE
-- ===========================================================================

-- approvals(id, content_item_id, requested_at, decision, decided_at,
--           decided_via[telegram|dashboard|auto], notes)
CREATE TABLE IF NOT EXISTS approvals (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    content_item_id BIGINT NOT NULL
                    REFERENCES content_items(id) ON DELETE RESTRICT,
    requested_at    TIMESTAMPTZ NOT NULL DEFAULT now(),

    -- NULL while pending -- a row exists from the moment approval is requested.
    decision        TEXT,
    decided_at      TIMESTAMPTZ,

    -- Nullable for the same reason; a CHECK is not violated by NULL, so the
    -- vocabulary is still enforced the moment a decision is recorded.
    decided_via     TEXT CHECK (decided_via IN ('telegram','dashboard','auto')),

    notes           TEXT
);

CREATE INDEX IF NOT EXISTS idx_approvals_pending
    ON approvals (requested_at)
    WHERE decided_at IS NULL;

-- publications(id, content_item_id, channel_id, idempotency_key UNIQUE,
--              platform_post_id, ai_disclosed BOOL, status, published_at, error)
--
-- idempotency_key is a DETERMINISTIC derivation of (content_item_id, channel_id)
-- -- e.g. f"{content_item_id}:{channel_id}" -- never a random value. That is
-- what makes REQ-001 ("check publications for (content, channel) before any
-- platform API call") true BY CONSTRUCTION: a retry recomputes the same key and
-- collides on this UNIQUE constraint, instead of running a check-then-insert
-- that has its own TOCTOU window between the check and the POST.
--
-- The UNIQUE index is simultaneously the durability marker and the concurrency
-- mutex. An advisory lock cannot substitute for it -- advisory locks vanish on
-- disconnect, which is precisely the moment the marker must survive.
CREATE TABLE IF NOT EXISTS publications (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    content_item_id  BIGINT NOT NULL
                     REFERENCES content_items(id) ON DELETE RESTRICT,
    channel_id       BIGINT NOT NULL REFERENCES channels(id) ON DELETE RESTRICT,
    idempotency_key  TEXT NOT NULL UNIQUE,
    platform_post_id TEXT,
    ai_disclosed     BOOLEAN NOT NULL DEFAULT false,
    status           TEXT NOT NULL
                     CHECK (status IN ('pending','published','failed')),
    published_at     TIMESTAMPTZ,
    error            TEXT
);

CREATE INDEX IF NOT EXISTS idx_publications_channel
    ON publications (channel_id, published_at DESC);

-- metrics_timeseries(id, publication_id, metric_name, value, collected_at)
CREATE TABLE IF NOT EXISTS metrics_timeseries (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    publication_id BIGINT NOT NULL REFERENCES publications(id) ON DELETE RESTRICT,
    metric_name    TEXT NOT NULL,

    -- Statistic (views, watch time, rates). Not money.
    value          DOUBLE PRECISION NOT NULL,

    collected_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- The table that grows fastest in this schema; every read of it is
-- "this publication, this metric, over time".
CREATE INDEX IF NOT EXISTS idx_metrics_timeseries_series
    ON metrics_timeseries (publication_id, metric_name, collected_at DESC);

-- post_scores(publication_id, matured_at, percentile_rank, composite_score,
--             breakout BOOL, negative_signal_flag)
--
-- No `id` in §B5: one score row per publication, so publication_id is the PK.
CREATE TABLE IF NOT EXISTS post_scores (
    publication_id       BIGINT PRIMARY KEY
                         REFERENCES publications(id) ON DELETE RESTRICT,
    matured_at           TIMESTAMPTZ,

    -- Statistics. Percentile-relative, log-transformed, winsorized scoring
    -- (REQ-020) is continuous mathematics -- DOUBLE PRECISION is correct here
    -- and NUMERIC would be wrong for the same reason it is right for money.
    percentile_rank      DOUBLE PRECISION,
    composite_score      DOUBLE PRECISION,

    breakout             BOOLEAN NOT NULL DEFAULT false,
    negative_signal_flag BOOLEAN NOT NULL DEFAULT false
);

-- ===========================================================================
-- LEARNING
-- ===========================================================================

-- posteriors(id, scope[global|platform|channel], attribute, value,
--            alpha, beta, n_obs, updated_at)
CREATE TABLE IF NOT EXISTS posteriors (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    scope      TEXT NOT NULL CHECK (scope IN ('global','platform','channel')),
    attribute  TEXT NOT NULL,
    value      TEXT NOT NULL,

    -- Beta distribution parameters. Statistics, and they are updated by
    -- accumulation, so the (1,1) uniform prior is the right starting point.
    alpha      DOUBLE PRECISION NOT NULL DEFAULT 1,
    beta       DOUBLE PRECISION NOT NULL DEFAULT 1,

    n_obs      INT NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_posteriors_lookup
    ON posteriors (scope, attribute, value);

-- playbook(id, asset_id NULL, scope, hypothesis, posterior_prob, ci_low, ci_high,
--          n_obs, status[hypothesis|validated|deprecated],
--          first_validated_at, last_reaffirmed_at)     -- FTS5 indexed
--
-- "FTS5 indexed" in the brief assumed SQLite. D-03 accepted Postgres full-text
-- search as the replacement when the system of record moved to Postgres, so the
-- index below is a GIN index over to_tsvector('english', hypothesis).
--
-- Deliberately NOT pgvector: whether semantic search earns its place here is an
-- open question the CONTEXT explicitly defers to Phase 6, and adding an
-- extension speculatively is how a schema accumulates surface nobody owns.
CREATE TABLE IF NOT EXISTS playbook (
    id                 BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    -- NULL for portfolio-wide learnings, per §B5's `asset_id NULL`.
    asset_id           BIGINT REFERENCES assets(id) ON DELETE RESTRICT,

    scope              TEXT NOT NULL,
    hypothesis         TEXT NOT NULL,

    -- Statistics: a probability and its credible interval.
    posterior_prob     DOUBLE PRECISION,
    ci_low             DOUBLE PRECISION,
    ci_high            DOUBLE PRECISION,

    n_obs              INT NOT NULL DEFAULT 0,
    status             TEXT NOT NULL
                       CHECK (status IN ('hypothesis','validated','deprecated')),
    first_validated_at TIMESTAMPTZ,
    last_reaffirmed_at TIMESTAMPTZ
);

-- The two-argument to_tsvector with a LITERAL regconfig is IMMUTABLE, which is
-- what makes it indexable. The one-argument form depends on a session GUC and
-- Postgres will refuse to index it -- a real trap, since the one-argument form
-- is what most examples show.
CREATE INDEX IF NOT EXISTS idx_playbook_hypothesis_fts
    ON playbook USING GIN (to_tsvector('english', hypothesis));

CREATE INDEX IF NOT EXISTS idx_playbook_scope_status
    ON playbook (scope, status);

-- experiments(id, asset_id, hypothesis, design_json, status,
--             started_at, concluded_at, result_json)
CREATE TABLE IF NOT EXISTS experiments (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    asset_id     BIGINT REFERENCES assets(id) ON DELETE RESTRICT,
    hypothesis   TEXT NOT NULL,
    design_json  JSONB NOT NULL DEFAULT '{}',
    status       TEXT NOT NULL,
    started_at   TIMESTAMPTZ,
    concluded_at TIMESTAMPTZ,

    -- NULL until concluded. An experiment with a result_json and no
    -- concluded_at is a bug worth being able to see.
    result_json  JSONB
);

CREATE INDEX IF NOT EXISTS idx_experiments_asset ON experiments (asset_id, status);

-- agent_scorecards(id, agent_role, asset_id, period, kpi_json, verdict, created_at)
CREATE TABLE IF NOT EXISTS agent_scorecards (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    agent_role TEXT NOT NULL,
    asset_id   BIGINT REFERENCES assets(id) ON DELETE RESTRICT,
    period     TEXT NOT NULL,
    kpi_json   JSONB NOT NULL DEFAULT '{}',
    verdict    TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_agent_scorecards_role
    ON agent_scorecards (agent_role, period);

-- ===========================================================================
-- OPS (the remainder -- pipeline_runs/stages/dead_letter shipped in 001)
-- ===========================================================================

-- agent_runs(id, stage, agent_role, asset_id, model, tokens_in, tokens_out,
--            cost_usd, duration_ms, session_id, outcome, created_at)
CREATE TABLE IF NOT EXISTS agent_runs (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    stage       TEXT NOT NULL,
    agent_role  TEXT NOT NULL,
    asset_id    BIGINT REFERENCES assets(id) ON DELETE RESTRICT,
    model       TEXT,
    tokens_in   BIGINT,
    tokens_out  BIGINT,

    -- MONEY. NUMERIC, never DOUBLE PRECISION.
    cost_usd    NUMERIC(10,4) CHECK (cost_usd >= 0),

    duration_ms BIGINT,

    -- A FORENSIC RECORD ONLY. REQ-031 requires one SDK session per pipeline
    -- stage and forbids `resume` crossing a pipeline-run boundary. Reading a
    -- session_id back out of this table and feeding it to `resume` is exactly
    -- the violation -- this column exists so "which session did that" is
    -- answerable after the fact, not so a session can be revived.
    session_id  TEXT,

    outcome     TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_agent_runs_asset
    ON agent_runs (asset_id, created_at DESC);

-- cost_ledger(id, asset_id, agent_role, provider,
--             category[llm|generation|scraping|infra], amount_usd, ref_id,
--             recorded_at)
--
-- REQ-009's source of truth. The spend guard (db/spend_guard.py) sums
-- amount_usd over a rolling window and refuses the next stage launch past the
-- operator's cap.
--
-- amount_usd is NUMERIC(10,4) and NOT NULL. DOUBLE PRECISION here would be a
-- real defect, not a style preference: this column is summed over thousands of
-- rows and compared against a threshold that decides whether the system is
-- allowed to keep spending money. Binary floating point accumulates error in
-- exactly that operation.
--
-- CHECK (amount_usd >= 0): a negative row would let a bug (or an agent with a
-- write path) credit the ledger back under the cap. Refunds, if they ever
-- exist, get their own column rather than a sign flip on this one.
CREATE TABLE IF NOT EXISTS cost_ledger (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    asset_id    BIGINT NOT NULL REFERENCES assets(id) ON DELETE RESTRICT,
    agent_role  TEXT NOT NULL,
    provider    TEXT NOT NULL,
    category    TEXT NOT NULL
                CHECK (category IN ('llm','generation','scraping','infra')),
    amount_usd  NUMERIC(10,4) NOT NULL CHECK (amount_usd >= 0),
    ref_id      TEXT,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- The guard's only query: SUM(amount_usd) for one asset over a rolling window.
-- Column order matters -- asset_id equality first, recorded_at range second.
CREATE INDEX IF NOT EXISTS idx_cost_ledger_window
    ON cost_ledger (asset_id, recorded_at DESC);

-- The unattributed / portfolio-wide variant of the same sum.
CREATE INDEX IF NOT EXISTS idx_cost_ledger_recorded_at
    ON cost_ledger (recorded_at DESC);

-- ===========================================================================
-- DEFERRED FOREIGN KEYS
--
-- Three FKs point backwards through §B5's ordering. They are attached here so
-- the table definitions above can stay in the brief's order and read alongside
-- it, rather than being shuffled into topological order.
--
-- Each is guarded by a catalog lookup so re-running this file against a
-- partially-built database is not an error. (Migrations run once, inside a
-- transaction, so this is belt-and-braces rather than load-bearing.)
-- ===========================================================================

DO $mig002$
BEGIN
    -- pipeline_runs.asset_id -> assets(id).
    -- Migration 001 left this column deliberately unconstrained with a comment
    -- pointing here: `assets` did not exist yet, so a REFERENCES clause there
    -- would have made 001 unapplyable. This closes that loop.
    -- Still nullable: the tracer pipeline and any future portfolio-level run
    -- legitimately have no owning asset.
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'pipeline_runs_asset_id_fkey'
    ) THEN
        ALTER TABLE pipeline_runs
            ADD CONSTRAINT pipeline_runs_asset_id_fkey
            FOREIGN KEY (asset_id) REFERENCES assets(id) ON DELETE RESTRICT;
    END IF;

    -- research_findings.agent_run_id -> agent_runs(id): provenance for a
    -- finding, so "which agent run produced this claim" is answerable.
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'research_findings_agent_run_id_fkey'
    ) THEN
        ALTER TABLE research_findings
            ADD CONSTRAINT research_findings_agent_run_id_fkey
            FOREIGN KEY (agent_run_id) REFERENCES agent_runs(id) ON DELETE RESTRICT;
    END IF;

    -- content_variants.generation_job_id -> generation_jobs(id). This pair is
    -- genuinely circular in §B5 (a job names its variant, a variant names the
    -- job that produced it), so one direction must be attached after both
    -- tables exist. Nullable: a variant exists before its job does.
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'content_variants_generation_job_id_fkey'
    ) THEN
        ALTER TABLE content_variants
            ADD CONSTRAINT content_variants_generation_job_id_fkey
            FOREIGN KEY (generation_job_id) REFERENCES generation_jobs(id)
            ON DELETE RESTRICT;
    END IF;
END
$mig002$;
