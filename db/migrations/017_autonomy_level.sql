-- 017: `channels.autonomy_level` gets the vocabulary migration 002 promised it.
--
-- WHAT 002 ACTUALLY SAID, verbatim (db/migrations/002_full_schema.sql:92-97):
--
--     -- REQ-028 owns this column's vocabulary and its transitions (Phase 7).
--     -- Whatever reads it must treat an unrecognised value as the GATED state,
--     -- never as unattended -- the unsafe direction must not be the default.
--     autonomy_level TEXT,
--
-- So the column has existed for four months as a bare TEXT with no default, no
-- constraint and NULL in every row, waiting for the phase that owns it. This is
-- that phase. Nothing here changes behaviour: `ops.graduation.autonomy_level_for`
-- already resolves NULL and every unrecognised string to `gated`, and it will go
-- on doing so. What this migration adds is agreement between the two layers --
-- the database now refuses to STORE what the reader already refuses to TRUST.
--
-- WHY BOTH LAYERS, WHEN THE READER ALREADY REFUSES
-- ---------------------------------------------------------------------------
-- Because they fail in opposite directions and neither covers the other. The
-- reader protects every code path from a bad value that is already in the
-- table; the constraint stops the bad value getting in, which is the only thing
-- that makes a hand-typed `UPDATE channels SET autonomy_level = 'Unattended'`
-- at 2am a visible error instead of a channel that silently stays gated forever
-- while its operator believes otherwise. That second failure is the quiet one:
-- fail-closed reading means a typo produces NO error and NO publish, and the
-- operator concludes the graduation machinery is broken.
--
-- NULL IS STILL PERMITTED, DELIBERATELY
-- ---------------------------------------------------------------------------
-- A CHECK constraint is not violated by NULL, and NOT NULL is deliberately NOT
-- added. Two reasons, in order of weight:
--
--   1. The reader's NULL branch is the fail-closed default that every row in
--      production exercises today. Making NULL impossible at the storage layer
--      would leave that branch untestable against a real database -- and an
--      untested fail-closed default is the one that rots.
--   2. `approvals.decided_via` in the same schema is the established precedent
--      (002:406): "Nullable for the same reason; a CHECK is not violated by
--      NULL, so the vocabulary is still enforced the moment a decision is
--      recorded."
--
-- The backfill below sets every existing NULL to 'gated' anyway, so the two
-- statements together mean: the data now SAYS what the code already DID.
--
-- THE DEFAULT IS 'gated', NOT NULL
-- ---------------------------------------------------------------------------
-- A row inserted without naming this column lands `gated` rather than NULL.
-- Both read as gated, so this is not a behaviour change; it is so that the
-- most common way to create a channel -- an INSERT that does not mention
-- autonomy at all -- records the safe state explicitly rather than leaving a
-- reader to infer it. The unsafe direction has to be typed out by hand.
--
-- NOT DESTRUCTIVE, AND APPLIED TO THE TEST DATABASE ONLY SO FAR. Production
-- sits at 013 with 014-016 already pending (CLAUDE.md); running `python -m
-- db.migrate` against it is an explicit operator action and is not part of the
-- plan that wrote this file.

-- Backfill first: the constraint below would be satisfied by NULL anyway, but a
-- column whose stated default is `gated` and whose existing rows are NULL is a
-- table that disagrees with itself.
UPDATE channels SET autonomy_level = 'gated' WHERE autonomy_level IS NULL;

ALTER TABLE channels ALTER COLUMN autonomy_level SET DEFAULT 'gated';

-- Postgres has no `ADD CONSTRAINT IF NOT EXISTS`, so the guard is explicit --
-- the same re-runnability every other migration in this directory gets from
-- `IF NOT EXISTS`. `db/migrate.py` applies each file once, but a migration that
-- cannot be run twice is one that cannot be recovered by hand either.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
          FROM pg_constraint
         WHERE conrelid = 'channels'::regclass
           AND conname  = 'channels_autonomy_level_check'
    ) THEN
        ALTER TABLE channels
            ADD CONSTRAINT channels_autonomy_level_check
            CHECK (autonomy_level IN ('gated', 'unattended'));
    END IF;
END $$;
