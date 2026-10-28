-- 038: story_type, the seventh categorical content attribute.
--
-- Operator, 2026-10-28: Meta's Reels playbook names recurring narrative
-- shapes ("story types": listicle, before/after, photo dump, Q&A, day in the
-- life, app demo, mockumentary, product showcase). The Art Director already
-- has the craft for each (config/assets/guides/_shared/reels.md section G);
-- this column makes the choice an experiment the learning loop scores per
-- brand, like hook_type and format.
--
-- NOT NULL DEFAULT 'unspecified', not bare NOT NULL: production has rows. Every
-- row written before today, and every row from a writer that has never heard of
-- the column, reads 'unspecified' -- "not recorded", which the scorer and the
-- bandit treat as a non-level rather than as a story type. Stills get 'none'
-- from the writers that know the item's kind. Precedent for the default: 035.
--
-- No CHECK on the value set. The level list lives in config/story_types.py and
-- the channel vocabulary validates against it; a database enum would make every
-- new story type a migration, and the other six columns are free text for the
-- same reason.
ALTER TABLE content_attributes
    ADD COLUMN IF NOT EXISTS story_type TEXT NOT NULL DEFAULT 'unspecified';

-- Extend 011's not-blank check to the seventh column, so the publish guard and
-- the schema agree on what "complete" means.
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
    AND btrim(story_type)    <> ''
    );

COMMENT ON COLUMN content_attributes.story_type IS
    'Reel narrative shape (config/story_types.py). none = not a video; '
    'unspecified = not recorded (pre-038 or a writer that did not know). '
    'Only real types are scored.';
