-- 036: content_variants.media_paths -- the ordered slides of an Instagram carousel.
--
-- 2026-10-06. Until now every variant was exactly ONE artifact: a still or a
-- cut, named by `asset_path`, uploaded under the bare content uuid (D-35). That
-- is why `carousel` was REMOVED from the Instagram catalogue on 2026-09-11
-- (`agents/hypotheses.py`): no lane could build a multi-image post, so an item
-- labelled `carousel` could only ever have been a single still wearing the
-- wrong attribute. Gin Rummy Super's drawn-template lane can now build one, so
-- the publish path needs somewhere to read the slides from.
--
-- THE CONTRACT, which the generator writes and `ops/submit.py` refuses on:
--   * a carousel is ONE content_item, kind='image', content_attributes
--     .format='carousel', Instagram only;
--   * its selected variant keeps `asset_path` = slide 1 (the cover), so every
--     existing reader -- the dashboard preview, the health audits, reporting,
--     the backup sweep -- still finds a real, signed JPEG where it looks today;
--   * `media_paths` is the ordered array of 2..10 local paths, with
--     media_paths[0] = asset_path. Every slide is individually C2PA-signed
--     (REQ-002), and `publish/orchestrator.py` re-verifies every one before it
--     uploads ANY.
--
-- WHY NULL FOR SINGLE MEDIA, and not a one-element array. Every row that exists
-- today, and every row written by code that has never heard of this column, is
-- single-media -- and a NULL is what makes "every existing reader behaves
-- exactly as before" true by construction. The approval fingerprint
-- (`ops/submit._fingerprint`) includes this column only when it is non-NULL, so
-- a pending single-media approval rendered before this migration still matches
-- the payload it would publish after it.
--
-- WHY THE CHECK BOUNDS 2..10. Instagram's carousel ceiling is ten items, and one
-- item is not a carousel -- it is a single post that should have left this NULL.
-- An 11-slide array would be refused by the bridge on the far side of the
-- operator's approval, which is the worst place for a refusal to land; a
-- one-slide array would publish as a single still labelled `carousel`, which is
-- the attribute pollution the 2026-09-11 removal was about. Both are refused
-- here, by the database, before any code path can read them.
--
-- The CHECK does not prove the paths EXIST or that media_paths[0] = asset_path:
-- a constraint cannot see the filesystem, and a cross-column equality on a JSONB
-- element would make the generator's two-step write (asset_path first, slides
-- after) fail mid-way for no safety gain. `ops/submit._publishable_variant`
-- checks both at the last moment before the operator is paged.
ALTER TABLE content_variants
    ADD COLUMN IF NOT EXISTS media_paths JSONB;

-- Named, and dropped-then-added, so a re-run is a no-op rather than an error:
-- ADD CONSTRAINT has no IF NOT EXISTS form.
ALTER TABLE content_variants
    DROP CONSTRAINT IF EXISTS content_variants_media_paths_shape;
ALTER TABLE content_variants
    ADD CONSTRAINT content_variants_media_paths_shape CHECK (
        media_paths IS NULL
        OR (
            jsonb_typeof(media_paths) = 'array'
            AND jsonb_array_length(media_paths) BETWEEN 2 AND 10
        )
    );

COMMENT ON COLUMN content_variants.media_paths IS
    'Ordered local paths of a multi-image (carousel) variant, 2..10, with '
    'media_paths[0] = asset_path (the cover). NULL for every single-media '
    'variant. Each slide is C2PA-signed; uploaded under the slide key from '
    'publish/upload.slide_key (index 0 = the bare content uuid).';
