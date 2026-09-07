-- 016: the fold ledger. One publication is folded into the beliefs ONCE, ever.
--
-- THE DEFECT THIS CLOSES (06-REVIEW CR-01)
-- ---------------------------------------------------------------------------
-- `orchestrator/state_machine.py` states the contract at the top of the file:
-- "re-entering an interrupted stage may re-run a body that already performed an
-- external side effect once... A stage whose body is naturally idempotent needs
-- only (1)." Three of the four learning stages are naturally idempotent and it
-- is clearly deliberate:
--
--   learning_scoring    `post_scores`' primary key plus the
--                       `LEFT JOIN ... s.publication_id IS NULL` candidate query
--   learning_stepcheck  the already-frozen skip
--   learning_promotion  `_require_status` plus `_swap`'s compare-and-swap
--
-- `learning_posteriors` had NOTHING. Its body is a pure accumulation --
-- `alpha += successes`, on autocommit connections, so each `update_posterior`
-- commits independently -- driven by a fold that re-derives the whole tally from
-- `scored_publication_ids` on every entry. A crash after the fourth of six
-- attribute updates (Windows Update, a Supabase blip mid-monthly-run) leaves the
-- reaper marking the stage `interrupted`, `resume_run` re-claims it, and
-- attributes 1-4 are counted twice.
--
-- NOTHING DETECTS IT AFTERWARDS, AND THAT IS THE WORST PART. `own_evidence`'s
-- provenance audit compares `n_obs` against the own-evidence mass, and a double
-- fold doubles BOTH sides, so the audit stays consistent. This is the audit's
-- blind spot: it proves a row's internal arithmetic, never how many times the
-- world was counted into it. The corruption is in the direction that PROMOTES --
-- `n_obs` and the credible interval move as if twice the evidence existed, so
-- REQ-005's sufficiency threshold clears on half the observations it was meant
-- to require -- and it is permanent, because there is no way to un-fold.
--
-- WHY THE KEY IS `publication_id` ALONE AND NOT `(run_id, publication_id)`
-- ---------------------------------------------------------------------------
-- The review suggested `posterior_folds(run_id, publication_id)`. A per-run key
-- makes a RESUMED run idempotent and leaves a SECOND run free to fold the same
-- publication again, which is the same corruption arriving by a different route
-- -- an operator creating a second learning run by hand is exactly the scenario
-- CR-05 names as reachable.
--
-- A publication is scored ONCE ever (`post_scores`' primary key guarantees it),
-- so it appears in exactly one run's `scored_publication_ids`, so a global key
-- costs nothing and forbids more. `run_id` is kept as a NULLABLE forensic
-- column: it records WHICH run folded a publication, and the guarantee does not
-- depend on it being set. A caller that cannot supply one still gets the
-- protection, which is the property `learning_stage.py:47-51` asks for -- a
-- guarantee the next caller does not have to remember to opt into.
--
-- ON DELETE CASCADE, not RESTRICT. `strategy_freezes` uses RESTRICT because a
-- freeze is a governance RECORD that must outlive convenience. This is
-- bookkeeping about work already done: if the publication is gone there is
-- nothing left to double-count, and a dangling ledger row would block a delete
-- for no benefit.
--
-- NOT A BACKFILL. `posteriors` holds zero rows in production and zero in the
-- suite's database (checked read-only 2026-09-07), and `post_scores` holds zero
-- in production -- so there is no already-folded publication anywhere that this
-- ledger would need to know about. If there were, the honest move would be to
-- record them, and there are none.

CREATE TABLE IF NOT EXISTS posterior_folds (
    publication_id BIGINT PRIMARY KEY
                   REFERENCES publications(id) ON DELETE CASCADE,

    -- FORENSIC, nullable, and deliberately not part of the key. Says which
    -- learning run folded this publication; the guarantee above does not rest
    -- on it.
    run_id         BIGINT REFERENCES pipeline_runs(id) ON DELETE SET NULL,

    folded_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_posterior_folds_run
    ON posterior_folds (run_id);
