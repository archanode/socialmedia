---
phase: 09-project-selector-team-view-frequency
plan: 04
subsystem: dashboard
tags: [fastapi, jinja2, read-only, ast-scan, roster, critique, pytest]

requires:
  - "09-01: dashboard.asset_scope.resolve_selected_asset (the project-selector seam)"
provides:
  - "learning.team_view.read_team -- typed, asset-scoped reader returning all seven roles in roster order, cold start included"
  - "TeamMemberSummary.critique_status -- a four-value closed vocabulary that makes F-1's asymmetry sayable"
  - "GET /team -- the read-only Team page, registered and in the shared nav"
  - "An AST decorator scan proving the route module declares nothing state-changing"
affects: [09-06, 09-07]

actuals:
  tokens: unknown
  tasks: 3
  commits: 5

tech-stack:
  added: []
  patterns:
    - "Reader beside learning/scorecards.py; dashboard/routes/team.py calls it and opens no SQL of its own (dashboard/routes/health.py's pattern)"
    - "A closed-vocabulary status field carrying the DIFFERENCE between two kinds of nothing, rather than a template inferring one from the other's empty shape"
    - "Structural claims about a module read off its SYNTAX TREE, not its text -- a grep over source cannot tell a decorator from a sentence about a decorator"

key-files:
  created:
    - learning/team_view.py
    - dashboard/routes/team.py
    - dashboard/templates/team.html
    - dashboard/templates/team_section.html
    - tests/test_dashboard_team.py
  modified:
    - dashboard/app.py
    - dashboard/templates/base.html
    - dashboard/static/tokens.css

key-decisions:
  - "D-63.1 held structurally: no POST/PUT/PATCH/DELETE and no require_csrf import in dashboard/routes/team.py, and the absence of the CSRF dependency is itself part of the evidence"
  - "A FOURTH critique_status value (awaiting_critique) beyond the plan's three examples: 'a strategy exists but nothing has reviewed it' and 'nothing has ever been authored' are different facts an operator acts on differently, and collapsing them recreates the empty-state conflation F-1 exists to prevent"
  - "Growth's unassessable_reason is copied from learning.agent_kpis.UNASSESSABLE_ROLES unconditionally, never read from the database -- no database state could ever populate it, because the reason is a fact about the write path (REQ-007's SelfAssessmentRefused), not about a row"

patterns-established:
  - "Structural containment claims about a module are made against ast.parse, with a non-vacuity floor asserting the walker can see the module's decorators at all"

requirements-completed: [REQ-007, REQ-013]

coverage:
  - id: D1
    description: "read_team returns exactly seven TeamMemberSummary entries in roster order on a cold-start database -- a role with zero strategies/tactics rows still gets an entry"
    requirement: "REQ-007"
    verification:
      - kind: unit
        ref: "tests/test_dashboard_team.py::test_reader_cold_start_returns_all_seven_roles_in_roster_order"
        status: pass
      - kind: unit
        ref: "tests/test_dashboard_team.py::test_route_cold_start_renders_all_seven_roles_with_explicit_copy"
        status: pass
    human_judgment: false
  - id: D2
    description: "Growth's own unassessable status is displayed on Growth's row and never reads as an error -- an oversight mechanism that cannot assess itself is a fact the operator sees"
    requirement: "REQ-007"
    verification:
      - kind: unit
        ref: "tests/test_dashboard_team.py::test_reader_growths_unassessable_reason_is_always_populated"
        status: pass
      - kind: unit
        ref: "tests/test_dashboard_team.py::test_route_growths_reason_never_reads_as_an_error"
        status: pass
    human_judgment: false
  - id: D3
    description: "F-1's asymmetry is stated, not rendered as a silently empty panel: the five critic-only roles carry not_critiqued_by_design even when they have decisions of their own"
    requirement: "REQ-007"
    verification:
      - kind: unit
        ref: "tests/test_dashboard_team.py::test_reader_five_critic_roles_carry_not_critiqued_by_design_even_with_decisions"
        status: pass
      - kind: unit
        ref: "tests/test_dashboard_team.py::test_reader_cmo_strategy_with_no_critique_stage_is_awaiting_critique"
        status: pass
      - kind: unit
        ref: "tests/test_dashboard_team.py::test_reader_cmo_strategy_with_completed_critique_stage_is_critiqued"
        status: pass
    human_judgment: false
  - id: D4
    description: "The Team view is asset-scoped through Plan 09-01's seam, proven by two-asset containment rather than by presence"
    requirement: "REQ-013"
    verification:
      - kind: unit
        ref: "tests/test_dashboard_team.py::test_reader_two_asset_containment"
        status: pass
      - kind: unit
        ref: "tests/test_dashboard_team.py::test_route_scoped_by_asset_id_shows_only_that_assets_decisions"
        status: pass
    human_judgment: false
  - id: D5
    description: "The Team view writes nothing (D-63.1), proven twice: at the assembled app's route table, and at the route module's syntax tree"
    requirement: "REQ-007"
    verification:
      - kind: unit
        ref: "tests/test_dashboard_team.py::test_route_has_no_state_changing_route"
        status: pass
      - kind: unit
        ref: "tests/test_dashboard_team.py::test_route_module_declares_no_state_changing_decorator"
        status: pass
    human_judgment: false

duration: two sessions
completed: 2026-09-10
status: complete
---

# Phase 9 Plan 4: The Team View Summary

**All seven roles render whatever the database holds, F-1's asymmetry is stated rather than left as an empty panel, and D-63.1's read-only boundary is proven at the syntax tree after the first proof turned out to be a grep that matched its own subject's documentation.**

## Performance

- **Duration:** executed across two sessions; the first session's actuals were not recorded before it ended
- **Tasks:** 3/3 completed
- **Files modified:** 8 (5 created, 3 modified)

## Accomplishments

- `learning/team_view.py`: `read_team(conn, *, asset_id)` returns exactly seven frozen `TeamMemberSummary` entries in `agents.roster.AGENT_ROLES` order on any database state, cold start included. Decisions come from `strategies.created_by_agent` and `tactics.owner_agent` — both `NOT NULL` — never from `pipeline_stages`, which has no `agent_role` column to derive attribution from and covers four specialists' work in a single row.
- `critique_status`, a four-value closed vocabulary, is where F-1 gets said out loud: `not_critiqued_by_design` (one of the five critic-only roles — structural), `no_strategy_yet`, `awaiting_critique`, `critiqued`. The critique join is **by `run_id`**, tying a strategy row to the `strategy_critique` stage of the run that wrote it.
- `dashboard/routes/team.py`: one `@router.get("/team")`, scoped through `dashboard.asset_scope` on `performance_view`'s exact pattern, calling `read_team` and opening no SQL of its own.
- `team.html` / `team_section.html` render the four states as four visually distinct things, Growth's `unassessable_reason` as an Info-styled line rather than an error, and the `.empty-state-info` token added to `tokens.css` for the "neither good news nor bad news, but a structural fact" role.
- `tests/test_dashboard_team.py`: 15 tests, all passing — eight reader (`-k reader`), seven route (`-k route`), each count assertion sitting behind this phase's non-vacuity floor.

## Task Commits

1. **Task 1: `learning/team_view.py` — the typed, asset-scoped reader** - `e84b853` (feat)
2. **Task 2: `dashboard/routes/team.py` — the read-only route, scoped, wired in** - `f13cd93` (feat)
3. **Task 3: The seven-role test — F-1 asymmetry, Growth's exclusion, cold start** - `e4ee4e9` (test)
4. **Out-of-plan repair: `_approve_form` selected the project selector, not the approve button** - `28d25cd` (fix)
5. **This SUMMARY, and `STATE.md` caught up to the branch** - (docs)

## Files Created/Modified

- `learning/team_view.py` — the reader, `TeamMemberSummary`, the four-value `critique_status`
- `dashboard/routes/team.py` — GET-only, no `require_csrf` import
- `dashboard/templates/team.html` — thin wrapper on `graduation.html`'s pattern
- `dashboard/templates/team_section.html` — one card per role, four critique states
- `tests/test_dashboard_team.py` — 15 tests
- `dashboard/app.py` — `include_router(team.router)`
- `dashboard/templates/base.html` — the `/team` nav link with the existing `aria-current` pattern
- `dashboard/static/tokens.css` — `.empty-state-info` plus the Team card grid

## Decisions Made

- **A fourth `critique_status`.** The plan sketched three by example (`"e.g."`). `awaiting_critique` was added because a `cmo` strategy that exists but has not been reviewed and a `cmo` that has authored nothing are different facts, and rendering both as "no critique" would rebuild the conflation F-1 exists to prevent.
- **Growth's reason is not a database read.** `learning.scorecards.write_scorecard` raises `SelfAssessmentRefused` on a `growth_analytics` row (REQ-007), so `agent_scorecards` can never hold one. The reason is copied from `learning.agent_kpis.UNASSESSABLE_ROLES` unconditionally; there is no row that could ever supply it, and displaying the refusal is the correct move rather than calling a second write path around it.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 — Bug] The read-only proof was a grep, and the grep matched its own subject's documentation**

- **Found during:** Task 3's verify (`pytest tests/test_dashboard_team.py`), which was red at 14 passed / 1 failed when this plan was picked up in the second session.
- **Issue:** `test_route_module_has_no_post_put_patch_delete_decorator` was the verification's hand-check promoted to code — `assert "@router.post" not in source`. `dashboard/routes/team.py`'s module docstring states in prose that there is no `@router.post` anywhere in the file, so the scan read its own subject's description of itself as the thing it forbids. That is the false-positive direction and it is the harmless one. **The false-negative direction was there too and is worse:** FastAPI's `@router.api_route("/x", methods=["POST"])` declares a POST route and contains none of the four strings, so the grep would have passed a real write surface through in silence — on exactly the boundary D-63.1 exists to hold.
- **Fix:** Replaced with `test_route_module_declares_no_state_changing_decorator`, an `ast.parse` scan. `_route_decorators` collects every decorator on every function as `(dotted-name, node)`; the offender check reads the decorator's own verb, and a second pass reads `methods=` as the list of string literals it is, so the `api_route` form is checked on what it actually declares. A **non-vacuity floor** asserts the walker can see `@router.get` at all — without it, a rename of the `router` binding would empty the list and pass every claim below it.
- **Files modified:** `tests/test_dashboard_team.py` (`ast` and `pathlib` promoted to module-level imports)
- **Verification:** three mutations, each landing on a different assertion — a real `@router.post` (red at the offender check), `@router.api_route("/team/mutation", methods=["POST"])` (red at the `methods=` check, and **green under the old grep**), and renaming `router` to `renamed_router` (red at the non-vacuity floor). Reverted after each. `tests/test_dashboard_team.py` 15/15.

**2. [Rule 3 — Blocking issue, and it belongs to Plan 09-01, not this one] `_approve_form` had been comparing the project selector since the selector landed**

- **Found during:** the post-plan `tests/test_dashboard_*.py` sweep (300 tests), run because this plan touches `base.html` and `dashboard/app.py` — shared surfaces.
- **Issue:** `tests/test_dashboard_sandbox_surface.py::test_a_rejecting_panel_leaves_the_approve_action_exactly_as_it_was` fails on this branch and **is not caused by 09-04**. Its helper took `re.search(r"<form\b.*?</form>")` — the *first* form in the document. That was the approve form until Plan 09-01 put the project selector's own `<form method="get">` into `base.html`'s shared nav; from that commit every page in this dashboard opens with a form that has nothing to do with approvals.
- **What did NOT happen, and it matters:** the test did not silently pass. `assert "Approve" in clean` — the vacuity floor this project insists on — went red immediately. The floor worked exactly as designed.
- **What DID happen:** the test became red for a reason with no bearing on its own subject. It could no longer distinguish *"the sandbox vetoed the operator's button"* from *"the helper grabbed the wrong form"*, because both arrive as the same red. D-61 had quietly stopped being under test while the file still looked like it was testing it. **A guard that catches the displacement is not the same as a selector that cannot be displaced,** and only the second leaves the claim live.
- **Fix:** select by `action="/approvals/<id>/approve"`, with a count floor — `approvals_row.html` renders a second `/approve` form in its `retry` branch, and a helper that finds two and returns one is back to guessing.
- **Verification:** mutation-proved against the veto D-61 forbids (the approve button degrading to `class="secondary"` when `row.sandbox.verdict == 'reject'`); the repaired test fails on the `rejected == clean` comparison, which is the assertion carrying the claim. 300 passed across every `tests/test_dashboard_*.py`.
- **Committed in:** `28d25cd`

**A correction I made to myself, recorded because the wrong version was nearly written into the file.** The first draft of that helper's docstring claimed the displaced comparison "would have compared equal forever" — that the test's subject could have been withdrawn without it noticing. That is false, and checking it rather than asserting it is what caught it: run against the pristine helper, the test goes red at the vacuity floor, not silent. The reconstruction that appeared to confirm the "silent" story was an artifact of my own splice mangling the file, not a finding. The accurate claim is narrower and is the one now in the file.

---

**Total deviations:** 2 auto-fixed (1 Rule 1, 1 Rule 3)
**Impact on plan:** The plan's Task 3 `<behavior>` asked for the route-table walk, which was already present and green (`test_route_has_no_state_changing_route`). The module-level scan is the second, independent proof; it is now stronger than the hand-grep the plan's `<done>` text described, in the direction that matters. Deviation 2 is outside this plan's files entirely and is repaired here only because this plan's sweep is what surfaced it. No scope change.

**The pattern both deviations share, which is the thing to carry into 09-06 and 09-07.** Two structural proofs on this branch were written as text matches against a page or a file, and both were displaced by something that arrived later and legitimately: a module docstring describing itself, and a shared-nav form landing above the one under test. Neither displacement was a bug in the thing that moved. **A proof anchored to position — "the first form", "the string is absent from the file" — is anchored to something no one owns,** and Phase 9 is precisely the phase that adds shared surfaces to every page. 09-06 adds another form to this dashboard and 09-07 is itself a scan; both should anchor on identity (an action, a route, a syntax node), never on order or on raw text.

## Issues Encountered

This plan was left uncommitted at the end of the previous session with its Task 3 verify red, and `.planning/STATE.md` in this worktree still records `stopped_at: Completed 09-02-PLAN.md` — two plans behind what is actually committed on the branch (09-03 and 09-05 both landed without SUMMARYs). The stale-planning-doc pattern this project has hit before; STATE.md is corrected in the same pass as this SUMMARY.

## Next Phase Readiness

Wave 2 is complete: 09-03, 09-04 and 09-05 are all landed. Plan 09-06 (`depends_on: ["09-04", "09-05"]`) is unblocked — the calendar wiring and the frequency-override dashboard surface. Plan 09-07's containment scan will walk `dashboard/routes/team.py` along with the rest of `dashboard/`; this module opens no SQL and imports no writer, so it is written to pass that scan rather than to need an exemption carved for it.

---
*Phase: 09-project-selector-team-view-frequency*
*Completed: 2026-09-10*
