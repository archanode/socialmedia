---
phase: 02-publish-path
plan: 02
subsystem: auth
tags: [tiktok, oauth, token-rotation, outbox, dpapi, httpx, req-015]

# Dependency graph
requires:
  - phase: 01-foundations-and-ops-skeleton
    provides: "db/outbox.py write-ahead intent primitive (kind='token_refresh'), db/client.py D-05 chokepoint + log_event, ops/secrets.py machine-scoped DPAPI store, notify/ build_notifier + NotificationPort, connectors/fakes/fake_notification.py, accounts/write_ahead_intents schema"
  - phase: 02-publish-path
    provides: "ops/store_secret.py KNOWN carries tiktok_client_key / tiktok_client_secret (plan 02-01)"
provides:
  - "connectors/tiktok_oauth.py — TokenLifecycle: transactional TikTok refresh rotation over db/outbox kind='token_refresh', with recover() detection+escalation and a REQ-015 pre-flight"
  - "connectors/tiktok_oauth.live_transport — the drop-in for the mock's transport (D-10); swapping mock for live is a transport change and nothing else"
  - "connectors/tiktok_oauth CLI — authorize / rotate / status / verify-persisted; plan 02-06's live gate consumes verify-persisted"
  - "tests/test_tiktok_oauth.py — REQ-015's mock-provable half against the production module, mutation-verified"
affects: [02-06 live two-rotation proof, 02-07 operator setup, REQ-032 audit track / the eventual direct `api` adapter]

actuals:
  tokens: 19684
  tasks: 2
  commits: 2

# Tech tracking
tech-stack:
  added: []
  patterns:
    - "Two-record persistence: a fingerprint of what the transport issued, written before the credential blob, so `verify-persisted` compares independent records rather than restating one"
    - "One injectable clock owns both the persisted absolute expiry and the pre-flight comparison — no cross-machine now() drift, and the skew boundary becomes exactly testable"
    - "Store injectable whose PRODUCTION DEFAULT is the real DPAPI store, with a test that proves the default (an injected-dict suite alone cannot catch a missing default)"

key-files:
  created:
    - connectors/tiktok_oauth.py
    - tests/test_tiktok_oauth.py
  modified: []

key-decisions:
  - "Expiry is computed in Python from the injectable clock and bound as a parameter, not with SQL now(): the stored instant and every later pre-flight comparison then come from ONE clock"
  - "A fingerprint of the last-issued refresh token is written BEFORE the credential blob, so a persist that never landed is a detectable mismatch rather than silence"
  - "No urllib at all — httpx.QueryParams does the consent-URL encoding and the docs-mandated percent-decoding, leaving exactly one HTTP stack in the module"
  - "No httpx redacting log filter here (unlike notify/telegram.py): TikTok's secrets ride in a form-encoded BODY and httpx logs only the request line — a reasoned absence, recorded so it does not read as an oversight"
  - "The track's accounts/channel/asset rows are bootstrapped by the `authorize` verb only, under the slug direct-oauth-track, so a typo'd --credential-ref cannot silently create a second account and rotate the wrong one"
  - "recover() leaves the marker in place when it escalates: the state stays DETECTED until a human resolves it"

patterns-established:
  - "Detection is durable before it is loud: the escalation event is written to `events` first, then the page is attempted — a pager that is down cannot erase the fact that the system knew"
  - "Source-level assertion for an ordering only a crash can distinguish (credential write before clear_intent), following plan 02-01's same-transaction precedent"
  - "Mock records what it ISSUED, not only what changed, so 'the persisted token is the last issued one' is assertable rather than approximated by 'something rotated'"

requirements-completed: [REQ-015]

coverage:
  - id: D1
    description: "Refresh rotation exercised twice against the mock transport leaves the persisted refresh token equal to the LAST one the transport issued (ROADMAP success criterion 4, mock half)"
    requirement: REQ-015
    verification:
      - kind: integration
        ref: "tests/test_tiktok_oauth.py#test_two_rotations_persist_last_issued_token"
        status: pass
    human_judgment: false
  - id: D2
    description: "A crash injected between 'refresh succeeded' and 'token persisted' leaves a DETECTED state on restart that escalates — durable event, operator page, marker retained — never a silent one"
    requirement: REQ-015
    verification:
      - kind: integration
        ref: "tests/test_tiktok_oauth.py#test_crash_between_refresh_and_persist_is_detected_and_escalates"
        status: pass
    human_judgment: false
  - id: D3
    description: "preflight() refreshes when now + 300s skew >= expiry: a token expiring exactly at the boundary refreshes, one second outside it does not"
    requirement: REQ-015
    verification:
      - kind: integration
        ref: "tests/test_tiktok_oauth.py#test_preflight_skew_boundary[300-True]"
        status: pass
      - kind: integration
        ref: "tests/test_tiktok_oauth.py#test_preflight_skew_boundary[301-False]"
        status: pass
    human_judgment: false
  - id: D4
    description: "A refresh response returning the SAME refresh token as the one spent persists cleanly through the identical code path (the optimistic self-heal case)"
    requirement: REQ-015
    verification:
      - kind: integration
        ref: "tests/test_tiktok_oauth.py#test_same_token_response_self_heals_through_identical_path"
        status: pass
    human_judgment: false
  - id: D5
    description: "A refresh response missing access_token or refresh_token is treated as failure: the marker stays and nothing partial is persisted"
    requirement: REQ-015
    verification:
      - kind: integration
        ref: "tests/test_tiktok_oauth.py#test_missing_fields_in_response_leaves_marker[access_token]"
        status: pass
      - kind: integration
        ref: "tests/test_tiktok_oauth.py#test_missing_fields_in_response_leaves_marker[refresh_token]"
        status: pass
    human_judgment: false
  - id: D6
    description: "New credentials are written BEFORE clear_intent; no code path can clear the marker with unpersisted tokens"
    requirement: REQ-015
    verification:
      - kind: unit
        ref: "tests/test_tiktok_oauth.py#test_credentials_are_written_before_clear_intent"
        status: pass
      - kind: integration
        ref: "tests/test_tiktok_oauth.py#test_crash_inside_the_clear_transaction_self_heals"
        status: pass
    human_judgment: false
  - id: D7
    description: "Expiry is computed once at persist time from expires_in into an absolute TIMESTAMPTZ in accounts.token_expires_at — no repeated now() drift"
    requirement: REQ-015
    verification:
      - kind: integration
        ref: "tests/test_tiktok_oauth.py#test_expiry_computed_once_absolute"
        status: pass
    human_judgment: false
  - id: D8
    description: "recover() run twice on the same marker resolves once and is a no-op the second time"
    requirement: REQ-015
    verification:
      - kind: integration
        ref: "tests/test_tiktok_oauth.py#test_recover_twice_is_noop_second_time"
        status: pass
    human_judgment: false
  - id: D9
    description: "A second refresh attempt while a token_refresh marker is pending raises AlreadyInFlight — the same refresh token is never spent twice concurrently"
    requirement: REQ-015
    verification:
      - kind: integration
        ref: "tests/test_tiktok_oauth.py#test_concurrent_refresh_raises_already_in_flight"
        status: pass
    human_judgment: false
  - id: D10
    description: "A TokenLifecycle built with no store argument reads and writes through ops.secrets (the D-22 production default), and a pre-flight that cannot obtain a fresh token aborts and pages before any platform call"
    requirement: REQ-015
    verification:
      - kind: integration
        ref: "tests/test_tiktok_oauth.py#test_default_store_is_machine_scoped_secrets"
        status: pass
      - kind: integration
        ref: "tests/test_tiktok_oauth.py#test_preflight_failure_pages_before_platform_call"
        status: pass
    human_judgment: false
  - id: D11
    description: "live_transport treats a 200 carrying a non-empty `error` as a failure, names the documented TikTok error code, and leaks no secret into the message; a good body passes through untouched"
    verification:
      - kind: unit
        ref: "tests/test_tiktok_oauth.py#test_a_200_carrying_an_error_field_is_a_failure"
        status: pass
      - kind: unit
        ref: "tests/test_tiktok_oauth.py#test_a_successful_live_transport_returns_the_parsed_payload"
        status: pass
    human_judgment: false
  - id: D12
    description: "The CLI exposes authorize / rotate / status / verify-persisted against the LIVE endpoint, and no verb prints a token value"
    verification:
      - kind: manual_procedural
        ref: ".venv/Scripts/python.exe -m connectors.tiktok_oauth --help  (all four verbs listed)"
        status: pass
    human_judgment: true
    rationale: "Only `--help` and the module import are exercisable without credentials. Every live verb is blocked on a TikTok developer app that does not exist yet; plan 02-06 is where a human drives authorize/rotate/verify-persisted against the real endpoint, and that is the first moment the CLI's argv surface, the consent round trip and the state check actually run."

# Metrics
duration: 28 min
completed: 2026-08-27
status: complete
---

# Phase 2 Plan 02: TikTok direct-OAuth token lifecycle Summary

**SPIKE-002's `live_tiktok.py` + `token_store.py` are now production `connectors/tiktok_oauth.py`: rotation is transactional over `db/outbox.py` with `kind='token_refresh'`, a crash in the dangerous window is proven to leave a DETECTED, paged, marker-retaining state rather than a silent one, and every claim is mutation-verified against the production module — not a test-local rebuild of it.**

## Performance

- **Duration:** 28 min
- **Started:** 2026-08-27T16:13:00Z
- **Completed:** 2026-08-27T16:41:00Z
- **Tasks:** 2
- **Files modified:** 2 (2 created, 0 modified)

## Accomplishments

- **REQ-015's portable half is proven, and proven against the shipped code.** `tests/test_outbox.py`'s `TokenRefreshFlow` was always careful to say it is a *fixture* demonstrating the primitive is sufficient — not shipped code. This plan closes that gap: `TokenLifecycle` is the real thing, and all sixteen tests drive it. The three-step shape (`begin_intent` committed → POST with no transaction open → credential write → `clear_intent` atomic with the accounts update) survived the port intact.
- **The dangerous window is detected, durably, and loudly — in that order.** `recover()` writes a `token_refresh.escalated` event *before* it attempts the page, because a pager that is down must not be able to erase the fact that the system knew. The marker is deliberately **not** dropped on the escalation path: the state stays detected until a human re-authorizes. The test asserts all three (event, page, retained marker), not merely that an exception was raised.
- **`verify-persisted` compares two independent records.** The fingerprint of the refresh token the transport last issued is written *before* the credential blob. A rotation whose persist never landed therefore shows up as a mismatch, rather than as a system that looks healthy right up until the next refresh fails. This is what plan 02-06's live gate consumes.
- **One clock, not two.** The analog (`TokenRefreshFlow._apply_result`) used SQL `now() + make_interval(...)`, which means the stored expiry comes from Supabase's clock while the pre-flight comparison comes from this machine's. The port resolves `expires_in` to an absolute instant in Python, from the object's single injectable clock, and binds it as a parameter — so `now + skew >= expiry` compares two readings of the same clock, and the boundary case became exactly assertable instead of approximately.
- **The two Phase-2 TikTok tracks have no import edge between them.** Nothing in `connectors/tiktok_oauth.py` imports from `publish/`, and nothing in `publish/` imports from it. 02-RESEARCH names "threading a TikTok token through the Zernio adapter just in case" as an anti-pattern; the absence of the edge is what keeps that structural rather than remembered.

## Task Commits

1. **Task 1: Port live_tiktok.py + token_store.py to connectors/tiktok_oauth.py** — `a9925bd` (feat)
2. **Task 2: Mock-based rotation and crash-detection test suite** — `6645a41` (test)

## Files Created/Modified

- `connectors/tiktok_oauth.py` — `TokenLifecycle` (`seed` / `refresh` / `recover` / `preflight` / `status` / `verify_persisted`), `live_transport` and `exchange_code` over httpx with `notify/telegram.py`'s scrubbing discipline, the `[V]` endpoint constants carried over byte-identically with provenance, the `[V]` TikTok error vocabulary (`invalid_param`, **singular**), and the four-verb operator CLI.
- `tests/test_tiktok_oauth.py` — 16 test functions / 18 cases: the ten the plan names, plus the fail-safe-ordering crash test, the source-level ordering assertion, the endpoint-provenance guard, the `live_transport` error-contract pair with its negative control, and the `verify-persisted` failure case.

## Decisions Made

1. **Expiry is computed in Python and bound as a parameter, not with SQL `now()`.** The analog used `now() + make_interval(secs => %s)`. Over a networked Postgres that puts the stored expiry on Supabase's clock and the pre-flight comparison on this machine's, so a boundary test can only ever assert "within a second or so" and a real skew between the two clocks silently widens or narrows the refresh window. One injectable clock owns both.
2. **The last-issued fingerprint is written before the credential blob.** `verify-persisted` needs two records that can disagree. Writing the fingerprint from the transport response and the blob from the persist gives it that; writing both in one step would make the comparison restate itself. Fingerprints are truncated SHA-256 (the Phase 1 session-id precedent), so the CLI, the logs and plan 02-06's SUMMARY can all record *equality* without recording a *credential*.
3. **No `urllib`, anywhere.** The plan's acceptance criterion is literal and the reason is good: two URL-handling stacks in one module is two places for an encoding bug to live. `httpx.QueryParams` builds the consent URL and does the percent-decoding TikTok's docs call for — with `+` protected first, so it matches `unquote` rather than form decoding and a literal `+` in a code stays a `+`.
4. **No httpx redacting log filter here, and that is deliberate.** `notify/telegram.py` needs one because Telegram's token is a URL *path segment* that httpx logs at INFO. TikTok's client key, client secret and refresh token all ride in a form-encoded request *body*, and httpx logs only the request line. Recorded in the module docstring as a reasoned absence, with the telegram filter named as the template if a future call site ever does put a secret in a URL.
5. **`recover()` leaves the marker when it escalates.** Clearing it would convert "a human must re-authorize" into "nothing to see here" on the next startup. The repair path clears it; the escalation path does not.
6. **The track's DB rows are bootstrapped only by `authorize`.** `accounts.token_expires_at` needs an `accounts.id`, which needs a channel and an asset, and the asset roster does not exist yet. `authorize` creates them idempotently under the slug `direct-oauth-track` with a name that says it is not a brand asset. `rotate` and `status` never create anything — lazy creation there would let a typo'd `--credential-ref` silently make a second account and rotate the wrong one.
7. **`INIT_URL`, `STATUS_URL` and `CREATOR_INFO_URL` are carried but uncalled.** The plan's artifact list requires them and their `[V]` provenance is worth preserving in one place; the publish surface they describe belongs to the REQ-032 `api` endgame, which is explicitly deferred. Per D-33's spirit this module has no like/follow/comment/DM code and never will.

## Deviations from Plan

None — plan executed as written. The four items below are additions the plan's own must-have truths imply but did not enumerate as tasks; none changes the plan's scope or its acceptance criteria.

- **`test_crash_inside_the_clear_transaction_self_heals`** (extra test). Without it the plan's required mutation ("persist after `clear_intent`") would not have turned any *runtime* test red — the crash-detection test's window is earlier. This test is the runtime half of the ordering claim, and it is the one that went red under mutation 1.
- **`test_credentials_are_written_before_clear_intent`** (extra test, source-level). The happy path is byte-identical under both orderings; only a crash distinguishes them, and only in one direction. Plan 02-01 set the precedent for asserting such claims at the source.
- **`test_endpoint_constants_match_the_spike_transcription`** (extra test). The endpoints are `[V]` only because SPIKE-002 fetched and transcribed them. That tag survives the hop to production only if the values did, and a permanent comparison is cheaper than trusting a one-time copy.
- **`test_a_200_carrying_an_error_field_is_a_failure`** and its negative control (extra tests). The plan requires `live_transport` to treat a 200-with-`error` as failure and to recognise the documented codes; nothing in the ten named tests would have exercised it, and an error path with no test is a claim.

## Mutation Verification

Per the project's mutation-verified discipline — a regression test that has never failed is a guess. Each bug was reintroduced one at a time, the suite run, and the source restored from a scratchpad copy afterwards (`grep -c MUTATION` returns 0 and `git diff` is empty on the restored file).

| # | Mutation | Tests that turned red |
|---|----------|----------------------|
| 1 | Persist AFTER `clear_intent` (the plan's named mutation) | `test_credentials_are_written_before_clear_intent`, `test_crash_inside_the_clear_transaction_self_heals` |
| 2 | Detect without escalating (drop the `_escalate` call, keep the raise) | `test_crash_between_refresh_and_persist_is_detected_and_escalates` |
| 3 | Pre-flight comparison `>=` → `>` (the boundary off by one second) | `test_preflight_skew_boundary[300-True]` |
| 4 | Trust the token response unvalidated | `test_missing_fields_in_response_leaves_marker[access_token]`, `[refresh_token]` |

Mutation 4 is worth noting beyond its red mark: with `access_token` missing, the unvalidated path wrote the fingerprint and then raised `KeyError` inside `_write_credentials` — a genuinely partial persist, which is precisely the state truth #5 forbids.

## Verification Results

| Check | Result |
|---|---|
| `python -c "from connectors.tiktok_oauth import TokenLifecycle, live_transport, main"` | OK |
| `pytest tests/test_tiktok_oauth.py -x -q` | 18 passed |
| `pytest tests/test_tiktok_oauth.py tests/test_outbox.py -x -q` (plan verification) | 35 passed |
| `pytest -q` (full suite) | **571 passed**, 0 failed (baseline 553) |
| `pytest tests/test_permission_discipline.py tests/test_paging.py -q` | 45 passed (the new module is scanned by construction — `connectors` is already in `PRODUCTION_PACKAGES`) |
| Endpoint constants vs the spike | all six byte-identical (`AUTHORIZE_URL`, `TOKEN_URL`, `CREATOR_INFO_URL`, `INIT_URL`, `STATUS_URL`, `SCOPES`) |
| `python -m connectors.tiktok_oauth --help` | lists `authorize`, `rotate`, `status`, `verify-persisted` |
| No `import urllib`, no environment read for credentials | confirmed — the only occurrences of either word are docstring prose explaining the absence (the AST-over-grep principle `tests/test_permission_discipline.py` documents) |

## Known Stubs

None. Two things that could be mistaken for stubs, stated so they are not:

| Thing | Why it is not a stub |
|---|---|
| `INIT_URL` / `STATUS_URL` / `CREATOR_INFO_URL` have no caller | Required by the plan's artifact list and carried for their `[V]` provenance. The publish surface they describe is the REQ-032 `api` endgame, deliberately deferred (D-29). |
| Every live CLI verb is unexercised | Blocked on a TikTok developer app that does not exist (operator dependency, RESOLVED-as-open in RESEARCH Open Question 1). Plan 02-06 is the live proof and needs no code change to run. |

## Issues Encountered

- **The `state` parameter cannot always be checked.** T-02-11 wants the authorization round trip verified. The `/callback` page displays `state` under "All parameters received", so `authorize` accepts the full redirect URL and verifies it, and refuses on mismatch. But an operator who pastes only the bare `code` — which is what the page's Copy button gives — leaves nothing to compare. That path prints a loud warning naming what was *not* checked rather than implying a check that did not run. Recorded here because a warning is genuinely weaker than a refusal, and the choice was to keep the operator unblocked at a step that is already interactive and human-observed.

## Threat Flags

None. Every boundary this plan crosses is in its own register: T-02-09 (rotation crash window) is closed by the marker + store-before-clear ordering + `recover()` escalation, proven by mutations 1 and 2; T-02-04 (token in exception or log text) by scrubbed exceptions raised `from None`, asserted by `test_a_200_carrying_an_error_field_is_a_failure`, plus the reasoned no-filter finding above; T-02-11 (code interception) by the HTTPS-only static redirect and the state check, with the caveat in Issues Encountered. No new package was installed (T-02-SC): the module is httpx + stdlib + existing deps.

## User Setup Required

None to make this plan's tests pass — everything here runs against mocks.

**Operator dependency for plan 02-06 only** (already captured in that plan's `user_setup`): a TikTok developer app registered with redirect URI `https://media-agency-ops.vercel.app/callback` and scopes `user.info.basic,video.publish,video.upload`, then `python -m ops.store_secret tiktok_client_key` / `tiktok_client_secret`. Both names were registered in `KNOWN` by plan 02-01 and are still unset. The walkthrough is `.planning/spikes/002-tiktok-round-trip/CHECKLIST-human-steps.md`, still entirely unchecked.

## Next Phase Readiness

**Ready for 02-06, which needs no code change from this plan.** Its Task 2 chain — `rotate && rotate && verify-persisted` — runs against the module as shipped, and its checkpoint verification (`status` showing a persisted token and no pending marker) is implemented.

Notes for whoever runs it:

- **REQ-015 stays Pending in REQUIREMENTS.md, correctly.** The shared-ID gate blocked it because plan 02-06 also declares it and has no SUMMARY yet. The mock half is done; the live half is the whole point of 02-06.
- **Record what TikTok actually does, do not assume it.** Rotation is documented only as "may be different" and predecessor invalidation is undocumented — both `[M]`. The `rotate` verb prints fingerprints and a `rotated: True/False` verdict per call precisely so 02-06's SUMMARY can record an observation. Do not write "the refresh token rotates" unless both rotations showed it.
- **`verify-persisted` is the gate, and it can fail for two different reasons.** Its output distinguishes them (fingerprint mismatch vs. pending marker); report which.
- **Nothing in the Zernio publish path waits on any of this,** and nothing here waits on the Zernio path. That independence is the RESEARCH Open Question 1 resolution and should stay true.

## Self-Check: PASSED

Both created files exist on disk (`connectors/tiktok_oauth.py`, `tests/test_tiktok_oauth.py`) and both task commits are present in git history (`a9925bd`, `6645a41`). Every task `<acceptance_criteria>` and both plan-level `<verification>` commands were re-run after the mutation restore; results are in the Verification Results table above.

---
*Phase: 02-publish-path*
*Completed: 2026-08-27*
