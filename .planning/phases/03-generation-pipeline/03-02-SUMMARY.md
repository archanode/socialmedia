---
phase: 03-generation-pipeline
plan: 02
subsystem: generation
tags: [higgsfield, fakes, ports, credential-rotation, mutation-testing, windows-4, req-009, req-018]

requires:
  - phase: 03-generation-pipeline
    plan: 01
    provides: "tests/fixtures/generation/ verbatim live CLI envelopes; generation/higgsfield_cli.py with the finally-block credential watch; generation/pipeline.py generate_variant"
  - phase: 01-foundation
    provides: "connectors/ports.py FailMode + GenerationPort; connectors/fakes/base.py FakeAdapterBase; tests/test_fakes.py FAKES matrix"
  - phase: 02-publish-path
    provides: "connectors/fakes/fake_zernio.py provenance-docstring discipline (D-08/D-10); connectors/tiktok_oauth.py _fingerprint convention"
provides:
  - "FakeHiggsfieldCLI: contract-grounded GenerationPort fake, FailMode-driven, every shape traceable to a live envelope"
  - "The fixture key-set grounding test: an invented field in the fake is a test failure, not a review finding"
  - "The rotation-window crash battery: every scenario run against both a returning and a raising wrapped call"
  - "pipeline.SubmitOutcomeUnknown + AMBIGUOUS_FAILURES: an unknown platform outcome is never recorded as a definite one"
  - "higgsfield.access_token_refreshed as an event distinct from higgsfield.credential_rotated"
affects: [03-03, 03-04, 03-05, 03-06]

actuals:
  tokens: 31300
  tasks: 2
  commits: 2

tech-stack:
  added: []
  patterns:
    - "Fixture-grounded fake: shapes COPIED into the fake, then machine-compared against the raw capture — a fake that LOADS its fixtures cannot be checked against them"
    - "Per-verb grounding: submit checked against the submit capture, poll against the poll captures, never a pooled key set"
    - "Closed exception sets, each grounded by its own test, so an invented key has nowhere to hide"
    - "Every crash-window scenario parametrized over raises=[False, True]; the raising half is the contract"
    - "Ambiguous-vs-definite failure recording at an external boundary (REQ-001's outbox reasoning, one boundary over)"

key-files:
  created:
    - connectors/fakes/fake_higgsfield.py
    - tests/test_higgsfield_cli.py
    - tests/test_higgsfield_credential_watch.py
  modified:
    - connectors/fakes/__init__.py
    - tests/test_fakes.py
    - generation/pipeline.py
    - generation/higgsfield_cli.py

key-decisions:
  - "The fake COPIES the observed envelopes rather than loading the fixture files — a fake that reads its fixtures cannot drift from them, but cannot be verified against them either, because the check would compare a file to itself"
  - "Grounding is checked PER VERB, not against a pooled union of all fixtures — pooling would let `model get`'s vocabulary (name/type/default/enum/rules) silently authorise a poll-record field"
  - "The fake honours the PORT's partial_write contract (return, do not raise) even though HiggsfieldCLI closes that mode by raising — generate_variant must be safe against any GenerationPort, and the divergence is pinned by test rather than left as folklore"
  - "An ambiguous submit failure leaves generation_jobs at 'submitted' with the error recorded, not 'failed' — 'failed' is a claim we cannot support after a timeout or a partial write"
  - "subprocess.TimeoutExpired is listed explicitly in AMBIGUOUS_FAILURES: it does not subclass TimeoutError, so a guard written against TimeoutError alone passes every fake and misses the only timeout hf.exe can raise"
  - "MISSING and TORN credential states are unified into one detection class; MISSING -> USABLE (a fresh login) is not reported as a rotation"

patterns-established:
  - "The exception list in a grounding test must itself be grounded: ADAPTER_NORMALIZATION_KEYS is proved against the real adapter, PLACEHOLDER_KEYS is proved to carry a literal PLACEHOLDER value"
  - "Mutation verification records what stayed GREEN, not only what went red"

requirements-completed: [REQ-009, REQ-018]

coverage:
  - id: D1
    description: "Every key FakeHiggsfieldCLI emits is present in an envelope hf.exe was observed to print; invented fields fail the suite"
    requirement: REQ-018
    verification:
      - kind: unit
        ref: "tests/test_higgsfield_cli.py::test_the_fake_emits_no_key_the_live_cli_never_produced (7 parametrized responses)"
        status: pass
    human_judgment: false
  - id: D2
    description: "The two closed exception sets cannot absorb an invented key — each is independently grounded"
    requirement: REQ-018
    verification:
      - kind: unit
        ref: "tests/test_higgsfield_cli.py::test_the_normalization_keys_are_the_real_adapters_own + ::test_every_placeholder_exception_actually_says_placeholder"
        status: pass
    human_judgment: false
  - id: D3
    description: "FakeHiggsfieldCLI passes the FAKES matrix in all five fail modes, with signatures compared to GenerationPort"
    requirement: REQ-018
    verification:
      - kind: unit
        ref: "tests/test_fakes.py (127 tests; +17 rows from this fake)"
        status: pass
    human_judgment: false
  - id: D4
    description: "generate_variant's obligations under all four failure classes: ambiguous stays resumable, 4xx is definite, partial_write is caught before the poll loop, platform-down records nothing"
    requirement: REQ-009
    verification:
      - kind: integration
        ref: "tests/test_higgsfield_cli.py::test_an_ambiguous_submit_failure_stays_resumable_and_keeps_the_ledger_row + ::test_a_4xx_rejection_is_recorded_as_a_definite_failure + ::test_a_partial_write_is_caught_before_the_poll_loop_or_a_running_status + ::test_a_platform_down_for_every_verb_spends_and_records_nothing"
        status: pass
    human_judgment: false
  - id: D5
    description: "Rotation, torn file and deleted file are each detected whether or not the wrapped call raised; the torn error chains the call's own failure"
    requirement: REQ-009
    verification:
      - kind: unit
        ref: "tests/test_higgsfield_credential_watch.py (21 tests, the crash scenarios parametrized over raises=[False, True])"
        status: pass
    human_judgment: false
  - id: D6
    description: "T-03-07: no event payload or captured stream contains any substring of a token, and the fingerprints are asserted present so the scan cannot pass vacuously"
    requirement: REQ-009
    verification:
      - kind: unit
        ref: "tests/test_higgsfield_credential_watch.py::test_no_event_payload_contains_a_substring_of_any_token"
        status: pass
    human_judgment: false
  - id: D7
    description: "Whether the predecessor refresh token is invalidated on rotation (true single-use) remains UNCONFIRMED"
    verification: []
    human_judgment: true
    rationale: "Establishing single-use requires deliberately replaying a superseded refresh token against the live vendor and observing the rejection — which risks the operator's session for a fact that changes no engineering decision. Rotation alone is [V] and the pessimistic design is identical either way."

duration: 20min
completed: 2026-09-03
status: complete
---

# Phase 3 Plan 02: Higgsfield fake + credential battery Summary

**The fake's shapes are now checked against the live envelopes by machine rather than by review —
and writing that check found two real defects: a null job id that became the truthy string
`"None"`, and a deleted credentials file that reported itself as a routine rotation.**

## Performance

- **Duration:** ~20 min
- **Tasks:** 2 of 2
- **Files:** 3 created, 4 modified, +1,479 lines
- **Suite:** 1,014 passing non-slow, 0 failing (1,052 collected including 38 slow)
- **Live spend:** none. No credits, no network, no subprocess — which is the point of the plan.

### A note on the baseline number

I was handed a baseline of "992 passing" and finished at 1,014, which looks like +22 for ~60 new
tests. The discrepancy resolves cleanly and is worth recording so nobody re-derives it later:

| Measurement | Non-slow | Slow | Total collected |
|---|---|---|---|
| 03-01 final (its SUMMARY's "954 passed") | 954 | 38 | 992 |
| This plan, final | 1,014 | 38 | 1,052 |

**992 = 954 + 38.** The handed-down baseline counted the full collection; 03-01's SUMMARY counted
the non-slow run. Both were right about different things. Net change is **+60 tests, none lost**,
and the slow (live, credit-spending) tests were deliberately not re-run.

## Accomplishments

- **WINDOWS #4 is closed for the second provider.** The grounding test loads the raw JSON `hf.exe`
  printed, recursively collects its key sets, and fails on any key the fake emits that has no
  observed provenance. Demonstrated red twice, not asserted.
- **The `finally` contract is proven rather than described.** Every crash scenario runs against both
  a returning and a raising wrapped call, so the mutation 03-01 warned about — a watch that only
  inspects successful calls — fails visibly.
- **Two latent defects found by writing the tests**, both in code that already existed and passed
  its own suite. Details below.
- **Later plans can test generation without credits.** `FakeHiggsfieldCLI` drives the whole of
  `generate_variant` — cost, submit, the observed poll sequence, composite, gates, C2PA, upload.

## Task Commits

1. **Task 1: FakeHiggsfieldCLI + the fixture key-set grounding test** — `61e430e` (feat)
2. **Task 2: Credential-lifecycle crash battery** — `8aa3532` (test)

## The grounding test, and why its exception lists are closed

The plan's non-negotiable was that a fake with a silently invented field must go RED. Three design
choices make that true rather than aspirational:

**The fake COPIES the envelopes; it does not load the fixtures.** A fake that reads
`tests/fixtures/generation/*.json` at import cannot drift from them — and cannot be *checked*
against them either, because the check would compare a file to itself. That is a vacuous test, which
this project has caught three times. The literals live in the fake and the test compares them to the
raw capture.

**Grounding is per verb.** Unioning every fixture's keys would let `model get`'s vocabulary
(`name`, `type`, `default`, `required`, `enum`, `rules`, `cel`) silently authorise a field on a
*poll* record. So `submit` is checked against the submit capture and `poll` against the three poll
captures. The submit capture is a bare array of id strings and therefore contributes **zero keys** —
the fact 03-RESEARCH got wrong, now load-bearing in a test.

**Both exception lists are themselves grounded.** An escape hatch shaped like "keys we decided are
fine" reopens the hole it was built to close. So:

| Set | Contents | What proves it is not a free pass |
|---|---|---|
| `ADAPTER_NORMALIZATION_KEYS` | `job_id`, `job_ids`, `raw` | `test_the_normalization_keys_are_the_real_adapters_own` drives the **real** `HiggsfieldCLI.submit` over the capture and asserts its top-level keys are exactly these |
| `PLACEHOLDER_KEYS` | `error` | `test_every_placeholder_exception_actually_says_placeholder` asserts the value literally contains `"PLACEHOLDER"` |

A new invented key is in neither set and in no fixture, so it has nowhere to hide.

## Mutation verification

Four mutations, four red suites. **What stayed green matters as much as what went red.**

| # | Mutation | Result |
|---|---|---|
| A | Add `"progress": 0.4` to the poll record | **4 failed.** The 127-test FAKES matrix stayed **GREEN** — the matrix alone would never have caught it |
| B | Add a nested `"guidance_scale": 7.5` inside `params` | **4 failed.** This is what the recursion buys: a plausible *nested* field reads as detail, which is exactly what makes it convincing. A top-level-only check would have waved it through |
| C | Watch only calls that RETURNED (03-RESEARCH Pattern 2's version) | **7 failed** in the new battery. Every `raises=False` row stayed **GREEN** and every `raises=True` row failed — 03-01's finding reproduced as a test result rather than a claim |
| D | After-snapshot stops distinguishing a torn parse | **6 failed.** Without the post-call parse a torn file goes silent |

## Two defects found by writing the tests

Both were in code that already existed, already passed its suite, and already had a docstring
explaining why it was correct.

### 1. A null job id became the truthy string `"None"`

`generate_variant` did `job_id = str(submitted["job_id"])`. Under the port's `partial_write` mode —
an accepted-looking body with the id missing and **no exception raised at all** — `str(None)` is
`"None"`, a perfectly truthy string. So the job was marked `running`, a handle naming nothing was
polled, and the real cause surfaced several steps later as an unrelated poll error. The first RED
run printed it verbatim: `job None reported 'completed' with no result_url`.

That is threat T-01-13 at the generation boundary, and it is the exact failure the port's nastiest
mode exists to expose. Now detected before the status update and before the poll loop.

### 2. A deleted credentials file reported itself as a routine rotation

`_snapshot` reports a missing file as `{"present": False}` rather than as unreadable, so a
credential file that **vanished** across a call fell through to the difference branch and was logged
`higgsfield.credential_rotated`. That is a reassuring event name for an account that had just become
unusable — and an alert rule tuned to ignore routine rotations would swallow it completely.

Missing and torn are now one detection class (`_usable()`): from the caller's side there is no token
either way, and the response to both is page a human, do not retry.

## Deviations from Plan

The plan's `files_modified` listed only the fake, the fakes `__init__`, and three test files. Two
production modules changed as well. Both were required by behaviours the plan's own behavior blocks
specify, and both are recorded here rather than absorbed.

### [Rule 2 - Critical] `generation/pipeline.py` — the partial-write guard

- **Found during:** Task 1, first RED run of the caller-obligation tests.
- **Issue:** as described above.
- **Fix:** `SubmitOutcomeUnknown(GenerationFailed)` raised before anything trusts the id.
- **Commit:** `61e430e`

### [Rule 2 - Critical] `generation/pipeline.py` — ambiguous outcomes are not recorded as definite

- **Found during:** Task 1, writing the plan's stated expectation that a timeout leaves the job
  resumable.
- **Issue:** every failure was recorded as `status = 'failed'`. `failed` is a **claim** — "this did
  not happen" — and after a timeout, a reset, or a partial write we do not know that. If it *did*
  happen, the credits are gone and the job is stranded with nobody to reconcile it. Same defect
  REQ-001's outbox exists to prevent, one boundary over.
- **Fix:** `AMBIGUOUS_FAILURES` leaves `generation_jobs` at `'submitted'` **with** the error
  recorded (which is what distinguishes it from a row not yet attempted) and without
  `completed_at`, so a reconciliation sweep can still see it. Only a failure the platform actually
  answered gets `failed`. **`subprocess.TimeoutExpired` is listed explicitly** — it does *not*
  subclass `TimeoutError` (it inherits `SubprocessError`), so a guard written against `TimeoutError`
  alone would pass against every fake in the suite and miss the only timeout `hf.exe` can raise.
- **Commit:** `61e430e`

### [Rule 1 - Bug] `generation/higgsfield_cli.py` — deleted credential file undetected

- **Found during:** Task 2. Full reasoning above. **Commit:** `8aa3532`

### [Rule 2 - Critical] `generation/higgsfield_cli.py` — routine refresh distinguished from rotation

- **Found during:** Task 2, implementing the plan's "logged distinctly" behaviour.
- **Issue:** an access token renewed against an **unchanged** refresh token was logged identically
  to a full rotation. The refresh token surviving is the whole difference: one is the routine
  event, the other is the one that can strand the account if a crash lands in its window. Logging
  both under one category buries the dangerous event in the noise of the routine one, and an
  operator who mutes the noisy category mutes both.
- **Fix:** `higgsfield.access_token_refreshed` when only the access token / `expires_at` moved.
  Also, `MISSING -> USABLE` (a fresh `auth login`) is no longer reported as a rotation of a token
  that never existed.
- **Commit:** `8aa3532`

### [Rule 1 - Bug] A vacuous test I wrote and removed before committing

While drafting the battery I wrote `test_the_torn_error_CHAINS_..._rather_than_replacing_it` with a
docstring and **no assertions** — a test that can never fail. Removed before the commit and its
docstring folded into the real `__cause__` test. Recorded because this project's standing discipline
is that a test passing with the implementation stubbed is worse than no test, and the rule applies
to tests written in the same session that states it.

## Authentication Gates

None. No live call was made by this plan.

## Uncommitted working-tree changes I did NOT touch

`tests/fixtures/generation/poll_..._queued.json` and `poll_..._in_progress.json` were already
modified in the working tree when this plan started — a second tracer run's `id`, `seed` and
`created_at`. **Key sets are identical**, so the grounding test is unaffected either way. Out of
scope for this plan, left uncommitted, flagged here so whoever owns them decides deliberately rather
than sweeping them into an unrelated commit.

## Known Stubs

None introduced. One deliberate absence, which is not a stub:

| Absence | File | Why it is deliberate |
|---|---|---|
| The fake never returns `status: "failed"` and carries no error *body* | `connectors/fakes/fake_higgsfield.py` | No failure envelope has ever been observed from this CLI. `failed`/`canceled`/`cancelled` are `[M]`, inferred from help text. Modelling a failure record whose shape nobody has seen would hand later plans a shape to code against that may not exist — D-08's exact prohibition. `error_status` is `None` rather than a plausible 400 for the same reason, and because this is a subprocess with no HTTP status to observe at all. Capturing one requires a live failure; it is not scheduled, because provoking one costs credits and the conservative poll semantics do not depend on it. |

## Evidence discipline

Held, and worth stating explicitly because this plan touched the boundary:

- **Refresh-token ROTATION is `[V]`** — measured 2026-09-03, both fingerprints changed across a
  live `workspace list`, and the CLI persists with a plain in-place write.
- **Single-use invalidation of the predecessor token is UNCONFIRMED** and is asserted nowhere in
  code, tests or docstrings. It is designed for pessimistically because the engineering response is
  identical either way. It was **not** upgraded to `[V]` on the strength of the rotation
  measurement, which is the specific laundering CLAUDE.md warns about.
- **The observed status vocabulary stays incomplete on purpose.** `queued`, `in_progress`,
  `completed` are `[V]`; the failure vocabulary remains `[M]`.

## Threat Flags

None. No new network endpoint, auth path, or trust-boundary schema change. T-03-06 (account
stranded by an undetected rotation-window crash), T-03-07 (token values leaking through telemetry)
and T-03-08 (fake drift re-introducing WINDOWS #4) are each now covered by tests listed above;
T-03-SC holds, since this plan added no packages.

## Self-Check: PASSED

All three created source/test files verified present on disk; both commit hashes (`61e430e`,
`8aa3532`) verified in `git log`. Full non-slow suite re-run after the final task commit:
**1,014 passed, 0 failed**, against a 954 non-slow baseline (+60). The 38 slow tests are live and
credit-spending and were deliberately not re-run; they were untouched by this plan.
