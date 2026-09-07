---
phase: 06-learning-loop
plan: 01
subsystem: learning
tags: [req-004, req-006, req-020, tracer, migration, fail-closed, provenance, ast-scan, mutation-testing, constructed-data]
status: complete

requires:
  - phase: 01-foundation
    provides: "orchestrator/state_machine.py create_run/claim_stage/resume_run/PIPELINES/STAGE_REGISTRY; config/settings.py InvariantNotSet and the fail-closed getter shape; db/client.py log_event; db/migrate.py apply_pending"
  - phase: 02-publish-path
    provides: "db/migrations/002_full_schema.sql post_scores / posteriors / playbook / metrics_timeseries / publications; migrations 012 and 013's publications.metrics_state vocabulary"
  - phase: 04-research-engine
    provides: "metrics/collector.py MATURATION_DAYS, DEFAULT_MATURATION_DAYS, RETENTION_DAYS, COLLECTION_ENDING_STATES, _clear_sync_stalled, LivePublication.collection_stopped"
  - phase: 05-agent-team-and-strategy-cascade
    provides: "learning/scorecards.py write_post_score with its caller-supplied matured_at seam; tests/test_scorecard_writer.py's AST-scan machinery (_prose_ids/_normalize/_call_name); agents/hypotheses.py THRESHOLD_RANGE and KPI_VOCABULARY; strategy/correlation.py CATEGORICAL_COLUMNS and the frozen-record pattern; tests/test_permission_discipline.py PRODUCTION_PACKAGES and its disk drift check"
provides:
  - "db/migrations/014_learning_provenance.sql: REQ-006's NOT NULLs, provenance columns on posteriors and playbook, post_scores.negative_signal_unmeasurable, the strategy_freezes table"
  - "learning/scoring.py: REQ-004's gate and REQ-020's composite, with the three-way scored/deferred/excluded split and the exclusion set IMPORTED from metrics.collector"
  - "learning/posteriors.py: the only writer AND the only statistical reader of posteriors; conjugate update, provenance-carrying seed, exact Beta credible interval"
  - "learning/playbook.py: the only writer AND the only statistical reader of playbook; typed PlaybookEntry with no truthiness dunders"
  - "orchestrator/stages/learning_stage.py: PIPELINES['learning'] with all four stage names registered dark"
  - "config/settings.py: seven new fail-closed getters, each a named InvariantNotSet subclass, plus learning_trigger_enabled"
  - "tests/test_playbook_writer.py: the three-rule single-ACCESSOR scan (W, D and the REQ-006-only R)"
affects: [06-02, 06-03, 06-04, 06-05]

actuals:
  tokens: 78000
  tasks: 3
  commits: 6

tech-stack:
  added: []
  patterns:
    - "single ACCESSOR, not single writer: an AST rule that forbids reading a table's STATISTICAL columns outside one module, because REQ-006 binds how a belief may be read and not merely who may write it"
    - "a scan rule with a pinned LIMIT -- SELECT count(*) and SELECT id are proven NOT to fire, so nobody widens the rule into one people turn off"
    - "three-way file/live-CHECK/module-constant agreement for a migration, because apply_pending never re-runs an applied file and the suite's database persists"
    - "a frozen record with NO __bool__ and NO __len__, asserted on the class rather than by convention"
    - "an exclusion set imported by IDENTITY from the layer that owns it, asserted with `is`, so extending it upstream extends the consumer for free"
    - "provenance as columns plus a counter that structurally cannot be inflated: seed_prior writes prior_alpha/prior_beta and leaves n_obs at 0"
    - "the exact incomplete-beta quantile by bisection, checked against closed forms at n=1 and n=2 rather than a normal approximation"

key-files:
  created:
    - db/migrations/014_learning_provenance.sql
    - learning/scoring.py
    - learning/posteriors.py
    - learning/playbook.py
    - orchestrator/stages/learning_stage.py
    - tests/test_playbook_writer.py
    - tests/test_learning_scoring.py
    - tests/test_learning_maturation.py
  modified:
    - config/invariants.yaml
    - config/settings.py
    - learning/__init__.py
    - learning/scorecards.py
    - orchestrator/stages/__init__.py
    - tests/conftest.py
    - tests/test_permission_discipline.py
    - tests/test_schema_port.py
    - tests/test_strategy_cycle.py

key-decisions:
  - "Rule R -- an AST rule forbidding a STATISTICAL READ of playbook/posteriors outside the two accessors -- goes deliberately beyond REQ-007's write-only precedent, and the argument lives in the scan's own docstring because the next reader's instinct is to simplify it back. REQ-007 restricts WHO WRITES so open reads cost nothing; REQ-006 restricts HOW A BELIEF MAY BE READ, and a typed accessor nothing is forced to use guarantees nothing"
  - "Rule R's LIMIT is pinned by its own test: SELECT count(*) and SELECT id do NOT fire. A rule that flags everything is a rule people turn off, and 06-04's rollback proof counts both tables"
  - "`sync_stalled` appears in NO exclusion set anywhere in learning/. The scorer imports COLLECTION_ENDING_STATES and tests membership, so the correct rule falls out of the import; a test asserts identity (`is`), not equality"
  - "An `unreadable` publication that already holds a matured series IS scored. The exclusion predicate is `matured AND no usable series AND collection_stopped`, never `metrics_state IS NOT NULL` -- that predicate is terminal_reported, true for every state"
  - "SUCCESS_PERCENTILE = 0.5 (above the channel's own trailing median) is CLAUDE'S DISCRETION and is flagged here for operator review. The median is the one cut point that requires no number to be invented; any other bar would be a constant nothing in this project sources"
  - "MIN_COMPARATORS = 2 is a module constant, not a governance key. A percentile over one comparator can take exactly two values whatever the numbers are -- undefined, not imprecise. Where 'how much evidence is enough' begins is REQ-005's separate variance-derived question"
  - "The credible interval is the EXACT incomplete-beta inverse, not a normal approximation. 06-RESEARCH is explicit that the approximation is measurably wrong at very small n, and small n is every n this project will have for months"
  - "posteriors rows written by the tracer carry scope='global'. `posteriors` has scope but no channel or platform key, so a channel-scoped belief has nowhere to record WHICH channel it is about. Recorded as a deferred item for 06-03 rather than papered over with a scope value the table cannot substantiate"
  - "CENTRAL_METRIC_BY_PLATFORM lives in learning/scoring.py because metrics/collector.py's D-44 docstring asks for the cross-platform mapping to be applied at READ time in one documented place. The spellings are [UNVERIFIED] -- production holds zero metrics_timeseries rows -- and a mismatch surfaces as a deferral, loudly, not as a zero"
  - "seed_prior consults competitor_prior_weight as a CEILING on pseudo-observations rather than as a scaling factor, so the ceiling is checkable against a single row afterwards"

metrics:
  duration: "~5h"
  completed: 2026-09-07
  suite_before: 2799
  suite_after: 2951
  live_cost_usd: 0.00
---

# Phase 6 Plan 01: Learning-loop tracer Summary

One constructed matured publication travelled the whole learning spine on day one — the REQ-004
maturation gate, a log-then-percentile composite bounded in `[0,1]`, a `post_scores` row written
through the REQ-007 single writer, a Beta posterior with structural provenance, and a playbook row
read back as a typed `PlaybookEntry` — driven through the production state machine on a new
`learning` pipeline registered dark.

**Every proof in this plan ran against constructed rows — production has zero KPI observations.**
`metrics_timeseries` 0, `post_scores` 0, `posteriors` 0, `playbook` 0, `experiments` 0 (verified
2026-09-06), and the two publications this system ever made were deleted from the platforms before
any metric was collected. Nothing here is evidence about content, about attributes, or about what
works. It is evidence about MECHANISM. CLAUDE.md puts this phase last precisely because it "needs
accumulated real data to be anything other than untested code", and the honest job of this plan was
to be correct and ready and to fail closed until data arrives. Every fixture, helper and stage
output in this plan says `constructed` in its own words, so no later reader can upgrade it.

## What was built

| Artefact | What it does |
|---|---|
| `db/migrations/014_learning_provenance.sql` | `playbook.posterior_prob/ci_low/ci_high` become NOT NULL; `playbook.evidence_source` and `posteriors.prior_source/prior_alpha/prior_beta` make provenance a column; `post_scores.negative_signal_unmeasurable`; the `strategy_freezes` table |
| `config/invariants.yaml` + `config/settings.py` | Eight keys in one edit — six null, one `{}` with a per-entry refusal, one `false` — and seven named `InvariantNotSet` subclasses. No new number has a code default |
| `learning/scoring.py` | REQ-004's gate before any read or write; REQ-020's log-then-percentile composite as a weighted AVERAGE with the `[0,1]` bound checked as a typed refusal; the three-way scored/deferred/excluded split |
| `learning/posteriors.py` | The only writer AND the only statistical reader of `posteriors`. Conjugate update, one-way-door `seed_prior`, exact Beta credible interval |
| `learning/playbook.py` | The only writer AND the only statistical reader of `playbook`. `PlaybookEntry` with no `__bool__` and no `__len__`; `render_for_agent_context` labels a hypothesis as a hypothesis |
| `orchestrator/stages/learning_stage.py` | `PIPELINES['learning']` with all four stage names from day one; `stepcheck` and `promotion` record what they did NOT do, naming 06-05 and 06-04 |
| `tests/test_playbook_writer.py` | Migration 014's schema proven by executed statements, the eight keys' refusals, and the three-rule single-ACCESSOR scan |

## The three things a plan check caught, and how each is now mechanical

These were the defects the plan revision fixed, and a suite built on constructed data would have
ratified all three in silence.

**1. `sync_stalled` is not terminal, and the code cannot say otherwise.** `COLLECTION_ENDING_STATES`
holds `unreadable` only; migration 013's comment argues that split at length. So `learning/scoring.py`
names **no metrics state at all** — it imports the frozenset and tests membership, and the correct
rule falls out of the import rather than out of a list somebody maintained. Two tests hold it in
place: one asserts `scoring.COLLECTION_ENDING_STATES is collector.COLLECTION_ENDING_STATES`
(identity, so a copy fails), and an AST check asserts neither state string appears as a non-prose
constant anywhere in the module — with a non-vacuity guard, because the module DOES discuss both
states in prose in order to explain the rule.

**2. `unreadable` does not mean "never produced readings".** `_mark_unreadable` fires on a 404
regardless of prior readings — its own finding body prints the count — so a post deleted *after* its
window closed carries `unreadable` alongside a complete, valid, matured series, and that post is
scored. The predicate is `matured AND no usable series AND collection_stopped`, all three conjuncts
load-bearing. `metrics_state IS NOT NULL` is banned as a predicate and a test asserts it appears in
no SQL literal: that is `terminal_reported`, which is true for **every** state.

**3. REQ-006 needs a single ACCESSOR, not a single writer.** `learning/scorecards.py`'s "reading is
legal everywhere" precedent belongs to REQ-007, which restricts only writes. REQ-006 says no code
path may read a playbook entry as a boolean — so a later module running its own
`SELECT posterior_prob` and writing `if row.posterior_prob:` would misread a legitimate `0.0` (a
real, strongly held belief that the attribute does NOT work) as "no belief at all". Rule R makes the
typed accessor the only way to obtain the number. **The whole argument is written into the scan's
own module docstring**, not only here, because the next reader's instinct will be to simplify Rule R
back to the weaker precedent and it should meet the reasoning first.

## Rule R, and the limit that keeps it a rule

Three rules run over every production file, scope derived from disk via `PRODUCTION_PACKAGES`:

| Rule | Fires on | Origin |
|---|---|---|
| W | a literal `INSERT/UPDATE/DELETE/TRUNCATE` against `playbook` or `posteriors` | REQ-007's precedent |
| D | composed SQL beside either table — unscannable lands in the same branch as violating | REQ-007's precedent |
| R | a governed table in FROM/JOIN **and** a statistical column, or `SELECT *` | **new, REQ-006 only** |

Rule R's **limit is pinned by its own test**: `SELECT count(*) FROM playbook` and
`SELECT id FROM posteriors` do not fire, and neither does a statistical column name on an ungoverned
table. Existence and cardinality cannot misread a belief, and 06-04's rollback proof counts both
tables. A rule that flagged every mention would be a rule the next plan routes around.

Two further defences on the scan itself. Its constants (`GOVERNED_TABLES`, `ACCESSORS`,
`STATISTICAL_COLUMNS`) are asserted **by AST** to be built from literals only — a scan that took its
forbidden list from the module it scans is disarmed by editing that module. And non-vacuity is
asserted for **both** rules: `learning/playbook.py` and `learning/posteriors.py` must each still be
flagged by W *and* by R if they were scanned, so moving the statistical reads out of an accessor
turns the suite red instead of quietly leaving the exclusion shielding a module that is no longer
one.

Verified on disk before relying on it: **no production module outside the two accessors contains a
scannable access to either table today**, so Rule R shipped with zero day-one false positives.

## Migration 014 proves its own file, not the residue of an old run

`conftest`'s `apply_pending` applies only *unapplied* files and the test database persists between
sessions — so once a migration has run, its file can be edited to say anything and every schema
assertion still passes. This hole was closed for 013 only, after a mutation survived. 014 closes it
for itself, twice: a **three-way agreement** between the vocabulary the file declares, the
vocabulary the live CHECK enforces, and the constants `learning.playbook`/`learning.posteriors`
write, for both new CHECKs. Both constraints are therefore added with names of our own rather than
left to Postgres's auto-naming, so the test can look them up.

And the production scenario is proven directly: `test_migration_014_applies_cleanly_after_pending_012_and_013`
builds a **scratch schema to 011**, then drives it forward with ONE `apply_pending` call and asserts
all three files ran in order and 014's columns exist in the freshly-built schema. That is a proof
about the FILE, not about the suite database.

## The eight keys, all fail-closed, none defaulted

| Key | Ships | Getter | Raises | What is refused today |
|---|---|---|---|---|
| `evidence_thresholds` | `{}` (**repurposed**) | `get_evidence_precision(kpi)` | `EvidencePrecisionNotSet` | Any per-KPI sufficiency judgement. An empty dict remains legitimate for `get_evidence_thresholds`; a MISSING ENTRY is what refuses |
| `pooling_shrinkage_k` | `null` | `get_pooling_shrinkage_k` | `ShrinkageStrengthNotSet` | 06-03's hierarchical pooling |
| `step_change_freeze_cycles` | `null` | `get_step_change_freeze_cycles` | `FreezeWindowNotSet` | Sizing any REQ-024 freeze |
| `step_change_sensitivity` | `null` | `get_step_change_sensitivity` | `StepChangeSensitivityNotSet` | Classifying any drop as a step-change |
| `competitor_prior_weight` | `null` | `get_competitor_prior_weight` | `CompetitorPriorWeightNotSet` | **Writing any competitor-seeded prior at all** |
| `account_tier_boundaries` | `null` | `get_account_tier_boundaries` | `TierBoundariesNotSet` | REQ-020's size-comparable comparison set |
| `playbook_rule_threshold` | `null` | `get_playbook_rule_threshold` | `PlaybookRuleThresholdNotSet` | `PlaybookEntry.is_a_rule_in_force`, which RAISES rather than answering |
| `learning_trigger_enabled` | `false` | `learning_trigger_enabled()` | — | The recurring trigger. The one reader family where the missing value and the safe value coincide |

Every subclass inherits `InvariantNotSet`, so every `except InvariantNotSet` already written keeps
working. **No test defaults a value in**: where a set value is exercised it is injected into the
parsed cache explicitly (`tests/test_correlation_audit.py`'s precedent) and the governance file on
disk is never written by a test. Range checks are tested too — fail-closed is not only about null,
and a freeze of zero cycles or a shrinkage `k` below 1 is the same absent circuit breaker wearing a
value.

`evidence_thresholds`' repurposing is the one to flag loudly: it now holds per-KPI **precision
targets** (`credible_level`, `target_halfwidth`), not raw counts. A count there would be exactly the
hardcoded constant REQ-005 forbids, sitting in the governance file where later work would cite it as
settled.

The six null keys were also added to `tests/test_strategy_cycle.py`'s `NULL_KEY_REFUSALS` inventory,
which is derived from disk in both directions — adding them anywhere else would have turned that
test red, which is what it exists for.

## Mutations: seven applied, seven caught, zero survivors

Every mutation was reverted. Outcomes recorded verbatim.

**(a) Maturation refusal removed from `score_publication`** (`if False and now < matured_at`).
`4 failed, 44 passed`. Red: `test_a_day_two_tiktok_publication_cannot_reach_post_scores`
(*DID NOT RAISE NotYetMatured*), `test_the_same_publication_scores_once_its_window_has_closed`
(*DID NOT RAISE NotYetMatured*), `test_a_safety_pull_is_not_gated_on_maturation`, and
`test_deferrals_surface_as_a_named_backlog_and_not_as_silence`
(*assert {'no_series'} == {'no_series', 'not_yet_matured'}*). Every matured-path scoring test in
`test_learning_scoring.py` stayed green. **CAUGHT.**

**(b) Composite made an unbounded sum** (`composite = central + trend`). Ten tests red, the named
one among them: `test_a_composite_outside_zero_to_one_is_a_typed_refusal` —
*learning.scoring.CompositeOutOfRange: composite_score is 2.0, outside [0, 1]*. The tracer stage
failed rather than writing an out-of-range row. **CAUGHT.**

**(c) `STAGE_PROMOTION` reordered before `STAGE_STEPCHECK`.** `2 failed, 34 passed`. Red at the
seam: `test_the_stage_order_is_asserted_at_the_state_machine_seam` —
*a freeze detected by stepcheck must be visible to the SAME run's promotion stage* — asserted from
`pipeline_stages` rows by id and completion time, not from the module's list. The registry
assertion `test_the_learning_pipeline_is_registered_with_all_four_stages` also went red. The tracer
test, which compares row order against `STAGE_NAMES`, followed the mutation and stayed green — which
is precisely why the seam test exists. **CAUGHT.**

**(d) A `posteriors` INSERT planted in a synthetic module under `learning/`.** The scan named it by
file and line: *learning/backfill_probe.py: [rule W] line 6: insert into posteriors (scope,
attribute, value) values (%s, %s, %s)*. **CAUGHT.**

**(e) `seed_prior` made to increment `n_obs`** (`int(alpha0 + beta0 - 2)` instead of `0`).
`1 failed, 35 passed`: `test_a_competitor_seed_leaves_n_obs_at_zero` — *however much competitor
evidence shaped the prior, this row has seen none of OUR posts*. 06-RESEARCH's A3 laundering trap,
made mechanical. **CAUGHT.**

**(f) `METRICS_STATE_SYNC_STALLED` added to the scorer's exclusion set.** `3 failed, 9 passed`. Red:
`test_the_deferral_resolves_when_a_reading_finally_lands` (*assert [] == [4]*),
`test_a_sync_stalled_publication_is_deferred_and_stays_a_candidate` (*assert [] == [4]*), and
`test_the_scorer_applies_the_collectors_own_frozenset_by_identity`. **Both `unreadable` tests stayed
GREEN** — the exclusion test and the already-has-a-series test — so the two states are provably
distinguishable by the suite. This is the exact error the plan check caught in an earlier draft, and
constructed data would otherwise have ratified it. **CAUGHT.**

**(g) A statistical read planted in a production module, then a count.** Part 1:
`SELECT posterior_prob, status FROM playbook` with `if row[0]:` — the exact unguarded path Rule R
exists to close. Named by file and line: *learning/backfill_probe.py: [rule R] line 6: select
posterior_prob, status from playbook where id = %s*. Part 2: the same file replaced with
`SELECT count(*) FROM playbook` and `SELECT id FROM posteriors` — `1 passed`, Rule R did **not**
fire. Both halves matter: a rule that catches nothing is vacuous, and a rule that catches everything
is one people turn off. **CAUGHT, and its limit confirmed.**

## Deviations from Plan

### Auto-fixed issues

**1. [Rule 3 — Blocking] `tests/conftest.py` `B5_TABLES` did not know about `strategy_freezes`**
- **Found during:** Task 1
- **Issue:** `test_the_truncate_list_covers_every_table_in_the_schema` fails on any new table nobody
  lists — rows would otherwise leak between tests and produce failures that depend on collection
  order.
- **Fix:** added `strategy_freezes` to `B5_TABLES` in the same commit that creates the table, with
  the reason recorded inline.
- **Commit:** `c16d7ff`

**2. [Rule 3 — Blocking] `tests/test_strategy_cycle.py`'s null-key inventory is derived from disk**
- **Found during:** Task 1
- **Issue:** `test_the_inventory_lists_exactly_the_keys_that_are_null_on_disk` compares
  `NULL_KEY_REFUSALS` against every null key in the file, in **both** directions. Adding six null
  keys without recording their refusal paths would have turned it red — which is exactly what that
  test is for.
- **Fix:** six `NullKeyRefusal` entries added, each naming its getter, its named exception, the
  production site that refuses, and the consequence. `test_the_two_keys_phase_5_owns_are_the_two_its_criteria_cite`
  filters on `phase == "Phase 5"` and is unaffected.
- **Commit:** `c16d7ff`

**3. [Rule 3 — Blocking] the cascade scan's scope drift check caught `learning_stage.py`**
- **Found during:** Task 3's regression chunk
- **Issue:** `test_the_cascade_scan_scope_covers_every_module_that_joins_the_cascade` reported
  *module(s) import from agents/ or strategy/ and no cascade scan covers them*.
  `orchestrator/stages/learning_stage.py` imports `strategy.correlation.CATEGORICAL_COLUMNS`, so the
  import graph says it joined the cascade.
- **Fix:** listed in `CASCADE_EXTRA_MODULES` beside `strategy_stage.py` rather than exempted. The
  exemptions in that file are for modules that borrow one constant and are otherwise something else;
  a stage-body module is not something else. `test_permission_discipline.py` 55 passed after.
- **Commit:** `8e9db54`

**4. [Rule 3 — Blocking] `tests/test_schema_port.py`'s §B5 column contract is an exact set**
- **Found during:** Task 3's regression chunk
- **Issue:** three failures — `post_scores`, `posteriors` and `playbook` each reported
  *unexpected=[...]* for migration 014's new columns, and `test_playbook_has_a_working_full_text_index`
  hit *NotNullViolation on posterior_prob* because it inserted a row without the now-required
  statistical columns.
- **Fix:** the three extensions recorded BY NAME with rationale beside them, following that file's
  own stated discharge — "the discharge for a deliberate extension is writing it down, not relaxing
  the equality check that would otherwise have caught it". The `n_obs`-counts-own-observations rule
  is restated next to the `posteriors` columns on purpose: a schema comment outlives a docstring.
  The FTS test now supplies constructed `posterior_prob`/`ci_low`/`ci_high`. 79 passed after.
- **Commit:** `1e5a171`

**5. [Rule 2 — Missing critical functionality] the scan's evidence now names the LINE**
- **Found during:** Task 3, mutation (d)
- **Issue:** the REQ-007 precedent's Rule W reports only the offending SQL text, so a planted
  violation is not actionable from the failure message alone.
- **Fix:** W and R evidence carry `line {node.lineno}`. Confirmed by mutations (d) and (g), both of
  which named file and line.
- **Commit:** `8e9db54`

**6. [Rule 1 — Bug] `get_playbook_rule_threshold`'s refusal did not say what was refused**
- **Found during:** Task 1's first test run
- **Issue:** the message named the key and the file but not the refused action, so
  `test_each_getter_refuses_and_says_what_is_refused` was red. Fixed the MESSAGE rather than
  weakening the assertion.
- **Commit:** `c16d7ff` (caught and fixed before that commit was made, so the message and the test
  land together)

### Not deviations, but worth recording

- **`tests/test_playbook_writer.py` carries both Task 1's schema/config tests and Task 3's scans**,
  as the plan's own `files_modified` lists for both tasks. The file therefore landed with Task 3's
  commit rather than Task 1's; Task 1's schema work and Task 3's scan work are separately reviewable
  by section.

- **The broken-windows ledger could not be appended to**, and the cause is pre-existing rather than
  this plan's: `gsd-tools windows append` refuses with
  *`Ledger entry 32 has invalid kind: "structural-gap"`*. Population is best-effort by contract and
  never blocks, and out-of-scope repairs are not this plan's to make, so the two items that would
  have gone in — `CENTRAL_METRIC_BY_PLATFORM` being `[UNVERIFIED]`, and the two thin stage bodies —
  are recorded in **Deferred Items** below and in `STATE.md` instead. Whoever fixes entry 32's kind
  should file them.

- **A fifth scope-drift check fired**, and it was right: `tests/test_schema_port.py` asserts each
  §B5 table's column set EXACTLY, so migration 014's three new columns arrived as *unexpected*. The
  discharge that file demands is writing the extension down with a rationale, not relaxing the
  equality check that would otherwise catch an accidental one — done, with the `n_obs`-counts-own-
  observations rule restated beside the `posteriors` columns because a schema comment outlives a
  docstring. Its full-text-index test also had to start supplying `posterior_prob`/`ci_low`/`ci_high`,
  which 014 made NOT NULL.

## Known Stubs

None that block this plan's goal. Two deliberate thin-but-real bodies, both of which SAY so in
`output_json` at runtime and name the plan that owns the missing half:

| Site | State | Owner |
|---|---|---|
| `learning_stage.run_stepcheck` | counts open freezes, records `"step-change detection arrives in 06-05"` | 06-05 |
| `learning_stage.run_promotion` | counts playbook entries, records `"promotion and demotion arrive in 06-04"` | 06-04 |

These are not stubs in the hazardous sense — nothing renders them as data, and a stage that
completed silently is exactly what they avoid.

## Deferred Items

1. **`posteriors` has no channel or platform key.** The tracer writes `scope='global'` because a
   channel-scoped belief has nowhere to record WHICH channel it is about (`posteriors` has `scope`
   but no FK). 06-03's hierarchical pooling needs that key; writing `scope='channel'` today would
   claim a specificity the table cannot express.
2. **`CENTRAL_METRIC_BY_PLATFORM` is `[UNVERIFIED]`.** The spellings (`tiktok.views`,
   `instagram.reach`, `facebook.reach`) are `metrics/collector.py`'s own docstring examples, and
   production holds zero `metrics_timeseries` rows, so no row has ever confirmed them. The first live
   collection settles it. A mismatch surfaces as a growing deferral count, loudly, not as a zero.
3. **Winsorization is a no-op at small n by construction** (`int(n * fraction) == 0` until n is large
   enough). Documented and tested as intended behaviour, not a bug — trimming "the top 5%" of three
   posts cannot be done, and always capping the maximum would delete the most informative
   observation in a thin window. It becomes live the moment a channel has ~20 comparable posts.
4. **`SUCCESS_PERCENTILE = 0.5` needs operator review.** Recorded below.

## For the operator

**One definitional choice made by Claude, flagged for review:** a scored post counts as a SUCCESS
for the Beta update when `percentile_rank >= 0.5` — above the channel's own trailing median.
Deliberately not a governance key, because the median is the one cut point that requires no number
to be invented; any other bar (0.6, the top third, the top quartile) would be a constant nothing in
this project sources, i.e. the `[M]`-into-fact move the evidence discipline forbids. If a different
bar is wanted, that is a decision to make explicitly in `config/invariants.yaml`, with reasons.

**Six new null keys** are listed in the table above, all fail-closed. Nothing in this phase can act
until they are set, and that is the intended state — `competitor_prior_weight` especially, which
today makes writing a competitor-seeded prior impossible at all.

## Verification

- `tests/test_playbook_writer.py tests/test_learning_scoring.py tests/test_learning_maturation.py`
  — **140 passed**
- Chunk `tests/test_[a-f]*.py` — **984 passed, 12 deselected**
- Chunk `tests/test_[g-q]*.py` — **980 passed, 31 deselected** (after deviation 3's fix)
- Chunk `tests/test_[r-z]*.py` — **987 passed, 10 deselected** (after deviation 4's fix)
- **Suite total: 2,951 non-slow, 0 failing**, from a 2,799 baseline (+152)
- Migration 014 proven against the migrated schema by executed DDL/DML, including the
  three-pending-migrations scenario against a scratch schema built to 011
- Live spend: **$0.00**. This phase's spine is arithmetic and SQL; no model call is reachable from
  any module in it.

## Self-Check: PASSED

All nine files claimed above exist on disk. All five commits exist in `git log`
(`c16d7ff`, `4f862e0`, `ff999de`, `8e9db54`, `1e5a171`), on branch
`worktree-g-02-2-capsys-token-tests`. The seven mutations were each reverted and the plan's three
test files re-run green (140 passed) before the suite chunks were taken.
