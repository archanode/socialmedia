-- 033: comment-reply go-live safety surface -- Stage 1.5 of OPERATOR-ACTIONS-v2.
--
-- WHAT THIS IS FOR
-- ---------------------------------------------------------------------------
-- Stage 1.5 stages automated own-post replies behind a dry-run period and a
-- kill switch before they are ever sent to a public brand page for players
-- aged 45+ (v2 §7.5). This migration widens the one table that records a
-- comment's handling so that "I did not send this, but here is exactly what I
-- WOULD have sent" and "a human must answer this one" are first-class,
-- readable states -- not the absence of a row.
--
-- TWO NEW reply_status VALUES
--   'dry_run'          the reply was drafted and logged but deliberately NOT
--                      sent (comment_replies.mode = dry_run). Terminal for the
--                      comment: the 72-hour review reads these, and flipping to
--                      live must NOT re-reply to comments already staged.
--   'queued_for_human' the reply path declined to auto-answer on policy grounds
--                      (a blocklisted topic -- refunds, payments, account loss,
--                      abuse, minors -- or the drafter escalated). Terminal:
--                      never auto-retried, an operator answers it by hand.
-- The original two stand unchanged: 'sent' (went out through the port) and
-- 'refused' (a SECURITY refusal -- forged delimiter, a publication that stopped
-- qualifying -- which must never be retried). NULL still means "not yet
-- handled", and a comment the kill switch or the per-hour cap held back stays
-- NULL on purpose, so the next poll tick reconsiders it once the switch flips
-- or the hour rolls. That is why those two are NOT new statuses.
--
-- reply_text
--   What was sent, or in dry-run what WOULD have been sent. The dry-run review
--   surface (v2 §7.5: "you read the log and agree with what it would have
--   sent") needs the actual drafted words, and the table had nowhere to keep
--   them. Nullable: a refused or deferred comment never had a draft.
--
-- The per-hour cap and the one-reply-per-comment rule need no new table: a send
-- is `reply_status = 'sent'` with `replied_at`, so the cap is a COUNT over the
-- last hour and "already answered" is the terminal status plus this table's
-- existing UNIQUE (publication_id, platform_comment_id). REQ-001's lesson --
-- idempotency by the row that already exists, not a second ledger.

-- reply_status is a CHECK constraint, so widening the allowed set is the
-- drop-and-re-add pattern migrations 012/030 use; the name is fixed by Postgres
-- as <table>_<column>_check.
DO $$
BEGIN
    ALTER TABLE own_post_comments
        DROP CONSTRAINT IF EXISTS own_post_comments_reply_status_check;
    ALTER TABLE own_post_comments
        ADD CONSTRAINT own_post_comments_reply_status_check
        CHECK (reply_status IN ('sent', 'refused', 'dry_run', 'queued_for_human'));
END $$;

ALTER TABLE own_post_comments
    ADD COLUMN IF NOT EXISTS reply_text TEXT;

COMMENT ON COLUMN own_post_comments.reply_text IS
    'The reply that was sent, or in dry-run mode the reply that WOULD have been '
    'sent (Stage 1.5). NULL for comments refused, queued for a human, or not yet '
    'handled. The operator reads these during the 72-hour dry-run review.';
