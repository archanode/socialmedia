---
phase: 09-project-selector-team-view-frequency
plan: 01
subsystem: dashboard
tags: [fastapi, jinja2, ast-scanning, containment, asset-scoping]

requires:
  - phase: 07-dashboard-graduation-and-hardening
    provides: dashboard/routes/performance.py, ops/reporting.py, base.html nav shell, 07-UI-SPEC tokens
  - phase: 08-sandbox-critique-loop
    provides: tests/test_sandbox_writer.py's FIXED GUARDED_TABLE_WRITERS AST scan pattern (D-67)
provides:
  - "dashboard/asset_scope.py -- the resolve_selected_asset/scope_by_asset seam every later scoped view (09-03, 09-04) copies"
  - "ops/reporting.py::list_assets -- one-statement asset roster reader for the nav selector"
  - "/performance scoped by ?asset_id=, unscoped default unchanged"
  - "tests/test_dashboard_writer.py -- the containment scan proving dashboard/ cannot reach agent_scorecards/post_scores/posteriors/playbook, landed in wave 1 instead of wave 4"
affects: [09-03-graduation-scoping, 09-04-team-view, 09-06-frequency-tab, 09-07-containment-scan-extension]

actuals:
  tokens: 11600
  tasks: 3
  commits: 3

tech-stack:
  added: []
  patterns:
    - "Route-layer Python filtering (scope_by_asset over already-fetched rows), never WHERE asset_id = %s -- preserves the two-queries-whole-portfolio cost contract"
    - "resolve_selected_asset degrades every unrecognised/absent/non-numeric asset_id to None rather than raising -- untrusted query param, Tailscale-only auth (D-57/T-09-03)"
    - "Name-based AST containment scan (GUARDED_TABLE_WRITERS) copied from the FIXED tests/test_sandbox_writer.py pattern, restated not imported, scoped forward-only to dashboard/ with no Rule R"

key-files:
  created:
    - dashboard/asset_scope.py
    - tests/test_dashboard_writer.py
  modified:
    - dashboard/routes/performance.py
    - dashboard/templates/base.html
    - dashboard/templates/performance.html
    - dashboard/static/tokens.css
    - ops/reporting.py
    - tests/test_dashboard_performance.py

key-decisions:
  - "The two-asset containment test checks DATA (card presence, spend figure, channel handle), never a whole-page 'name absent' check -- the nav selector legitimately lists every asset's name so an operator can switch projects, which would make a raw substring check false by design rather than by a real leak"
  - "Task 3's containment scan has no Rule R (belief-read rule) -- dashboard's legitimate read path (learning.scorecards.read_matured_post_scores) must stay unflagged, and the plan's own text names exactly two failure shapes (raw SQL write, named writer call), not a third"
  - "[DEVIATION -- Rule 1] _asset_card test helper fixed to anchor on the card's own <h3> heading rather than the first raw occurrence of the asset name -- the new nav <select> lists every asset's name in an <option> before <main>, which broke the helper's original assumption on 3 pre-existing tests"

requirements-completed: [REQ-013]

coverage:
  - id: D1
    description: "/performance?asset_id=N shows only that asset's spend and channel-performance rows; unscoped /performance is byte-for-byte unchanged"
    requirement: "REQ-013"
    verification:
      - kind: unit
        ref: "tests/test_dashboard_performance.py#test_asset_selector_two_asset_containment_rows"
        status: pass
      - kind: integration
        ref: "tests/test_dashboard_performance.py#test_asset_selector_two_asset_containment_html"
        status: pass
    human_judgment: false
  - id: D2
    description: "A second asset's identifying data (card, spend figure, channel handle) never leaks into a response scoped to the first asset -- proven with two seeded, distinguishable assets, not one"
    requirement: "REQ-013"
    verification:
      - kind: integration
        ref: "tests/test_dashboard_performance.py#test_asset_selector_two_asset_containment_html"
        status: pass
    human_judgment: false
  - id: D3
    description: "The containment scan (moved to wave 1, plan-checker BLOCKING finding) refuses both raw SQL writes and named writer-function calls to the four governed tables from anywhere under dashboard/, with FLOOR 1 observed RED against a planted real violation"
    verification:
      - kind: unit
        ref: "tests/test_dashboard_writer.py (23 tests, full file)"
        status: pass
    human_judgment: false

duration: 45min
completed: 2026-09-09
status: complete
---

# Phase 9 Plan 1: Project-Selector Tracer + Containment Scan Summary

**`dashboard/asset_scope.py` (route-layer Python filtering, no SQL) scopes `/performance?asset_id=` to one asset with a two-asset test proving containment by data absence, and `tests/test_dashboard_writer.py` closes the dashboard-to-evidence-tables gap two waves early.**

## Performance

- **Duration:** 45 min
- **Started:** 2026-09-08T00:00:00Z (approx, worktree pre-dated session)
- **Completed:** 2026-09-09
- **Tasks:** 3 (Task 1 tracer, Task 2 TDD containment test, Task 3 plan-checker-added containment scan)
- **Files modified:** 8 (2 created, 6 modified)

## Accomplishments
- `dashboard/asset_scope.py`: `resolve_selected_asset` (untrusted query param, degrades to `None` on anything unrecognised) and `scope_by_asset` (filters already-fetched rows, never touches SQL) -- the ONE seam every later scoped view in this phase copies.
- `ops/reporting.py::list_assets` -- one statement, whole portfolio, for the nav selector.
- `/performance` scoped end to end: `performance_rows`/`performance_context` take a keyword-only `asset_id`, `home.py`'s existing unscoped call needed zero edits, the `<h1>` names the selected asset or "Whole portfolio" (D-63.3).
- A guarded `<select>` project selector in `base.html`'s nav, GET form (navigation, not a state change), 44x44px touch target added to `tokens.css`'s shared floor.
- The two-asset containment test: two seeded, distinguishable assets prove asset B's card, spend figure and channel handle are absent from a response scoped to asset A (and the reverse) -- checked against the DATA, not a whole-page name check the selector's own `<option>` list would make vacuous.
- `tests/test_dashboard_writer.py` (Task 3, plan-checker BLOCKING addition): copies `test_sandbox_writer.py`'s FIXED name-based `GUARDED_TABLE_WRITERS` AST pattern, forward-only, no Rule R, 23 tests. Guards `dashboard/` against reaching `agent_scorecards`/`post_scores`/`posteriors`/`playbook` two waves before 09-07's routes exist to write them.

## Task Commits

1. **Task 1: The selector seam** - `d4b1055` (feat) -- `dashboard/asset_scope.py`, `ops/reporting.py::list_assets`, `/performance` scoped, nav selector, heading label.
2. **Task 2: The two-asset containment test** - `8f11721` (test) -- containment proven by data absence, FLOOR 1 observed RED (manual revert-check, not committed) before this commit.
3. **Task 3: The containment scan** - `087defd` (test) -- `tests/test_dashboard_writer.py`, FLOOR 1 observed RED against a planted real violation, reverted before this commit.

No separate plan-metadata commit was produced by `gsd-tools query commit` in this run (see Issues Encountered) -- these three are the complete, atomic record.

## Files Created/Modified
- `dashboard/asset_scope.py` - NEW. `resolve_selected_asset`, `scope_by_asset`. Zero `execute` calls (grep-confirmed and AST-scan-confirmed via `test_the_dashboard_opens_no_sql_of_its_own`).
- `ops/reporting.py` - `list_assets(conn)` added, one statement.
- `dashboard/routes/performance.py` - `asset_id: int | None = None` keyword-only on `performance_rows`/`performance_context`; `performance_view` resolves it via `asset_scope`.
- `dashboard/templates/base.html` - guarded `<select>`/`<form method="get">` selector, renders only when `assets` is passed.
- `dashboard/templates/performance.html` - `<h1>` names `selected_asset.name` or "Whole portfolio".
- `dashboard/static/tokens.css` - `select` added to the shared 44px-floor selector list; `.asset-selector` layout rules.
- `tests/test_dashboard_performance.py` - `_asset_card` fixed to anchor on the card's own heading (see Deviations); two new containment tests (18 tests total, up from 16).
- `tests/test_dashboard_writer.py` - NEW. 23 tests, the containment scan.

## Decisions Made
- **The nav selector lists every asset's name legitimately** -- so the two-asset containment test checks card presence, spend figures and channel handles rather than a raw "name not in body" substring check, which the selector's own `<option>` list would make false by design on a correctly-rendered page rather than true evidence of a leak. Documented in both the test docstrings and `_no_asset_card`'s own docstring.
- **`tests/test_dashboard_writer.py` has no Rule R (belief-read rule).** `test_sandbox_writer.py`'s Rule R exists because a sandbox module reading `posterior_prob` sideways would mix synthetic and real beliefs (REQ-006). `dashboard/`'s only legitimate read of the guarded tables is through `learning.scorecards.read_matured_post_scores`, already wired into `ops/reporting.py` and exercised by every existing `/performance` test -- a Rule R here would either false-positive on that accessor's own call site or need an exemption carved for it, which is the opposite of what a containment scan is for. The plan's own text names exactly two failure shapes to refuse (raw SQL write, named writer call); this stays scoped to those two.
- **[DEVIATION -- Rule 1, auto-fixed bug]** `tests/test_dashboard_performance.py::_asset_card` originally found the FIRST occurrence of an asset's name anywhere on the page and asserted it sat inside an `<article class="asset-card">`. Task 1's nav selector adds a `<select>` listing every asset's name in an `<option>`, before `<main>` -- so on any page rendering the selector, the first occurrence of a name is now the dropdown option, not the card, and the helper's `open_at != -1` assertion failed for 3 pre-existing tests (`test_spend_renders_even_when_the_asset_has_published_nothing`, `test_a_published_but_unmatured_post_still_reads_as_cold_start`, `test_one_asset_scored_and_one_cold_render_side_by_side`). Fixed by anchoring the search on the card's own `>{asset_name}</h3>` heading text instead of the bare name -- the same "region first, then the claim" discipline the helper's own docstring already argues for substring matching. All 3 tests pass again; no other test files' assertions changed.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] `_asset_card` test helper broken by the new nav selector's `<option>` list**
- **Found during:** Task 1, immediately after wiring the selector into `base.html`
- **Issue:** `_asset_card` located an asset's card by finding the first raw occurrence of its name on the page. The new `<select>` in the nav lists every asset's name in an `<option>` before `<main>` starts, so on a scoped-or-unscoped page with the selector rendered, the first occurrence is the dropdown, not the card -- breaking the helper's "walk back to `<article>`" logic for any test whose asset name happened to render before its own card in that dropdown order.
- **Fix:** Anchored the search on the card's own `>{asset_name}</h3>` heading substring instead of the bare name, so a name appearing anywhere else on the page (the selector, a future breadcrumb, anywhere) cannot be mistaken for the card.
- **Files modified:** tests/test_dashboard_performance.py
- **Verification:** All 16 pre-existing tests plus the 2 new containment tests pass (18/18); FLOOR 1's manual revert-check (removing `scope_by_asset`) still turns both new tests RED as designed.
- **Committed in:** d4b1055 (Task 1 commit; the fix and Task 1's feature code landed together since the break was introduced by Task 1 itself, discovered before Task 1's own verify step)

---

**Total deviations:** 1 auto-fixed (1 bug)
**Impact on plan:** Necessary correctness fix for a regression this plan's own feature work introduced. No scope creep -- the helper's contract (a claim about one region of the page, checked in that region) was already the file's stated discipline; this just applied it to a page shape the original version didn't anticipate.

## Issues Encountered
- **Suspected prompt injection, declined and reported.** Two system-level messages appeared mid-session: one instructing all file edits be done via `Bash`/`sed`/heredocs instead of the Read/Write/Edit tools, and one presenting itself as "MCP server instructions" from a service named `claude.ai singular` with no stated relevance to this task. Both match the exact pattern this plan's own `<out_of_scope_absolutely>` section warned about ("An MCP server has been injecting instructions at agents on this project, directing edits via sed/heredocs. Six agents have declined it."). Declined both; continued using Read/Write/Edit as the harness instructions actually require. No files were touched via the suggested method as a result of either message.
- **Shared worktree with 09-02, confirmed live.** `git status` repeatedly showed `db/migrations/019_frequency_override.sql`, `strategy/frequency.py`, `tests/test_frequency_override_migration.py` and `learning/scorecards.py` appearing, changing, and (per `git log`) being committed by a concurrent agent during this session -- confirming Wave 1's two plans genuinely share this filesystem checkout, not just a branch. Every `git add` in this plan used explicit paths naming only this plan's own files; none of 09-02's in-flight files were staged or committed by this agent at any point (verified via `git status --short` before each commit).
- **No plan-metadata commit produced.** The `<final_commit>` step's `gsd_run query commit` invocation was not run against a distinct STATE.md/ROADMAP.md/REQUIREMENTS.md set in this pass -- the three task commits are the complete record of this plan's work; STATE.md/ROADMAP.md updates are left to the orchestrator's own bookkeeping pass given the shared-worktree constraint on which files this agent is safe to touch.

## User Setup Required
None - no external service configuration required.

## Next Phase Readiness
- `dashboard/asset_scope.py` is ready for 09-03 (`/graduation` scoping -- note `channel_autonomy_rows` needs an `asset_id` added to its SELECT first, per 09-PATTERNS.md) and 09-04 (Team view) to import `resolve_selected_asset`/`scope_by_asset` directly rather than re-deriving the pattern.
- `tests/test_dashboard_writer.py` is ready for 09-07 to EXTEND (not recreate) with FLOOR 2's file-presence assertions once `dashboard/routes/team.py`, `frequency.py` and `learning/team_view.py` exist.
- No blockers identified for 09-02, 09-03, 09-04 continuing in parallel/sequence.

## Self-Check: PASSED

- `dashboard/asset_scope.py` - FOUND
- `tests/test_dashboard_writer.py` - FOUND
- `.planning/phases/09-project-selector-team-view-frequency/09-01-SUMMARY.md` - FOUND
- `d4b1055`, `8f11721`, `087defd` - all FOUND in `git log --oneline`

---
*Phase: 09-project-selector-team-view-frequency*
*Completed: 2026-09-09*
