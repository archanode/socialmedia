-- 030: a FOURTH `publications.metrics_state` value -- 'withdrawn' -- the one
-- the operator sets when they have DELETED a post from the platform.
--
-- THE GAP THIS CLOSES
-- ---------------------------------------------------------------------------
-- 013's own comment records that the two live rows which first produced
-- `sync_stalled` "are posts the operator DID delete and which Zernio
-- nevertheless reports as syncing" -- proving a 202 cannot establish a post is
-- dead. So the collector CANNOT auto-conclude deletion, and correctly does not:
-- `sync_stalled` and `unconfigured` both keep polling, because a 202 or a
-- config fault might resolve. But when the OPERATOR confirms the post is gone,
-- that is information the system could never derive from the wire, and it
-- changes the answer to BOTH questions the column asks:
--   * ends REPORTING, like every state: no more nightly gap/terminal pages.
--   * ends POLLING (`collection_stopped`), UNLIKE sync_stalled/unconfigured:
--     the post no longer exists, so every future fetch is spend that can never
--     land a reading. This is the operator asserting a fact the provider hides,
--     so it belongs in COLLECTION_ENDING_STATES alongside `unreadable`.
--
-- It is `withdrawn`, never `deleted`: the WORD records who established the fact
-- and how (an operator withdrew the post), and `metrics_state_reason` carries
-- the sentence -- "operator confirmed the post was deleted from the platform" --
-- so nothing downstream reads the row as a provider observation. `unreadable`
-- stays reserved for Zernio's own 404; this is the human's assertion.
--
-- Set it, and clear it, exactly as the other states document:
--     UPDATE publications
--        SET metrics_state = 'withdrawn',
--            metrics_state_reason = 'operator confirmed deleted from platform',
--            metrics_state_at = now()
--      WHERE id = <publication id>;
--   -- to undo (the operator was wrong, or reposted the same object):
--     UPDATE publications SET metrics_state = NULL,
--            metrics_state_reason = NULL, metrics_state_at = NULL
--      WHERE id = <publication id>;
--
-- The DO block below is 013/026's, verbatim in shape: drop every CHECK on
-- `publications` that mentions `metrics_state` and re-add the one true
-- constraint under the name the three-way-agreement test looks up. Correct
-- whether it runs one second or one year after 026, and a no-op if re-run.

DO $$
DECLARE
    conname_to_drop TEXT;
BEGIN
    FOR conname_to_drop IN
        SELECT c.conname
          FROM pg_constraint c
          JOIN pg_class t ON t.oid = c.conrelid
          JOIN pg_namespace n ON n.oid = t.relnamespace
         WHERE t.relname = 'publications'
           AND n.nspname = current_schema()
           AND c.contype = 'c'
           AND pg_get_constraintdef(c.oid) LIKE '%metrics_state%'
    LOOP
        EXECUTE format(
            'ALTER TABLE publications DROP CONSTRAINT %I', conname_to_drop
        );
    END LOOP;
END
$$;

-- A CLOSED vocabulary, now of four. A fifth value remains a decision somebody
-- has to make in a migration, with the reasoning written down.
ALTER TABLE publications
    ADD CONSTRAINT publications_metrics_state_vocabulary
        CHECK (metrics_state IS NULL
               OR metrics_state IN ('unreadable', 'sync_stalled',
                                    'unconfigured', 'withdrawn'));
