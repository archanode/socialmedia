-- 027: one PENDING approval per content item, enforced by the database.
--
-- The race this closes (2026-09-11 review): every asker -- the publish tick,
-- `approve_and_begin`, a dashboard tab -- checked "is anyone already asking?"
-- with a SELECT and then INSERTed a fresh approvals row. Two concurrent askers
-- both saw nothing pending and both inserted, so the operator got two live
-- button sets for one decision; whichever they answered second could only ever
-- come back "already decided", and the queue showed a pending row for a
-- question that was no longer open. A check-then-insert has a TOCTOU window by
-- construction; a partial unique index does not -- the same argument
-- `publications.idempotency_key` makes for REQ-001, applied one table up.
--
-- Partial on `decision IS NULL` deliberately: DECIDED rows may repeat per item
-- (an item rejected, regenerated and re-asked has a legitimate history of
-- approvals), so uniqueness holds only over the open question.
--
-- The UPDATE first: an index build fails if duplicates already exist, and any
-- duplicate pending rows in place are exactly the double-ask this migration
-- exists to stop -- the NEWEST row is the one whose Telegram buttons the
-- operator saw last, so older ones are closed as 'superseded'. That value is
-- new vocabulary, and safely so: every reader of `decision` is an allowlist
-- ("NULL is the only pending state; anything else is decided"), so a
-- superseded row reads as decided everywhere without any code knowing the
-- word. `decided_via` stays NULL -- no human decided these, and its CHECK
-- constraint permits NULL for precisely that reason.

UPDATE approvals a
   SET decision = 'superseded',
       decided_at = now()
 WHERE a.decision IS NULL
   AND EXISTS (
         SELECT 1
           FROM approvals b
          WHERE b.content_item_id = a.content_item_id
            AND b.decision IS NULL
            AND b.id > a.id
       );

-- The inference target `publish/orchestrator.request_approval` names in its
-- ON CONFLICT clause: (content_item_id) WHERE decision IS NULL.
CREATE UNIQUE INDEX IF NOT EXISTS uq_approvals_pending_per_item
    ON approvals (content_item_id)
    WHERE decision IS NULL;
