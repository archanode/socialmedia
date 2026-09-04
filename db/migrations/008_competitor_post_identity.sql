-- 008_competitor_post_identity.sql
--
-- One row per (competitor, post URL). Enforced, not remembered.
--
-- WHY A UNIQUE INDEX AND NOT A SELECT-THEN-INSERT
-- ---------------------------------------------------------------------------
-- This is REQ-001's lesson applied one table over. The publish path does not
-- avoid double-posting by checking first and inserting second; it makes the
-- second write structurally impossible, because a check-then-act is correct
-- right up until two things run at once and then it is silently wrong.
--
-- The scrape path re-reads the same competitor profile every week and the same
-- posts appear in every read, so duplicate INSERTs are the NORMAL case here
-- rather than a rare race. And the damage is quiet: 04-02's outlier score
-- divides by a per-(competitor, platform) median taken over the in-window
-- posts, so a duplicated post shifts the denominator with nothing anywhere
-- reporting an error. The score still looks like a score.
--
-- With this index, `ON CONFLICT (competitor_id, url) DO NOTHING` makes a
-- re-ingest a no-op by ARITHMETIC rather than by a branch someone maintains.
--
-- WHY THE GRAIN IS (competitor_id, url) AND NOT url ALONE
-- ---------------------------------------------------------------------------
-- Two competitors can legitimately reference the same URL -- a duet, a stitch,
-- a repost. A global unique index on `url` would silently drop the second
-- competitor's row and under-count that account's output, which is the same
-- class of invisible-denominator bug in the other direction.
--
-- SAFETY NOTE
-- ---------------------------------------------------------------------------
-- `competitor_posts` is EMPTY at the time this migration ships -- 04-04 is the
-- first plan that writes it (04-01/02/05 wrote trend_signals and
-- research_findings; 04-02's scoring reads rows that only tests seed). Verified
-- against the live database before writing this file, not assumed. There is
-- deliberately NO de-duplicating DELETE here: if this index ever fails to
-- create, duplicates exist that nobody expected, and a migration that quietly
-- deleted them would destroy the evidence of how they got there.

CREATE UNIQUE INDEX IF NOT EXISTS uq_competitor_posts_competitor_url
    ON competitor_posts (competitor_id, url);

COMMENT ON INDEX uq_competitor_posts_competitor_url IS
    'Scrape idempotency. A weekly re-read of the same profile returns the same '
    'posts; ON CONFLICT DO NOTHING against this index is what makes that a '
    'no-op instead of a duplicated row shifting an outlier-score denominator.';
