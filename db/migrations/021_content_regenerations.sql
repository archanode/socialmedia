-- 021: operator-initiated regeneration lineage.
--
-- WHY A TABLE AND NOT JUST AN EVENT.
--
-- `generation_stage.STATUS_GATE_FAILED` is terminal by design -- "an item that
-- is picked up forever is a credit loop wearing a retry's costume" -- and
-- `ops/regenerate.py` keeps that property by never reopening the failed item.
-- It clones it into a new one instead.
--
-- Which creates a question the calendar cannot otherwise answer: why does this
-- item exist, and what did it replace? Two rows with the same tactic, topic and
-- slot are otherwise indistinguishable from a calendar that designed the same
-- post twice.
--
-- It is a table rather than only an event because `regenerate_item` READS it:
-- the refusal that stops a parent acquiring a second live clone is a lookup on
-- this table, and a guard that depends on scanning the event log is one that
-- gets slower and less certain as the log grows.
CREATE TABLE IF NOT EXISTS content_regenerations (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    -- The item that failed. Keeps its terminal status and its variant forever:
    -- it is the evidence of what went wrong, and sandbox_verdicts point at it.
    parent_item_id  BIGINT      NOT NULL REFERENCES content_items (id),

    -- The fresh attempt, with its own uuid. REQ-001 keys idempotency on the
    -- content uuid, so reusing the parent's would make a regeneration
    -- indistinguishable from a republish of the thing that failed.
    child_item_id   BIGINT      NOT NULL UNIQUE REFERENCES content_items (id),

    -- Required by `regenerate_item`. An item in the calendar with no account of
    -- why it is there cannot be explained by whoever finds it next.
    reason          TEXT        NOT NULL,

    -- Who asked. This path is operator-only by design -- nothing automatic may
    -- reopen a terminal item -- so the column exists to keep that checkable.
    author          TEXT        NOT NULL,

    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- The read the guard does: has this parent got a live clone?
CREATE INDEX IF NOT EXISTS idx_content_regenerations_parent
    ON content_regenerations (parent_item_id);
