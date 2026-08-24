---
phase: 01-foundations-and-ops-skeleton
plan: 03
subsystem: database
tags: [postgres, supabase, psycopg, schema-migration, numeric, recursive-cte, spend-cap, circuit-breaker]

requires:
  - phase: 01-01
    provides: "db/client.py D-05 chokepoint, db/migrate.py runner + advisory lock, migration 001 ops core, orchestrator/state_machine.py"
provides:
  - "Migration 002: the 23 remaining Brief §B5 tables live in Supabase Postgres, names exactly as the brief writes them (D-06)"
  - "Money/statistics type split enforced and asserted from the live catalog — NUMERIC(10,4) for dollars, DOUBLE PRECISION for statistics"
  - "strategies with a walkable self-referencing parent chain and a database-level active-needs-evidence CHECK (REQ-027)"
  - "db/spend_guard.py — rolling-window cost_ledger circuit breaker, fail-closed on an unset cap (REQ-009 ledger half)"
  - "Spend guard wired into orchestrator/state_machine.py immediately before the CAS stage claim"
  - "tests/conftest.py clean_b5_tables fixture for the full §B5 table set"
affects: [01-04 outbox, 01-05 hooks and permission discipline, 01-06 health and paging, phase-02 generation, phase-05 strategy, phase-06 learning]

actuals:
  tokens: 24900
  tasks: 3
  commits: 4

tech-stack:
  added: []
  patterns:
    - "Schema constraints carry requirements: REQ-027's evidence gate is a CHECK, not a validator"
    - "Fail-closed by inheritance: SpendCapNotConfigured subclasses SpendCapExceeded"
    - "AST tripwire tests over production source, with a meta-test proving the tripwire still bites"
    - "Deferred-FK section at the bottom of a migration, so table order can follow the spec's order"

key-files:
  created:
    - db/migrations/002_full_schema.sql
    - db/spend_guard.py
    - tests/test_schema_port.py
    - tests/test_strategies_schema.py
    - tests/test_spend_guard.py
  modified:
    - orchestrator/state_machine.py
    - tests/conftest.py

key-decisions:
  - "CHECK constraints added ONLY where §B5 writes the vocabulary in its col[a|b|c] shorthand — follower_tier and autonomy_level stay plain TEXT rather than getting an invented vocabulary that REQ-028 would have to migrate"
  - "check_spend_cap takes cap AND window as required arguments with no defaults — a default window silently redefines the cap"
  - "asset_id=None sums the WHOLE ledger, not zero rows: an unattributed run is held to a tighter standard, never a looser one"
  - "SpendCapNotConfigured subclasses SpendCapExceeded so 'except SpendCapExceeded' is correct for the unconfigured case without the caller knowing it exists"
  - "The spend refusal PROPAGATES rather than being dead-lettered — the stage never ran, and marking it 'failed' would remove it from the resumable set"
  - "Parent-cycle prevention is explicitly NOT claimed: the self-referencing FK guarantees existence, not acyclicity, and this is recorded as a tested limitation"

patterns-established:
  - "Catalog-sweep tests (no bare TIMESTAMP anywhere, no `real` anywhere, no plain `json` anywhere) instead of hand-maintained per-column lists that stop covering later migrations"
  - "Mutation-check before trusting a green constraint test: drop the constraint inside a transaction, confirm the write is then accepted, roll back"
  - "Demonstrate the bug the type choice prevents (ten rows of $0.10 tripping a $1.00 cap) rather than asserting about the type in prose"

requirements-completed: [REQ-027]

coverage:
  - id: D1
    description: "Every Brief §B5 table exists in Postgres with column names exactly as written (D-06)"
    requirement: "REQ-027"
    verification:
      - kind: integration
        ref: "tests/test_schema_port.py::test_b5_table_exists / ::test_b5_column_names_match_the_brief (26 tables, set-equality on columns)"
        status: pass
    human_judgment: false
  - id: D2
    description: "Money columns are NUMERIC(10,4), statistical columns are DOUBLE PRECISION — the float-money tripwire"
    verification:
      - kind: integration
        ref: "tests/test_schema_port.py::test_money_columns_are_numeric / ::test_statistical_columns_are_double_precision / ::test_ledger_sum_is_exact_decimal"
        status: pass
    human_judgment: false
  - id: D3
    description: "A strategies parent chain is walkable to root via a recursive CTE, from every node in the chain"
    requirement: "REQ-027"
    verification:
      - kind: integration
        ref: "tests/test_strategies_schema.py::test_parent_chain_walks_to_root / ::test_the_walk_terminates_from_every_node_in_the_chain"
        status: pass
    human_judgment: false
  - id: D4
    description: "An active strategy with empty evidence_refs is rejected by the database CHECK, on INSERT and on UPDATE"
    requirement: "REQ-027"
    verification:
      - kind: integration
        ref: "tests/test_strategies_schema.py::test_active_status_with_empty_evidence_is_rejected_by_the_database / ::test_promoting_an_unevidenced_strategy_to_active_is_also_rejected"
        status: pass
      - kind: other
        ref: "manual mutation check: DROP CONSTRAINT inside a transaction -> unevidenced active row accepted -> ROLLBACK; proves the test is not vacuous"
        status: pass
    human_judgment: false
  - id: D5
    description: "A seeded over-cap cost_ledger refuses the next stage launch; the stage never leaves 'pending' (ROADMAP crit 5)"
    requirement: "REQ-009"
    verification:
      - kind: integration
        ref: "tests/test_spend_guard.py::test_over_cap_ledger_refuses_the_stage_launch / ::test_spend_exactly_at_the_cap_refuses"
        status: pass
    human_judgment: false
  - id: D6
    description: "A null cap in invariants.yaml refuses every launch — fail-closed is a refusal, not a skip"
    requirement: "REQ-009"
    verification:
      - kind: integration
        ref: "tests/test_spend_guard.py::test_a_null_cap_refuses_every_launch / ::test_a_null_window_refuses_every_launch / ::test_unconfigured_is_a_subclass_of_exceeded"
        status: pass
    human_judgment: false
  - id: D7
    description: "The rolling window works — ledger rows older than the window do not count toward the sum"
    requirement: "REQ-009"
    verification:
      - kind: integration
        ref: "tests/test_spend_guard.py::test_spend_outside_the_window_does_not_count / ::test_widening_the_window_pulls_old_spend_back_in"
        status: pass
    human_judgment: false
  - id: D8
    description: "The spend guard wiring did not regress the REQ-014 crash-resume proof"
    verification:
      - kind: e2e
        ref: ".venv/Scripts/python.exe -m pytest tests/test_crash_resume.py tests/test_tracer_pipeline.py -q -> 9 passed"
        status: pass
    human_judgment: false

duration: 19min
completed: 2026-08-24
status: complete
---

# Phase 01 Plan 03: Full §B5 Schema Port + Spend Guard Summary

**The complete Brief §B5 data model is live in Supabase Postgres with money as NUMERIC and statistics as DOUBLE PRECISION, REQ-027's evidence gate enforced by a CHECK constraint rather than by application code, and a fail-closed rolling-window spend circuit breaker sitting between stage selection and the CAS claim.**

## Performance

- **Duration:** 19 min
- **Started:** 2026-08-24T17:36:36Z
- **Completed:** 2026-08-24T17:55:32Z
- **Tasks:** 3 of 3
- **Files created:** 5 · **Files modified:** 2

## Accomplishments

- **Migration 002 applied to the live database.** 28 public base tables now exist (26 §B5 tables + `schema_migrations` + `events`), up from 5. `schema_migrations` records `001_ops_core.sql` and `002_full_schema.sql`.
- **The float-money trap is closed and guarded.** `cost_ledger.amount_usd`, `generation_jobs.cost_usd` and `agent_runs.cost_usd` are `numeric(10,4)` in the live catalog; the ten statistical columns are `double precision`. Two catalog sweeps additionally assert that no `real` column and no bare `TIMESTAMP` column exists anywhere in the schema, so a later migration cannot reintroduce either one column at a time.
- **REQ-027 holds at the schema layer, and the test was proven non-vacuous.** The recursive CTE walks a three-version lineage to root from every node. The `strategies_active_needs_evidence` CHECK refuses an unevidenced `active` strategy on INSERT *and* on UPDATE — promotion being the operation the requirement actually cares about.
- **ROADMAP criterion 5 is proven end to end.** A seeded over-cap `cost_ledger` drives a real run through the real state machine; `SpendCapExceeded` is raised, the stage row is still `pending`, the stage body was never entered, and a `spend.refused` event is on the forensic log.
- **REQ-009's fail-closed direction is asserted explicitly, on an empty ledger.** With no spend at all and `spend_cap_usd: null`, the launch is still refused — the refusal is caused by the absent cap, not by the money.
- **117 tests green** across the three new files; the REQ-014 crash-resume proof still passes (9 tests) after the state-machine edit.

## Task Commits

1. **Task 1: Migration 002 — full §B5 port** — `dc35d6a` (feat)
2. **Task 2: REQ-027 schema proof** — `35243ad` (test)
3. **Task 3: Spend guard** — `5202ebc` (test, RED gate) → `bc43ab4` (feat, GREEN gate)

## Files Created/Modified

- `db/migrations/002_full_schema.sql` — 23 tables, the deferred-FK section, the playbook GIN full-text index, and the porting rules written down where the next person editing the schema will see them
- `db/spend_guard.py` — `check_spend_cap` (pure, injectable), `check_stage_launch` (reads config, logs the refusal), `SpendCapExceeded`, `SpendCapNotConfigured`
- `tests/test_schema_port.py` — 79 tests: table/column fidelity, the type split, catalog sweeps, IDENTITY behaviour, requirement-carrying constraints
- `tests/test_strategies_schema.py` — 21 tests: CTE walks, the evidence gate, RESTRICT, and the cycle limitation
- `tests/test_spend_guard.py` — 17 tests: the two refusal directions, the rolling window, exact-decimal arithmetic, the AST hardcode tripwire and its meta-test
- `orchestrator/state_machine.py` — `resume_run` now reads `asset_id` and calls `check_stage_launch` immediately before `claim_stage`
- `tests/conftest.py` — `B5_TABLES` + `clean_b5_tables` fixture

## Decisions Made

**Where CHECK constraints go.** A CHECK is added only where §B5 actually writes the vocabulary in its `col[a|b|c]` shorthand. The brief writes `follower_tier`, `autonomy_level`, `assets.status`, `tactics.status` and several others with no vocabulary at all, so those stay plain `TEXT`. Inventing values for them would fabricate governance no requirement has defined and would need a data migration to correct. `autonomy_level` in particular belongs to REQ-028 in Phase 7, where the graduation ladder is specified. A SQL comment records that whatever reads it must treat an unrecognised value as the *gated* state.

**No default window on the guard.** RESEARCH §4's sketch had `window_days: int = 30`. That default is removed: $300/7 days and $300/30 days are different circuit breakers wearing the same number, so a caller that knows only half the answer should be impossible to write.

**`asset_id=None` sums the whole ledger.** `pipeline_runs.asset_id` is nullable. The tempting reading — no asset, no ledger rows, no limit — is a hole straight through the breaker. A portfolio-wide total is never smaller than any single asset's share, so an unattributed run is held to a strictly tighter standard.

**The refusal propagates; it is not dead-lettered.** A refused launch is not a stage failure — the stage never ran. Dead-lettering would file a bug report about the governance layer working correctly, and would mark the stage `failed`, removing it from the resumable set so the run would never pick up again once the window rolled.

## Deviations from Plan

### 1. [Deliberate — D-24 supersedes stale plan text] invariants.yaml key names and values

- **Plan text said:** `spend_cap_usd: null` and `spend_window_days`.
- **Reality:** `config/invariants.yaml` already carries `spend_cap_usd: 300` and `spend_cap_window_days: 7` per operator decision D-24, and `config/settings.get_spend_cap()` already reads both with fail-closed raises.
- **Action:** left the config untouched and used the existing accessor. The plan's key name (`spend_window_days`) does not exist and would have silently read `None`, which — correctly — would have refused every launch, but for the wrong reason. Null-cap behaviour is tested by injecting into the settings cache, never by editing the operator's file.

### 2. [Deliberate — faithfulness] No invented CHECK vocabulary for `follower_tier` / `autonomy_level`

The plan grouped these with the enum-shorthand columns. §B5 lists no values for either. See *Decisions Made* above. Recorded in a SQL comment at the column.

### 3. [Rule 2 — missing critical functionality] `strategies_evidence_refs_is_array` CHECK added

`jsonb_array_length()` *raises* on a non-array rather than returning 0, so the plan's single CHECK would have surfaced REQ-027's violation as an opaque `cannot get array length of a scalar`. Split into a shape check plus the emptiness check, so the failure names the rule that was broken. Tested.

### 4. [Addition] `SpendCapNotConfigured` and `check_stage_launch`

The plan's artifact contract required `check_spend_cap` and `SpendCapExceeded`; both exist and are exported. Added beyond it:
- `SpendCapNotConfigured(SpendCapExceeded)` — a distinct reason for the pager (wait for the window vs. go edit invariants.yaml), made a *subclass* so `except SpendCapExceeded` is fail-closed for free.
- `check_stage_launch` — the production wrapper holding the config read and the `spend.refused` logging, so `check_spend_cap` stays pure and injectable and `state_machine.py` stays thin.

### 5. [Addition] `assets.slug UNIQUE`

Not literally in §B5. A slug that repeats makes every per-asset spend sum and strategy lookup ambiguous. Flagged as an addition in a SQL comment rather than left looking like it came from the brief.

### 6. [Test refinement, not weakening] The AST hardcode tripwire

The first version flagged `row[0]` and failed. Narrowed to exclude subscript indices — then, because narrowing is exactly how such a check quietly stops detecting anything, added `test_the_hardcoded_amount_check_would_actually_catch_one`, which feeds the same filter a planted `return cap or 300` and asserts it is caught.

### 7. [Honest reporting] Task 2 had no genuine RED phase

Task 2 is marked `tdd="true"`, but its implementation — the CHECK constraint — necessarily shipped in Task 1's migration, so the tests passed on first run. Rather than claim a RED gate that did not happen, the constraint was mutation-tested: `DROP CONSTRAINT` inside a transaction, confirm the unevidenced `active` row is then **accepted**, `ROLLBACK`. Output confirmed `CONSTRAINT DROPPED -> unevidenced active strategy ACCEPTED (test is not vacuous)` and the constraint was verified present after rollback. Task 3, where the module genuinely did not exist, ran a real RED gate (`ImportError`, committed as `5202ebc`) before GREEN.

---

**Total deviations:** 7 — 1 Rule 2 auto-add, 4 deliberate design decisions documented above, 1 test refinement, 1 honest-reporting note. **Impact:** no scope creep; every addition is either a correctness requirement or a documented narrowing of an over-broad plan instruction.

## Issues Encountered

**Concurrent wave-2 agents share one live database — this caused spurious failures.** Plans 01-03, 01-04 and 01-05 run in parallel in the same working tree against the same Supabase instance. A sibling agent's `pytest` session (confirmed by process listing: `.venv\Scripts\python.exe -m pytest -q`, PID 26440) truncated shared tables mid-test, producing `LookupError: no pipeline_runs row with id 2` in `test_tracer_pipeline.py` and a `DeadlockDetected` on the `clean_b5_tables` TRUNCATE.

Diagnosed rather than papered over: the same tests had passed 30 seconds earlier in a 312-test full-suite run, and "the row I just created has vanished" is not a failure mode anything in this diff can produce. Resolved by polling for an exclusive window before each verification run. **All reported green results were obtained with no other pytest process running.**

This is not a one-off and it is not confined to sibling tests. A later full-suite run under concurrency failed `test_spend_guard.py::test_a_null_window_refuses_every_launch` and errored `::test_unconfigured_is_a_subclass_of_exceeded` — **this plan's own tests** — and both passed immediately on a re-run with exclusive access (117 passed, 23.33s). So a red result on this suite is not evidence of a defect until exclusivity has been confirmed; anyone re-verifying this plan should check for a concurrent `pytest` process first.

The underlying hazard is real but out of this plan's scope: two sessions truncating overlapping table sets in different lock orders will deadlock. It does not arise in the system's actual design (D-04 puts exactly one orchestrator process in this architecture) or in a single test session.

## Verified Output

Live catalog, after the migration:

```
PUBLIC TABLES (28):
  accounts            agent_runs          agent_scorecards    approvals
  assets              channels            competitor_posts    competitors
  content_attributes  content_items       content_variants    cost_ledger
  dead_letter         events              experiments         generation_jobs
  metrics_timeseries  pipeline_runs       pipeline_stages     playbook
  post_scores         posteriors          publications        research_findings
  schema_migrations   strategies          tactics             trend_signals

MIGRATIONS: ['001_ops_core.sql', '002_full_schema.sql']

MONEY / STATISTICS SPLIT (live catalog):
  cost_ledger.amount_usd           numeric(10,4)
  generation_jobs.cost_usd         numeric(10,4)
  agent_runs.cost_usd              numeric(10,4)
  post_scores.percentile_rank      double precision
  posteriors.alpha                 double precision
  playbook.posterior_prob          double precision
  trend_signals.velocity_ratio     double precision
  competitors.median_views         double precision

strategies constraints:
  strategies_active_needs_evidence  :: CHECK ((status <> 'active') OR (jsonb_array_length(evidence_refs) > 0))
  strategies_evidence_refs_is_array :: CHECK (jsonb_typeof(evidence_refs) = 'array')
  strategies_parent_version_id_fkey :: FOREIGN KEY (parent_version_id) REFERENCES strategies(id) ON DELETE RESTRICT
```

Test runs:

```
tests/test_schema_port.py tests/test_strategies_schema.py tests/test_spend_guard.py -x -q
  -> 117 passed in 22.33s

tests/test_crash_resume.py tests/test_tracer_pipeline.py -q   (REQ-014 regression check)
  -> 9 passed in 17.60s
```

## Known Limitations

**Parent cycles are creatable.** A self-referencing FK guarantees every `parent_version_id` points at a row that *exists*; it does not guarantee the graph is acyclic. Pointing a root at its own descendant satisfies the FK. Nothing in migration 002 prevents it, and an *unbounded* recursive CTE over such a cycle does not return — in production that is a hung stage holding a pooled connection.

This is asserted as a tested limitation (`test_a_parent_cycle_can_currently_be_created`) rather than left as an unstated assumption, and mitigated two ways that are also tested: every walk in the codebase carries a depth bound (`MAX_CHAIN_DEPTH = 100`), and Postgres's `CYCLE ... SET ... USING ...` is demonstrated naming the offending row for whoever builds the real prevention. Real prevention — a cycle-checking trigger or a materialized path — belongs with the code that actually writes strategies, in Phase 5/6.

**A spend refusal exits `--run-once` with a raw traceback.** `orchestrator/main.py` does not catch `SpendCapExceeded`, so a refused launch exits non-zero (correct — the run did not complete) with an unhandled traceback (noisy for a governance layer working as designed). Under `_serve()`, APScheduler catches job exceptions and the scheduler survives. Graceful handling and paging belong to plan 01-06, which owns the health job that consumes the `spend.refused` category.

**No stubs.** Nothing in this plan renders placeholder data or returns hardcoded empties.

## Requirements

**REQ-027 — complete.** Both clauses of its verification contract are green at the schema layer, and the constraint test was mutation-checked.

**REQ-009 — deliberately NOT marked complete.** This plan delivers the ledger half (guard refuses stage launch past the rolling cap, fail-closed when unset). The requirement also demands "every SDK query carries `max_budget_usd`" and "both env caps are set at process start", which plan **01-05** owns — its frontmatter also lists REQ-009. Marking it complete here would record a half-met requirement as met.

## What I Would Change in the Plan

1. **Fix the stale invariants keys.** The plan says `spend_cap_usd: null` / `spend_window_days`; the real config is `spend_cap_usd: 300` / `spend_cap_window_days: 7` (D-24), and the plan's key name does not exist. An executor following the plan literally would have written a guard reading a key that is always `None`.
2. **Do not list `follower_tier` and `autonomy_level` as enum columns.** §B5 gives them no vocabulary, so the instruction "CHECK constraints listing the brief's exact values" is unsatisfiable for them and invites invention.
3. **Split REQ-009 across 01-03 and 01-05 explicitly in the frontmatter**, e.g. `REQ-009(ledger)` here and `REQ-009(sdk-caps)` there, so neither plan appears to complete a requirement it only half covers.
4. **Task 2 should be `tdd="false"`.** Its implementation is Task 1's migration; there is no honest RED phase available, and marking it TDD invites a fabricated one. A mutation check is the right verification for a constraint that already exists.
5. **Say something about the shared database under parallel waves.** Three concurrent plans truncating the same live tables is a real source of false failures; either give each wave-2 plan a table namespace, serialize the DB-touching suites, or state plainly that a red run must be re-checked for exclusivity before being believed.

## Self-Check: PASSED

Files verified present on disk:
- `db/migrations/002_full_schema.sql` FOUND
- `db/spend_guard.py` FOUND
- `tests/test_schema_port.py` FOUND
- `tests/test_strategies_schema.py` FOUND
- `tests/test_spend_guard.py` FOUND

Commits verified in `git log`: `dc35d6a` FOUND · `35243ad` FOUND · `5202ebc` FOUND · `bc43ab4` FOUND

Live database verified: 28 public base tables, `002_full_schema.sql` present in `schema_migrations`.
