-- 040: quarantine for metrics readings that were not the post's own numbers.
--
-- 2026-11-22. From D-72 (2026-09-12) until 407e837 the collector read Zernio's
-- per-ACCOUNT daily-metrics row for a post's publish date. On a day with more
-- than one post that row is the SUM, so every post of the day was credited the
-- whole day (GRS IG 2026-11-14: three posts recorded reach 57; their own reach
-- was 15, 26 and 19). The row carries `postCount`, so such readings are exactly
-- the (publication_id, collected_at) groups with a `<platform>.postCount` > 1.
--
-- Moved here, not deleted: metrics_timeseries is the system of record
-- (REQ-016) and these rows are evidence of what the system believed and why.
-- Every reader of metrics_timeseries (the scorer, step-change, reports) stops
-- seeing them without a code change, which is the point: a filter that every
-- reader must remember is a filter one reader forgets.
CREATE TABLE IF NOT EXISTS metrics_timeseries_quarantine (
    id             BIGINT PRIMARY KEY,           -- the original metrics_timeseries.id
    publication_id BIGINT NOT NULL REFERENCES publications(id) ON DELETE RESTRICT,
    metric_name    TEXT NOT NULL,
    value          DOUBLE PRECISION NOT NULL,
    collected_at   TIMESTAMPTZ NOT NULL,
    quarantined_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    reason         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_metrics_quarantine_pub
    ON metrics_timeseries_quarantine (publication_id, collected_at);
