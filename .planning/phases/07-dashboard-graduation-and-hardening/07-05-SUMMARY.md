---
phase: 07-dashboard-graduation-and-hardening
plan: 05
subsystem: ops/health
tags: [health, monitoring, credentials, scraper, build-identity, D-56, D-59]
status: complete

requires:
  - ops/health.py's existing CHECKS tuple and Finding shape (Phase 1)
  - generation/higgsfield_cli.py::_snapshot (Phase 3)
  - worker_scraper/browser.py's fetch boundary (Phase 4)
  - research/scrape_ingest.py::_run_one_job (Phase 4)
provides:
  - "ops.health.severity_for / SEVERITY_BY_KIND -- what 07-06's health view reads"
  - "ops.health.BLOCK_EVENT_CATEGORY -- the scrape.blocked category, one spelling"
  - "generation.higgsfield_cli.credential_snapshot -- the public credential read"
  - "orchestrator.main.record_build_identity -- the startup build marker"
affects:
  - "07-06 (dashboard health view) reads SEVERITY_BY_KIND and health.checked"

tech-stack:
  added: []
  patterns:
    - "New health checks extend CHECKS; cooldown/suppression comes for free"
    - "The scraper worker classifies, the orchestrator persists (REQ-013 boundary)"

key-files:
  created: []
  modified:
    - ops/health.py
    - generation/higgsfield_cli.py
    - worker_scraper/browser.py
    - worker_scraper/tiktok.py
    - worker_scraper/instagram.py
    - research/scrape_ingest.py
    - orchestrator/main.py
    - tests/test_health.py

decisions:
  - "credential.stale reports only unrecoverable credential states, not routine short-TTL lapse"
  - "The block counter is collected in the worker and WRITTEN orchestrator-side; the worker holds no DB privilege"
  - "camoufox supplies a real HTTP status; nodriver supplies none and says so rather than growing a CDP handler"
  - "Unmapped finding kinds default to critical -- loud by default, never silently downgraded"

metrics:
  duration: ~2h
  completed: 2026-09-08

actuals:
  tokens: 18370
  tasks: 3
  commits: 6
---

# Phase 7 Plan 05: Health monitoring — stale token, block rate, build identity

Three new `CHECKS` entries close ROADMAP criterion 5: a credential that no code path
can renew, a real per-platform scraper block rate, and an orchestrator running older
code than the checkout — plus the severity map 07-06's health view reads.

## What was built

**Task 1 — `credential.stale`, dual-source.** `generation.higgsfield_cli.credential_snapshot()`
is a public wrapper over the private `_snapshot()`, identical in shape (T-07-14), so
`ops/health.py` reads the credential through a sanctioned name rather than reaching into a
private one — the discipline `connectors/ports.py::extract_post_id` established (WINDOWS #21).
`_stale_credentials` covers both stores: the Higgsfield credential file and
`accounts.token_expires_at`. One `kind`, disjoint subjects (`higgsfield` vs `account:{id}`),
so the two page independently instead of colliding on the suppression key.

**Task 2 — `scrape.block_rate`, a real counter (D-59).** `worker_scraper.browser.classify_block`
classifies 403/429 and challenge interstitials at the fetch boundary. The two private drivers
now return `(html, status)`; `fetch_page`'s public return contract is unchanged. `_block_rate`
counts `scrape.blocked` only, per platform, over a trailing window, and its body names the
selector-drift signal it is *not*.

**Task 3 — `orchestrator.stale_build` (D-56).** `orchestrator.main.record_build_identity`
writes the SHA read *inside the process it describes*, at startup. `_build_identity` compares
that recorded SHA against a fresh `git rev-parse HEAD`. The reporting process's own version
never enters the comparison, so the answer is the same whoever asks — which is precisely the
confusion D-56 warns the two-service split makes easier. Plus `SEVERITY_BY_KIND` over all ten
kinds with `severity_for` defaulting to `critical`.

## Deviations from Plan

### 1. [Rule 3 — blocking] The scraper worker cannot call `log_event`

- **Found during:** Task 2
- **Issue:** The plan's action said `worker_scraper/browser.py` should call
  `log_event(conn, "scrape.blocked", ...)`. That package is forbidden a database
  connection by `worker_scraper/__init__.py` (REQ-013's process boundary), and
  `tests/test_worker_launch.py::test_the_worker_package_imports_no_privileged_module`
  enforces it with an AST scan over every import at any nesting depth — `db` is on the
  forbidden list. Writing the event there would have turned that test red.
- **Fix:** The worker classifies and hands the signal to an injected `on_blocked` sink;
  it rides out in the result envelope; `research/scrape_ingest.py::_run_one_job` writes
  the event orchestrator-side, before extraction and unconditionally (a blocked fetch is
  likely to dead-letter moments later, and the counter must survive that).
- **Cost:** three files beyond the plan's declared set — `worker_scraper/tiktok.py`,
  `worker_scraper/instagram.py`, `research/scrape_ingest.py`. None owned by a parallel plan.
- **Rejected alternative:** importing `db.client` lazily inside the function. The AST scan
  catches lazy imports by design, and the boundary is a REQ-013 invariant, not a convention.

### 2. [Rule 2 — correctness] `credential.stale` does not fire on a routine short-TTL lapse

- **Found during:** Task 1
- **Issue:** The plan's predicate was "`expires_at` in the past → finding". Measured, not
  assumed: the operator's Higgsfield `expires_at` is `2026-09-03T21:44:23Z`, five days past,
  on a machine whose CLI works — because that token lives **24 hours** and the CLI renews it
  on use (CLAUDE.md deviation 5, `[V, 2026-09-03]`). The same holds for `accounts`: TikTok
  access tokens are 24h (`ACCESS_TTL_SECONDS`) and `TokenLifecycle.preflight` renews them
  **lazily**, at publish time, so between two posts a healthy account's token is expired by
  design. The literal predicate would have fired on every sweep forever on a healthy system —
  the exact "an alert that fires on healthy behaviour gets muted" failure `ops/health.py`'s
  own docstring is built around — and would have turned five existing tests red.
- **Fix:** report only what no code path can recover from. Higgsfield: absent, unreadable
  (T-03-01's torn-file signature), or no refresh token behind the access token. Accounts:
  lapsed past `ACCOUNT_TOKEN_LAPSED_GRACE_HOURS` (168h, one publishing cadence) and
  `status = 'active'`. Both negative controls are tested explicitly.
- **Consequence:** `STALE_CREDENTIAL_LOOKAHEAD_HOURS` was not created. A constant that
  cannot fire without firing constantly is not a knob, and leaving a dead one in the file
  would imply a window that is being applied.

### 3. [Rule 2] Test isolation for the tables the new checks read

`clean_ops_tables` does not truncate `accounts`, which was fine while no check read it.
`tests/test_outbox.py` and `tests/test_tiktok_oauth.py` both seed an `active` account with a
past `token_expires_at` and, under conftest's clean-*before*-not-after policy, leave it
behind. An autouse fixture scoped to `tests/test_health.py` truncates `accounts` and points
the credential read at a controlled temp file. Scoped to this module rather than widened into
conftest's shared `OPS_TABLES`, which would change table state for every other module.

### 4. `check_health` already logged `health.checked` unconditionally

Task 3's action asked for this to be made unconditional. It already was
(`ops/health.py`, written last with the pre-run high-water mark). Verified with a test rather
than changed — `test_severity_the_health_checked_marker_is_written_even_with_zero_findings`.

## Is the block-rate signal real or a proxy?

**Real, with one measured limitation stated in the code.** It counts HTTP 403/429 and
challenge-page markers observed at the fetch boundary. It does not read
`research.heal_rejected` or `research.canary_failed`, and
`test_block_rate_selector_drift_alone_never_fires_the_block_rate_check` proves a hundred of
those move it by nothing.

The limitation, labelled `[ASSUMED]` at `CHALLENGE_MARKERS`: **no live block page has ever
been captured by this project.** Nobody has bought the residential proxy REQ-013 requires, so
everything below `_fetch_with_*` is unexercised and the marker list was written from generic
interstitial vocabulary, not from a page TikTok or Instagram actually served us. A false
negative here is silent — if the real interstitial says something the list does not contain,
the counter reads zero and health reports green while the scraper is fully blocked. The HTTP
403/429 half does not share that weakness on the camoufox path, and does on nodriver, which
surfaces no status at all.

## Known Stubs

| Item | File | Reason |
|---|---|---|
| `CHALLENGE_MARKERS` is `[ASSUMED]`, never measured against a live block page | `worker_scraper/browser.py` | No residential proxy exists (REQ-013); the first live block is the measurement that fixes it |
| `_fetch_with_nodriver` returns `status=None` always | `worker_scraper/browser.py` | `get_content()` carries no response; recovering it needs a CDP handler across a navigation no live page has run |
| `BLOCK_RATE_THRESHOLD` / `BLOCK_RATE_WINDOW_HOURS` uncalibrated | `ops/health.py` | No observed block distribution exists to calibrate against; both are module constants so the first observation moves them |

## Deferred (out of scope — not caused by this plan)

Two `tests/test_permission_discipline.py` failures exist on the shared branch, in files this
plan did not touch. Recorded, not fixed:

1. `test_no_forbidden_permission_mode_appears_in_production_code` — `publish/orchestrator.py: 'auto'`,
   introduced by 07-02 (`ca2cdfe`).
2. `test_the_production_package_list_covers_every_package_on_disk` — the `dashboard` package
   is not in `PRODUCTION_PACKAGES`, introduced by 07-01 (`79fd088`). This one matters: it means
   the REQ-003 engagement scan, the REQ-010 permission-mode scan and the SQL-composition scan
   do not currently reach the dashboard.

Also observed: a transient `ImportError: cannot import name 'IsolatedTargetUnsafe' from
'db.client'` during a full-module run, caused by a sibling executor's in-flight write to
`db/client.py` and `ops/backup.py` inside this worktree. It did not reproduce.

## Verification

`pytest tests/test_health.py -q` — **55 passed** (baseline before this plan: 18).

Collection counts read before trusting any green, per the Wave 1 lesson:

| Command | Collected | Result |
|---|---|---|
| `-k stale_token` | **11** of 29 | 11 passed |
| `-k block_rate` | **15** of 44 | 15 passed |
| `-k "build_identity or severity"` | **11** of 55 | 11 passed |
| (whole module) | **55** | 55 passed |

Regression, unchanged by this plan: `test_higgsfield_cli.py` + `test_higgsfield_credential_watch.py`
43 passed; `test_scrape_ingest.py` + `test_worker_launch.py` + `test_research_stage.py` +
`test_research_identity.py` 163 passed, 2 skipped; `test_health_asset_bucket.py` +
`test_crash_resume.py` + `test_tracer_pipeline.py` green.

## Self-Check: PASSED

All eight modified files exist on disk; all six task commits are present in
`git log` (`e5d9b4a`, `07f2cbb`, `6ee5bcc`, `64ae6ad`, `a74c50b`, `8ebf813`).
