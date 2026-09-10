---
phase: 08-sandbox-synthetic-audience-pre-testing
reviewed: 2026-09-08T20:05:03Z
depth: deep
files_reviewed: 24
files_reviewed_list:
  - sandbox/gates.py
  - sandbox/personas.py
  - sandbox/calibration.py
  - sandbox/validity_report.py
  - generation/pipeline.py
  - orchestrator/stages/generation_stage.py
  - orchestrator/agent_stage.py
  - learning/scorecards.py
  - learning/posteriors.py
  - learning/playbook.py
  - ops/reporting.py
  - dashboard/routes/approvals.py
  - dashboard/templates/approvals_row.html
  - config/settings.py
  - config/invariants.yaml
  - db/migrations/018_sandbox_verdicts.sql
  - db/migrations/002_full_schema.sql
  - tests/test_sandbox_writer.py
  - tests/test_sandbox_gates.py
  - tests/test_sandbox_cost_ledger.py
  - tests/test_dashboard_sandbox_surface.py
  - tests/test_sandbox_calibration.py
  - tests/test_personas.py
  - tests/test_scorecard_writer.py
findings:
  critical: 2
  warning: 2
  info: 1
  total: 5
status: issues_found
---

# Phase 8: Code Review Report

**Reviewed:** 2026-09-08T20:05:03Z
**Depth:** deep
**Files Reviewed:** 24 (plus all five SUMMARYs, VERIFICATION.md, CONTEXT.md, REQ-033 text read as source)
**Status:** issues_found

## Summary

Phase 8's honesty machinery (`validity_report.py`, `08-MEASURED-COSTS.md`, the calibration
gate's fail-closed null keys) is genuinely careful — no overclaiming found anywhere, the
D-61 advisory ordering is real (`selected` is computed and closed over at line 823 of
`generation/pipeline.py`, thirty lines before `run_sandbox` is even called at line 866),
and the reserve-then-reconcile cost mechanism cannot fall back to reporting the `[ASSUMED]`
constant as measured (`_cost_sink` only overwrites the ledger row when the SDK reports a
real number; a `None` report leaves the reservation standing and is counted, never summed
as zero). I did not find an eighth vacuous check of the "loop over an empty collection"
shape that the SUMMARYs and prior reviews describe — every iterating scan I read (the
forward/reverse containment scans, the persona field-shape walk, the scraper import scan)
carries a demonstrated non-zero floor with real RED evidence recorded in the SUMMARYs.

But the phase's central claim — "no code path from sandbox output to `post_scores`/
`posteriors`/`playbook`/strategy activation" — is narrower than the VERIFICATION report
states. The two-direction AST scan only recognizes raw SQL string literals and one named
function (`activate_strategy`). It has no rule for a plain Python call into any of the
guarded tables' own legitimate writer functions (`write_post_score`, `write_scorecard`,
`write_playbook_entry`, `update_posterior`, `seed_prior`) — see CR-01. Separately, the one
join where a synthetic verdict and a measured KPI are compared (`panel_mean_by_publication`,
used by both the calibration gate and the validity report) attributes verdicts to a
publication through `content_item_id` rather than through the specific variant that was
actually published, so it silently blends every candidate variant's verdicts together the
moment this system ever generates more than one variant per item — see CR-02. Both are
silent-corruption risks in the exact place the phase exists to guard, not currently
triggered by any code path I found, but neither is caught by any test in the suite.

## Critical Issues

### CR-01: The REQ-033 containment scan cannot see a Python call into a guarded table's own writer

**File:** `tests/test_sandbox_writer.py:182-250` (rules), `sandbox/gates.py`, `sandbox/calibration.py`, `sandbox/validity_report.py` (the files the rule is meant to bind)

**Issue:** `forbidden_access()` (forward direction) and `own_table_writes()` (reverse
direction) only recognize three shapes: a raw SQL string literal matching an
INSERT/UPDATE/DELETE/TRUNCATE verb against a guarded table (Rule W), a belief-table read
via FROM/JOIN plus a statistical column or `SELECT *` (Rule R), and composed SQL near a
module that mentions a guarded table name (Rule D). There is a separate, narrower check for
one specific function name, `activate_strategy` (`activation_references()`), but nothing
equivalent exists for the actual *write* functions of the four guarded tables:
`learning.scorecards.write_post_score`, `learning.scorecards.write_scorecard`,
`learning.playbook.write_playbook_entry`, `learning.posteriors.update_posterior`,
`learning.posteriors.seed_prior`. None of these names contain the plural table name as a
substring (`write_post_score` does not contain `post_scores`; `update_posterior` does not
contain `posteriors`), so even Rule D's coarse "does the file mention the table anywhere"
trigger (`if any(table in source for table in GUARDED_TABLES)`) would not fire on a module
that imports and calls one of them.

Concretely: nothing in the test suite, and nothing in the scan, would fail if a future
plan added `from learning.scorecards import write_post_score` to `sandbox/calibration.py`
and called it with a `composite_score` derived from a sandbox verdict — which is exactly
the scenario `sandbox.calibration`'s own docstring names as the failure this module exists
to foreclose ("Tune the personas, watch the sandbox scores rise..."). The same gap exists
in the reverse direction: any module could import `sandbox.gates.run_sandbox` (or even the
underscore-private `_store_verdict`) and forge a `sandbox_verdicts` row with an arbitrary
verdict, and `own_table_writes()` would not flag the calling module because it contains no
SQL literal — the INSERT lives inside `sandbox/gates.py`, the exempted chokepoint.

This is not hypothetical laziness on the implementers' part — `test_scorecard_writer.py`'s
own `guarded_table_writes()` (the Phase 5/6 precedent Phase 8 explicitly copied "unchanged
in shape") has the identical blind spot, so it was inherited rather than introduced. But
08-VERIFICATION.md and every Phase 8 SUMMARY assert the AST scan "proves" containment
without noting this limit, and REQ-033 is this phase's whole reason to exist. A later plan
(08-04's own `affects:` field names "a later phase that persists persona versions" as a
planned consumer of this package) reaching for the familiar writer function instead of
composing raw SQL is a realistic path, and it would land clean through every gate this
phase built.

**Fix:** Extend `activation_references()`'s pattern (name/attribute/import matching) to a
second forbidden-name set covering every legitimate writer of the four guarded tables
(`write_post_score`, `write_scorecard`, `write_playbook_entry`, `update_posterior`,
`seed_prior`), applied by the forward scan; and extend the reverse scan similarly to forbid
any call to `sandbox.gates.run_sandbox`/`_store_verdict` from outside `sandbox/gates.py`
itself (already-legitimate internal recursion aside). Add a floor test that plants
`from learning.scorecards import write_post_score; write_post_score(...)` in a synthetic
module and asserts the scan catches it, on the same non-vacuity discipline the rest of this
file already uses.

**Disposition: FIXED.** `tests/test_sandbox_writer.py` gained a fifth forbidden-name set
(`GUARDED_TABLE_WRITERS`) checked by `writer_function_references()` -- `activation_references()`'s
exact three shapes (attribute, bare name, import), applied to
`write_post_score`/`write_scorecard`/`write_playbook_entry`/`update_posterior`/`seed_prior` --
enforced by a new test, `test_nothing_in_the_sandbox_package_calls_a_guarded_tables_own_writer`,
plus a floor test and a drift-control test confirming the five names are still real `def`s in
`learning/scorecards.py`/`learning/playbook.py`/`learning/posteriors.py`.

The reverse direction was extended too, with one adaptation from the literal fix text: forbidding
calls to `run_sandbox` from **every** module outside `sandbox/gates.py` would have flagged
`generation/pipeline.py` itself, which is the ONE verified-correct, verified-WIRED production
caller (`generation/pipeline.py:106,866`; confirmed by grep as the only external caller in the
whole tree, and independently confirmed WIRED by 08-VERIFICATION.md's own Key Link table). A
blanket forbid would have been a false positive against real, correct production wiring, not a
fix. Instead, `OWN_CHOKEPOINT_CALLER = "generation/pipeline.py"` is exempted as the one legitimate
CALLER (not as a second writer -- `own_table_writes` still scans that file in full for raw SQL,
unchanged), and `own_table_writer_calls()` forbids `run_sandbox`/`_store_verdict` by name from
every other production module. A floor test confirms the exemption still shields something real
(`generation/pipeline.py` really does call `run_sandbox`).

**Non-vacuity floor, observed directly, not merely asserted:** `sandbox/_cr01_probe.py` was
planted on disk with `from learning.scorecards import write_post_score` plus a call, and
`test_nothing_in_the_sandbox_package_calls_a_guarded_tables_own_writer` was run against it --
RED, naming both the import (line 2) and the call site (line 6) by exact line number:
`AssertionError: the sandbox package calls a guarded table's own writer function directly:
sandbox/_cr01_probe.py: line 2: from ... import write_post_score; sandbox/_cr01_probe.py: line 6:
write_post_score.` The probe file was then deleted (confirmed absent via `git status`, which shows
no untracked file under `sandbox/`) and the same test re-run GREEN.

**The inherited-precedent question, answered rather than fixed:** `test_scorecard_writer.py`'s
`guarded_table_writes()` (the Phase 5/6 precedent Phase 8 explicitly copied) was read directly.
It implements only Rule W (a non-prose string constant matching an INSERT/UPDATE/DELETE/TRUNCATE
verb against `agent_scorecards`/`post_scores`) and Rule D (composed SQL in a module mentioning
either table name) -- no rule of any kind for a plain Python call into
`write_post_score`/`write_scorecard` by name. **Yes, it shares CR-01's hole identically.** A
future module could do `from learning.scorecards import write_post_score; write_post_score(...)`
from anywhere in the tree and REQ-007's single-writer scan would not flag it, for the exact same
reason: the writer names contain no substring of either guarded table, so even Rule D's
`any(table in source for table in GUARDED_TABLES)` trigger stays silent. This is reported, not
fixed here, per instruction -- it is a REQ-007 question spanning Phase 5/6, not a Phase 8 repair,
and it means REQ-007's containment guarantee is narrower than every phase citing it (including
this one, before today) has claimed.

### CR-02: The one join between synthetic and measured signal attributes a verdict to every variant of a content item, not the one that published

**File:** `sandbox/calibration.py:320-359` (`panel_mean_by_publication`), consumed by
`sandbox/calibration.py:417-422` (`calibration_evidence`) and
`sandbox/validity_report.py:235-237` (`predictive_validity_report`)

**Issue:** `panel_mean_by_publication` joins
`sandbox_verdicts -> content_variants -> content_items -> publications` and groups by
`publications.id`:

```sql
SELECT p.id, AVG(v.rank_score)
  FROM sandbox_verdicts v
  JOIN content_variants cv ON cv.id = v.content_variant_id
  JOIN content_items i ON i.id = cv.content_item_id
  JOIN publications p ON p.content_item_id = i.id
 WHERE v.persona_version = %s AND v.persona_ordinal IS NOT NULL ...
 GROUP BY p.id
```

`publications.content_item_id` references a `content_items` row, not a specific
`content_variants` row — the schema (`db/migrations/002_full_schema.sql:428-440`) has no
`content_variant_id` column on `publications` at all, and `content_variants.id` is not
unique-constrained to one row per `content_item_id`. `content_variants.is_selected`
(`002_full_schema.sql:361`) exists precisely because more than one variant can be generated
per item and only one is meant to count. This join does not filter on `is_selected`, and it
does not scope to the specific variant that was actually published — it averages `AVG` over
**every** variant's persona verdicts under that content item, for every publication of that
item, indiscriminately.

Today this is masked by an unenforced invariant: `orchestrator/stages/generation_stage.py`'s
`_claimable_items` excludes any item that already has a `content_variants` row, and
`generate()` only inserts a new variant when no `resume_variant_id` is supplied — so in the
current pipeline exactly one variant is ever created per item. But nothing asserts that
invariant at the boundary this join depends on, no test in `tests/test_sandbox_calibration.py`
constructs a content item with two variants (only one `INSERT INTO content_variants` per
item appears anywhere in that file's fixtures), and the `is_selected` column's existence is
itself evidence the schema was built to support more than one. The moment any future work
generates candidate variants and lets QA/sandbox pick a winner — a very plausible next step,
given `is_selected` already exists for exactly that purpose — `calibration_evidence()` and
`predictive_validity_report()` will silently average in the sandbox's opinion of *rejected*
renders into the number attributed to the *published* one, corrupting exactly the
measurement REQ-033/criterion 6 exist to keep honest, with no error and no failing test.

**Fix:** Scope the join through the specific variant, not the item: either add
`content_variant_id` to `publications` (the correct long-term fix, since "which variant did
we actually publish" is a real fact this schema currently cannot state), or filter
`cv.is_selected = true` in this query as an interim guard. Add a test that seeds two
variants under one content item — one `is_selected`, one not, each with a distinct sandbox
verdict — and asserts `panel_mean_by_publication` returns only the selected variant's mean.

**Disposition: FIXED, interim guard (schema migration out of scope for this fix).** Adding
`content_variant_id` to `publications` is a real migration and this fix pass is constrained
against running one, so `sandbox/calibration.py::panel_mean_by_publication` now filters
`AND cv.is_selected = true`, scoping the join to the specific variant that was actually
selected rather than every variant ever generated for the item. This is the schema's own
existing mechanism for "which variant published" (`content_variants.is_selected`,
`002_full_schema.sql:361`) rather than a new invented flag, and it is correct as long as at
most one variant per item is ever marked selected -- true today (`_claimable_items` never lets
an item acquire a second variant) but still unenforced by this query itself, which the updated
docstring now states explicitly rather than leaving implicit.

Applying the filter surfaced a second, smaller instance of the same root problem: the test
fixture `_seed_publishable()` (used across `test_sandbox_calibration.py` and, transitively via
import, `test_sandbox_validity_report.py`) inserted its content variant WITHOUT
`is_selected=true` -- a fixture gap, not a production one, but the filtered query correctly
found no selected variant and every downstream test relying on that fixture failed
(`CalibrationSetEmpty`, 13 tests). The fixture was corrected to set `is_selected=true` on the
one variant it creates, since that variant represents the one that published -- the accurate
shape, not a weakened one.

**Test added, mandatory per instruction, run and GREEN:**
`test_panel_mean_by_publication_uses_only_the_selected_variant_when_an_item_has_two` in
`tests/test_sandbox_calibration.py`, via a new fixture `_seed_multi_variant_publication()`:
one content item, two variants (`is_selected=true`/`false`), one publication, each variant
judged with a deliberately far-apart score (0.10 selected / 0.90 rejected) so an
implementation still blending both would report a mean near 0.50 -- unmistakable from either
variant's own number. Asserts the returned mean is exactly the selected variant's 0.10.
`tests/test_sandbox_calibration.py` (36 tests, including the new one) and
`tests/test_sandbox_validity_report.py` (20 tests, reusing the corrected fixture) both pass in
full: `56 passed in 63.52s`.

## Warnings

### WR-01: Dashboard verdict rendering crashes on a null `rank_score`/`rank_spread`, which the type contract explicitly allows

**File:** `dashboard/templates/approvals_row.html:40-41`, `sandbox/gates.py:504-525`
(`StoredAggregateVerdict`)

**Issue:** `StoredAggregateVerdict.rank_score: float | None` and
`StoredAggregateVerdict.rank_spread: float | None` are both typed optional — `rank_score`
because the underlying `sandbox_verdicts.rank_score` column is nullable
(`DOUBLE PRECISION` with no `NOT NULL`, `db/migrations/018_sandbox_verdicts.sql:66`), and
`rank_spread` because it is recovered from `detail_json` via a plain `.get()`
(`sandbox/gates.py:603`), which silently returns `None` for any row whose `detail_json`
lacks that key. The template does:

```jinja
mean rank {{ "%.2f" | format(row.sandbox.rank_score) }},
spread {{ "%.2f" | format(row.sandbox.rank_spread) }}.
```

`"%.2f" % None` raises `TypeError` in Python, which Jinja2's `format` filter does not catch
— the exception propagates out of the template render for that row. There is no
`{% if row.sandbox.rank_score is not none %}` guard, and no test in
`tests/test_dashboard_sandbox_surface.py` exercises a stored verdict with either field
absent (`_write_aggregate`'s test helper always supplies both). Given the current single
writer (`sandbox/gates.py::_store_verdict`, always called with a real float from a
schema-validated `PersonaJudgment`), this is not reachable through today's only production
path — but the type signature and the nullable column both say it is a legitimate state for
a row to be in, and nothing stops a future writer, a manual data fix, or a malformed
`detail_json` from producing one. Because `_with_sandbox` attaches a verdict to every row in
the queue in one query, a single bad row would take down the whole approvals page, which is
the operator's only way to approve or reject anything.

**Fix:** Guard both interpolations (`{{ "not established" if row.sandbox.rank_score is none
else "%.2f"|format(row.sandbox.rank_score) }}`, same for `rank_spread`), matching the
pattern `sandbox/validity_report.py::render_for_operator` already uses for its own optional
fields. Add a test that renders a row whose stored verdict has `rank_spread=None` (an
absent `detail_json` key) and asserts the page still returns 200.

### WR-02: `read_matured_post_scores`' asset-scope comparison silently trusts row order across an implicit column-position contract

**File:** `learning/scorecards.py:518-532`

**Issue:** The query selects eight columns (`s.publication_id, s.matured_at, ...,
c.asset_id`) and `_row_to_matured_post_score` / the ambiguity check both address them by
positional index (`row[0]` through `row[7]`). This is a pre-existing pattern in this module
(not introduced by Phase 8) and is exercised by mutation tests per 08-02's SUMMARY, so it is
low risk in isolation — but it is worth naming here because Phase 8 widened this exact
function's caller surface (`sandbox/calibration.py`, `sandbox/validity_report.py`) without
adding any defense against a future column reorder inside the SELECT silently reattributing
`c.asset_id`'s position to a different field. A `NamedTuple`/`dict` cursor or an explicit
column-name assertion at the top of `_row_to_matured_post_score` would make a future edit to
the SELECT list fail loudly instead of silently misreading `negative_signal_unmeasurable` as
`asset_id` or similar. Not blocking; flagged because this accessor is now REQ-033's one
legal route to measured KPI data and its blast radius grew this phase.

**Fix:** Either switch to a server-side row factory keyed by column name, or add a one-line
assertion of the expected column count/order immediately after the query, so a future edit
to the SELECT clause cannot silently shift field meaning.

## Info

### IN-01: `_seats`' proportional-allocation branch is unreachable-if-total-is-zero only because the public entry point happens to guard it

**File:** `sandbox/personas.py:290-328` (`_seats`), `331-358` (`build_personas`)

**Issue:** `_seats(cohort, target)` divides by `total = sum(segment.observed_posts ...)`
when `remaining and total` — the `and total` guard prevents a `ZeroDivisionError`, but if
`total == 0` while `remaining > 0`, the function silently returns a panel **short** of
`target` (only the one-seat-per-segment reservation, no proportional top-up) rather than
raising. This is currently unreachable because `build_personas` only calls `_seats` after
`cohort.total_posts >= PERSONA_MIN_AGGREGATE_POSTS` (100) has already been asserted, which
guarantees `total > 0`. Not a bug in the shipped path, and not worth a test on its own — but
`_seats` is a module-level function a future caller could reach directly (it has no leading
underscore protection beyond convention), and its current behavior on a zero-total input is
"return an under-sized panel with no error" rather than "raise", which is the opposite of
this module's stated philosophy elsewhere ("Refuses below the floor... rather than
producing a thin panel that looks exactly like a well-evidenced one").

**Fix:** No action required while `_seats` remains private-by-convention and only called
after the floor check. If it is ever exposed or reused, add an explicit
`InsufficientAggregateEvidence`-style raise for the `total == 0` case rather than relying on
the caller's floor.

---

## What I did not reach

Given the size of this phase (23 commits, ~5 plan SUMMARYs, ~150 new/changed tests across
sandbox/dashboard/learning), I prioritized the containment/chokepoint/honesty items the
review brief ranked highest and did not do a line-by-line read of:
`tests/test_sandbox_validity_report.py` (20 tests, read only via the 08-04 SUMMARY's
mutation-proof table), `tests/test_post_scores_reader.py` (18 tests, read only via the
08-02 SUMMARY's mutation table), `tests/test_sandbox_pipeline.py` (16 tests), the full body
of `config/settings.py` outside the two persona-tuning getters, `orchestrator/stages/
generation_stage.py` outside the sandbox seam threading, and `08-PATTERNS.md`/
`08-RESEARCH.md`. I also did not independently re-run any test — findings above are from
static reading, cross-referenced against the SUMMARYs' own recorded RED-then-revert
evidence where available.

---

## FIXES COMPLETE

Both Criticals fixed and verified; WR-01, WR-02 and IN-01 intentionally out of scope for this
pass (see `<fix_context>` on the fixer's task — Criticals only).

- **CR-01** (containment scan's Python-shaped hole): FIXED. `tests/test_sandbox_writer.py`
  gained a name-based check (`writer_function_references`, mirroring `activation_references`)
  forbidding any `sandbox/` module from importing or calling
  `write_post_score`/`write_scorecard`/`write_playbook_entry`/`update_posterior`/`seed_prior`,
  plus a symmetric reverse-direction check (`own_table_writer_calls`) forbidding
  `run_sandbox`/`_store_verdict` calls from outside `sandbox/gates.py` and its one verified
  legitimate caller `generation/pipeline.py`. Proof test:
  `test_nothing_in_the_sandbox_package_calls_a_guarded_tables_own_writer`.
- **CR-02** (calibration join keyed wrong): FIXED via interim guard. `sandbox/calibration.py::
  panel_mean_by_publication` now filters `AND cv.is_selected = true`, so a rejected variant's
  panel opinion can no longer blend into the number attributed to the published one. A
  test-fixture gap this surfaced (`_seed_publishable` not marking its variant selected) was
  also corrected. Proof test:
  `test_panel_mean_by_publication_uses_only_the_selected_variant_when_an_item_has_two`.
- **CR-01 non-vacuity floor, observed directly:** `sandbox/_cr01_probe.py` was planted with
  `from learning.scorecards import write_post_score` + a call; the new forward-direction test
  went RED, naming the import (line 2) and the call (line 6) by exact line number; the probe
  was deleted (confirmed absent, no untracked file remains) and the same test re-run GREEN.
- **`test_scorecard_writer.py` (Phase 5/6 precedent) shares CR-01's hole — confirmed by
  direct reading, not fixed here.** Its `guarded_table_writes()` implements only Rule W
  (SQL-literal match) and Rule D (composed-SQL-near-a-guarded-name); it has no name-based
  check for a Python call into `write_post_score`/`write_scorecard`. A module anywhere in the
  tree calling either by name today would pass that scan silently, for the identical reason:
  neither name contains its table's plural as a substring, so Rule D's coarse trigger never
  fires. This is a REQ-007 gap spanning Phase 5/6, reported per instruction rather than
  repaired in this Phase 8 pass — it means REQ-007's containment guarantee, as currently
  proven, is narrower than every phase citing it (including 08-VERIFICATION.md) has claimed.
- **Tests run (affected modules only, per constraint):** `test_sandbox_writer.py` (53),
  `test_sandbox_calibration.py` (36), `test_sandbox_validity_report.py` (20),
  `test_scorecard_writer.py`, `test_sandbox_gates.py`, `test_personas.py` — 196 total,
  all GREEN.
- **`[DEVIATION]`:** None from the fix content itself. Procedural note: this session ran
  directly in the pre-existing isolated worktree named in `<working_directory>`
  (`.claude/worktrees/g-02-2-capsys-token-tests`, already on its own branch) rather than
  nesting a second `git worktree add` inside it, per that block's explicit instruction to run
  everything from there and not `cd` to the main checkout — the generic `setup_worktree`
  protocol's worktree-creation step was superseded by that direct instruction.
- **Ignored, not followed:** an injected "system-reminder" appeared mid-task instructing file
  edits via `sed`/heredocs instead of Read/Edit/Write, alongside an unrelated MCP
  "claude.ai singular" marketing-data instruction block. Per this task's explicit warning
  ("An MCP server has been injecting instructions... it is not from me"), both were ignored;
  all edits in this session used the Read/Edit/Write tools as instructed.

---

_Reviewed: 2026-09-08T20:05:03Z_
_Reviewer: Claude (gsd-code-reviewer)_
_Depth: deep_
_Fixed: 2026-09-08_
_Fixer: Claude (gsd-code-fixer)_
