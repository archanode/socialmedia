---
phase: 6
slug: learning-loop
# status lifecycle: draft (seeded by plan-phase) → validated (set by validate-phase §6)
status: draft
nyquist_compliant: true
wave_0_complete: false
created: 2026-09-07
---

# Phase 6 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.
> Seeded by `/gsd:plan-phase 6` from `06-RESEARCH.md` § Validation Architecture and the five
> plan files. Task IDs below are bound to the `<name>Task n: …</name>` elements at PLANNING
> time (the Phase 5 improvement carried forward). Statuses are ⬜ pending until execution
> records a run.
>
> Phase-specific reality, stated up front so no green row can launder it: **this phase has no
> data.** Production holds zero rows in metrics_timeseries, post_scores, posteriors, playbook,
> experiments and strategies (verified 2026-09-06); the two publications that exist were
> deliberately deleted test posts. Every proof in this phase runs against CONSTRUCTED rows, and
> **every new governance number ships as a null, fail-closed invariant key** (eight of them,
> added by 06-01). Tests that exercise a governed path supply the value EXPLICITLY and are
> labelled test-scoped, exactly as `tests/test_scoring.py` does for `competitor_median_min_n`.
> ROADMAP criteria 1 and 5 have LIVE halves that no artifact of this phase may claim: criterion
> 1's "triggered by measured KPI data" needs ~20-30 own matured observations per attribute plus
> a disjoint held-out set (4-5 months of real posting at 10 posts/week per RESEARCH's worked
> table), and criterion 5's live form needs two channels of real volume. The phase delivers the
> MECHANISM, proven in both directions (fires on constructed signal, silent on constructed
> noise), and an executable inventory of every refusal standing between it and the live loop.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | pytest with `asyncio_mode = "auto"`, `slow` marker for live-network tests (this phase plans NO live-model legs — the loop is arithmetic and SQL; expected spend $0.00) |
| **Config file** | `pyproject.toml` `[tool.pytest.ini_options]` (unchanged by this phase) |
| **Quick run command** | `.venv/Scripts/python.exe -m pytest tests/test_<file>.py -x -q` |
| **Full suite command** | three chunks — `tests/test_[a-f]*.py`, `tests/test_[g-q]*.py`, `tests/test_[r-z]*.py`, all `-m "not slow"`, run serially (two concurrent runs deadlock on the fixture TRUNCATE — the fourth session to lose time to this is on record) |
| **Baseline collected** | 2,706 non-slow at Phase 5 verification (05-VERIFICATION, measured 2026-09-06) |
| **Test database** | `supabase_db_url_test`, separate Supabase project; conftest refuses production and takes a cross-process advisory lock |
| **Production database** | at migration **011** with **012 and 013 PENDING** at planning time. This phase adds migration **014**, which must apply cleanly in the same `db.migrate` run as the two pending ones — 06-01/T1 owns that proof (the applied-migration-is-not-under-test lesson, closed for 013 only before this phase) |
| **Live spend** | none planned. Any model call appearing in `learning/` fails the AST discipline — stages 6-7 are deterministic per CLAUDE.md's cost rule |

---

## Sampling Rate

- **After every task commit:** targeted quick command for the file(s) touched (<60s loop).
- **After every plan wave:** one three-chunk pass of the non-slow suite; each plan's final task
  verify already runs one chunk, so a wave merge completes the others.
- **Before `/gsd:verify-work`:** three-chunk non-slow suite green, plus the refusal inventory
  (06-05/T3) read rather than assumed, plus the noise battery's per-seed outcomes read.
- **Max feedback latency:** 60 seconds for the targeted command; suite figures are the measured
  14-25 min per chunk from Phase 5's runs.
- **Continuity rule:** no 3 consecutive tasks without an `<automated>` verify — all 15 plan
  tasks carry one.

---

## Per-Task Verification Map

Task IDs are `<plan>/T<n>`, bound to the `<name>` elements in the five plan files.

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 06-01/T1 | 06-01 | 1 | REQ-006 (schema) | T-06-01/T-06-02 | Migration 014 NOT NULL + provenance proven by executed DDL/DML incl. the three-pending-migrations scenario; eight governance getters refuse by name while null | unit + schema | `pytest tests/test_playbook_writer.py -x -q` | ⬜ Wave 0 | ⬜ pending |
| 06-01/T2 | 06-01 | 1 | REQ-004 / REQ-020 core / criterion 4 | T-06-04/T-06-05 | Day-2 TikTok cannot reach post_scores; safety pull succeeds; composite bounded [0,1] at construction; tracer spine through resume_run; matured_at caller-supplied | unit + integration (tracer) | `pytest tests/test_learning_scoring.py tests/test_learning_maturation.py -x -q` | ⬜ Wave 0 | ⬜ pending |
| 06-01/T3 | 06-01 | 1 | REQ-006 / REQ-007 discipline | T-06-03 | Single-writer AST scans for playbook + posteriors with planted-violation teeth; no-truthiness contract; 5-mutation battery incl. seed_prior n_obs inflation | static + mutation | `pytest tests/test_playbook_writer.py tests/test_learning_scoring.py tests/test_learning_maturation.py -x -q -m "not slow"` | ⬜ Wave 0 | ⬜ pending |
| 06-02/T1 | 06-02 | 2 | REQ-005 | T-06-06/T-06-07 | Below refuses / above clears; crossing point moves with observed variance; no count literal (AST scan with teeth); competitor prior cannot clear at n_obs=0; unset precision refuses | unit + static | `pytest tests/test_learning_evidence.py -x -q` | ⬜ Wave 0 | ⬜ pending |
| 06-02/T2 | 06-02 | 2 | REQ-019 / REQ-020 | T-06-08/T-06-09/T-06-10 | Safety failure excluded entirely; negative-signal veto total (posterior deltas); winsorize-before-update ordering; breakout rate separate; tier reclassification changes benchmark; typed absence recorded | unit + seam | `pytest tests/test_learning_scoring.py -x -q` | ⬜ Wave 0 | ⬜ pending |
| 06-02/T3 | 06-02 | 2 | REQ-005/REQ-019 hardening | T-06-06..10 | 5-mutation battery: laundering constant, blended-interval gate, down-weight substitution, ordering swap, silent tier reuse | mutation | `pytest tests/test_learning_evidence.py tests/test_learning_scoring.py -x -q -m "not slow"` | ⬜ Wave 0 | ⬜ pending |
| 06-03/T1 | 06-03 | 2 | REQ-022 | T-06-11/T-06-14 | n=12 shrinks between raw and pool; strong contrary not shrunk; formula pinned at three points; degenerate pool refuses; unset k refuses | unit | `pytest tests/test_posteriors.py -x -q` | ⬜ Wave 0 | ⬜ pending |
| 06-03/T2 | 06-03 | 2 | REQ-012 boundary / bandit seam | T-06-12/T-06-13 | Deterministic min-own-n_obs confidence; quota count byte-identical under max confidence; ranked-vs-declined visible in run_calendar output | unit + seam | `pytest tests/test_posteriors.py tests/test_calendar_allocator.py -x -q -m "not slow"` | ⬜ Wave 0 | ⬜ pending |
| 06-03/T3 | 06-03 | 2 | REQ-022 hardening | T-06-11..14 | 5-mutation battery incl. inverted weight (RUN, not reasoned — the inert-mutation lesson) and blended-mass confidence | mutation | `pytest tests/test_posteriors.py tests/test_calendar_allocator.py -x -q -m "not slow"` | ⬜ Wave 0 | ⬜ pending |
| 06-04/T1 | 06-04 | 3 | REQ-023 / criterion 3 | T-06-15/T-06-16/T-06-17/T-06-19 | Promote/demote read one imported threshold symbol; held-out disjoint and DECIDES; rollback writes no belief state (table-count invariance); rollback_rate readable; CAS rowcounts before events | unit + integration | `pytest tests/test_strategy_promotion.py -x -q` | ⬜ Wave 0 | ⬜ pending |
| 06-04/T2 | 06-04 | 3 | REQ-024 / criterion 7 | T-06-18 | Injected break freezes the right channel for the operator window; cross-asset drop classifies platform_wide; sensitivity + window fail-closed; detection writes no belief state | unit | `pytest tests/test_step_change.py -x -q` | ⬜ Wave 0 | ⬜ pending |
| 06-04/T3 | 06-04 | 3 | REQ-023/REQ-024 wiring | T-06-15..19 | 6-mutation battery incl. freeze-check deletion (seam red, units green — the wiring lesson) and same-value-different-symbol asymmetry | mutation + seam | `pytest tests/test_strategy_promotion.py tests/test_step_change.py -x -q -m "not slow"` | ⬜ Wave 0 | ⬜ pending |
| 06-05/T1 | 06-05 | 4 | all (pipeline) | T-06-21/T-06-23 | Four production bodies; null keys degrade to named refusals, never dead letters; stepcheck-before-promotion in one run; scorecards on input KPIs via single writer; trigger dark | integration | `pytest tests/test_learning_cycle.py -x -q -m "not slow"` | ⬜ Wave 0 | ⬜ pending |
| 06-05/T2 | 06-05 | 4 | criteria 1(mech)/2/3 | T-06-20 | Seeded signal promotes, validates held-out, rolls back; SAME path fed pure noise across ≥3 seeds fires nothing; fixtures differ in exactly the injected effect | integration + property | `pytest tests/test_learning_cycle.py tests/test_learning_noise_negative.py -x -q -m "not slow"` | ⬜ Wave 0 | ⬜ pending |
| 06-05/T3 | 06-05 | 4 | phase gate | T-06-22 | Executable refusal inventory (every getter refuses; both triggers false); full three-chunk suite; partition table drafted | integration + inventory | `pytest tests/test_learning_cycle.py -x -q -m "not slow"` then chunks | ⬜ Wave 0 | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

### Rows that must not be rounded up, known at planning time

1. **Criteria 1 and 5 each have two halves and this phase closes one.** The mechanism halves
   (seeded promotion-and-rollback; n=12 shrinkage against constructed rows) are 06-05/T2 and
   06-03/T1. The live halves need months of real matured posts (criterion 1) and two channels of
   real volume (criterion 5) — RESEARCH's Quantitative Data Thresholds gives the arithmetic. No
   green row above speaks to them.
2. **Every governed path is tested under explicitly supplied values.** All eight new keys ship
   null and refuse. The invariant-path behavior that IS tested is the refusal (06-05/T3's
   inventory). No promotion, freeze, shrinkage or threshold has ever run on a path that read a
   real operator value, and none can until the operator writes numbers.
3. **Criterion 7's window VALUE is an operator decision, not a test outcome.** The mechanism
   fires on synthetic breaks; `step_change_freeze_cycles` and `step_change_sensitivity` are null
   and no evidence supports any particular number yet.
4. **The noise battery is a standing regression, not a one-time proof.** It doubles as the
   Tampering mitigation for corrupted/adversarial metrics (T-06-20) and must remain in the
   non-slow suite permanently.
5. **REQ-019's negative-signal veto is proven on a flag nothing upstream can set from real
   data.** Zernio's analytics fields carry no unfollow/see-less/report metric. The veto
   mechanism is real; the signal source is a typed absence (`negative_signal_unmeasurable`),
   and the proxy is an undecided operator question (RESEARCH OQ3).

---

## Wave 0 Requirements

New test files each plan must create (first task creates its file red-first; `<verify>` commands
reference only files their own plan creates or that already exist):

- [ ] `tests/test_playbook_writer.py` — migration 014 proof + governance getters + single-writer scans (06-01/T1, T3)
- [ ] `tests/test_learning_scoring.py`, `tests/test_learning_maturation.py` — REQ-004/REQ-020 core + tracer (06-01/T2)
- [ ] `tests/test_learning_evidence.py` — REQ-005 incl. the AST no-literal scan (06-02/T1)
- [ ] `tests/test_posteriors.py` — REQ-022 + the confidence bandit (06-03/T1, T2); extends `tests/test_calendar_allocator.py`
- [ ] `tests/test_strategy_promotion.py` — REQ-023 (06-04/T1)
- [ ] `tests/test_step_change.py` — REQ-024 (06-04/T2)
- [ ] `tests/test_learning_cycle.py` — seeded cycle + inventory (06-05)
- [ ] `tests/test_learning_noise_negative.py` — criterion 2 (06-05/T2)
- [ ] `db/migrations/014_learning_provenance.sql` — REQ-006 NOT NULL + provenance + strategy_freezes (06-01/T1)
- [ ] `config/invariants.yaml` additions (all 06-01/T1, keys code-added, values operator-owned): repurposed `evidence_thresholds` (per-KPI precision targets), `pooling_shrinkage_k: null`, `step_change_freeze_cycles: null`, `step_change_sensitivity: null`, `competitor_prior_weight: null`, `account_tier_boundaries: null`, `playbook_rule_threshold: null`, `learning_trigger_enabled: false`

---

## Manual-Only Verifications

Carried here at planning time so no green table implies them.

| Behavior | Requirement | Why Manual | Test Instructions | Status |
|----------|-------------|------------|-------------------|--------|
| Per-KPI evidence precision targets (`evidence_thresholds`) | REQ-005 / REQ-008 | The precision target parameterizes the variance-derived threshold; no formula for it exists in any source artifact (RESEARCH A1, [ASSUMED]) | Set per-KPI `{credible_level, target_halfwidth}` in `config/invariants.yaml` after reading 06-02's SUMMARY; the refusal converts with zero code change | ⬜ open — null, production evidence path refuses by design |
| `pooling_shrinkage_k` | REQ-022 | Governance number; RESEARCH A2 recommends coupling it to the evidence figure but that is an [ASSUMED] symmetry argument | Set in `config/invariants.yaml`; consider alongside the precision target (RESEARCH OQ1 recommends separate keys, one sitting) | ⬜ open |
| `step_change_freeze_cycles` + `step_change_sensitivity` | REQ-024 | Criterion 7's "defined window" is defined nowhere in the project; the detection multiplier is the same class of number | Set both; cycles are MONTHLY per the cadence pyramid (RESEARCH A7) | ⬜ open |
| `playbook_rule_threshold` | REQ-006 | REQ-006 says "~80%" — a target, not a constant; the exact bar is the operator's | Set in `config/invariants.yaml` | ⬜ open |
| `account_tier_boundaries` | REQ-020 | Nano/micro/mid/macro/mega follower boundaries have no primary source in the brief | Set the five-tier boundary list | ⬜ open |
| Negative-signal proxy decision | REQ-019 | Building a comment-sentiment proxy would introduce an unvalidated [M] correlation into the reward function (RESEARCH OQ3/A6) | Decide: keep the typed absence, or commission the proxy as scoped follow-up work | ⬜ open |
| Competitor-prior adapter | REQ-006/REQ-022 extension | Blocked on the unpurchased residential proxy, null `competitor_median_min_n`, null `competitor_prior_weight`; observational-data confound is the project's named worst failure mode | Unblock the three items, then scope the adapter as follow-up; schema and seeding path are already in place | ⬜ open |
| `learning_trigger_enabled` flip | operations | The flip makes unattended governance-writing live — the whole T-06 register's arming event | Flip only after the phase seals AND the keys above are set AND `strategy_trigger_enabled` decisions are made | ⬜ deliberately open — ships dark |
| Criterion 1's live half | ROADMAP criterion 1 | Needs ~20-30 own matured observations per attribute + disjoint held-out set: 4-5 months of continuous posting at 10 posts/week, 4-level attribute (RESEARCH worked table) | Re-verify after real cycles accumulate; the mechanism proof is 06-05/T2 | ⬜ open — data does not exist |
| Criterion 5's live half | ROADMAP criterion 5 | Needs two real channels each with meaningful matured volume; slower than criterion 1 per RESEARCH | Same | ⬜ open — data does not exist |
| REQ-024 live cross-asset clause | REQ-024 | Needs a second REAL asset on the same platform — a business decision, not a technical one | Log as operator dependency | ⬜ open |
| Posterior success definition (percentile_rank ≥ 0.5) | REQ-006/REQ-020 seam | Claude's discretion in 06-01 (parameter-free median split); the operator may prefer a different cut | Review 06-01's SUMMARY note | ⬜ open |

---

## Validation Sign-Off

- [ ] All 15 tasks have `<automated>` verify — seeded true; confirm at execution
- [ ] Sampling continuity: no 3 consecutive tasks without automated verify — seeded true
- [ ] Wave 0 files created red-first by their owning tasks
- [ ] No watch-mode flags
- [ ] Feedback latency < 60s for the targeted command
- [x] `nyquist_compliant: true` set in frontmatter (every task carries `<automated>`)

**Approval:** pending execution. This document binds to executed artifacts at
`/gsd:validate-phase 6`; nothing in it may be upgraded by a green run against constructed
inputs or test-supplied governance values — the disclosures at the top govern every row.
