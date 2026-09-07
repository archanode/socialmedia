-- 014: the learning tier's schema truth -- REQ-006's NOT NULLs, and the
-- provenance columns that keep somebody else's evidence distinguishable from
-- ours.
--
-- THE DEFECT THIS CLOSES (schema, not runtime)
-- ---------------------------------------------------------------------------
-- REQUIREMENTS.md's REQ-006 verification text says a playbook entry always
-- carries a posterior, a credible interval and an n. Migration 002 shipped
-- `posterior_prob`, `ci_low` and `ci_high` NULLABLE (002_full_schema.sql:516-535
-- -- only `n_obs` and `status` are actually enforced). So the requirement was
-- held by intention alone: any writer could insert a "belief" with no belief in
-- it, and every reader downstream would then need an `is None` branch that
-- REQ-006 explicitly does not want to exist.
--
-- The Python side of this phase gives every read a frozen `PlaybookEntry` whose
-- posterior/ci fields are non-optional floats. A non-optional field over a
-- nullable column is not a guarantee -- it is a crash deferred to the first NULL
-- row. This migration is what makes the type honest.
--
-- ZERO-RISK TODAY, AND WHY THAT IS A FACT RATHER THAN A HOPE
-- ---------------------------------------------------------------------------
-- `SET NOT NULL` rewrites nothing and can only fail on an existing NULL. There
-- are no existing rows: 06-RESEARCH queried production directly on 2026-09-06
-- and found `playbook` 0 rows, `posteriors` 0, `post_scores` 0,
-- `metrics_timeseries` 0. So no backfill rule is needed and none is invented
-- here. If this migration is ever applied to a database that DOES hold playbook
-- rows, it will fail loudly on the ALTER rather than silently defaulting
-- somebody's missing belief to a number -- which is the correct direction.
--
-- WHY PROVENANCE IS COLUMNS AND NOT A CONVENTION
-- ---------------------------------------------------------------------------
-- 06-RESEARCH's competitor-prior section proposes seeding a Beta prior from a
-- trust-floor-cleared competitor pattern. That is architecturally clean -- it is
-- a Bayesian prior by definition -- and it is also the most direct route to the
-- failure CLAUDE.md names as this project's most likely death: an `[M]`
-- laundered into a fact. A posterior seeded from other people's posts, read six
-- months later, is indistinguishable from one we measured unless the row itself
-- says otherwise.
--
-- So the distinction lives in columns:
--
--   posteriors.prior_source   'uninformative' | 'competitor'
--   posteriors.prior_alpha    the SEED value, kept separately from live alpha
--   posteriors.prior_beta     the SEED value, kept separately from live beta
--   playbook.evidence_source  'own' | 'competitor_prior' | 'blended'
--
-- THE LOAD-BEARING RULE, stated here because a schema comment outlives a
-- docstring: **`n_obs` counts OUR OWN matured, scored observations and nothing
-- else.** A competitor-seeded prior starts at `n_obs = 0` no matter how much
-- competitor evidence shaped `prior_alpha`/`prior_beta`. This is what makes
-- REQ-005's threshold ("~20-30 observations of the relevant attribute") mean
-- what it says: a promotion path gated on `n_obs` cannot be fired by a
-- confident-looking prior with no own evidence behind it. A gate on
-- `posterior_prob` alone could be, which is exactly why REQ-005 gates on the
-- counter and not on the belief.
--
-- Keeping the seed separately from the live parameters is what makes "how much
-- of this belief is us and how much is them" a SELECT rather than a
-- reconstruction from `events`. D-43/CR-01's rule -- the detector never reads
-- its own bookkeeping -- applies to this question too.
--
-- WHY NOT a `'competitor'` value in `posteriors.scope`
-- ---------------------------------------------------------------------------
-- `scope` answers "which level of the hierarchy is this belief about"
-- (global/platform/channel), and 06-03's pooling shrinks a channel belief toward
-- its platform parent along exactly that axis. A fourth value would put a
-- provenance answer in a hierarchy column, and the pooling code would then have
-- to special-case a "level" that is not a level. Two questions, two columns.
--
-- WHY `negative_signal_unmeasurable` IS A COLUMN AND NOT AN ABSENT FLAG
-- ---------------------------------------------------------------------------
-- `post_scores.negative_signal_flag` is BOOLEAN NOT NULL DEFAULT false, so
-- "there was no negative signal" and "nothing in this system can currently
-- measure a negative signal" are the same stored value -- false. Today it is
-- always the second one: 06-RESEARCH's REQ-019 section records that no negative
-- signal (hide rate, not-interested rate, unfollow) is retrievable through the
-- bridge provider at all. A run that recorded `false` and said nothing else
-- would be asserting a measurement it never took.
--
-- This is the REQ-015 typed-absence precedent applied one table over: the same
-- reason `metrics_state_reason` carries the word UNVERIFIED, and the same reason
-- `research/youtube.py` leaves `uses_48h`/`uses_30d` NULL rather than writing a
-- normalised index into a count column. 06-02 owns the veto depth; this column
-- is how the honest absence survives until then.
--
-- WHY `strategy_freezes` IS A TABLE AND NOT AN EVENT STREAM
-- ---------------------------------------------------------------------------
-- REQ-024's freeze is durable state a later cycle must READ: "is this channel
-- frozen right now, and until when". Migration 012 put `metrics_state` on
-- `publications` for precisely this reason -- D-43/CR-01 forbids the detector
-- from consulting its own `events` bookkeeping, because a detector that reads
-- what it wrote reports a healthy cycle for the exact failure it exists to
-- catch. The step-change detector has the same shape, so its state gets the same
-- treatment: a row, on a table, that a different stage can read.
--
-- `released_at` is nullable and that IS the active-freeze predicate
-- (`released_at IS NULL`). No `status` column: a status and a timestamp can
-- disagree, and then something has to decide which one is true.
--
-- Nothing here is wired to a detector yet -- 06-05 builds that. The table ships
-- now because a migration is where a schema decision belongs, not because
-- anything writes it today.
--
-- SAFE TO APPLY IN THE SAME RUN AS 012 AND 013
-- ---------------------------------------------------------------------------
-- Production was at 011 when 06-RESEARCH ran; the operator applied 012 and 013
-- during this session. Either way this file assumes NO side effect of 012 or
-- 013 beyond the columns those files create, and it touches no table they touch.
-- `tests/test_playbook_writer.py` proves the three-pending-migrations case
-- directly, by building a scratch schema at 011 and applying forward.
--
-- CLOSED VOCABULARIES, NAMED CONSTRAINTS
-- ---------------------------------------------------------------------------
-- Both CHECKs are added with names of our own rather than left to Postgres's
-- auto-naming, for 013's reason: a test asserts three-way agreement between the
-- vocabulary THIS FILE declares, the vocabulary the LIVE constraint enforces,
-- and the constants the Python accessors write. `db.migrate.apply_pending`
-- applies only unapplied files and the suite's database persists between
-- sessions, so once this file has run it could be edited to say anything and
-- every assertion about the database would still pass. Only the three-way
-- comparison catches that, and it needs a name it can look the constraint up by.

-- ---------------------------------------------------------------------------
-- (a) REQ-006: a playbook row without a belief in it becomes impossible.
-- ---------------------------------------------------------------------------
ALTER TABLE playbook ALTER COLUMN posterior_prob SET NOT NULL;
ALTER TABLE playbook ALTER COLUMN ci_low        SET NOT NULL;
ALTER TABLE playbook ALTER COLUMN ci_high       SET NOT NULL;

-- ---------------------------------------------------------------------------
-- (b) playbook provenance.
--
-- DEFAULT 'own' is the conservative direction for a column that is about to
-- exist on a table with no rows: it means a writer that forgets to say where the
-- evidence came from claims OUR evidence, which is the claim `n_obs` can
-- immediately contradict (own evidence with n_obs = 0 is visibly incoherent).
-- The opposite default would let a row quietly claim competitor provenance it
-- never had, which nothing else on the row could contradict.
-- ---------------------------------------------------------------------------
ALTER TABLE playbook
    ADD COLUMN IF NOT EXISTS evidence_source TEXT NOT NULL DEFAULT 'own';

ALTER TABLE playbook
    ADD CONSTRAINT playbook_evidence_source_vocabulary
        CHECK (evidence_source IN ('own', 'competitor_prior', 'blended'));

-- ---------------------------------------------------------------------------
-- (c) posteriors provenance: WHERE the prior came from, and WHAT it was.
--
-- `prior_alpha`/`prior_beta` default to 1, matching the Beta(1,1) uniform prior
-- migration 002 already defaults `alpha`/`beta` to. An uninformative prior is
-- therefore the row's honest starting state, and the seed values stay readable
-- after any number of conjugate updates have moved alpha/beta away from them.
-- ---------------------------------------------------------------------------
ALTER TABLE posteriors
    ADD COLUMN IF NOT EXISTS prior_source TEXT NOT NULL DEFAULT 'uninformative';

ALTER TABLE posteriors
    ADD CONSTRAINT posteriors_prior_source_vocabulary
        CHECK (prior_source IN ('uninformative', 'competitor'));

ALTER TABLE posteriors
    ADD COLUMN IF NOT EXISTS prior_alpha DOUBLE PRECISION NOT NULL DEFAULT 1;
ALTER TABLE posteriors
    ADD COLUMN IF NOT EXISTS prior_beta  DOUBLE PRECISION NOT NULL DEFAULT 1;

-- ---------------------------------------------------------------------------
-- (d) REQ-019's honest absence.
-- ---------------------------------------------------------------------------
ALTER TABLE post_scores
    ADD COLUMN IF NOT EXISTS negative_signal_unmeasurable
        BOOLEAN NOT NULL DEFAULT false;

-- ---------------------------------------------------------------------------
-- (e) REQ-024's durable freeze state.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS strategy_freezes (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    channel_id     BIGINT NOT NULL REFERENCES channels(id) ON DELETE RESTRICT,

    -- Denormalised from `channels` on purpose: a platform-wide step-change is
    -- classified by PLATFORM, and the classification has to stay readable even
    -- if a channel is later re-pointed. The freeze is a record of what was
    -- observed, and a record of the past does not follow the present around.
    platform       TEXT NOT NULL,

    detected_at    TIMESTAMPTZ NOT NULL DEFAULT now(),

    -- Denominated in MONTHLY cycles, matching `step_change_freeze_cycles` in
    -- config/invariants.yaml and the cadence the step-change check actually
    -- fires on (Brief §B2 Stage 7). Storing days here and cycles there is the
    -- silent unit mismatch D-45 already cost this project once.
    freeze_cycles  INT NOT NULL CHECK (freeze_cycles >= 1),

    classification TEXT NOT NULL
                   CHECK (classification IN ('channel', 'platform_wide')),

    -- NULL means STILL FROZEN. This is the predicate, not a derived view of a
    -- status column that could disagree with it.
    released_at    TIMESTAMPTZ
);

-- The only question anything asks this table: "is this channel frozen?"
CREATE INDEX IF NOT EXISTS idx_strategy_freezes_active
    ON strategy_freezes (channel_id, released_at);
