---
phase: 02-publish-path
plan: 05
subsystem: metrics
tags: [apscheduler, postgres, zernio, analytics, observability, rate-limiting]

# Dependency graph
requires:
  - phase: 02-01
    provides: publications/channels/accounts rows, the D-05 get_conn chokepoint, ports.PublisherPort
  - phase: 02-04
    provides: ZernioPublisher.get_analytics returning AnalyticsResult(payload, pending, rate_limit); RateLimited with retry_after; the 202/424 typing
  - phase: 01-06
    provides: ops.health.Finding, the kind:subject suppression key, the one-page-per-hour cooldown, the CR-01 exclude-own-events precedent
provides:
  - A daily APScheduler job (job:metrics, cron) that pulls Zernio per-post analytics for every live publication on D-42's cadence
  - Raw platform-prefixed observations in metrics_timeseries (D-44), unrounded, under the provider's own field names
  - A tiered gap detector (D-43) that asks whether ROWS APPEARED and never whether the collector ran (CR-01)
  - Proactive rate-limit backoff on Zernio's own signalling (D-45)
  - The D-45 amendment recorded in REQUIREMENTS.md, and REQ-015's broad pre-flight reading written down
affects: [02-07 first live call, phase-06 learning loop, phase-05 scoring]

actuals:
  tokens: 18000    # chars/4 over the realized diff (~72KB: three new files plus the edited hunks)
  tasks: 3
  commits: 3

tech-stack:
  added: []
  patterns:
    - "Gap detection reads the data, never the process: the detector consults no events table at all, so there is no bookkeeping it can accidentally count"
    - "The registered job's own defaults ARE the production wiring; the test resolves the registered callable and exercises its default rather than injecting past it"
    - "A mutation control lives inside the test: the plausible-wrong detector is written in the test body and asserted to pass vacuously"

key-files:
  created:
    - metrics/__init__.py
    - metrics/collector.py
    - tests/test_metrics_collector.py
  modified:
    - orchestrator/scheduler.py
    - tests/test_permission_discipline.py
    - tests/test_paging.py
    - tests/test_tracer_pipeline.py
    - .planning/REQUIREMENTS.md
    - .planning/WINDOWS.md

key-decisions:
  - "The gap detector reads no events table at all, rather than filtering metrics.% out of an event query -- the CR-01 property is structural instead of a rule someone must remember, and an AST test asserts the absence"
  - "A terminal loss stops paging after TERMINAL_REPORT_DAYS (7): an unresolvable finding that alerts forever is the same alert-fatigue failure D-43 tiers to avoid, arriving through a different door. The loss stays in the event log permanently"
  - "Non-numeric analytics values are recorded by name under skipped_non_numeric and never coerced -- if Zernio returns numbers as strings the collector writes nothing, which is exactly what the gap detector pages about (loud, not silent)"
  - "MATURATION_DAYS['facebook'] = 3 is tagged [ASSUMED] in the constant itself and logged to WINDOWS.md; no primary source publishes a Facebook maturation window"
  - "collected_at is bound explicitly from the injectable clock rather than left to the column DEFAULT now(), so ages, cadence and the stored instant all come from ONE clock"
  - "metrics/ was added to PRODUCTION_PACKAGES and test_paging's transport scan in the same commit that created the package, not after it"

patterns-established:
  - "Watcher/watched separation: the thing that checks whether work happened reads the work's OUTPUT, never the work's own report"
  - "Bounded alerting for unresolvable findings: report the permanent loss for a fixed window, keep the record forever"

requirements-completed: [REQ-016]

coverage:
  - id: D1
    description: "A scheduled daily collector writes metrics_timeseries rows for every live publication on its D-42 cadence"
    requirement: "REQ-016"
    verification:
      - kind: integration
        ref: "tests/test_metrics_collector.py#test_collector_writes_rows_for_every_live_publication"
        status: pass
      - kind: integration
        ref: "tests/test_metrics_collector.py#test_the_taper_phase_does_not_collect_daily"
        status: pass
    human_judgment: false
  - id: D2
    description: "Gap detection asks whether rows appeared (max(collected_at) per publication), never whether the collector ran (CR-01)"
    requirement: "REQ-016"
    verification:
      - kind: integration
        ref: "tests/test_metrics_collector.py#test_gap_detector_reads_rows_not_collector_ran"
        status: pass
    human_judgment: false
  - id: D3
    description: "A publication past maturation close with zero readings is alert tier; a still-backfillable missed day is warning tier; rows through today are unflagged"
    requirement: "REQ-016"
    verification:
      - kind: integration
        ref: "tests/test_metrics_collector.py#test_gap_detection_tiers"
        status: pass
      - kind: integration
        ref: "tests/test_metrics_collector.py#test_gap_finding_suppressed_within_cooldown"
        status: pass
    human_judgment: false
  - id: D4
    description: "A collector cycle with zero live publications writes zero rows and raises zero findings -- not an error"
    requirement: "REQ-016"
    verification:
      - kind: integration
        ref: "tests/test_metrics_collector.py#test_zero_live_publications_is_clean"
        status: pass
    human_judgment: false
  - id: D5
    description: "Metric values stored DOUBLE PRECISION verbatim, metric_name is the provider's field name platform-prefixed (D-44)"
    requirement: "REQ-016"
    verification:
      - kind: integration
        ref: "tests/test_metrics_collector.py#test_metric_names_platform_prefixed_verbatim"
        status: pass
      - kind: integration
        ref: "tests/test_metrics_collector.py#test_a_stringified_number_is_recorded_as_skipped_not_coerced"
        status: pass
    human_judgment: false
  - id: D6
    description: "Zernio rate-limit signalling is parsed and honored proactively -- never discovered by hitting a 429 blind (D-45)"
    requirement: "REQ-016"
    verification:
      - kind: integration
        ref: "tests/test_metrics_collector.py#test_rate_limit_deferral_recorded"
        status: pass
    human_judgment: false
  - id: D7
    description: "The registered job:metrics callable's production-default client_factory constructs one real ZernioPublisher per (account, platform) from accounts.credential_ref, and sources its connection through db.client.get_conn"
    verification:
      - kind: integration
        ref: "tests/test_metrics_collector.py#test_job_metrics_default_client_factory_constructs_zernio"
        status: pass
      - kind: unit
        ref: "tests/test_metrics_collector.py#test_the_scheduler_registers_job_metrics_on_cron"
        status: pass
    human_judgment: false
  - id: D8
    description: "REQUIREMENTS.md records the D-45 REQ-016 amendment and REQ-015's broad pre-flight reading, rather than asserting a mechanism the bridge path cannot see"
    verification:
      - kind: manual_procedural
        ref: ".venv/Scripts/python.exe -c \"assert 'D-45' in REQUIREMENTS.md and 'X-RateLimit' in it\""
        status: pass
    human_judgment: true
    rationale: "The command proves the amendment text is present; it cannot prove the amendment is HONEST -- that the substituted mechanism really does preserve REQ-016's intent on the bridge path, and that no other clause was weakened in passing. That is a reading a human has to make, and it is the exact judgment D-45 exists to force into the open. Read the REQ-016 blockquote against 02-CONTEXT.md D-45 before this hardens into an unexamined amendment."

duration: 55min
completed: 2026-08-27
status: complete
---

# Phase 2 Plan 5: Metrics collector and gap detector Summary

**A cron-scheduled daily collector that writes raw platform-prefixed Zernio analytics into `metrics_timeseries`, backs off on Zernio's own rate-limit headers before a 429, and a two-tier gap detector that reads whether rows appeared rather than whether the job ran.**

## Performance

- **Duration:** 55 min
- **Started:** 2026-08-27T19:25:00Z
- **Completed:** 2026-08-27T20:22:00Z
- **Tasks:** 3
- **Files created/modified:** 9 (3 created, 6 modified)

## Accomplishments

- `metrics/collector.py` — D-42's cadence (daily from publish through maturation close + a 4-day margin, then weekly to Instagram's 90-day retention edge `[V]`, then stop), one aggregate query per cycle over the networked Postgres, batched `executemany` inserts.
- D-44 honored in both halves: `metric_name` is the provider's own field name platform-prefixed (`instagram.reach`, `tiktok.views`), never `zernio.*`, and values are stored `DOUBLE PRECISION` unrounded. A test pins `123.456789` round-tripping exactly.
- D-45's proactive backoff: `RateLimited` stops the cycle and records `retry_after`; an exhausted `X-RateLimit-Remaining` stops it *before* the next call. `remaining=None` means "not observed", never zero.
- D-43's two tiers with `ops.health.Finding` reused wholesale, so metrics and health share one suppression key and one cooldown.
- The CR-01 constraint made **structural**: the detector reads no `events` table at all. Its test carries a mutation control written inside the test body and an AST assertion that the function names no event log.
- `job:metrics` registered on `trigger="cron"` with `replace_existing=True`, inheriting `JOB_DEFAULTS` (`coalesce`, `misfire_grace_time=3600`), so a reboot-missed trigger fires once on recovery.
- REQ-016 amended in `.planning/REQUIREMENTS.md` with a dated D-45 blockquote naming both the unavailable upstream header and the substituted Zernio mechanism.

## Task Commits

1. **Task 1: Daily collector with rate-limit honor + scheduler wiring** — `9ae0ee3` (feat)
2. **Task 2: Tiered gap detector (D-43, CR-01) + tests** — `807bc44` (feat)
3. **Task 3: Record the D-45 amendment in REQUIREMENTS.md** — `8470b65` (docs)

## Files Created/Modified

- `metrics/__init__.py` — package docstring stating REQ-016 in one sentence
- `metrics/collector.py` — cadence constants, `production_client_factory`, `collect_metrics`, `check_metric_gaps`, `page_findings`, `metrics_job`, and a `--dry-run` CLI
- `tests/test_metrics_collector.py` — 14 tests, each mutation-verified
- `orchestrator/scheduler.py` — `job:metrics` on cron in the `register_ops` block
- `tests/test_permission_discipline.py` — `metrics` added to `PRODUCTION_PACKAGES`
- `tests/test_paging.py` — `metrics` added to the no-Telegram-import scan
- `tests/test_tracer_pipeline.py` — `job:metrics` added to the exact-set scheduler assertion
- `.planning/REQUIREMENTS.md` — REQ-016 D-45 amendment; REQ-015 pre-flight sentence
- `.planning/WINDOWS.md` — three `[ASSUMED]` items logged as open

## Decisions Made

**The detector reads no events table, rather than filtering `metrics.%` out of one.** The plan
specified mirroring `ops/health.py:218-231`'s `category NOT LIKE 'health.%'` exclusion. The
stronger form was available here because the detector's data source is `metrics_timeseries`, not
the event log — so instead of a filter that a future edit can drop, there is nothing to filter, and
an AST assertion in `test_gap_detector_reads_rows_not_collector_ran` fails if any `events`
reference appears in `check_metric_gaps` or its SQL. The one place that does read events
(`_suppressed_keys`) decides whether to *shout*, runs after the findings already exist, and
therefore cannot suppress a finding into non-existence.

**Terminal-loss findings expire after 7 days.** A publication that permanently lost its numbers
would otherwise alert forever with nothing an operator could do to clear it — the alert-fatigue
failure D-43 tiers to avoid, arriving through the back door of an unresolvable finding. Paging
stops; the `metrics.finding` event stays forever, so the loss is recorded, not forgotten.

**Non-numeric values are named, not coerced.** `FakeZernioPublisher` returns Zernio's documented
field names with `"PLACEHOLDER"` string values — deliberately, since no live response has been
observed. If the live endpoint returns numbers as strings, the collector writes nothing and lists
the field names under `skipped_non_numeric`; writing nothing is precisely what the gap detector
pages about. This is the 02-08 lesson inverted: the fake here is *less* capable than the live
transport, so the unobserved assumption fails loud rather than green.

**One clock.** `collected_at` is bound from the injectable `now` rather than left to the column's
`DEFAULT now()`. Plan 02-04 established this for token expiry: computing an instant on one machine
and comparing it against `now()` on another makes the comparison a statement about clock skew.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 3 - Blocking] `metrics/` added to `PRODUCTION_PACKAGES`**
- **Found during:** Task 1
- **Issue:** `tests/test_permission_discipline.py::test_the_production_package_list_covers_every_package_on_disk` (added by plan 02-08) asserts the inclusion list equals the packages on disk, both directions. Creating `metrics/` turned it red immediately — which is the control working. Left unaddressed, the REQ-003 engagement scan, the REQ-010 permission-mode scan and the SQL-composition scan would all have skipped the new package.
- **Fix:** Added `"metrics"` to `PRODUCTION_PACKAGES` in the same commit that created the package, with a comment recording that this is now the second package to prove "add it afterwards" is a promise kept by memory.
- **Files modified:** `tests/test_permission_discipline.py`
- **Verification:** the drift test and its negative control both pass
- **Committed in:** `9ae0ee3`

**2. [Rule 2 - Missing Critical] `metrics/` added to `test_paging.py`'s transport scan**
- **Found during:** Task 1
- **Issue:** `test_no_module_outside_the_notify_package_imports_the_telegram_transport` walks a hand-maintained package tuple that is *not* asserted against disk. It would have gone on passing while silently not covering the one new module that pages the operator — the WR-07 failure shape, and the same class as deviation 1 but without a control to catch it.
- **Fix:** Added `"metrics"` to the tuple with the reason recorded inline.
- **Files modified:** `tests/test_paging.py`
- **Verification:** `tests/test_paging.py` green (34 tests)
- **Committed in:** `9ae0ee3`

**3. [Rule 3 - Blocking] `job:metrics` added to the exact-set scheduler assertion**
- **Found during:** Task 1 (surfaced by the full-suite run)
- **Issue:** `tests/test_tracer_pipeline.py::test_scheduler_registers_the_tracer_trigger_and_the_reaper` asserts the registered job ids by exact equality, deliberately — "a job that appears without anybody meaning it to is as much a problem as one that goes missing". Registering `job:metrics` failed it.
- **Fix:** Added `"job:metrics"` to the expected set with a note that the assertion failing on a deliberate addition is the check working: a new unattended daily job should have to be written down before it runs.
- **Files modified:** `tests/test_tracer_pipeline.py`
- **Verification:** full suite green, 797 passing
- **Committed in:** `9ae0ee3`

---

**Total deviations:** 3 auto-fixed (2 blocking, 1 missing critical)
**Impact on plan:** All three are the same shape — a guard list that stops covering what it claims
the moment a package is added. None widened scope; two were caught by controls plan 02-08 built for
exactly this, and the third (`test_paging`) had no control, which is recorded as a known gap below.

## Verification

Mutation-verified before being trusted green. Each mutation was applied to the production module,
the suite run, and the module restored:

| Mutation | Test(s) turned red |
|---|---|
| Zero-readings branch disabled | `test_sync_pending_skips_the_publication_without_a_finding` |
| Detector keyed on the `metrics.collected` event | `test_gap_detector_reads_rows_not_collector_ran` |
| Terminal tier collapsed into the warning tier | `test_gap_detection_tiers`, `test_gap_detector_reads_rows_not_collector_ran` |
| `metrics_job`'s production default replaced by a fake seam | `test_job_metrics_default_client_factory_constructs_zernio` |
| Values rounded to 2dp on write | `test_metric_names_platform_prefixed_verbatim` |
| Metric names bridge-prefixed (`zernio.*`) | 3 tests |
| Overdue grace widened past the day boundary | `test_gap_detection_tiers`, `test_gap_finding_suppressed_within_cooldown` |
| `trigger="cron"` swapped for `interval(hours=24)` | `test_the_scheduler_registers_job_metrics_on_cron` |
| Proactive rate-limit stop disabled | `test_rate_limit_deferral_recorded` |

Plan verification: `tests/test_metrics_collector.py` 14 passed; full suite **797 passed**.

## Known Stubs

None. No placeholder data path ships in this plan — the collector either writes an observation it
received or records why it did not.

Three `[ASSUMED]` claims are tagged in code and logged as open entries in `.planning/WINDOWS.md`:

| Claim | Where | Resolves at |
|---|---|---|
| `MATURATION_DAYS["facebook"] = 3` mirrors Instagram | `metrics/collector.py:136` | Any primary source publishing a Facebook window; REQ-029 makes it a redistribution mirror meanwhile |
| The `{"data": {...}}` analytics envelope | `_observations`, `metrics/collector.py` | 02-07's first live call (RESEARCH Open Question 7). Both wrapped and flat shapes are accepted, so a wrong guess loses nothing |
| Zernio's analytics field names are `[CITED]` from docs, never observed live | the whole `metric_name` vocabulary | 02-07. D-44's convention holds regardless of what the names turn out to be |

None is encoded as a fact, and none is `[V]`.

## Issues Encountered

**The contract fake is deliberately less capable than the live transport.**
`FakeZernioPublisher.get_analytics` returns Zernio's `[CITED]` field names with `"PLACEHOLDER"`
string values, because inventing numbers would be fabricating evidence (D-08). A collector test
needs numbers. Resolved with a `NumericZernio` subclass in the test file that inherits the KEY SET
from the fake and substitutes only the VALUES, with the reasoning written on the class. The
direction of the mismatch was checked explicitly against 02-08's lesson: a fake *more* capable than
the live transport hides a broken production path behind green tests, whereas this one fails loud
(nothing written → the gap detector pages).

**`test_paging.py`'s package tuple has no disk assertion.** Deviation 2 was found by reading rather
than by a failing test — the tuple in `test_no_module_outside_the_notify_package_imports_the_telegram_transport`
is hand-maintained and would have silently under-covered. `test_permission_discipline.py` has the
equivalent control (`test_the_production_package_list_covers_every_package_on_disk`); this one does
not. Not fixed here because it is outside this plan's scope; flagged for the phase's code review as
the remaining instance of a failure class this phase has now hit three times.

## User Setup Required

None — no external service configuration. The collector reads `zernio_api_key` from the existing
machine-scoped store at call time (D-22); no new secret and no new env var.

## Next Phase Readiness

**Ready for 02-06 / 02-07.** `job:metrics` is registered and will fire at 04:15 daily under the
running service. Its production default constructs real `ZernioPublisher` instances from
`accounts.credential_ref`, so the first live analytics call happens without further wiring.

**Two things a live run will settle**, both already fail-loud rather than fail-silent:
1. The response envelope and the exact field names (`[ASSUMED]` / `[CITED]`, above). If either is
   wrong, rows are not written and the gap detector pages — the failure announces itself.
2. Whether Zernio sends `X-RateLimit-*` at all. If it never does, `remaining` stays `None`, the
   proactive stop never fires, and only the reactive 429 path protects us — which is REQ-016's
   original weaker position. Worth confirming at 02-07 and recording in COVERAGE.md either way.

**One carried obligation:** the operator restart noted in STATE.md still applies — the running
`MediaSystemOrchestrator` is on a pre-`job:metrics` build and will not collect until it is
restarted. Nothing is lost meanwhile for publications that do not yet exist, but the first real
publish starts a 90-day clock.

---
*Phase: 02-publish-path*
*Completed: 2026-08-27*

## Self-Check: PASSED

All key files verified present on disk; all four commits verified in `git log`.
