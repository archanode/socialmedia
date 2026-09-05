---
phase: 5
slug: agent-team-and-strategy-cascade
# status lifecycle: draft (seeded by plan-phase) → validated (set by validate-phase §6)
status: draft
nyquist_compliant: true
wave_0_complete: false
created: 2026-09-05
---

# Phase 5 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.
> Seeded by `/gsd:plan-phase 5` from `05-RESEARCH.md` § Validation Architecture and the five
> plan files. Task IDs below are bound to the `<name>Task n: …</name>` elements at PLANNING
> time — an improvement on Phase 4's seed, which shipped every Task ID `TBD` and had to be
> rebound after execution. Statuses are ⬜ pending until execution records a run.
>
> Phase-specific reality, stated up front so no green row can launder it: **two of this phase's
> governance keys are null and stay null unless the operator acts** (`exploration_floor`,
> and `pairwise_correlation_ceiling` which 05-02 itself adds). Every test that exercises the
> band or the audit supplies the value EXPLICITLY and is labelled test-scoped, exactly as
> `tests/test_scoring.py` does for `competitor_median_min_n`. Until the operator writes the
> numbers, **no calendar allocates and no correlation audit runs on the invariant path** —
> the refusal paths are themselves tested, and deferral is inventoried (05-05 Task 2) so it
> cannot become forgetting. Likewise: **Phase 4 cannot produce real competitor/pattern
> findings today**, so criterion 1 carries two proofs — a seeded MECHANISM proof and a
> DEGRADED-LIVE proof — and no row below may borrow the other's authority.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | pytest with `asyncio_mode = "auto"`, `slow` marker for live-model / live-network tests |
| **Config file** | `pyproject.toml` `[tool.pytest.ini_options]` (unchanged by this phase) |
| **Quick run command** | `.venv/Scripts/python.exe -m pytest tests/test_<file>.py -x -q` |
| **Full suite command** | three chunks — `tests/test_[a-f]*.py`, `tests/test_[g-q]*.py`, `tests/test_[r-z]*.py`, all `-m "not slow"`. Slow tests run individually and named (04-VALIDATION run-hygiene note: `-m slow` wholesale rewrites committed fixtures and spends real money) |
| **Baseline collected** | 2,108 total / 2,057 non-slow at Phase 4 close (04-VALIDATION, measured 2026-09-05) |
| **Measured runtime baseline** | targeted single file 1–60s · whole non-slow suite ~14–19 min across three chunks |
| **Test database** | `supabase_db_url_test`, a SEPARATE Supabase project (G-02-1); conftest refuses production and takes a cross-process advisory lock |
| **Production database** | at migration 009 at planning time. This phase plans NO new migration — every table it writes (strategies, tactics, content_items, content_attributes, agent_scorecards, post_scores) shipped in 002 |
| **Live spend** | 05-01 Task 2 (~3 Sonnet calls) and 05-05 Task 2 (one full cascade at the 05-04 call-count constant) are the only live-model legs; both budget-capped per call, costs reconciled into `cost_ledger` |

---

## Sampling Rate

- **After every task commit:** targeted quick command for the file(s) touched (<60s loop).
- **After every plan wave:** one three-chunk pass of the non-slow suite; each plan's final task
  verify already runs one chunk so a wave merge completes the other two.
- **Before `/gsd:verify-work`:** three-chunk non-slow suite green, plus the slow legs run
  individually so refusal/skip reasons are read rather than assumed, plus the 05-05 criterion
  cross-check map green.
- **Max feedback latency:** 60 seconds for the targeted command (the suite figures are the
  measured 14–19 min, per 04-VALIDATION's correction — not restated as a 60s target).
- **Continuity rule:** no 3 consecutive tasks without an `<automated>` verify — all 12 plan
  tasks carry one.

---

## Per-Task Verification Map

Task IDs are `<plan>/T<n>`, bound to the `<name>` elements in the five plan files.

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 05-01/T1 | 05-01 | 1 | REQ-011 / criterion 2 | T-05-02 | Narrative-only StrategyOutput rejected by schema; KPI vocabulary closed with one spelling; per-KPI threshold ranges | unit + mutation | `pytest tests/test_hypotheses.py -x -q` | ⬜ Wave 0 | ⬜ pending |
| 05-01/T2 | 05-01 | 1 | criterion 1 (spine) | T-05-01/T-05-03 | Live tracer: seeded findings → CMO → SMM → tactic → calendar with attributes, ledger reservation-reconcile at every call site | unit + slow live | `pytest tests/test_strategy_cascade.py tests/test_agent_roster.py -x -q -m "not slow"` then `-m slow` individually | ⬜ Wave 0 | ⬜ pending |
| 05-01/T2 | 05-01 | 1 | model assignment | T-05-04 | Seven-record roster, models asserted on record FIELDS (never file grep — the Opus docstring must not self-invalidate a scan); extra_allowed all validate | unit | `pytest tests/test_agent_roster.py -x -q` | ⬜ Wave 0 | ⬜ pending |
| 05-01/T3 | 05-01 | 1 | REQ-010/REQ-009 | T-05-04 | Stage bodies run in cascade→critique→tactics→calendar order at the state-machine seam; AST scan: no gated tool, no agents keyword at any strategy/ call site; strategy in PRODUCTION_PACKAGES | static + integration + mutation | `pytest tests/test_strategy_cascade.py tests/test_permission_discipline.py -x -q -m "not slow"` | ⬜ Wave 0 | ⬜ pending |
| 05-02/T1 | 05-02 | 2 | REQ-012 / criterion 3 | T-05-06 | Slot count fixed BEFORE the bandit is consulted (order recorded by stub); band holds at max confidence; degraded bandit never drops slots | unit + mutation | `pytest tests/test_calendar_allocator.py -x -q -m "not slow"` | ⬜ Wave 0 | ⬜ pending |
| 05-02/T2 | 05-02 | 2 | REQ-021 / criterion 5 | T-05-07/T-05-08 | Cramér's V hand-verified against a worked example; audit refuses with no configured ceiling (InvariantNotSet subclass); collapsed calendar fails naming the pair; no bare correlation literal in production code | unit + static + mutation | `pytest tests/test_correlation_audit.py -x -q -m "not slow"` | ⬜ Wave 0 | ⬜ pending |
| 05-03/T1 | 05-03 | 2 | REQ-007 / criterion 6 | T-05-10/T-05-11/T-05-13 | Single-writer AST scan with demonstrated teeth; Growth's own row refused via direct call (independent clause); closed-vocabulary roles | static + unit + mutation | `pytest tests/test_scorecard_writer.py -x -q` | ⬜ Wave 0 | ⬜ pending |
| 05-03/T2 | 05-03 | 2 | REQ-021 / criterion 4 | T-05-12 | Publish refused without a content_attributes row, BEFORE any connector call, at the D-41 seam; wiring itself mutation-proven (unit tests stay green when the call is dropped — only the seam test catches it) | unit + seam + mutation | `pytest tests/test_attributes_before_publish.py -x -q` | ⬜ Wave 0 | ⬜ pending |
| 05-04/T1 | 05-04 | 3 | criterion 1 (critique) | T-05-14 | Five critics, own-slice-only prompts (sentinel cross-slice test); failed call never reads as approval; five sequential bounded calls, no shared conversation | unit + mutation | `pytest tests/test_strategy_critique.py -x -q` | ⬜ Wave 0 | ⬜ pending |
| 05-04/T2 | 05-04 | 3 | REQ-003 | T-05-15/T-05-16 | reply_-prefix namespace assertion; scanner covers community/ with demonstrated teeth; own-post verification before any port call; hostile comment delimited | unit + static | `pytest tests/test_community_replies.py tests/test_permission_discipline.py -x -q` | ⬜ Wave 0 | ⬜ pending |
| 05-04/T3 | 05-04 | 3 | criterion 1 / REQ-005 boundary | T-05-17/T-05-18 | Full-breadth cascade; activation only where nothing active exists (replacement refused citing REQ-005); kill-and-resume without re-invoking the CMO or duplicating rows; call-count constant asserted; trigger dark by default | integration + mutation | `pytest tests/test_strategy_stage_full.py -x -q -m "not slow"` | ⬜ Wave 0 | ⬜ pending |
| 05-05/T1 | 05-05 | 4 | all six criteria (mechanism) | T-05-19 | Seeded cycle through create_run/resume_run; criterion cross-check map; narrative-only CMO output dead-letters with zero rows written | integration + mutation | `pytest tests/test_strategy_cycle.py -x -q -m "not slow"` | ⬜ Wave 0 | ⬜ pending |
| 05-05/T2 | 05-05 | 4 | criterion 1 (degraded-live) | T-05-19/T-05-20/T-05-21 | Real models on real-but-sparse inputs; empty sections named; activation refused without evidence; costs measured from reconciled ledger rows; null-key refusal inventory | slow live | `pytest tests/test_strategy_cycle.py -x -q -m slow` (individually) | ⬜ Wave 0 | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

### Rows that must not be rounded up, known at planning time

1. **Criterion 1 will have two proofs of different strengths.** The seeded cycle (05-05/T1)
   proves the MECHANISM; the degraded-live cycle (05-05/T2) proves honest behavior on today's
   sparse reality. Neither is "a full cycle from healthy live research" — that requires the
   Phase 4 operator unblocks (proxy, `competitor_median_min_n`, migrations) and stays disclosed
   until they land.
2. **The exploration band and the correlation audit run on explicitly supplied values in every
   test.** `exploration_floor` and `pairwise_correlation_ceiling` are null. The invariant-path
   behavior that IS tested is the refusal. No calendar has been allocated and no audit has run
   on a path that reads the invariants until the operator sets the keys.
3. **Criterion 6 is built ahead of its main caller.** Measured scoring arrives in Phase 6; what
   Phase 5 proves is the access-control property of the write path (both REQ-007 clauses,
   independently). A green scorecard row here says nothing about scoring correctness.
4. **The live legs spend real money and are run individually.** Per 04-VALIDATION's run-hygiene
   note, `-m slow` is never run wholesale.

---

## Wave 0 Requirements

New test files each plan must create (its first task creates the file red-first; `<verify>`
commands reference only files their own plan creates or that already exist):

- [ ] `tests/test_hypotheses.py` — REQ-011 gate (05-01/T1)
- [ ] `tests/test_agent_roster.py`, `tests/test_strategy_cascade.py`, `tests/seeded_strategy.py` — roster + tracer (05-01/T2)
- [ ] `tests/test_calendar_allocator.py` — REQ-012 (05-02/T1)
- [ ] `tests/test_correlation_audit.py` — criterion 5 (05-02/T2)
- [ ] `tests/test_scorecard_writer.py` — REQ-007 (05-03/T1)
- [ ] `tests/test_attributes_before_publish.py` — criterion 4 (05-03/T2)
- [ ] `tests/test_strategy_critique.py` (05-04/T1), `tests/test_community_replies.py` (05-04/T2), `tests/test_strategy_stage_full.py` (05-04/T3)
- [ ] `tests/test_strategy_cycle.py` — phase gate (05-05)
- [ ] `tests/test_permission_discipline.py` extensions: `strategy` (05-01), `learning` (05-03), `community` (05-04) added to PRODUCTION_PACKAGES in the same commit each package is created
- [ ] `config/invariants.yaml` additions: `pairwise_correlation_ceiling: null` (05-02), `strategy_trigger_enabled: false` (05-04) — keys code-added, values operator-owned

---

## Manual-Only Verifications

Carried here at planning time so no green table implies them.

| Behavior | Requirement | Why Manual | Test Instructions | Status |
|----------|-------------|------------|-------------------|--------|
| `exploration_floor` value | REQ-012 / REQ-008 | Governance number (REQUIREMENTS bounds the band 15–25%; picking within it is the operator's) | Set in `config/invariants.yaml` after reading 05-02's SUMMARY; the calendar stage's refusal converts to allocation with zero code change | ⬜ open — null, production calendar path refuses by design |
| `pairwise_correlation_ceiling` value | REQ-021 / criterion 5 | Governance number defined NOWHERE in the project (RESEARCH OQ1); 0.3 Cramér's V recorded as [ASSUMED] recommendation | Set in `config/invariants.yaml`; the audit's refusal converts with zero code change | ⬜ open — the key does not exist until 05-02 adds it null |
| `strategy_trigger_enabled` flip | operations | The flip is the event that makes monthly unattended cascade spend live | Flip only after the phase seals and the null keys above are set | ⬜ deliberately open — ships dark |
| Community Manager model tier | model assignment | CLAUDE.md leaves the CM tier unassigned; 05-01 records Haiku as Claude's discretion, revisable in one roster field | Operator reviews the discretion note in `agents/roster.py` | ⬜ open |
| Strategy drafts are worth acting on | criterion 1 (subjective half) | The structural proxy (schema-valid hypotheses, traceable evidence) is automated; judgment is not | Read the degraded-live cycle's drafts from 05-05/T2. Are the hypotheses ones you would actually test? | ⬜ open |
| Bridge provider reply surface | REQ-003 / community | `[M]` unverified — no live reply adapter exists in this phase by design (D-10 port + fake only) | Resolves when a reply transport is decided and verified live | ⬜ open |

---

## Validation Sign-Off

- [ ] All 12 tasks have `<automated>` verify — seeded true; confirm at execution
- [ ] Sampling continuity: no 3 consecutive tasks without automated verify — seeded true
- [ ] Wave 0 files created red-first by their owning tasks
- [ ] No watch-mode flags
- [ ] Feedback latency < 60s for the targeted command
- [x] `nyquist_compliant: true` set in frontmatter (every task carries `<automated>`)

**Approval:** pending execution. This document binds to executed artifacts at
`/gsd:validate-phase 5`; nothing in it may be upgraded by a green run against constructed
inputs or test-supplied governance values — the two disclosures at the top govern every row.
