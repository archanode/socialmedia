-- 005_attribution_url.sql
--
-- Per-post attribution (D-51).
--
-- NUMBERED 005, NOT 004. The plan specifies `004_attribution_url.sql`, but
-- `004_capability_probes.sql` already exists from Phase 2. `db/migrate.py`
-- applies files in LEXICAL order and records them by filename, so two 004s
-- would apply in an order decided by the rest of the name and would both be
-- tracked -- confusing rather than broken, which is the worse kind.
--
-- WHY THIS COLUMN EXISTS
-- ---------------------------------------------------------------------------
-- The north-star metric is installs_attributed_to_social. The attribution
-- infrastructure is already live: the Facebook page bio CTA is a Singular
-- link. But it is ONE link in a bio, so every install it reports attributes to
-- "the Facebook page" and not to a POST.
--
-- Stage 6's percentile scoring and Thompson sampling rank CONTENT. Handed one
-- number for the whole channel they can rank nothing, and the learning loop
-- optimises against a signal with no variance in it. D-51 sharpened that:
-- TikTok does not connect until the system has produced good results on Meta,
-- and "good results" is a claim nobody can evaluate per-post without this.
--
-- Storing the built URL rather than recomputing it on read is deliberate. The
-- link is what was PUBLISHED. If the base link is ever rotated, or the
-- parameter name changes, a recomputed URL would silently stop matching the
-- one a real human clicked -- and the rows it fails to match are historical
-- installs that then attribute to nothing.
--
-- Nullable, with no default. A variant generated before this migration, or one
-- for a channel with no configured link, genuinely has no attribution URL, and
-- an empty string would be a value that looks like a link and is not.

ALTER TABLE content_variants
    ADD COLUMN IF NOT EXISTS attribution_url TEXT;

-- Stage 6's read: "which variant does this creative_id belong to?", one row.
-- Partial, because the overwhelming majority of the column is NULL early on
-- and indexing NULLs buys nothing.
CREATE INDEX IF NOT EXISTS idx_content_variants_attribution_url
    ON content_variants (attribution_url)
    WHERE attribution_url IS NOT NULL;
