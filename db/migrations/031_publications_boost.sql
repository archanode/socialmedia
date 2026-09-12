-- 031: boost bookkeeping on the publication -- Stage 1.1 of OPERATOR-ACTIONS-v2.
--
-- THE CONTAMINATION THIS PREVENTS
-- ---------------------------------------------------------------------------
-- The operator manually boosts the posts the dashboard flags at >= 6%
-- engagement rate (v2 §7.3), while the learning loop ranks posts BY engagement.
-- Paid reach inflates engagement on exactly the posts the loop already believes
-- are winners, and the loop reads that inflation as confirmation. Two or three
-- cycles and the playbook rules (threshold 0.80) are built on paid lift misread
-- as organic quality -- a self-reinforcing measurement error the flag-flip
-- rollback cannot undo, because the rules it wrote persist.
--
-- So a boosted post is EXCLUDED from the learning signal entirely (the
-- conservative option a of v2 §1.1 -- excluding contaminated data is always
-- safe, so it needs no operator judgement and is not a governance key). Its
-- organic performance is unmeasurable once paid reach is mixed in; the honest
-- thing is not to learn from it.
--
--   boosted_at      when the operator placed the boost (NULL = never boosted).
--                   The presence of this value is what excludes the post from
--                   `learning.scoring._unscored_candidates`.
--   boost_spend     what they spent, for the record and for 7.3's reporting.
--   boost_ended_at  when the boost stopped, for a future pre-boost-window
--                   refinement (option b); unused by the exclusion, which keys
--                   only on `boosted_at IS NOT NULL`.
--
-- Nullable, no default, additive: an unboosted post is every post until the
-- operator records one, and REQ-001's publication row is not otherwise touched.

ALTER TABLE publications
    ADD COLUMN IF NOT EXISTS boosted_at     TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS boost_spend    NUMERIC,
    ADD COLUMN IF NOT EXISTS boost_ended_at TIMESTAMPTZ;
