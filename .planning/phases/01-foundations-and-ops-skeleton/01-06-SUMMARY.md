---
phase: 01-foundations-and-ops-skeleton
plan: 06
subsystem: ops
tags: [telegram, notifications, backup, health, nssm, windows-service, dpapi, keyring]
status: complete

requires:
  - "01-01: pipeline_runs/pipeline_stages/dead_letter, resume_run, fail_stage, the reaper, APScheduler wiring"
  - "01-03: cost_ledger and the spend guard's spend.refused event"
  - "01-04: connectors.ports.NotificationPort, FakeNotificationPort, write_ahead_intents"
provides:
  - "notify.telegram.TelegramNotifier — live NotificationPort over httpx, secrets from Credential Manager at call time"
  - "notify.build_notifier / NullNotifier — fail-closed composition-root factory with a MEDIA_LIVE_PAGING=0 test seam"
  - "orchestrator.state_machine.page_operator — paging that can never replace the exception it reports"
  - "ops.backup.run_backup / sweep_retention — COPY-based per-table CSV export, discovered table list, 14-day retention"
  - "ops.health.check_health — five silent-failure checks with a durable cursor and a per-finding page cooldown"
  - "ops/install_service.ps1 — NSSM install with ObjectName set to the operator account (D-25)"
  - "ops.verify_service_secret — the DPAPI canary, and the report that refuses to say PASS until a SERVICE run succeeds"
affects:
  - "Phase 2 (REQ-015): ops.health's intent.stale check is the stale-token detector, already built"
  - "Phase 7: request_approval / poll_updates / answer_callback_query / from_operator are the approval scaffolding"
  - "Phase 7: restore-and-verify consumes backups/*/manifest.json, which records restore_verified: false"

actuals:
  tokens: 40400
  tasks: 3
  commits: 3

tech-stack:
  added: []
  patterns:
    - "Composition-root injection of the NotificationPort; the state machine never imports a transport (D-10)"
    - "Fail-closed factories: a missing secret stops startup rather than degrading to 'notifications off'"
    - "Redacting logging.Filter on a third-party logger, to close a leak the library creates by default"
    - "Durable cursors and cooldowns stored as events, so a service restart does not replay every alert"
    - "Self-excluding liveness checks: a watchdog must not count its own heartbeat"
    - "Discovered-not-declared table lists, with an AST/text tripwire against reintroducing a hardcoded one"

key-files:
  created:
    - notify/__init__.py
    - notify/telegram.py
    - ops/__init__.py
    - ops/backup.py
    - ops/health.py
    - ops/install_service.ps1
    - ops/verify_service_secret.py
    - tests/test_paging.py
    - tests/test_backup.py
    - tests/test_health.py
    - tests/test_service_setup.py
  modified:
    - orchestrator/state_machine.py
    - orchestrator/main.py
    - orchestrator/scheduler.py
    - tests/conftest.py
    - tests/test_permission_discipline.py
    - tests/test_tracer_pipeline.py

decisions:
  - "build_notifier() fails closed. A missing Telegram secret stops the orchestrator starting rather than surfacing as the page that never arrived."
  - "NullNotifier.page() is a no-op but request_approval() RAISES — a dropped page loses information, a fabricated approval publishes something no human agreed to."
  - "A redacting filter on httpx's logger, not silencing it. httpx logs the token-bearing URL at INFO by default; silencing would also lose the diagnostics that make a paging failure debuggable."
  - "backup uses cron, not interval(hours=24). An interval counts from process start, so a service NSSM keeps restarting would never reach 24h and would silently never back up."
  - "The silent-stream health check excludes the health job's own events. Counting them would let the watchdog refresh the timestamp it is watching."
  - "Health findings are always returned and logged; only the PAGE is rate-limited (1h per finding). 144 identical pages a day gets the channel muted, which breaks the alert path for everything."
  - "ObjectName is set through nssm rather than Win32_Service.Change(), because nssm grants SeServiceLogonRight as a side effect. The script then verifies that right via secedit instead of assuming it."
  - "The canary writes its result to a FILE before the database, because the secret it probes IS the database credential — in the failure case there is nothing to report to."
  - "The canary records a truncated SHA-256 fingerprint, never the value, so the report can claim both contexts read THE SAME secret rather than merely 'something'."

patterns-established:
  - "Test seam by environment variable (MEDIA_LIVE_PAGING=0) set in conftest's child_env, so no subprocess test can ever page the operator's real phone"
  - "State an honest scope boundary in the test module docstring (what it CANNOT prove), so a green run is not mistaken for a stronger claim"

requirements-completed: [REQ-014]

coverage:
  - id: D1
    description: "A deliberately failed stage dead-letters, leaves the run resumable, and pages the operator exactly once with the run, stage and error category"
    requirement: REQ-014
    verification:
      - kind: integration
        ref: "tests/test_paging.py::test_a_failed_stage_dead_letters_stays_resumable_and_pages_exactly_once"
        status: pass
    human_judgment: false
  - id: D2
    description: "A spend.refused launch pages through the same path without dead-lettering the run"
    verification:
      - kind: integration
        ref: "tests/test_paging.py::test_a_spend_refused_launch_pages_through_the_same_path"
        status: pass
    human_judgment: false
  - id: D3
    description: "TelegramNotifier is a pure transport swap behind NotificationPort, formats sendMessage correctly, and never leaks the bot token into an exception or a log line"
    verification:
      - kind: unit
        ref: "tests/test_paging.py (17 transport-layer tests, httpx.MockTransport, no network)"
        status: pass
      - kind: manual_procedural
        ref: ".venv/Scripts/python.exe -m notify.telegram --test (executed once this session; delivered)"
        status: pass
    human_judgment: false
  - id: D4
    description: "A real page arrives on the operator's phone (ROADMAP crit 3's human-visible half)"
    verification:
      - kind: manual_procedural
        ref: ".venv/Scripts/python.exe -m notify.telegram --test"
        status: unknown
    human_judgment: true
    rationale: "The API returned 200 and the send is verified server-side, but 'it arrived on the phone' can only be confirmed by looking at the phone."
  - id: D5
    description: "run_backup exports every public table to timestamped CSV with row counts matching the database, plus a schema snapshot and a manifest; retention keeps 14 and touches nothing it did not create"
    verification:
      - kind: integration
        ref: "tests/test_backup.py (12 tests)"
        status: pass
      - kind: manual_procedural
        ref: ".venv/Scripts/python.exe -m ops.backup — 29 tables, 11 rows, manifest restore_verified=false"
        status: pass
    human_judgment: false
  - id: D6
    description: "check_health surfaces a stalled pipeline, a spend refusal, a silent event stream, an aged unresolved dead letter and a stale write-ahead intent; a healthy state produces zero pages"
    verification:
      - kind: integration
        ref: "tests/test_health.py (18 tests)"
        status: pass
    human_judgment: false
  - id: D7
    description: "Backup and health are registered on the scheduler with explicit stable ids"
    verification:
      - kind: unit
        ref: "tests/test_health.py::test_the_scheduler_registers_the_backup_and_health_jobs; tests/test_tracer_pipeline.py::test_scheduler_registers_the_tracer_trigger_and_the_reaper"
        status: pass
    human_judgment: false
  - id: D8
    description: "install_service.ps1 sets ObjectName to the operator account, both powercfg lines, both subagent env caps, the venv interpreter, AUTO_START and the restart policy; it refuses to run unelevated and exits 1"
    verification:
      - kind: unit
        ref: "tests/test_service_setup.py (13 content/behaviour tests, incl. a real unelevated execution of both invocation forms)"
        status: pass
    human_judgment: false
  - id: D9
    description: "The SERVICE context can read a keyring secret — the DPAPI/LocalSystem trap is closed before first deployment"
    verification:
      - kind: manual_procedural
        ref: "ops\\install_service.ps1 -VerifyOnly (elevated), then python -m ops.verify_service_secret --report"
        status: unknown
    human_judgment: true
    rationale: "Installing a Windows service requires elevation this executor does not have. The interactive half is automated and passing; the interactive half proves nothing about the service account, which is the entire point of the check. Not downgraded."

duration: 78min
completed: 2026-08-24
---

# Phase 1 Plan 06: Telegram paging, backup + health jobs, NSSM service wrapper — Summary

**The ops loop closes: a failed stage now dead-letters AND reaches the operator's phone, a daily COPY-based backup and a five-signal health watchdog run on the scheduler, and the NSSM installer bakes in the operator-account ObjectName that keeps DPAPI-scoped secrets visible to the service.**

## Performance

- **Duration:** ~78 min
- **Tasks:** 3/3
- **Commits:** 3 (`5635a3b`, `71feba2`, `3377c0a`)
- **Tests:** 421 → 491 (+70), all passing on an exclusive run

## Accomplishments

### Task 1 — Telegram paging wired to the dead-letter path (`5635a3b`)

`notify/telegram.py` implements the existing `NotificationPort` over raw httpx per RESEARCH §7:
`sendMessage` with HTML-escaped text, a 10s timeout, `raise_for_status`, truncation below Telegram's
4096-character limit, and the inline-keyboard / `getUpdates` / `answerCallbackQuery` scaffolding
Phase 7 will consume. Token and chat id are read from Windows Credential Manager at call time (D-22),
never cached, never accepted as constructor arguments.

`resume_run` now takes a `NotificationPort` defaulting to a no-op and pages on two events: a stage
body that raised (after the dead_letter row is written) and a `SpendCapExceeded` refusal (before
re-raising, control flow unchanged). `orchestrator/main.py` is the composition root that injects the
live adapter. The state machine imports no transport — asserted by AST, not by grep.

**Verified:** `tests/test_paging.py` — 23 tests, no network. Plus one real send:

```
$ .venv/Scripts/python.exe -m notify.telegram --test
INFO HTTP Request: POST https://api.telegram.org/bot<REDACTED>/sendMessage "HTTP/1.1 200 OK"
INFO telegram sendMessage ok (340 bytes sent)
Sent. Check the operator's Telegram chat.
```

### Task 2 — Backup and health on the scheduler (`71feba2`)

`ops/backup.py` exports one CSV per table via `COPY (SELECT * FROM ...) TO STDOUT` through the D-05
chokepoint, plus an `information_schema.columns` snapshot and a manifest. The table list is read from
`information_schema` at run time; a test fails on any table name appearing as a string literal in the
module. Retention keeps 14 snapshots and matches the timestamp directory format strictly.

`ops/health.py` runs five checks for the failures that are *silent*: a run stalled past 3× the
reaper's threshold, a tripped spend breaker, an event stream that stopped advancing, an aged
unresolved dead letter, and a write-ahead marker that never cleared.

**Verified:** `tests/test_backup.py` (12) + `tests/test_health.py` (18). Plus a real run:

```
$ .venv/Scripts/python.exe -m ops.backup
INFO backup 20260824T193111Z: 29 tables, 11 rows, 0 old snapshots removed
$ .venv/Scripts/python.exe -m ops.health --dry-run
Healthy: no findings.
```

### Task 3 — NSSM wrapper and the DPAPI canary (`3377c0a`)

`ops/install_service.ps1` is the RESEARCH §5 sequence, parameterised, with `-VerifyOnly` and
`-Uninstall` modes. `ops/verify_service_secret.py` reads a secret in whatever context it runs and
records `readable` / username / session / a truncated fingerprint — never the value.

**Verified:** `tests/test_service_setup.py` (17), PowerShell parse check, and both invocation forms
executed for real (they stop at the elevation guard):

```
$ .venv/Scripts/python.exe -m ops.verify_service_secret --report
when                  ctx        user              read   fingerprint
2026-08-24 19:38:26   interactive  dangh             True   c256f17a5869

NOT YET PROVEN: no service-context run has read the secret.
```

## Deviations from Plan

### Auto-fixed issues

**1. [Rule 2 — missing critical security control] httpx logs the bot token at INFO by default**

- **Found during:** Task 1, by `test_nothing_the_adapter_logs_contains_the_token_or_the_chat_id`
- **Issue:** Telegram's token is a URL path segment, and httpx logs every request line at INFO:
  `HTTP Request: POST https://api.telegram.org/bot<TOKEN>/sendMessage "HTTP/1.1 200 OK"`. Under NSSM
  that record goes straight into `logs\service.log`, so the bot token would sit in plaintext on disk
  after the first successful page. Threat T-01-22 arriving as a library default, not as a mistake.
- **Fix:** A redacting `logging.Filter` installed on the `httpx` logger at import of `notify.telegram`,
  matching Telegram's documented token shape so it needs no access to the secret. Silencing the logger
  was rejected — it would also lose the diagnostics that make a paging failure debuggable.
- **Confirmed working in production, not just in caplog:** the real `--test` send logged
  `bot<REDACTED>`.
- **Files:** `notify/telegram.py`. **Commit:** `5635a3b`

**2. [Rule 1 — bug] `install_service.ps1` returned exit 0 on a refused install**

- **Found during:** Task 3, by executing the script unelevated
- **Issue:** A top-level `throw` in PowerShell 5.1.26100 prints a red error and still exits 0. Anything
  wrapping this script would read a refused install as a successful one.
- **Fix:** A `Fail` helper that prints and `exit 1`; all four preconditions use it. Regression test
  `test_preconditions_exit_nonzero_rather_than_throwing`.
- **Files:** `ops/install_service.ps1`. **Commit:** `3377c0a`

**3. [Rule 1 — bug] `powershell.exe -File install_service.ps1` died during parameter binding**

- **Found during:** Task 3, same execution
- **Issue:** `$MyInvocation.MyCommand.Path` is null inside a `param()` default under `-File`, so
  `Split-Path` failed *during parameter binding* — before any of the script's own error handling
  existed — with an opaque `ParameterArgumentValidationErrorNullNotAllowed`. `-File` is the most
  natural way for an operator to run it.
- **Fix:** `$RepoRoot` defaults to `""` and is resolved in the body from `$PSScriptRoot`. Regression
  tests `test_the_repo_root_is_not_resolved_during_parameter_binding` and
  `test_both_invocation_forms_refuse_cleanly_when_not_elevated`.
- **Files:** `ops/install_service.ps1`. **Commit:** `3377c0a`

**4. [Rule 3 — blocking] `log_event(..., **finding.detail)` collided on `kind`**

- **Found during:** Task 2. The `intent.stale` finding's detail carries its own `kind`, colliding with
  the event's `kind` and raising `TypeError` *from inside the failure-reporting path* — the health
  check would have crashed on precisely the condition it was reporting.
- **Fix:** detail is nested rather than splatted. **Files:** `ops/health.py`. **Commit:** `71feba2`

### Deliberate deviations from the plan text

**A. Health checks 4 and 5 were added.** The plan named three conditions (stall, spend refusal, silent
stop); the orchestrator's brief also asked for "a stale token". Phase 1 has no tokens — REQ-015 is
Phase 2 and no credential table exists — so inventing a token check would have produced a check with
nothing to check. Instead: `dead_letter.unresolved` (a failure that was paged once and then sat there;
the original page can be missed) and `intent.stale` (D-13's "detected on restart" clause, with
something actually doing the detecting). `intent.stale` **is** the stale-token check, arriving early:
D-12 says REQ-015's rotation shares this one write-ahead primitive, so an abandoned rotation will
surface here in Phase 2 with no second mechanism built.

**B. Page rate-limiting was added.** Not in the plan. The health job runs every 10 minutes, so a
day-long stall would send 144 identical pages, and the rational operator response is to mute the
channel — disabling the alert path for everything, including the next real failure. Findings are still
returned and logged on every run; only the page is suppressed, for an hour per distinct finding.

**C. Files touched beyond `files_modified`.** `tests/conftest.py` (the `MEDIA_LIVE_PAGING=0` seam —
without it a subprocess test would page the operator's real phone on every suite run),
`tests/test_permission_discipline.py` (added `notify` to `PRODUCTION_PACKAGES`; a new production
package not on that list is silently exempt from every tripwire),
`tests/test_tracer_pipeline.py` (the scheduler test asserts exact job-id equality and two ids were
added), and a new `ops/__init__.py`.

**D. `python -m notify.telegram --test` was executed once against the real API.** Deliberate and
disclosed: one message, sent manually, never from a test.

## Known Stubs

| Item | File | Why |
|---|---|---|
| `request_approval`, `poll_updates`, `answer_callback_query`, `from_operator` are unconsumed | `notify/telegram.py` | Phase 1 ships the alert path only (D-21, D-28). They exist so Phase 7 inherits a proven request shape and so the fake and the live adapter encode `callback_data` identically — both asserted by `test_request_approval_builds_the_inline_keyboard_shape_the_fake_records`. `from_operator` is the T-01-23 control a future consumer must call. Phase 7 resolves. |
| Backups are written but never restore-tested | `ops/backup.py` | CONTEXT "Deferred Ideas" and ROADMAP put restore-and-verify in Phase 7. Every manifest carries `restore_verified: false` as a literal field so a future reader cannot mistake "a backup exists" for "a backup works". |

## Threat Flags

None. No new network endpoint, auth path or trust boundary beyond the three already in the plan's
threat model. T-01-22 was found to be **wider than the register recorded** (the token leaked via
httpx's own logger, not only via interpolation into page text) and the mitigation was widened to match.

## Verification

Plan's verification command:

```
$ .venv/Scripts/python.exe -m pytest tests/test_paging.py tests/test_backup.py \
      tests/test_health.py tests/test_service_setup.py -x -q
70 passed in 42.74s
```

Full suite including `-m slow` (exclusive run):

```
$ .venv/Scripts/python.exe -m pytest -q
491 passed in 122.87s (0:02:02)
```

Baseline before this plan was 421. No pre-existing test was weakened; the two modified assertions
(`test_scheduler_registers_...`, `PRODUCTION_PACKAGES`) were both **tightened or widened**, never
relaxed.

### Mutation tests

Each load-bearing assertion was broken deliberately and confirmed to fail, then restored:

| Mutation | Test that caught it |
|---|---|
| Removed `install_token_log_filter()` | `test_nothing_the_adapter_logs_contains_the_token_or_the_chat_id` FAILED |
| `raise TelegramError(str(exc)) from exc` (no scrub, chained) | `test_a_failed_send_raises_without_the_token_in_the_message` FAILED |
| Dropped `WHERE category NOT LIKE 'health.%'` | `test_the_health_jobs_own_events_cannot_mask_a_silent_stream` FAILED |
| Removed the `nssm set ... ObjectName` line | `test_the_service_account_is_set_and_is_not_local_system` FAILED |

## What Could NOT Be Verified

**The SERVICE-context secret read — the entire point of Task 3.** Installing a Windows service requires
elevation this executor does not have. The interactive half is automated and passing, and it is
explicitly *not* being reported as the thing it is not: `--report` exits 1 and prints
`NOT YET PROVEN` until a service-context run has succeeded, and `tests/test_service_setup.py`'s module
docstring states what the file cannot prove. This was not downgraded to an interactive assertion.

**Live Telegram delivery to the phone.** The API returned 200 and the send is server-side confirmed,
but "it arrived" needs a human looking at the device.

## Operator Actions Required

1. **Confirm the test page arrived** on the operator's phone (sent 2026-08-24 ~19:2x UTC, subject
   "media-system: test page"). Re-send any time with
   `.venv\Scripts\python.exe -m notify.telegram --test`.

2. **Run the service canary, elevated — do this before the full install:**
   ```powershell
   # Elevated PowerShell, from the repo root
   .\ops\install_service.ps1 -VerifyOnly
   ```
   It prompts for the Windows password for `.\dangh`, installs the service pointed at the canary, runs
   it once, restores the orchestrator, and prints the report. It must end with
   `PASS: a SERVICE-context run read the secret.` If it does not, **stop** — that is the failure this
   check exists to catch before deployment.

3. **Then the full install:**
   ```powershell
   .\ops\install_service.ps1
   .\ops\install_service.ps1 -Uninstall   # if you need to back out
   C:\nssm\nssm-2.24\win64\nssm.exe start MediaSystemOrchestrator
   ```
   This also applies `powercfg /change standby-timeout-ac 0` and `hibernate-timeout-ac 0` (Brief §B4).

4. **Reboot once** and confirm the service comes back up (`Get-Service MediaSystemOrchestrator`).

## What I Would Change in the Plan

1. **The plan's health-check list was one short.** It named three conditions but the phase's own
   `write_ahead_intents` table (built in 01-04) is a monotonic marker with nothing watching it — the
   exact shape CONTEXT's "Specific Ideas" asks for. It should have been named in the plan rather than
   discovered during execution.

2. **The plan says nothing about alert rate-limiting**, and a 10-minute watchdog without it is an
   alert-fatigue generator. Any plan that schedules a recurring pager should specify the suppression
   policy, because "how often does this fire" is a design decision, not an implementation detail.

3. **`user_setup` for NSSM says "place nssm.exe on PATH".** D-27 already superseded this. The plan
   should have been regenerated rather than leaving a contradiction the executor has to be briefed
   around.

4. **The threat model under-specified T-01-22.** It said "never logged or interpolated into page text",
   which reads as an instruction about *this module's* log calls. The actual leak was a third-party
   library's default. A threat register entry for a secret-in-URL API should name the transport
   library's logging as a surface.

5. **`files_modified` omitted `tests/conftest.py`.** Any plan that makes a notification channel live
   needs to say, in the plan, how the test suite is prevented from using it.

## Self-Check: PASSED

All created files exist on disk:

```
FOUND: notify/__init__.py         FOUND: ops/backup.py
FOUND: notify/telegram.py         FOUND: ops/health.py
FOUND: ops/__init__.py            FOUND: ops/install_service.ps1
FOUND: ops/verify_service_secret.py
FOUND: tests/test_paging.py       FOUND: tests/test_backup.py
FOUND: tests/test_health.py       FOUND: tests/test_service_setup.py
```

All commits exist: `5635a3b`, `71feba2`, `3377c0a`.
