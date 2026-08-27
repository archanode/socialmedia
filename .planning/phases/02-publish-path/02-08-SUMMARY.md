---
phase: 02-publish-path
plan: 08
subsystem: publish
tags: [zernio, supabase-storage, payload-builders, capability-probes, outbox, req-029]

# Dependency graph
requires:
  - phase: 02-01
    provides: ops/submit.py run_submit + publish/orchestrator.py publish_item, the injectable edges
  - phase: 02-03
    provides: connectors/payload_builders.py and publish/guard.py capability_probe_passed
  - phase: 02-04
    provides: connectors/zernio_client.ZernioPublisher (account_id, platform)
provides:
  - "post_info_for(): ops/submit.py's single post_info construction site, dispatching to the 02-03 builders"
  - "REQ-029 link-post rejection enforced on the production publish path, pinned by a spy test"
  - "probe booleans derived at submit time from capability_probe_passed, so builder and guard read one DB truth"
  - "publish/upload.py upload_asset(): UUID-keyed, upsert-idempotent Supabase Storage upload (D-34/35/36)"
  - "production_adapters(): one ZernioPublisher per (account, platform) from accounts.credential_ref, wired as run_submit's default"
  - "publish_item(attempts=...): this run's own intent marker is no longer mistaken for crash residue"
affects: [02-07 live smoke, 02-05 metrics collector, phase-03 generation, phase-05 tactics]

actuals:
  tokens: 34635
  tasks: 3
  commits: 3

tech-stack:
  added: [supabase-py storage client]
  patterns:
    - "Single construction site + spy test on the production path (not on the builder in isolation)"
    - "AST source assertion with a disk-derived forbidden-key set and a negative control"
    - "Refusal sentinel (UnconfiguredAccount) that raises on every port method, so per-channel isolation never costs a placeholder"

key-files:
  created:
    - publish/upload.py
    - tests/test_production_wiring.py
    - tests/test_upload_step.py
  modified:
    - ops/submit.py
    - publish/orchestrator.py
    - publish/guard.py

key-decisions:
  - "run_submit gained an optional media_items parameter: the media URL is only known after the upload, which runs after the guard, so a Facebook payload's mediaItems cannot be derived from the uploaded asset at build time"
  - "Both pre-approval refusals (unbuildable payload, unconfigured account) settle BEFORE approve_and_begin, so a refused channel leaves no approval, no intent marker and no upload"
  - "UnconfiguredAccount is returned in the adapters dict rather than omitted, so one channel's configuration gap cannot fail its siblings; every method raises AccountNotConfigured so it can never behave as a placeholder"
  - "upload_asset's mime_type is optional and derived from the extension, refusing when underivable — that is what lets upload_asset itself BE the orchestrator's 2-arg upload callable with no adapter lambda transforming the object key"
  - "publish.guard.facebook_media_types made public and split into facebook_media_types_of(items), so ops/submit.py derives the probed media types with the guard's own function instead of a second copy"

patterns-established:
  - "Wiring pins: a test that monkeypatches the collaborator AS RESOLVED BY the calling module and drives the production entry point, asserting the adapter received the collaborator's return value by identity"
  - "Inclusion lists are derived from disk (DISCLOSURE_FIELDS, TIKTOK_FIELDS, INSTAGRAM_FIELDS) rather than typed out, with an emptiness assertion so a derivation that silently yields nothing fails loudly"

requirements-completed: [REQ-029, REQ-002, REQ-032, REQ-001]

coverage:
  - id: D1
    description: "The production submit path constructs every post_info through connectors/payload_builders, and nowhere else"
    requirement: "REQ-002"
    verification:
      - kind: integration
        ref: "tests/test_production_wiring.py#test_submit_path_calls_builder_per_platform"
        status: pass
      - kind: unit
        ref: "tests/test_production_wiring.py#test_ops_submit_builds_no_post_info_dict_of_its_own"
        status: pass
    human_judgment: false
  - id: D2
    description: "A Facebook link post driven through the real run_submit path is refused at build time with zero side effects (REQ-029 production enforcement)"
    requirement: "REQ-029"
    verification:
      - kind: integration
        ref: "tests/test_production_wiring.py#test_facebook_link_post_refused_on_production_path"
        status: pass
    human_judgment: false
  - id: D3
    description: "Builder probe booleans come from capability_probe_passed, flipping in both directions from the DB with no restart"
    requirement: "REQ-032"
    verification:
      - kind: integration
        ref: "tests/test_production_wiring.py#test_probe_booleans_flow_from_db"
        status: pass
    human_judgment: false
  - id: D4
    description: "upload_asset uploads to the content UUID key with content-type and upsert, and a retry to the same key succeeds"
    verification:
      - kind: unit
        ref: "tests/test_upload_step.py#test_the_object_key_is_the_content_uuid_verbatim"
        status: pass
      - kind: unit
        ref: "tests/test_upload_step.py#test_a_retried_upload_to_the_same_key_succeeds"
        status: pass
      - kind: unit
        ref: "tests/test_upload_step.py#test_both_mandatory_file_options_are_passed"
        status: pass
    human_judgment: false
  - id: D5
    description: "upload_asset is ops/submit.py's production default upload step; the 02-01 injectable seam still overrides it"
    verification:
      - kind: integration
        ref: "tests/test_production_wiring.py#test_production_default_upload_is_upload_asset"
        status: pass
      - kind: integration
        ref: "tests/test_production_wiring.py#test_an_injected_upload_still_overrides_the_default"
        status: pass
    human_judgment: false
  - id: D6
    description: "run_submit's default adapters are ZernioPublisher instances built per (account, platform) by production_adapters"
    requirement: "REQ-001"
    verification:
      - kind: integration
        ref: "tests/test_production_wiring.py#test_production_path_constructs_zernio_per_account"
        status: pass
      - kind: integration
        ref: "tests/test_production_wiring.py#test_production_adapters_builds_real_instances_without_any_secret"
        status: pass
    human_judgment: false
  - id: D7
    description: "A channel whose account has no credential_ref fails closed with a typed error naming the remediation; siblings unaffected"
    verification:
      - kind: integration
        ref: "tests/test_production_wiring.py#test_a_channel_with_no_credential_ref_fails_closed_without_its_siblings"
        status: pass
      - kind: unit
        ref: "tests/test_production_wiring.py#test_an_unconfigured_account_refuses_every_port_method"
        status: pass
    human_judgment: false
  - id: D8
    description: "A first publish through an adapter with no published_post_id probe (i.e. the live ZernioPublisher) succeeds instead of returning needs_operator"
    requirement: "REQ-001"
    verification:
      - kind: integration
        ref: "tests/test_production_wiring.py#test_first_publish_succeeds_without_a_published_post_id_probe"
        status: pass
    human_judgment: false
  - id: D9
    description: "publish/upload.py ships no deletion function (D-37/REQ-010)"
    verification:
      - kind: unit
        ref: "tests/test_upload_step.py#test_the_module_ships_no_deletion_function"
        status: pass
    human_judgment: false
  - id: D10
    description: "The wired publish path works against the LIVE Zernio API and a real Supabase bucket"
    verification: []
    human_judgment: true
    rationale: "Every proof here runs against contract-grounded fakes and a stub storage client. The Zernio base URL, publish path, auth header shape and response envelope are all [ASSUMED] (02-RESEARCH A4 / Open Question 7), and no live authenticated call has been made — that is plan 02-07's job, and it is the only thing that can confirm this wiring reaches a real platform."

duration: 118 min
completed: 2026-08-27
status: complete
---

# Phase 2 Plan 08: Production wiring — builders, upload, adapters Summary

**`ops/submit.py` now builds every outbound payload through `connectors/payload_builders`, derives its probe booleans from `capability_probe_passed`, uploads through a UUID-keyed `upload_asset`, and publishes through one `ZernioPublisher` per account — each link pinned by a test that fails when the wiring is removed.**

## Performance

- **Duration:** 118 min
- **Tasks:** 3
- **Files created:** 3
- **Files modified:** 3
- **Full suite:** 783 passed (was 779 before this plan's tests; 22 new)

## Accomplishments

- **REQ-029 has production-path enforcement for the first time.** `build_facebook_post_info` is the only place link-post rejection lives, and until this plan nothing on the real entry point called it. `post_info_for()` is now `ops/submit.py`'s single construction site, and a Facebook link post driven through `run_submit` is refused before approval, before the intent marker, before the upload and before any adapter call.
- **The builder and the guard can no longer disagree about a probe.** All three probe booleans (`public_visibility`, `ai_disclosure/photo` for TikTok, `ai_disclosure/<media type>` for Facebook) are read at submit time through `publish.guard.capability_probe_passed`, and the Facebook media-type derivation calls the guard's own `facebook_media_types_of` rather than a second copy.
- **`publish/upload.py` ships the D-34/35/36 upload step** — object key equal to the content UUID verbatim, `content-type` and `upsert: "true"` both mandatory, secrets read at call time from the D-22 store, and no deletion function (D-37), asserted against the AST with a negative control.
- **`production_adapters()` exists and is actually called.** One `ZernioPublisher` per (account, platform), built from `accounts.credential_ref` in one join, wired as `run_submit`'s default. 02-07's live smoke now has wiring to run on.
- **Found and fixed a bug that would have made the live path unpublishable** — see Deviations.

## Task Commits

1. **Task 2 (module half): Supabase Storage upload step** — `1ef59b6` (feat)
2. **Task 1: wire payload builders into the production submit path** (+ Task 2's wiring half, + the Rule 1 orchestrator fix) — `a7205e7` (feat)
3. **Task 3: ZernioPublisher per account, wired as the default adapters** — `c0a7b27` (feat)

## Files Created/Modified

- `publish/upload.py` — `upload_asset(content_uuid, file_path, mime_type=None, *, client=None)`. UUID-keyed, upsert-idempotent, refuses rather than guessing a content type. No delete (D-37).
- `ops/submit.py` — `post_info_for()` (single construction site), `_facebook_disclosure_confirmed()`, `production_adapters()`, `UnconfiguredAccount`, `AccountNotConfigured`; `run_submit` gained `media_items`/`privacy_level` and production defaults for `adapter_for`/`upload`; `build_post_info()` kept but emptied of its dict literal; CLI gained `--privacy-level` and lost the typed not-wired exit.
- `publish/orchestrator.py` — `publish_item(attempts=...)` threading the freshly-committed attempt ids into `_publish_one_channel`.
- `publish/guard.py` — `facebook_media_types` made public, split into `facebook_media_types_of(items)`.
- `tests/test_production_wiring.py` — 12 tests, all driving `run_submit`.
- `tests/test_upload_step.py` — 8 tests against a stub that enforces Supabase's real duplicate-key behaviour.

## Decisions Made

**1. `run_submit` gained a `media_items` parameter; the CLI does not expose it yet.**
The Facebook builder requires non-empty `mediaItems`, but the asset's public URL does not exist until `upload_asset` runs — which is after the guard, which is after the payload. Deriving the URL at build time would need the storage secret before any side effect and would produce a URL that disagrees with whatever an injected upload returned. So media description is a caller-supplied argument. Consequence, recorded rather than hidden: **a Facebook submit through the CLI is refused at build time with the builder's own REQ-029 "no mediaItems" message.** Facebook is already unpublishable in Phase 2 for an independent reason (no `ai_disclosure` probe row), so this blocks nothing that was not already blocked — but it is a real limitation and Phase 3's generator, which knows its media set, is where it resolves.

**2. `UnconfiguredAccount` rather than omitting the channel from the adapters dict.**
The plan said "never a placeholder adapter", and this is not one: a placeholder stands in for the real thing and may appear to work, whereas every method here raises `AccountNotConfigured` naming the `UPDATE accounts SET credential_ref` remediation. Returning it (rather than omitting the key, which makes `publish_item` raise `KeyError` for the whole fan-out) is what preserves D-40 sibling isolation. `run_submit` refuses that channel before approval; the raising methods are the second line for a caller that skipped the check.

**3. `--privacy-level` on the CLI, defaulting to `SELF_ONLY`.**
The builder deliberately refuses to default `privacy_level` (REQ-032's cap is a decision, not a spelling). Something has to make the decision, so `run_submit`'s signature makes it visibly and in one place. The flag exists so an operator can raise visibility *after* recording the probe — anything above `SELF_ONLY` is still refused by both the builder and the guard until a `('tiktok','public_visibility')` row exists, which `test_probe_booleans_flow_from_db` asserts in both directions.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] First publish through any adapter without a `published_post_id` probe returned `needs_operator` forever**
- **Found during:** Task 1, while reasoning about what the real `ZernioPublisher` does on the orchestrator's recovery branch.
- **Issue:** `approve_and_begin` commits an intent marker for every channel inside the approval transaction (D-39, REQ-001's same-transaction wording). `publish_item` then reads `pending_intents` and treats *any* marker as evidence of a crashed prior attempt, so it calls `_probe_published(adapter, ...)`. The live `ZernioPublisher` deliberately implements no `published_post_id` (plan 02-04: Zernio documents no lookup by a caller-supplied reference), so `getattr` misses and `NeedsOperator` is raised. **Nothing could ever publish through the production adapter** — every first post would come back `needs_operator` with the marker left in place. It was invisible because every existing test drove a `FakeZernioPublisher`, which *does* implement the probe and answered "no post", letting the flow continue. This is precisely the gap class this plan exists to close: a production-only path that no test exercised.
- **Fix:** `publish_item` now accepts `attempts` (the `ApprovalOutcome.attempts` map `approve_and_begin` just committed). A marker whose `attempt_id` matches this run's is this run's own intent, not crash residue — the recovery probe is skipped and the attempt id is reused. Omitting `attempts` (a genuine recovery run in a fresh process) preserves the old behaviour exactly, which is why the four crash-injection tests pass unchanged.
- **Files modified:** `publish/orchestrator.py`, `ops/submit.py`
- **Verification:** `tests/test_production_wiring.py::test_first_publish_succeeds_without_a_published_post_id_probe` drives an adapter with the probe removed. Mutation-verified: with the fresh-attempt check disabled it fails and the other 11 stay green.
- **Committed in:** `a7205e7`

**2. [Rule 3 - Blocking] Task order swapped: `publish/upload.py` landed before Task 1's wiring**
- **Found during:** Task 1 setup.
- **Issue:** Task 1's acceptance requires `run_submit`'s upload default to resolve to `publish.upload.upload_asset`, which is Task 2's module. `ops/submit.py` cannot import a module that does not exist.
- **Fix:** Task 2's module + its unit tests were committed first (`1ef59b6`); Task 1's commit carries the wiring half, including `test_production_default_upload_is_upload_asset`. Task 3 followed as planned. Each commit is independently coherent and green.
- **Files modified:** none beyond the plan's own file list.
- **Verification:** full suite green after every commit.
- **Committed in:** `1ef59b6`, `a7205e7`

**3. [Rule 2 - Missing Critical] `publish.guard.facebook_media_types` promoted from private, and split**
- **Found during:** Task 1.
- **Issue:** `ops/submit.py` must decide which `ai_disclosure` probe rows a Facebook payload needs *before* the builder runs, and the guard re-derives the identical set moments later. Two independent derivations of "which media types are in here" is exactly the builder/guard disagreement this plan was written to make unrepresentable. Additionally, calling the existing `facebook_media_types(post_info)` from submit would have required wrapping the item list in a `{"mediaItems": ...}` dict — a payload-shaped dict literal in `ops/submit.py`, which this plan's own prohibition forbids and its AST scanner catches.
- **Fix:** renamed to public `facebook_media_types` and split out `facebook_media_types_of(items)`; `ops/submit.py` calls the latter. One derivation, no dict literal.
- **Files modified:** `publish/guard.py`, `ops/submit.py`
- **Verification:** `test_ops_submit_builds_no_post_info_dict_of_its_own` passes with the scanner's negative control proving it has teeth; the guard's own probe-gate tests unchanged and green.
- **Committed in:** `a7205e7`

---

**Total deviations:** 3 auto-fixed (1 bug, 1 blocking, 1 missing critical)
**Impact on plan:** No scope creep. Deviation 1 is the more valuable finding than anything the plan set out to do — it was a total production-path failure hiding behind fakes, of the exact shape the plan's `why_this_plan_exists` describes.

## Mutation Controls (all confirmed to fail before being trusted green)

| Mutation | Test that went red |
|---|---|
| `post_info_for` returns a hand-assembled `{"isAiGenerated": True, "caption": ...}` instead of calling the builder | `test_submit_path_calls_builder_per_platform`, `test_ops_submit_builds_no_post_info_dict_of_its_own` |
| `file_options` drops `upsert: "true"` | `test_a_retried_upload_to_the_same_key_succeeds`, `test_both_mandatory_file_options_are_passed` |
| `_adapters_for` returns `{}` when `adapter_for is None` (default adapter wiring deleted) | `test_production_path_constructs_zernio_per_account`, `test_a_channel_with_no_credential_ref_fails_closed_without_its_siblings` |
| Fresh-attempt check disabled in `_publish_one_channel` (bug reintroduced) | `test_first_publish_succeeds_without_a_published_post_id_probe` |

Both AST scanners carry in-test negative controls that plant an offending construct and assert the scanner finds it.

## Known Stubs

None. Every value that could not be grounded carries its existing `[ASSUMED]` / `[M]` tag from 02-03/02-04 and is unchanged by this plan. Nothing here promotes Zernio's audited-client claim, which remains `[M]` and unsettled.

## Issues Encountered

- The `tiktok` arm of `test_probe_booleans_flow_from_db` and the Task 3 spy test both initially failed for the same non-obvious reason: an unrelated refusal fired earlier in the pipeline than the one under test (the production upload default hitting a fixture path that does not exist; a `kind="image"` TikTok post needing an `ai_disclosure/photo` probe; a Facebook channel refused for a missing disclosure probe before it could reach the adapter factory). Each was fixed by making the test's own conditions minimal, not by relaxing an assertion — the second Instagram channel in the missing-`credential_ref` test exists specifically so the adapter factory is the only thing that can refuse.

## User Setup Required

None new. `supabase_url` and `supabase_service_key` were already registered in `ops/store_secret.py`'s KNOWN registry by 02-01 Task 2; the operator must have both stored before `python ops/submit.py` can upload. `.venv\Scripts\python.exe ops/store_secret.py --list` shows what is missing.

## Next Phase Readiness

- **02-07's live smoke is unblocked.** The production path now has real adapters and a real upload step; the `[ASSUMED]` Zernio base URL, publish path, auth header and response envelope are what that plan confirms or corrects, and each fails loudly (connection error, 401, or `PublishResponseUnrecognised`) rather than silently.
- **Carried limitation:** Facebook is unpublishable through the CLI — no `ai_disclosure` probe row (REQ-002, expected and correct), and no way to supply `mediaItems` from the CLI (decision 1 above). Phase 3's generator resolves the second.
- **Blocker for a real Facebook post:** the operator must observe `provenance_info` forwarded by Zernio on the wire and record it with `ops/record_probe.py`. Until then the refusal is the correct behaviour, not a defect.

---
*Phase: 02-publish-path*
*Completed: 2026-08-27*

## Self-Check: PASSED

All created files present on disk; all three task commits present in `git log`.
Plan verification re-run at close-out: `pytest -q` 783 passed;
`git grep -n "build_facebook_post_info" ops/submit.py` and
`git grep -n "ZernioPublisher" ops/submit.py` both non-empty.
