-- 001_ops_core.sql
--
-- The ops group of MEDIA_SYSTEM_BRIEF.md §B5, ported to Postgres.
--
-- Table and column names are kept exactly as the brief writes them (D-06), so
-- the brief stays readable as documentation of the live schema.
--
-- Port notes:
--   * `BIGINT GENERATED ALWAYS AS IDENTITY` replaces SQLite's implicit rowid PK.
--     GENERATED ALWAYS (not BY DEFAULT) rejects an accidental explicit-value
--     INSERT. BIGINT everywhere -- cheap insurance on tables that only grow.
--   * Every timestamp is TIMESTAMPTZ, never bare TIMESTAMP. This machine,
--     Supabase's servers and any future collaborator are not guaranteed to
--     share a timezone, and TIMESTAMPTZ is the only variant that stores an
--     unambiguous instant.
--   * Enum-flavored columns are TEXT + CHECK rather than native ENUM. Native
--     ENUMs are painful to evolve (ALTER TYPE ... ADD VALUE has sharp edges);
--     a CHECK constraint is trivially replaceable and is a second line of
--     defense behind Pydantic validation, not the only line.
--   * `*_json` columns are JSONB, not JSON -- indexable, containment-queryable,
--     stored decomposed. Nothing here needs JSON's whitespace preservation.

-- ---------------------------------------------------------------------------
-- pipeline_runs -- one row per pipeline execution attempt.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pipeline_runs (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    -- Intentionally NOT a foreign key yet: the `assets` table arrives in
    -- migration 002 (plan 01-03), which adds the FK constraint there. Adding a
    -- REFERENCES clause here would make this migration unapplyable.
    asset_id      BIGINT,

    pipeline_type TEXT NOT NULL,
    status        TEXT NOT NULL
                  CHECK (status IN ('running','completed','failed','interrupted')),
    started_at    TIMESTAMPTZ NOT NULL DEFAULT now(),

    -- The reaper's input. A run whose heartbeat stops advancing is a run whose
    -- process died; staleness here is how a crash is detected at all.
    heartbeat_at  TIMESTAMPTZ NOT NULL DEFAULT now(),

    completed_at  TIMESTAMPTZ,
    error         TEXT
);

-- The idempotent-launch guard's lookup: "is there already an active run for
-- this asset and pipeline type?" runs before every scheduled trigger.
CREATE INDEX IF NOT EXISTS idx_pipeline_runs_active
    ON pipeline_runs (asset_id, pipeline_type, status);

-- The reaper's scan.
CREATE INDEX IF NOT EXISTS idx_pipeline_runs_heartbeat
    ON pipeline_runs (heartbeat_at)
    WHERE status = 'running';

-- ---------------------------------------------------------------------------
-- pipeline_stages -- the durable resume cursor (REQ-014).
--
-- This table IS the crash-resume mechanism. Durability lives here, not in the
-- scheduler (D-20): a restarted orchestrator recomputes exactly where it was
-- from these rows' statuses and nothing else. Any state that matters across a
-- process death must be written here before the work it describes.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pipeline_stages (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id       BIGINT NOT NULL REFERENCES pipeline_runs(id),
    stage_name   TEXT NOT NULL,
    status       TEXT NOT NULL
                 CHECK (status IN ('pending','running','completed','failed','interrupted')),
    started_at   TIMESTAMPTZ,
    heartbeat_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    output_json  JSONB,
    retry_count  INT NOT NULL DEFAULT 0,
    error        TEXT
);

-- resume_run loads every stage of a run in ONE query rather than walking them
-- row by row -- over a networked Postgres, per-row round trips are the dominant
-- latency cost (D-03).
CREATE INDEX IF NOT EXISTS idx_pipeline_stages_run
    ON pipeline_stages (run_id, id);

-- The reaper's scan: stale-heartbeat running stages only.
CREATE INDEX IF NOT EXISTS idx_pipeline_stages_heartbeat
    ON pipeline_stages (heartbeat_at)
    WHERE status = 'running';

-- ---------------------------------------------------------------------------
-- dead_letter -- failures that need a human.
--
-- A stage failure lands here AND leaves the run resumable. The paging half
-- (Telegram) is plan 01-06; this is the durable record it pages about.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dead_letter (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    stage_id      BIGINT REFERENCES pipeline_stages(id),
    error_payload JSONB NOT NULL,
    surfaced_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at   TIMESTAMPTZ
);

-- "What is currently unresolved?" is the dashboard's and the pager's question.
CREATE INDEX IF NOT EXISTS idx_dead_letter_unresolved
    ON dead_letter (surfaced_at)
    WHERE resolved_at IS NULL;

-- ---------------------------------------------------------------------------
-- events -- the forensic log.
--
-- Category-tagged structured rows written on every meaningful transition. This
-- is the Repudiation control in the threat model: it is what makes "which run
-- did this, and when" a query rather than an investigation.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS events (
    id       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ts       TIMESTAMPTZ NOT NULL DEFAULT now(),
    category TEXT NOT NULL,
    detail   JSONB NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_events_category_ts
    ON events (category, ts DESC);
