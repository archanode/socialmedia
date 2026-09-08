---
phase: 08-sandbox-synthetic-audience-pre-testing
plan: 01
subsystem: sandbox
tags: [req-033, req-006, req-007, req-018, req-009, tracer, containment, ast-scan, provenance]
status: complete

requires:
  - db/migrations/002_full_schema.sql (content_variants, cost_ledger)
  - db/migrations/014_learning_provenance.sql (the provenance-column pattern, CHECK copied, DEFAULT deliberately dropped)
  - generation/qa_gates.py (GATE_ORDER / COMPLIANCE_KEY shape, the ledger-before-call ordering, the classifier seam)
  - orchestrator.agent_stage.run_structured_call (the only sanctioned model seam)
  - tests/test_scorecard_writer.py (_prose_ids/_normalize/_call_name, Rule W + Rule D)
  - tests/test_playbook_writer.py (Rule R, the stricter REQ-006 read standard)
provides:
  - db/migrations/018_sandbox_verdicts.sql — the sandbox_verdicts table, provenance TEXT NOT NULL with no DEFAULT
  - sandbox.personas.PersonaRecord / fixture_persona / PERSONA_SET_VERSION
  - sandbox.gates.run_sandbox / SandboxVerdict / PersonaJudgment / SANDBOX_PROVENANCE / persona_prompt
  - generate_variant's sandbox_personas + sandbox_classifier seams
  - tests/test_sandbox_writer.py — the two-direction containment scan with both floors
affects:
  - 08-03 (persona construction) — extends PersonaRecord's closed-Literal shape and supplies the real 15-20 panel
  - 08-04 (calibration) — reads sandbox_verdicts; the reverse scan already forbids it writing them
  - 08-05 (aggregate verdict, SANDBOX_KEY) — populates the NULL-ordinal aggregate row
  - every future plan — `sandbox` is now in PRODUCTION_PACKAGES, so all existing AST tripwires cover it

tech-stack:
  added: []
  patterns:
    - "provenance as a COLUMN with a named CHECK and NO DEFAULT (014's shape, its default deliberately dropped)"
    - "field-absence by TYPE: every persona field a closed Literal, so criterion 1 has nowhere to fail"
    - "ledger-write-before-call (WR-05), applied to the most call-dense stage in the system"
    - "ordering proven twice: functionally from inside the run, structurally by line position"
    - "two-direction AST containment scan, each direction carrying both non-vacuity floors"

key-files:
  created:
    - db/migrations/018_sandbox_verdicts.sql
    - sandbox/__init__.py
    - sandbox/personas.py
    - sandbox/gates.py
    - tests/test_sandbox_pipeline.py
    - tests/test_sandbox_writer.py
  modified:
    - generation/pipeline.py
    - tests/test_permission_discipline.py
    - tests/conftest.py

decisions:
  - "The sandbox call sits AFTER `selected = qa_gates.all_passed(verdicts)`, not before it. Position still satisfies REQ-033 (it precedes the only write that makes a variant selectable) and it makes D-61 visible in the code's own order: by the time the sandbox runs there is nothing left for it to influence."
  - "SANDBOX_KEY was NOT built in this plan. The plan-checker's correction is honoured: COMPLIANCE_KEY is an imprecise analogy because qa_gates.all_passed DOES consult it. The verdict lives in its own table, qa_json never sees it, and 08-05 formalises the companion key."
  - "[DEVIATION] tests/conftest.py edited (not in files_modified) to add sandbox_verdicts to B5_TABLES."
  - "[DEVIATION] generate_variant's sandbox panel defaults to EMPTY, and the call is not wrapped in try/except."
  - "The forward scan has NO exemption at all, unlike REQ-007's single-chokepoint precedent, so its floor had to be a different shape: the real accessors must show ALL FOUR guarded tables."

metrics:
  duration: ~95 min
  completed: 2026-09-08
  tasks: 2
  commits: 3

actuals:
  tokens: 21600
  tasks: 2
  commits: 3
---

# Phase 8 Plan 01: The Sandbox Tracer and the REQ-033 Containment Scan — Summary

One generated variant now travels the real pipeline to a persisted,
provenance-tagged sandbox verdict written before it can become selectable, and a
two-direction AST scan — each direction carrying both non-vacuity floors, both
observed catching a planted violation on disk — proves nothing in `sandbox/` can
reach the four governed tables and nothing outside `sandbox/gates.py` can forge a
verdict.

## What was built

**Task 1 — the tracer** (`7ebfb4c`, test-first at `4c87ad8`)

- `db/migrations/018_sandbox_verdicts.sql`. `provenance TEXT NOT NULL` with **no
  `DEFAULT`** and two **named** CHECK constraints
  (`sandbox_verdicts_provenance_vocabulary`, `sandbox_verdicts_verdict_vocabulary`).
  Migration 014's CHECK shape copied, its `DEFAULT` deliberately dropped: every
  row here is synthetic, so there is no safe direction for a default to lean and a
  forgetful writer must hit the NOT NULL rather than silently pass.
  `persona_ordinal` is nullable — an integer marks one persona's verdict, NULL
  marks 08-05's aggregate row. `ON DELETE RESTRICT`, because a prediction that
  vanishes when somebody tidies a variant takes the calibration record with it.
- `sandbox/personas.py`. `PersonaRecord` is a frozen dataclass whose **every field
  is a closed `Literal`** — age bracket, interest category, engagement bucket,
  attention bracket. Criterion 1 is enforced by there being nowhere to put a name,
  handle or post reference, not by a filter that scans for one. `PERSONA_SET_VERSION`
  is a module constant rather than a record field precisely so no free-text slot
  exists. One `fixture_persona()`, named for what it is.
- `sandbox/gates.py`. `run_sandbox` makes **one bounded `run_structured_call` per
  persona** (Haiku 4.5, `max_budget_usd` 0.10, never `claude_agent_sdk.query`),
  writes the `cost_ledger` row **before** each call (WR-05), and persists each
  verdict as it arrives rather than batching — a panel of twenty that dies on the
  eighteenth call must not lose the seventeen judgements already paid for.
- `generation/pipeline.py`. One `run_sandbox` call between `run_gates` (line 789)
  and the `UPDATE content_variants ... is_selected` write. `selected` is untouched.
- `sandbox` added to `PRODUCTION_PACKAGES` and `sandbox_verdicts` to `B5_TABLES`,
  in the same commit that creates the package and the table.

**Task 2 — the containment scan** (`3a16000`)

`tests/test_sandbox_writer.py`, 47 tests. Forward: Rule W + Rule D over
`post_scores`/`agent_scorecards`/`posteriors`/`playbook`, **plus Rule R** (the
stricter REQ-006 statistical-read prohibition) over the two belief tables, plus a
three-shape name check on `strategy.cascade.activate_strategy`. Reverse: Rule W +
Rule D over `sandbox_verdicts` across the whole production tree except
`sandbox/gates.py`. Helpers (`_prose_ids`, `_normalize`, `_call_name`) imported
from the precedent; every guarded name **restated**, never imported from the thing
scanned, each with a drift test against the schema or the migration.

## Both non-vacuity floors, written and OBSERVED catching a planted violation

Written in the same commit as the scan, as required. Each was then demonstrated
against a real failure rather than trusted because it is green:

| Floor | Direction | Demonstration | Observed |
|---|---|---|---|
| `test_the_forward_scan_catches_a_real_write` | forward | 7 evasion shapes (plain, UPDATE, DELETE, TRUNCATE, multi-line, schema-qualified+quoted, adjacent-literal) over the REAL scan; `test_every_guarded_table_appears_in_the_corpus` proves all four tables are exercised | 7 passed |
| `test_the_real_writers_of_all_four_tables_would_be_flagged` | forward | the forward analogue of "the chokepoint would be flagged": the real accessors must show **all four** tables, not a subset. Stripping `INSERT INTO post_scores` from `learning/scorecards.py` in memory drops `post_scores` from the visible set → **floor goes red** | verified |
| `test_the_reverse_scan_catches_a_real_write` | reverse | the same 7 shapes over `sandbox_verdicts` | 7 passed |
| `test_the_chokepoint_itself_would_be_flagged_if_it_were_scanned` | reverse | `sandbox/gates.py` must itself trip Rule W. Replacing its `INSERT INTO sandbox_verdicts` in memory leaves rules `[]` → **floor goes red** | verified |

**Planted on disk, both directions caught.** Two real violations were appended to
`sandbox/personas.py` (`INSERT INTO post_scores`, `INSERT INTO sandbox_verdicts`)
and the scans run:

```
FAILED test_nothing_in_the_sandbox_package_touches_the_four_governed_tables
  sandbox/personas.py: [rule W] line 128: insert into post_scores (publication_id) values (%s)
FAILED test_only_the_sandbox_chokepoint_writes_the_verdict_table
  sandbox/personas.py: [rule W] line 133: insert into sandbox_verdicts (content_variant_id) values (%s)
```

Both reverted (`git checkout -- sandbox/personas.py`) before the commit.

## The ordering, proven twice

REQ-033/criterion 3 is an ordering claim, and it is asserted two ways because each
is blind where the other sees:

1. **Functionally, from inside the run.** `test_the_verdict_exists_before_the_variant_could_be_selected`
   runs the real `generate_variant` (FakePort, real compositing, real C2PA) and,
   from within the persona call, reads the variant's own row back: `asset_path` is
   still NULL and `is_selected` still false at judgment time.
2. **Structurally, by position.** `test_the_sandbox_call_sits_between_the_gates_and_the_selectable_write`
   parses `generate_variant` and compares line numbers, asserting **exactly one**
   of each node first so the comparison cannot run over empty lists.

`test_the_sandbox_verdict_does_not_gate_selection` pins D-61 on the expression
itself: `selected` is one assignment, a call to `all_passed`, with the single
argument `verdicts`. `GATE_ORDER` is still the five REQ-018 names.

## Deviations

**`[DEVIATION]` `tests/conftest.py` edited — not in the plan's `files_modified`.**
`sandbox_verdicts` had to join `B5_TABLES`, or
`test_permission_discipline.py::test_the_truncate_list_covers_every_table_in_the_schema`
goes red on the new table. Rejected alternative: leave it out and let a later plan
add it — that is the exact "add it to the list afterwards is a promise kept by
memory" failure `conftest.py`'s own comments record, and leftover verdict rows are
worse here than most: they are predictions keyed to variant ids that restart on
truncation, so residue reads as data.

**`[DEVIATION]` The pipeline's persona panel defaults to EMPTY and the call is not
wrapped in `try`.** Two coupled choices the plan did not specify.
*Empty default:* every existing pipeline test passes a QA stub that raises on an
unexpected schema, so routing the shared `classifier` into `run_sandbox` would have
turned five test modules red; a real default panel with no stub would have made a
live SDK call in the suite. A separate `sandbox_classifier` seam plus an empty
default panel keeps the call unconditional and structural while D-62's real panel
remains 08-03's deliverable. An absent verdict is visibly absent; a manufactured
one would not be.
*No `try`:* a swallowed failure produces zero verdicts, which is indistinguishable
from an empty panel, and criterion 3's entire value is a calibration record that
accumulates. Rejected alternative: catch and continue — that is the "silently
returns fine" failure `qa_gates._default_classifier` argues against, and it is the
shape of control this project has repeatedly found passing while examining
nothing. The cost is real and is written at the call site: a sandbox model failure
aborts the variant. A resilience policy, if wanted, is an explicit decision for
08-05, not one this line makes by accident.

**`[DEVIATION]` `requirements.mark-complete` was run and then REVERTED.** The
state step ticked REQ-018 and REQ-033 as complete in `REQUIREMENTS.md`.
`git checkout -- .planning/REQUIREMENTS.md` undid both. Neither is complete:
REQ-018 is the five-gate set this plan deliberately did not touch, and REQ-033's
verification contract spans the whole phase — 08-03, 08-04 and 08-05 all extend
it. Ticking either here would be the partial-laundered-into-a-fact move CLAUDE.md
names as this project's most likely death, arriving through a bookkeeping tool
rather than through code. `ROADMAP.md`'s plan row (`08-01` → `[x]`, 2/5 executed)
was kept: that one is true.

**`[DEVIATION]` `sandbox/gates.py` uses `SANDBOX_AGENT_ROLE = "art_director"`**
(08-RESEARCH assumption A2, confirmed against `agents/roster.AGENT_ROLES` by a
test). `AgentRole` gains no eighth value in this phase.

## Deferred / not mine

- **`tests/test_scorecard_writer.py::test_only_one_production_module_writes_the_guarded_tables`
  is RED, and it predates this plan.** Offenders are three `conn.execute(_SPEND_SQL, ...)`
  sites in `ops/reporting.py` (lines 173/202/251) in a module whose SQL mentions
  `post_scores` — Rule D, fail-closed by design. Landed with 07-06 (`f6506c8`);
  `ops/` is unmodified at HEAD. Already logged independently by 08-02 as
  **WINDOWS #51**, so no duplicate entry was filed. Out of this plan's scope
  (`ops/` is in no 08-01 file list) and NOT fixed here.
- **Per-persona cost is `[ASSUMED]`.** `SANDBOX_LLM_COST_USD = "0.0020"` is
  extrapolated from `qa_gates.py`'s measured Haiku figures. No persona call has
  ever been made in this codebase. D-62 is explicit: measure it on the first real
  run and replace the constant; do not carry the estimate forward as measured.
- **Predictive validity is UNKNOWN** and nothing here claims otherwise.

## Environment note (worth carrying forward)

Wave 1's two plans ran in the **same worktree on the same branch**: 08-02's
commits (`f63a4a5`, `94a35b1`) interleave with this plan's in one history, and
`git status` intermittently showed the other agent's in-flight files. No conflict
occurred — the two file sets are disjoint — and every commit here was staged by
explicit path, never `git add -A`. But the isolation the wave design assumes was
not present, and a plan pair with overlapping files would have collided silently.

## Known Stubs

- `generate_variant`'s sandbox panel defaults to `()` — the real 15–20 persona
  panel is Plan 08-03's deliverable. Documented above and at the call site;
  intentional and scoped, not an oversight.
- `sandbox/personas.fixture_persona()` is one hand-written persona from no data.
  Plan 08-03 replaces it with aggregate-derived construction. No claim about any
  audience may be read off a run that used it.

Neither stub prevents this plan's goal (a proven end-to-end path plus containment)
from being achieved.

## Verification

| Command | Collected | Result |
|---|---|---|
| `pytest -q tests/test_sandbox_pipeline.py` | 16 | **16 passed** |
| `pytest -q tests/test_sandbox_writer.py` | 47 | **47 passed** |
| `pytest -q tests/test_sandbox_pipeline.py tests/test_sandbox_writer.py test_permission_discipline.py::test_the_production_package_list_covers_every_package_on_disk` | 64 | **64 passed** |
| `pytest -q tests/test_pipeline_caption_seam.py tests/test_generation_tracer.py tests/test_pipeline_video_lane.py tests/test_generation_cost_ledger.py tests/test_generation_stage.py` | 83 | **83 passed** (nothing broken by the wiring) |
| `pytest -q tests/test_playbook_writer.py::test_the_pending_migrations_apply_cleanly_in_one_run_from_011` | 1 | **1 passed** — migration 018 applies cleanly to a scratch schema in one `apply_pending` run |
| `pytest -q tests/test_permission_discipline.py tests/test_scorecard_writer.py tests/test_playbook_writer.py` | 186 | 185 passed, **1 pre-existing failure** (WINDOWS #51, `ops/reporting.py`) |

No new third-party dependency: `sandbox/` imports only `dataclasses`, `json`,
`pathlib`, `decimal`, `typing`, `pydantic`, and this repo's own modules.

Every filtered command was collected first; counts above are the observed
collection counts, not estimates. Migration 018 was applied only to the TEST
database and a scratch schema — never production. No live scrape, no publish, no
service change, no autonomy-level change.

## Self-Check: PASSED

All six created files present on disk; all three commits (`4c87ad8`, `7ebfb4c`,
`3a16000`) present in `git log`.
