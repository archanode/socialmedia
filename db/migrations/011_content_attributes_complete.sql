-- 011_content_attributes_complete.sql
--
-- REQ-021's six categorical columns become NOT NULL and non-blank.
--
-- WHY THIS EXISTS
-- ---------------------------------------------------------------------------
-- 05-REVIEW WR-05 recorded that `publish.guard.enforce_attributes_present`
-- checked the row's EXISTENCE (`SELECT 1`) rather than its completeness.
-- 05-VERIFICATION then checked the schema behind it and found there was no
-- second line of defence: every categorical column of `content_attributes` was
-- NULLABLE in production, so an all-NULL row -- a row that exists and says
-- nothing -- satisfied REQ-021's guard completely.
--
-- Migration 002 left them nullable, and that was faithful to Brief §B5, which
-- writes the column list without nullability. Faithful is not the same as
-- right: §B5's comment on the table is "written BEFORE publish", and a row of
-- NULLs is not a record of anything written before anything. The requirement
-- the table exists to serve is REQ-021, whose whole point is that the
-- attribute was CHOSEN before the outcome was known. NULL records no choice.
--
-- WHY BOTH TIERS, AND WHY THE GUARD IS NOT REDUNDANT
-- ---------------------------------------------------------------------------
-- The same fix pass makes `enforce_attributes_present` read the six columns and
-- refuse a hole. That check is NOT made redundant by this migration and must
-- not be deleted as such. The schema is one migration away from being relaxed
-- by anybody, and WR-05's history is precisely that the invariant was held by
-- call-site discipline while nothing structural stood behind it. Two
-- independent tiers is the shape REQ-021 asked for; one tier that happens to be
-- lower down is the shape it had.
--
-- WHY A CHECK AS WELL AS NOT NULL
-- ---------------------------------------------------------------------------
-- `''` is not NULL, and NOT NULL admits it. An empty `hook_type` is not a hook
-- type anybody chose -- for the attribute-level read in Brief §A5 it is
-- exactly as useless as NULL, and it would be *harder* to spot because it
-- tallies as a level in `strategy.correlation.contingency_table` instead of
-- raising `AttributeValueMissing`. `ops.submit` has always refused blank
-- `--attr` values on input; this makes the table agree with it.
--
-- ONE constraint over six columns rather than six constraints: the question is
-- "is this row complete?", which is one question, and a single named constraint
-- gives one error naming the row rather than six that each name a column.
--
-- SAFE TO APPLY, MEASURED RATHER THAN ASSUMED
-- ---------------------------------------------------------------------------
-- Adding NOT NULL to a table that already violates it is its own operation and
-- not one to discover halfway through a migration. So it was checked first,
-- read-only, against the production project on 2026-09-06 before this file was
-- written:
--
--     SELECT count(*) FROM content_attributes                       -> 0
--     SELECT count(*) FROM content_attributes
--      WHERE hook_type IS NULL OR format IS NULL OR topic_cluster IS NULL
--         OR cta_type IS NULL OR length_bucket IS NULL
--         OR time_block IS NULL                                     -> 0
--     SELECT count(*) FROM content_items                            -> 4
--
-- The table is EMPTY in production (the four `content_items` are Phase 3's
-- hand-written rows, none of which ever got attributes), and production is at
-- migration 010. So this is free: no backfill, no rewrite, nothing to decide
-- about existing data. Both writers in the tree -- `build_week_calendar` and
-- `ops.submit._insert_hand_written_attributes` -- already populate all six.
--
-- `uses_trend_audio` is untouched: it is already NOT NULL DEFAULT false.
-- `template_id` is untouched: it is an identifier, not a category, and a post
-- that used no template legitimately has none. Neither is one of the six
-- `strategy.correlation.CATEGORICAL_COLUMNS`, which is the list this migration
-- and the guard both take "complete" to mean.
ALTER TABLE content_attributes ALTER COLUMN hook_type     SET NOT NULL;
ALTER TABLE content_attributes ALTER COLUMN format        SET NOT NULL;
ALTER TABLE content_attributes ALTER COLUMN topic_cluster SET NOT NULL;
ALTER TABLE content_attributes ALTER COLUMN cta_type      SET NOT NULL;
ALTER TABLE content_attributes ALTER COLUMN length_bucket SET NOT NULL;
ALTER TABLE content_attributes ALTER COLUMN time_block    SET NOT NULL;

ALTER TABLE content_attributes
    DROP CONSTRAINT IF EXISTS content_attributes_categoricals_not_blank;

ALTER TABLE content_attributes
    ADD CONSTRAINT content_attributes_categoricals_not_blank
    CHECK (
        btrim(hook_type)     <> ''
    AND btrim(format)        <> ''
    AND btrim(topic_cluster) <> ''
    AND btrim(cta_type)      <> ''
    AND btrim(length_bucket) <> ''
    AND btrim(time_block)    <> ''
    );
