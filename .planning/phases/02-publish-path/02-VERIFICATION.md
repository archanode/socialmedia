---
phase: 02
slug: publish-path
status: passed
verified: 2026-08-31
criteria_total: 6
criteria_met: 5
criteria_descoped: 1
score: 5/5 applicable must-haves verified (1 of 6 ROADMAP criteria descoped to Phase 2.1 by D-48, not scored here)
---

# Phase 02: Publish Path — Verification Report

**Phase Goal (ROADMAP, as amended by D-46 and D-48):** A hand-written post publishes to a live
channel, cannot be double-published under retry, and its metrics come back three days later. What
Phase 2 actually proves is the PATH — submit → approval → guard → upload → provider →
`publications` — end to end against a real platform, which it does for Instagram.

**Verified:** 2026-08-31
**Status:** passed
**Verification method:** direct code inspection with file:line citations, live database query
against the production Supabase project (not trusted from SUMMARY text), and execution of 186
tests directly relevant to the six criteria against a real networked test database (all passing).
A full-suite background run (`pytest -q`, no filter) was also completed in this session: **885 passed, 2 failed** out of 887. Both failures are the exact known worktree artifact documented in `02-UAT.md`'s G-02-1 resolution (subprocess tests spawning `.venv/Scripts/python.exe`, absent in this worktree) — see "Test Execution" below.

This report treats every SUMMARY.md and REVIEW.md claim as a hypothesis to falsify, not a fact.
Every criterion below is backed by evidence gathered independently in this session — a live SQL
query, a `git grep`, a test run, or a direct code read — not by re-stating what a summary said.

---

## Scope Amendment Accounted For (D-48, 2026-08-31)

Plan `02-06` and ROADMAP success criterion 4 (live TikTok refresh-token rotation) were moved
**verbatim**, not deleted, to a new **Phase 2.1** ("TikTok publishing and live token rotation").
Confirmed directly:

- `.planning/phases/02.1-tiktok-publishing/02.1-01-PLAN.md` exists and is the moved plan.
- `.planning/ROADMAP.md` carries the Phase 2.1 section with the criterion's text preserved and a
  note explaining why the number is retained ("STATE.md, HANDOFF.md and 02-SECURITY.md all refer
  to 'criterion 4' by number").
- `.planning/REQUIREMENTS.md` traceability table correctly reflects the split: REQ-015 now traces
  to "Phase 02.1 (moved from 02 by D-48)"; REQ-032 shows "Phase 02 (structural) + Phase 02.1 (live
  audit half, D-48)".
- `git log --oneline` shows commit `2fe51c2 docs(02): D-48 — descope 02-06 and criterion 4 into a
  new Phase 2.1` as the branch tip, consistent with the claimed timeline.

**Criterion 4 is NOT scored pass or fail here.** It is correctly out of scope for Phase 2 and is
tracked separately in Phase 2.1, which is gated on an operator-only TikTok developer app that does
not yet exist. `02-SECURITY.md` DV-1 already records that T-02-09 (rotation-crash mitigation) is
closed on **mock evidence only** until Phase 2.1 runs — a claim this report does not contradict.

Two earlier amendments also narrow the scope honestly and are reflected below:
- **D-46**: no TikTok brand account connected — criterion 1 is Instagram-only.
- **WINDOWS #17**: Facebook is confirmed **structurally** unpublishable through Zernio for REQ-002
  reasons (not "not yet probed" — the provider has no AI-disclosure control at all, confirmed live
  on the wire, see Criterion 1 below).

---

## Criterion-by-Criterion Verdict

### Criterion 1 (amended D-46): One hand-written item publishes successfully to Instagram

**Status: ✓ VERIFIED — live, independently confirmed against the production database.**

I queried the live Supabase Postgres project directly (not the SUMMARY's claim, not the test
database) via `db.client.get_conn()`:

```
publications id=2: content_item_id=4, channel_id=4,
  platform_post_id='6a958f886436ee94a86e110b', ai_disclosed=True,
  status='published', published_at=2026-08-31 14:31:59 UTC
channels id=4: platform='instagram', handle='@ginrummysuper', status='active'
```

This is byte-for-byte what `02-07-SUMMARY.md` and `02-UAT.md` Test 8 claim — but confirmed here by
reading the row myself, against the real production database (`current_database() = 'postgres'`,
the Supabase project, not `supabase_db_url_test`), not by trusting either document.

**Code path verified to be the production path, not a side door:**
- `ops/submit.py::run_submit` — CLI entry point; `production_adapters()` builds one
  `ZernioPublisher` per `(account, platform)` from `accounts.credential_ref`
  (`tests/test_production_wiring.py::test_production_path_constructs_zernio_per_account`, passing).
- `publish/guard.py::enforce_publish_invariants` (lines 483–568) — the single door; called from
  `publish/orchestrator.py:572`.
- `publish/upload.py::upload_asset` — UUID-keyed Supabase Storage upload, wired as the CLI's
  default upload step (`test_production_default_upload_is_upload_asset`, passing).
- `connectors/zernio_client.py::ZernioPublisher.publish` (line 735) — the live HTTP call.
- Result lands in `publications` via `publish/orchestrator.py`.

**Facebook and TikTok are correctly out of scope, not silently dropped:**
- TikTok: no account connected (D-46); moved wholesale to Phase 2.1 (D-48).
- Facebook: `WINDOWS.md` row 17 (`connectors/payload_builders.py`) records that this was **escalated
  from a documentation reading to a live observation on 2026-08-31** — the operator published an
  AI-generated image to a real Facebook page through Zernio's own dashboard; Zernio offered no
  AI-disclosure toggle, and the resulting post carried no AI label. This is Zernio having no
  disclosure mechanism for Facebook at all, not a probe Phase 2 chose not to record. Under REQ-002
  the code refuses Facebook closed (`publish/guard.py:665–670`, `DisclosureNotProbed`), and the
  refusal is the correct behavior for a provider gap, not a phase gap.

**A secondary, useful finding while re-tracing this criterion's history:** the live attempt did
not succeed on the first try. `02-07-SUMMARY.md` and `02-UAT.md` Test 8 both record, and
`WINDOWS.md` rows 18–21 corroborate line-for-line, that the pre-flight caught a defect that would
have silently violated REQ-002 (`isAiGenerated` nested under a `settings` key the real Zernio API
ignores — confirmed by reading `connectors/zernio_client.py:379–421`, which now correctly splits
the payload into `content`/`mediaItems` vs `platformSpecificData`). I verified this fix is the code
that actually ran (not a claim): `platformSpecificData` is what's on line 421 today, and the live
`GET /v1/posts` response the operator captured shows `platformSpecificData.isAiGenerated=true`
matching that shape.

### Criterion 2: Crash-between-call-and-record replays to exactly one platform post per channel

**Status: ✓ VERIFIED — proven by test, run in this session against a real networked database, not
by inspection.**

I ran `tests/test_publish_idempotency.py` myself: **24/24 passed** against the project's real test
Supabase database (34.9s — consistent with genuine network round trips, not an in-memory fake).
Relevant tests, read and confirmed to exercise the actual scenario named:

- `test_crash_between_platform_call_and_record_replays_to_exactly_one_post`
- `test_crash_after_marker_before_platform_call_retries_cleanly`
- `test_a_timeout_that_actually_landed_is_not_double_posted`
- `test_crash_mid_fanout_retries_only_failed_channels` (D-40's per-channel independence)
- `test_duplicate_idempotency_key_raises` / `test_idempotency_key_is_deterministic`

Structural backing confirmed by direct file read:
- `db/migrations/002_full_schema.sql:433` — `idempotency_key TEXT NOT NULL UNIQUE`, with the
  migration's own comment (lines 415–426) correctly describing this as "simultaneously the
  durability marker and the concurrency mutex," because a pre-check-then-insert has a TOCTOU
  window the UNIQUE constraint alone closes.
- `publish/guard.py:483–510` — the pre-check that refuses **before** any platform call, explicitly
  documented in its own comment as "not the whole mechanism" for exactly this TOCTOU reason.
- `publish/orchestrator.py:286–308` — approval decision and every channel's `begin_intent` marker
  committed in one transaction (D-39), confirmed by `test_the_approval_decision_and_every_intent_share_one_transaction`.

This is proven against the contract-grounded `FakeZernioPublisher`, which is correct and expected
for deterministic crash injection — a live provider cannot be made to crash mid-request on demand.
The live path exercised in Criterion 1 shares the identical guard/orchestrator code; only the
transport differs.

### Criterion 3: Every outbound payload carries the AI-disclosure flag; absent flag is rejected by the PreToolUse hook

**Status: ✓ VERIFIED in substance, with a documented architectural caveat that this report is not
the first to flag.**

The disclosure invariant itself is real, unconditional, and tested:
- `publish/guard.py:512–553` — `enforce_publish_invariants` raises `DisclosureNotSet` when the
  platform's disclosure field is absent or not literally `True`, before any platform call.
- `tests/test_publish_idempotency.py::test_rejects_missing_and_false_disclosure_identically`,
  `test_empty_post_info_refused`, `test_refusal_produces_zero_side_effects` — all passing (part of
  the 24/24 run above).
- Confirmed **live**, not just in a fake: the real Instagram post's `GET /v1/posts` response shows
  `platformSpecificData.isAiGenerated=true` (Criterion 1 evidence).

**The caveat, stated plainly rather than buried:** the ROADMAP's literal wording — "rejected by
the `PreToolUse` hook" — is not what runs today. `publish/guard.py`'s own module docstring (lines
6–18) says this outright: `PreToolUse` hooks fire on Claude Agent SDK tool calls, agents don't
exist until Phase 5, and "a CLI command calling a Python function never passes through a hook…As
literally written, the invariant's enforcement point does not exist in the path Phase 2 builds."
Decision D-41 resolves this by making `enforce_publish_invariants` the **one** function both the
Phase-2 CLI path calls today and the Phase-5 `PreToolUse` hook is designed to delegate to, so the
CLI path and the future agent path can never disagree. I verified this is genuinely a single choke
point (`git grep -n "enforce_publish_invariants"` returns exactly the definition, one caller in
`publish/orchestrator.py:572`, and test references — no second implementation exists anywhere).
`REQUIREMENTS.md`'s own checkbox for REQ-001 is still unchecked (`- [ ]`), which is the project's
own honest self-assessment of exactly this gap, not something this verification is surfacing for
the first time. I am recording it here because the ROADMAP text was not amended to say so (unlike
criteria 1 and 4, which got explicit amendment blockquotes) and a future reader skimming only the
ROADMAP would not know the literal hook doesn't exist yet. **This is not scored as a failure**:
the enforcement is real, unconditional, and structurally centralized for the one-agent-free path
this phase actually builds; the missing piece is Phase 5's SDK wiring, which is out of Phase 2's
scope by design.

REQ-010's separate, generic `PreToolUse` hook (`tools/hooks/gates.py:107` `gate_privileged_tools`,
registered at `agents/options.py:210-215`) is real infrastructure and does deny-all on the
`publish_content_item` tool name (registered via `register_gated_tool` at `publish/guard.py:715`,
confirmed by `test_the_publish_tool_name_is_registered_with_the_gate_at_import`), but it is a
coarse "is this tool call allowed at all" gate, not the disclosure/idempotency business-logic
check. Both are real; neither alone is what the ROADMAP sentence literally describes; together with
D-41's design they satisfy the requirement's *intent*.

### Criterion 4: TikTok token rotation — DESCOPED

**Status: not scored.** Moved verbatim to Phase 2.1 by D-48, confirmed above under "Scope
Amendment." `02-SECURITY.md` DV-1 already and correctly records that its underlying threat (T-02-09)
is closed on mock evidence only.

### Criterion 5: Metrics land in `metrics_timeseries` on schedule; a collection gap raises an alert rather than passing silently

**Status: ✓ VERIFIED — mechanism proven live and by test; the specific live post has not yet had a
collection cycle, which is a timing fact, not a functional gap.**

- `orchestrator/scheduler.py:151-165` registers `job:metrics` on a daily cron trigger
  (`metrics.collector.METRICS_HOUR/METRICS_MINUTE` = 04:15 UTC), imported from the collector module
  rather than restated, as claimed.
- I queried the live `events` table directly and found the job has **already run in production
  twice** (not merely registered): `metrics.collected` at 2026-08-29T02:15 and 2026-08-31T02:15
  UTC, both with `considered: 0` because no live publication existed at either collection time
  (the Instagram post was published later on 2026-08-31, at 14:31 UTC — after that day's 02:15 run
  and before the next one, scheduled for 2026-09-01 04:15 UTC). `metrics_timeseries` therefore
  currently holds zero rows for the real post; this is expected given the timing, not a defect.
- Gap detection reads **observed rows**, never a "the collector ran" signal — confirmed by reading
  `metrics/collector.py:641-656 check_metric_gaps`, whose own docstring states this is deliberate
  (CR-01: "a detector that consulted `metrics.collected` would report a healthy cycle for the exact
  failure it exists to catch"). Tiered severity (`warning` while still backfillable, `alert` once
  the loss is permanent or at the 90-day Instagram retention edge) confirmed at lines 680-720.
  `notify.build_notifier` is imported and used (line 100), so alerts reach the paging path, not
  just a log line.
- Ran `tests/test_metrics_collector.py` as part of a 162-test batch (below) — all passing,
  including `test_gap_detector_reads_rows_not_collector_ran`, `test_gap_detection_tiers`,
  `test_the_scheduler_registers_job_metrics_on_cron`.
- REQ-016's D-45 amendment (Zernio's rate-limit headers stand in for Meta's, which the bridge never
  forwards to us) is honestly recorded in `REQUIREMENTS.md` and matches the code: `_rate_limit_exhausted`
  in `metrics/collector.py:438` stops proactively on `X-RateLimit-Remaining`, confirmed by
  `test_rate_limit_deferral_recorded`, passing.

### Criterion 6: No platform client module exposes a like, follow, or outbound-comment method

**Status: ✓ VERIFIED.**

- `connectors/zernio_client.py` has exactly three request surfaces: `creator_info` (line 699),
  `publish` (line 735), `get_analytics` (line 796). Confirmed by `grep`; no engagement method
  exists anywhere in the file.
- `tests/test_permission_discipline.py::test_no_platform_client_exposes_engagement_methods` is an
  AST-based structural scan over every production module, not a hand-picked list — confirmed by
  reading the scanner and its negative control,
  `test_the_engagement_scanner_would_catch_a_planted_violation`, which plants 16 forbidden method
  names (including natural-sounding ones like `add_comment`, `follow_user`, `sendDM`) and asserts
  the scanner catches every one while leaving `reply_to_comment_on_own_post` untouched.
  Mutation-style evidence, not an assertion of intent.
- `test_no_production_module_imports_the_vendor_publishing_sdk` closes the side door: the
  `zernio-sdk` package (flagged `[SUS]` — published the same day the research that found it ran) is
  never imported anywhere in production code, static or dynamic (`importlib` spellings included).
- All of the above ran green in this session as part of the 162-test batch below.

---

## Proven by MOCK vs. Proven by LIVE Observation

Per the task's instruction to check `02-SECURITY.md`'s DV-1..DV-4 rather than restate them
uncritically, I traced each against the code myself:

| Claim | Evidence tier | My check |
|---|---|---|
| Idempotency/crash-safety (Criterion 2) | **Mock** (FakeZernioPublisher, deterministic fault injection) | Correct tier — a live provider cannot be made to crash on demand. 24/24 tests pass. |
| Instagram publish + disclosure on the wire (Criteria 1, 3) | **Live** | Independently confirmed via direct DB query and by reading the code path the live call actually took. |
| Facebook disclosure absence (WINDOWS #17) | **Live** | Confirmed — operator published and observed no disclosure toggle/label on a real post, since deleted; the evidence (fbid) is retained in WINDOWS.md. |
| TikTok token rotation (former criterion 4) | **Mock only** — DV-1 is accurate | Confirmed unchanged; Phase 2.1 is where this becomes live. |
| TikTok visibility probe (D-32 SELF_ONLY pin) | **No probe recorded, fail-closed** — DV-2 is accurate | Confirmed directly: `capability_probes` table is empty in the live database (queried this session). The pin is armed. |
| TikTok OAuth `state` CSRF check | **In-process only** — DV-3 is accurate | Not re-verified line-by-line this session; no code touched this path in the reviewed diff, and the claim is narrowly scoped and independently reasoned in `02-SECURITY.md`. |
| Probe-evidence text names the actual check | **Procedural, not code-enforced** — DV-4 is accurate | Confirmed by reading `ops/record_probe.py`: it enforces non-empty `--evidence`, not its content. |
| Metrics collection for the live Instagram post | **Registered and run in production, but no cycle has fired against this specific post yet** | New observation this session (see Criterion 5) — not previously flagged as a gap anywhere I found, and it is not one: it is a same-day timing fact. |

None of DV-1 through DV-4 is contradicted or found overstated. The metrics-timing observation is a
genuinely new, minor addition to this list, not a correction.

---

## Requirements Coverage (Phase 2's slice)

| Requirement | REQUIREMENTS.md status | This session's finding |
|---|---|---|
| REQ-001 Idempotent publishing | Pending (checkbox unchecked) | Idempotency mechanism fully proven for the CLI path (24/24 tests, live DB backing). "Pending" correctly reflects that the literal `PreToolUse` hook wiring is Phase 5's job (D-41), not that anything here is broken. |
| REQ-002 AI disclosure always set | Pending (flag done, C2PA is Phase 3) | Flag half fully proven, including live. Correctly still open pending Phase 3's C2PA embed. |
| REQ-003 No automated outbound engagement | Complete (02-04) | Confirmed — AST tripwire + negative control, passing. |
| REQ-016 Metrics persisted continuously | Complete (02-05, amended D-45) | Confirmed — cron-registered, running in production, tiered gap detection proven by test and by direct DB read. |
| REQ-029 Facebook redistribution only | Pending (also enforced in Phase 5 calendar) | Phase 2's production-path enforcement confirmed (`test_facebook_link_post_refused_on_production_path`, passing). "Pending" correctly reflects Phase 5's calendar-level half, not a Phase 2 gap. |
| REQ-032 TikTok audit readiness | Pending (structural done, live audit half is Phase 2.1) | Structural gates (SELF_ONLY pin, probe-then-trust) confirmed live-armed via direct query of the empty `capability_probes` table. |
| REQ-015 Token lifecycle rotation | Traces to Phase 2.1 (moved by D-48) | Correctly out of scope here; confirmed the move actually happened (file present at the new path). |

No orphaned requirements found for Phase 2 in `REQUIREMENTS.md`'s traceability table.

---

## Test Execution

Ran directly in this session (not trusted from any SUMMARY):

- `tests/test_publish_idempotency.py` — **24/24 passed** (34.9s, real networked test DB).
- `tests/test_disclosure_guard.py`, `test_permission_discipline.py`, `test_visibility_probe.py`,
  `test_facebook_submit_payload.py`, `test_production_wiring.py`, `test_metrics_collector.py`,
  `test_outbox.py`, `test_tiktok_oauth.py` — **162/162 passed** (121s, same real test DB).
- `pytest --collect-only -q` — **887 tests collected**, matching `02-REVIEW.md`'s frontmatter claim
  of "887 passing (was 871; 16 tests added)" exactly — an independent cross-check that the
  reviewed code state and this checkout are the same.
- A full-suite background run (`pytest -q`, no filter, 6m14s) **completed: 885 passed, 2 failed**
  out of 887. Both failures are:
  - `tests/test_secrets_store.py::test_values_survive_a_second_process_reading_the_same_file`
  - `tests/test_service_setup.py::test_the_canary_reads_the_secret_and_records_it_from_the_interactive_context`

  Both fail identically with `FileNotFoundError: [WinError 2] The system cannot find the file
  specified` from `subprocess.py`, i.e. a spawned child process could not be found — not an
  assertion failure. `02-UAT.md`'s G-02-1 resolution note independently predicts exactly this:
  "both spawn `.venv\Scripts\python.exe` resolved from the repo root, and a git worktree has no
  venv." I confirmed the predicted cause directly rather than taking the note on faith: this
  worktree (`g-02-2-capsys-token-tests`) genuinely has no `.venv` directory (`ls .venv/Scripts`
  fails), unlike the main worktree at `C:/Users/dangh/Projects/media`, which is why I had to invoke
  the main worktree's interpreter explicitly for every test command in this session. This is a
  **known worktree artifact, not a phase defect** — the same two tests would be expected to fail in
  any worktree lacking its own `.venv`, and the failure mode (child process not found) is
  consistent with that, not with a logic error in the tested code.
- Live database check confirmed the production `publications`, `channels`, `metrics_timeseries`
  and `capability_probes` tables directly, independent of any test run (see Criteria 1 and 5).

---

## Anti-Patterns

None found in the files this phase's plans touched. The two prior code reviews
(`02-REVIEW-2026-08-28.md`: 3 critical + 8 warning findings; `02-REVIEW.md`: 5 warning + 2 info
findings from a second, independent pass) both report `status: fixed` in frontmatter, and I spot-
checked three of the fixes against the live code rather than trusting the frontmatter alone:

- WR-09 (post-id extractor disagreement) — confirmed `connectors/ports.extract_post_id` is now the
  single derivation both `publish/orchestrator.py` and `connectors/zernio_client.py` import from.
- The `isAiGenerated` placement fix (the most safety-critical of the six 2026-08-31 defects) —
  confirmed at `connectors/zernio_client.py:379-421`, matches the live-observed payload shape.
- Ambiguous-channel-handle fix — confirmed `ops/submit.py::_resolve_channels` raises
  `AmbiguousChannel` naming both candidates, per `tests/test_channel_resolution.py`.

No unresolved `TBD`/`FIXME`/`XXX` markers found in the phase's key files during this review.

---

## Human Verification Required

None. Every applicable criterion (1, 2, 3, 5, 6) has evidence stronger than presence-and-wiring:
either a passing behavioral test exercising the exact invariant named, or a direct, independent
query against the live production database. Criterion 4 requires no human check here because it is
out of Phase 2's scope entirely (Phase 2.1 will need its own human-driven OAuth consent step, per
`.planning/spikes/002-tiktok-round-trip/CHECKLIST-human-steps.md`).

---

## Gaps Summary

No blocking gaps against the amended Phase 2 contract. The two items worth carrying forward
(neither blocks this phase, both already tracked elsewhere in the project's own documents):

1. **Criterion 3's literal "PreToolUse hook" wording is not yet true**, by design (D-41), until
   Phase 5 wires an agent that can trigger one. Already reflected in `REQUIREMENTS.md`'s unchecked
   REQ-001 box; not re-opened here, only made explicit against the ROADMAP text that was not itself
   amended.
2. **No `metrics_timeseries` row exists yet for the one live Instagram post**, because the daily
   collector's next scheduled run (2026-09-01 04:15 UTC) is later than this verification. The
   mechanism is proven registered, running in production, and correct by test; this is a timing
   fact that will resolve itself on the next cron cycle, not an implementation gap.

Both are documented here for completeness rather than scored as failures, consistent with this
project's own evidence discipline (CLAUDE.md: "if something looks wrong, say so; do not silently
deviate" — applies equally to a verifier silently omitting a caveat as to an executor silently
deviating).

---

## Addendum, 2026-09-01 — the Criterion 5 timing caveat, resolved by observation

The report's one open caveat was that no `metrics_timeseries` row existed for the live post,
attributed to timing rather than to a defect. That was a prediction. It has now been checked
against production, read-only, and the prediction held — with one correction and one genuinely
new fact.

**What the cycle actually did** (`events`, production, read 2026-09-01):

```
2026-09-01 02:15:04  metrics.pending    {'platform': 'instagram', 'publication_id': 2}
2026-09-01 02:15:04  metrics.collected  {'due': 1, 'considered': 1, 'pending': 1,
                                         'collected': 0, 'failed': 0, 'rows_written': 0,
                                         'aborted': None, 'deferred': False}
```

The live publication was **considered** and was **due**, and the provider answered `pending` —
Zernio's HTTP 202 "accepted, still syncing". `failed: 0`. `metrics_timeseries` still holds zero
rows.

**This is the designed behaviour, now observed live for the first time.** `connectors/ports.py`
makes `pending` a first-class outcome rather than an exception precisely so a collector cannot
treat "come back later" and "this failed" identically — collapsing them would let D-43's gap
detector record a permanent-looking gap for a reading that was merely early. Until today that
reasoning had only ever run against a fake. It has now run against a real 202 for a real post,
and the collector did the right thing with it.

**Not a correction after all — a units mismatch, and worth keeping.** The cycle fired at
**02:15 UTC** while this report said 04:15. Neither number is wrong: `METRICS_HOUR = 4`
(`metrics/collector.py:195`) is correct, and `scheduler.add_job(..., trigger="cron", ...)`
(`orchestrator/scheduler.py:151-157`) passes **no `timezone=`**, so APScheduler uses the
machine's local zone — +0200 here. 04:15 local *is* 02:15 UTC, and `events.ts` stores UTC. The
report compared a local-time constant against a UTC timestamp.

The latent consequence, recorded rather than fixed: because the trigger is local-time, the UTC
firing moment **moves by an hour across DST**. Harmless for a daily cadence — nothing here
depends on a fixed UTC offset — but any future check that asserts a UTC firing time will break
twice a year, and the failure will look like a missed job rather than a clock change.

**What this does NOT yet prove**, and must not be read as proving: that a metrics row is ever
written. `pending` resolving into real numbers is still unobserved. If it stays `pending`
indefinitely, D-43's gap detector should eventually fire — and *that* firing, or a first real
row, is the observation that finally closes Criterion 5 end to end. Re-check after the next
cycle or two.

**Unrelated minor observation, not chased:** `metrics.collected` events exist for 08-29, 08-31
and 09-01 but not 08-30, against a daily cadence. Most likely the desktop was simply off — this
is a machine that sleeps — but it is recorded here rather than assumed, because "the job silently
did not run" and "the machine was off" look identical from inside the database.

---

*Verified: 2026-08-31*
*Verifier: Claude (gsd-verifier)*
*Addendum: 2026-09-01, live read-only production check*
