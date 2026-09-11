-- 020: first-party per-post click tracking (D-70).
--
-- WHY THIS TABLE EXISTS, and it is not "because clicks are nice to have".
--
-- The north-star metric has no sensor. Measured 2026-09-10 against the live
-- Singular account: over 180 days EVERY attributed row is paid Facebook
-- carrying Meta ad ids; the organic bio link `gin.sng.link/D2ghj/1517/2ixb`
-- produced 2,363 tracker installs and 1,424 tracker clicks of which NOT ONE is
-- ours, and the whole 90-day window shows 3 tracker clicks. `creative_id` is a
-- real groupable dimension -- that half was confirmed -- but it is populated by
-- ad NETWORKS pushing creative metadata, not by a `pcrid` on a link, and
-- Singular's `Organic` bucket is the UNATTRIBUTED bucket rather than our social
-- traffic.
--
-- So appending a per-post parameter to that link decorates something that
-- attributes nothing, and Stage 6 would read an honest zero for every post
-- forever. A metric that always returns zero is indistinguishable from content
-- that never works, and REQ-005/REQ-006 would faithfully accumulate evidence
-- that nothing helps -- the learning loop optimising against a dead sensor.
-- That is the failure this table exists to prevent.
--
-- WHY NOT SINGULAR'S DYNAMIC SHORT LINKS. Considered and rejected 2026-09-11
-- against their own documentation: "once created, short links remain active for
-- 30 days". A social post is evergreen, so every post older than a month would
-- carry a dead call to action. Their shorten_link endpoint also documents `pcn`,
-- `referring_user_id` and `_p` and does NOT document `pcrid`, the parameter the
-- per-post design rests on.
--
-- WHAT THIS DOES AND DOES NOT MEASURE -- read this before citing a number.
--
-- A row here is a CLICK: a human tapped our link and we redirected them. It is
-- NOT an install and must never be reported as one. The relationship between
-- the two is an REQ-011 hypothesis the system has to TEST, never an assumption
-- it inherits -- that instruction is recorded in HANDOFF.md and repeated here
-- because this is the table somebody will be tempted to treat as installs.
--
-- Install attribution stays wherever the platform allows it (Play's install
-- referrer is deterministic and consent-free; iOS without IDFA is not). This
-- gives per-post CLICKS for 100% of traffic with no MMP in the path.

CREATE TABLE IF NOT EXISTS link_clicks (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    -- The content item's UUID, as it appears in the published URL. A TEXT
    -- column and NOT a foreign key to `content_items.uuid`, deliberately:
    -- this row is written by a Vercel function from a public request, and a
    -- stranger can put any path segment in front of `/g/`. A FK would make an
    -- unrecognised uuid an INSERT error and lose the fact that somebody asked
    -- for it; the join is done at read time, where an orphan is visible as an
    -- orphan.
    post_uuid     TEXT        NOT NULL,

    clicked_at    TIMESTAMPTZ NOT NULL DEFAULT now(),

    -- Which store we sent them to: 'android', 'ios', or 'unknown' when the
    -- user agent said neither. 'unknown' is recorded rather than bucketed into
    -- a default, because the split is the point: Android is 62% of this asset's
    -- organic installs (4,701 against 2,857) and is the platform where install
    -- attribution can actually work.
    destination   TEXT        NOT NULL,

    -- Coarse only. No IP, no full user agent, no cookie, no device id: this is
    -- a first-party click counter and nothing here needs to identify a person.
    -- Collecting less is not caution, it is the difference between a counter and
    -- a tracker.
    user_agent_family TEXT,
    referer_host  TEXT
);

-- The read Stage 6 does: clicks per post. `post_uuid` first because every query
-- starts there; `clicked_at` second so a windowed count is an index scan.
CREATE INDEX IF NOT EXISTS idx_link_clicks_post
    ON link_clicks (post_uuid, clicked_at DESC);
