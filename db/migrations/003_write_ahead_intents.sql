-- 003_write_ahead_intents.sql
--
-- The shared write-ahead intent / outbox marker table (D-12).
--
-- Why this table exists at all
-- ---------------------------------------------------------------------------
-- SPIKE-002 discovered that two of the twelve invariants want the SAME
-- primitive: REQ-001 (idempotent publishing) and REQ-015 (token rotation) both
-- need "record what I am about to do, do it, then record the result and forget
-- the intent -- atomically". The spike built it once for tokens as a bespoke
-- `refresh_inflight` table. D-12 says build it ONCE, generically, in Phase 1,
-- rather than twice in Phases 2 and 3. `kind` is what makes it generic:
--
--     kind='publish'        intent_key = '{content_item_id}:{channel_id}'
--     kind='token_refresh'  intent_key = open_id
--
-- Why UNIQUE (kind, intent_key) and not an advisory lock
-- ---------------------------------------------------------------------------
-- The constraint does TWO jobs at once, exactly as `refresh_inflight.open_id`'s
-- PRIMARY KEY did in the spike:
--
--   1. DURABLE MARKER. An ordinary committed row. It survives process death,
--      connection loss, and a pooler restart -- which is the entire point,
--      because the window this primitive exists to cover is precisely the one
--      where the process stops existing.
--
--   2. CONCURRENCY MUTEX. A second concurrent `begin_intent` for the same
--      (kind, intent_key) collides on the unique index: one INSERT blocks until
--      the other commits, then raises UniqueViolation. That is the spike's
--      scenario-7 double-spend prevention, structural rather than advisory.
--
-- An advisory lock CANNOT substitute for job 1, and this is not a stylistic
-- preference. `pg_advisory_lock` (session scope) is released when the session
-- ends -- i.e. the instant the process dies -- and
-- `pg_try_advisory_xact_lock` is released at transaction end. Both vanish at
-- exactly the moment the marker has to survive. `SELECT ... FOR UPDATE` has the
-- same defect: a row lock dies with its transaction. RESEARCH §2's tool table
-- splits this explicitly -- locks are for transient races (the reaper's stage
-- claim uses a compare-and-swap UPDATE), a committed row is for durability.
--
-- What this table is NOT
-- ---------------------------------------------------------------------------
-- It is not a queue, and there is no `status` column. A row here means exactly
-- one thing: "an intent was recorded and has not been cleared". Adding
-- 'pending'/'done' states would let the row outlive its own meaning and turn a
-- crash marker into garbage that accumulates. Clearing is a DELETE.
--
-- SQLite -> Postgres port note
-- ---------------------------------------------------------------------------
-- `token_store.py` wraps each step in `BEGIN IMMEDIATE`. There is no Postgres
-- equivalent and none is needed: BEGIN IMMEDIATE exists to dodge SQLite's
-- deferred-lock-upgrade hazard (two readers both trying to become writers ->
-- SQLITE_BUSY), which Postgres's MVCC model never had. The complete translation
-- is a plain transaction under the default READ COMMITTED plus this unique
-- index. Nothing extra, and specifically not SERIALIZABLE (RESEARCH §2).

CREATE TABLE IF NOT EXISTS write_ahead_intents (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    -- What kind of side effect this intent covers. Opaque to this module: the
    -- adapter that owns the kind owns its recovery semantics too (D-14 -- the
    -- spike's recover() is TikTok-specific and does not generalize).
    kind         TEXT NOT NULL,

    -- The thing being acted on, unique within its kind.
    intent_key   TEXT NOT NULL,

    -- Distinguishes THIS attempt from a later retry for the same key, so a
    -- clear can never delete a marker it did not write.
    attempt_id   UUID NOT NULL DEFAULT gen_random_uuid(),

    -- Enough context to decide what to do about the marker on restart. For a
    -- publish: which asset, which idempotency key. For a refresh: which
    -- credential reference was about to be spent. NEVER the secret itself --
    -- the service-role key reads this table with RLS bypassed (D-22).
    payload_json JSONB NOT NULL DEFAULT '{}',

    -- The spike's monotonic counter, generalized (CONTEXT "Specific Ideas"):
    -- a health check can spot state that silently stopped advancing.
    generation   BIGINT NOT NULL DEFAULT 0,

    started_at   TIMESTAMPTZ NOT NULL DEFAULT now(),

    UNIQUE (kind, intent_key)
);

-- `pending_intents(kind=...)` is the startup-detection read and the only query
-- shape this table serves besides the unique-index lookup. Ordered by age
-- because the oldest surviving marker is the one most likely to be a real
-- crash rather than an in-progress attempt.
CREATE INDEX IF NOT EXISTS idx_write_ahead_intents_kind_started
    ON write_ahead_intents (kind, started_at);
