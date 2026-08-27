---
phase: 02-publish-path
plan: 03
subsystem: publishing
tags: [payload-builders, ai-disclosure, capability-probes, req-002, req-029, req-032, zernio, evidence-discipline]

# Dependency graph
requires:
  - phase: 02-publish-path
    provides: "02-01's publish/guard.py (the D-41 single gate being extended), connectors/ports.PlatformError, connectors/fakes/fake_zernio.py's transcribed disclosure mapping, ops/submit.py's build_post_info"
  - phase: 01-foundations-and-ops-skeleton
    provides: "db/migrate.py runner + migration file style, db/client.py D-05 chokepoint and log_event, ops/store_secret.py CLI pattern, tests/conftest.py fixtures, db/spend_guard.py fail-closed-by-inheritance precedent"
provides:
  - "db/migrations/004_capability_probes.sql — probe-then-trust flag storage with evidence NOT NULL by design"
  - "ops/record_probe.py — operator CLI (record / --list / --revoke) plus record_probe/delete_probe/list_probes as an importable insert path"
  - "connectors/payload_builders.py — build_tiktok_post_info / build_instagram_post_info / build_facebook_post_info, refusing to construct a non-compliant payload at all"
  - "publish.guard.capability_probe_passed(conn, platform, capability, media_type) — the single DB-backed probe read, exported for plan 02-08's production wiring"
  - "publish/guard.py refusal family: VisibilityNotSet, VisibilityNotProbed, CapabilityNotProbed, DisclosureNotProbed, with machine-readable reasons"
  - "tests/conftest.py clean_capability_probes — probe isolation that restores operator evidence rather than truncating it"
affects: [02-04 live Zernio client, 02-07 live D-32 probe run, 02-08 production wiring of builders into ops/submit.py, 03 generation (C2PA manifest must match provenance_type), 05 agent publish tool + REQ-008 hook guard on capability_probes]

actuals:
  tokens: 28000
  tasks: 3
  commits: 3

# Tech tracking
tech-stack:
  added: []
  patterns:
    - "Probe-then-trust generalized: a capability_probes row with mandatory evidence is what lifts a refusal, read at call time so recording or revoking needs no restart"
    - "Two-layer invariant enforcement: the builder refuses to CONSTRUCT a non-compliant payload, the guard refuses to PUBLISH one — neither makes the other redundant"
    - "Probe booleans, not connections, cross into the builders: one DB read in the guard, so builder and guard cannot disagree about what was observed"
    - "Dotted disclosure paths (provenance_info.is_gen_ai) resolved by an explicit walker requiring `is True`, never truthiness"
    - "Per-media-type gating derived from the payload itself, so the D-41 guard signature stays unchanged"

key-files:
  created:
    - db/migrations/004_capability_probes.sql
    - ops/record_probe.py
    - connectors/payload_builders.py
    - tests/test_facebook_payload.py
    - tests/test_disclosure_guard.py
    - tests/test_visibility_probe.py
  modified:
    - publish/guard.py
    - connectors/fakes/fake_zernio.py
    - ops/submit.py
    - tests/conftest.py

key-decisions:
  - "RESEARCH Open Question 2's absence-based finding is WITHDRAWN, not hedged: fake_zernio's `facebook: None` becomes `provenance_info.is_gen_ai` [V], and the remaining unknown is whether Zernio FORWARDS it — which is what the ai_disclosure probe answers"
  - "DisclosureNotProbed subclasses BOTH CapabilityNotProbed and DisclosureNotSet, so `except DisclosureNotSet` also refuses the case where the disclosure mechanism is unproven; VisibilityNotProbed deliberately does NOT, because visibility and disclosure need different operator responses"
  - "A new VisibilityNotSet refusal was added: once a public_visibility probe row exists, 'not SELF_ONLY' stops refusing, so a payload naming no privacy_level would sail through the door D-32 just opened"
  - "The guard derives media_type from post_info rather than taking a new parameter — D-41 marks the signature costly to change, and a parameter could be passed inconsistently with the payload it describes"
  - "A Facebook post is gated per media type PRESENT in mediaItems; a mixed carousel is two claims and needs both probed, because Meta's docs split exactly there ([V] on /photos, [V-negative] on /videos)"
  - "ops/submit.build_post_info refuses tiktok and facebook outright instead of building a minimal payload — for those two, 'minimal' and 'compliant' are mutually exclusive"
  - "publish/guard.py restates PRIVACY_LEVELS rather than importing it from connectors/: an enforcement layer that depends on the layer it enforces can be disarmed by editing the latter. A test compares the two copies"
  - "capability_probes is NOT added to conftest's truncate lists; a fixture snapshots and restores instead, because those rows are human observations the suite would otherwise destroy against the live Supabase project"

patterns-established:
  - "Evidence-required writes: an operator CLI that refuses an empty --evidence and reports a duplicate rather than overwriting an earlier observation"
  - "Revocation is unguarded on purpose — the direction that refuses MORE must never be made harder than the direction that permits"
  - "Vocabulary tuples carry [V]/[CITED]/[M]/[V-negative] provenance inline so the evidence tag survives the hop into code"

requirements-completed: [REQ-002, REQ-029, REQ-032]

coverage:
  - id: D1
    description: "Every outbound payload for every platform carries that platform's disclosure field true (isAiGenerated / video_made_with_ai / provenance_info.is_gen_ai) or the build and the guard both refuse"
    requirement: REQ-002
    verification:
      - kind: unit
        ref: "tests/test_disclosure_guard.py#test_the_disclosure_flag_cannot_be_unset_or_falsified"
        status: pass
      - kind: integration
        ref: "tests/test_disclosure_guard.py#test_rejects_missing_disclosure"
        status: pass
      - kind: integration
        ref: "tests/test_disclosure_guard.py#test_a_flat_provenance_key_does_not_count_as_disclosure"
        status: pass
      - kind: unit
        ref: "tests/test_disclosure_guard.py#test_facebook_provenance_is_set_and_cannot_be_falsified"
        status: pass
    human_judgment: false
  - id: D2
    description: "The TikTok payload builder pins privacy_level to SELF_ONLY until the D-32 capability probe row exists; passing flips a stored flag, not a code path"
    requirement: REQ-032
    verification:
      - kind: integration
        ref: "tests/test_visibility_probe.py#test_recording_the_probe_flips_the_outcome_with_no_restart"
        status: pass
      - kind: unit
        ref: "tests/test_visibility_probe.py#test_builder_refuses_non_self_only_until_the_probe_boolean_is_true"
        status: pass
    human_judgment: false
  - id: D3
    description: "Each of the three non-SELF_ONLY privacy enum values is refused while the probe flag is unset; SELF_ONLY passes [edge REQ-032/adjacency]"
    requirement: REQ-032
    verification:
      - kind: integration
        ref: "tests/test_visibility_probe.py#test_guard_refuses_every_non_self_only_level_while_unprobed"
        status: pass
      - kind: integration
        ref: "tests/test_visibility_probe.py#test_guard_permits_self_only_while_unprobed"
        status: pass
    human_judgment: false
  - id: D4
    description: "A TikTok post_info with privacy_level absent is refused, never defaulted [edge REQ-032/empty]"
    requirement: REQ-032
    verification:
      - kind: unit
        ref: "tests/test_visibility_probe.py#test_builder_refuses_an_absent_privacy_level"
        status: pass
      - kind: integration
        ref: "tests/test_visibility_probe.py#test_guard_refuses_a_payload_that_names_no_valid_privacy_level"
        status: pass
    human_judgment: false
  - id: D5
    description: "The probe-flag check reads capability_probes at publish time, not import time — flipping or revoking the flag needs no process restart [edge REQ-032/ordering]"
    requirement: REQ-032
    verification:
      - kind: integration
        ref: "tests/test_visibility_probe.py#test_recording_the_probe_flips_the_outcome_with_no_restart"
        status: pass
    human_judgment: false
  - id: D6
    description: "A Facebook payload whose post medium is a link is refused at build time; a URL inside caption text is permitted [edge REQ-029/adjacency]"
    requirement: REQ-029
    verification:
      - kind: unit
        ref: "tests/test_facebook_payload.py#test_rejects_link_post"
        status: pass
      - kind: unit
        ref: "tests/test_facebook_payload.py#test_rejects_a_media_item_whose_type_is_link"
        status: pass
      - kind: unit
        ref: "tests/test_facebook_payload.py#test_caption_url_permitted"
        status: pass
    human_judgment: false
  - id: D7
    description: "A Facebook payload with no mediaItems is refused — text-only and link-only posts cannot be built [edge REQ-029/empty]"
    requirement: REQ-029
    verification:
      - kind: unit
        ref: "tests/test_facebook_payload.py#test_rejects_empty_media_items"
        status: pass
    human_judgment: false
  - id: D8
    description: "Link-post rejection fires at payload-build time, before the guard and before any Zernio call [edge REQ-029/ordering]"
    requirement: REQ-029
    verification:
      - kind: unit
        ref: "tests/test_facebook_payload.py#test_rejection_happens_at_build_time"
        status: pass
    human_judgment: false
  - id: D9
    description: "A Facebook publish is refused by the guard until an ai_disclosure probe row is observed working for that media type; a TikTok photo publish is refused likewise until video_made_with_ai is confirmed to apply to photo posts (Assumption A2)"
    requirement: REQ-002
    verification:
      - kind: integration
        ref: "tests/test_disclosure_guard.py#test_facebook_disclosure_path"
        status: pass
      - kind: integration
        ref: "tests/test_disclosure_guard.py#test_tiktok_photo_refused_until_probed"
        status: pass
      - kind: integration
        ref: "tests/test_disclosure_guard.py#test_a_facebook_photo_probe_does_not_lift_facebook_video"
        status: pass
      - kind: integration
        ref: "tests/test_disclosure_guard.py#test_a_mixed_facebook_carousel_needs_both_media_types_probed"
        status: pass
    human_judgment: false
  - id: D10
    description: "capability_probes exists with the exact column set and UNIQUE constraint, migrates idempotently, and rows require non-empty evidence"
    verification:
      - kind: other
        ref: ".venv/Scripts/python.exe -m db.migrate (twice: applied 004, then 'no pending migrations'); information_schema column + pg_constraint check"
        status: pass
      - kind: integration
        ref: "tests/test_visibility_probe.py#test_a_probe_row_cannot_be_recorded_without_evidence"
        status: pass
    human_judgment: false
  - id: D11
    description: "The operator CLI records, lists and revokes probes, refusing empty evidence and reporting a duplicate rather than overwriting an earlier observation"
    verification:
      - kind: manual_procedural
        ref: ".venv/Scripts/python.exe -m ops.record_probe --list (empty state message); record -> duplicate -> --revoke round trip run by hand this session; empty --evidence exits 1"
        status: pass
    human_judgment: true
    rationale: "The importable insert path (record_probe/delete_probe) is covered by tests, but no automated test drives this CLI's argv surface. A human should exercise it directly at plan 02-07, because that is the moment its output is the basis for lifting the D-32 cap on a live account — and the wording of the flag-state print is what the operator will be reading when they decide."
  - id: D12
    description: "02-01's REQ-001 crash battery and the FAKES matrix still pass unchanged — the D-41 guard signature is unbroken by the extension"
    requirement: REQ-002
    verification:
      - kind: integration
        ref: ".venv/Scripts/python.exe -m pytest tests/test_publish_idempotency.py tests/test_fakes.py -q (203 passed with the new files)"
        status: pass
      - kind: unit
        ref: "tests/test_disclosure_guard.py#test_the_fake_and_the_guard_still_name_the_same_disclosure_field"
        status: pass
    human_judgment: false

# Metrics
duration: 31 min
completed: 2026-08-27
status: complete
---

# Phase 2 Plan 03: Invariants made structural Summary

**REQ-002, REQ-029 and REQ-032 stopped being rules people follow and became code paths that refuse: three payload builders that cannot construct a non-compliant payload, an evidence-required `capability_probes` table, and a guard that reads it at call time so a Facebook or TikTok-photo publish is refused until somebody has actually watched the disclosure work.**

## Performance

- **Duration:** 31 min
- **Started:** 2026-08-27T16:44:00Z
- **Completed:** 2026-08-27T17:14:52Z
- **Tasks:** 3
- **Files modified:** 10 (6 created, 4 modified)

## Accomplishments

- **REQ-029 is now structurally unsatisfiable to violate.** D-31 routes Facebook through Zernio, which removed the one thing that used to enforce this for us: Meta's own API shape. `build_facebook_post_info` refuses a top-level `link`/`url`/`link_attachment`/`linkUrl`, refuses a media item whose `type` is `link`, and refuses a payload with no `mediaItems` at all — because a Facebook post with no media is text-only or link-only, which is the same requirement approached from the other side. A URL inside caption *text* still builds, and a test says so: REQ-029 is about the post's MEDIUM, and a builder that grepped captions would be enforcing a rule nobody wrote while the real one stayed defeatable by spelling.

- **The `[M]` never became a fact.** Zernio's "no separate approval required" is vendor marketing about how TikTok treats its own client, and D-29's entire premise rests on it. Nothing in this plan promotes it. `privacy_level` is never defaulted — not even to the safe value, because defaulting turns a decision into a convenience nobody has to think about — and any non-`SELF_ONLY` level is refused at both layers until a `('tiktok','public_visibility')` row exists. The row requires non-empty evidence at the schema *and* in code, since Postgres would accept `''` and an empty string is the same lie with better manners.

- **Open Question 2 is resolved by withdrawal, not by hedging.** The earlier "no Facebook disclosure field found" was an absence-based finding checked against Zernio's docs and Meta's *policy* pages; a direct read of Meta's Graph API reference found `provenance_info` on the Page `/photos` edge `[V]`, with `is_gen_ai` and `provenance_type` both required. So `fake_zernio`'s `facebook: None` is gone. What remains unknown is a *different* claim — whether Zernio **forwards** it — and that one is `[M]`, unobserved, and is exactly what the `ai_disclosure` probe answers. The field is wired as if forwarded; until a probe row exists the guard refuses the publish. REQ-002 was not amended.

- **Probe-then-trust is a stored flag, proven both ways in one process.** `test_recording_the_probe_flips_the_outcome_with_no_restart` refuses a `PUBLIC_TO_EVERYONE` publish, records the probe, permits the same publish on the same connection with nothing reimported, then revokes the row and watches the refusal come back. The revocation half is the half that matters: a cached `True` would mean an operator who discovers their observation was wrong cannot actually take the permission away until the next reboot.

- **The guard grew three refusals without growing its signature.** D-41 marks `enforce_publish_invariants` costly to change because Phase 5's `PreToolUse` hook is written against it. Everything the new gates need — `privacy_level`, `media_type`, `mediaItems` — was already inside `post_info`, so the guard reads the payload it was handed rather than taking a parameter a future caller could pass inconsistently with it.

## Task Commits

1. **Task 1: capability_probes migration + record-probe CLI** — `53750f0` (feat)
2. **Task 2: Per-platform payload builders** — `b0334ad` (feat)
3. **Task 3: Guard extension — all-platform disclosure + probe-gated refusals** — `d167016` (feat)

## Files Created/Modified

- `db/migrations/004_capability_probes.sql` — `capability_probes(platform, capability, media_type, verified_at, evidence)` with `UNIQUE (platform, capability, media_type)`. The header states what a row *means* (one observation, not a config switch), what the two Phase-2 capabilities are, that only the operator writes here, and why `evidence` is `NOT NULL`.
- `ops/record_probe.py` — record / `--list` / `--revoke`, refusing empty evidence, reporting a duplicate instead of overwriting, logging `capability.probe_recorded` and `capability.probe_revoked`. `record_probe` / `delete_probe` / `list_probes` are importable so tests and 02-07 drive the same insert path the operator does.
- `connectors/payload_builders.py` — the three builders plus `PRIVACY_LEVELS`, `TIKTOK_FIELDS`, `INSTAGRAM_FIELDS`, `FACEBOOK_PROVENANCE_TYPES`, `LINK_MEDIUM_KEYS`, each carrying its provenance tag inline.
- `publish/guard.py` — `DISCLOSURE_FIELDS` for all three platforms with Facebook on a dotted path; `_disclosed()`; `capability_probe_passed()`; `_facebook_media_types()`; `_enforce_probe_gates()`; `VisibilityNotSet`, `VisibilityNotProbed`, `CapabilityNotProbed`, `DisclosureNotProbed`.
- `connectors/fakes/fake_zernio.py` — Facebook's `None` withdrawn, dotted-path boundary re-check kept independent of the guard's copy.
- `ops/submit.py` — `BUILDER_REQUIRED_PLATFORMS`; `build_post_info` refuses TikTok and Facebook and names the module that can build them.
- `tests/conftest.py` — `clean_capability_probes`, the suite's one snapshot-and-restore fixture.
- `tests/test_facebook_payload.py` (12 tests), `tests/test_disclosure_guard.py` (43), `tests/test_visibility_probe.py` (19).

## Decisions Made

1. **`DisclosureNotProbed` inherits from both `CapabilityNotProbed` and `DisclosureNotSet`.** The second parent is `PlatformUnknown`'s argument reused: a caller writing the obvious `except DisclosureNotSet` must also refuse the case where the disclosure *mechanism* is unproven, or the honest answer becomes the one that publishes. `reason` stays distinct because the two need different responses — `disclosure_not_set` is a payload bug someone fixes in code, `disclosure_not_probed` is a fact about the world someone has to go and observe.
2. **`VisibilityNotProbed` deliberately does NOT inherit from `DisclosureNotSet`.** Collapsing them would make an operator page about a silently-private post read as a compliance failure. Asserted by a test, so the separation cannot be tidied away later.
3. **The guard restates `PRIVACY_LEVELS` instead of importing it from `connectors/`.** An enforcement layer that depends on the layer it enforces against can be disarmed by editing the latter. Two copies is the cost; `test_the_guard_and_the_builder_agree_on_the_privacy_enum` pays it.
4. **`media_type='any'` in a probe row satisfies every media type; a specific row satisfies only itself.** That is the migration's stated meaning of 'any', and the plan's `media_type-or-'any'` wording. The risk — an operator recording `any` after observing only video — is mitigated by the CLI's `--media-type` help and the migration header, not by a second knob, because a knob the builder and the guard could set differently is the exact disagreement the single-read design exists to prevent.
5. **Instagram is gated by nothing, and that asymmetry is deliberate.** `isAiGenerated` is documented to cover feed posts, Reels, Stories and carousels `[CITED]` — there is no unobserved media type. Gating it too would be caution wearing evidence's clothes, which is the same category error as laundering an `[M]`, pointed the other way.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 3 - Blocking] `fake_zernio.DISCLOSURE_FIELDS` had `facebook: None`, which the drift test compares against the guard's mapping**
- **Found during:** Task 3 (adding Facebook to the guard's `DISCLOSURE_FIELDS`)
- **Issue:** `test_the_fake_and_the_guard_name_the_same_disclosure_field` (02-01) iterates the guard's mapping and asserts the fake agrees. Task 3 teaches the guard Facebook's field, so the fake's recorded `None` became a contradiction — and its flat `post_info.get(field)` boundary check could not have resolved a nested path anyway.
- **Fix:** Set `facebook: "provenance_info.is_gen_ai"` with the withdrawal reasoning written into the comment (the earlier finding was checked against the wrong sources, not merely incomplete), and gave the fake its own independent `_disclosed()` walker — independent on purpose, since importing the guard's would make the fake agree with the guard even when the guard is wrong, which is the one case the duplication exists to catch.
- **Files modified:** `connectors/fakes/fake_zernio.py`
- **Verification:** `test_the_fake_and_the_guard_still_name_the_same_disclosure_field`, full `FAKES` matrix
- **Committed in:** `d167016`

**2. [Rule 2 - Missing Critical] `ops/submit.build_post_info` would have started building TikTok and Facebook payloads the moment the guard learned those platforms**
- **Found during:** Task 3
- **Issue:** That helper builds `{disclosure_field: True, caption: ...}` for any platform in `DISCLOSURE_FIELDS`. With the mapping widened, it would have produced a TikTok payload with no `privacy_level` (REQ-032's cap decided by the platform) and a Facebook payload with no `mediaItems` (the text-or-link post REQ-029 forbids) — invariants weakened as a side effect of teaching the guard more.
- **Fix:** `BUILDER_REQUIRED_PLATFORMS` refuses both outright, naming the invariant a minimal payload would omit and pointing at `connectors/payload_builders.py`. For those two, "minimal" and "compliant" are mutually exclusive, so the only honest minimum is a refusal.
- **Files modified:** `ops/submit.py`
- **Verification:** `test_the_payload_builder_cannot_build_an_undisclosed_payload` (02-01) still passes, now for a stated reason rather than an accident of the mapping being short
- **Committed in:** `d167016`

**3. [Rule 2 - Missing Critical] Nothing refused a TikTok payload that named no `privacy_level` at all**
- **Found during:** Task 3 (writing the probe-flip test)
- **Issue:** The plan's guard gate is "not SELF_ONLY → require the probe row". While unprobed that also refuses an absent level, so the hole is invisible — but the *moment* a `public_visibility` row exists, "not SELF_ONLY" stops refusing and a payload with no level sails through, letting TikTok choose the visibility. The silent-visibility failure D-32 exists to catch, arriving through the door D-32 just opened.
- **Fix:** `VisibilityNotSet` (reason `visibility_not_set`), checked before the probe gate and unaffected by it.
- **Files modified:** `publish/guard.py`
- **Verification:** `test_guard_refuses_a_payload_that_names_no_valid_privacy_level` asserts the refusal *survives* recording the probe; mutation G2 turns it red
- **Committed in:** `d167016`

**4. [Rule 2 - Missing Critical] Test isolation for `capability_probes` would have destroyed operator evidence**
- **Found during:** Task 3
- **Issue:** The suite runs against the operator's live Supabase project and `tests/conftest.py` truncates real tables by design. Adding `capability_probes` to `OPS_TABLES` would make every test run delete rows that can only be recreated by publishing another live post and looking at it from a logged-out browser. The gate would re-arm (the safe direction) but the *evidence* would be gone, leaving the operator to re-record from memory — which is a path to exactly the unevidenced flag the `NOT NULL` column exists to prevent.
- **Fix:** `clean_capability_probes` snapshots, clears, yields, restores. The suite's one restore-after fixture, documented as the exception that proves the clean-before rule: the rows put back are not this test's leftovers, they are somebody else's evidence.
- **Files modified:** `tests/conftest.py`
- **Verification:** probe rows survive a full-suite run; the fixture asserts it shares a connection with `clean_b5_tables` so the guard genuinely reads what the test wrote
- **Committed in:** `d167016`

**5. [Rule 2 - Missing Critical] "media_type-or-'any'" did not say where Facebook's media_type comes from**
- **Found during:** Task 3
- **Issue:** A Facebook payload carries no `media_type` field. Picking one arbitrarily (or defaulting to `'any'`) would let a probe recorded for photos permit a video — and Meta's own documentation splits exactly there: `provenance_info` is on the `/photos` edge `[V]` and appears in no writable parameter list for `/videos` or the Reels finish phase `[V-negative]`. Inferring across that boundary would be inventing a generalization the primary source refuses to make.
- **Fix:** `_facebook_media_types()` derives every distinct type present in `mediaItems` (normalising Zernio's `image` to the probe vocabulary's `photo`, in one place, so an operator never has to guess which word to record under). A mixed carousel is two claims and needs both probed; an undeterminable payload falls back to requiring an explicit `'any'` row.
- **Files modified:** `publish/guard.py`
- **Verification:** `test_a_facebook_photo_probe_does_not_lift_facebook_video`, `test_a_mixed_facebook_carousel_needs_both_media_types_probed`; mutation G6 turns them red
- **Committed in:** `d167016`

**6. [Rule 2 - Missing Critical] TikTok's two legal-confirmation fields could be overridden off**
- **Found during:** Task 2
- **Issue:** `content_preview_confirmed` and `express_consent_given` are documented REQUIRED legal confirmations `[CITED]`, not our own policy — but `**overrides` would have let a caller unset them, producing a payload we would have no defence for having sent.
- **Fix:** Refused with the same shape as the disclosure override.
- **Files modified:** `connectors/payload_builders.py`
- **Verification:** `test_tiktok_legal_confirmations_are_always_set_and_cannot_be_unset`
- **Committed in:** `b0334ad`

**7. [Rule 3 - Blocking] f-string SQL composition in the new ops module**
- **Found during:** Task 1 (self-review before committing)
- **Issue:** `record_probe.py` composed a shared `_SELECT_COLUMNS` constant into three queries. The AST tripwire scopes its f-string-SQL check to `db/` and so passed — but CONTEXT's "parameterized queries only" is stated as a project-wide convention, and "safe because of where the value happens to come from" is the reasoning that stops being true after someone edits it.
- **Fix:** Column lists written out literally in each query, following `db/outbox.py:243-251`'s two-literal-queries precedent, with the reasoning recorded where the constant used to be.
- **Files modified:** `ops/record_probe.py`
- **Verification:** `tests/test_permission_discipline.py` green; no f-string reaches any SQL string in the module
- **Committed in:** `53750f0`

---

**Total deviations:** 7 auto-fixed (2 blocking, 5 missing-critical).
**Impact on plan:** No scope creep. Two were mechanical consequences of Task 3 widening the guard's platform knowledge; four closed structural gaps the plan's own must-haves imply but did not enumerate — three of which (deviations 2, 3, 5) would each have *weakened* an invariant as a side effect of strengthening another; one was a convention the plan's literal wording did not cover. Every task, acceptance criterion and verification command is satisfied as written.

## Mutation Verification

Per the project's mutation-verified discipline (a regression test that has never failed is a guess), each invariant test was confirmed to FAIL with its rule removed and pass with it restored. Mutations applied one at a time from a scratch driver that restores the source in a `finally` block; `grep -c MUTATION` returns 0 on both files afterwards.

| # | Mutation | Tests that turned red |
|---|----------|----------------------|
| 1 | `payload_builders`: link-medium check removed | `test_rejects_link_post` (4 params) |
| 2 | `payload_builders`: empty-media check removed | `test_rejects_empty_media_items` (3 params) |
| 3 | `payload_builders`: `privacy_level` defaulted to SELF_ONLY instead of refused | `test_builder_refuses_an_absent_privacy_level` (2 params) |
| 4 | `payload_builders`: disclosure override ignored rather than refused | `test_the_disclosure_flag_cannot_be_unset_or_falsified` (14 params) |
| 5 | `payload_builders`: Facebook disclosure probe gate removed | `test_facebook_is_refused_entirely_until_the_disclosure_probe_exists` |
| 6 | `payload_builders`: TikTok photo disclosure gate removed | `test_tiktok_photo_is_refused_until_the_photo_disclosure_probe_exists` |
| 7 | `guard`: visibility probe gate removed | 6 tests in `test_visibility_probe.py` |
| 8 | `guard`: `VisibilityNotSet` check removed | 3 tests in `test_visibility_probe.py` |
| 9 | `guard`: Facebook disclosure gate removed | 3 tests in `test_disclosure_guard.py` |
| 10 | `guard`: TikTok photo gate removed | `test_tiktok_photo_refused_until_probed` |
| 11 | `guard`: `_disclosed` resolved by truthiness instead of `is True` | 4 tests in `test_disclosure_guard.py` |
| 12 | `guard`: `capability_probe_passed` ignores `media_type` | 4 tests in `test_disclosure_guard.py` |
| 13 | `guard`: `capability_probe_passed` ignores `platform` | 7 tests in `test_visibility_probe.py` |

## Verification Results

| Check | Result |
|---|---|
| `.venv/Scripts/python.exe -m db.migrate` (first run) | `applied 1 migration(s): + 004_capability_probes.sql` |
| `.venv/Scripts/python.exe -m db.migrate` (second run) | `no pending migrations` — idempotent |
| `information_schema.columns` / `pg_constraint` on `capability_probes` | exact column set; `UNIQUE (platform, capability, media_type)` present |
| `.venv/Scripts/python.exe -m ops.record_probe --list` | empty-state message naming the three refusals still in force |
| `ops.record_probe` with empty `--evidence` | exit 1, `REFUSED:` |
| `pytest tests/test_facebook_payload.py tests/test_disclosure_guard.py -x -q` (task 2) | 40 passed |
| `pytest tests/test_visibility_probe.py tests/test_disclosure_guard.py tests/test_publish_idempotency.py -x -q` (task 3) | 92 passed |
| `pytest -q` (full suite) | **641 passed**, 0 failed (baseline 553 after 02-01) |

## Known Stubs

None. The Facebook disclosure path is not a stub: it is wired end to end and refused by a probe gate, which is the designed behaviour under the operator's 2026-08-27 decision, not an unfinished edge. The pre-existing `PLACEHOLDER` markers in `connectors/fakes/fake_zernio.py` (Zernio's response and error envelopes, RESEARCH Open Question 7) are unchanged by this plan and remain tracked against 02-01; this plan grounded the *field vocabularies*, which is what it was scoped to ground — the envelopes still need a live response.

## Issues Encountered

- **A mutation driver crashed mid-run and left a mutated builder on disk.** The first mutation script invoked `.venv/Scripts/python.exe` by relative path from a shell whose working directory had reset, so `subprocess.run` raised `FileNotFoundError` *after* the mutated source had been written and *before* the restore. Caught immediately because a backup had been taken first, and the file was restored from it and re-verified with `grep -c MUTATION`. The rewritten driver restores in a `finally` block and uses absolute paths. Worth recording because the failure mode is quiet: had the plan ended there, a deliberately broken invariant would have been committed under a green-looking commit message.

## Threat Flags

None. The two trust boundaries this plan crosses are in its own register — `payload builder -> Zernio` (T-02-07, closed by the build-time link rejection) and `operator CLI -> capability_probes` (T-02-03/T-02-12/T-02-13, closed by mandatory evidence and by rows being writable only through `ops/record_probe.py`). One new table was added and it is documented as operator-write-only; **T-02-13's forward obligation stands: Phase 5 must add the hook-level guard when agents arrive**, because a probe row lifts a refusal and an agent that could write one could lift its own gates. No new network endpoint, auth path or file-access pattern was introduced.

## User Setup Required

None for this plan's code. **Note for plan 02-07:** the three probe-gated capabilities are all currently unrecorded, which is the correct default state — `python -m ops.record_probe --list` prints exactly which refusals are in force. Recording any of them requires a live observation, not a decision.

## Next Phase Readiness

**Ready.**

- **02-08 (production wiring)** has the contract it was promised: `publish.guard.capability_probe_passed(conn, platform, capability, media_type)` is stable and exported, and the builders take the resulting booleans. Wire it in `ops/submit.py` so builder and guard read the probe once, from one place. `BUILDER_REQUIRED_PLATFORMS` in `ops/submit.py` is the marker for where the real builders replace the minimal helper.
- **02-07 (live probe)** writes through `ops/record_probe.py`. The D-32 probe is the only thing that can settle the audited-client `[M]`, and its evidence must describe a logged-out view — the CLI will accept any non-empty string, so the discipline lives in the operator's hands at that moment.
- **02-04 (live Zernio client)** should carry a third independent transcription of the disclosure field names, matching the fake's precedent, and the drift test extended to compare all three.
- **Phase 3 (generation)** now has a concrete contract to meet: `provenance_type` is declared as `C2PA`, which is a claim only true if the C2PA manifest REQ-002 requires is actually embedded in the bytes. The two must agree.

**Unproven against reality, and named as such:** every assertion here is against fakes and an empty probe table. Whether Zernio forwards `provenance_info`, whether `video_made_with_ai` applies to photo carousels, and whether a `PUBLIC_TO_EVERYONE` post lands publicly visible are all still `[M]`. That is the design working — each is refused closed until observed — but none of them is answered by this plan.

## Self-Check: PASSED

All six created files exist on disk (`db/migrations/004_capability_probes.sql`, `ops/record_probe.py`, `connectors/payload_builders.py`, `tests/test_facebook_payload.py`, `tests/test_disclosure_guard.py`, `tests/test_visibility_probe.py`), all four modified files exist, and all three task commits are present in git history (`53750f0`, `b0334ad`, `d167016`). Every plan-level `<verification>` command and every task `<acceptance_criteria>` was executed and passed; results are in the Verification Results table above.

---
*Phase: 02-publish-path*
*Completed: 2026-08-27*
