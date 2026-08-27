---
phase: 02-publish-path
plan: 04
subsystem: api
tags: [zernio, httpx, req-003, ast-tripwire, publisher-port, contract-fake, d-33]

# Dependency graph
requires:
  - phase: 02-publish-path (plan 01)
    provides: PublisherPort, PlatformError, AccountStatusUnavailable, FakeAdapterBase, the FAKES matrix, and the forward obligation on the D-14 recovery probe
  - phase: 02-publish-path (plan 03)
    provides: payload_builders' per-platform vocabularies and publish/guard.py's REQ-002 enforcement, which the fake's boundary copy is compared against
  - phase: 01-foundation
    provides: ops/secrets.py machine-scoped store, notify/telegram.py's _call template, tests/test_permission_discipline.py's AST-not-grep tripwire file
provides:
  - connectors/zernio_client.py — the live Zernio bridge transport, hand-written (D-33), three request surfaces and no fourth
  - RateLimited / AllPlatformsFailed / UrlOwnershipUnverified / PublishResponseUnrecognised — typed outcomes the collector and orchestrator branch on
  - AnalyticsResult and RateLimit relocated into connectors/ports.py as a three-layer shared shape
  - the full contract-grounded FakeZernioPublisher (three platforms, ordering enforcement, per-platform field vocabularies, 202/424 knobs)
  - the permanent REQ-003 AST tripwire over every production module, with two negative controls
  - a drift guard asserting PRODUCTION_PACKAGES matches the packages on disk
affects: [02-05 analytics collector, 02-07 first live call, 02-08 production adapter wiring, phase-05 community manager]

actuals:
  tokens: 34234
  tasks: 3
  commits: 5

tech-stack:
  added: []
  patterns:
    - "Hand-written narrow client as a governance control, not a technical preference (D-33): the tripwire passes because the methods do not exist"
    - "[ASSUMED] provenance tags at the definition site plus a module-docstring index of what is CITED vs ASSUMED"
    - "Negative controls call the REAL scanner helper, never a re-implementation"
    - "Inclusion lists are checked against the disk both ways rather than maintained by memory"

key-files:
  created:
    - connectors/zernio_client.py
    - tests/test_fake_zernio.py
  modified:
    - connectors/fakes/fake_zernio.py
    - connectors/fakes/fake_tiktok.py
    - connectors/ports.py
    - connectors/payload_builders.py
    - connectors/tiktok_oauth.py
    - tests/test_permission_discipline.py
    - .planning/phases/02-publish-path/COVERAGE.md
    - .planning/WINDOWS.md

key-decisions:
  - "The 02-01 forward obligation is resolved by NOT implementing published_post_id: Zernio documents no read surface keyed on a caller-supplied external reference, so the probe is deliberately absent and the orchestrator's getattr misses by design"
  - "AnalyticsResult and RateLimit live in connectors/ports.py, not in the live client — a fake that invented its own shape would prove nothing, and a fake importing the live client would break the D-10 sibling design"
  - "REQ-003's scan runs over every production file, not just connectors/, because a scan scoped to one package is defeated by moving a module out of it"
  - "`comment` and `message` are flagged only when the name's LEADING token is a creation verb, so reply_to_comment_on_own_post — which REQ-003 explicitly permits — stays legal"
  - "PRODUCTION_PACKAGES is now asserted against the disk: plan 02-01's publish/ escape proved a hand-maintained inclusion list decays silently"
  - "No httpx redacting log filter on the Zernio track (unlike telegram): the key rides in a header, recorded as a reasoned absence and pinned by a test asserting the key never reaches a URL"

patterns-established:
  - "Mutation verification driver contract: absolute paths, full backup before any write, restore in finally, literal MUTATION markers, and a hard error on an anchor that fails to apply"
  - "A guard on the guard: assert the scan actually reaches the named modules AND that those modules parse to non-empty trees, so a vacuous scan cannot look like a clean one"

requirements-completed: [REQ-003, REQ-002]

coverage:
  - id: D1
    description: "Hand-written narrow Zernio httpx client with exactly three request surfaces (creator_info, publish, get_analytics) and no vendor SDK"
    requirement: "REQ-003"
    verification:
      - kind: unit
        ref: "tests/test_fake_zernio.py#test_the_live_client_exposes_exactly_three_request_surfaces"
        status: pass
      - kind: unit
        ref: "tests/test_fake_zernio.py#test_the_live_client_satisfies_the_port_structurally"
        status: pass
      - kind: unit
        ref: "tests/test_permission_discipline.py#test_no_production_module_imports_the_vendor_publishing_sdk"
        status: pass
    human_judgment: false
  - id: D2
    description: "REQ-003 enforced as a machine-checked structural absence over every production module, with negative controls proving the scanner has teeth"
    requirement: "REQ-003"
    verification:
      - kind: unit
        ref: "tests/test_permission_discipline.py#test_no_platform_client_exposes_engagement_methods"
        status: pass
      - kind: unit
        ref: "tests/test_permission_discipline.py#test_the_engagement_scanner_would_catch_a_planted_violation"
        status: pass
      - kind: unit
        ref: "tests/test_permission_discipline.py#test_the_engagement_scan_actually_reaches_the_platform_clients"
        status: pass
      - kind: unit
        ref: "tests/test_permission_discipline.py#test_the_production_package_list_covers_every_package_on_disk"
        status: pass
      - kind: other
        ref: "mutation driver: 9/9 planted mutations turned the suite RED (M1 engagement method, M9 scanner neutered, M3 unlisted package)"
        status: pass
    human_judgment: false
  - id: D3
    description: "The client's transport invariants: call-time secret fetch, key never in a URL, 429/202/424 as distinct typed outcomes, post-id-present check on publish"
    verification:
      - kind: unit
        ref: "tests/test_fake_zernio.py#test_the_key_is_fetched_per_call_and_never_cached_on_the_instance"
        status: pass
      - kind: unit
        ref: "tests/test_fake_zernio.py#test_the_api_key_never_reaches_a_url"
        status: pass
      - kind: unit
        ref: "tests/test_fake_zernio.py#test_202_is_pending_and_424_is_all_platforms_failed"
        status: pass
      - kind: unit
        ref: "tests/test_fake_zernio.py#test_a_publish_with_no_locatable_post_id_raises"
        status: pass
      - kind: other
        ref: "mutation driver M4/M5/M6/M8 — each invariant independently mutated, each turned RED"
        status: pass
    human_judgment: false
  - id: D4
    description: "Full contract-grounded Zernio fake: per-platform field vocabularies, TikTok creator-info-before-publish ordering, AccountStatusUnavailable on instagram/facebook, REQ-002 refusal at the boundary"
    requirement: "REQ-002"
    verification:
      - kind: unit
        ref: "tests/test_fake_zernio.py — 115 Zernio-specific contract tests incl. test_tiktok_publish_before_creator_info_is_refused, test_publish_refuses_an_undisclosed_payload_on_every_platform, test_creator_info_raises_the_typed_recorded_absence"
        status: pass
      - kind: integration
        ref: "tests/test_fakes.py — the FAKES matrix across all four FailModes"
        status: pass
    human_judgment: false
  - id: D5
    description: "The 02-01 forward obligation on the D-14 recovery probe, resolved as a recorded absence rather than implemented"
    verification:
      - kind: unit
        ref: "tests/test_fake_zernio.py#test_the_live_client_does_not_offer_the_recovery_probe"
        status: pass
    human_judgment: true
    rationale: "The test proves published_post_id is absent; it cannot prove the ABSENCE is correct. That claim rests on a reading of Zernio's documented read surfaces made from docs fetched 2026-08-27, and plan 02-07's live session is the first chance to see whether an undocumented lookup exists. A human should confirm the reasoning in COVERAGE.md's recorded-absence row before it hardens into an unexamined assumption."
  - id: D6
    description: "Zernio's [M] audited-client claim and the [ASSUMED] transport values (base URL, publish path, auth header, response envelope)"
    verification: []
    human_judgment: true
    rationale: "Nothing here settles them and nothing tries to. Five ledger entries in .planning/WINDOWS.md carry them to the ship gate; plan 02-07's first live authenticated call is the only thing that can resolve them, and a passing test cannot substitute for an observation."

duration: 95 min
completed: 2026-08-27
status: complete
---

# Phase 2 Plan 4: Zernio live transport and the REQ-003 tripwire Summary

**A hand-written 711-line httpx Zernio client with exactly three request surfaces, a
contract-grounded fake covering three platforms, and a permanent AST tripwire that makes automated
engagement structurally absent across the whole production tree — 9/9 mutation-verified.**

## Performance

- **Duration:** 95 min across two executor sessions (the first stalled during mutation verification
  after committing all three tasks; this one resumed from explicit state)
- **Started:** 2026-08-27T17:19:00Z
- **Completed:** 2026-08-27T18:54:22Z
- **Tasks:** 3
- **Files modified:** 10 (2 created, 8 modified)

## Accomplishments

- **`connectors/zernio_client.py`** — the live bridge transport, hand-written per D-33. Exactly
  three public request surfaces and no fourth: `creator_info`, `publish`, `get_analytics`. The
  shared API key is fetched from the machine-scoped store at call time inside each request method,
  never cached on the instance (D-22), and rides in a header rather than a URL. One instance closes
  over one `(account_id, platform)` pair — D-31 resolved by construction rather than by widening
  `PublisherPort`, which 02-RESEARCH names as the anti-pattern that ripples into every fake and test.
- **Typed outcomes instead of a single error class:** `RateLimited` carries `retry_after` and the
  `X-RateLimit-*` budget so plan 02-05's collector can back off *before* a 429 (D-45); HTTP 202 is
  `pending=True`, a state and not an error; 424 is `AllPlatformsFailed`; a 4xx carrying
  `url_ownership_unverified` gets its own class because the remedy is specific and non-obvious
  (Pitfall 5); a 200 with no locatable post id raises `PublishResponseUnrecognised` rather than
  recording `platform_post_id = None` as a success (T-02-02).
- **The full contract-grounded fake** — per-platform field vocabularies transcribed from the docs,
  TikTok's mandatory creator-info-before-publish ordering enforced, REQ-002 refusal re-checked at
  the boundary on every platform, foreign direct-API field names (`is_aigc` et al) refused so a
  payload built for the wrong track cannot pass, and 202/424 as constructor knobs rather than new
  `FailMode` values. `AnalyticsResult` and `RateLimit` were moved into `connectors/ports.py` so the
  fake and the live client share one shape.
- **REQ-003 as a structural absence.** The tripwire walks every production file's AST and asserts no
  function name is an outbound-engagement act, plus a ban on importing the SUS `zernio-sdk` in any
  spelling including `importlib.import_module("...")`. Two negative controls feed the real scanner
  planted violations. `comment` and `message` are flagged only when the leading token is a creation
  verb, so `reply_to_comment_on_own_post` — which REQ-003 explicitly permits — stays legal.
- **Mutation verification: 9/9 caught.** Every claim above that a test is supposed to protect was
  independently broken and the relevant test confirmed RED. Details below.

## Task Commits

1. **Task 1: Hand-written Zernio httpx client (D-33)** — `9f48adf` (feat)
2. **Task 2: Full contract-grounded fake + singular TikTok error code** — `40fcf89` (feat)
3. **Task 3: REQ-003 permanent AST tripwire with negative control** — `83743dd` (test)
4. **[Rule 2 deviation] PRODUCTION_PACKAGES drift guard** — `7dc40ed` (test)
5. **Broken-windows ledger entries** — `8b6b441` (docs)

## Files Created/Modified

- `connectors/zernio_client.py` (711 lines, new) — the live transport. Its module docstring is an
  index of what is `[CITED]` vs `[ASSUMED]`, why the hand-written exception does not generalise, and
  why the recovery probe is deliberately absent.
- `connectors/fakes/fake_zernio.py` (+411/−26) — the full contract.
- `connectors/fakes/fake_tiktok.py` (+19/−9) — `invalid_params` → `invalid_param`, TikTok's
  documented singular form `[V]`, with the citation replacing an unspecified "RESEARCH §8".
- `connectors/ports.py` (+50/−1) — `AnalyticsResult`, `RateLimit`.
- `connectors/payload_builders.py`, `connectors/tiktok_oauth.py` — stale cross-references to the
  plural error code corrected with it.
- `tests/test_fake_zernio.py` (970 lines, new) — 115 contract tests covering both the fake and the
  live client over `httpx.MockTransport`.
- `tests/test_permission_discipline.py` (+433) — the REQ-003 tripwire, the SDK import ban, two
  negative controls, the reach guard, plus the drift guard and its own negative control.
- `.planning/phases/02-publish-path/COVERAGE.md` — the recovery-probe recorded-absence row.
- `.planning/WINDOWS.md` — six ledger entries.

## The 02-01 forward obligation: which branch, and the evidence

**Branch taken: deliberate non-implementation, recorded as an absence.**
`connectors/zernio_client.py` does **not** implement the optional `published_post_id()` capability.

The evidence:

- The probe has to be keyed on something known *before* the platform call, because after a crash
  there is no response and no post id — which leaves only our own `(content_item_id, channel_id)`
  pair.
- Zernio's documented read surface offers no lookup by a caller-supplied external reference.
  `GET /analytics/get-analytics?postId=` accepts Zernio's own post id **or** the platform's external
  post id `[CITED]` — and both of those are values a *successful publish response* would have
  carried. After the crash the probe exists for, we hold neither. It answers "how did that post do",
  not "does a post exist for this content item".
- Building the probe on the analytics endpoint anyway would convert a known-uncertain state into a
  confidently wrong one, and the wrong direction is a double post — the exact failure REQ-001 exists
  to make structurally impossible.

**Consequence in code, verified:** the orchestrator's `getattr` misses, `_probe_published` raises
`NeedsOperator`, the write-ahead marker is left in place and nothing is retried. Pinned by
`tests/test_fake_zernio.py::test_the_live_client_does_not_offer_the_recovery_probe`. Recorded in
COVERAGE.md's `zernio.lookup-post-by-external-reference` row and in the client's module docstring
(lines ~72–99), both of which say what would have to change to revisit it.

**What this branch does not establish:** that the absence is *correct*. The test proves the method
is not there; it cannot prove Zernio has no such endpoint. The claim rests on docs fetched
2026-08-27, and plan 02-07's live session is the first opportunity to find an undocumented lookup.
Flagged as `human_judgment: true` in the coverage block for that reason.

## Mutation verification

Driver at the scratchpad path, written to the contract plan 02-03's crash taught: absolute paths, a
byte-for-byte backup of every target taken before any write, a clean restore between *each*
mutation so exactly one variable moves at a time, restoration in a `finally` whose own failure is
re-raised rather than swallowed, a literal `MUTATION` marker in every planted line, and a hard error
if an anchor fails to apply — a mutation that silently no-ops and "passes" is the worst possible
outcome, because it looks like the test caught something.

| # | Mutation | Result |
|---|---|---|
| M1 | `def like(self, post_id)` planted in `ZernioPublisher` | RED (2 failed) |
| M2 | `import zernio_sdk` inside a method body | RED |
| M3 | new top-level `community/` package added to the tree and to no inclusion list | RED |
| M4 | API key cached on the instance instead of fetched per call | RED |
| M5 | API key moved from the header into the request URL | RED |
| M6 | T-02-02 post-id-present check removed from `publish` | RED |
| M7 | recorded-absence branch removed from `creator_info` | RED (2 failed) |
| M8 | Protocol parameter `post_info` renamed on `publish` | RED |
| M9 | `engagement_offenders` neutered to return early — the guard on the guard | RED |

**9/9 caught.** One honest detail from M7: of the two tests named for it,
`test_the_live_client_raises_the_recorded_absence_without_calling_out` failed on both its
parametrised platforms, but `test_the_fake_and_the_live_client_agree_on_where_account_status_is_absent`
**passed** — it compares the fake's and the client's constant sets, not their behaviour, so removing
the branch that reads the constant leaves it green. The behavioural test is what carries that
invariant; the constant-comparison test is a weaker claim than its name suggests.

**Post-run state verified:** `git status` clean for `connectors/` and `tests/` apart from the
intentional Rule 2 commit, `grep -c MUTATION` returns 0 on every touched file, a tree-wide
`grep -rl MUTATION connectors/ tests/ publish/ ops/` finds nothing, and the planted `community/`
directory is gone.

## Decisions Made

See `key-decisions` in the frontmatter. The two worth reading in full text are the recovery-probe
branch (above) and the choice to scope the REQ-003 scan to *every* production file rather than the
`connectors/` package the plan named — a strict superset, chosen because a scan scoped to one
package is defeated by moving a module out of that package, and "the scan stopped covering it" is
exactly what plan 02-01 hit.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 2 - Missing Critical] `PRODUCTION_PACKAGES` was still a hand-maintained inclusion list**

- **Found during:** continuation review of Task 3, against the standing instruction to verify this
  tripwire cannot be defeated the way plan 02-01's was.
- **Issue:** Task 3 correctly widened the REQ-003 scan from `connectors/` to `production_files()`,
  and documented in a comment that the mirror-image inclusion-list failure had already happened once
  (`publish/` added to the tree and to no list, every tripwire passing while covering less than it
  claimed). But the fix stopped at the comment. `PRODUCTION_PACKAGES` remained a list maintained by
  memory, so the tripwire's own claim — "a client module added in Phase 5 is covered the moment it
  lands, with nobody needing to remember" — held only for modules added *inside* an existing
  package. A Phase 5 `community/` package, which is precisely where a reply-to-comments feature
  would live and therefore where an outbound-engagement method would be most tempting, would have
  landed outside every scan in the file and turned none of them red. A comment is not a control.
- **Fix:** `test_the_production_package_list_covers_every_package_on_disk` asserts the list equals
  the set of top-level directories containing Python source, both directions — an unlisted package
  fails, and a listed package that no longer exists fails too (a stale entry makes `rglob` return
  nothing, which is a scan that passes vacuously). Discovery needs no exclusion list of its own: a
  directory is in scope when it contains `.py` files, so `site/`, `backups/` and `logs/` drop out on
  their own and dot-directories are skipped by name prefix. `tests` is named explicitly, which is
  what makes the assertion an equality rather than a subset check. Ships with a negative control
  running the real discovery helper over a planted tree holding exactly the 02-01 shape.
- **Files modified:** `tests/test_permission_discipline.py` (+96)
- **Verification:** mutation M3 above — planting an unlisted `community/replies.py` turns it RED.
- **Committed in:** `7dc40ed`

---

**Total deviations:** 1 auto-fixed (1 missing critical).
**Impact on plan:** No scope creep. The addition is the control the plan's own must-have
("the tripwire passes because the methods do not exist, not because a module was excluded") requires
in order to keep being true after this phase.

## Deferred Issues

- **`tests/test_paging.py:528`** holds a *second* copy of the production-package list, for the D-10
  telegram-import ban. The new drift guard covers only the copy in `test_permission_discipline.py`,
  so a package added and listed there but not here silently stops being scanned for the import ban.
  Recorded as ledger entry 11 (`todo`) rather than fixed: `test_paging.py` is plan 01-06's file and
  a different guard, and unifying the two lists is a refactor with its own blast radius.

## Issues Encountered

- **The previous executor stalled mid-mutation-verification** after committing all three tasks,
  leaving an uncommitted `.planning/WINDOWS.md` and no SUMMARY. No broken file was stranded on disk
  (checked: 0 `MUTATION` markers tree-wide before this session started, so the earlier driver either
  restored cleanly or never got to a mutation). The uncommitted ledger diff was reviewed entry by
  entry against the source lines it cites, found accurate and wanted — it is what the executor
  contract requires for `[ASSUMED]`/PLACEHOLDER values — and committed as `8b6b441`.
- **One full-suite run failed on `tests/test_backup.py::test_run_backup_exports_every_table_and_the_counts_match_the_database`**
  (`events`: 8 != 5). It passed in isolation immediately afterwards and the next full run was green
  at 763/763. This is D-ITEM-01 in STATE.md — `tests/conftest.py` TRUNCATEs shared Supabase tables,
  so concurrent processes destroy each other's rows. Unrelated to any file this plan touched, so out
  of scope per the scope boundary; reported here rather than quietly re-run until green.

## User Setup Required

None — no new external service configuration. The `zernio_api_key` secret entry is referenced by the
client but is not needed until plan 02-07's first live call; a missing key raises
`ZernioNotConfigured` with the exact `ops.store_secret` command, and is proven distinct from a
transport failure by `test_a_missing_secret_is_a_configuration_error_not_a_transport_error`.

## Next Phase Readiness

**Ready for 02-05** (analytics collector): `get_analytics` returns a typed `AnalyticsResult` with
the pending flag and the rate-limit budget on the success path, and the fake returns the `[CITED]`
cross-platform field set plus the Instagram-exclusive extras, so the collector's tests have a
grounded source. Field names are deliberately **not** normalised (D-44).

**Ready for 02-08** (production wiring): the client satisfies `PublisherPort` structurally with
parameter names byte-matching the Protocol, so the fake-to-live swap is construction-site-only.
Ledger entry 3 (`ops/submit.py production_defaults()`) is 02-08's to close; this plan supplied the
adapter it was waiting on.

**Gates on 02-07, not resolvable here:** four `[ASSUMED]` transport values — base URL, publish path,
the `Authorization: Bearer` header shape (Assumption A4) and the publish/error envelopes (Open
Question 7). Each is tagged at its definition site and carried as a ledger entry. None can fail
silently: a wrong base URL or header is a connection error or a 401 on call one, and an unreadable
response envelope raises rather than returning a post id nobody received.

**Not settled by this plan, deliberately:** Zernio's `[M]` claim that it "handles the TikTok side,
no separate approval required" — the premise D-29 rests on. Nothing in this code promotes it to
fact. `publish/guard.py` keeps TikTok pinned to `SELF_ONLY` until D-32's logged-out visibility probe
records an observation.

## Self-Check: PASSED

- `connectors/zernio_client.py` — FOUND (711 lines)
- `tests/test_fake_zernio.py` — FOUND (970 lines)
- `tests/test_permission_discipline.py` — FOUND (1080 lines)
- `connectors/fakes/fake_zernio.py`, `connectors/fakes/fake_tiktok.py` — FOUND
- Commits `9f48adf`, `40fcf89`, `83743dd`, `7dc40ed`, `8b6b441` — all FOUND in `git log`
- Plan `<verification>`: `pytest tests/test_fake_zernio.py tests/test_fakes.py tests/test_permission_discipline.py -q` green; full suite **763 passed** in 227s, exit 0 (baseline before this plan: 641)
- All task `<acceptance_criteria>` re-run and passing; working tree clean of `MUTATION` markers

---
*Phase: 02-publish-path*
*Completed: 2026-08-27*
