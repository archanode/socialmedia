-- 035: test campaigns -- generate a post on demand, look at it, then schedule it.
--
-- Operator, 2026-09-24: "i want to add a test enviorment where i can push with
-- you new post strategy/tactics to any of the channels, without scheduling it,
-- just in order to see the result, and if succesful to be able to replace
-- existing scheduled posts". Seen on a dashboard tab that "says test campaign -
-- not published", with a "push campaign" button that promotes them, and the
-- item they displace "is not declined it is just pushed after the new one".
--
-- WHY A COLUMN AND NOT A NULL `planned_for`. "Unscheduled" is the obvious
-- encoding and it is the one shape that publishes IMMEDIATELY:
-- `ops/publish_tick.py` selects on
--
--     AND (i.planned_for IS NULL OR i.planned_for <= now())
--
-- so an item with no slot is not "not due", it is "due now". A test post is
-- exactly the thing that must never reach a live brand account by accident, so
-- it gets an explicit flag that the publish path excludes by name rather than a
-- property that reads as its own opposite.
--
-- DEFAULT FALSE and NOT NULL: every existing row, and every row written by code
-- that has never heard of this column, is a real post. The flag can only be set
-- deliberately, which is the safe direction for a value whose TRUE meaning is
-- "do not publish this".
ALTER TABLE content_items
    ADD COLUMN IF NOT EXISTS is_test BOOLEAN NOT NULL DEFAULT FALSE;

-- Partial index: the dashboard tab and the publish exclusion both ask "which
-- items are tests", and tests are a tiny minority of a growing table. Indexing
-- only the TRUE rows keeps it small and keeps the planner honest on the
-- overwhelmingly common `NOT is_test` path.
CREATE INDEX IF NOT EXISTS idx_content_items_test
    ON content_items (asset_id, created_at DESC)
    WHERE is_test;

COMMENT ON COLUMN content_items.is_test IS
    'A test-campaign post: generated on demand, shown on the dashboard, and '
    'NEVER selected by the publish tick. Cleared by ops/test_campaign.py '
    'promote(), which also assigns the calendar slot it takes over.';
