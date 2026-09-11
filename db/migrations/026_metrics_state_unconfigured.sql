-- 026: a THIRD `publications.metrics_state` value -- 'unconfigured' -- taking
-- the decision migrations 012 and 013 both explicitly deferred.
--
-- THE DEFECT (named, in code, by the module it lives in)
-- ---------------------------------------------------------------------------
-- `metrics/collector.py`'s catch-all branch says of itself, verbatim:
--
--     RECORDED, NOT FIXED -- the same terminal-vs-transient collapse a fourth
--     time... `MetricsAccountNotConfigured` ... lands here instead, is
--     recorded as one more `metrics.fetch_failed`, and the operator learns
--     about it exactly as that docstring says they must not -- from a gap
--     alert days later, naming the consequence. ... The fix is a second state
--     plus its own finding; the pattern to copy is `_stop_collecting`.
--
-- Concretely: a channel whose account has no `credential_ref` (or whose API
-- key the store cannot serve) fails every fetch with a typed configuration
-- exception, no `metrics_state` is ever written, `terminal_reported` stays
-- false, and `check_metric_gaps` re-derives `metrics.terminal_loss` from the
-- row every cycle -- one page a day, per publication, for up to the ~94-day
-- reporting horizon (RETENTION_DAYS + TERMINAL_REPORT_DAYS), all caused by ONE
-- unset value an operator could fix in one UPDATE. That is D-43's
-- alert-fatigue failure arriving through the seam its own comment mapped.
--
-- WINDOWS #35 named this candidate ("a publication with no credential_ref")
-- when 013 declined to take it, on the grounds that the observation had not
-- yet been made. The observation is no longer missing: the collapse is
-- recorded in the module's own comment and the daily-page arithmetic above is
-- structural, not speculative.
--
-- SEMANTICS, matching the column's existing split exactly:
--   * ends REPORTING (`terminal_reported`): the operator is told ONCE, at the
--     transition, with the remedy quoted; the gap detector then skips the row.
--   * does NOT end POLLING (`collection_stopped`): the post is alive and the
--     defect is on OUR side. The collector keeps asking on the D-42 cadence,
--     and the state CLEARS ITSELF the moment a fetch gets through -- exactly
--     `sync_stalled`'s self-clearing contract, because its premise ("the
--     account is not configured") is falsified by one successful call.
--
-- The DO block below is 013's, verbatim in shape: drop every CHECK on
-- `publications` that mentions `metrics_state` (whatever it is named, however
-- long ago it was added) and re-add the one true constraint under the name the
-- three-way-agreement test looks up. Correct whether it runs one second or one
-- year after 013, and a no-op if re-run.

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

-- Still a CLOSED vocabulary, now of three. A fourth value remains a decision
-- somebody has to make in a migration, with the reasoning written down. Of
-- WINDOWS #35's two candidates this takes the credential/configuration one;
-- "a revoked API key" is deliberately NOT distinguished from it here -- both
-- are "our configuration cannot read this account", both have the same remedy
-- owner (the operator), and splitting them would need an observation of what
-- Zernio actually answers to a revoked key, which nobody has made.
ALTER TABLE publications
    ADD CONSTRAINT publications_metrics_state_vocabulary
        CHECK (metrics_state IS NULL
               OR metrics_state IN ('unreadable', 'sync_stalled', 'unconfigured'));

-- Clearing by hand still works and still means what 013 documented, per value:
--
--     UPDATE publications
--        SET metrics_state = NULL,
--            metrics_state_reason = NULL,
--            metrics_state_at = NULL
--      WHERE id = <publication id>;
--
-- For 'unconfigured' it only re-arms the one-time page, exactly as for
-- 'sync_stalled' -- polling never stopped, and the state clears itself when
-- the configuration is repaired (that repair, not this UPDATE, is the fix):
--
--     UPDATE accounts SET credential_ref = '<zernio accountId>'
--      WHERE channel_id = <channel id>;
