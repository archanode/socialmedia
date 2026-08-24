---
phase: 01-foundations-and-ops-skeleton
plan: 04
subsystem: infra
tags: [postgres, psycopg, outbox, write-ahead-intent, protocols, fakes, tiktok, crash-injection]

requires:
  - phase: 01-01
    provides: "db/client.py (D-05 chokepoint, log_event), db/migrate.py, migrations 001/002, tests/conftest.py fixtures"
provides:
  - "write_ahead_intents table + db/outbox.py — the ONE write-ahead intent primitive REQ-001 (kind='publish') and REQ-015 (kind='token_refresh') both consume (D-12)"
  - "Crash-window contract proven on Postgres against all ten SPIKE-002 scenarios, with a genuine second database session as the 'restart'"
  - "connectors/ports.py — PublisherPort, GenerationPort, ResearchPort, NotificationPort as runtime_checkable Protocols"
  - "Four failure-injectable fake adapters, TikTok's grounded in the SPIKE-002 transcriptions, everything untranscribed marked PLACEHOLDER"
  - "get_tiktok_publisher(adapter='api'|'bridge'|'browser') — the D-11 triple kept open"
affects: [02-publishing, 03-token-lifecycle, 01-06-alerting, phase-2-composition-root]

actuals:
  tokens: 24237
  tasks: 3
  commits: 3

tech-stack:
  added: []
  patterns:
    - "Write-ahead intent: UNIQUE (kind, intent_key) as simultaneous durability marker and mutex"
    - "Crash injection as an explicit test-only callable parameter (carried over from token_store.py's crash_at)"
    - "Failure behaviour as a CONSTRUCTOR argument on every fake, never hardcoded"
    - "Parametrized fake x fail-mode matrix with a guard-on-the-guard against unregistered fakes"
    - "PLACEHOLDER markers in response payloads for shapes no primary source has been transcribed for"

key-files:
  created:
    - db/migrations/003_write_ahead_intents.sql
    - db/outbox.py
    - tests/test_outbox.py
    - connectors/ports.py
    - connectors/fakes/base.py
    - connectors/fakes/fake_tiktok.py
    - connectors/fakes/fake_generation.py
    - connectors/fakes/fake_research.py
    - connectors/fakes/fake_notification.py
    - tests/test_fakes.py
  modified:
    - tests/conftest.py
    - tests/test_permission_discipline.py

key-decisions:
  - "UNIQUE constraint, not advisory lock and not SELECT ... FOR UPDATE: both lock forms are released on disconnect, i.e. at exactly the moment the marker must survive"
  - "BEGIN IMMEDIATE translates to nothing extra on Postgres — MVCC never had SQLite's deferred-lock-upgrade hazard; plain READ COMMITTED + the unique index is the complete port"
  - "No recover() in db/outbox.py — probing semantics are per-kind and belong to the owning adapter (D-14). The test file builds one to prove the primitive is sufficient for it"
  - "clear_intent raises IntentNotFound and rolls back the caller's result writes when the marker is missing or belongs to another attempt (added beyond plan; prevents silent double-apply)"
  - "Fakes are reachable only via connectors.fakes.*; connectors/__init__.py exports ports only, so a leak into a production path is visible in the import line (T-01-16)"
  - "Untranscribed API shapes carry a literal PLACEHOLDER marker in the payload rather than plausible invented values"

patterns-established:
  - "Restart-at-session-level: hold the crashed connection, check out a second one, assert backend_pid differs — the Postgres analog of the spike's reopen()"
  - "Mutation-check the load-bearing assertion: break the implementation, confirm the specific test fails, restore"

requirements-completed: [REQ-014]

coverage:
  - id: D1
    description: "Generalized write-ahead intent primitive (begin_intent / clear_intent / pending_intents / AlreadyInFlight) keyed by kind+intent_key, shared by REQ-001 and REQ-015"
    requirement: REQ-014
    verification:
      - kind: integration
        ref: "tests/test_outbox.py (17 tests, real Supabase Session Pooler)"
        status: pass
      - kind: integration
        ref: "tests/test_outbox.py#test_kinds_are_independent_namespaces"
        status: pass
    human_judgment: false
  - id: D2
    description: "A crash between the side effect and the result-persist leaves a committed marker that is DETECTED on restart and escalated, never silent (D-13, D-14)"
    requirement: REQ-014
    verification:
      - kind: integration
        ref: "tests/test_outbox.py#test_s4_crash_after_the_post_is_detected_and_escalated_not_silent"
        status: pass
      - kind: integration
        ref: "tests/test_outbox.py#test_s3_crash_before_the_post_is_harmless_but_still_visible"
        status: pass
      - kind: integration
        ref: "tests/test_outbox.py#test_s9_an_ambiguous_network_failure_leaves_the_marker_for_startup"
        status: pass
    human_judgment: false
  - id: D3
    description: "Result-persist and marker-clear are ONE transaction; the side effect runs outside any open transaction"
    requirement: REQ-014
    verification:
      - kind: integration
        ref: "tests/test_outbox.py#test_s6_crash_inside_the_clear_transaction_leaves_no_partial_write"
        status: pass
      - kind: integration
        ref: "tests/test_outbox.py#test_clear_refuses_a_stale_attempt_and_rolls_back_the_result_write"
        status: pass
    human_judgment: false
  - id: D4
    description: "Concurrent second attempt for the same (kind, intent_key) is structurally refused by the unique index"
    verification:
      - kind: integration
        ref: "tests/test_outbox.py#test_s7_a_second_attempt_cannot_start_while_one_is_in_flight"
        status: pass
      - kind: integration
        ref: "tests/test_outbox.py#test_s7b_the_refusal_is_the_unique_index_not_a_prior_read"
        status: pass
    human_judgment: false
  - id: D5
    description: "Four ports as runtime_checkable Protocols with signature-level conformance, plus four fakes whose failure behaviour is a constructor argument"
    verification:
      - kind: unit
        ref: "tests/test_fakes.py#test_each_fake_satisfies_its_port"
        status: pass
      - kind: unit
        ref: "tests/test_fakes.py#test_conformance_is_more_than_method_names"
        status: pass
    human_judgment: false
  - id: D6
    description: "Every fake honours every fail mode — 4 fakes x 5 modes, generated from the FailMode Literal"
    verification:
      - kind: unit
        ref: "tests/test_fakes.py#test_every_fake_honours_every_fail_mode (20 parametrizations)"
        status: pass
      - kind: unit
        ref: "tests/test_fakes.py#test_every_fake_in_the_package_is_in_the_matrix"
        status: pass
    human_judgment: false
  - id: D7
    description: "TikTok fake grounded in the SPIKE-002 transcriptions; creator_info enforced as a mandatory pre-publish step; adapter triple api|bridge|browser kept open"
    verification:
      - kind: unit
        ref: "tests/test_fakes.py#test_creator_info_offers_the_transcribed_privacy_level_enum"
        status: pass
      - kind: unit
        ref: "tests/test_fakes.py#test_publish_refuses_before_the_mandatory_creator_info_query"
        status: pass
      - kind: unit
        ref: "tests/test_fakes.py#test_all_three_adapter_labels_return_a_fake"
        status: pass
    human_judgment: false
  - id: D8
    description: "Placeholder-vs-pinned discipline for shapes no primary source has been transcribed for (generation, research, the creator_info body, TikTok's error object)"
    verification:
      - kind: unit
        ref: "tests/test_fakes.py#test_untranscribed_shapes_announce_themselves_as_placeholders"
        status: pass
    human_judgment: true
    rationale: "A test can assert the PLACEHOLDER marker is present, but only a human reading the files against the SPIKE-002 README can confirm that everything NOT marked placeholder was genuinely copied rather than recalled. That judgement is the whole of D-08 and it is not automatable."

duration: 27min
completed: 2026-08-24
status: complete
---

# Phase 1 Plan 04: Write-Ahead Outbox Primitive and Connector Ports Summary

**SPIKE-002's token-store crash discipline, generalized to one `write_ahead_intents` table on Postgres and re-proven under all ten of the spike's scenarios, plus a connector boundary whose four fakes can each be made to fail four different ways on demand.**

## Performance

- **Duration:** ~27 min
- **Started:** 2026-08-24T18:05Z (approximate — the required reading preceded the first commit)
- **Completed:** 2026-08-24T18:32Z
- **Tasks:** 3 of 3
- **Files created:** 10 · **Files modified:** 2

## Accomplishments

- **One primitive, not two.** `write_ahead_intents(kind, intent_key)` plus `db/outbox.py` is the shared write-ahead intent that REQ-001 will use with `kind='publish'` and REQ-015 with `kind='token_refresh'` (D-12). The `UNIQUE (kind, intent_key)` constraint does both jobs the spike's `refresh_inflight` PRIMARY KEY did — durable crash marker and concurrency mutex — and a test proves kinds are independent namespaces, which is the property that makes sharing one table safe.
- **All ten spike scenarios ported, not a subset.** `tests/test_outbox.py` carries s1–s10 from `test_rotation.py` plus five properties the spike's single-purpose store could not express. 17 tests, all green against the live Session Pooler.
- **The dangerous window is honest.** s4 asserts DETECTION and escalation, not survival. The test comment says so explicitly, and `db/outbox.py` deliberately ships no `recover()` — probing is per-kind (D-14).
- **The failure matrix is a product, not a sample.** `tests/test_fakes.py` parametrizes 4 fakes × 5 fail modes (20 cases) generated from the `FailMode` Literal itself, plus a guard that a fake added to the package but not registered in the matrix fails.
- **Contract grounding is auditable.** Every TikTok shape in `fake_tiktok.py` carries a `[V]` provenance line in the module docstring pointing at the SPIKE-002 README; everything untranscribed says `PLACEHOLDER` in the source *and* in the returned payload.

## Task Commits

1. **Task 1: Migration 003 + db/outbox.py** — `4f453f5` (feat)
2. **Task 2: Port the spike's crash scenarios** — `aa16dfd` (test)
3. **Task 3: Connector ports and fakes** — `44d7c18` (feat)

## Files Created/Modified

- `db/migrations/003_write_ahead_intents.sql` — the RESEARCH §2 DDL, with the header arguing why a UNIQUE constraint and not an advisory lock, and why there is no `status` column.
- `db/outbox.py` — `begin_intent`, `clear_intent`, `pending_intents`, `AlreadyInFlight`, plus `IntentNotFound` and `CrashInjected`. Connections only ever arrive as a parameter; nothing here constructs one (D-05 chokepoint intact).
- `tests/test_outbox.py` — the ten ported scenarios, the `TokenRefreshFlow` caller harness (a test fixture, explicitly not shipped code), and the `MockTikTokOAuth` transport copied from the spike with both behaviours still configurable.
- `connectors/ports.py` — four `@runtime_checkable` Protocols, `FailMode`, `FAIL_MODES`, `PlatformError`.
- `connectors/fakes/base.py` — the shared failure-injection machinery (**an extra file, see Deviations**).
- `connectors/fakes/fake_tiktok.py` — `FakeTikTokPublisher`, `get_tiktok_publisher`, and the transcribed constants `PRIVACY_LEVELS`, `POST_INFO_FIELDS`, `SOURCE_INFO_FIELDS`.
- `connectors/fakes/fake_generation.py`, `fake_research.py`, `fake_notification.py` — placeholder-shaped, fully failure-injectable.
- `tests/conftest.py` — `write_ahead_intents` added to `OPS_TABLES`.
- `tests/test_permission_discipline.py` — `connectors` added to the AST tripwire's production scan.

## Decisions Made

**Locking: UNIQUE constraint, deliberately, per RESEARCH §2.** The three candidates are not interchangeable and the choice follows from one property — what survives a disconnect.

| Mechanism | Survives process death? | Verdict |
|---|---|---|
| `UNIQUE (kind, intent_key)` on a committed row | Yes — it is an ordinary row | **Chosen.** Marker and mutex in one object |
| `pg_advisory_lock` (session) | No — released when the session ends | Rejected: vanishes at exactly the moment the marker is needed |
| `pg_try_advisory_xact_lock` | No — released at transaction end | Rejected: same defect, shorter |
| `SELECT ... FOR UPDATE` | No — the row lock dies with its transaction | Rejected: same defect, and it needs a row to already exist |

Locks are the right tool for a *transient* race (the reaper's stage claim uses a single-statement compare-and-swap `UPDATE`). Durability needs a committed row. Conflating the two is how a marker ends up disappearing precisely when a crash occurs.

**`BEGIN IMMEDIATE` translates to nothing.** SQLite's `BEGIN IMMEDIATE` takes the write lock at transaction start to dodge a deferred-lock-upgrade failure (`SQLITE_BUSY`) that arises from its single-writer model. Postgres's MVCC never had that hazard: two concurrent `INSERT`s racing for the same unique key are resolved by the index itself — one blocks, then succeeds or raises `UniqueViolation` — correctly, under the default READ COMMITTED. No `SERIALIZABLE`, no explicit lock, nothing extra. This is recorded in both the migration header and the module docstring so nobody later "fixes" the missing isolation ceremony.

**No `recover()` in the shipped primitive.** The spike's recovery probes TikTok with the token it was about to spend. There is no generic version of that: a publish probes `status/fetch` by `publish_id`, a refresh probes the token endpoint. Auto-repair therefore belongs to the adapter that owns the kind (D-14). `tests/test_outbox.py` builds one *as a test harness* to demonstrate the primitive is sufficient to support recovery and pre-flight — which is a different claim from shipping a recovery nobody has a real transport for.

**Two stores cannot be joined transactionally, and the test says so.** The refresh token lives in Windows Credential Manager, not Postgres (`accounts.credential_ref`'s own column comment forbids the alternative). So the harness orders the credential write *before* `clear_intent`, because that ordering fails safe: a rolled-back transaction then leaves us holding the NEW live token with the marker still set, which recovery repairs. The opposite order leaves a possibly-dead token with no marker — the silent state. s6 asserts the DB rollback and explicitly declines to assert that the credential write rolled back too, because it did not and cannot.

## Deviations from Plan

### Auto-fixed / added

**1. [Rule 2 — Missing critical functionality] `clear_intent` refuses a stale attempt**
- **Found during:** Task 1
- **Issue:** As specified, `clear_intent` would run `apply_result` and then delete zero rows if the marker had already been cleared by a recovery path or another worker — silently applying a result that may have been superseded, with nothing recording that the marker was missing.
- **Fix:** The `DELETE` uses `RETURNING id`; a `None` result raises `IntentNotFound` inside the transaction, so the caller's result writes roll back with it.
- **Files:** `db/outbox.py`
- **Verification:** `tests/test_outbox.py::test_clear_refuses_a_stale_attempt_and_rolls_back_the_result_write` — asserts the refused clear left no trace of its `apply_result` write.
- **Committed in:** `4f453f5`

**2. [Rule 3 — Blocking] `write_ahead_intents` added to the conftest truncation set**
- **Found during:** Task 2
- **Issue:** An uncleared marker is by design indistinguishable from a real crash, so a crash-scenario test leaving one behind makes the next test fail with `AlreadyInFlight` for unrelated reasons.
- **Fix:** Added to `OPS_TABLES` (which `B5_TABLES` also includes), with a comment explaining why it is not optional.
- **Files:** `tests/conftest.py`
- **Committed in:** `aa16dfd`

**3. [Rule 2 — Missing critical functionality] `connectors` added to the AST tripwire's production scan**
- **Found during:** Task 3
- **Issue:** `tests/test_permission_discipline.py` scans an explicit list of production packages. A new production package that is not on that list is silently exempt from every tripwire in the file — including the D-05 connection chokepoint check.
- **Fix:** Added `connectors` to `PRODUCTION_PACKAGES` and two connectors files to the coverage assertion that guards the scanner itself.
- **Files:** `tests/test_permission_discipline.py`
- **Verification:** 22/22 tripwire tests still pass with `connectors` in scope.
- **Committed in:** `44d7c18`

### Structural deviations from the plan text

**4. Extra file: `connectors/fakes/base.py` (not in the plan's `files_modified`)**
Four fakes × four fail modes written out by hand is sixteen branches, and the realistic failure is not verbosity — it is one fake quietly implementing three modes. A shared `FakeAdapterBase` makes passing the matrix the default. What it deliberately does *not* centralize is the shape of a partial write, because that is per-platform and inventing a generic envelope is the D-08 failure.

**5. Twelve outbox tests, not the six the plan's `<behavior>` listed.**
The orchestrator's brief required all ten spike scenarios, not the plan's subset of six. The plan omitted s2 (rotation twice), s5 (the optimistic reading), s8 (no-rotation), s10 (pre-flight) — of which s5 is the one that lets Phase 2 proceed without resolving TikTok's undocumented invalidation behaviour, and s8 is the one that stops a non-rotating response being read as a failure. Ported all ten, plus five primitive-level tests the single-purpose spike store could not express. **This deviation followed an explicit instruction and is a correction to the plan, not to the executor.**

**6. `pending_intents` writes an event.**
The plan lists `intent.pending_on_startup` among the categories to log but describes `pending_intents` as a read. It logs one event when the result is non-empty and nothing when it is empty, so detection is auditable without a healthy poll filling the forensic log.

---

**Total deviations:** 3 auto-fixed (2× Rule 2, 1× Rule 3) + 3 structural, all documented above.
**Impact:** No scope creep. The three auto-fixes are correctness/coverage; the three structural ones widen test coverage and were required by the execution brief.

## Verification — actual observed output

```
$ .venv/Scripts/python.exe -m db.migrate
PostgreSQL 17.6 on x86_64-pc-linux-gnu, compiled by gcc (GCC) 15.2.0, 64-bit
applied 1 migration(s):
  + 003_write_ahead_intents.sql

$ .venv/Scripts/python.exe -m pytest tests/test_outbox.py tests/test_fakes.py -q
106 passed in 16.22s

$ .venv/Scripts/python.exe -m pytest -q          # whole suite, exclusive run
421 passed in 83.85s (0:01:23)
```

421 = the 315 that passed before this plan + 106 new (17 outbox + 89 fakes).

### Mutation checks (break it, confirm a test fails, restore)

| Sabotage | Expected to die | Observed |
|---|---|---|
| Split `clear_intent` into two transactions | atomicity tests | `s6` + `test_clear_refuses_a_stale_attempt...` failed; 15 passed |
| `INSERT ... ON CONFLICT DO NOTHING` in `begin_intent` | the mutex tests | `s7` + `s7b` failed; 15 passed |
| Delete the marker before `begin_intent` returns | everything durability rests on | **all 17 failed** |
| `fake_research` partial_write returns a usable `query_id` | one matrix cell | `[partial_write-fake_research]` failed, other three fakes unaffected |
| Drop `_fail_if_configured()` from `FakeGenerationBackend.submit` | three matrix cells | `[timeout/4xx/network_reset-fake_generation]` failed, others unaffected |
| Remove `fake_research` from the test matrix registry | the guard-on-the-guard | `test_every_fake_in_the_package_is_in_the_matrix` failed |

The per-fake isolation of the last three is the point: sabotaging one fake fails only that fake's cells, which is what proves the matrix is covering four fakes rather than covering one four times.

## Issues Encountered

None blocking. Two things worth recording:

- `@runtime_checkable` `isinstance` checks verify method NAMES only, never signatures — an `isinstance` pass alone would accept `publish(self)`. `test_conformance_is_more_than_method_names` compares `inspect.signature` against each Protocol's `__protocol_attrs__` separately. Confirmed non-vacuous: the protocols report `['creator_info','publish']`, `['poll','submit']`, `['fetch']`, `['page','request_approval']`.
- The `restart()` helper asserts `backend_pid` differs between the "crashed" and "restarted" connections. Without it, "the marker survived" could be satisfied by the same session reading its own committed rows, which proves nothing about durability.

## Known Stubs

None that block this plan's goal. Two categories of deliberate placeholder, both marked in-source and in the returned payloads:

| Placeholder | File | Reason / resolver |
|---|---|---|
| Generation request/response shapes | `connectors/fakes/fake_generation.py` | No provider transcription exists. SPIKE-001 fetches Higgsfield's live API; CLAUDE.md already tags its pricing `[M]`. Every response carries `"_shape": "PLACEHOLDER"`. |
| Research query/response shapes | `connectors/fakes/fake_research.py` | The research source is not chosen (Creative Center vs scraping vs paid API). Same `_shape` marker. |
| `creator_info` response body beyond `privacy_level_options` | `connectors/fakes/fake_tiktok.py` | SPIKE-002 transcribed the endpoint and the enum, not the full body. Half B never ran. Marked `PLACEHOLDER` inline. |
| TikTok error object envelope | `connectors/fakes/fake_tiktok.py` | Untranscribed; `error_status` is `None` rather than an invented HTTP code. |
| `status/fetch` status vocabulary | `connectors/fakes/fake_tiktok.py` | Returns the literal `"PLACEHOLDER_PUBLISHED"` so a caller that branches on it is forced to notice. |

These are the honest state of the evidence, not unfinished work: fabricating them is the specific failure D-08 and CLAUDE.md's `[M]` rule forbid. Phase 2 must re-transcribe before depending on any of them.

## Threat Flags

None. No new network endpoint, auth path, file access pattern or trust-boundary schema change beyond the `write_ahead_intents` table already in the plan's threat model. `payload_json` is documented as never carrying a secret, and the test harness demonstrates the pattern by storing a credential *reference* in the marker and resolving it through a credential store.

## What I could NOT verify

- **That the fakes match the live TikTok API.** They match SPIKE-002's transcriptions, which is the strongest available claim; half B of that spike never ran (no credentials, no HTTPS redirect URI). The placeholder table above is the list of gaps.
- **That `AlreadyInFlight` fires under genuine simultaneity.** `s7b` proves the refusal comes from the index rather than a prior read by using two different sessions, but the second `INSERT` starts after the first has committed. A true simultaneous-insert race (two threads blocking on the index at once) is not exercised. The index semantics are Postgres's, not this project's, so the risk is low — but the claim "we tested concurrency" would be stronger than what was actually run.
- **Behaviour under the Transaction Pooler.** Everything here was run on the Session Pooler, which `db/client.py` mandates. RESEARCH §2 argues the pattern is transaction-mode-compatible because each step is a self-contained transaction; that was not tested and is not needed.

## What I would change in the plan

1. **Task 2's `<behavior>` should have listed all ten scenarios.** It named six. s5 (the optimistic reading) is the scenario that lets Phase 2 proceed without resolving TikTok's undocumented invalidation behaviour, and s2 (rotation twice) is a literal kickoff requirement. Listing a subset in a plan whose stated purpose is porting a proven suite invites exactly the erosion the orchestrator's brief had to correct for.
2. **The plan should have named a durable target for the result write.** It said "result row written" without specifying which table, and the schema has no `tokens` table by design. Resolving that mid-execution (`accounts.token_expires_at`) worked, but a planner reading §B5 could have caught it — and would then have noticed the more interesting consequence, that the token itself lives in a second store no transaction can reach.
3. **`files_modified` should have anticipated `tests/conftest.py`.** Any plan that adds a table adds a truncation-set entry; that is mechanical enough to predict.
4. **Consider a `run_with_intent(conn, kind, key, payload, effect, apply_result)` wrapper in Phase 2.** Deliberately not added here — the plan specifies a four-name contract and per-kind recovery is Phase 2/3's — but the current API lets a caller hand-roll the sequence and put the HTTP call inside a transaction. A wrapper would make that structurally impossible rather than merely documented. Worth deciding when the first real caller exists.

## Next Phase Readiness

- REQ-001 and REQ-015 can both build on `db/outbox.py` with no further primitive work; each needs only its own `apply_result` and its own probe.
- Plan 01-06's alerting tests can consume `FakeNotificationPort.pages` immediately.
- **Unblocked but unresolved:** D-11's three-way adapter decision. `get_tiktok_publisher` keeps all three labels alive and no live transport exists, so Phase 2 can be planned — but the decision must land before Phase 2 wires anything, and if `browser` wins, REQ-013 needs rewriting rather than leaving contradicted (CONTEXT "Deferred Ideas").

---
*Phase: 01-foundations-and-ops-skeleton*
*Completed: 2026-08-24*

## Self-Check: PASSED

All 13 claimed files exist on disk; all 3 claimed commits (`4f453f5`, `aa16dfd`, `44d7c18`) are in `git log`.
