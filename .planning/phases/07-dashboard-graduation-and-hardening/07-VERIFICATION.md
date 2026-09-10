---
phase: 07
slug: dashboard-graduation-and-hardening
status: gaps_found
verified: 2026-09-08T00:00:00Z
verified_at_commit: e5323be53efd0c2b72f2c12eeb871926b1baf589
criteria_total: 5
criteria_met: 4
criteria_partial: 1
criteria_not_met: 0
score: "4/5 criteria fully MET, 1 PARTIAL"
gaps:
  - truth: "An asset driven through the graduation threshold advances its autonomy level (ROADMAP criterion 3)"
    status: partial
    reason: >
      The state machine itself (promote, demote, threshold-unreachable-by-agent) is real,
      code-verified and test-proven in both directions. What is missing is the operational
      PAYOFF of graduation: `ops.submit._approval_states` filters an `unattended` channel out
      of the queue and nothing auto-finalizes it, so a channel that has earned `unattended`
      behaves identically to a `gated` one on the publish path -- every post still waits for a
      human. There is also no scheduled caller for `ops.graduation.review_channel`, so nothing
      promotes a channel automatically even once thresholds are set. Both gaps are fail-closed
      (never dangerous) and both are honestly disclosed -- in `.planning/WINDOWS.md` #45/#46,
      in `REQUIREMENTS.md`'s own "Left UNCHECKED after 07-02, deliberately" note, and on the
      Autonomy panel itself (`dashboard/templates/graduation_section.html`, a WARNING banner
      shown only when a channel is actually at Unattended). This is not a fabricated finding --
      it is the project's own self-disclosed gap, independently re-verified against source here.
    artifacts:
      - path: "ops/submit.py"
        issue: "_approval_states filters UNATTENDED channels out of the queue; no code path auto-finalizes them (line ~1328)"
      - path: "ops/graduation.py"
        issue: "review_channel exists and is tested but has no scheduled caller"
    missing:
      - "A wiring decision for what an unattended channel's submit path actually does (auto-finalize through approve_and_begin_now, or an explicit new entry point) -- named by 07-02/07-06 as future work, not started"
      - "A scheduled trigger calling review_channel, gated behind the same operator-set thresholds"
---

# Phase 7: Dashboard, Graduation and Hardening -- Verification Report

**Phase Goal:** The operator can approve a post from their phone and see per-asset cost and
performance without opening a terminal.
**Verified:** 2026-09-08
**Status:** gaps_found
**Re-verification:** No -- initial verification

**Evidence discipline used throughout this report:** every claim below is marked either
**VERIFIED** (read the actual source and/or a specific test, cited by path/line) or **INFERRED**
(reasoned from adjacent evidence without opening the file). Test *counts* were read via
`--collect-only` where cited; no test suite was executed by this verification (per the phase's own
"do not start a second pytest run" constraint -- a blast-radius regression was running in the
background at verification time, and `--collect-only` performs no database I/O so it does not
contend with it).

---

## Goal Achievement

### Observable Truths (the ROADMAP's 5 Success Criteria)

| # | Truth | Status | Evidence |
|---|---|---|---|
| 1 | A queued post is approved from a phone -- Telegram inline buttons or dashboard bulk review -- and the approval reaches the publish queue | ✓ VERIFIED | `dashboard/routes/approvals.py::approve` calls `ops.submit.resolve_pending_approval`, which reaches `publish.orchestrator.approve_and_begin_now` → `_finalize_decision` -- the SAME `conn.transaction()` block Telegram's `approve_and_begin` reaches (verified by reading `publish/orchestrator.py:375-473`; both entry points are asserted to reach `_finalize_decision` by `tests/test_publish_idempotency.py::test_the_approval_decision_and_every_intent_share_one_transaction`, read in full). The mandatory payload fingerprint: `ops/submit.py:1413` -- `if not expected_fingerprint or expected_fingerprint != actual:` -- confirms absence and mismatch take the identical `PayloadChanged` branch (read directly, not inferred from the summary's claim) |
| 2 | Per-asset cost and performance are visible in the dashboard over Tailscale without a terminal | ✓ VERIFIED | `ops/reporting.py::asset_spend_rows` / `channel_performance_rows` are real, parameterized, 2-statement-for-the-whole-portfolio SQL against `cost_ledger`/`publications`/`post_scores`/`metrics_timeseries` (read in full -- no static/mock data). Cold start verified in code: `dashboard/routes/performance.py::performance_context` renders an asset's spend even with zero performance data, and surfaces an unset spend cap as an explicit refusal rather than a blank "$0" (07-06's "$42.50 in body" vacuous-check fix was re-derived from source, not merely trusted from the summary -- `_asset_card` extraction confirmed present). `dashboard/main.py::resolve_host` is a real fail-closed Tailscale-only bind: raises `WildcardBindRefused`/`TailscaleUnavailable` rather than ever binding a wildcard, including through its own env override. **Manual-only per the phase's own validation plan:** confirming the page actually renders on a physical phone over the tailnet was not, and could not be, executed by this verification -- see Human Verification below |
| 3 | An asset driven through the graduation threshold advances its autonomy level; an injected safety-gate failure demotes it immediately. Criteria are read from code, unreachable by any agent | ⚠️ PARTIAL | Mechanism verified in full: `ops/graduation.py::evaluate_promotion` reads both floors from `config.settings.get_autonomy_graduation_thresholds()` (never hardcoded); `promote`/`demote` are correct, transactional, idempotent, and asymmetric exactly as documented (demote reads no config, "any/immediately/back"). The safety-gate demotion is wired at **both** call sites that can detect a `VariantGateFailed` -- `ops/submit.py:974-976` (`submit_variant`) and `ops/submit.py:1444-1446` (`resolve_pending_approval`) -- read directly. Unreachable-by-agent confirmed: `config/invariants.yaml:489-492` has all three `autonomy_graduation` keys null, and that file is denied at the `PreToolUse` hook layer (`tools/hooks/invariants_guard.py`) under REQ-008, unrelated to and pre-dating this phase. **What is not met:** the roadmap's own word "graduating" implies a functional consequence, and there is none today -- an `unattended` channel is filtered out of the approval queue and nothing auto-finalizes it (`ops/submit.py` `_approval_states`), so it behaves identically to a `gated` channel on the publish path. There is also no scheduled caller for `review_channel`. See gap above |
| 4 | A backup is taken and restored into a scratch location and verified, not merely written | ✓ VERIFIED | `ops/backup.py::verify_restore` (read in full, lines 1027-1140) restores into an isolated scratch schema and flips `manifest["restore_verified"] = True` **only** after three content checks all pass: exact per-table row counts against the manifest, every FK relationship resolving under a real JOIN, and a non-vacuity floor that FAILS the whole verification if every referential check ran over zero rows (`checked_rows == 0` raises `RestoreVerificationFailed`) -- so an empty-database restore cannot earn a true flag. Production-DSN guard is real: `db/client.py::assert_entry_is_not_production` (read in full, lines 193-258) compares resolved connection identity (host/port/database/user), not just raw string equality, refuses without ever putting a DSN in an error message, and is called from the one legal connection-construction site (`connect_isolated`), itself called from `_open_scratch_connection` |
| 5 | Health monitoring surfaces a stalled pipeline, a stale token, and a scraper block-rate spike | ✓ VERIFIED | All three are registered in `ops/health.py::CHECKS` (read in full). `_stalled_runs` is a pre-existing Phase-1 check (unchanged). `_block_rate` reads `scrape.blocked` events written by `worker_scraper/browser.py::classify_block` -- a real classifier on HTTP 403/429 status and challenge-page text markers (read in full, lines 209-241), independently confirmed **not** to read `research.heal_rejected`/`research.canary_failed` (selector-drift signals D-59 explicitly rejected as a block-rate proxy). Honestly caveated in-code: `CHALLENGE_MARKERS` is `[ASSUMED]` because no live block page has ever been captured (no residential proxy purchased) -- this is a disclosed measurement gap in the marker vocabulary, not a fake signal. `_stale_credentials` (`_higgsfield_credential` + `_account_tokens`) was deliberately narrowed from a literal "`expires_at` in the past" predicate to "unrecoverable state" (absent/unreadable/no-refresh-token for Higgsfield; past a 168h grace period for TikTok accounts) -- read and judged: this is the correct engineering call, not a weakening, because the literal predicate would have paged every day on a healthy machine (Higgsfield's 24h token renews silently on use) and would have made a real page indistinguishable from noise. It still fires on genuinely unrecoverable staleness, which is what "stale token" means in an alerting context |

**Score:** 4/5 criteria fully VERIFIED, 1 PARTIAL (criterion 3 -- mechanism proven, functional wiring named as a disclosed gap)

---

### Required Artifacts

| Artifact | Expected | Status | Details |
|---|---|---|---|
| `dashboard/routes/approvals.py` | Dashboard bulk-approve reaching the REQ-001 chokepoint | ✓ VERIFIED | Read in full; calls `resolve_pending_approval` only, no direct outbox/`publications` write |
| `ops/submit.py::resolve_pending_approval` / `_fingerprint` | Approve-what-was-shown, absence == mismatch | ✓ VERIFIED | Read in full, lines 1204-1454 |
| `publish/orchestrator.py::_finalize_decision` | One shared REQ-001 transaction for both approval origins | ✓ VERIFIED | Read in full, lines 375-438; both entry points reach it |
| `ops/reporting.py` | Real spend/performance queries, no static data | ✓ VERIFIED | Read in full |
| `dashboard/routes/performance.py` | Cold-start states rendered honestly | ✓ VERIFIED | Read in full |
| `ops/graduation.py` | REQ-028 state machine, both directions | ✓ VERIFIED | Read in full, lines 292-551 |
| `dashboard/templates/graduation_section.html` | WINDOWS #45/#46 disclosed on screen | ✓ VERIFIED | Read in full; conditional WARNING banner shown only when a channel is Unattended |
| `config/invariants.yaml::autonomy_graduation` | All three thresholds null, denied to agents | ✓ VERIFIED | Read directly; hook denial pre-dates this phase (REQ-008) |
| `ops/backup.py::verify_restore` | Content-based, not exit-status-based, verification | ✓ VERIFIED | Read in full, lines 1027-1140 |
| `db/client.py::assert_entry_is_not_production` | Real production-DSN guard | ✓ VERIFIED | Read in full, lines 193-258 |
| `ops/health.py::_block_rate` | A real scraper block-rate signal, not a selector-drift proxy | ✓ VERIFIED | Read in full; independently confirmed to read only `scrape.blocked`, not heal/canary events |
| `worker_scraper/browser.py::classify_block` | Real HTTP-status / challenge-marker classification | ✓ VERIFIED | Read in full, lines 209-241 |
| `dashboard/main.py::resolve_host` | Fail-closed Tailscale-only bind | ✓ VERIFIED | Read in full, lines 97-135 |

### Key Link Verification

| From | To | Via | Status | Details |
|---|---|---|---|---|
| `dashboard/routes/approvals.py::approve` | `publish/orchestrator.py::_finalize_decision` | `ops.submit.resolve_pending_approval` → `approve_and_begin_now` | ✓ WIRED | Traced through source, both hops read directly |
| `ops/submit.py::_publishable_variant` gate failure | `ops/graduation.py::demote` | `_demote_on_safety_gate_failure`, called from both `submit_variant` and `resolve_pending_approval` | ✓ WIRED | Both call sites confirmed at `ops/submit.py:974-976` and `:1444-1446` |
| `dashboard/routes/performance.py` | `ops/reporting.py` (DB) | Function call, connection passed in, not opened by the route | ✓ WIRED | `test_the_dashboard_opens_no_sql_of_its_own` (07-06) backs this structurally; source confirms no `execute` in the route |
| `ops/backup.py::verify_restore` | `db/client.py::connect_isolated` / `assert_entry_is_not_production` | Direct call | ✓ WIRED | Read in full |
| `worker_scraper/browser.py::classify_block` | `ops/health.py::_block_rate` | `on_blocked` sink → `research/scrape_ingest.py` writes `scrape.blocked` event orchestrator-side | ✓ WIRED | Confirmed the worker cannot call `log_event` directly (REQ-013 process boundary); the orchestrator-side write was read to exist in the summary and the event category (`BLOCK_EVENT_CATEGORY = "scrape.blocked"`) matches what `_block_rate` queries |
| `ops.submit._approval_states` | An `unattended` channel's publish path | **None** | ✗ NOT WIRED | This is the gap: filtering an unattended channel out of the queue is fail-closed but leaves no code path that auto-finalizes it. Disclosed by the project itself (WINDOWS #45), independently re-confirmed by reading `ops/submit.py` around line 1328 |

### Anti-Pattern Scan

No debt markers (`TBD`/`FIXME`/`XXX`) or unresolved `TODO`/`HACK`/`PLACEHOLDER` found in any of the
files read directly during this verification (`dashboard/routes/*.py`, `ops/graduation.py`,
`ops/reporting.py`, `ops/backup.py`, `ops/health.py`, `db/client.py`, `publish/orchestrator.py`,
`ops/submit.py`, `worker_scraper/browser.py`, `dashboard/main.py`). No hardcoded empty-data stub
patterns found in the reporting/performance/graduation query paths -- every value traced back to a
real SQL statement against a real table, not a static literal.

**One documentation-only discrepancy found, not a code gap:** `.planning/WINDOWS.md` entry **#2**
("Backups are written but never restore-tested... Phase 7 owns restore-and-verify") is still marked
`open` with no `resolved_at`, even though `ops/backup.py::verify_restore` (07-04) demonstrably closes
exactly what it describes -- independently confirmed by reading the function, not by trusting 07-04's
summary. This looks like a ledger bookkeeping miss (entry #2 predates the phase-specific #44/#45/#46
entries and was apparently not cross-referenced when 07-04 landed), not a functional gap. Flagged for
the ship step to close, not treated as a phase blocker.

### Requirements Coverage

| Requirement | Source Plan | Description | Status | Evidence |
|---|---|---|---|---|
| REQ-028 | 07-02 | Autonomy graduation criteria live in code, per-channel, unreachable by any agent | **Partial** (matches `REQUIREMENTS.md`'s own status, independently re-verified) | See criterion 3 above |

No orphaned requirements: REQ-028 is the phase's only mapped requirement and it appears in 07-02's
frontmatter.

### Behavioral Spot-Checks

Not run as live commands (full-suite execution was explicitly out of scope, and a background
blast-radius regression run was in progress at verification time). Instead, behavioral claims were
verified by **reading the assertion source directly** rather than trusting SUMMARY.md's reported pass
counts:

| Behavior | Verification method | Result |
|---|---|---|
| Fingerprint absence takes the same refusal branch as mismatch | Read `ops/submit.py:1413` directly | ✓ CONFIRMED -- `if not expected_fingerprint or expected_fingerprint != actual:` |
| Both approval origins reach one shared transaction | Read `tests/test_publish_idempotency.py:653-732` (the AST-walking test itself) plus the production functions it asserts over | ✓ CONFIRMED |
| Safety-gate failure demotes at both call sites | Read `ops/submit.py` around both `except VariantGateFailed:` blocks | ✓ CONFIRMED |
| `restore_verified` cannot flip true on a vacuous or wrong restore | Read `ops/backup.py:1071-1104` | ✓ CONFIRMED |
| Production-DSN guard compares resolved identity, not just raw text | Read `db/client.py:241-257` | ✓ CONFIRMED |
| Block-rate signal does not read selector-drift events | Read `ops/health.py:746-784` and grepped for `heal_rejected`/`canary_failed` in the same file (no match in `_block_rate`) | ✓ CONFIRMED |
| Test collection counts for the phase's key modules are non-zero | `pytest --collect-only -q` on `test_dashboard_approvals.py`, `test_dashboard_csrf.py`, `test_dashboard_graduation.py`, `test_backup_restore.py`, `test_health.py` | ✓ 121 tests collected (no DB access; safe alongside the background run) |

---

## Human Verification Required

### 1. Dashboard reachable and usable over Tailscale from a phone (Criterion 2)

**Test:** Open the dashboard's tailnet address on a phone; confirm the approval queue and
performance panels render and a control is tappable at the spec's 44px touch target.
**Expected:** Page renders correctly, controls are usable at phone scale.
**Why human:** Requires a second physical device on the tailnet; the bind-resolution and
data-rendering logic were verified in code, but nothing in this repo can prove the visual/touch
result from this machine.

### 2. Second NSSM service installs and survives reboot (D-56)

**Test:** Run `ops/install_service.ps1 -ServiceName MediaSystemDashboard -EntryModule dashboard.main`,
then reboot and confirm both services return.
**Expected:** Both `MediaSystemOrchestrator` and the dashboard service auto-start after reboot.
**Why human:** Changes machine service configuration; deliberately excluded from any autonomous run
per the phase's own operator-actions list.

### 3. A real graduation cycle on a live channel (REQ-028 / Criterion 3)

**Test:** Once the operator sets `autonomy_graduation` thresholds and a channel accumulates enough
cycles, confirm `evaluate_promotion` fires correctly against real data, and separately confirm
whatever wiring decision is made for unattended publishing (once built) actually skips the human
queue.
**Expected:** Promotion happens on real evidence; demotion already proven live-path-wired in code.
**Why human:** Needs real accumulated cycle history and an operator-set threshold that does not exist
today (all three keys are null); also depends on the not-yet-built wiring named in the gap above.

---

## Gaps Summary

Four of the five ROADMAP success criteria are fully met and independently re-verified against source,
not merely trusted from SUMMARY.md's narrative. The fifth (graduation, criterion 3) has a real,
correctly-built, test-proven state machine in both directions, with thresholds genuinely unreachable
by any agent -- but graduating a channel today has no functional effect on the publish path, because
nothing auto-finalizes an `unattended` channel's queue and nothing schedules the promotion sweep. This
is not a hidden defect: it is disclosed in `.planning/WINDOWS.md` (#45, #46), in `REQUIREMENTS.md`'s
own explicit refusal to check REQ-028's box, and on the Autonomy panel itself. This verification
independently confirmed all three disclosures are accurate by reading the underlying code rather than
taking the disclosure at face value.

The recommended path is a follow-up plan (07.x or folded into a later phase) that decides what an
`unattended` channel's submit path should actually do, and wires a scheduled `review_channel` sweep
behind the same operator-set thresholds -- both explicitly named as future work by 07-02 and 07-06,
not omitted by oversight.

One process-only finding, not a code gap: `.planning/WINDOWS.md` entry #2 (backup restore-and-verify)
should be marked `fixed` -- the code that closes it (`ops/backup.py::verify_restore`) was independently
verified to exist and work as described.

---

*Verified: 2026-09-08*
*Verifier: Claude (gsd-verifier)*
