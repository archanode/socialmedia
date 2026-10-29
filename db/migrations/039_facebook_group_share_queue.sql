-- 039: the Facebook group share queue (.planning/PLAN-facebook-group-share-queue.md).
--
-- Operator, 2026-10-28/29: every Facebook post shared into a rotation of
-- groups, each post to different groups. Meta removed the Groups API in v19,
-- so there is no API path, and a browser bot would break REQ-003, REQ-013 and
-- D-29. What this schema supports is a QUEUE: the system picks the groups,
-- writes the intro and fetches the post link, and a HUMAN does every share
-- from a Telegram card or the dashboard. Nothing reads these tables in order to
-- call a platform.
--
-- share_groups: the roster. One row per (asset, group URL); a group that two
-- brands share (the chess groups) has two rows, and the rotation enforces the
-- cooldown on the URL across brands, not on the row.
--
-- promo_rule NULL means "not checked yet". Only a checked rule is eligible:
--   allowed            -- promotion permitted any day
--   approval_required  -- permitted, but an admin approves each post
--   promo_day:<0-6>    -- permitted on one weekday only (Python weekday, Mon=0)
--   not_allowed        -- never
--
-- status: candidate (found by research) -> approved (operator wants it) ->
-- joined (the PAGE is a member) -> paused / retired. Only `joined` groups get
-- tasks. The system never joins a group; a human requests to join as the Page.
CREATE TABLE IF NOT EXISTS share_groups (
    id                   BIGSERIAL PRIMARY KEY,
    asset_id             BIGINT NOT NULL REFERENCES assets(id) ON DELETE RESTRICT,
    name                 TEXT NOT NULL CHECK (btrim(name) <> ''),
    url                  TEXT NOT NULL CHECK (url LIKE 'https://www.facebook.com/groups/%'),
    privacy              TEXT CHECK (privacy IS NULL OR privacy IN ('public', 'private')),
    member_count         INTEGER CHECK (member_count IS NULL OR member_count >= 0),
    member_count_seen_on DATE,
    promo_rule           TEXT CHECK (
                             promo_rule IS NULL
                          OR promo_rule IN ('allowed', 'approval_required', 'not_allowed')
                          OR promo_rule ~ '^promo_day:[0-6]$'
                         ),
    status               TEXT NOT NULL DEFAULT 'candidate'
                         CHECK (status IN ('candidate', 'approved', 'joined', 'paused', 'retired')),
    weekly_cap           INTEGER NOT NULL DEFAULT 2 CHECK (weekly_cap BETWEEN 1 AND 7),
    notes                TEXT,
    verified_by          TEXT,
    verified_at          TIMESTAMPTZ,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (asset_id, url)
);

-- share_tasks: one human share, from creation to outcome. UNIQUE on
-- (publication, group) is the queue's idempotency: a tick that crashes after
-- inserting and before paging re-runs into the constraint, never a duplicate
-- card for the same group.
--
-- post_url is what Zernio returned (`platforms[].platformPostUrl`), never a
-- constructed URL -- video and image posts use different shapes (spike 1,
-- 2026-10-29). intro_text is NULL when the intro call failed or was refused;
-- the card then says "share without text" rather than inventing words.
CREATE TABLE IF NOT EXISTS share_tasks (
    id               BIGSERIAL PRIMARY KEY,
    publication_id   BIGINT NOT NULL REFERENCES publications(id) ON DELETE RESTRICT,
    share_group_id   BIGINT NOT NULL REFERENCES share_groups(id) ON DELETE RESTRICT,
    post_url         TEXT NOT NULL CHECK (post_url LIKE 'https://%'),
    intro_text       TEXT,
    status           TEXT NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending', 'shared', 'skipped', 'declined', 'expired')),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at       TIMESTAMPTZ NOT NULL,
    carded_at        TIMESTAMPTZ,
    decided_at       TIMESTAMPTZ,
    decided_via      TEXT CHECK (decided_via IS NULL OR decided_via IN ('telegram', 'dashboard', 'auto')),
    UNIQUE (publication_id, share_group_id)
);

CREATE INDEX IF NOT EXISTS share_tasks_group_created_idx
    ON share_tasks (share_group_id, created_at DESC);
CREATE INDEX IF NOT EXISTS share_tasks_pending_idx
    ON share_tasks (status, expires_at) WHERE status = 'pending';

-- Operator decision 2026-10-29, "mark and keep": a shared post stays in
-- scoring (excluding them would starve the cold-start loop), and this column
-- is how the learning loop can later compare shared and unshared posts. Set
-- once, by the first share a human confirms.
ALTER TABLE publications
    ADD COLUMN IF NOT EXISTS shared_to_groups_at TIMESTAMPTZ;

COMMENT ON COLUMN publications.shared_to_groups_at IS
    'First time an operator confirmed sharing this post into a Facebook group '
    '(share_tasks). Kept in scoring, unlike boosted_at; a confound to model, '
    'not a reason to drop the row.';
