---
phase: 08-sandbox-synthetic-audience-pre-testing
plan: 03
subsystem: sandbox
tags: [req-033, req-013, req-012, req-009, d-62, d-61, gdpr, field-absence, three-way-agreement, provenance]
status: complete

requires:
  - db/migrations/018_sandbox_verdicts.sql (Wave 1 — the two NAMED CHECKs this plan compares three ways)
  - sandbox/personas.py (Wave 1 — PersonaRecord's closed-Literal shape, extended not replaced)
  - sandbox/gates.py (SANDBOX_PROVENANCE, VERDICT_VOCABULARY — read, not modified)
  - research/tagging.py (PATTERN_MIN_EXAMPLES / PATTERN_MIN_CREATORS, the trust-floor precedent; TrustedPattern, the aggregate producer's shape)
  - tests/test_playbook_writer.py (migration 014's three-way-agreement test shape)
  - learning/evidence.py (OwnEvidence — the "prove absence, not filter presence" precedent)
provides:
  - sandbox.personas.build_personas — D-62's 15–20 panel, deterministic, floor-gated
  - sandbox.personas.AudienceSegment / AggregateCohort / fixture_cohort — the aggregate input, counts only
  - sandbox.personas.InsufficientAggregateEvidence — the named refusal below the floor
  - sandbox.personas.PERSONA_MIN_AGGREGATE_POSTS / PERSONA_MIN_CREATORS / PERSONA_PANEL_MIN / PERSONA_PANEL_MAX / ATTENTION_BRACKETS
  - tests/test_personas.py — the recursive field-shape proof of criterion 1, with a planted-field control
  - tests/test_sandbox_provenance.py — the three-way agreement for both of 018's CHECKs
affects:
  - 08-05 (aggregate verdict) — build_personas(fixture_cohort()) is the panel to wire into generate_variant's still-empty default
  - 08-04 (calibration) — panels are comparable only within a PERSONA_SET_VERSION; this plan did not bump it (see Deviations)

tech-stack:
  added: []
  patterns:
    - "field absence by TYPE, walked RECURSIVELY through nested records, with a non-zero record floor and a planted-field negative control"
    - "identity dropped at the INPUT boundary, one step earlier than the output record"
    - "a trust floor DERIVED from an existing constant in another module, with the derivation asserted across the two modules rather than commented"
    - "three-way agreement (module constant / migration text / live CHECK) with an injectable parser, so the drift control runs against a mutated COPY instead of editing the real migration"
    - "an ABSENCE (no DEFAULT) asserted at all three tiers, because an absence decays with nothing going red"

key-files:
  created:
    - tests/test_personas.py
    - tests/test_sandbox_provenance.py
  modified:
    - sandbox/personas.py

decisions:
  - "PERSONA_MIN_AGGREGATE_POSTS = 100 is DERIVED (PERSONA_PANEL_MAX x research.tagging.PATTERN_MIN_EXAMPLES), not chosen, and the derivation is asserted across the two modules because either constant can be edited without the other."
  - "PERSONA_MIN_CREATORS = 3 takes the UPPER bound of the roadmap's 2-3 creator range where tagging took the lower: a pattern claim survives one creator repeating something, a population claim does not."
  - "creator_evidence is max(), never sum(). Summing counts one competitor once per slice, which is exactly how a one-competitor cohort clears a three-competitor floor."
  - "build_personas is deterministic arithmetic, not a model call. Spending calls to invent the panel would add a second open-ended cost surface upstream of the 15-20 bounded calls per post D-62 already commits to."
  - "One seat reserved per segment BEFORE proportional allocation — REQ-012's principle: diversity is an explicit quota, not a by-product a dominant segment can starve."
  - "attention is spread across the panel, not sampled: no aggregate field this project collects measures it, so a uniform panel would encode a correlation nobody has evidence for."
  - "The drift controls run the real parser against MUTATED COPIES in memory rather than editing db/migrations/018_*.sql and reverting — out of scope to edit, and a plant-and-revert proves it once, off the record."
  - "[DEVIATION] generate_variant's empty persona panel was NOT wired. See Deviations."
  - "[DEVIATION] PERSONA_SET_VERSION was NOT bumped. See Deviations."

metrics:
  duration: ~70 min
  completed: 2026-09-08
  tasks: 2
  commits: 3

actuals:
  tokens: 14700
  tasks: 2
  commits: 3
---

# Phase 8 Plan 03: The Real Persona Panel and the Provenance Three-Way Agreement — Summary

The sandbox now has D-62's 15–20-persona panel, built by deterministic
arithmetic from floor-gated aggregate fixture evidence and refusing by name
below the floor; criterion 1's GDPR defence is proved by a recursive walk over
the field TYPES of every record in the module, observed going red against
forbidden fields planted on disk; and migration 018's two named CHECKs are now
pinned three ways, so the file cannot drift from the schema it produced.

## What was built

**Task 1 — the panel** (RED `ed74114`, GREEN `33e9714`)

- `AudienceSegment` / `AggregateCohort` — the aggregate evidence a panel may be
  built from. **Counts only.** `research.tagging.TrustedPattern`, the shape the
  real aggregate producer emits, carries `post_ids` and `competitor_ids` because
  the research digest needs a row id per claim. This input type drops them, so
  identity is dropped at the sandbox's **input boundary** — one step earlier
  than `PersonaRecord` — and never enters the package rather than entering and
  going unused.
- `PERSONA_MIN_AGGREGATE_POSTS = 100` / `PERSONA_MIN_CREATORS = 3`, the trust
  floor, with `InsufficientAggregateEvidence` raised below it. Absent, not
  hedged (`research/tagging.py`'s rule) — a thin panel is indistinguishable
  downstream from a well-evidenced one, because the verdict row records the
  panel *version*, not the panel's evidence.
- `build_personas(cohort)` — always 15–20 records, deterministic, one seat
  reserved per observed segment before largest-remainder proportional
  allocation, `attention` spread rather than sampled.
- `fixture_cohort()` — constructed, named for what it is, clears both floors.
- Module docstring now states the **REQ-013 constraint on real data**: when
  aggregate data is wired in it arrives through the identity-isolated
  `research/` worker and a `research/tagging.py`-style aggregation, never a new
  or bypass scraper. That paragraph is backed by a structural check, not trusted
  as prose (below).

**Task 2 — provenance pinned three ways** (`1e2da78`)

`tests/test_sandbox_provenance.py`. Both of migration 018's named CHECKs
compared across the module constant, the migration file's text and the live
`pg_constraint` definition, because `apply_pending` never re-runs an applied
file and the suite's database persists — so once 018 has run, its text and the
schema have no remaining connection and a reverted migration ships green under
every database-only assertion.

REQ-033's deliberate no-`DEFAULT` deviation from 014 is proved at **all three
tiers** — the live column has no default, the file declares none, and the
database refuses an `INSERT` that omits `provenance` — because "no DEFAULT" is
an *absence*, and an absence is the one property that decays without anything
going red. `predicted_at` is bracketed by the **database's** clock on both sides
of the insert, and made structural: the string `predicted_at` appears nowhere in
`sandbox/gates.py`, the only module allowed to write the table, so no code path
can supply a time and a prediction cannot be backdated.

## The field-shape test was OBSERVED RED against planted forbidden fields

Planted on disk, not argued:

```
sandbox/personas.py:125   scraped_handle: str = ""        (on PersonaRecord)
sandbox/personas.py:161   competitor_handle: str = ""     (on AudienceSegment)
```

```
FAILED tests/test_personas.py::test_persona_schema_has_no_individual_identifying_field
E  AssertionError: these fields could hold an individual's name, handle or post
   reference: ["PersonaRecord.scraped_handle: <class 'str'>",
               "AudienceSegment.competitor_handle: <class 'str'>",
               'AggregateCohort.segments: tuple[sandbox.personas.AudienceSegment, ...]']
```

The third line is the one worth reading: `AggregateCohort.segments` was flagged
**because** the nested `AudienceSegment` gained an open field. The recursive
walk is not blind to what is inside a container — which a non-recursive walk
would have been, and which is exactly how a `str` would have been smuggled one
level down. Both plants reverted (`sed -i` delete) before the commit; the module
returned to 29/29 green.

## Every check that iterates has a floor, and each floor was demonstrated

| Floor | Guards | Demonstration | Observed |
|---|---|---|---|
| `>= 3` records, `PersonaRecord`/`AudienceSegment`/`AggregateCohort` present by name, non-empty `dataclasses.fields()` per record | the field-shape walk | a walk over one record, or zero, passes every assertion inside it | in-suite |
| `test_the_field_shape_predicate_reports_every_planted_identifying_field` | the predicate itself | six-field planted record; the five open fields flagged, the closed `Literal` not | 1 passed |
| `test_the_field_shape_predicate_accepts_the_real_record` | the same predicate, other direction | a predicate that rejected everything would pass the control above and prove nothing | 1 passed |
| `assert seen_imports` + `>= 3` files | the scraper import scan | an AST walk that parsed nothing would report no offences | in-suite |
| `test_the_scraper_import_scan_catches_a_planted_import` | the same scan | `import nodriver` / `from research import identity` in planted source, both seen | 1 passed |
| `test_the_module_side_vocabularies_are_not_empty` | both three-way comparisons | two empty sets are equal; `VERDICT_VOCABULARY = ()` beside a lost CHECK would satisfy `file == constants == db` and assert nothing | 1 passed |
| `test_the_three_way_comparison_catches_a_migration_file_edited_after_it_ran` | both three-way comparisons | the real parser run against mutated copies: a widened verdict vocabulary and a `'sandbox','own'` laundering channel, each disagreeing with both the constant and the live constraint | 1 passed |
| `test_the_declared_constraint_reader_returns_nothing_when_the_name_is_gone` | the `is not None` guards | a deleted constraint must return `None`, not an empty set silently compared | 1 passed |
| `test_the_no_default_file_check_catches_a_default_being_added` | the no-`DEFAULT` file tier | `DEFAULT 'own'` added to a copy, detected | 1 passed |
| `test_the_two_named_checks_are_the_only_ones_on_the_table` | the whole of Task 2 | a third, unnamed CHECK would be enforced just as hard and compared by nothing | 1 passed |

Each mutation control asserts **its own mutation applied** (`widened != real`)
before asserting the disagreement, so a reshaped migration turns the control red
instead of quietly making it vacuous.

The drift controls run against **mutated copies held in memory**, not against
the real file. Editing `db/migrations/018_*.sql`, observing red and reverting
proves the same thing once, off the record, and leaves the repository one crash
away from a corrupted migration — and 018 is explicitly outside this plan's
scope to edit. The injectable parser puts the proof in the suite permanently
instead.

## Deviations

**`[DEVIATION]` `generate_variant`'s empty persona panel was NOT wired, and the
Wave 1 stub is therefore only half closed.** `generation/pipeline.py` is in no
`files_modified` for this plan, and two sibling agents were committing to this
same branch while it ran. More decisively, it would not have worked:
`pipeline.py:472` pairs `sandbox_personas: Sequence[PersonaRecord] = ()` with
`sandbox_classifier: Callable[...] | None = None`, and a `None` classifier falls
through to `_default_judge` → `run_structured_call`. Swapping the default to a
real 18-persona panel would make **every** `generate_variant` test in the suite
attempt live Haiku calls — 08-01 measured this and documented it as the reason
the default is empty. What this plan owed was the panel, and the panel exists:
`build_personas(fixture_cohort())` returns 18 records. Wiring it requires a
suite-safe classifier default, which is a decision belonging to 08-05 (the plan
that owns the aggregate verdict and the call path), not one a parallel agent
should make by editing another plan's file. Rejected alternative: wire it and
inject stubs across the five affected test modules — that is a five-module edit
outside this plan's scope, made blind, during a three-agent parallel run.

**`[DEVIATION]` `PERSONA_SET_VERSION` was NOT bumped from `"08-01-tracer"`.**
The panel changed, and that constant exists precisely so verdicts from different
panels are not pooled (08-04's calibration job must never compare them). It was
left alone because **no verdict row from the real panel exists yet** — the
pipeline default is still empty (above), so every row ever written under
`08-01-tracer` was in fact produced by the tracer persona, and the label is
currently true. Bumping it now would make it false in the other direction:
history would claim rows came from a panel that had not yet run. The bump
belongs in the same commit that wires the panel into `generate_variant`, which
is 08-05's. **This is a real trip hazard and is recorded as such** — 08-05 must
bump it, and if it does not, calibration will pool eighteen-persona verdicts
with tracer verdicts under one version string.

**`[DEVIATION]` The floor constants are module constants, not
`config/invariants.yaml` entries.** `research/tagging.py`'s own comment says its
floors would belong in `invariants.yaml` if raised, *because they gate what
reaches a strategy*. These do not: D-61 makes the sandbox advisory and REQ-033
forbids its output from becoming a KPI, so nothing downstream of this floor can
change a strategy. The reasoning is recorded at the constant, including the
condition under which it would flip (the sandbox being given authority).

## Not mine / carried forward

- **`tests/test_scorecard_writer.py::test_only_one_production_module_writes_the_guarded_tables`
  remains RED**, pre-dating Phase 8 (`ops/reporting.py`, WINDOWS #51). A sibling
  agent owns that fix this wave. Not touched, not re-logged.
- **Per-persona cost is still `[ASSUMED]`** (`SANDBOX_LLM_COST_USD = "0.0020"`).
  No persona call has ever been made in this codebase, and this plan made none —
  `build_personas` is arithmetic. With the panel now at 18 records, the assumed
  per-post figure is ~$0.036, which is an extrapolation of an extrapolation.
  Measure it on the first real run.
- **Predictive validity remains UNKNOWN.** A panel built from a *fixture* cohort
  predicts nothing about any audience, and nothing here claims otherwise.

## Known Stubs

- **`generate_variant`'s sandbox panel still defaults to `()`.** Wave 1's stub is
  half closed: the real panel now exists and is tested, but production still
  writes no verdict until 08-05 wires it and supplies a suite-safe classifier
  default. Rationale above; this does not prevent *this* plan's goal (a real,
  GDPR-safe, floor-gated panel plus durable provenance) from being achieved, but
  it does mean criterion 3 accumulates no calibration data yet.
- **`fixture_cohort()` is constructed from no data.** Intentional and named:
  D-53.2 and the unattended-run exclusion both forbid a live scrape in this
  phase. Real aggregate data arrives through `research/` per REQ-013, and the
  import scan is what keeps a second scraper from appearing here.

## Verification

| Command | Collected | Result |
|---|---|---|
| `pytest -q tests/test_personas.py` | 29 | **29 passed** |
| `pytest -q tests/test_sandbox_provenance.py` | 17 | **17 passed** |
| `pytest -q tests/test_personas.py tests/test_sandbox_provenance.py` (the plan's own verification) | 46 | **46 passed** |
| `pytest -q tests/test_sandbox_writer.py tests/test_sandbox_pipeline.py` (Wave 1, unbroken by the extension) | 63 | **63 passed** |
| `pytest -q tests/test_permission_discipline.py` (AST tripwires over the grown `sandbox/personas.py`) | 56 | **56 passed** |

Every filtered command was run through `--collect-only -q` first; the counts
above are observed collection counts, not estimates.

**No live scrape was invoked anywhere.** Asserted structurally as well as
observed: `test_no_module_in_the_sandbox_package_can_reach_a_scraper` walks the
imports of every file in `sandbox/` against a forbidden set (`nodriver`,
`zendriver`, `camoufox`, `playwright`, `selenium`, `requests`, `httpx`,
`urllib.request`, and the five `research/` scraping modules), with a non-empty
floor and a planted-import control. No migration was run against production, no
production Supabase connection was opened, no publish, no service change, no
autonomy-level change. `db/migrations/018_*.sql`, `learning/calibration.py`,
`ops/reporting.py`, `learning/scorecards.py` and `generation/qa_gates.py` are
untouched at HEAD by this plan; every commit was staged by explicit path.

## Self-Check: PASSED

`sandbox/personas.py`, `tests/test_personas.py` and
`tests/test_sandbox_provenance.py` all present on disk; all three commits
(`ed74114`, `33e9714`, `1e2da78`) present in `git log`.
