-- 025: a place for account follower counts to exist at all.
--
-- NOTHING IN THIS SYSTEM STORES A FOLLOWER COUNT. That is not a figure of
-- speech: `learning/scoring.py`'s REQ-020 section states it as a checked fact
-- ("NO FOLLOWER COUNT EXISTS ANYWHERE IN THIS SYSTEM... `retier_channel` takes
-- the follower count from its CALLER and this module refuses to invent a
-- source"), and the check was re-run for this migration. `channels` has
-- `follower_tier` and no count; Zernio's analytics are per-POST, and
-- Instagram's `follows` field is per-post follow ATTRIBUTION, not an account
-- total. So "grow followers" is a stated goal of this system with no sensor
-- behind it, and `retier_channel` -- the function REQ-020's re-tiering depends
-- on -- has no production caller that could ever supply its argument.
--
-- WHY A NEW TABLE AND NOT A `metrics_timeseries` ROW. That table's
-- `publication_id` is `BIGINT NOT NULL REFERENCES publications(id)`
-- (002_full_schema.sql:448) -- it is publication-grained by schema, and a
-- follower count is a fact about a CHANNEL. Writing it against some arbitrary
-- publication would attach an account-level number to one post forever;
-- loosening the NOT NULL would quietly change what every existing reader of
-- that table may assume. A small channel-grained table is the honest shape.
--
-- WHY `source` IS A COLUMN. The bridge provider exposes NO account/profile
-- read (checked against `connectors/ports.py` -- `creator_info()` returns
-- TikTok posting capabilities, not audience size -- and against
-- `connectors/fakes/fake_zernio.py`'s transcribed field lists). So the first
-- writer is a HUMAN: `metrics.collector.record_follower_count`, reachable from
-- the ops CLI. If a bridge or platform read ever appears, its rows must be
-- distinguishable from hand-entered ones -- an operator's monthly eyeball of a
-- profile page and an API's daily read are different instruments, and a series
-- that switches between them without saying so has an unattributable step in
-- it (the exact artefact REQ-024's step-change detector would chase).
--
-- APPEND-ONLY BY CONVENTION: a count is an observation at a moment, so a
-- correction is a new row, not an UPDATE. The latest row per channel is the
-- current belief; the history is what makes "re-tiered as they grow" (REQ-020)
-- auditable.

CREATE TABLE IF NOT EXISTS follower_counts (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    channel_id   BIGINT NOT NULL REFERENCES channels(id) ON DELETE RESTRICT,

    -- A count, so an integer. Negative is not a follower count.
    count        BIGINT NOT NULL CHECK (count >= 0),

    collected_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    -- Closed vocabulary of two, named for the three-way-agreement pattern
    -- (013/014). 'manual' is the only value anything can write today;
    -- 'bridge' is reserved for the fetch the provider does not yet expose,
    -- so that adding it is a code change and not a new string in an INSERT.
    source       TEXT NOT NULL DEFAULT 'manual',

    CONSTRAINT follower_counts_source_vocabulary
        CHECK (source IN ('manual', 'bridge'))
);

-- The only questions anything asks: "latest count for this channel" and
-- "this channel's counts over time".
CREATE INDEX IF NOT EXISTS idx_follower_counts_channel
    ON follower_counts (channel_id, collected_at DESC);
