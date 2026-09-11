-- 029: the playbook becomes a LEDGER with one live row per belief.
--
-- THE DEFECT THIS CLOSES
-- ---------------------------------------------------------------------------
-- `learning.playbook.write_playbook_entry` was INSERT-only. Every monthly
-- `learning_posteriors` run wrote a fresh row per (scope, hypothesis), so the
-- table accumulated one row per belief PER MONTH with nothing marking which
-- was current -- a reader asking "what does the system believe about
-- hook_type=question" got every historical answer at once and no way to pick.
-- And because nothing could ever update a row, nothing could ever write
-- status='validated' either: promotion promotes STRATEGIES, not playbook
-- rows, so `PlaybookEntry.is_a_rule_in_force` -- REQ-006's whole point -- was
-- structurally False forever. A playbook no prompt can trust is a learning
-- loop whose output terminates in a table nothing reads.
--
-- THE SHAPE: SUPERSESSION, NOT UPDATE-IN-PLACE
-- ---------------------------------------------------------------------------
-- `superseded_by` points at the row that replaced this one. A belief's history
-- is the chain; its current state is the one row per (scope, hypothesis) whose
-- `superseded_by` IS NULL, and the partial unique index below makes a second
-- live row for one belief impossible at the database rather than by
-- convention. History is kept because REQ-006's labels are only auditable if
-- "what did the playbook say in July" stays answerable -- an UPDATE-in-place
-- playbook is a diary written in pencil.
--
-- Status changes (hypothesis <-> validated, via the evidence gate) are the one
-- deliberate exception: they UPDATE the live row in place, because a
-- relabelling is a judgement about the SAME belief, not a new belief -- the
-- posterior, interval and n are unchanged, and `first_validated_at` /
-- `last_reaffirmed_at` carry the judgement history the way migration 002
-- always intended.
--
-- BACKFILL: the suite's persistent database (and any environment that ran the
-- INSERT-only writer) holds duplicate rows per (scope, hypothesis). The newest
-- row of each group is taken as live and every older one is chained to it --
-- newest-by-id, which is insertion order under GENERATED ALWAYS AS IDENTITY,
-- i.e. exactly the row the INSERT-only regime would have wanted a reader to
-- pick. Production holds zero playbook rows (re-verified in the Phase 6
-- artefacts), so there this is a no-op. The backfill runs BEFORE the index
-- so the index can be created at all.

ALTER TABLE playbook
    ADD COLUMN IF NOT EXISTS superseded_by BIGINT REFERENCES playbook(id);

-- Chain every non-newest row of each (scope, hypothesis) group to the group's
-- newest row. Rows already superseded (re-run safety) are left alone.
WITH ranked AS (
    SELECT id,
           scope,
           hypothesis,
           row_number() OVER (
               PARTITION BY scope, hypothesis ORDER BY id DESC
           ) AS rn,
           first_value(id) OVER (
               PARTITION BY scope, hypothesis ORDER BY id DESC
           ) AS newest_id
      FROM playbook
     WHERE superseded_by IS NULL
)
UPDATE playbook
   SET superseded_by = ranked.newest_id
  FROM ranked
 WHERE playbook.id = ranked.id
   AND ranked.rn > 1;

-- ONE live row per belief, enforced by the database. Partial, so history rows
-- (superseded_by IS NOT NULL) are unconstrained -- they are the ledger.
CREATE UNIQUE INDEX IF NOT EXISTS uq_playbook_live_scope_hypothesis
    ON playbook (scope, hypothesis)
 WHERE superseded_by IS NULL;

-- The supersession walk (history of one belief) follows this pointer.
CREATE INDEX IF NOT EXISTS idx_playbook_superseded_by
    ON playbook (superseded_by);
