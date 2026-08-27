---
phase: 02-publish-path
plan: 01
subsystem: publishing
tags: [publish, idempotency, outbox, telegram-approval, zernio, ai-disclosure, req-001, req-002]

# Dependency graph
requires:
  - phase: 01-foundations-and-ops-skeleton
    provides: "db/outbox.py write-ahead intent primitive, db/client.py D-05 chokepoint + log_event, connectors/ports.py PublisherPort, tools/hooks/gates.py register_gated_tool, notify/ NotificationPort + build_notifier, connectors/fakes/base.py failure-injection base, publications/approvals/content_items schema (migration 002)"
provides:
  - "publish/guard.py — D-41's single REQ-001 + REQ-002 gate, called unconditionally before any platform call; Phase 5's PreToolUse hook delegates here"
  - "publish/orchestrator.py — approve_and_begin (D-39 same-transaction approval + intents) and publish_item (D-40 independent per-channel loop with D-14 probe-before-retry recovery)"
  - "connectors/ports.AccountStatusUnavailable — the typed recorded-absence signal shared by fake, live client (02-04) and orchestrator"
  - "ops/submit.py — D-38 CLI entry point; run_submit() with every external edge injectable"
  - "connectors/fakes/fake_zernio.FakeZernioPublisher — contract-grounded Zernio fake, registered in the FAKES matrix"
  - "tests/test_publish_idempotency.py — REQ-001 crash battery incl. ROADMAP success criterion 2, mutation-verified"
  - "ops/store_secret.py KNOWN — all five Phase-2 secret names registered"
affects: [02-03 payload builders, 02-04 live Zernio client, 02-06 tiktok oauth, 02-07 operator setup, 02-08 upload step + production wiring, 05 agent publish tool]

actuals:
  tokens: 31000
  tasks: 3
  commits: 3

# Tech tracking
tech-stack:
  added: []
  patterns:
    - "Guard-before-side-effect: one function holding both invariants, refusal logged before the raise, fail-closed by exception inheritance"
    - "Typed recorded-absence (AccountStatusUnavailable) instead of a silent skip or a hard failure"
    - "Probe-before-retry recovery owned by the caller of the outbox kind (D-14), with NeedsOperator when no probe exists"
    - "Injectable edges on the real entry point (conn, notifier, adapter_for, upload) so tests drive production code with no test-only branch"

key-files:
  created:
    - publish/__init__.py
    - publish/guard.py
    - publish/orchestrator.py
    - ops/submit.py
    - connectors/fakes/fake_zernio.py
    - tests/test_publish_idempotency.py
  modified:
    - connectors/ports.py
    - connectors/fakes/__init__.py
    - ops/store_secret.py
    - tests/test_fakes.py
    - tests/test_permission_discipline.py
    - tests/test_paging.py

key-decisions:
  - "Recovery (probe + record) runs BEFORE the creator_info pre-flight: recording a post the platform already holds makes no new post, so a transient pre-flight outage must not block it"
  - "The recovery probe is an OPTIONAL adapter capability (published_post_id), not a widening of PublisherPort; an adapter without it gets NeedsOperator rather than a blind retry"
  - "A guard refusal writes no publications row at all — the publish.refused event is the record; nothing was attempted, so there is nothing to record as failed"
  - "publish/guard.py owns the platform->disclosure-field mapping; the fake keeps an independent transcribed copy for its boundary re-check, and a test compares the two"
  - "The Zernio fake reports the account-status recorded absence BEFORE applying fail_mode — no request is made to a nonexistent endpoint, so no transport failure is possible"
  - "ops/submit.py imports `notify`, never `notify.telegram`, using build_notifier() — whose null fallback raises on request_approval rather than fabricating a yes"
  - "publish/ added to the AST tripwire package lists in test_permission_discipline.py and test_paging.py so the new package is covered by construction (the WR-07 shape)"

patterns-established:
  - "Fail-closed by inheritance: PlatformUnknown < DisclosureNotSet < PublishRefused, so `except DisclosureNotSet` also refuses the case the guard cannot prove"
  - "Ambiguous-failure modelling in fakes: landed_despite_failure makes 'the timeout landed' testable instead of assuming failures have no side effects"
  - "Source-level assertion for claims runtime cannot distinguish (the approvals decision and every begin_intent inside ONE conn.transaction())"

requirements-completed: [REQ-001, REQ-002]

coverage:
  - id: D1
    description: "One hand-written item publishes end to end to one Instagram channel through the real CLI-backed path (submit -> Telegram approval -> guard -> upload -> adapter -> publications row) against the fake transport"
    requirement: REQ-001
    verification:
      - kind: integration
        ref: "tests/test_publish_idempotency.py#test_single_channel_publish_end_to_end"
        status: pass
    human_judgment: false
  - id: D2
    description: "The approval decision row and every per-channel begin_intent marker land in ONE committed transaction (D-39, REQ-001 same-transaction wording)"
    requirement: REQ-001
    verification:
      - kind: unit
        ref: "tests/test_publish_idempotency.py#test_the_approval_decision_and_every_intent_share_one_transaction"
        status: pass
    human_judgment: false
  - id: D3
    description: "A crash between the platform call and the local record replays to exactly one platform post per channel (ROADMAP success criterion 2)"
    requirement: REQ-001
    verification:
      - kind: integration
        ref: "tests/test_publish_idempotency.py#test_crash_between_platform_call_and_record_replays_to_exactly_one_post"
        status: pass
      - kind: integration
        ref: "tests/test_publish_idempotency.py#test_crash_after_marker_before_platform_call_retries_cleanly"
        status: pass
      - kind: integration
        ref: "tests/test_publish_idempotency.py#test_a_timeout_that_actually_landed_is_not_double_posted"
        status: pass
    human_judgment: false
  - id: D4
    description: "A published (content_item_id, channel_id) pair is refused before any platform call; a failed row permits exactly one retry of that channel only (D-40)"
    requirement: REQ-001
    verification:
      - kind: integration
        ref: "tests/test_publish_idempotency.py#test_published_row_refuses_republish_but_failed_row_permits_retry"
        status: pass
      - kind: integration
        ref: "tests/test_publish_idempotency.py#test_crash_mid_fanout_retries_only_failed_channels"
        status: pass
    human_judgment: false
  - id: D5
    description: "idempotency_key is the byte-identical deterministic derivation f'{content_item_id}:{channel_id}', and a duplicate raises on the UNIQUE constraint"
    requirement: REQ-001
    verification:
      - kind: unit
        ref: "tests/test_publish_idempotency.py#test_idempotency_key_is_deterministic"
        status: pass
      - kind: integration
        ref: "tests/test_publish_idempotency.py#test_duplicate_idempotency_key_raises"
        status: pass
      - kind: integration
        ref: "tests/test_publish_idempotency.py#test_second_begin_intent_for_same_channel_raises_already_in_flight"
        status: pass
    human_judgment: false
  - id: D6
    description: "Disclosure refusal is unconditional and side-effect free: absent and present-but-false refuse identically, an empty post_info refuses, and a refusal produces no upload, no platform call, no marker and no publications row (REQ-002)"
    requirement: REQ-002
    verification:
      - kind: integration
        ref: "tests/test_publish_idempotency.py#test_rejects_missing_and_false_disclosure_identically"
        status: pass
      - kind: integration
        ref: "tests/test_publish_idempotency.py#test_empty_post_info_refused"
        status: pass
      - kind: integration
        ref: "tests/test_publish_idempotency.py#test_refusal_produces_zero_side_effects"
        status: pass
      - kind: integration
        ref: "tests/test_publish_idempotency.py#test_an_unknown_platform_refuses_closed"
        status: pass
    human_judgment: false
  - id: D7
    description: "creator_info() pre-flight runs per channel under the platform-conditional contract: AccountStatusUnavailable is a logged graceful skip that lets the publish proceed; any other creator_info error fails that channel closed"
    requirement: REQ-002
    verification:
      - kind: integration
        ref: "tests/test_publish_idempotency.py#test_account_status_unavailable_is_logged_graceful_skip"
        status: pass
      - kind: integration
        ref: "tests/test_publish_idempotency.py#test_creator_info_other_error_fails_closed"
        status: pass
    human_judgment: false
  - id: D8
    description: "Telegram approval callbacks from any chat other than the operator's are ignored and logged; the item stays unpublished (T-01-23 / T-02-08)"
    requirement: REQ-001
    verification:
      - kind: integration
        ref: "tests/test_publish_idempotency.py#test_a_spoofed_chat_approval_is_ignored"
        status: pass
    human_judgment: false
  - id: D9
    description: "publish/guard.py registers the concrete tool name publish_content_item with the REQ-010 gate at import (D-41, WR-07)"
    verification:
      - kind: unit
        ref: "tests/test_publish_idempotency.py#test_the_publish_tool_name_is_registered_with_the_gate_at_import"
        status: pass
    human_judgment: false
  - id: D10
    description: "FakeZernioPublisher is exported from connectors.fakes and passes the full fake x fail-mode matrix, including partial_write and placeholder-announcement discipline"
    verification:
      - kind: unit
        ref: "tests/test_fakes.py#test_every_fake_in_the_package_is_in_the_matrix"
        status: pass
      - kind: unit
        ref: "tests/test_fakes.py#test_every_fake_honours_every_fail_mode"
        status: pass
    human_judgment: false
  - id: D11
    description: "All five Phase-2 secret names are registered in ops/store_secret.py KNOWN with descriptions in the existing style (D-22)"
    verification:
      - kind: other
        ref: "python -c \"from ops.store_secret import KNOWN; assert not {'supabase_url','supabase_service_key','zernio_api_key','tiktok_client_key','tiktok_client_secret'} - set(KNOWN)\""
        status: pass
    human_judgment: false
  - id: D12
    description: "The submit CLI is the real entry point: both `python ops/submit.py` and `python -m ops.submit` construct the real connection and real notifier, then exit with a typed message naming plan 02-08 rather than publishing through incomplete production wiring"
    verification:
      - kind: manual_procedural
        ref: "MEDIA_LIVE_PAGING=0 .venv/Scripts/python.exe ops/submit.py --asset X --file pyproject.toml --kind image --caption hi --channels @x  (exit 2, message names 02-08); same via -m ops.submit"
        status: pass
    human_judgment: true
    rationale: "The exit path was exercised by hand this session and behaved as designed, but no automated test drives the CLI's argv surface. A human should re-run it after plan 02-08 flips production_defaults() from raising to returning, because that is the moment this command starts making real posts."

# Metrics
duration: 32 min
completed: 2026-08-27
status: complete
---

# Phase 2 Plan 01: Publish-path tracer Summary

**One hand-written item travels submit → Telegram approval → the D-41 guard → upload → Zernio adapter → `publications` row end to end, and a crash anywhere in that path replays to exactly one platform post — proven by a mutation-verified crash battery, not by absence of exceptions.**

## Performance

- **Duration:** 32 min
- **Started:** 2026-08-27T15:35:35Z
- **Completed:** 2026-08-27T16:08:07Z
- **Tasks:** 3
- **Files modified:** 12 (6 created, 6 modified)

## Accomplishments

- **REQ-001 is now structural on the real path.** `publish/guard.py` refuses a second publish for an already-`published` `(content_item_id, channel_id)` pair *before* any platform call, the `UNIQUE idempotency_key` index closes the TOCTOU window the pre-check cannot, and the write-ahead marker is committed before the side effect so a crash leaves the state known-uncertain rather than silently wrong. The crash battery proves the consequence that matters: **exactly one platform post**, counted from the fake's own record of what it was asked to do.
- **REQ-002 is unconditional and side-effect free.** Absent, `False`, `None`, `0` and `"true"` all refuse identically; an unknown platform refuses *closed* (`PlatformUnknown` subclasses `DisclosureNotSet`, the `spend_guard` fail-closed-by-inheritance trick); and the refusal happens before the upload, so a refused payload never reaches the world-readable bucket.
- **D-41 resolved in code.** One function holds both invariants, `ops/submit.py` calls it unconditionally, and `register_gated_tool("publish_content_item")` runs at import so REQ-010's deny-all covers Phase 2's concrete tool name — verified in a pristine subprocess, because a sibling test resets the registry mid-session.
- **The recorded absence is typed rather than papered over.** Zernio documents no account-status endpoint for Instagram or Facebook. `AccountStatusUnavailable` makes that a third outcome the caller can distinguish: logged graceful skip (publish proceeds), versus any other pre-flight error (channel fails closed). The tracer's happy path exercises the skip on every run rather than leaving it to a branch test.
- **D-40 fan-out independence proven.** A crash mid-fan-out leaves siblings published, the failed channel retryable, and the retry touches only that channel — the successful ones are refused by the guard before any platform call.

## Task Commits

1. **Task 1: End-to-end submit → approve → guard → publish → record** — `7ada896` (feat)
2. **Task 2: Secret-store registry entries (D-22)** — `48618d9` (chore)
3. **Task 3: Crash-injection idempotency proofs** — `1cb70e4` (test)

## Files Created/Modified

- `publish/guard.py` — D-41's single REQ-001 + REQ-002 gate. Exception family with machine-readable `reason`, refusal logged as `publish.refused` before the raise (the `db/spend_guard.py` shape), deterministic key derivation, gate registration at import.
- `publish/orchestrator.py` — `approve_and_begin` (approval decision + every `begin_intent` in one transaction) and `publish_item` (per-channel loop, typed pre-flight contract, D-14 probe-before-retry recovery, `crash_at` seams).
- `connectors/ports.py` — `AccountStatusUnavailable(PlatformError)`, defined once and shared by fake, orchestrator and the 02-04 live client.
- `connectors/fakes/fake_zernio.py` — contract-grounded Zernio fake. Cited field names, `PLACEHOLDER` everywhere the envelope was not transcribed, `error_status = None` rather than an invented status, `published_post_id()` probe, `landed_despite_failure` knob.
- `connectors/fakes/__init__.py` — export the new fake (the FAKES matrix test fails otherwise).
- `ops/submit.py` — D-38 CLI. `run_submit()` with injectable conn/notifier/adapter factory/upload; `build_post_info()` with no door to unset disclosure; `production_defaults()` raising a typed error naming plan 02-08.
- `ops/store_secret.py` — five Phase-2 secret names registered with operational warnings in the description, matching the existing style.
- `tests/test_publish_idempotency.py` — 22 tests: tracer e2e, spoofed-chat negative, pre-flight contract pair, guard edges, source-level same-transaction assertion, and the crash battery.
- `tests/test_fakes.py` — Zernio fake registered in `FAKES`; added to the placeholder-announcement parametrization.
- `tests/test_permission_discipline.py`, `tests/test_paging.py` — `publish/` added to the AST tripwire package lists.

## Decisions Made

1. **Recovery runs before the pre-flight.** Recording a post the platform already holds makes no new post, and `creator_info` is mandatory before a *direct post*, not before a bookkeeping write. Running the pre-flight first let a transient outage block the record of a post that already existed — the database contradicting the world for the length of someone else's incident, which is precisely the state REQ-001 exists to prevent. Found by a failing test, not by review.
2. **The recovery probe is an optional adapter capability, not a port widening.** `published_post_id(content_item_id, channel_id)` is looked up with `getattr`; an adapter without it gets `NeedsOperator`, the marker is left, and nothing is retried. This keeps `PublisherPort` untouched (02-RESEARCH names widening it as an anti-pattern) and makes the honest outcome — "we cannot find out" — a first-class result rather than a guess. **Forward obligation for plan 02-04:** whether Zernio exposes a lookup by our own external reference is unresolved; if it does not, the live client must NOT implement this method, and the recovery path will page instead of retrying.
3. **A guard refusal writes no `publications` row.** Nothing was attempted, so a `failed` row would claim an attempt that never happened. The `publish.refused` event is the forensic record.
4. **The disclosure field mapping is deliberately duplicated** — `publish/guard.py` owns it for the enforcement path, `fake_zernio.py` keeps an independently transcribed copy for its boundary re-check (the `fake_tiktok.py` precedent: the check that survives a caller who skipped the guard). `test_the_fake_and_the_guard_name_the_same_disclosure_field` pays for the duplication by catching drift.
5. **Only `instagram` is in the guard's mapping.** TikTok's `video_made_with_ai` is cited but its photo-post applicability is unconfirmed (Must Verify #2) and Facebook has no confirmed disclosure field at all (Open Question 2). An unknown platform refuses closed. Adding either now would be laundering an unresolved question into a hard-coded rule.
6. **Three instagram channels, not three platforms, in the fan-out test.** The guard only knows Instagram this plan, so a facebook/tiktok channel would refuse with `platform_unknown` and the test would prove the wrong thing.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Pre-flight ran before recovery, blocking the record of a post that already existed**
- **Found during:** Task 3 (`test_a_timeout_that_actually_landed_is_not_double_posted` failed)
- **Issue:** `_publish_one_channel` called `creator_info()` before checking for a pending intent. When the transport was still failing, the channel failed closed and the already-landed post could never be recorded — the database would keep contradicting the platform for as long as the outage lasted.
- **Fix:** Moved the marker check and probe ahead of the pre-flight; the pre-flight now runs only on the path that will actually make a post.
- **Files modified:** `publish/orchestrator.py`
- **Verification:** `test_a_timeout_that_actually_landed_is_not_double_posted`, `test_crash_between_platform_call_and_record_replays_to_exactly_one_post`
- **Committed in:** `1cb70e4`

**2. [Rule 2 - Missing Critical] A failing recovery probe crashed the whole fan-out**
- **Found during:** Task 3 (review of the restructured recovery path)
- **Issue:** `_probe_published` only handled `NeedsOperator`; any other exception (the probe is itself a platform call) propagated out of `publish_item`, abandoning every later channel.
- **Fix:** A failed probe fails that channel closed and keeps the marker — "we could not find out" is not "it did not happen".
- **Files modified:** `publish/orchestrator.py`
- **Verification:** `test_crash_mid_fanout_retries_only_failed_channels` (per-channel isolation), full suite
- **Committed in:** `1cb70e4`

**3. [Rule 1 - Bug] The Zernio fake let `fail_mode` raise from an endpoint that does not exist**
- **Found during:** Task 3 (`test_crash_mid_fanout_retries_only_failed_channels` failed — channel 2's `publish` was never reached)
- **Issue:** `creator_info` applied `_fail_if_configured()` before the recorded-absence branch, so an Instagram instance with any raising `fail_mode` "timed out" against a URL that is never requested. It also meant no fail-mode instance could reach `publish` through the orchestrator, quietly making the publish-path failure tests untestable.
- **Fix:** The recorded absence is reported first; `_fail_if_configured()` applies only to TikTok, whose endpoint exists.
- **Files modified:** `connectors/fakes/fake_zernio.py`
- **Verification:** full `FAKES` matrix (111 → 133 tests in `test_fakes.py` + battery)
- **Committed in:** `1cb70e4`

**4. [Rule 3 - Blocking] `ops/submit.py` violated the D-10 transport tripwire**
- **Found during:** Task 1 (full-suite run — `test_no_module_outside_the_notify_package_imports_the_telegram_transport` failed)
- **Issue:** The plan says main() wires "the real Telegram notifier", which read naturally as `from notify.telegram import TelegramNotifier`. An existing AST tripwire forbids importing the transport outside `notify/` — the moment something does, swapping the adapter stops being "a transport change and nothing else".
- **Fix:** Use `from notify import build_notifier` (the composition root's fail-closed factory). Better than the literal reading: its `NullNotifier` fallback *raises* on `request_approval` rather than fabricating an approval no human gave.
- **Files modified:** `ops/submit.py`
- **Verification:** `tests/test_paging.py` green; CLI exercised by hand both invocation styles
- **Committed in:** `7ada896`

**5. [Rule 2 - Missing Critical] The new `publish/` package escaped every AST tripwire**
- **Found during:** Task 1
- **Issue:** `PRODUCTION_PACKAGES` in `tests/test_permission_discipline.py` and the package list in `tests/test_paging.py` are inclusion lists. A package added later is silently uncovered — the D-05 connection chokepoint, the permission-mode scan, the continuity scan and the transport tripwire would all have stopped short of `publish/`. This is the WR-07 failure shape (guards keyed to today's names) applied to the scans themselves.
- **Fix:** Added `publish` to both lists, and added `publish/guard.py`, `publish/orchestrator.py` and `ops/submit.py` to the explicit expected-scanned set that guards `production_files()` against silently returning nothing.
- **Files modified:** `tests/test_permission_discipline.py`, `tests/test_paging.py`
- **Verification:** both modules green with the new package in scope
- **Committed in:** `7ada896`

**6. [Rule 2 - Missing Critical] The ambiguous-failure case had no fake to express it**
- **Found during:** Task 1 (design of the crash seams)
- **Issue:** With the base fake, a raising `fail_mode` never lands — modelling a world where failures have no side effects, which is the exact false assumption `connectors/fakes/base.py` names and the one that makes idempotency tests decorative. REQ-001's hardest case ("the timeout landed and the caller was told nothing") was untestable.
- **Fix:** Added the `landed_despite_failure` constructor knob (default `False`, so the common 4xx case still genuinely did not land) plus `test_a_timeout_that_actually_landed_is_not_double_posted`.
- **Files modified:** `connectors/fakes/fake_zernio.py`, `tests/test_publish_idempotency.py`
- **Verification:** the new test; mutation 1 confirms it fails when the probe result is ignored
- **Committed in:** `7ada896`, `1cb70e4`

**7. [Rule 2 - Missing Critical] Nothing proved the guard and the fake name the same disclosure field**
- **Found during:** Task 1
- **Issue:** The boundary re-check in the fake is deliberately independent of the guard's mapping (the `fake_tiktok.py` precedent). Drift between the two would mean a payload that passes one and fails the other, and neither file's tests would notice.
- **Fix:** `test_the_fake_and_the_guard_name_the_same_disclosure_field`.
- **Files modified:** `tests/test_publish_idempotency.py`
- **Committed in:** `7ada896`

---

**Total deviations:** 7 auto-fixed (3 bugs, 3 missing-critical, 1 blocking).
**Impact on plan:** No scope creep. Three were real correctness bugs surfaced by the plan's own tests; three closed structural gaps the plan's must-haves imply but did not enumerate; one was a tripwire the plan's literal wording would have violated. Every plan task, acceptance criterion and verification command is satisfied as written.

## Mutation Verification

Per the project's mutation-verified discipline (a regression test that has never failed is a guess), each crash/invariant test was confirmed to FAIL with its bug reintroduced, then pass without it. Mutations applied one at a time, source restored from a scratchpad copy afterwards (`grep -c MUTATION` returns 0 on both files):

| # | Mutation | Tests that turned red |
|---|----------|----------------------|
| 1 | `publish/orchestrator.py`: ignore the probe result, always re-attempt (the plan's own suggested mutation) | `test_crash_between_platform_call_and_record_replays_to_exactly_one_post`, `test_a_timeout_that_actually_landed_is_not_double_posted` |
| 2 | `publish/guard.py`: remove the REQ-001 already-published refusal | `test_published_row_refuses_republish_but_failed_row_permits_retry`, `test_crash_mid_fanout_retries_only_failed_channels` |
| 3 | `publish/guard.py`: remove the REQ-002 disclosure refusal | `test_rejects_missing_and_false_disclosure_identically`, `test_empty_post_info_refused`, `test_refusal_produces_zero_side_effects` |
| 4 | `publish/orchestrator.py`: remove the T-01-23 `from_operator` gate | `test_a_spoofed_chat_approval_is_ignored` |

## Verification Results

| Check | Result |
|---|---|
| `pytest tests/test_publish_idempotency.py tests/test_fakes.py -x -q` | 133 passed |
| `pytest -q` (full suite) | **553 passed**, 0 failed (baseline 546) |
| `git grep -n "register_gated_tool" publish/guard.py` | 2 hits (import + module-level call) |
| `python -c "from ops.store_secret import KNOWN; ..."` (five names) | OK |
| `python ops/submit.py ...` and `python -m ops.submit ...` | exit 2, typed message naming plan 02-08 |

## Known Stubs

Both are **intentional and named in the plan**, with the resolving plan identified. Neither blocks this plan's goal — the tracer path is proven end to end through the injectable seams.

| Stub | File | Why it is intentional | Resolved by |
|---|---|---|---|
| `production_defaults()` raises `ProductionWiringIncomplete` instead of returning the real `(adapter_for, upload)` pair | `ops/submit.py` | The plan requires main() to exit typed rather than publish through half-connected wiring. `ZernioPublisher` does not exist yet and neither does `publish/upload.py`. A placeholder default that "worked" would produce a successful submit for a post that never existed. | plan 02-08 (wires both defaults); plan 02-04 (the adapter itself) |
| `PLACEHOLDER` markers in the Zernio fake's response envelopes, and `error_status = None` | `connectors/fakes/fake_zernio.py` | Zernio's publish and error envelopes were not found in the docs fetched 2026-08-27 (RESEARCH Open Question 7). D-08 forbids inventing a shape nobody has observed; `tests/test_fakes.py` asserts the placeholders announce themselves. | plan 02-03 (grounds the full contract) |

## Issues Encountered

- **`reset_gated_tools()` silently un-registers Phase 2's publish tool for the rest of a pytest session.** `tests/test_invariants_guard.py` calls it in a `finally`, and it runs before `test_publish_idempotency.py` alphabetically, so an in-process assertion on the registration would have been quietly false rather than red. Worked around by proving the import-time effect in a subprocess. Not a production defect (nothing calls `reset_gated_tools()` outside tests), but worth knowing before someone writes an in-process gate assertion elsewhere. Recorded in `.planning/WINDOWS.md`.

## Threat Flags

None. Every trust boundary this plan crosses is in the plan's own threat register (T-02-01 outbox + UNIQUE key + guard, T-02-02 id-present check, T-02-08 `from_operator` gate), and each has a test above. No new network endpoint, auth path, file-access pattern or schema change was introduced — the `publications`, `approvals`, `content_items` and `content_variants` tables were already migrated in Phase 1.

## User Setup Required

None for this plan's code. **Note for plans 02-06/02-07:** four of the five newly registered secrets are unset (`supabase_url`, `zernio_api_key`, `tiktok_client_key`, `tiktok_client_secret`). They are registered now precisely so `python -m ops.store_secret <name>` is runnable when those plans ask for them; nothing in this plan reads any of them.

## Next Phase Readiness

**Ready.** The tracer proves the architecture the rest of Phase 2 expands into:

- **02-03 (payload builders)** inherits `build_post_info`'s contract and must resolve Facebook's disclosure field (Open Question 2) and TikTok photo-post applicability (Must Verify #2) before either platform can be added to `DISCLOSURE_FIELDS` — an unknown platform currently refuses closed, which is the correct holding state.
- **02-04 (live Zernio client)** imports `AccountStatusUnavailable` from `connectors/ports.py` and must decide whether to implement `published_post_id()`. **If Zernio exposes no lookup by our own external reference, do not fake one** — the recovery path pages, and that is the honest outcome.
- **02-08 (upload + production wiring)** flips `production_defaults()` from raising to returning; the injectable seams are already in place and exercised.
- **Phase 5's `PreToolUse` hook** delegates to `enforce_publish_invariants` and the concrete tool name is already gated.

**Not blocked, but unproven against reality:** every assertion here is against a fake transport. The phase's own success criterion 1 needs real accounts on a real brand, and the asset roster does not exist yet (CONTEXT "Specifics"). D-32's visibility probe likewise remains the only thing that can settle the `[M]` audited-client premise.

## Self-Check: PASSED

All six created files exist on disk (`publish/__init__.py`, `publish/guard.py`,
`publish/orchestrator.py`, `ops/submit.py`, `connectors/fakes/fake_zernio.py`,
`tests/test_publish_idempotency.py`) and all four commits are present in the git history
(`7ada896`, `48618d9`, `1cb70e4`, `92c76f6`). Every plan-level `<verification>` command and every
task `<acceptance_criteria>` was re-run and passed; results are in the Verification Results table
above.

---
*Phase: 02-publish-path*
*Completed: 2026-08-27*
