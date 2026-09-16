-- 034: an outlier score says WHICH METRIC it is an outlier on.
--
-- WHY. `research/scoring.py` computed `views / that account's median views` and
-- `VIEW_KEY` was the single hardcoded string "views". That was right while
-- every competitor source could supply a view count: 04-05's YouTube API does,
-- and so do the scrapers 04-03/04-04 were designed around.
--
-- Instagram's `business_discovery` edge cannot. It exposes `like_count` and
-- `comments_count` and NOTHING about reach, impressions or plays. So the first
-- 175 competitor posts this system ever ingested (2026-09-16) scored zero
-- partitions -- every row was skipped as "views missing", correctly, and the
-- outlier machinery sat idle on a full table.
--
-- The tempting fix was to write the engagement total under the `views` key,
-- and `research/scoring.py`'s own comment forbids it in advance: "a wrong guess
-- reads as 'no views' -- which is at least honest -- while a RIGHT guess for
-- the wrong unit (impressions, plays, reach) reads as views and is not."
-- Engagement is not views. An outlier computed on one and labelled the other is
-- the laundering failure this project names as its top risk, written into a
-- column.
--
-- SO THE METRIC BECOMES DATA. A partition records which metric its median is
-- of, the scorer picks the metric from the platform, and every reader can tell
-- an engagement outlier from a view outlier because the row says so.
--
-- WHY THIS IS SAFE TO COMPARE ACROSS PLATFORMS: it is not, and the schema
-- already prevented it before this migration. The median lives at
-- (competitor_id, platform) -- 006's PRIMARY KEY -- so an Instagram median is
-- only ever divided into Instagram numerators. This migration does not widen
-- that grain; it LABELS it. A 3x engagement outlier on Instagram and a 3x view
-- outlier on YouTube are both "3x this account's own normal on this platform",
-- which is what criterion 4 asks for, and the label is what stops anyone
-- averaging the two into a sentence.

ALTER TABLE competitor_medians
    ADD COLUMN IF NOT EXISTS metric TEXT NOT NULL DEFAULT 'views';

-- RENAMED, not left alone, and this is the point of the migration rather than
-- housekeeping. A column called `median_views` holding a median of engagement
-- is precisely the mislabel the whole design refuses: every future reader would
-- have to know that the name is historical, and one of them eventually will
-- not. The rename is atomic, the table has two readers in this repo
-- (`research/scoring.py` and the digest), and a wrong unit read as views is
-- unrecoverable once it reaches a strategy.
ALTER TABLE competitor_medians
    RENAME COLUMN median_views TO median_value;

COMMENT ON COLUMN competitor_medians.median_value IS
    'The median of `metric` over `sample_n` in-window posts for this '
    '(competitor, platform). NULLABLE, and NULL is the REFUSAL (REQ-005): '
    'below competitor_median_min_n the row records what was looked at with no '
    'denominator, and the score UPDATE then yields NULL by arithmetic rather '
    'than by a branch somebody has to remember to write.';

COMMENT ON COLUMN competitor_medians.metric IS
    'WHICH measurement this median is of -- "views" for sources that report '
    'them (YouTube, the scrapers), "engagement" (likes + comments) for '
    'Instagram business_discovery, which exposes no view count at all. '
    'Defaults to "views" so every row written before 2026-09-16 keeps the '
    'meaning it was written with. An outlier score is only interpretable '
    'against this column: 3x engagement and 3x views are both "3x this '
    'account''s own normal on this platform" and are NOT the same claim about '
    'the world.';

-- `competitors.median_views` is deliberately NOT touched. It is the display-only
-- rollup Brief §B5 names, nothing in the scorer reads it, and renaming a column
-- no code depends on would be churn for symmetry's sake.
