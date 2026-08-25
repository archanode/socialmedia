---
phase: 1
slug: foundations-and-ops-skeleton
status: validated
nyquist_compliant: true
wave_0_complete: true
created: 2026-08-25
reconstructed: true
---

# Phase 1 — Validation Strategy

> Reconstructed retroactively from phase artifacts (State B: six SUMMARYs, no prior
> VALIDATION.md). Every requirement in scope has automated verification that exists and
> runs green **as re-verified today**, not as reported.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | pytest 8.x + pytest-asyncio (`asyncio_mode = "auto"`) |
| **Config file** | `pyproject.toml` → `[tool.pytest.ini_options]` |
| **Quick run command** | `.venv\Scripts\python.exe -m pytest tests/ -q` |
| **Full suite command** | `.venv\Scripts\python.exe -m pytest tests/ -q -m "slow or not slow"` |
| **Estimated runtime** | ~137 s for the full suite (502 tests, live Supabase) |

Two properties of this suite are load-bearing and easy to break:

1. **It runs against a real Supabase database**, not fixtures. `conftest.py` takes a
   Postgres advisory lock so concurrent pytest processes queue rather than corrupt each
   other. **Do not run two suites at once** — each waiting run still holds a connection
   and the free tier's limit is low.
2. **The URI must be the Session Pooler (port 5432).** Direct Connection is IPv6-only and
   this machine has no outbound IPv6. The Transaction Pooler (6543) breaks prepared
   statements and advisory locks, which the outbox and reaper depend on.

---

## Sampling Rate

- **After every task commit:** `pytest tests/ -q` (fast subset, excludes `slow`)
- **After every plan wave:** full suite with `-m "slow or not slow"`
- **Before `/gsd:verify-work`:** full suite must be green
- **Max feedback latency:** ~137 s

---

## Per-Task Verification Map

| Requirement | Deliverables | Test Type | Automated Command | File Exists | Status |
|---|---|---|---|---|---|
| REQ-008 (invariants read-only) | Hook-layer write denial | unit | `pytest tests/test_invariants_guard.py -q` | ✅ | ✅ green |
| REQ-009 (spend capped) | 3 coverage deliverables (01-03 D5/D6/D7) | integration | `pytest tests/test_spend_guard.py -q` | ✅ | ✅ green **(scope-partial — see below)** |
| REQ-010 (permission discipline) | `dontAsk`, hook-gated not allowlisted | unit | `pytest tests/test_permission_discipline.py -q` | ✅ | ✅ green |
| REQ-014 (crash-resume) | 7 coverage deliverables (01-01 D1/D2/D4, 01-04 D1/D2/D3, 01-06 D1) | e2e + integration | `pytest tests/test_crash_resume.py tests/test_outbox.py tests/test_paging.py -q` | ✅ | ✅ green |
| REQ-027 (versioned strategies) | 3 coverage deliverables (01-03 D1/D3/D4) | integration | `pytest tests/test_schema_port.py tests/test_strategies_schema.py -q` | ✅ | ✅ green |
| REQ-030 (structured output) | Failures route to `dead_letter` | unit | `pytest tests/test_structured_output.py -q` | ✅ | ✅ green |
| REQ-031 (one session per stage) | No session id crosses a run boundary | unit | `pytest tests/test_session_boundaries.py -q` | ✅ | ✅ green |
| REQ-032 track (public site) | 4 routes, policy pages, `/callback` | content | `pytest tests/test_site_content.py -q` | ✅ | ✅ green |

**All 7 in-scope requirements have automated verification. Nyquist-compliant.**

Verified by running the full suite this session — **502 passed in 137 s** — and again
independently by the `gsd-verifier` subagent (502 passed, 142.63 s). That double run is
not ceremony: see the finding below.

---

## Wave 0 Requirements

Existing infrastructure covers all phase requirements. No stubs needed.

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|---|---|---|---|
| A Telegram page arrives on the operator's phone | REQ-014 (paging half) | An HTTP 200 proves the API accepted the send, not that a human received it. No automated check can close the last hop. | Trigger a failure path, look at the phone. **Closed 2026-08-25.** |
| The SERVICE context decrypts the same secret the interactive account stored | D-22 / Deviation 3 | Requires elevation and a real service-account context. An interactive run proves nothing about LocalSystem, which is the entire point. | `python -m ops.verify_service_secret --report`, compare fingerprints. **Closed 2026-08-25 09:15:24**, ctx=SERVICE, user=MOBILEDESK$, fingerprint `c256f17a5869` matching the interactive read. |
| `/callback?code=…` visually renders the code | REQ-032 track | Client-side JS output; curl and DOM stubs cannot observe rendered DOM. | Open `/callback?code=test123` in a browser. **Closed 2026-08-25** — rendered `test123` in the Authorisation code card with the Copy button present. |
| Restore-from-backup actually restores | — | Deferred to Phase 7 by ROADMAP. | **NOT CLOSED and must not be assumed.** `ops/backup.py` exports 29 tables and its export path is tested, but nothing has ever restored from one. An unverified backup you believe in is worse than no backup. |

---

## Findings from this reconstruction

**1. Two of six SUMMARYs carry no `coverage:` block.** `01-02-SUMMARY.md` (public site) and
`01-05-SUMMARY.md` (governance: REQ-008, REQ-010, REQ-030, REQ-031) return `mode: legacy`
from `uat.classify-coverage`, so four of the seven requirements have **no machine-readable
trace** from requirement to test.

This is a **traceability gap, not a coverage gap** — the tests exist, name their
requirement IDs in-file, and pass. It is recorded rather than retro-fixed: back-filling a
coverage block into a historical SUMMARY would be writing evidence after the fact into a
document whose value is that it was written at the time. **The fix belongs forward:**
Phase 2 onward should emit a `coverage:` block in every SUMMARY, so this stays a
two-file exception rather than becoming the norm.

**2. REQ-009 is scope-partial by design — the tests are green but they guard an empty
table.** Three of four clauses are done. The fourth — *"every LLM and generation call
writes to `cost_ledger`"* — cannot be satisfied here because no such call sites exist yet
(agents are Phase 5, generation is Phase 3). The guard is installed, wired and
refusal-proven, but in production today it can never fire.

**Phase 3 and Phase 5 must each carry a test asserting their own call sites write to
`cost_ledger`.** A phase that adds a paid call without one silently defeats REQ-009, and
REQ-009 fails open. This is the single most likely way the spend cap becomes decorative.

**3. Green tests are not a green suite.** On 2026-08-25 the suite did not run at all —
502 collection errors from a missing `keyring` import — while every document in the repo,
including the commit that broke it, asserted "502 passed". It was caught by running it,
not by reading about it. The sampling rate above is only worth what an actual execution
makes it worth.

---

## Validation Sign-Off

- [x] All requirements have automated verification (7/7 in scope)
- [x] Sampling continuity: no requirement without an automated command
- [x] Wave 0 covers all MISSING references (none were missing)
- [x] No watch-mode flags
- [x] Feedback latency ~137 s, within budget for a live-DB suite
- [x] `nyquist_compliant: true` set in frontmatter

**Approval:** approved 2026-08-25 — reconstructed retroactively, every claim re-executed
rather than read.
