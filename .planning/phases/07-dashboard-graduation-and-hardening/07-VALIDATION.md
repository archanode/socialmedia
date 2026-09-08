---
phase: 07
slug: dashboard-graduation-and-hardening
status: draft
nyquist_compliant: false
wave_0_complete: false
created: 2026-09-08
---

# Phase 07 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.
> Seeded from `07-RESEARCH.md` §Validation Architecture.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | pytest 9.1.1 (`requirements-dev.txt`), pytest-asyncio 1.4.0, `asyncio_mode = "auto"` |
| **Config file** | `pyproject.toml` → `[tool.pytest.ini_options]` — `pythonpath = ["."]`, `testpaths = ["tests"]`, `markers = ["slow: ..."]` |
| **Quick run command** | `.venv\Scripts\python.exe -m pytest tests/test_<module>.py -q` |
| **Full suite command** | `.venv\Scripts\python.exe -m pytest tests/ -q -m "slow or not slow"` |
| **Estimated runtime** | Module-scoped ~10–60s. **Full suite: ~13 HOURS. Not a usable gate.** See correction below. |

**⚠ THE "FULL SUITE GREEN" GATE IS NOT ACHIEVABLE, AND THIS FILE SAID OTHERWISE.**

This row originally read *"Full suite: 14+ minutes per chunk"*, derived from two Phase-6 subset runs
on 2026-09-08 (113 tests / 851s and 440 tests / 868s) and generalised to the whole suite. **That
generalisation was wrong by roughly two orders of magnitude**, and it was repeated into all six
Phase-7 executor briefings before anyone tested it.

Measured 2026-09-08 by the 07-06 executor: a full run reached **~9% after 70 minutes**, all green,
before being killed. The suite is **3,513 tests** (`--collect-only`, up from the 2,041 recorded at
Phase 3). Extrapolated, a full pass is on the order of **13 hours** — it is not a gate, it is an
overnight job.

The arithmetic was available the whole time and nobody did it: 553 tests took 14 minutes, so 3,513
was never going to take 14. Both source figures were subset timings; treating a subset rate as a
whole-suite rate is the same shape of error as reading a filtered test command's exit code as
coverage — the number was real, the inference from it was not.

**The gate this phase actually uses instead — a blast radius**, run in one process:

```
pytest tests/test_backup.py tests/test_backup_restore.py tests/test_dashboard_approvals.py \
       tests/test_dashboard_csrf.py tests/test_dashboard_graduation.py tests/test_dashboard_health.py \
       tests/test_dashboard_home.py tests/test_dashboard_performance.py tests/test_graduation.py \
       tests/test_health.py tests/test_health_asset_bucket.py tests/test_install_service_script.py \
       tests/test_outbox.py tests/test_paging.py tests/test_permission_discipline.py \
       tests/test_production_wiring.py tests/test_publish_idempotency.py tests/test_submit_variant.py -q
```

Everything Phase 7 wrote, plus the live publish path it refactored. **Say "blast radius green", never
"suite green"** — the second is a claim this project cannot currently afford to make, and claiming it
anyway would be exactly the laundering CLAUDE.md exists to prevent.

**Worth a future phase:** a 13-hour suite is itself a defect. Most of the cost is per-test round
trips to a network-backed Supabase test project. Nothing in this phase addresses it.

### Result — measured 2026-09-08, at the end of Wave 3

```
444 passed, 0 failed, 92 warnings in 482.10s (0:08:02)
```

**Blast radius GREEN.** Eighteen modules in one process, no lock contention. The only warnings are a
`DeprecationWarning` from `supabase`'s own sync client about a `verify` parameter — third-party, not
ours, and not introduced by this phase.

**State the result as "blast radius green", never "suite green".** 444 of 3,513 tests ran. The
remaining 3,069 were not executed and nothing here licenses a claim about them. The distinction is
the whole point of the correction above.

**⚠ The suite serialises on a shared database lock.** `conftest.py` takes an advisory lock and a
second run *waits up to 30 minutes* rather than corrupting both. Measured 2026-09-08: a 7-minute
run was almost entirely lock-wait, not execution. **Never start two pytest runs at once**, and do
not mistake a waiting run for a hung one.

**The worktree has no `.venv` of its own.** Use the interpreter from the main checkout with the
worktree as cwd: `C:\Users\dangh\Projects\media\.venv\Scripts\python.exe`.

**FastAPI test harness is `[ASSUMED]`, not verified.** `fastapi.testclient.TestClient` (built on
`httpx`, already pinned at `0.28.1`) is FastAPI's documented standard and needs no new dependency —
but **no FastAPI code exists in this repo yet**, so there is no prior art. The first dashboard test
module establishes the convention every later one follows; treat that as a deliverable, not a
detail.

---

## Sampling Rate

- **After every task commit:** the relevant new test module in isolation — `pytest tests/test_<module>.py -q`
- **After every plan wave:** non-slow full suite — `pytest tests/ -q -m "not slow"` — plus any newly
  added `slow`-marked tests run explicitly
- **Before `/gsd:verify-work`:** full suite green
- **Max feedback latency:** ~60s at task level; wave level is minutes, and that is inherent to a
  network-backed Postgres suite rather than something to optimise away here

**CORRECTION to `07-RESEARCH.md` §Sampling Rate.** The research warned that
`tests/test_strategy_promotion.py::test_rollback_rate_reads_rollbacks_over_promotions` was a
standing red test on `main` that would make "full suite green" false regardless of this phase.
**That is no longer true.** It was fixed 2026-09-08 in commit `530de93` (a client-vs-server clock
frame mismatch; `WINDOWS.md` #42 closed), and 553 Phase-6 tests across 11 files were subsequently
verified green. **"Full suite green" is an achievable gate for this phase.** Do not carry the
research's caveat forward.

---

## ⚠ A VACUOUS GATE THAT WAS IN THIS FILE — corrected 2026-09-08, read before writing another

This table originally gave criterion 1's Telegram half as `pytest tests/test_outbox.py -k approve -x`
and marked it **✅ existing / ✅ green**. It was neither.

**`-k approve` matches no test in that module.** Measured:

```
$ pytest tests/test_outbox.py -k approve --collect-only -q
no tests collected (17 deselected)
```

Seventeen tests deselected, zero collected — and pytest exits **0**, so the gate reported PASS while
executing nothing. It would have gone green against a completely broken publish path.

**This is worse than a missing test, and the reason is the part worth remembering.** The command was
quoted into `07-RESEARCH.md`, into this file marked green, into `07-01-PLAN.md`'s `<verification>`
block, and then to the plan-checker as the evidence that refactoring `publish/orchestrator.py` — the
live path that produced the only real post this system has published — was safe. The checker
accepted it, reasonably, noting it was *"executed as a hard gate, not aspirational prose."* It is
executed. It asserts nothing. Four documents and one review agreed a guarantee held because a
command that tests nothing exits 0.

Caught by the 07-01 executor, which noticed the deselection count rather than the exit status.

**The rule this earns:** a filtered test command (`-k`, `-m`, a path glob) is not evidence until its
COLLECTION COUNT has been seen. `--collect-only -q` costs 0.05s. An unfiltered module is safer than
a clever filter, and no `-k` filter belongs in a gate this file marks green without a recorded count
beside it. Correct verification for criterion 1 is `tests/test_outbox.py tests/test_submit_variant.py`
in full — 17 + 25 tests, both observed green.

---

## Per-Task Verification Map

Task IDs are assigned by `plan-phase`; this table is seeded by requirement and is updated in place
once plans exist.

| Requirement / Criterion | Behavior | Test Type | Automated Command | File Exists | Status |
|---|---|---|---|---|---|
| REQ-028 | Channel crossing the graduation threshold advances its autonomy level | unit | `pytest tests/test_graduation.py::test_threshold_crossing_advances_level -x` | ❌ W0 | ⬜ pending |
| REQ-028 | **Injected** safety-gate failure demotes immediately | unit | `pytest tests/test_graduation.py::test_safety_gate_failure_demotes_immediately -x` | ❌ W0 | ⬜ pending |
| REQ-028 / REQ-008 | Thresholds are read from code/config and are **not agent-writable** | static (AST) | `pytest tests/test_graduation.py::test_thresholds_not_agent_writable -x` | ❌ W0 | ⬜ pending |
| Criterion 1 (Telegram half) | Telegram approve → `begin_intent` written | integration | `pytest tests/test_outbox.py tests/test_submit_variant.py -x` | ✅ existing | ✅ green |
| Criterion 1 (dashboard half) | HTMX POST → the **same** `begin_intent` write path | integration | `pytest tests/test_dashboard_approvals.py -x` | ❌ W0 | ⬜ pending |
| Criterion 1 (REQ-001) | Bulk approve cannot double-publish under retry | integration | `pytest tests/test_publish_idempotency.py -x` | ✅ existing | ✅ green |
| Criterion 2 | Dashboard renders `cost_ledger` / `metrics_timeseries` aggregates per asset | integration | `pytest tests/test_dashboard_performance.py -x` | ❌ W0 | ⬜ pending |
| Criterion 4 | Backup **restored into a scratch database and verified**; `restore_verified` flips true | integration (`slow`) | `pytest tests/test_backup_restore.py -x -m slow` | ❌ W0 | ⬜ pending |
| Criterion 5 (stalled) | `pipeline.stalled` finding fires | unit | `pytest tests/test_health.py -k stalled -x` | ✅ existing | ✅ green |
| Criterion 5 (stale token) | Health check fires on an expired / near-expiry credential | unit | `pytest tests/test_health.py -k stale_token -x` | ❌ W0 | ⬜ pending |
| Criterion 5 (block rate) | Health check fires on an elevated **real** block-rate signal (D-59) | unit | `pytest tests/test_health.py -k block_rate -x` | ❌ W0 | ⬜ pending |
| D-57 (CSRF) | A cross-origin POST to a state-changing route is **refused** | integration | `pytest tests/test_dashboard_csrf.py -x` | ❌ W0 | ⬜ pending |
| D-56 | Health panel reports the **orchestrator's** build, not the dashboard's | unit | `pytest tests/test_health.py -k build_identity -x` | ❌ W0 | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

**Two rows above are not in the research's map and are added here deliberately:**

- **CSRF** — D-57 makes this a *primary* threat, not a checkbox. With no session cookie there is
  nothing for `SameSite` to protect and the server trusts the network, so any page the operator
  visits can POST a publish. A locked decision with a named threat and no test is how the threat
  gets designed for and then quietly not built.
- **Build identity** — D-56 splits the dashboard into its own service, which *introduces* the
  failure mode of a health panel reporting its own version. On 2026-09-08 that exact confusion was
  live: the orchestrator ran an 80-minute-old build while everything looked fine. The split creates
  the risk, so the split must close it.

---

## Wave 0 Requirements

- [ ] **Framework install** — `fastapi==0.141.1`, `uvicorn==0.52.4`, `jinja2==3.1.6`,
      `python-multipart==0.0.32`, added to `requirements.txt`. Behind the package-legitimacy
      checkpoint; none of these exist in the project today.
      **Do not rely on `uvicorn`/`python-multipart` already being importable** — they are present in
      the venv only as transitive dependencies of `mcp` and may vanish.
- [ ] **A FastAPI `TestClient` harness convention** — no prior art in this codebase. First module
      sets the pattern.
- [ ] `tests/test_graduation.py` — REQ-028's three clauses, including the demotion direction
- [ ] `tests/test_dashboard_approvals.py` — criterion 1's dashboard half
- [ ] `tests/test_dashboard_performance.py` — criterion 2
- [ ] `tests/test_dashboard_csrf.py` — D-57's primary threat
- [ ] `tests/test_backup_restore.py` — criterion 4, a real subprocess/DB restore into a scratch
      target, `slow`-marked
- [ ] `tests/test_health.py` extensions — stale token, block rate, build identity

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|---|---|---|---|
| Dashboard reachable over Tailscale from a phone | Criterion 2 | Needs a second physical device on the tailnet; cannot be automated from this machine | Open the dashboard's tailnet address on a phone; confirm the queue renders and a control is tappable at 44px |
| Second NSSM service installs and survives reboot | D-56 | Changes machine service configuration — **operator action, deliberately excluded from the autonomous run** | `ops/install_service.ps1` (dashboard path), then reboot and confirm both services return |
| Autonomy change on a LIVE channel | REQ-028 | Mutates production state on a real brand channel | Operator-driven, after the phase seals |

---

## Validation Sign-Off

- [ ] All tasks have `<automated>` verify or a Wave 0 dependency
- [ ] Sampling continuity: no 3 consecutive tasks without automated verify
- [ ] Wave 0 covers every ❌ reference above
- [ ] No watch-mode flags
- [ ] Full suite green before `/gsd:verify-work`
- [ ] `nyquist_compliant: true` set in frontmatter

**Approval:** pending
