-- 007_selector_store.sql
--
-- REQ-017's memory: one row per page template, holding the selector that
-- currently works.
--
-- NUMBERED 007, NOT 004. Migration 005's own header records why this matters:
-- `db/migrate.py` applies files in LEXICAL order and records them BY FILENAME,
-- so two files sharing a number both get tracked and apply in an order decided
-- by the rest of the name -- confusing rather than broken, which is the worse
-- kind of wrong. 006 is 04-02's competitor_medians grain. This is 007.
--
-- WHY A TABLE AND NOT A CONSTANT IN THE SOURCE
-- ---------------------------------------------------------------------------
-- Because the selector CHANGES BY ITSELF and nobody is watching. TikTok's
-- frontend changes every 2-4 weeks and Instagram rotates GraphQL doc_id values
-- every 2-4 weeks as a deliberate anti-scrape measure -- both [V], both in
-- REQ-017's own text. A selector in a Python constant means every rotation is a
-- code change, a commit and a deploy, performed by whoever notices the digest
-- went quiet. A selector in a row means the 3am self-heal can write the
-- replacement down and the next run picks it up.
--
-- That is also why the heal columns live here rather than only in `events`.
-- `heal_count` and `last_healed_at` sitting ON the row make "this template has
-- been repaired eleven times this month" a one-row read for the health job,
-- which is the signal that a page has changed structurally enough that a human
-- should look rather than the model patching over it weekly (T-04-17).
--
-- WHAT IS DELIBERATELY NOT HERE
-- ---------------------------------------------------------------------------
-- No seed INSERT. The starting selectors live in exactly one place,
-- `research/selectors.py::DEFAULT_SELECTORS`, and `seed_default_selectors()`
-- writes them with ON CONFLICT DO NOTHING at the start of every ingest run.
-- Seeding here too would give the same fact two homes that drift -- and the
-- drift would be silent, because a migration runs once and a constant is read
-- forever. ON CONFLICT DO NOTHING is what keeps a re-seed from reverting a
-- heal: a row that exists is the truth, whatever the constant says.
--
-- No `asset_id`. A page template is a property of the PLATFORM, not of a brand
-- asset -- every asset scraping TikTok profiles reads the same DOM. Per-asset
-- rows would multiply the heal cost by the asset count for one shared fact.

CREATE TABLE IF NOT EXISTS selector_store (
    -- The page template this selector reads: 'tiktok-profile', 'instagram-post'.
    -- The natural key, so there is no way to hold two live selectors for one
    -- template and no way for a heal to append instead of replace.
    template_id    TEXT PRIMARY KEY,

    selector       TEXT NOT NULL,

    -- CHECKed rather than merely documented. `research/selectors.py` can run
    -- exactly two kinds of selector; a third value would be persisted happily
    -- by a future caller and then never execute, which is the silent version of
    -- the outage this whole table exists to prevent.
    selector_kind  TEXT NOT NULL CHECK (selector_kind IN ('css', 'xpath')),

    -- The Pydantic model whose validation defines "malformed" for this
    -- template. Stored, not inferred: REQ-017's verification contract requires
    -- that a heal candidate be validated by THE SAME schema that flagged the
    -- original failure, and a schema chosen at heal time from a lookup the
    -- caller passes in is a schema that can differ from the one that failed.
    schema_name    TEXT NOT NULL,

    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),

    -- Bumped ONLY by a heal, never by an ordinary write. A counter that
    -- incremented on every persist would measure deploys, not drift.
    heal_count     INT NOT NULL DEFAULT 0,

    -- NULL means never healed. Deliberately not `updated_at`'s default: a row
    -- that has never been repaired must be distinguishable from one repaired at
    -- creation time, and an epoch-zero placeholder reads as a measurement.
    last_healed_at TIMESTAMPTZ
);

COMMENT ON TABLE selector_store IS
    'REQ-017: the current working CSS/XPath selector per page template. '
    'Written at ingest start with ON CONFLICT DO NOTHING from '
    'research/selectors.py::DEFAULT_SELECTORS, and UPDATEd by the self-heal '
    'path only after the candidate has been re-run against the page that '
    'triggered the failure and validated by schema_name. Never write to this '
    'table from an unvalidated model output.';

COMMENT ON COLUMN selector_store.heal_count IS
    'How many times the self-heal path has replaced this selector. A climbing '
    'count is the signal that a page changed structurally and a human should '
    'look, rather than the model patching over it weekly (T-04-17).';
