---
phase: 07-dashboard-graduation-and-hardening
plan: 06
subsystem: dashboard
tags: [fastapi, htmx, jinja2, ui-spec, empty-states, accessibility, req-004, req-009, req-028, vacuous-checks]
status: complete

requires:
  - phase: 07-dashboard-graduation-and-hardening
    plan: 01
    provides: "dashboard/ package, app.py + templates, dashboard/auth.py CSRF, approvals queue and the payload fingerprint"
  - phase: 07-dashboard-graduation-and-hardening
    plan: 02
    provides: "ops/graduation.py channel_autonomy_rows + demote; the autonomy panel; the recursive CSRF route walker with a non-vacuity floor"
  - phase: 07-dashboard-graduation-and-hardening
    plan: 04
    provides: "ops/backup.py verify_restore, latest_snapshot, the scratch-target guard, manifest restore_verified"
  - phase: 07-dashboard-graduation-and-hardening
    plan: 05
    provides: "ops/health.py SEVERITY_BY_KIND, severity_for, the health.checked marker, Finding"
provides:
  - "dashboard/routes/home.py: GET / -- the composed five-section page, one connection, section-isolated failures"
  - "ops/reporting.py: the read-only spend / performance / last-health-run queries, callable by any surface (not just the web one)"
  - "dashboard/routes/performance.py, health.py, backups.py: the three new panels"
  - "dashboard/static/: the complete UI-SPEC token sheet, vendored htmx 2.0.10, the seven-symbol icon sprite, dashboard.js"
  - "tests/test_dashboard_home.py: the static-asset and accessibility contract, with a comment-stripping helper every source scan in the tree now has a model for"
affects:
  - "tests/test_permission_discipline.py: dashboard now inside every AST tripwire (WINDOWS #44)"
  - "tests/test_dashboard_csrf.py: the autoescape scan is comment-aware and has a negative control"
  - "ops/health.py: health.finding events now carry severity/title/body"

tech-stack:
  added:
    - "htmx 2.0.10, vendored (sha256 71ea67185bfa8c98c39d31717c6fce5d852370fcdfd129db4543774d3145c0de, 51238 bytes)"
  patterns:
    - "Section partial + thin page wrapper: every panel's markup exists once and is included by both its standalone route and the composed home page"
    - "Reads live in ops/, not in routes -- a query that decides something is business logic wherever it is written"
    - "Comment-stripping before any source scan: a check that cannot tell code from prose about code erodes its own documentation"

key-files:
  created:
    - dashboard/routes/home.py
    - dashboard/routes/performance.py
    - dashboard/routes/health.py
    - dashboard/routes/backups.py
    - ops/reporting.py
    - dashboard/static/htmx.min.js
    - dashboard/static/icons.svg
    - dashboard/static/dashboard.js
    - dashboard/templates/index.html
    - dashboard/templates/{approvals,performance,graduation,health,backups}_section.html
    - tests/test_dashboard_performance.py
    - tests/test_dashboard_health.py
    - tests/test_dashboard_home.py
  modified:
    - dashboard/app.py
    - dashboard/static/tokens.css
    - dashboard/templates/base.html
    - ops/health.py
    - tests/test_permission_discipline.py
    - tests/test_dashboard_csrf.py

decisions:
  - "Reads moved out of the routes into ops/reporting.py rather than narrowing 07-02's no-SQL-in-dashboard guard"
  - "Health severity travels IN the health.finding event, so the dashboard needs no ops.health import (D-56)"
  - "Health overflow capped at 10 on the composed page, uncapped on /health -- 07-UI-SPEC's unresolved row, defaulted and recorded as an assumption"
  - "WINDOWS #45/#46 disclosed on the Autonomy panel rather than closed by code"

metrics:
  duration: "~3h"
  completed: 2026-09-08

actuals:
  tokens: 41387
  tasks: 3
  commits: 5
---

# Phase 7 Plan 06: Dashboard Completion and UI-SPEC Assets Summary

The operator's five subsystems became one screen — approval queue, spend against
the cap, autonomy, health and backups composed in 07-UI-SPEC's order, served over
Tailscale with nothing fetched from outside the process — and three more checks
that examined nothing were found and fixed along the way.

## What was built

**Task 1 — Cost & Performance.** Per-asset rolling spend against `get_spend_cap()`'s
own amount-and-window pair, plus per-channel publish/score counts for publications
past REQ-004's maturation window. Exactly two statements for the whole portfolio,
counted through a connection wrapper and parameterised over 1 and 6 assets — at
N=1, "two queries" and "two queries per asset" are the same number. Every figure
is read from the module that owns it: `get_spend_cap` for the cap,
`metrics.collector.MATURATION_DAYS` for REQ-004, `learning.scoring.CENTRAL_METRIC_BY_PLATFORM`
for D-44's read-time views mapping. The two halves of an asset render
independently, so an asset with generation spend and nothing published — the
normal state of this system today — shows a real number beside an honest
explanation.

**Task 2 — Health and Backups.** The health panel distinguishes "0 findings" from
"never checked" using the `health.checked` marker, in different colours, different
icons and different words. Findings are bounded by an **id range between markers**,
not a time window: `check_health` writes findings before its marker, so a window
would sweep in the previous run on a fast cadence and would render an *empty*
panel for a system last checked yesterday — which reads as all-clear, the precise
failure the panel exists to prevent. Backups' "Verify now" calls
`ops.backup.verify_restore` and nothing lower, proven by a spy and by an AST walk
forbidding `connect_scratch` / `restore_backup` in the module.

**Task 3 — The composed page and the asset set.** `GET /` renders all five
sections in the spec's order on one connection; a section that raises renders its
own error line and the other four still work. `tokens.css` completed against the
spec's tables (4 sizes, 2 weights, no 13px — 07-01 and 07-02 both shipped it,
`--touch-target` declared once, focus ring never removed). htmx 2.0.10 vendored,
a seven-symbol sprite authored, `dashboard.js` with two listeners and no
framework. Zero external hosts anywhere in the tree, asserted over every file
including the vendored bundle itself.

## The fourth, fifth and sixth vacuous checks

The phase's signature defect produced three more instances, all mine, all caught:

1. **`"$42.50" in body`** (Task 1). Written to prove the spend tile renders when
   an asset has no performance data. A revert-check that reintroduced exactly the
   all-or-nothing render it forbids left it **green** — the panel's portfolio-total
   lede prints the same figure, and on a one-asset portfolio the portfolio total
   *is* that asset's spend. Fixed by extracting the asset's own `<article>` first
   (`_asset_card`); the same revert-check now reddens three tests. **The phase's
   rule generalises past loops: a claim about one REGION of a page, asserted over
   the whole page, is satisfied by any other region holding the same text.**
2. **The font-size scan matched zero declarations.** After `tokens.css` moved to
   custom properties, every `font-size` reads `var(--text-label)` — so a scan for
   literal `font-size: Npx` found nothing and would have passed a sheet full of
   11px. Caught by its non-vacuity floor, not by reading.
3. **The comment stripper blanked the files it stripped.** `re.DOTALL` applied
   globally made `.` match newlines inside the `//` line-comment pattern, so the
   first `//` swallowed the rest of `dashboard.js`. Every JavaScript assertion
   would have run against a single space. Its negative control failed on the
   first run — which is the entire argument for writing one.

**A fourth, structural finding underneath them.** Five source scans failed on
their first run for the *same* reason: they matched a forbidden string inside a
comment **explaining that the string is forbidden**. `outline: none` appears in
`tokens.css` only in the sentence saying it appears nowhere; `innerHTML` appears
in `dashboard.js` only in "textContent, never innerHTML". 07-01's autoescape scan
had already hit this with `| safe` and was red on this branch for it. A check that
cannot distinguish code from prose about code will eventually fail on a correct
file, and the cheapest way to green it is to delete the sentence that explains the
rule — so the guard survives by eroding the documentation that justifies it. Both
scans now strip comments first, each with a negative control.

## Inherited items

| # | Item | Outcome |
|---|------|---------|
| 1 | `dashboard` absent from `PRODUCTION_PACKAGES` | **Closed.** Added, plus the five modules named individually so the fix proves `rglob` reached them rather than proving a string is in a tuple. Nothing else turned red — a weaker result than it looks, since the package was three commits old; the value is prospective. |
| 2 | Forbidden `'auto'` in `publish/orchestrator.py` | **Closed** via the file's own `NON_PERMISSION_LITERALS` mechanism — not by narrowing the scan, not by concatenating the literal to dodge it. Two checked grounds, the new one parsing the `decided_via` CHECK out of migration 002 behind a non-vacuity floor. |
| 3 | WINDOWS #45/#46 — REQ-028 partial | **Not closed. Disclosed instead**, see below. |
| 4 | CSRF token never rotates → silent 403 | **Closed.** `htmx:responseError` now splits the 403 out with "reload the page"; `htmx:sendError` covers a dropped tailnet. |
| 5 | Icon-only controls need accessible names | **Closed.** Every `x`, chevron and `<summary>` carries one, asserted by a scan with a negative control. |
| 6 | htmx not vendored | **Closed.** 2.0.10, committed, no CDN reference anywhere. |

## Deviations from Plan

**1. [Rule 3 — Blocking] The reads moved out of the routes into `ops/reporting.py`.**
07-02's `test_the_route_never_writes_the_autonomy_column_itself` walks the whole
`dashboard/` package and fails on **any** `execute` call, reads included. The
first draft of Tasks 1–2 put SELECTs straight into the routes and turned it red.
The guard is right and narrowing it would have been the wrong fix: those queries
*decide* things — which publications count as matured is REQ-004, which spend
counts toward the cap is REQ-009's window — and a decision made inside a route is
one only the web surface obeys. Rejected alternative: exempt reads from the
walker. Files: `ops/reporting.py`, `dashboard/routes/{performance,health}.py`.
Commit `f6506c8`.

**2. [Rule 2 — Missing critical functionality] `health.finding` events now carry
`severity`, `title` and `body`.** The plan's `key_links` said the health view
should read `ops.health.SEVERITY_BY_KIND`. It cannot: 07-05's
`test_build_identity_is_not_reachable_from_the_dashboard_process` forbids the
dashboard from importing `ops.health` at all (D-56), and `title`/`body` were never
written to the event stream, so the panel had no human-readable text to render.
Recording all three at check time is strictly better than relaxing the ban — the
operator reads the tier the *check* assigned rather than one a reader re-derived
from a second copy of the severity policy. Additive to the event detail; all 55
tests in `test_health.py` still pass. Files: `ops/health.py`. Commit `37d03be`.

**3. [Rule 4-adjacent — recorded, not asked] WINDOWS #45 and #46 left open and
disclosed on screen.** #45 is accurate: `ops.submit.submit_variant` routes every
channel through `approve_and_begin`, so an `unattended` channel still waits for a
human. Wiring unattended publishing is a change to the most safety-critical path
in the tree (REQ-001/002/010) and this plan ran unattended with no operator to
review it; #46's own text defers wiring to "the day an operator sets the bar", and
all three graduation thresholds still ship null, so a sweep registered now would
refuse on a cadence forever. Both gaps are fail-closed. What they were *not* was
visible: a badge reading "Unattended" beside a system that keeps asking is the
same screen-and-system disagreement `channel_autonomy_rows` already refuses to
produce one level down. The Autonomy panel now says so, only when a channel is
actually at Unattended. Commit `953287f`.

**4. [Assumption] Health overflow capped at 10.** 07-UI-SPEC leaves this
`⚠ unresolved` and asks the planner to pick a default and record it rather than
pretend the spec decided. Ten is the spec's own suggestion. Defensible only
because Critical sorts first, which makes the collapsed tail the least severe
findings by construction. `/health` renders all findings uncapped so the composed
page's "Show all N" link tells the truth. Recorded in WINDOWS.

**5. [Deviation] The cold-start copy has a second form for an asset with no
channels.** 07-UI-SPEC's sentence names a platform and a window; an asset with no
channels has neither, and filling the blanks would be a fabricated claim about a
channel that does not exist. A distinct sentence is used instead, asserted by
`test_an_asset_with_no_channels_does_not_invent_a_platform`.

**6. [Deviation] `requirements: [REQ-002]` in this plan's frontmatter was NOT
marked complete by it.** The dashboard sets no AI-disclosure flag — `post_info_for`
is the only construction site and this plan did not touch it. REQ-002 is already
`[x]` in REQUIREMENTS.md with an honest `Partial` traceability note (the flag and
the C2PA embed are done; whether a platform surfaces a label from our self-signed
issuer is `[M]` and explicitly not claimed). Running `requirements mark-complete`
here would attribute a completion this plan did not earn, which is the laundering
CLAUDE.md names as the project's most likely failure. The frontmatter tag looks
like a planner mis-tag; flagged for verification rather than silently obeyed.

## Known Stubs

None introduced. Three caveats recorded in `.planning/WINDOWS.md` (the overflow
assumption; the external-`<use>` `currentColor` caveat, which degrades safely
because colour is the redundant channel; and the synchronous full restore behind
`POST /backups/verify`, which blocks a worker for minutes).

## Verification

Every filtered command's collection count was read, not assumed.

| Command | Collected | Result |
|---------|-----------|--------|
| `pytest tests/test_permission_discipline.py -q` (baseline, before) | 55 | 2 failed, 53 passed |
| `pytest tests/test_permission_discipline.py -q` (after) | 56 | **56 passed** |
| `pytest tests/test_dashboard_performance.py -q` | 15 → 16 | **16 passed** |
| `pytest tests/test_dashboard_health.py -q` | 23 → 26 | **26 passed** (incl. the `slow` real-restore test, not deselected) |
| `pytest tests/test_dashboard_home.py -q` | 21 | **21 passed** |
| `pytest tests/test_dashboard_graduation.py -q` | 14 | **14 passed** |
| `pytest tests/test_health.py -q` | 55 | **55 passed** |
| Combined dashboard + discipline | 160 | **160 passed** |
| `pytest tests/test_paging.py -q` | 26 | **26 passed** |
| `pytest tests/test_graduation.py tests/test_backup.py -q` | 83 | **83 passed** |

`test_paging.py` is in that list for a specific reason: its D-10 telegram-import
ban **derives** its package list from `PRODUCTION_PACKAGES`, so adding `dashboard`
to that tuple silently put the dashboard under a second scan. Verifying the file
I edited would not have covered it.

**The full-suite run was started and abandoned, and the reason is worth
recording.** The executor briefing states a full run is "14+ minutes". Measured
here: **~9% complete after 70 minutes** — every test green (all dots, no F, no E),
but on track for roughly thirteen hours. The suite talks to Supabase over the
network for almost every test and serialises on a shared advisory lock; the
orchestrator service is also running on this machine. Whatever the cause, the
14-minute figure any later plan inherits from that briefing is wrong by two orders
of magnitude, and a plan that budgets for it will either block or skip the run. It
was killed and replaced with the targeted set above, chosen by blast radius rather
than by convenience.

Three revert-checks were run rather than described: a planted third query and a
hardcoded cap both reddened `test_dashboard_performance.py` (3 failures each), and
the all-or-nothing template mutation reddened three tests *after* `_asset_card`
was introduced — it left them green before.

## Self-Check: PASSED
