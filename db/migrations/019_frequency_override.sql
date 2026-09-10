-- 019: the operator's own frequency override -- D-64's table, and REQ-033's
-- (D-65) third provenance class.
--
-- WHY A TABLE AND NOT A COLUMN PAIR ON `channels` (09-CONTEXT, D-64)
-- ---------------------------------------------------------------------------
-- The obvious cheaper shape is `channels.frequency_override` plus
-- `channels.frequency_override_reason` -- two columns, one UPDATE. It is
-- rejected for the same reason 018 rejected a JSONB key: a column pair cannot
-- hold HISTORY, and D-63.2's whole point is that an override carries reason,
-- author, timestamp AND a visible age. Overwriting the pair in place erases
-- the second-to-last override the moment a third one is written, so "why is
-- this channel at 4?" stops being answerable after the third change -- exactly
-- the question this table exists to keep answerable. A table keeps every
-- supersession as its own row; "current" is simply the most recent one
-- (`ORDER BY created_at DESC LIMIT 1`), the same shape `_AUTONOMY_PANEL_SQL`
-- already uses for `channels.autonomy_level` plus its `events` history
-- (`ops/graduation.py:390-417`).
--
-- The cascade's own `posts_per_week` (`strategy.cascade.plan_from_constraints`)
-- remains exactly where it is. This table never overwrites it -- Plan 09-05's
-- `resolve_effective_frequency` reads both and prefers the override only when
-- one exists, so the cascade's own recommendation stays recoverable from its
-- own output even while an override is in force.
--
-- WHY `provenance` IS A COLUMN, NOT A CONVENTION -- AND WHY IT HAS NO `DEFAULT`
-- ---------------------------------------------------------------------------
-- REQ-033 already made this argument for `sandbox_verdicts.provenance` (018)
-- and D-65 extends the same requirement to a THIRD class rather than minting a
-- new one: a row in this table is neither MEASURED (the world did it) nor
-- SYNTHETIC (the system imagined it) -- it is HUMAN-DIRECTED, an operator
-- decision recorded at write time by the schema, not by a caller's say-so.
-- `strategy.frequency.HUMAN_DIRECTED` is the Python-side half of that claim;
-- this column is the database-side half, and `tests/test_frequency_override_
-- migration.py` proves the two, plus the live constraint, agree.
--
-- 018's own deliberate deviation from 014 applies here with the same force:
-- 014 wrote `evidence_source TEXT NOT NULL DEFAULT 'own'`, safe there because
-- 'own' is a direction `n_obs` can contradict. There is no equivalent safe
-- direction here -- EVERY row in `frequency_overrides` is human-directed, so a
-- default would exist only to spare a writer from stating a fact, and the
-- writer that forgets is exactly the one whose row must not pass silently.
-- With no default, a forgetful writer gets a loud `NOT NULL` violation at
-- write time instead. Copy the CHECK, drop the DEFAULT.
--
-- WHY `reason` IS REFUSED WHEN EMPTY, AT THE SCHEMA LEVEL TOO
-- ---------------------------------------------------------------------------
-- D-64: "an override with no reason is refused." Plan 09-05 builds the
-- application-layer refusal for this, but a table that ALLOWS a reasonless row
-- is one bad script -- a direct psql session, a one-off backfill -- away from
-- having one anyway. `CHECK (reason ~ '\S')` is the belt-and-suspenders floor
-- under that control, not a replacement for it.
--
-- [DEVIATION -- Rule 1, auto-fixed] the first draft of this CHECK was
-- `btrim(reason) <> ''`. That does not do what D-64 asks: Postgres's `btrim`
-- with no explicit character set trims ASCII SPACE only, so a reason of a
-- lone tab or newline survives it non-empty -- exactly the reasonless row
-- this CHECK exists to refuse. `reason ~ '\S'` ("at least one non-whitespace
-- character") catches every whitespace variant, verified directly against
-- this database (empty, spaces-only and tab/newline-only all correctly
-- evaluate false) before landing.
--
-- ON DELETE RESTRICT, not CASCADE
-- ---------------------------------------------------------------------------
-- 018's reasoning applies unchanged: an override record disappearing when a
-- channel row is touched destroys the audit trail D-64 exists for. A channel
-- cannot be deleted out from under its own override history; that has to be a
-- decision somebody makes explicitly.
--
-- ZERO-RISK: this file creates a new table and touches nothing existing.

CREATE TABLE IF NOT EXISTS frequency_overrides (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    channel_id      BIGINT NOT NULL
                        REFERENCES channels(id) ON DELETE RESTRICT,
    -- 21 = strategy.cascade.MAX_POSTS_PER_WEEK, the cascade's own bound. A
    -- migration cannot import a Python constant, so it is restated here as a
    -- literal -- named in this comment so the two are visibly the same number,
    -- and `tests/test_frequency_override_migration.py` is what keeps them so.
    posts_per_week  INT NOT NULL CHECK (posts_per_week BETWEEN 1 AND 21),
    reason          TEXT NOT NULL CHECK (reason ~ '\S'),
    author          TEXT NOT NULL,
    -- No DEFAULT. See the header comment above.
    provenance      TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- NAMED, per 018's convention -- an anonymous CHECK is enforced just as hard
-- and is invisible to anyone auditing the table later, and the three-way-
-- agreement test (migration file / live constraint / strategy.frequency
-- .HUMAN_DIRECTED) has nothing to compare against without a name.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'frequency_overrides_provenance_vocabulary'
    ) THEN
        ALTER TABLE frequency_overrides
            ADD CONSTRAINT frequency_overrides_provenance_vocabulary
                CHECK (provenance IN ('human-directed'));
    END IF;
END
$$;

-- The only question anything asks this table is "what is the most recent
-- override for this channel", and Plan 09-05's `resolve_effective_frequency`
-- asks it once per channel per calendar build (`ORDER BY created_at DESC
-- LIMIT 1`), the same access pattern `idx_sandbox_verdicts_variant` serves
-- for 018.
CREATE INDEX IF NOT EXISTS idx_frequency_overrides_channel
    ON frequency_overrides (channel_id);
