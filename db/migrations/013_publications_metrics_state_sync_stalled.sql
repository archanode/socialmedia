-- 013: a SECOND `publications.metrics_state` value -- 'sync_stalled' -- and the
-- semantic split it forces on the column.
--
-- The defect (live, 2026-09-01 to 2026-09-06, measured from events + payloads)
-- ---------------------------------------------------------------------------
-- Migration 012 and the 2026-09-06 fix were built for a 404. What production
-- actually does is answer **HTTP 202 "accepted, still syncing"** for the two
-- posts the operator published on 2026-08-31 and then deleted. It has answered
-- 202 every single day since, and is still answering it. So `PostUnreadable`
-- never fires, `metrics_state` is never written, `_is_due` stays True, and the
-- collector's pending branch believes the provider indefinitely:
--
--     2026-09-01 02:15  metrics.pending
--     2026-09-02 02:15  metrics.pending + finding + paged
--     ... one identical page a day, every day since ...
--
--     {"kind": "metrics.terminal_loss",
--      "detail": {"age_days": 5.49, "platform": "instagram", "readings": 0,
--                 "publication_id": 2, "maturation_days": 3}, "subject": "2"}
--
-- NOTHING BOUNDED HOW LONG `pending` MAY PERSIST. A publication that will never
-- produce a reading sat in the pending branch forever while
-- `check_metric_gaps` re-derived `metrics.terminal_loss` from its STATE on every
-- cycle -- `age_days` climbing past `maturation_days` with `readings: 0` -- and
-- re-paged it the moment the one-hour cooldown lapsed. That is precisely the
-- failure `metrics/collector.py`'s own docstring says a finding must not have:
-- "a finding re-derived from the state would be re-derived every cycle and
-- re-paged whenever the hour cooldown lapsed."
--
-- Why this migration and not a new column or a new table
-- ------------------------------------------------------
-- 012's CHECK closes the vocabulary at one value ON PURPOSE, so that a second
-- value has to be an explicit decision made in a migration rather than a new
-- string typed into an UPDATE. This is that decision, made in that place.
--
-- Why 'sync_stalled' and not 'deleted', 'gone' or 'unreadable'
-- -------------------------------------------------------------
-- WINDOWS #34 is still open: nobody has ever observed what Zernio returns for a
-- read on a post that no longer exists. The two live rows are posts the operator
-- deleted, and the provider answers 202 for them -- which is EVIDENCE THAT A 202
-- DOES NOT PROVE A POST IS ALIVE, and is emphatically not evidence that a 202
-- proves one is dead. A provider-side sync fault produces the identical answer.
--
-- So the word records the OBSERVATION and nothing past it: the provider said
-- "syncing", it has kept saying it past the post's maturation window, and it has
-- produced zero rows. The sync stalled. Whether the post exists is unknown, and
-- `metrics_state_reason` says UNVERIFIED in words for the same reason 012's does.
--
-- 'unreadable' would have been the wrong word AND the wrong behaviour. It is
-- reserved for "Zernio's application layer refused this postId with a 404", and
-- it ENDS collection. This state does not (see below).
--
-- THE SEMANTIC SPLIT -- read this before adding a third value
-- ------------------------------------------------------------
-- 012 wrote that this column records "where a publication's METRICS collection
-- stopped". That is now true of one value and not the other, and the difference
-- is deliberate rather than sloppy:
--
--   'unreadable'    STOPS POLLING and stops reporting. Grounded: the provider
--                   refused this specific postId. Asking again cannot change
--                   that answer, so the daily call buys nothing.
--
--   'sync_stalled'  STOPS REPORTING ONLY. Polling continues on the unchanged
--                   D-42 cadence, and the state CLEARS ITSELF the moment a
--                   reading finally lands.
--
-- The split exists because the two halves of the question have different
-- answers, and pretending they had one answer is what would force an invented
-- number:
--
--   * "When is zero-readings-past-maturation a TERMINAL loss worth paging
--     about?" is already answered, by D-43, in code, and has been since this
--     module was written: `readings == 0 and age_days >= maturation_days`.
--     REQ-004 scores a post when its window closes; a post with no rows at
--     window close can never be scored, and the per-day series inside the
--     window is not retrievable later. That threshold is NOT invented here --
--     it is the exact condition `check_metric_gaps` has been firing on all
--     along. All that changes is that crossing it is now a TRANSITION that
--     pages ONCE instead of a STATE that is re-derived and re-paged daily.
--
--   * "When should we stop POLLING a pending post?" is unanswerable today.
--     Nobody has measured how long a legitimate Zernio sync can take; the docs
--     give 202 no SLA, and the only 202-duration this project has ever observed
--     is the failing one. So this migration does not answer it, does not invent
--     a multiple of `maturation_days`, and does not add a null invariant key
--     for a bound nothing needs: BY NOT STOPPING POLLING, the "too tight"
--     error direction -- abandoning a genuinely slow sync and losing real data
--     permanently, which REQ-016 makes unrecoverable -- IS REMOVED RATHER THAN
--     TRADED OFF. A premature 'sync_stalled' costs exactly one page and then
--     clears itself. Polling still ends where it always did, at
--     RETENTION_DAYS = 90, where there is provably nothing left to fetch.
--
-- The cost of continuing to poll a stalled publication is one API call per day
-- (per week after the daily phase). The cost of stopping wrongly is permanent.
--
-- publications.status is UNTOUCHED, exactly as in 012
-- ----------------------------------------------------
-- REQ-001. `status` stays 'published' forever. A metrics read may not edit the
-- publish path's idempotency vocabulary, because the direction that fails in is
-- a republish. Nothing in this migration or the code that writes it creates a
-- path that writes a post.
--
-- Safe to apply immediately after 012 in the same run
-- ----------------------------------------------------
-- 012 is NOT yet applied to production (WINDOWS #33: nothing but the test suite
-- applies migrations), so `db.migrate` will run 012 and then 013 back to back.
-- 012 adds the column with an INLINE column CHECK, which Postgres auto-names
-- `publications_metrics_state_check`. Rather than trust that name, the DO block
-- below drops every CHECK constraint on `publications` whose definition mentions
-- `metrics_state` and then adds one with a name of our own -- so this is correct
-- whether it runs one second or one year after 012, and is a no-op if re-run.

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

-- Still a CLOSED vocabulary, now of two. A third value remains a decision
-- somebody has to make in a migration, with the reasoning written down, rather
-- than a new string in an UPDATE. WINDOWS #35 already names two candidates
-- (a revoked API key; a publication with no credential_ref) and neither is
-- taken here -- both are about a post that is perfectly alive, and neither has
-- the observation behind it that this one does.
ALTER TABLE publications
    ADD CONSTRAINT publications_metrics_state_vocabulary
        CHECK (metrics_state IS NULL
               OR metrics_state IN ('unreadable', 'sync_stalled'));

-- Clearing the state by hand still works and is still documented in the page
-- body, for BOTH values:
--
--     UPDATE publications
--        SET metrics_state = NULL,
--            metrics_state_reason = NULL,
--            metrics_state_at = NULL
--      WHERE id = <publication id>;
--
-- For 'unreadable' that RESUMES collection. For 'sync_stalled' collection never
-- stopped, so it only re-arms the one-time page -- useful if an operator wants
-- to be told again, useless as a repair. The repair for a stalled sync is on the
-- provider's side, and the collector will notice on its own when it happens.
