---
phase: 07-dashboard-graduation-and-hardening
plan: 02
subsystem: governance
tags: [req-028, req-008, autonomy, graduation, fail-closed, csrf, migration, d-58, dashboard]
status: complete

requires:
  - phase: 01-foundations-and-ops-skeleton
    provides: "config/settings.py's null=fail-closed getter idiom and InvariantNotSet subclass convention; db/client.py get_conn + log_event (D-05 chokepoint); tools/hooks/invariants_guard.py + agents/options.py FORBIDDEN_ALLOWLIST_TOOLS (REQ-008's two layers)"
  - phase: 02-publish-path
    provides: "publish/orchestrator.py approve_and_begin and its reject branch; ops/submit.py _resolve_channels + _publishable_variant, the only place a gate refusal is detected"
  - phase: 03-generation-pipeline
    provides: "generation/qa_gates.py GATE_ORDER + all_passed -- the single authority on what 'passed' means, and the skipped-verdict shape that made the safety-gate read non-obvious"
  - phase: 07-dashboard-graduation-and-hardening
    plan: 01
    provides: "ops/graduation.py autonomy_level_for; dashboard/app.py's single include_router site; dashboard/auth.py require_csrf; dashboard/routes/approvals.py's fragment-not-status shape"
provides:
  - "db/migrations/017_autonomy_level.sql: the CHECK constraint, DEFAULT and backfill migration 002's own comment named Phase 7 as owner of (TEST DATABASE ONLY -- production is still at 013)"
  - "config/invariants.yaml autonomy_graduation: the graduation bar, all three keys null, inside the file REQ-008 already denies to every agent"
  - "config/settings.py get_autonomy_graduation_thresholds + AutonomyGraduationThresholds + AutonomyGraduationThresholdsNotSet"
  - "ops/graduation.py: canonical_level, channel_cycle_history, evaluate_promotion, promote, review_channel, demote, channel_autonomy_rows -- REQ-028's whole state machine"
  - "ops/submit.py _safety_gate_refused + _demote_on_safety_gate_failure, wired at BOTH gate call sites"
  - "publish/orchestrator.py: the reject branch demotes every channel it asked about"
  - "dashboard/routes/graduation.py + two templates: the autonomy panel and Force-to-Gated"
  - "tests/test_dashboard_csrf.py::api_routes -- a route-table walker that actually finds routes, plus its negative control"
affects: [07-06]

actuals:
  tokens: 37000
  tasks: 3
  commits: 4

tech-stack:
  added: []
  patterns:
    - "asymmetric governance transitions: promotion needs a window and a configured bar, demotion needs one event and reads no config at all"
    - "one attribution rule used in BOTH directions -- a rejection counts against every channel it was asked about, for reward and for punishment alike"
    - "a rolled-back DDL transaction to test a reader against the constraint-free configuration production is actually in"
    - "render the EFFECTIVE value and surface the mismatch, never the stored column"
    - "non-vacuity floors on structural walkers: assert the scanner found something before asserting it found nothing wrong"

key-files:
  created:
    - db/migrations/017_autonomy_level.sql
    - dashboard/routes/graduation.py
    - dashboard/templates/graduation.html
    - dashboard/templates/graduation_row.html
    - tests/test_dashboard_graduation.py
  modified:
    - config/invariants.yaml
    - config/settings.py
    - ops/graduation.py
    - ops/submit.py
    - publish/orchestrator.py
    - dashboard/app.py
    - dashboard/static/tokens.css
    - tests/test_graduation.py
    - tests/test_invariants_guard.py
    - tests/test_dashboard_csrf.py
    - .planning/REQUIREMENTS.md

decisions:
  - "The approval-rate floor counts REJECTIONS, because a window built from publications alone reports 1.0 forever and the floor would be a gate nothing can fail"
  - "A safety-gate failure is the safety verdict RUN AND REFUSED; the skipped form is excluded, or every aesthetic failure would demote and REQ-028's naming of one gate would mean nothing"
  - "demote() deliberately does not read invariants.yaml -- sharing promotion's config read would let an unset bar block the pull-back too"
  - "Silence is not a rejection: an unanswered page demotes nothing"
  - "REQ-028 amended in REQUIREMENTS.md from per-asset to per-channel (D-58), rather than left to disagree with the code"
  - "The confirmation step is a <details> disclosure with 07-UI-SPEC's copy verbatim -- a real two-step confirm with zero JavaScript, since htmx is not vendored until 07-06"

metrics:
  duration: ~2h15m
  completed: 2026-09-08
---

# Phase 7 Plan 02: Autonomy Graduation Summary

REQ-028's state machine, both directions: a channel earns `unattended` across a rolling
window judged against three numbers no agent can reach, and loses it the instant the
safety gate refuses a post or the operator says no — per channel, immediately, with the
transition in the event log either way.

## What was built

**The asymmetry is the design, not an implementation detail.** Promotion needs
`min_cycles` of history, both rate floors cleared, and a bar an operator has written by
hand. Demotion needs one event, reads no config at all, and is idempotent. REQ-028's
own word is "any safety-gate failure or manual rejection demotes it back" — a demotion
that had to clear a rate floor would let a channel keep publishing unattended through
the very incident that proved it should not.

The concrete consequence, and it is the one worth carrying: `demote` deliberately does
**not** call `get_autonomy_graduation_thresholds`. All three thresholds are null today,
so if the two directions shared one config read, a safety-gate failure would leave an
unattended channel unattended for exactly as long as the bar stayed unset. Fail-closed
for promotion means "do nothing"; for demotion it means "do it anyway".

**The wiring, not just the functions.** A safety refusal is detected in exactly one place
in this codebase — `ops.submit._publishable_variant` — so that is the only place it can
cost a channel its autonomy. Both approval origins reach it (`submit_variant` for the CLI
path, `resolve_pending_approval` for the dashboard), and both now demote before
re-raising. The refusal itself is untouched: same exception, same message, same callers.
A governance rule that applied on one path and not the other would depend on which button
the operator pressed.

## The two judgement calls the plan left open

### 1. What a "cycle" is, and why the approval-rate floor counts rejections

REQ-028 says "rolling quality-gate pass rate **and human-approval rate** both hold above
threshold for a defined number of cycles". The obvious per-channel window is
`publications` rows — that is the channel's own record. It is also **vacuous**: every
`publications` row exists *because* a human approved the item (`approve_and_begin` raises
`NotApproved` before any marker is written), so the approval rate would be exactly 1.0
forever and the second floor would be a gate nothing can fail. Same shape as this phase's
`-k approve` command that deselected all 17 tests and exited 0 — green, and asserting
nothing.

So a cycle is **one decided approval that reached this channel**: a `publications` row on
it, *or* a rejection of an item on its asset. `test_the_approval_rate_floor_is_not_vacuous`
asserts the rejection is in the window, that it blocks promotion, and that removing it
lets the same window clear — so the floor is proven able to fail.

**The limit, stated rather than papered over:** a rejection is per-ITEM, so it is
attributed to every channel on the asset. Two siblings share their rejections; they do
not share their publications. That is the SAME attribution `demote` uses when a rejection
demotes "the channel(s) that were the target of that approval", applied consistently in
both directions — a strict rule for punishment and a lenient one for reward is how a gate
becomes asymmetrically permissive. `test_a_shared_rejection_reaches_both_siblings` and
`test_a_siblings_publications_never_enter_this_channels_history` pin both halves.

### 2. A safety-gate failure is the safety gate RUNNING and REFUSING

`qa_gates.run_gates` records gates it never reached as
`{"passed": False, "skipped": True, "reason": "not run: gate 'aesthetic' already failed"}`.
So `passed is False` alone cannot tell "safety refused this image" from "safety never ran".
Counting the skipped form would make every spec/phash/vision/aesthetic failure a safety
failure and erase the distinction REQ-028 draws by naming one of five gates.

The direction is defensible because **nothing publishes either way** —
`VariantGateFailed` is raised regardless — so reading it narrowly costs a demotion, never
a post. `test_a_non_safety_gate_failure_refuses_without_costing_autonomy` seeds exactly
the shape `run_gates` produces and asserts the refusal happens and the level does not move.

## Deviations from Plan

### 1. `[DEVIATION — Rule 1]` The CSRF route-table walker found ZERO routes

`tests/test_dashboard_csrf.py::test_every_state_changing_route_carries_the_csrf_dependency`
is 07-01's structural guard on D-57's **primary** threat, written explicitly so that
"07-02 and 07-06 both add POST routes... a new unprotected POST fails THIS test on the day
it is added." Writing that POST is what revealed it never could.

Under **fastapi 0.141.1** — the version 07-01 pinned in the same commit that wrote the
test — `include_router` does not splice child routes into `app.routes`. It appends one
opaque `fastapi.routing._IncludedRouter` per call, exposing neither `.path`, nor
`.methods`, nor `.routes`; the real `APIRoute` objects hang off `.original_router.routes`.
Measured, not inferred:

```
Mount /static
_IncludedRouter None None
_IncludedRouter None None
count of routes with unsafe methods at top level: 0
```

The walk matched nothing, collected no offenders, and passed. It would have reported a
completely unprotected app as compliant — the identical failure mode to the `-k approve`
gate Wave 1 found, arriving through a framework internal instead of a CLI flag.

Fixed with `api_routes()`, a recursive walker that follows `original_router`, **plus two
things that make it self-defending**: a non-vacuity floor (`>= 2` state-changing routes
must be found, or the assertion fails saying the walker broke rather than that the app is
clean), and `test_the_route_walker_would_catch_an_unprotected_post`, which builds a
throwaway app with a deliberately unprotected POST and asserts the walker flags it. The
`original_router` traversal is version-specific by nature; the point is that it must now
break **loudly**.

Rejected alternative: asserting on `dashboard/routes/*.py` source text. That would have
been version-proof and would have re-introduced exactly the defect 07-01's docstring names
— "a decorator that was written but not registered would pass a grep and still be
unprotected."

### 2. `[DEVIATION — Rule 1]` Task 3's verification command proves nothing about Task 3

The plan's `<verify>` for the dashboard task is `pytest tests/test_dashboard_approvals.py -q`
— a module written by 07-01 that imports nothing from `dashboard/routes/graduation.py` and
passes identically whether or not the route exists. Not vacuous in the `-k` sense (it
collects 19 real tests) but vacuous **as evidence for this task**.

Run anyway, as a regression gate on the router registration, and `tests/test_dashboard_graduation.py`
written as the actual evidence: 12 tests including the CSRF-refusal-and-no-write pair, the
effective-vs-stored assertion, escaping, and a structural walk asserting the dashboard
package never writes `channels.autonomy_level` itself.

### 3. `[DEVIATION — Rule 2]` Migration 017's CHECK broke 14 existing assertions, on purpose

`tests/test_graduation.py::test_every_unrecognised_value_reads_as_gated` inserts 14
malformed values (`'UNATTENDED'`, `' unattended '`, `''`, …) to prove the reader is
fail-closed. The new constraint refuses to store any of them.

Resolved by lifting the constraint inside a **rolled-back transaction**
(`_without_the_check_constraint`), not by weakening the test. The rationale is stronger
than convenience: **production sits at migration 013**, so the constraint does not exist
there and `autonomy_level_for` is the only enforcement on the live database. A test that
could only insert legal values would be testing the constraint twice and the reader never.
`test_the_constraint_is_the_one_the_migration_names` pins the constraint name so a rename
cannot turn the `DROP ... IF EXISTS` into a silent no-op.

### 4. `[DEVIATION — Rule 3]` Three files edited that the plan's `files_modified` omits

`publish/orchestrator.py` (the plan's Task 2 `<action>` names it explicitly but the
frontmatter list does not), `dashboard/templates/graduation_row.html` (the swap unit —
`approvals_row.html`'s precedent, one template for both first paint and post-swap), and
`dashboard/static/tokens.css` (Warning-amber tokens and the badge/confirm roles; a badge
with no CSS is a stub). `.planning/REQUIREMENTS.md` was also amended — see below. None is
owned by a parallel plan.

### 5. `[DEVIATION — Rule 2]` REQ-028 amended in REQUIREMENTS.md

D-58 requires it in as many words: "Amend it explicitly in `REQUIREMENTS.md`; do not leave
the requirement and the code disagreeing, which is how the Phase-5 grain bug happened."
Per-asset → per-channel throughout, with the amendment and its reasoning recorded inline
rather than as a silent edit.

### 6. `[DEVIATION]` The confirmation is a `<details>` disclosure, not a modal

07-UI-SPEC specifies a modal with exact title, body, Confirm and Cancel copy. htmx is not
vendored until 07-06 (07-01's own scope note), and a `<dialog>` needs JavaScript to open.
`<details>` gives a real two-step confirmation carrying the specified copy **verbatim**,
works with scripting off, and 07-06 can promote it to a `<dialog>` without touching the
copy or the route. Cancel is a link back to `/graduation` rather than a script call, so
it works too. Rejected alternative: `hx-confirm`, which uses `window.confirm` — it would
discard the specified copy entirely and depend on a file that does not exist yet.

## What was deliberately NOT built

- **`gated_and_auto_channels`** — the plan's `must_haves.key_links` sketches a helper
  splitting publishable channels between Telegram and auto-finalize at `ops/submit.py`'s
  two `approve_and_begin` call sites. No task specifies it and none of the four
  `must_haves.truths` requires it. Today an `unattended` channel is *filtered out* of the
  approval queue and simply does not publish — fail-closed (nothing publishes without
  asking; it just does not publish), so this is a gap in coverage, not in safety. Left to
  07-06, which owns the composed page, rather than expanded into in a shared branch.
- **A scheduled caller for `review_channel`.** All three thresholds are null, so a sweep
  would refuse on a cadence forever. `review_channel` exists, is tested, and its docstring
  is where the reader who writes that trigger starts. T-07-07 is discharged by placement:
  promotion is not reachable from the approve/publish hot path, so a demotion cannot be
  undone by the very cycle that caused it.
- **A Force-to-Unattended button.** Gating is one click; raising must be earned. A
  "promote now" control would make the whole graduation machinery optional.

## Verification

Every count below is the observed number from an actual run. Collection counts are
recorded for every command, per Wave 1's lesson.

| Command | Collected | Result |
|---|---|---|
| `tests/test_graduation.py` (was 20 before this plan) | 59 | **59 passed** |
| `tests/test_graduation.py tests/test_invariants_guard.py` (plan Task 2 `<verify>`) | 159 | **159 passed** |
| `tests/test_dashboard_graduation.py` (new) | 12 | **12 passed** |
| `tests/test_dashboard_approvals.py` (plan Task 3 `<verify>`) | 19 | **19 passed** |
| **Plan `<verification>` + the two modules it omits** | **201** | **201 passed** in 99s |
| Regression: `test_outbox.py test_submit_variant.py test_publish_idempotency.py` | 68 | **68 passed** |
| Regression: `test_production_wiring.py test_dashboard_*.py test_schema_port.py` | 120 | **120 passed** |

One filtered command was run during development (`-k "unexplained or idempotent or
pulls_an_unattended"`): **5 selected, 66 deselected** — non-zero, checked before the
result was trusted.

**Migration 017 was applied to the TEST database only**, by `tests/conftest.py`'s
`_migrated_database` fixture, via `db/migrate.py::apply_pending`. `python -m db.migrate`
was never run against production; production remains at 013 with 014–017 pending.

No server was started. No live channel's autonomy level was changed. No production
database was contacted.

## Known Stubs

**None.** Every surface this plan added is wired end to end and exercised by a test that
would fail if the wiring were removed.

Two absences are deliberate scope boundaries, listed under "What was deliberately NOT
built" above, and both are *absent* rather than stubbed — no dead button, no placeholder
that renders. Both are recorded in `.planning/WINDOWS.md` rather than left to a summary
nobody re-reads, so they reach the ship gate:

| Ledger | Kind | Entry |
|---|---|---|
| **#45** | `unmet-truth` | An `unattended` channel never publishes — `_approval_states` filters it out and nothing auto-finalizes it. Fail-closed, so it is a coverage gap and not a safety one, but REQ-028's promotion has no functional effect until 07-06 wires it. |
| **#46** | `deviation` | `review_channel` has no scheduled caller. Cannot manifest while the thresholds are null; a one-line trigger registration the day an operator sets the bar. |

## Threat Flags

None beyond the plan's own register. Dispositions discharged:

- **T-07-06** (tampering with the thresholds) — the bar lives inside
  `config/invariants.yaml`, denied to every agent by the existing hook and the harness
  deny rules. Proven, not assumed: a realistic "raise my own promotion bar" payload is
  denied across Write/Edit/MultiEdit, `test_the_graduation_bar_actually_lives_in_the_file_
  the_hook_protects` ties REQ-028's clause to REQ-008's enforcement (the hook denies a
  PATH and knows nothing about YAML keys), and an AST scan asserts `ops/graduation.py`
  assigns none of the three names.
- **T-07-07** (a demoted channel silently re-promoting) — `review_channel` is not
  reachable from the approve/publish path, and its docstring says why.
- **T-07-08** (Force-to-Gated) — the same `require_csrf` dependency object as every other
  state-changing route, asserted both by the (now functional) uniform walker and directly.
  `test_a_forged_force_gate_is_refused_and_writes_nothing` asserts 403 **and** that the
  level did not move **and** that no `graduation.demoted` row exists.

One thing flagged forward rather than filed: the **read** path to the thresholds is now
guarded by a scan (`test_the_graduation_bar_is_read_from_exactly_one_module`) allowing
only `config/settings.py` and `ops/graduation.py`. A future dashboard route that displayed
the bar would fail that test, deliberately — an agent that cannot edit the bar but can read
it still learns exactly what it must produce to graduate itself.

## A correction to my own earlier reading — worth recording

Mid-execution, `git status` showed `ops/backup.py`, `ops/health.py`, `db/client.py` and
`orchestrator/main.py` modified, none of them mine, and I recorded this as cross-worktree
contamination (the `#3099` absolute-path hazard). **That was wrong.** `git log` shows the
four Wave 2 executors share ONE worktree and ONE branch, committing interleaved:

```
43ae329 docs(07-02)  ← mine
0f6b1a7 docs(07-04)
e25247a feat(07-02)  ← mine
1cb724a docs(07-05)
```

So those files were siblings' *in-flight* work in a shared working directory, not stray
writes. The operational consequence is the same and it is the reason nothing was lost:
**every commit here staged its files by explicit path.** A single `git add -A` or
`git add .` at any point in this plan would have swept another agent's half-finished
`ops/backup.py` or `ops/health.py` into a 07-02 commit. Worth stating plainly for whoever
reads the wave manifest and expects four isolated worktrees.

## Self-Check: PASSED

All five created files verified present on disk:
`db/migrations/017_autonomy_level.sql`, `dashboard/routes/graduation.py`,
`dashboard/templates/graduation.html`, `dashboard/templates/graduation_row.html`,
`tests/test_dashboard_graduation.py`.

All four commit hashes verified in `git log`: `6553e0e`, `ca2cdfe`, `e25247a`, `43ae329`.
