-- 024: persist what scoring already measures and then drops on the floor.
--
-- THE DEFECT THIS CLOSES (found by review, verified against learning/scoring.py
-- at commit 900cace)
-- ---------------------------------------------------------------------------
-- `score_publication` computes REQ-020's engagement rate -- numerator,
-- denominator, and the basis label that says WHICH denominator -- carries it on
-- the in-memory `PublicationScore`, writes it into the stage's `output_json`,
-- and then writes a `post_scores` row that does not contain it. The same is
-- true of the comparator count: `MIN_COMPARATORS` gates the score, the count
-- travels on the dataclass, and the row forgets it. So the one durable record
-- of "how did this post do" holds only the reach-rank family
-- (percentile_rank, composite_score, breakout), and every later question --
-- "was that 0.8 composite ranked against 2 posts or 30?", "what was its
-- engagement rate at maturation?" -- has to be answered by re-deriving from
-- `metrics_timeseries`, which REQ-016's retention edge eventually makes
-- impossible: the readings age out of the platform, the derived rate was never
-- stored, and the loss is permanent.
--
-- Three columns, all NULLABLE, because all three are honestly absent on rows
-- scored before this migration and on rows whose denominator never existed
-- (`ScoringUnmeasurable.NO_ENGAGEMENT_DENOMINATOR` does not stop a score --
-- see `_engagement_or_none`). NULL means "not measured", never zero: the same
-- measured-zero-vs-NULL discipline `MaturedPostScore`'s docstring spells out
-- for `composite_score` applies here verbatim.
--
-- NO BACKFILL. Production held zero `post_scores` rows when the engagement
-- computation shipped and holds a handful at most now; a backfill would
-- re-derive rates from whatever readings happen to survive TODAY and stamp
-- them as if they had been taken at maturation, which is exactly the
-- as-of-a-different-age bias the scorer is being fixed for elsewhere.
--
-- DOUBLE PRECISION, not NUMERIC, for `engagement_rate`: migration 002's own
-- rule ("continuous mathematics -- DOUBLE PRECISION is correct here and
-- NUMERIC would be wrong for the same reason it is right for money") applies
-- to a rate exactly as it applies to the two rank columns beside it.

ALTER TABLE post_scores
    ADD COLUMN IF NOT EXISTS engagement_rate DOUBLE PRECISION;

-- The denominator label travels WITH the rate or the rate is two different
-- statistics wearing one number (`learning.scoring.EngagementRate`'s argument,
-- now enforced where the number persists). Closed vocabulary, named constraint,
-- for 013/014's reason: a test can hold the file, the live CHECK and the
-- Python constants (`ENGAGEMENT_BASIS_REACH`/`ENGAGEMENT_BASIS_IMPRESSIONS`)
-- to three-way agreement only if the constraint has a name to look up.
ALTER TABLE post_scores
    ADD COLUMN IF NOT EXISTS engagement_basis TEXT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint c
          JOIN pg_class t ON t.oid = c.conrelid
          JOIN pg_namespace n ON n.oid = t.relnamespace
         WHERE t.relname = 'post_scores'
           AND n.nspname = current_schema()
           AND c.conname = 'post_scores_engagement_basis_vocabulary'
    ) THEN
        ALTER TABLE post_scores
            ADD CONSTRAINT post_scores_engagement_basis_vocabulary
                CHECK (engagement_basis IS NULL
                       OR engagement_basis IN ('reach', 'impressions'));
    END IF;
END
$$;

-- A rate stored without its basis (or a basis without a rate) is half a
-- measurement asserting a whole one. Both present or both absent.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint c
          JOIN pg_class t ON t.oid = c.conrelid
          JOIN pg_namespace n ON n.oid = t.relnamespace
         WHERE t.relname = 'post_scores'
           AND n.nspname = current_schema()
           AND c.conname = 'post_scores_engagement_pair'
    ) THEN
        ALTER TABLE post_scores
            ADD CONSTRAINT post_scores_engagement_pair
                CHECK ((engagement_rate IS NULL) = (engagement_basis IS NULL));
    END IF;
END
$$;

-- How many comparators the percentile was ranked against. An INT, not a
-- boolean "enough": REQ-006's discipline is that a belief travels with its n,
-- and a percentile over 2 comparators and one over 30 are different strengths
-- of claim that today read identically off the row.
ALTER TABLE post_scores
    ADD COLUMN IF NOT EXISTS comparators INT
        CHECK (comparators IS NULL OR comparators >= 0);
