-- 028: comments on OUR OWN publications, and the poll bookkeeping that
-- fetches them.
--
-- NUMBERED 028: this file was drafted as 026, and a concurrently-landing
-- migration took that number first (026_metrics_state_unconfigured.sql).
-- Renumbered rather than shared, for migration 005's reason quoted in 007's
-- header: two files on one number both apply, in an order decided by the rest
-- of the filename -- confusing rather than broken, the worse kind of wrong. Written by `community/ingest.py` and
-- nothing else.
--
-- WHY. `community/replies.py` shipped a complete reply path -- own-post
-- verification, hostile-input controls, escalation -- with NO comment source
-- and NO trigger: nothing in the system could ever know a comment existed, so
-- the Community Manager was a function nobody could call with real input. The
-- operator has since directed a reply cadence (fast replies in the first hour
-- matter), which is the decision `community/__init__.py` said was pending.
-- This table is the comment inbox that cadence polls.
--
-- REQ-003, STRUCTURALLY. `publication_id` is NOT NULL and references
-- `publications` -- OUR publications table. A comment row cannot exist except
-- against a post this system published, so the ingestion path inherits the
-- reply path's boundary at the schema layer: there is no column in which a
-- stranger's post could even be named.
--
-- WHAT IS DELIBERATELY MINIMAL. `body` and the platform's comment id, and
-- nothing about the commenter -- no author name, no author id, no profile
-- URL. Brief SA2's "aggregate and discard identifiable data" applied the way
-- `research/scrape_ingest.py` applies it: storing only the fields the reply
-- prompt reads is a structure, not a policy. The body itself is HOSTILE INPUT
-- (T-05-16) and is stored VERBATIM here -- folding and delimiter-forgery
-- refusal happen at the prompt boundary in `community/replies.py`, exactly as
-- `trend_signals.identifier` stores verbatim and `research/digest.py` folds.

CREATE TABLE IF NOT EXISTS own_post_comments (
    id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    publication_id      BIGINT NOT NULL
                        REFERENCES publications(id) ON DELETE RESTRICT,

    -- The platform's own id for the comment. Uniqueness is per publication,
    -- so re-polling is idempotent by INDEX, not by check-then-insert --
    -- REQ-001's lesson, applied where a 10-minute poll cadence makes
    -- duplicate offers the NORMAL case rather than a race.
    platform_comment_id TEXT NOT NULL,

    body                TEXT NOT NULL,

    -- When the platform says it was written. Nullable: a provider that omits
    -- it leaves it absent rather than us inventing a timestamp.
    commented_at        TIMESTAMPTZ,

    fetched_at          TIMESTAMPTZ NOT NULL DEFAULT now(),

    -- NULL = not yet handled; the same tri-state discipline
    -- `approvals.decision` uses. 'sent' means the reply went out through the
    -- port; 'refused' means the reply path refused it (forged delimiter, a
    -- publication that stopped qualifying) and it must NOT be retried --
    -- retrying past a security refusal is how a refusal stops being one.
    reply_status        TEXT CHECK (reply_status IN ('sent', 'refused')),
    replied_at          TIMESTAMPTZ,
    -- Why, when refused; and whether a sent reply was flagged for a human.
    reply_detail        TEXT,
    escalated           BOOLEAN NOT NULL DEFAULT false,

    UNIQUE (publication_id, platform_comment_id)
);

-- The read every poll tick does: "which comments still need an answer?"
CREATE INDEX IF NOT EXISTS idx_own_post_comments_pending
    ON own_post_comments (publication_id) WHERE reply_status IS NULL;

COMMENT ON TABLE own_post_comments IS
    'Comments fetched from posts THIS system published (REQ-003: the FK to '
    'publications is the boundary -- no other post can be represented here). '
    'Written by community/ingest.py; replies drafted by community/replies.py, '
    'which re-verifies the publication before any spend.';

-- One row per publication the poller watches: when it last asked, so a
-- 10-15 minute scheduler tick stays cheap -- publications in their first two
-- hours are polled every tick (fast replies in the first hour matter --
-- operator directive), older ones on a slower interval, and the decision is
-- one indexed read instead of a per-publication event-log scan.
CREATE TABLE IF NOT EXISTS own_post_comment_polls (
    publication_id BIGINT PRIMARY KEY
                   REFERENCES publications(id) ON DELETE RESTRICT,
    last_polled_at TIMESTAMPTZ NOT NULL,
    -- The newest commented_at seen, handed back to the port as the `since`
    -- cursor. Nullable: a publication polled before any comment exists has
    -- no cursor, which is different from a cursor at epoch.
    last_seen_at   TIMESTAMPTZ
);
