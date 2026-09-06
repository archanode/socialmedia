-- 012: where a publication's METRICS collection stopped, and why.
--
-- The defect (live, 2026-08-31 to 2026-09-06)
-- --------------------------------------------
-- `connectors/zernio_client.py::_raise_for_status` raised a generic
-- `PlatformError` for every status >= 400 that was not 429/424/url-ownership,
-- so a 404 for a post that is no longer on the platform was indistinguishable
-- from a transient 500. `metrics/collector.py` catches `PlatformError`, records
-- `metrics.fetch_failed`, and leaves the publication in the retry set -- so
-- D-42's cadence asked again daily to window close and then weekly all the way
-- to RETENTION_DAYS = 90, and the gap detector paged about it on the way. The
-- operator published two posts, deleted them from the accounts, and got five
-- pages and two `metrics.terminal_loss` escalations for posts that were never
-- coming back.
--
-- The client now types that distinction. This is where the collector RECORDS
-- having acted on it, so the decision survives the process that made it.
--
-- Why NOT `publications.status`
-- ------------------------------
-- REQ-001. `status` is one half of the publish path's own vocabulary and the
-- idempotency key is the other; moving a row out of 'published' because its
-- METRICS became unreadable would be inventing a state the publish path has to
-- interpret, and the direction that would fail in is a republish. Nothing about
-- reading a number may create a path that writes a post. `status` is untouched
-- here and stays 'published' forever: the post WAS published, which is a fact
-- about the past that a later 404 cannot amend.
--
-- Why the value is `unreadable` and not `deleted`
-- ------------------------------------------------
-- Because a deletion has not been observed and cannot be inferred from the
-- response. Zernio's answer to an analytics read for a post that no longer
-- exists has never been seen -- not in the docs fetched 2026-08-27, not in
-- `zernio.com/openapi.json` v1.0.4, not in plan 02-07's live session. A column
-- called `deleted` would be an `[M]` laundered into a fact by a schema, which
-- is the most durable place to launder one: every row ever written would assert
-- a cause nobody measured. `unreadable` says what was seen and nothing more.
--
-- The CHECK is a closed vocabulary of one on purpose. A second value is a
-- decision somebody has to make explicitly, in a migration, rather than by
-- typing a new string into an UPDATE.
ALTER TABLE publications
    ADD COLUMN IF NOT EXISTS metrics_state TEXT
        CHECK (metrics_state IS NULL OR metrics_state IN ('unreadable'));

-- The reason, in the collector's own words, including the word UNVERIFIED. This
-- is the row an operator reads when deciding whether the post really is gone.
ALTER TABLE publications
    ADD COLUMN IF NOT EXISTS metrics_state_reason TEXT;

-- When collection stopped. Not derivable from `events`: the gap detector is
-- forbidden to read that table (D-43/CR-01 -- a detector that consults its own
-- bookkeeping reports a healthy cycle for the exact failure it exists to
-- catch), so the fact has to live somewhere the detector is allowed to look.
ALTER TABLE publications
    ADD COLUMN IF NOT EXISTS metrics_state_at TIMESTAMPTZ;

-- Clearing the state is the documented way to RESUME collection, and it is a
-- deliberate human act rather than an automatic one:
--
--     UPDATE publications
--        SET metrics_state = NULL,
--            metrics_state_reason = NULL,
--            metrics_state_at = NULL
--      WHERE id = <publication id>;
--
-- That command is quoted in the page body the operator receives, because the
-- one direction this design can be wrong in -- a provider blip typed as a
-- terminal state -- must be recoverable by the person who was told about it.
