-- 006_competitor_median_grain.sql
--
-- The outlier-score denominator gets its own grain: (competitor_id, platform).
--
-- WHY THIS TABLE EXISTS
-- ---------------------------------------------------------------------------
-- Criterion 4 of Phase 4: "outlier scores are computed as video views / that
-- account's median views in the same window, surfacing format breakthroughs
-- rather than 'big accounts get big numbers'".
--
-- Migration 002 gave `competitors` a SINGLE `median_views` column while giving
-- the same table a JSONB `platform_handles` whose own comment says "one
-- competitor, many platform handles" -- and gave `competitor_posts` a
-- per-ROW `platform`. So the schema says multi-platform competitors are the
-- designed normal case, and simultaneously offers exactly one slot to hold
-- their median in.
--
-- Fill that one slot from a competitor who posts to both TikTok and YouTube and
-- the median lands somewhere between two view distributions that differ by an
-- order of magnitude. Every score for that competitor is then calibrated by
-- PLATFORM MIX rather than by performance. Concretely, with the seeded
-- fixture in tests/fixtures/research/seeded/: a TikTok post at 3x its own
-- TikTok median reads 0.25 -- a flop -- and a bang-on-median YouTube post reads
-- 8.33 and gets promoted as a format breakthrough. That is criterion 4's own
-- failure mode with platform scale substituted for account scale, which is
-- worse than the failure the criterion names because it is invisible: the
-- numbers look like scores and nothing raises.
--
-- Hence: one median row per (competitor, platform), and nothing anywhere
-- divides by a cross-platform median again.
--
-- WHY `competitors.median_views` IS KEPT
-- ---------------------------------------------------------------------------
-- Brief §B5 names the column. Dropping it would ripple into the brief's schema
-- narrative for no gain, and the cross-platform median is a legitimate thing to
-- SHOW an operator ("this account is a ~30k-views account overall"). What it is
-- not, and must never become again, is a denominator. It is redefined below by
-- a real `COMMENT ON COLUMN` -- queryable, not merely readable -- so the
-- restriction survives someone reading the table definition without this file.
-- `tests/test_scoring.py` holds both halves of the enforcement: mutating the
-- rollup must change no score, and no SELECT in `research/scoring.py` may
-- mention it.

CREATE TABLE IF NOT EXISTS competitor_medians (
    competitor_id BIGINT NOT NULL REFERENCES competitors(id) ON DELETE RESTRICT,
    platform      TEXT   NOT NULL,

    -- NULLABLE, and that is the refusal (REQ-005). A partition with fewer
    -- in-window posts than `competitor_median_min_n` gets a row recording what
    -- was looked at -- `sample_n` says how far short it fell -- with NO
    -- denominator. The score UPDATE divides by this column, so a refused
    -- partition yields NULL scores by ARITHMETIC rather than by remembering to
    -- branch. A fabricated median over two posts is a float with decimal places
    -- and is indistinguishable on sight from an honest one.
    median_views  DOUBLE PRECISION,

    -- How many usable in-window posts the median was taken over. Stored rather
    -- than recomputed: it is the evidence for the number, and REQ-006's rule
    -- that a claim travels with its n applies to a denominator too.
    sample_n      INT NOT NULL,

    -- The trailing window in days. Stored per row because "median views" is not
    -- a claim until the window is attached to it -- 90d and 7d medians are
    -- different numbers wearing the same column name, exactly as Phase 4's
    -- velocity rows store the window alongside the ratio.
    window_days   INT NOT NULL,

    computed_at   TIMESTAMPTZ NOT NULL DEFAULT now(),

    -- The grain, enforced. Not an index for speed: the PRIMARY KEY is what
    -- makes "one median per competitor per platform" true by construction, so
    -- a future pooling bug cannot even write its result down.
    PRIMARY KEY (competitor_id, platform)
);

COMMENT ON TABLE competitor_medians IS
    'Outlier-score denominators at the (competitor_id, platform) grain. '
    'median_views NULL means the partition fell below competitor_median_min_n '
    'and was refused; sample_n records how many usable in-window posts existed.';

COMMENT ON COLUMN competitors.median_views IS
    'DISPLAY-ONLY cross-platform rollup. NOTHING scores against this column. '
    'The outlier-score denominator lives in competitor_medians at the '
    '(competitor_id, platform) grain -- see 006_competitor_median_grain.sql. '
    'A cross-platform median calibrates scores by platform mix instead of '
    'performance.';
