---
phase: 4
slug: research-engine
# status lifecycle: draft (seeded by plan-phase) → validated (set by validate-phase §6)
status: draft
nyquist_compliant: false
wave_0_complete: false
created: 2026-09-04
---

# Phase 4 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.
> Seeded by `/gsd:plan-phase 4` from `04-RESEARCH.md` § Validation Architecture and the six
> plan files. Phase-specific reality: two live checks are operator-gated (residential proxy,
> YouTube API key) and MUST report SKIPPED with a stable reason, never FAILED, until the
> operator acts — plan 04-06 Task 3 asserts the skip-reason inventory so deferral cannot
> silently become forgetting.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | pytest with `asyncio_mode = "auto"`, `slow` marker for live-network / live-Haiku / live-worker tests |
| **Config file** | `pyproject.toml` `[tool.pytest.ini_options]` (VERIFIED) |
| **Quick run command** | `.venv/Scripts/python.exe -m pytest tests/test_<file>.py -x -q` |
| **Full suite command** | `.venv/Scripts/python.exe -m pytest tests/ -q -m "slow or not slow"` |
| **Baseline collected** | 1,432 passing non-slow at 03-06 partial (STATE 2026-09-03; re-collect at Wave 1 start) |
| **Estimated runtime** | quick ~2–5s · non-slow suite ~2–4min · slow adds live Creative Center fetches (free) + bounded Haiku tagging (cents) |

---

## Sampling Rate

- **After every task commit:** targeted quick command for the file(s) touched, then `-m "not slow"` suite
- **After every plan wave:** full suite including `slow` (Creative Center live fetches are free; tagging live calls are Haiku, capped)
- **Before `/gsd:verify-work`:** full suite green including slow, with the operator-gated tests reporting their asserted skip reasons
- **Max feedback latency:** 60 seconds for non-slow
- **Continuity rule:** no 3 consecutive tasks without an `<automated>` verify

---

## Per-Task Verification Map

Task IDs are bound by `/gsd:validate-phase` once execution artifacts exist. Every row maps to at
least one plan task's `<automated>` verify.

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| TBD | 04-01 | 1 | criterion 5 | T-04-01 | Live Creative Center data -> staged trend_signals rows; velocity refuses unmeasurable windows; ingest idempotent | unit + slow live | `pytest tests/test_creative_center.py tests/test_trend_velocity.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 04-01 | 1 | criterion 1 (spine) | T-04-03 | Digest traces every named trend to a row id; empty ingest surfaces loudly; digest persisted + paged | unit | `pytest tests/test_digest.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 04-01 | 1 | supply chain | T-04-SC | Five packages human-verified before any install; zendriver excluded pending AGPL decision | checkpoint | `.venv/Scripts/python.exe -c "import bs4, lxml"` | ❌ W0 | ⬜ pending |
| TBD | 04-02 | 2 | criterion 4 / REQ-005 thinking | T-04-04/T-04-04b | outlier_score = views ÷ same-window, SAME-PLATFORM median at the (competitor_id, platform) grain — grain-proof test with a two-platform, order-of-magnitude competitor fails under pooling; min-n floor refuses per partition (null=refuse; insufficient_history distinct outcome); display rollup excluded from scoring | unit | `pytest tests/test_scoring.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 04-02 | 2 | REQ-009 | T-04-06 | Tagging ledger row written BEFORE the model call; over-cap refuses; closed-vocabulary schema cages hostile captions | unit | `pytest tests/test_tagging.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 04-02 | 2 | criterion 1 / REQ-004 | T-04-07/T-04-08 | Rendered digest traceability (invented line fails); below-floor patterns absent; immature publications never compared | unit | `pytest tests/test_digest.py -x -q` | ⚠️ extend | ⬜ pending |
| TBD | 04-03 | 2 | SPIKE-003 carry-in | T-04-11 | nodriver imports on 3.14; simulated clean reinstall repaired by ensure_nodriver_importable in a fresh interpreter; repair failure raises | subprocess unit | `pytest tests/test_nodriver_patch.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 04-03 | 2 | REQ-013 clauses 2+3 | T-04-09/T-04-10 | Planted profile credential caught; marker env vars caught; unreadable profile REFUSES; allowlist-built child env proven clean at the boundary | unit + subprocess | `pytest tests/test_research_identity.py tests/test_worker_launch.py -x -q -m "not slow"` | ❌ W0 | ⬜ pending |
| TBD | 04-03 | 2 | REQ-013 clause 1 | T-04-09 | check_egress_isolation raises EgressIsolationUnverifiable when unmeasurable; measured-equal is a Violation; live divergence test skips-with-reason until proxy exists | unit + gated slow | `pytest tests/test_research_identity.py -x -q -m slow` | ❌ W0 (skips until proxy) | ⬜ pending |
| TBD | 04-04 | 3 | REQ-017 | T-04-14 | Deliberately broken selector heals: candidate re-run on triggering page, validated against the SAME schema, then persisted; event recorded | integration | `pytest tests/test_selector_heal.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 04-04 | 3 | REQ-017 (malformed) | T-04-14 | Malformed-but-non-empty (schema-defined) triggers heal, is NEVER ingested; rejected candidate never persisted | integration | `pytest tests/test_selector_heal.py tests/test_selectors.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 04-04 | 3 | REQ-009 / injection | T-04-13/T-04-16 | Heal ledger-before-call ordering; grammar allowlist rejects injected candidates before execution; one heal per template per run | unit | `pytest tests/test_selector_heal.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 04-04 | 3 | seam wiring | T-04-15 | Ingest call order observed at seams (launch -> extract -> validate -> persist; heal in-flow); idempotent on (competitor_id, url); dead-letter pages, run continues | integration | `pytest tests/test_scrape_ingest.py -x -q -m "not slow"` | ❌ W0 | ⬜ pending |
| TBD | 04-05 | 2 | source coverage | T-04-18/T-04-19 | YouTube doc-grounded fake + fixtures; 1-unit endpoints; quota events; key-gated live test skips-with-reason; sentinel-key leak-scan across all fail-mode log paths + committed-fixture scan for key material | unit + gated slow | `pytest tests/test_youtube.py -x -q -m "not slow"` | ❌ W0 | ⬜ pending |
| TBD | 04-05 | 2 | REQ-013 (egress routing) | T-04-20 | Trends refuses without isolated egress (no request attempted); isolation AST scan proves zero consumers; digest/velocity complete with trends absent | unit + static | `pytest tests/test_trends.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 04-06 | 4 | REQ-014 pattern | T-04-22 | Kill-and-resume completes the research run without repeating a completed stage or duplicating rows | integration | `pytest tests/test_research_stage.py -x -q -m "not slow"` | ❌ W0 | ⬜ pending |
| TBD | 04-06 | 4 | REQ-017 (canary) | T-04-23 | Weekly canary exercises every selector_store template during scrape; canary failure routes into heal | integration | `pytest tests/test_research_stage.py -x -q -m "not slow"` | ❌ W0 | ⬜ pending |
| TBD | 04-06 | 4 | operations | T-04-24 | research_trigger_enabled false/absent registers NO job; enabled drives the real create_run path; resume-before-create ordering | integration | `pytest tests/test_research_stage.py -x -q -m "not slow"` | ❌ W0 | ⬜ pending |
| TBD | 04-06 | 4 | criteria 1+5 live | T-04-23 | Full live weekly run (Creative Center real; other legs per available secrets); live digest passes the SAME traceability assertion; skip-reason inventory asserted | slow live | `pytest tests/test_research_stage.py -x -q -m slow` | ❌ W0 | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

---

## Wave 0 Requirements

- [ ] `tests/test_creative_center.py`, `tests/test_trend_velocity.py`, `tests/test_digest.py` — criterion 5 formula + refusals, digest traceability spine (04-01)
- [ ] `tests/fixtures/research/creative_center/` — VERBATIM live-captured envelopes with provenance README (WINDOWS #4: a fake that invents its shape proves nothing)
- [ ] `tests/test_scoring.py`, `tests/test_tagging.py` — criterion 4 + min-n refusal; tagging cage + ledger ordering (04-02)
- [ ] `tests/test_nodriver_patch.py`, `tests/test_research_identity.py`, `tests/test_worker_launch.py` — REQ-013 all three clauses (live-egress leg skips cleanly, not fails, while no proxy is configured) + patch durability (04-03)
- [ ] `tests/test_selectors.py`, `tests/test_selector_heal.py`, `tests/test_scrape_ingest.py` — REQ-017 full battery per REQUIREMENTS' verification contract (04-04)
- [ ] `tests/fixtures/research/pages/` — page fixtures with honest [M] doc-grounded provenance README until live capture upgrades them
- [ ] `tests/test_youtube.py`, `tests/test_trends.py` + `tests/fixtures/research/youtube/`, `tests/fixtures/research/google_trends/` — doc-grounded per D-10's definition, labeled (04-05)
- [ ] `tests/test_research_stage.py` — pipeline resume, canary, trigger gating, live run (04-06)
- [ ] Dependency install behind the 04-01 package-legitimacy checkpoint: beautifulsoup4 4.15.0 + lxml 6.1.3 (04-01), nodriver 0.50.3 + camoufox 0.5.5 (04-03), google-api-python-client 2.200.0 (04-05); zendriver EXCLUDED pending the AGPL-3.0 decision
- [ ] `db/migrations/006_competitor_median_grain.sql` (the (competitor_id, platform) median grain) applied before 04-02 tests run; `db/migrations/007_selector_store.sql` applied before 04-04 tests run

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|----------|-------------|------------|-------------------|
| Package legitimacy sign-off | supply chain (T-04-SC) | The automated audit seam was unavailable to RESEARCH; verdicts are manually reasoned, so a human eye on each registry page is the control | 04-01 Task 1's blocking checkpoint: five pypi.org pages, name/version/repo match; attestations shown where they exist |
| The digest is "genuinely worth reading" | criterion 1 | The structural proxy (traceability, threshold gating, no generated prose) is automated; the subjective judgment is not | At `/gsd:verify-work 4`: read the live-delivered digest. Is every line specific, sourced, and would you act on it? Record the judgment either way — the proxy passing does not close the criterion alone |
| Residential proxy purchase + live egress divergence | REQ-013 clause 1 / criterion 3 | A purchase decision ("ask first" — a paid service not in the budget) | Operator buys, stores the secret via ops/store_secret.py, re-runs `pytest tests/test_research_identity.py -m slow`; the skip converts to a live assertion with zero code change. Until then criterion 3 is PARTIAL: clauses 2+3 proven, clause 1 fail-closed-deferred |
| YouTube API key creation | source coverage | Google Cloud Console dashboard work | Operator creates the restricted key, stores it machine-scoped; live test converts from skip to pass |
| competitor_median_min_n value | criterion 4 / REQ-008 | A governance number (RESEARCH A2: ~10 recommended, unconfirmed); null currently REFUSES all outlier scoring | Operator sets the value in config/invariants.yaml after reading 04-02's SUMMARY note |
| SPIKE-003 measurement half | phase gate honesty | 100 paced live requests per platform per tool need the proxy and a night of traffic | Runs per the spike README protocol once the proxy exists; NOT a phase-4 exit criterion — record its continued deferral in the phase SUMMARY so the PARTIAL verdict is not laundered into VALIDATED |

---

## Validation Sign-Off

- [ ] All tasks have `<automated>` verify or Wave 0 dependencies
- [ ] Sampling continuity: no 3 consecutive tasks without automated verify
- [ ] Wave 0 covers all MISSING references
- [ ] No watch-mode flags
- [ ] Feedback latency < 60s (non-slow)
- [ ] `nyquist_compliant: true` set in frontmatter

**Approval:** pending
