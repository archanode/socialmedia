-- 041: label families for cross-brand pooling of hook_type and topic_cluster.
--
-- 2026-11-25, operator-approved (.planning/PLAN-cross-brand-family-pooling.md).
-- Exact-label pooling did almost nothing for these columns: the SMM invents
-- labels per channel, so on 2026-11-25 there were 39 hook labels across 6
-- brands with 6 shared, and 46 topic labels with 1 shared. A family lets a
-- label borrow from its siblings at `pooling_family_factor`, at READ time only
-- (learning.posteriors.read_pooled_posterior). Nothing pooled is stored, so
-- posteriors, the fold ledger and audit_hierarchy are untouched.
--
-- One row per (brand, attribute, label). `family` NULL is a decision -- "no
-- family, exact-label only" -- distinct from having no row (unmapped, which
-- the health check reports). `source` records who assigned it: the operator's
-- reviewed backfill, or the SMM declaring a family for a label it invented.
-- The SMM never overwrites an operator row (learning/families.py).
CREATE TABLE IF NOT EXISTS attribute_families (
    asset_id   BIGINT NOT NULL REFERENCES assets(id) ON DELETE RESTRICT,
    attribute  TEXT NOT NULL CHECK (attribute IN ('hook_type', 'topic_cluster')),
    value      TEXT NOT NULL,
    family     TEXT,
    source     TEXT NOT NULL CHECK (source IN ('operator_backfill', 'smm')),
    set_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (asset_id, attribute, value)
);

-- Pooling reads every member of a family at once.
CREATE INDEX IF NOT EXISTS idx_attribute_families_family
    ON attribute_families (attribute, family);
