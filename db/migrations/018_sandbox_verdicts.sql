-- 018: the sandbox's own table -- REQ-033's structural separation between a
-- SYNTHETIC judgement and MEASURED evidence.
--
-- WHY A TABLE AND NOT A JSONB COLUMN (08-CONTEXT, [DEFAULTED])
-- ---------------------------------------------------------------------------
-- The obvious cheaper shape is a key inside `content_variants.qa_json`, next to
-- the five gate verdicts. It was rejected for one reason, and the reason is the
-- phase's central control rather than tidiness: criterion 2's containment scan
-- needs a NAMED TABLE to guard. `tests/test_scorecard_writer.py`'s Rule W reads
-- SQL string constants for `INSERT INTO <table>`; a blob written inside an
-- existing row's JSON is the one shape that rule is structurally blind to. A
-- sandbox verdict hidden in `qa_json` could be read, copied and promoted by any
-- module in the tree with no scan able to see it happen.
--
-- Putting it in its own table is also what makes the REVERSE direction
-- checkable: `tests/test_sandbox_writer.py` proves that nothing outside
-- `sandbox/gates.py` writes this table, which is REQ-007's single-writer
-- discipline applied to the phase's own new surface.
--
-- WHY `provenance` IS A COLUMN, NOT A CONVENTION
-- ---------------------------------------------------------------------------
-- Migration 014 already made this argument for the learning tier and it applies
-- here with more force. A judgement about content nobody ever saw, read six
-- months later, is indistinguishable from a measured result unless THE ROW
-- ITSELF says otherwise. A table name is not enough: rows get copied, joined,
-- exported and summarised into places where the source table's name is gone.
--
-- THE DELIBERATE DEVIATION FROM 014: NO `DEFAULT`
-- ---------------------------------------------------------------------------
-- 014 wrote `evidence_source TEXT NOT NULL DEFAULT 'own'`, and the default was
-- safe there because 'own' is the direction `n_obs` can contradict -- a row
-- claiming to be ours with zero observations is visibly empty.
--
-- There is no equivalent safe direction here. EVERY row in this table is
-- synthetic, so a default would exist only to spare a writer from stating it,
-- and the writer that forgets is exactly the one whose row must not pass. With
-- no default, a forgetful writer gets a NOT NULL violation at write time --
-- loud, immediate, and impossible to mistake for success. Copy the CHECK, drop
-- the DEFAULT.
--
-- `persona_ordinal` NULL vs. an INTEGER
-- ---------------------------------------------------------------------------
-- An integer marks ONE persona's own verdict. NULL marks the AGGREGATE row --
-- the panel's combined judgement, which Plan 08-05 populates. Both are real
-- rows about the same variant and the column is what tells them apart, so a
-- later reader summing rank scores cannot double-count the panel by including
-- its own summary.
--
-- ON DELETE RESTRICT, not CASCADE
-- ---------------------------------------------------------------------------
-- A prediction outliving the thing it predicted about is useless; a prediction
-- that DISAPPEARS when somebody tidies a variant takes the calibration record
-- with it. Criterion 3's whole value is the accumulating correlation between
-- what the sandbox said and what actually happened, so deleting a judged
-- variant has to be a decision somebody makes explicitly.
--
-- ZERO-RISK: this file creates a new table and touches nothing existing.

CREATE TABLE IF NOT EXISTS sandbox_verdicts (
    id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    content_variant_id  BIGINT NOT NULL
                            REFERENCES content_variants(id) ON DELETE RESTRICT,
    persona_version     TEXT NOT NULL,
    persona_ordinal     INT,
    verdict             TEXT NOT NULL,
    rank_score          DOUBLE PRECISION,
    provenance          TEXT NOT NULL,
    predicted_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    detail_json         JSONB NOT NULL DEFAULT '{}'
);

-- NAMED, both of them. An anonymous CHECK is enforced just as hard and is
-- invisible to anyone auditing the table later -- and migration 014's
-- three-way-agreement discipline (module constant / migration file text / live
-- constraint) has nothing to compare against without a name.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'sandbox_verdicts_verdict_vocabulary'
    ) THEN
        ALTER TABLE sandbox_verdicts
            ADD CONSTRAINT sandbox_verdicts_verdict_vocabulary
                CHECK (verdict IN ('reject', 'accept'));
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'sandbox_verdicts_provenance_vocabulary'
    ) THEN
        ALTER TABLE sandbox_verdicts
            ADD CONSTRAINT sandbox_verdicts_provenance_vocabulary
                CHECK (provenance IN ('sandbox'));
    END IF;
END
$$;

-- The only question anything asks this table is "what did the panel say about
-- this variant", and the calibration job (Plan 08-04) asks it once per matured
-- publication.
CREATE INDEX IF NOT EXISTS idx_sandbox_verdicts_variant
    ON sandbox_verdicts (content_variant_id);
