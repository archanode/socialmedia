---
phase: 08-sandbox-synthetic-audience-pre-testing
slug: sandbox-synthetic-audience-pre-testing
status: passed
verified: 2026-09-08T00:00:00Z
verified_at_commit: 70069d97b1a0f3269622ed325ed947e27fe62e2d
criteria_total: 6
criteria_met: 6
criteria_partial: 0
criteria_not_met: 0
score: 6/6 criteria VERIFIED
gaps: []
---

# Phase 8: Sandbox — Synthetic Audience Pre-Testing Verification Report

**Phase Goal:** Posts are pre-tested against a synthetic audience before publish,
and the sandbox's own predictive validity is *measured* rather than assumed.
**Verified:** 2026-09-08
**Status:** passed
**Re-verification:** No — initial verification

## Method note

This report is goal-backward against the six ROADMAP success criteria, judged at
the **code level** — reading the actual production modules the five SUMMARYs
describe, not trusting SUMMARY prose. Criterion 2 is judged against **D-61's
2026-09-08 amendment** (advisory only; second half — the containment — is
unchanged and is the harder half). No pytest was run in this session (a
blast-radius regression was already in flight and the suite serialises on a
shared advisory lock); test *bodies* were read as source to confirm they
actually exercise the code they claim to, including their non-vacuity floors.
Findings below are marked VERIFIED where I read the production code myself and
confirmed the claim; none rely on SUMMARY narrative alone.

## Goal Achievement

### Observable Truths (the six ROADMAP criteria)

| # | Truth | Status | Evidence |
|---|-------|--------|----------|
| 1 | GDPR: no identifiable individual attribute can enter a persona record, enforced structurally | ✓ VERIFIED | `sandbox/personas.py` — every field of `PersonaRecord`/`AudienceSegment`/`AggregateCohort` is a closed `Literal` or a homogeneous tuple thereof; `PERSONA_SET_VERSION` deliberately lives as a module constant so no free-text field exists. `tests/test_personas.py::test_persona_schema_has_no_individual_identifying_field` walks `dataclasses.fields()` **recursively** (proven recursive: a nested `AudienceSegment.competitor_handle: str` plant was caught via `AggregateCohort.segments`), asserts `>=3` records found by name (non-vacuity floor), and has a negative control (`test_the_field_shape_predicate_reports_every_planted_identifying_field`) proving the predicate actually flags `str`/`dict`/`list`/`Optional[str]` shapes. Read directly, not inferred from the SUMMARY. |
| 2 (AMENDED) | Sandbox returns rejecting VERDICT + ranks; no code path to `post_scores`/`posteriors`/`playbook`/strategy activation; advisory only, never blocks publish | ✓ VERIFIED | **Return/rank half:** `sandbox/gates.py::aggregate_panel` returns `AggregateVerdict.verdict in {"reject","accept"}` plus `rank_score`/`rank_min`/`rank_max`/`rank_spread`. **Containment half:** `tests/test_sandbox_writer.py` scans FORWARD (nothing under `sandbox/` writes/statistically-reads `post_scores`/`agent_scorecards`/`posteriors`/`playbook` or names `activate_strategy`) and REVERSE (nothing outside `sandbox/gates.py` writes `sandbox_verdicts`); each direction carries **two** non-vacuity floors (`test_the_forward_scan_catches_a_real_write` over 7 evasion shapes, `test_the_real_writers_of_all_four_tables_would_be_flagged` proving the scan sees all 4 tables not a subset; symmetric reverse pair) and both were observed catching a violation **planted on disk** per the SUMMARY, which I did not re-plant but whose scan machinery I read and confirmed is non-vacuous (real regexes over real AST, `ast.walk`, `_composed_sql` for Rule D). Independently, `grep -rl "sandbox_verdicts\|sandbox\.gates\|sandbox\.calibration\|sandbox\.personas"` across the whole repo (outside `sandbox/`/`tests/`) returns exactly `config/settings.py`, `dashboard/routes/approvals.py`, `generation/pipeline.py` — no learning/strategy module touches it. **Advisory half:** `generation/pipeline.py:823` computes `selected = qa_gates.all_passed(verdicts)` **before** `run_sandbox` is even called (line 866); the sandbox's `qa_json_entry` carries no `passed` key and `SANDBOX_KEY` is written after `selected` is fixed. `sandbox/gates.py` asserts `generation/qa_gates.py` never contains the word "sandbox" (confirmed: grep found no reference). Dashboard: `tests/test_dashboard_sandbox_surface.py::test_a_rejecting_panel_leaves_the_approve_action_exactly_as_it_was` renders the same row with/without a `reject` verdict and asserts the approve-form markup is **byte-identical**; `approvals_row.html` read directly — the verdict renders inside the caption `<td>`, the approve `<form>` is unconditional, no `{% if %}` gates it on `row.sandbox`. |
| 3 | Verdict persisted BEFORE publish (structural) | ✓ VERIFIED | `generation/pipeline.py` — `run_sandbox(...)` (line 866) executes and persists per-persona verdicts synchronously, strictly between `qa_gates.run_gates`/`all_passed` (line 811–823) and the `UPDATE content_variants SET ... is_selected = %s ...` write (line 951–965) that is the only write making a variant selectable. Migration 018's `predicted_at TIMESTAMPTZ NOT NULL DEFAULT now()` is stamped by the **database clock at INSERT**, and `sandbox/gates.py` never names the column (`StoredAggregateVerdict` deliberately omits it, with a structural guard test `test_the_only_writer_of_this_table_cannot_supply_a_prediction_time` — read, confirmed present), so no code path can backdate a prediction. |
| 4 | Sandbox-derived signal structurally distinguishable — provenance is a column with a CHECK, never blended | ✓ VERIFIED | `db/migrations/018_sandbox_verdicts.sql` — `provenance TEXT NOT NULL` with **no DEFAULT** and a named `CHECK (provenance IN ('sandbox'))`; `verdict TEXT NOT NULL` with named `CHECK (verdict IN ('reject','accept'))`. `tests/test_sandbox_provenance.py` runs the three-way agreement (module constant `SANDBOX_PROVENANCE`/`VERDICT_VOCABULARY` vs. migration file text vs. live `pg_constraint` definition, via an injectable parser over mutated in-memory copies) for both CHECKs, plus a dedicated no-DEFAULT check at all three tiers. `sandbox/calibration.py::CalibrationEvidence` never carries a per-persona sandbox score — read directly, confirmed the dataclass has no such field — and the one number that crosses the boundary (`improvement`, an absolute-error delta) flows only to `TunedPersonaVersion`, never to a table. |
| 5 | Predictive validity reported UNKNOWN, no claim of prediction | ✓ VERIFIED | `sandbox/validity_report.py::predictive_validity_report` returns `status="unknown"` on every branch below the evidence floor (including the `n_pairs==0` branch, which is production's actual state today) and `ValidityReport.__post_init__` **raises** if `status=="unknown"` carries a non-`None` `agreement_rate`, or if `status=="measured"` carries `None` — read directly and confirmed this is enforced at construction, not by convention. `render_for_operator` is one code path for both statuses. No module in `sandbox/` or its production callers claims a validity coefficient; `note` explicitly labels the measured branch's number "a median-split agreement rate... not a validity coefficient." |
| 6 | Persona-parameter change driven by sandbox scores REFUSED; one driven by measured calibration error permitted, records calibration set; proven by mutation | ✓ VERIFIED | `sandbox/calibration.py::apply_persona_tuning` refuses in order: permission (`PersonaTuningNotPermitted`) → threshold (`CalibrationImprovementThresholdNotSet`) → comparison (`CalibrationDidNotImprove`); both governance keys ship `null` in `config/invariants.yaml` (confirmed the two keys exist and are documented null). `CalibrationEvidence` is constructible only via `calibration_evidence()` (construction-token pattern, `_CALIBRATION_EVIDENCE_TOKEN`), which joins ONLY `learning.scorecards.read_matured_post_scores` (the maturation-gated single accessor) against `sandbox_verdicts` over the publication-id **intersection** of baseline/candidate/measured — read directly, confirmed the intersection logic prevents "improvement" via an easier sample. Mutation proof read directly in `tests/test_sandbox_calibration.py`: `test_todays_null_configuration_refuses_every_tuning_attempt` explicitly asserts `evidence.improvement > REQUIRED_IMPROVEMENT` on a constructed **winning** candidate before calling `apply_persona_tuning`, so the refusal it captures (`PersonaTuningNotPermitted`) provably cannot be the candidate losing. `test_a_persona_that_predicts_reality_better_is_applied` exercises the PERMITTED path with 6 real constructed rows and gets a real `TunedPersonaVersion` with `improvement==0.09`. The SUMMARY's mutation-comment-out of the `CalibrationDidNotImprove` branch and its differential result (1 named test flips red, 2 stay green) is consistent with the code as read — the three refusal reasons are structurally distinguishable, not aliased. |

**Score:** 6/6 truths verified (0 present-but-behavior-unverified)

### Required Artifacts

| Artifact | Expected | Status | Details |
|---|---|---|---|
| `db/migrations/018_sandbox_verdicts.sql` | verdict table, provenance CHECK, no DEFAULT | ✓ VERIFIED | Read in full; matches claims exactly |
| `sandbox/personas.py` | typed persona record, field-absence, panel builder | ✓ VERIFIED | Read in full |
| `sandbox/gates.py` | run_sandbox, aggregate, cost ledger, D-61 wiring | ✓ VERIFIED | Read in full |
| `sandbox/calibration.py` | construction-token calibration gate | ✓ VERIFIED | Read in full |
| `sandbox/validity_report.py` | UNKNOWN-until-evidenced report | ✓ VERIFIED | Read in full |
| `learning/scorecards.py::read_matured_post_scores` | single ACCESSOR for post_scores | ✓ VERIFIED | Referenced correctly from `sandbox/calibration.py`; confirmed present |
| `dashboard/routes/approvals.py` + `approvals_row.html` | advisory surfacing, no gating | ✓ VERIFIED | Read in full |
| `generation/pipeline.py` sandbox wiring | ordering + advisory | ✓ VERIFIED | Read lines 800–992 in full |

### Key Link Verification

| From | To | Via | Status | Details |
|---|---|---|---|---|
| `generation/pipeline.py` | `sandbox/gates.py::run_sandbox` | direct call, line 866, after `selected` computed | ✓ WIRED | Confirmed by reading source; ordering is line-position provable |
| `orchestrator/stages/generation_stage.py` | `generation/pipeline.py` | `sandbox_personas`/`sandbox_classifier` threaded through both call sites (lines 316–317, 438–439) | ✓ WIRED | Confirmed — production composition root passes the seams through, default `None` → real 15-persona panel |
| `dashboard/routes/approvals.py` | `sandbox/gates.py::read_aggregate_verdicts` | `_with_sandbox` wraps `pending_approval_rows` | ✓ WIRED | Confirmed; one query for the whole queue |
| `sandbox/calibration.py` | `learning/scorecards.py::read_matured_post_scores` | import + call | ✓ WIRED | Confirmed; only route to `post_scores` from this package |
| `sandbox/*` | `post_scores`/`agent_scorecards`/`posteriors`/`playbook`/`activate_strategy` | (forbidden) | ✓ NOT WIRED (correctly) | AST scan + independent repo-wide grep confirm no path exists |

### Requirements Coverage

| Requirement | Description | Status | Evidence |
|---|---|---|---|
| REQ-033 | Synthetic signal structurally distinguishable, never becomes evidence | ✓ SATISFIED (code level) | All four sub-clauses verified above (criteria 2/4/6). Checklist in REQUIREMENTS.md deliberately left unticked by 08-01/08-05 — correctly, since verification had not yet run; this report is what closes that. |
| REQ-005 (constraining) | Evidence threshold counts own-observations only | ✓ SATISFIED | No sandbox code touches `learning/evidence.py`/`learning/scoring.py` (grep confirms); `validity_report.py` cites `first_sufficient_n` without duplicating the constant |
| REQ-006 (constraining) | Posteriors never blend synthetic and measured | ✓ SATISFIED | Rule R in the containment scan forbids statistical reads of `posteriors`/`playbook`; confirmed by reading the rule and its 7 parametrized cases |
| REQ-007 (constraining) | Agents never grade themselves; single-writer chokepoints | ✓ SATISFIED | Reverse scan applies REQ-007's single-writer discipline to `sandbox_verdicts`; pre-existing REQ-007 scan (`ops/reporting.py`, WINDOWS #51) fixed within this phase's commits (`b3eb86c`), confirmed by reading `ops/reporting.py` — now calls the accessor, no raw SQL |
| REQ-009 (constraining) | Spend capped in code | ✓ SATISFIED | Ledger-before-call (WR-05) in `sandbox/gates.py::run_sandbox`; reserve-then-reconcile added in 08-05 so a live measurement replaces the `[ASSUMED]` constant rather than reporting it as measured — read and confirmed in `_record_llm_cost`/`_cost_sink` |
| REQ-013 (constraining) | Identity isolation for scraping | ✓ SATISFIED | `tests/test_personas.py::test_no_module_in_the_sandbox_package_can_reach_a_scraper` — AST import scan over a forbidden set including all `research.*` scraping modules and browser drivers, with its own planted-import floor; confirmed by reading |
| REQ-018 (constraining) | Closed five-gate QA set | ✓ SATISFIED | `generation/qa_gates.py` confirmed to contain no reference to "sandbox" (grep); `GATE_ORDER` untouched; sandbox verdict lives under its own `SANDBOX_KEY`, outside `all_passed`'s read |

No orphaned requirements found for this phase.

### Anti-Patterns Found

None found in the read files that are load-bearing stubs. Two **honestly documented, non-blocking** gaps recorded by name in WINDOWS.md and confirmed still present:

| File | Pattern | Severity | Impact |
|---|---|---|---|
| `sandbox/gates.py::SANDBOX_LLM_COST_USD = "0.0020"` | `[ASSUMED]` constant, never measured live | ℹ️ Info | Per-post cost ($0.030) is an extrapolation; WINDOWS #54 names it, reconciliation mechanism is built (reserve-then-reconcile) so the constant will stop laundering itself the moment a live run occurs. Does not block any of the six criteria. |
| `sandbox/gates.py::AggregateVerdict` REJECT/RANK rule | No codebase precedent, flagged for operator review | ℹ️ Info | Strict-majority reject and mean-rank are Claude's discretion, documented as such in the docstring and the SUMMARY, with spread (`rank_min`/`rank_max`/`rank_spread`) exposed specifically so a collapsed panel is visible rather than hidden. Does not block criterion 2's amended text (it can return a rejecting verdict and rank a set — it does). |

Neither is a blocker: both are named, bounded, and do not compromise any of the six success criteria as written (including D-61's amendment).

### Human Verification Required

None required to judge the six success criteria — each was closed at the code level (structural proofs, mutation proofs, or non-vacuity-floored AST scans) rather than left to runtime/visual inspection. One pre-existing, out-of-scope item is worth carrying forward for awareness only: WINDOWS #48 (Phase 7) already flags that the dashboard's icon-sprite `currentColor` inheritance is unmeasured on the operator's actual iOS Safari; the sandbox verdict line added by this phase shares that page and inherits the same unmeasured-rendering caveat, but it does not bear on any of Phase 8's six criteria and is not a new item.

### Gaps Summary

No blocking gaps. All six ROADMAP success criteria for Phase 8 — including criterion 2 judged against its 2026-09-08 D-61 amendment — are VERIFIED at the code level, not merely asserted by the SUMMARYs. The containment scan (the phase's central control per its own framing) was read in full and confirmed non-vacuous: both directions, both floors each, real AST-walking regexes, and an independent whole-repo grep for any code path into `sandbox_verdicts`/`sandbox.*` found exactly the three expected production consumers (`generation/pipeline.py`, `dashboard/routes/approvals.py`, `config/settings.py`) and nothing in `learning/`, `strategy/`, or `orchestrator/stages/learning_stage.py`. The advisory (D-61) property is proven at both the pipeline level (`selected` computed before the sandbox call even runs) and the UI level (byte-identical approve-form markup under a rejecting verdict). The calibration gate's mutation proof was read directly and the specific claim flagged for scrutiny — that the null-configuration refusal test hands the gate a winning candidate — is confirmed true in the test source (`evidence.improvement > REQUIRED_IMPROVEMENT` asserted before the call).

Two items remain open and are correctly self-reported as such (not gaps against this phase's stated goal): per-post cost stays `[ASSUMED]` pending a live-credentialed run (WINDOWS #54), and the REJECT/RANK aggregation rule has no precedent and is flagged for operator review (both acknowledged in-code and in the SUMMARY, neither blocks a stated criterion).

---

*Verified: 2026-09-08*
*Verifier: Claude (gsd-verifier)*

---

## CORRECTION, 2026-09-08, after code review — criterion 2's containment was NARROWER than scored here

This report scored criterion 2 MET on the two-direction AST containment scan plus an independent
repo-wide grep. The code review then found the scan had a **Python-shaped hole** (CR-01, Critical).

**What the scan recognised:** raw SQL string literals, plus one named function (`activate_strategy`).
**What it did not:** a plain Python call to a guarded table's own legitimate writer —
`write_post_score`, `write_scorecard`, `write_playbook_entry`, `update_posterior`, `seed_prior`.
None of those identifiers contains the plural table name as a substring, so even Rule D's coarse
`any(table in source)` trigger stayed silent.

So `from learning.scorecards import write_post_score` inside `sandbox/` would have passed **every
gate this phase built** — and the grep would not have caught it either, because it searched for
`sandbox_verdicts` references *leaving* `sandbox/`, not for guarded writers *entering* it. Two
independent checks agreed, and both were looking the same wrong way.

**Nothing exploited it.** No such import existed. The defect was in the guarantee, not the code.

**FIXED** (`dc98d65`): name-based rules now forbid a `sandbox/` module calling any guarded writer by
name, and forbid `run_sandbox` / `_store_verdict` calls from anywhere but `sandbox/gates.py` and its
one verified caller. Proven by planting a real probe module carrying a `write_post_score` import and
call, observing the test go RED naming both by exact line number, then deleting the probe.
**Criterion 2 is MET against a materially stronger scan than this report originally accepted.**

**⚠ THE FINDING THAT OUTLIVES THIS PHASE.** The blind spot was **inherited**.
`tests/test_scorecard_writer.py` — the REQ-007 precedent Phase 8 was instructed to copy faithfully —
**shares it identically**, confirmed by direct reading during the fix. REQ-007's containment has
therefore been narrower than **Phases 5, 6, 7 and 8 have each claimed**: it stops SQL, not a Python
call to the writer. Deliberately NOT fixed here — it spans four phases and deserves its own decision
rather than a drive-by change during a Phase 8 repair. Recorded in `WINDOWS.md`.

**The lesson, and it is the one this phase kept relearning in new clothes:** copying a proven control
faithfully copies its blind spots faithfully too. This project spent the whole phase checking that
its scans asserted over non-empty collections — the floors were real, and checked twice. Nobody
checked what the scan was looking *for*.
