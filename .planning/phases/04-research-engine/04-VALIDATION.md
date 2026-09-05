---
phase: 4
slug: research-engine
# status lifecycle: draft (seeded by plan-phase) → validated (set by validate-phase §6)
status: validated
nyquist_compliant: true
wave_0_complete: true
created: 2026-09-04
bound_to_artifacts: 2026-09-05
---

# Phase 4 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.
> Seeded by `/gsd:plan-phase 4` from `04-RESEARCH.md` § Validation Architecture and the six
> plan files. Phase-specific reality: two live checks are operator-gated (residential proxy,
> YouTube API key) and MUST report SKIPPED with a stable reason, never FAILED, until the
> operator acts — plan 04-06 Task 3 asserts the skip-reason inventory so deferral cannot
> silently become forgetting.
>
> **Bound back to executed artifacts on 2026-09-05.** Until then this file still read
> `status: draft`, `nyquist_compliant: false`, `wave_0_complete: false`, with every Task ID
> `TBD` and every row `❌ W0 / ⬜ pending` — against **six executed plans**, a code review, a
> review-fix pass, a security audit, a security-fix pass, a verification, and a residual-defects
> pass. A validation document that says nothing was run cannot be used to check anything.
> What follows is measured: every count comes from `pytest --collect-only` on 2026-09-05, and
> every green mark comes from a run recorded under **Measured Results** below.
>
> **Nothing here is upgraded.** Phase 4's honest state is 1 of 5 ROADMAP criteria MET and 4
> PARTIAL (`04-VERIFICATION.md`). A green test row in this table is a statement about a test,
> and where that test runs against CONSTRUCTED inputs or a FAKED model the row says so instead
> of borrowing the criterion's authority. The sentence `04-SECURITY.md` opens with governs this
> whole document: **almost nothing in this phase has ever run against the live world.**

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | pytest with `asyncio_mode = "auto"`, `slow` marker for live-network / live-Haiku / live-worker tests |
| **Config file** | `pyproject.toml` `[tool.pytest.ini_options]` (VERIFIED) |
| **Quick run command** | `.venv/Scripts/python.exe -m pytest tests/test_<file>.py -x -q` |
| **Full suite command** | three chunks — `tests/test_[a-f]*.py`, `tests/test_[g-q]*.py`, `tests/test_[r-z]*.py`. The seeded command `pytest tests/ -q -m "slow or not slow"` is **withdrawn**: a single `tests/` run exceeds the 10-minute foreground cap, and `-m slow` wholesale rewrites committed fixtures (see the run-hygiene note) |
| **Baseline collected** | 1,432 non-slow at 03-06 partial (STATE 2026-09-03) — the seeded "re-collect at Wave 1 start" was never done; done here instead |
| **Collected now** | **2,108** total; 51 `slow` deselected → **2,057 non-slow**. Phase 4's 14 files account for **513** of them (5 `slow`, 508 non-slow) |
| **Measured runtime** | targeted single file 1–60s · Phase 4's own 14 files non-slow **8m25s** · whole non-slow suite ~14–19 min across three chunks. The seeded "~2–4min" estimate was wrong by roughly 5x |
| **Test database** | `supabase_db_url_test`, a SEPARATE Supabase project (G-02-1). `tests/conftest.py` refuses production and takes a cross-process advisory lock so two concurrent runs queue rather than truncating each other |
| **Production database** | at migration **004**. `competitor_medians` and `selector_store` do not exist there. Every row below was measured against the TEST project; the research pipeline cannot execute in production at all today (`04-VERIFICATION.md`, DV-11) |

---

## Sampling Rate

- **After every task commit:** targeted quick command for the file(s) touched. This is the
  <60s loop; the non-slow suite is not and was never going to be.
- **After every plan wave:** the three-chunk non-slow suite. The seeded "full suite including
  `slow`" is **withdrawn** — `-m slow` across `tests/` rewrites committed Creative Center
  fixtures and spends real money on live Haiku, so slow tests are run individually and named.
- **Before `/gsd:verify-work`:** three-chunk non-slow suite green, plus the operator-gated tests
  run individually so their asserted skip reasons are read rather than assumed.
- **Max feedback latency:** 60 seconds for the **targeted** command. The original "60 seconds
  for non-slow" line was already false at Wave 1 and is corrected here to the measured figure
  rather than left standing as a target nobody was meeting.
- **Continuity rule:** no 3 consecutive tasks without an `<automated>` verify — held; all 18
  plan tasks carry one.

---

## Per-Task Verification Map

Task IDs are `<plan>/T<n>`, bound to the `<name>Task n: …</name>` elements in the six plan
files. Counts are from `pytest --collect-only` on 2026-09-05; `(n slow)` counts the `slow`-marked
subset of that file.

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 04-01/T1 | 04-01 | 1 | supply chain | T-04-SC | Five packages human-verified before any install; zendriver excluded pending AGPL decision | checkpoint | `.venv/Scripts/python.exe -c "import bs4, lxml"` | ✅ n/a | ✅ done — prints `4.15.0 6.1.3`; zendriver confirmed absent from the venv |
| 04-01/T2 | 04-01 | 1 | criterion 5 | T-04-01 | Live Creative Center data → staged `trend_signals` rows; velocity refuses unmeasurable windows; ingest idempotent | unit + slow live | `pytest tests/test_creative_center.py tests/test_trend_velocity.py -x -q` | ✅ 30 (1 slow) + 40 | ✅ green — **and genuinely live**: 3 real rows reproduced by the verifier (`dollyparton` 2.22x, `worththesearch` 2.75x, `sohochic` 1.48x) |
| 04-01/T2 | 04-01 | 1 | criterion 1 (spine) | T-04-03 | Digest traces every named trend to a row id; empty ingest surfaces loudly; digest persisted + paged | unit | `pytest tests/test_digest.py -x -q` | ✅ 37 | ✅ green *(the spine only — one of the digest's four sections has real data behind it, and not in production)* |
| 04-01/T3 | 04-01 | 1 | fake grounding (D-10) + velocity edges | T-04-01 | Fake's emitted key set ⊆ live-captured envelope keys; flat series is neutral at n=7/30/90 (CR-02); package-drift guard | structural + unit | `pytest tests/test_trend_velocity.py tests/test_fakes.py -x -q` | ✅ 40 + 161 | ✅ green |
| 04-02/T1 | 04-02 | 2 | criterion 4 / REQ-005 thinking | T-04-04/T-04-04b | `outlier_score = views ÷ same-window, SAME-PLATFORM median` at the `(competitor_id, platform)` grain — grain-proof test with a two-platform, order-of-magnitude competitor fails under pooling; min-n floor refuses per partition (null=refuse); display rollup excluded from scoring | unit | `pytest tests/test_scoring.py -x -q` | ✅ 34 | ✅ green **as a unit proof only** — ⚠️ every passing test supplies the floor EXPLICITLY. `competitor_median_min_n: null` means no score has ever been computed on a path that reads the invariant |
| 04-02/T2 | 04-02 | 2 | REQ-009 | T-04-06 | Tagging ledger row written BEFORE the model call; over-cap refuses; closed-vocabulary schema cages hostile captions | unit | `pytest tests/test_tagging.py -x -q` | ✅ 34 | ✅ green — ordering mutation-verified; the ledger AMOUNT was a fixed constant measured 20x low and was replaced post-verification (see Post-phase corrections) |
| 04-02/T3 | 04-02 | 2 | criterion 1 / REQ-004 | T-04-07/T-04-08 | Rendered digest traceability (invented line fails); below-floor patterns absent; immature publications never compared | unit | `pytest tests/test_digest.py -x -q` | ✅ 37 | ✅ green — traceability is mutation-verified in BOTH halves (resolvable id AND that row's own entities), and no LLM survives the AST scan |
| 04-03/T1 | 04-03 | 2 | SPIKE-003 carry-in | T-04-11 | `nodriver` imports on 3.14; simulated clean reinstall repaired by `ensure_nodriver_importable` in a fresh interpreter; repair failure raises | subprocess unit | `pytest tests/test_nodriver_patch.py -x -q` | ✅ 19 | ✅ green — the IMPORT half of SPIKE-003. The measurement half (100 paced live requests per platform per tool) has never run |
| 04-03/T2 + T3 | 04-03 | 2 | REQ-013 clauses 2+3 | T-04-09/T-04-10 | Planted profile credential caught; marker env vars caught; unreadable profile REFUSES; allowlist-built child env proven clean at the boundary | unit + subprocess | `pytest tests/test_research_identity.py tests/test_worker_launch.py -x -q -m "not slow"` | ✅ 64 + 33 | ✅ green — clause 3 is proven at a real subprocess boundary; clause 2 is proven only against SYNTHETIC profiles (DV-8), never a real browser's output |
| 04-03/T2 | 04-03 | 2 | REQ-013 clause 1 | T-04-09 | `check_egress_isolation` raises `EgressIsolationUnverifiable` when unmeasurable; measured-equal is a Violation; live divergence test skips-with-reason until proxy exists | unit + gated slow | `pytest tests/test_research_identity.py -x -q -m slow` | ✅ 1 slow | **⬜ SKIPS — it does not pass.** Re-measured 2026-09-05: `1 skipped`, reason names `research_proxy_url`. Criterion 3 is 2 of 3 clauses; the unmeasured one is the critical one |
| 04-03/T3 | 04-03 | 2 | package boundary | T-04-10 | `worker_scraper` and `research` are inside `PRODUCTION_PACKAGES`, so the permission-discipline scan covers the new packages rather than skipping past them | static | `pytest tests/test_permission_discipline.py -x -q` | ✅ 34 | ✅ green — previously unlisted in this table; it is a Phase 4 file-modified target and the scan is worthless if the new packages are outside it |
| 04-04/T2 | 04-04 | 3 | REQ-017 | T-04-14 | Deliberately broken selector heals: candidate re-run on the triggering page, validated against the SAME schema, then persisted; event recorded | integration | `pytest tests/test_selector_heal.py -x -q` | ✅ 48 | ✅ green **as a loop proof only** — ⚠️ every heal in the suite is driven by an INJECTED FAKE against a CONSTRUCTED fixture page. **REQ-017 is NOT met**: no frontier model has ever generated a selector and no selector has ever seen a live page |
| 04-04/T1 + T2 | 04-04 | 3 | REQ-017 (malformed) | T-04-14 | Malformed-but-non-empty (schema-defined, `strict=True`) triggers heal, is NEVER ingested; rejected candidate never persisted; the HTTP-200-carrying-`{"code":40101}` shape 04-01 measured is one of the three reasons | integration | `pytest tests/test_selector_heal.py tests/test_selectors.py -x -q` | ✅ 48 + 49 | ✅ green — "malformed" is a Pydantic model, not a heuristic. Same constructed-input caveat as the row above |
| 04-04/T2 | 04-04 | 3 | REQ-009 / injection | T-04-13/T-04-16 | Heal ledger-before-call ordering; grammar allowlist rejects injected candidates before execution; one heal per template per run | unit | `pytest tests/test_selector_heal.py -x -q` | ✅ 48 | ✅ green — the cage was PROBED rather than read: 30 candidates in `04-SECURITY.md`, 8 more in `04-VERIFICATION.md`, accepted set unchanged, CR-01's legal-grouping crash now a `SelectorGrammarRejected` refusal |
| 04-04/T3 | 04-04 | 3 | seam wiring | T-04-15 | Ingest call order observed at seams (launch → extract → validate → persist; heal in-flow); idempotent on `(competitor_id, url)`; dead-letter pages, run continues | integration | `pytest tests/test_scrape_ingest.py -x -q -m "not slow"` | ✅ 28 | ✅ green — the seam is proven. **No browser has ever rendered a page** (DV-2); the `slow` live scrape SKIPS on the same missing proxy |
| 04-05/T1 | 04-05 | 2 | source coverage | T-04-18/T-04-19 | YouTube doc-grounded fake + fixtures; 1-unit endpoints; quota events; key-gated live test skips-with-reason; sentinel-key leak-scan across all fail-mode log paths + committed-fixture scan for key material | unit + gated slow | `pytest tests/test_youtube.py -x -q -m "not slow"` | ✅ 32 (+1 slow) | ✅ green non-slow; **the live leg SKIPS** (`youtube_api_key` unset). The `X-goog-api-key` transport is `[M]` doc-grounded and unobserved (DV-4) |
| 04-05/T2 | 04-05 | 2 | REQ-013 (egress routing) | T-04-20 | Trends refuses without isolated egress (no request attempted); isolation AST scan proves zero consumers; digest/velocity complete with trends absent | unit + static | `pytest tests/test_trends.py -x -q` | ✅ 24 | ✅ green — ⚠️ and the module is inert twice over (`DEFAULT_TRENDS_TERMS = ()` plus the egress gate), so it has never run (DV-7) |
| 04-06/T1 | 04-06 | 4 | REQ-014 pattern | T-04-22 | Kill-and-resume completes the research run without repeating a completed stage or duplicating rows | integration | `pytest tests/test_research_stage.py -x -q -m "not slow"` | ✅ 37 (+1 slow) | ✅ green |
| 04-06/T1 | 04-06 | 4 | REQ-017 (canary) | T-04-23 | Weekly canary exercises every `selector_store` template during scrape; canary failure routes into heal; a template with no target is reported unexercised, never invented | integration | `pytest tests/test_research_stage.py -x -q -m "not slow"` | ✅ 37 | ✅ green **in test only** — ⚠️ `run_scrape` returns at the no-proxy branch before reaching the canary, so it **cannot execute today**. Built, tested, unreachable |
| 04-06/T2 | 04-06 | 4 | operations | T-04-24 | `research_trigger_enabled` false/absent registers NO job; enabled drives the real `create_run` path; resume-before-create ordering | integration | `pytest tests/test_research_stage.py -x -q -m "not slow"` | ✅ 37 | ✅ green — and the flag is `false`, so **the whole weekly path ships DARK** (DV-10). `04-VERIFICATION.md` recommends it stay dark |
| 04-06/T3 | 04-06 | 4 | criteria 1+5 live | T-04-23 | Full live weekly run (Creative Center real; other legs per available secrets); live digest passes the SAME traceability assertion; skip-reason inventory asserted | slow live | `pytest tests/test_research_stage.py -x -q -m slow` | ✅ 1 slow | ⚠️ **FLAKY, and not re-run since the fix.** `04-VERIFICATION.md` ran it twice: **1 FAILED, 1 PASSED**. Commit `7eaa594` fixes the failure mode; the live test has NOT been re-run since |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

### The rows that are not plainly green, and why they must stay that way

Four things in this table would each be a lie if rounded up.

1. **Criterion 3 is PARTIAL, 2 of 3 clauses, and the missing clause has no test result — it has
   a skip.** Re-measured on 2026-09-05: `pytest tests/test_research_identity.py -m slow` reports
   `1 skipped`, never `1 passed`, and the reason names the secret, the command and the word
   UNVERIFIED. No residential proxy exists. Egress-IP divergence is **unmeasured**.
   `test_every_operator_gated_check_still_skips_with_its_named_reason` asserts the skip by AST
   and fails the moment a secret is stored, so the deferral cannot become a forgetting.

2. **REQ-017 is NOT met.** The heal loop is the best-tested thing in the phase and 48 green
   tests say so. What they do not say: **no frontier model has ever generated a selector** and
   **no selector has ever seen a live page**. `HEAL_MODEL = "claude-sonnet-5"` is wired and the
   production path is proven to reach `run_structured_call`, but it has never produced an
   answer. The canary is built and cannot run. The requirement's own opening sentence is the
   part that is unproven.

3. **`competitor_median_min_n` is `null` and refuses all outlier scoring.** Criterion 4 is two
   separate facts and only the first is certified here: the arithmetic and the
   `(competitor_id, platform)` grain are exact and unit-proven (a refused partition writes a
   NULL median, so a score cannot leak by branch); and the **production path computes nothing**,
   because `_resolve_floor` raises `ScoringConfigNotSet` and `run_score` lets it propagate.
   Every green row in `tests/test_scoring.py` passes the floor explicitly. No outlier score has
   ever been computed on a path that reads the invariant.

4. **Criterion 1 is PARTIAL.** The structural proxy holds — traceability mutation-verified in
   both halves, no LLM in assembly under an AST scan, honest per-section empty states, REQ-004
   maturation split. But of the digest's four sections only TRENDS has real data behind it,
   only in the test project, and **production is at migration 004** so the pipeline cannot
   execute there at all. WR-04 is also still open: `research/digest.py` contains no `posted_at`
   predicate anywhere (grep-confirmed, 0 hits), so the outlier section drifts to an all-time
   top-N under a header claiming a trailing window — latent only because scoring refuses.

**Criterion 5 is the only one MET**, and it is the only one with live proof: real anonymous
HTTPS against the Creative Center surface, three staged `trend_signals` rows read back out of
the database by the verifier rather than taken from a SUMMARY.

### Post-phase corrections, recorded so the map stays true

`04-VERIFICATION.md` found a defect no plan task covered and no review or audit had recorded:
the live weekly run **failed 1 of 2 attempts** on `ResultError: Reached maximum budget ($0.1)`
from the live Haiku tagging call, which propagated through `run_score` and cost the operator the
entire digest — including the trends and own-performance sections that need no classifier. It
also measured `TAGGING_LLM_COST_USD = 0.0050` to be a **constant, not a measurement**, at least
20x below a real refused call, and traced that constant into `04-06-SUMMARY.md` as a `[V]`-tagged
"measured cost" — the `[M]`-laundered-into-fact failure `CLAUDE.md` names as this project's most
likely cause of death.

Both were fixed after the phase by commit `7eaa594`: `TaggingUnavailable` now mirrors the
existing dead-source contract (narrow catch — `StructuredCallFailed` and the SDK's own error
family only; `SpendCapExceeded` still propagates, and so does every bug in our own code), the
RECURRING PATTERNS header carries its own skip, and the ledger writes a real reservation
reconciled against `ResultMessage.total_cost_usd`, with an unmeasured cost recorded as an absence
rather than replaced by a plausible small number. Six mutations, six caught. Recorded here rather
than folded into 04-02/T2, because it was not that task's coverage and pretending otherwise would
hide that verification — not planning, not review, not the audit — is what caught it.

**Four review findings remain OPEN in the tree** and are covered by nothing above, by design.
All four fire on the unattended path, which is the path that ships dark:

- **WR-04** — the outlier section is unwindowed (0 `posted_at` references in `digest.py`).
- **WR-08** — a mid-job dead letter reports `rows_written=0`; true for `WorkerFailed`, false for
  `HealRejected`, which the same `except` clause catches after pages already committed.
- **WR-09** — no unique index on `trend_signals (platform, kind, identifier, day)`; grep across
  every migration confirms. Two overlapping runs both insert and the digest double-counts.
- **WR-10** — `DEFAULT_TIMEOUT_S = 900` (`research/worker_launch.py:59`) ignores in-worker pacing.

`04-REVIEW.md`'s frontmatter still reads `status: issues_found` and carries no resolution
section, so the tree is ahead of that document.

---

## Wave 0 Requirements

All complete — every named file exists, is collected, and its non-slow cases are green.

- [x] `tests/test_creative_center.py` (30, 1 slow), `tests/test_trend_velocity.py` (40),
      `tests/test_digest.py` (37) — criterion 5 formula + refusals, digest traceability spine (04-01)
- [x] `tests/fixtures/research/creative_center/` — VERBATIM live-captured envelopes with
      provenance README. The endpoint is undocumented and was found by reading a minified
      bundle; it will move (DV-6)
- [x] `tests/test_scoring.py` (34), `tests/test_tagging.py` (34) — criterion 4 + min-n refusal;
      tagging cage + ledger ordering (04-02)
- [x] `tests/test_nodriver_patch.py` (19), `tests/test_research_identity.py` (65, 1 slow),
      `tests/test_worker_launch.py` (33) — REQ-013 clauses 2+3 proven, clause 1's live leg
      skipping cleanly rather than failing, + patch durability (04-03)
- [x] `tests/test_selectors.py` (49), `tests/test_selector_heal.py` (48),
      `tests/test_scrape_ingest.py` (29, 1 slow) — REQ-017 full battery per REQUIREMENTS'
      verification contract (04-04)
- [x] `tests/fixtures/research/pages/` — page fixtures with an honest `[M]` provenance README.
      **These are CONSTRUCTED, not captured** (DV-5) and the README says so
- [x] `tests/test_youtube.py` (33, 1 slow), `tests/test_trends.py` (24) +
      `tests/fixtures/research/youtube/`, `tests/fixtures/research/google_trends/` — doc-grounded
      per D-10's definition, labeled (04-05)
- [x] `tests/test_research_stage.py` (38, 1 slow) — pipeline resume, canary, trigger gating,
      live run (04-06)
- [x] Dependency install behind the 04-01 package-legitimacy checkpoint: beautifulsoup4 4.15.0 +
      lxml 6.1.3, nodriver 0.50.3 + camoufox 0.5.5, google-api-python-client 2.200.0 — all five
      confirmed installed in the venv; **zendriver confirmed absent**, its exclusion now resting
      on redundancy rather than licence (D-52 accepted nodriver's AGPL-3.0, DV-9)
- [x] `db/migrations/006_competitor_median_grain.sql` and `007_selector_store.sql` present on
      disk and applied to the TEST project. **Neither is applied to production** — production
      `schema_migrations` stops at 004 (DV-11)

Two files were extended beyond the Wave 0 list and are load-bearing rather than incidental:
`tests/test_permission_discipline.py` (34) covers the new `research` and `worker_scraper`
packages, without which the scan would silently step past everything this phase built; and
`tests/test_fakes.py` (161) carries the observed-key-set grounding test for
`fake_creative_center` — a fake that invents its shape proves nothing (WINDOWS #4).

---

## Measured Results

Phase 4's own 14 files, run against the real networked test Supabase project on 2026-09-05:

| Run | Result |
|-----|--------|
| 14 phase-4 files, `-m "not slow"` | **508 passed, 5 deselected, 0 failed** (8m25s) |
| `pytest --collect-only -q tests/` | **2,108 collected**; 51 `slow` → **2,057 non-slow** |
| Whole non-slow suite, three chunks (`04-VERIFICATION.md`, same day, pre-`7eaa594`) | **2,041 passed, 0 failed** across 3m25s / 7m44s / 7m57s |

Operator-gated live tests, run individually on 2026-09-05 — **all three skip, none passes:**

```
3 skipped in 2.02s
SKIPPED tests/test_research_identity.py:621  REQ-013 clause 1 (live egress divergence) is UNVERIFIED:
        no residential proxy is stored under the secrets entry 'research_proxy_url' ...
SKIPPED tests/test_scrape_ingest.py:938      (same reason)
SKIPPED tests/test_youtube.py:769            The live YouTube path is UNVERIFIED: no API key ...
```

Live tests that have run for real:

| Test | Result |
|---|---|
| `test_live_creative_center_end_to_end` | **PASSED** — 3 real `trend_signals` rows, reproduced by the verifier |
| `test_live_the_weekly_research_run_end_to_end` | **FAILED then PASSED** on 2026-09-05, before `7eaa594`. Not re-run since |

**A run-hygiene note for whoever repeats this.** Three things will mislead you and none is a
phase defect. (1) `tests/test_creative_center.py::test_live_creative_center_end_to_end` is
`slow` and **rewrites the committed fixtures** under `tests/fixtures/research/creative_center/`
as a side effect; deterministic assertions pinned to those envelopes can then go red against a
curve that grew a point. Revert the fixtures or update the assertions deliberately. This is why
`-m slow` is not run wholesale. (2) `--basetemp` must point at a directory whose PARENT exists —
pytest creates the leaf only, and a missing parent surfaces as hundreds of unrelated
`FileNotFoundError [WinError 3]`. (3) `tests/conftest.py` takes a cross-process lock; a second
concurrent run against the same test project surfaces as ~700 `QueryCanceled` setup errors
rather than one clear message. The guard is behaving correctly — serialise the runs.
`tests/test_permission_discipline.py` is also collected by more than one chunk glob, so naive
chunk-summing double-counts it.

---

## Manual-Only Verifications

`04-SECURITY.md`'s ten Deferred Verifications plus the verifier's two additions are carried here
rather than left in a document nobody reads before a live run, because every one of them is a
thing this table would otherwise let a green test imply.

| Behavior | Requirement | Why Manual | Test Instructions | Status |
|----------|-------------|------------|-------------------|--------|
| Package legitimacy sign-off | supply chain (T-04-SC) | The automated audit seam was unavailable to RESEARCH; verdicts are manually reasoned, so a human eye on each registry page is the control | 04-01 Task 1's blocking checkpoint: five pypi.org pages, name/version/repo match; attestations shown where they exist | ✅ done — operator approved; all five pinned and installed, zendriver excluded |
| The digest is "genuinely worth reading" | criterion 1 | The structural proxy is automated; the subjective judgment is not | Read the live-delivered digest. Is every line specific, sourced, and would you act on it? | ⬜ open — and note what there is to read today: a **four-empty-section degraded digest**. Worth reading for what it says about degradation reporting, not about findings |
| Residential proxy purchase + live egress divergence | REQ-013 clause 1 / criterion 3 | A purchase decision ("ask first" — a paid service not in the budget) | Operator buys, stores via `ops/store_secret.py`, re-runs `pytest tests/test_research_identity.py -m slow`; the skip converts to a live assertion with zero code change | ⬜ **open — this is DV-1.** Criterion 3 stays PARTIAL: clauses 2+3 proven, clause 1 **unmeasured**. The single highest-leverage unblock in the phase — it also gates criterion 2's live half, REQ-017, SPIKE-003's measurement and DV-2/3/5/7 |
| **DV-2 — no browser has ever rendered a page** | criterion 2 / REQ-017 | Only a live run can exercise it | Everything below `_fetch_with_nodriver` / `_fetch_with_camoufox` is UNEXERCISED: no navigation, no proxy honoured, no media request blocked. What is measured is narrower — camoufox's binary downloads and returns `--version` exit 0 | ⬜ open — **treat the first live run as suspect** |
| **DV-5 — the page fixtures are CONSTRUCTED, not captured** | REQ-017 | Only a live page capture resolves it | `research/selectors.py:807` seeds `script#__IG_POST_DATA__`, an **invented element id** confirmed to exist nowhere outside this repo's own fixtures. Green extraction tests prove the machinery and nothing about the real 2026 DOM | ⬜ open — **the seeded Instagram selector will very likely fail on first live use.** That is the condition the heal path exists for, disclosed rather than laundered |
| DV-3 — `_install_proxy_auth` (CDP 407) unexercised | REQ-013 | No subscription, so no 407 has ever been answered | It and `setBlockedURLs` fire on the same first live request — two unproven mechanisms at once. The `set_blocked_ur_ls` keyword defect (fixed) proves that path had never executed | ⬜ open, resolves with the proxy |
| DV-4 — the YouTube header transport is `[M]` | source coverage | Requires the live API | `developerKey=None` + `X-goog-api-key` is `[V]` against Google's docs and unverified against the surface. Stronger than scrubbing the URI; still documentation, not observation | ⬜ open, resolves with the key |
| DV-6 — the Creative Center endpoint is undocumented | criterion 5 | Only re-running against the live surface tells you | Found by reading a minified bundle; it will move. Fixtures plus the capture manifest make the next move a diff, not a rewrite | ⚠️ working as of 2026-09-05 — the only source that ran live |
| DV-7 — Google Trends is inert twice over | REQ-013 | Never run | `DEFAULT_TRENDS_TERMS = ()` plus the egress gate. Related unscrubbed path: `research/trends.py` has no `_scrub` equivalent and `TrendsUnavailable`'s text flows into the digest and onward to Telegram | ⬜ open |
| DV-8 — the profile scan is proven only on synthetic profiles | REQ-013 clause 2 | Needs a real browser's output | Well-built — matches artefacts **by name**, so a DPAPI-encrypted store a content scan reads as clean is caught, and an absent directory is *unreadable* rather than clean. It has never looked at a real profile, and it `read_bytes()` every file — unmeasured against a real Chrome cache | ⬜ open — check before the proxy lands |
| DV-9 — `nodriver` is AGPL-3.0 | supply chain | A licence decision, not a test | Accepted by D-52 (operator, 2026-09-04). The register's original licence line was wrong in both directions and is void; zendriver's exclusion now rests on redundancy | ✅ accepted — an accepted condition, **not** a verified-clean one |
| **DV-10 — the whole weekly path ships DARK** | operations | A flag, not a test | `config/invariants.yaml:138 research_trigger_enabled: false`; `scheduler.py` registers `trigger:research` only when true. **The flip to `true` is the event that makes the entire threat register live** | ⬜ deliberately open — `04-VERIFICATION.md` recommends it stay dark until the migrations, the floor and the open WRs are settled |
| **DV-11 — production is at migration 004** | criterion 1 | A deployment action | `competitor_medians` and `selector_store` do not exist in production; migrations 005–008 have never been applied there. Every control depending on them is unexercisable in production | ⬜ open — this is the plainest reason criterion 1 is not met, and it is a standing deployment lag rather than something Phase 4 introduced |
| DV-12 — the live weekly run is flaky | criterion 1 | Only repeated live runs measure it | Failed 1 of 2 attempts pre-`7eaa594`. The failure mode is fixed and mutation-verified, but the **live** test has not been re-run since | ⬜ open — re-run `pytest tests/test_research_stage.py -m slow` and record the outcome either way |
| YouTube API key creation | source coverage | Google Cloud Console dashboard work | Operator creates the restricted key, stores it machine-scoped; the live test converts from skip to pass | ⬜ open — the only remaining non-scraper route to competitor rows |
| `competitor_median_min_n` value | criterion 4 / REQ-008 | A governance number (RESEARCH A2: ~10 recommended, unconfirmed) | Operator sets it in `config/invariants.yaml` after reading 04-02's SUMMARY note | ⬜ open — `null`, and **refusing all outlier scoring today**. A real weekly run fails at `research_score` by design |
| The tagging-failure policy | REQ-009 / operations | A policy call, not a bug fix | `run_scrape` degrades for its dependency; `run_score` fails closed for `ScoringConfigNotSet` and now degrades for a transient classifier error. Confirm that asymmetry is intentional | ⬜ open — surfaced by `04-VERIFICATION.md`, implemented one way by `7eaa594`, not ratified |
| SPIKE-003 measurement half | phase gate honesty | 100 paced live requests per platform per tool need the proxy and a night of traffic | Runs per the spike README protocol once the proxy exists; NOT a phase-4 exit criterion | ⬜ open — record its continued deferral so the PARTIAL verdict is not laundered into VALIDATED |

---

## Validation Sign-Off

- [x] All tasks have `<automated>` verify or Wave 0 dependencies — all 18 plan tasks carry one
- [x] Sampling continuity: no 3 consecutive tasks without automated verify
- [x] Wave 0 covers all MISSING references — every named file exists and is collected
- [x] No watch-mode flags
- [x] Feedback latency < 60s for the **targeted** command (the suite figures are corrected above
      to the measured 8m25s / 14–19 min rather than left as an unmet 60s target)
- [x] `nyquist_compliant: true` set in frontmatter

**Approval:** the automated map is bound to executed artifacts and the non-slow half is green —
508 passed, 0 failed. **This is not a phase pass.** `04-VERIFICATION.md` records
`status: gaps_found`, 1 of 5 ROADMAP criteria MET and 4 PARTIAL. Criterion 3's clause 1 skips
rather than passes, REQ-017 is NOT met, `competitor_median_min_n` refuses all scoring,
production is at migration 004, four warning-tier review findings are open in the tree, and the
weekly trigger ships dark on the verifier's explicit recommendation. Nothing in this document
upgrades any of that.
