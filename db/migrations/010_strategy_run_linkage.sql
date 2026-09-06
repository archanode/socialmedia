-- 010_strategy_run_linkage.sql
--
-- Which pipeline run wrote this strategy, and this tactic.
--
-- WHY THESE COLUMNS EXIST
-- ---------------------------------------------------------------------------
-- 05-REVIEW CR-02. `orchestrator/state_machine.py`'s own module docstring draws
-- the line this fixes:
--
--     re-entering an interrupted stage may re-run a body that already
--     performed an external side effect once ... A stage whose body is
--     naturally idempotent needs only (1). A stage that calls an external API
--     needs both.
--
-- `resume_run` claims any stage in ('pending','interrupted'), so a Windows
-- Update reboot mid-cascade leaves `strategy_cascade` running, the reaper marks
-- it interrupted, and the next tick calls `run_cascade` again FROM LINE ONE.
-- `run_calendar` was given a resume-before-create check (`_week_already_planned`)
-- and `run_cascade`/`run_tactics` were not, so the resume bought a second CMO
-- session, a duplicate portfolio/asset/channel row per level, and up to twelve
-- re-paid model calls that `expected_model_calls` -- a per-EXECUTION formula --
-- cannot see.
--
-- WHY A COLUMN AND NOT "THE LATEST ROW"
-- ---------------------------------------------------------------------------
-- The obvious cheap fix is to reuse `_latest_strategy` as the resume check.
-- That is wrong, and wrong in a way that reads correct: "newest" is not "mine".
-- An emergency re-run days after the monthly cascade is a SUPPORTED operation
-- (`trigger_emergency_strategy_rerun`), and under a latest-keyed check its
-- cascade stage would find the previous run's rows, conclude its own work was
-- already done, and write nothing at all -- a run that reports success having
-- produced no strategy. The resume key has to be identity, not recency.
--
-- Keyed as (run_id, level, channel_id) for `strategies` and
-- (run_id, strategy_id, owner_agent) for `tactics`: exactly the tuple each
-- stage body loops over, so "did I already write this one?" is one indexed
-- lookup per iteration.
--
-- NULLABLE, AND ON DELETE SET NULL
-- ---------------------------------------------------------------------------
-- Nullable because every row written before this migration has no run to point
-- at, and because `insert_strategy` is reachable from paths that have no run
-- (tests, and any future operator tool). A NULL run_id means "no run claims
-- this row", which is exactly what the resume check should conclude about it.
--
-- SET NULL rather than the RESTRICT this schema uses elsewhere, and the
-- difference is deliberate. RESTRICT exists on `strategies.asset_id` to make an
-- accidental delete of GOVERNANCE history loud. `pipeline_runs` is ops
-- bookkeeping with a different lifetime: a future retention job that prunes
-- finished runs must not be blocked forever by a strategy row that merely
-- records which one wrote it. Degrading the resume key to "unknown run" is
-- safe, because the only run whose key is ever read is one that is still
-- in flight, and an in-flight run is never pruned.
ALTER TABLE strategies
    ADD COLUMN IF NOT EXISTS run_id BIGINT
        REFERENCES pipeline_runs(id) ON DELETE SET NULL;

ALTER TABLE tactics
    ADD COLUMN IF NOT EXISTS run_id BIGINT
        REFERENCES pipeline_runs(id) ON DELETE SET NULL;

-- The resume lookups, one index each. Partial on `run_id IS NOT NULL` because
-- pre-migration rows and test rows carry NULL and are never the target of a
-- lookup -- there is no reason to index them.
CREATE INDEX IF NOT EXISTS idx_strategies_run_level
    ON strategies (run_id, level, channel_id)
    WHERE run_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_tactics_run_owner
    ON tactics (run_id, strategy_id, owner_agent)
    WHERE run_id IS NOT NULL;
