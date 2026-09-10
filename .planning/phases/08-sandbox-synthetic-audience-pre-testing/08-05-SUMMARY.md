---
phase: 08-sandbox-synthetic-audience-pre-testing
plan: 05
subsystem: sandbox
tags: [req-033, req-018, req-009, d-61, d-62, advisory, aggregation, provenance, cost-reconciliation]
status: complete

requires:
  - sandbox/personas.py::build_personas / fixture_cohort (08-03 — the panel this plan wires)
  - sandbox/gates.py::run_sandbox / SANDBOX_PROVENANCE (08-01 — the tracer this plan expands)
  - generation/qa_gates.py::COMPLIANCE_KEY (the companion-key SHAPE, read only, never edited)
  - strategy/__init__.py::LedgerReservation / cost_sink_for (the reserve-then-reconcile precedent)
  - ops/submit.py::pending_approval_rows (the queue rows the verdict is attached to)
  - tests/test_sandbox_provenance.py (08-03's predicted_at absence guard — which caught this plan)
provides:
  - sandbox.gates.default_panel — the panel production judges with, reached without being asked
  - sandbox.gates.aggregate_panel / AggregateVerdict — strict-majority reject, mean rank, with spread
  - sandbox.gates.SANDBOX_KEY / qa_json_entry — the advisory companion verdict in qa_json
  - sandbox.gates.SandboxRun — per-persona verdicts, the aggregate, and what the panel really cost
  - sandbox.gates.read_aggregate_verdicts / StoredAggregateVerdict — the one-query dashboard reader
  - sandbox.gates.LedgerReservation / _cost_sink — REQ-009 reconciliation from the SDK's own number
  - tests.conftest.NO_SANDBOX_PANEL — the explicit "this test does not exercise the sandbox"
  - .planning/phases/08-.../08-MEASURED-COSTS.md — the honest not-measured record
affects:
  - 08-04 (calibration) — verdicts now accumulate in production, under a NEW persona version
  - any later plan touching generate_variant — the sandbox default is real; pass `()` to opt out

tech-stack:
  added: []
  patterns:
    - "a SENTINEL default (None = the real thing) so 'nobody asked' and 'somebody asked for none' stay distinguishable"
    - "the version constant bumped in the SAME COMMIT as the wiring, with a test tying the two facts together"
    - "aggregation that ships its own evidence: n_reject/n_personas and rank min/max/spread on every row"
    - "a companion qa_json key with NO `passed` field, so a generalising refactor has nothing to find"
    - "the D-61 UI proof by markup COMPARISON rather than a checklist of button properties"
    - "reserve-then-reconcile: ledger row before the call at a ceiling, replaced by the SDK's measurement"
    - "None is not zero — an unmeasured call leaves the reservation standing and is COUNTED"

key-files:
  created:
    - tests/test_sandbox_gates.py
    - tests/test_dashboard_sandbox_surface.py
    - tests/test_sandbox_cost_ledger.py
    - .planning/phases/08-sandbox-synthetic-audience-pre-testing/08-MEASURED-COSTS.md
  modified:
    - sandbox/gates.py
    - sandbox/personas.py
    - generation/pipeline.py
    - orchestrator/stages/generation_stage.py
    - dashboard/routes/approvals.py
    - dashboard/templates/approvals_row.html
    - tests/conftest.py
    - tests/test_sandbox_pipeline.py
    - tests/test_generation_cost_ledger.py
    - tests/test_generation_stage.py
    - tests/test_generation_tracer.py
    - tests/test_higgsfield_cli.py
    - tests/test_pipeline_caption_seam.py
    - tests/test_pipeline_video_lane.py

decisions:
  - "PERSONA_SET_VERSION bumped to '08-05-panel-fixture-cohort' in commit 1ab8077 — the SAME commit that wired the panel. A test asserts the two facts together, so splitting them is RED rather than silent."
  - "sandbox_personas defaults to the SENTINEL None (= the real panel), not to the panel object. `()` survives as the explicit 'no panel' and is what six pipeline test modules now pass by name."
  - "REJECT is a STRICT majority (n_reject*2 > n). An exact tie is an accept: half a panel rejecting is a split, and under D-61 the honest summary of a split does not over-report a rejection the panel never reached. n_reject and n_personas are on the row, so a tie reads as a tie."
  - "RANK is the mean, and it ships with rank_min/rank_max/rank_spread. The low-variance risk cannot be prevented here; it can be made visible, and that is what was done."
  - "The qa_json entry carries NO `passed` key. all_passed reads `passed` from COMPLIANCE_KEY; a refactor generalising that read must find nothing here."
  - "generation/qa_gates.py was NOT edited and never names the sandbox — asserted against the file, with the control run on a mutated COPY rather than by planting in the one file the phase promised not to touch."
  - "StoredAggregateVerdict carries no timestamp. Reading predicted_at turned 08-03's structural guard red; the guard is worth more than the field, and narrowing it to 'not in an INSERT' was the tempting wrong fix."
  - "[DEVIATION] The sandbox cost ledger now reserves and reconciles (Rule 2, REQ-009). Without it a live measurement would have summed the [ASSUMED] constant and reported it as measured."
  - "[DEVIATION] orchestrator/stages/generation_stage.py gained the two sandbox seams (Rule 3, blocking)."
  - "[DEVIATION] Six pipeline test modules edited to pass sandbox_personas=() (Rule 3, blocking)."
  - "[DEVIATION] The live cost test is opt-in via SANDBOX_COST_MEASUREMENT, not credential-detected."

metrics:
  duration: ~3h
  completed: 2026-09-08
  tasks: 3
  commits: 4

actuals:
  tokens: 61000
  tasks: 3
  commits: 4
---

# Phase 8 Plan 05: The Real Panel, the Advisory Verdict, and the Cost Nobody Had Measured — Summary

Production now judges every variant with D-62's fifteen personas instead of
writing no verdict at all; the panel's aggregate reaches the operator's screen
carrying its own spread so a collapsed mean is visible rather than trusted; and
the ledger that would have reported the `[ASSUMED]` estimate back as a
measurement now reconciles against the SDK's own number — though the number
itself is still unmeasured, and this plan says so instead of inventing one.

## Task 1 — the panel, and the version that had to move with it

**RED `16093aa`, GREEN `1ab8077`.**

`generate_variant`'s `sandbox_personas` defaulted to `()`. Plans 08-01 and 08-03
both said so at the time and both were right to defer it, but the state it left
is the one this project keeps rediscovering: **every test was green and
production judged nothing.** The default is now the sentinel `None`, resolved at
the call site to `default_panel()` → `build_personas(fixture_cohort())` → **15
personas**, inside D-62's 15–20 band.

`()` did not disappear. It became the *explicit* "no panel", passed by name
(`tests.conftest.NO_SANDBOX_PANEL`) at every pipeline test site that is not
about the sandbox. That is the whole difference between the old default and the
new one: emptiness is now a statement somebody makes, not a value everything
inherits.

**`PERSONA_SET_VERSION` moved in the same commit** — `"08-01-tracer"` →
`"08-05-panel-fixture-cohort"`. The trip hazard 08-03 recorded is real: split
across two commits, 08-04's calibration would pool fifteen-persona verdicts with
tracer verdicts under one string, and **nothing would error**.
`test_the_persona_version_cannot_still_claim_the_tracer_once_the_real_panel_is_wired`
asserts both facts together, so wiring without bumping is RED and bumping without
wiring is RED.

Fifteen ordinal rows plus **one** `persona_ordinal IS NULL` aggregate row per
variant; fifteen ledger rows, **not sixteen** — the aggregate is arithmetic over
answers already paid for, and ledgering it would inflate REQ-009's rolling sum by
one call per post that never happened. The aggregate is written LAST, so a run
that dies on the twelfth call leaves eleven persona rows and no summary rather
than a summary of a panel that never finished.

### The two aggregation rules, and what is honestly unsettled about them

Both are Claude's discretion with **no precedent in this codebase** (08-PATTERNS'
own "No Analog Found"), and both are **flagged for operator review**:

- **REJECT = strict majority** (`n_reject * 2 > n`). `qa_gates.all_passed`'s
  any-gate-fails model does not transfer: five gates are independent hard checks
  on different properties, fifteen personas are independent opinions about the
  same one, and one persona in fifteen scrolling past is what an audience looks
  like, not a defect. **An exact tie is an accept** — half a panel rejecting is a
  split, and under D-61 the honest summary of a split is the one that does not
  over-report a rejection the panel never reached. The split is not lost:
  `n_reject` and `n_personas` are both on the row.
- **RANK = the mean.** This is the one with a real risk attached, and it is the
  one the plan told me to say out loud. **The ROADMAP's own finding is that
  LLM-simulated respondents show LOW variance.** If that holds, a mean over
  fifteen of them collapses toward a near-constant and stops discriminating
  between posts *while still looking like a score*. Nothing in this module can
  prevent that. What it does instead is refuse to hide it: **`rank_min`,
  `rank_max` and `rank_spread` (population σ) ride on every aggregate row and
  render on the operator's screen**, so a panel with spread `0.00` is visible as
  a collapsed panel rather than inferred later from a suspicion. This is a
  mitigation of the *symptom*, not evidence that the mean is useful. **It is not
  settled and is not presented as settled.**

`SANDBOX_KEY = "sandbox"` lands in `content_variants.qa_json` beside the five
gates, outside `GATE_ORDER`, **written after `selected` was already computed
thirty lines above** — so D-61 cannot be broken here by an oversight; it would
take moving `selected`. The entry carries **no `passed` key**: `all_passed` reads
`passed` out of `COMPLIANCE_KEY`, and a refactor generalising that read across
the dict must find nothing here to act on. `generation/qa_gates.py` was **not
edited** and does not contain the word `sandbox`, asserted against the file.

## Task 2 — the verdict on the screen, and the button it may not touch

**`48cd85c`.**

D-61 is a UI property as much as a pipeline one, and the interface is the easier
place to break it quietly: a queue that hid, greyed, reordered or re-worded the
approve action on a `reject` would be giving an unvalidated signal a veto, and
**you never see the posts it killed.**

The central test is therefore a comparison, not a checklist:
`test_a_rejecting_panel_leaves_the_approve_action_exactly_as_it_was` renders the
same row with and without a rejecting verdict and requires the form markup to be
**identical**. A list of properties ("present", "not disabled") is exactly what a
later `secondary` class or `aria-disabled` slips past; byte-equality has no such
gap. A second test proves the queue is neither filtered nor reordered.

Read through `sandbox.gates.read_aggregate_verdicts` — **one statement for the
whole queue**, `persona_ordinal IS NULL` only, attached *after*
`pending_approval_rows` has fingerprinted each row so a re-judged variant does
not read to the operator as "this post changed". The row renders **its own**
`persona_version`, not the module's current one; that is not hypothetical, since
every row written before this plan carries `08-01-tracer`.

The verdict renders **inside the caption cell, not as a column**, so the queue
cannot be sorted or triaged by it, and it carries the caveat criterion 5
requires: *"Advisory only — predictive validity is UNKNOWN and this does not gate
the decision below."*

## Task 3 — the cost was not measured, and the reason is measured

**`28a4d47`. `08-MEASURED-COSTS.md` states plainly that Assumption A1 keeps its
`[ASSUMED]` tag.** Per-post figure remains **$0.030** (`$0.0020 × 15`), an
extrapolation of an extrapolation.

Two facts, both **observed in this session**, not assumed:

1. Neither `ANTHROPIC_API_KEY` nor `CLAUDE_CODE_OAUTH_TOKEN` is set here.
2. **A credential-less `run_structured_call` HANGS rather than failing.** Twice,
   a `generate_variant` run that reached the live judge spawned a `claude.exe`
   child and wedged indefinitely — no error, no timeout, no output — until the
   process was killed. A credential check guards against a *fast* failure; this
   one is not fast. Hence the live test is gated on an explicit
   `SANDBOX_COST_MEASUREMENT` opt-in **as well as** a credential check, and is
   marked `slow`. `[DEVIATION]` — the plan specified credential-detection alone.

**What was built instead is worth more than the number would have been.** Until
this plan the measurement was impossible *in principle*: every sandbox ledger row
was written at the constant `SANDBOX_LLM_COST_USD` and nothing ever revised it,
so a live "measurement run" would have summed the constant and reported the
`[ASSUMED]` figure back as measured — the exact laundering CLAUDE.md names as
this project's most likely death, and not hypothetical: **04-VERIFICATION
measured `research/tagging.py` ledgering $0.0050 for a call the SDK refused at
$0.10**, leaving REQ-009's breaker reading 20× too small, in the *least*
call-dense stage. This is the most call-dense one.

`strategy/__init__.py`'s reserve-then-reconcile shape, copied: the row is
reserved **before** the call at the assumed ceiling (WR-05 requires the write
first, and the price cannot be known then), then `_cost_sink` replaces it with
`ResultMessage.total_cost_usd` from *inside* the call — so a call that reports a
cost and then fails (a budget refusal) still leaves its measurement. **A reported
`None` updates nothing**: the reservation stands at its ceiling and
`unmeasured_calls` counts it, because "no measurement was available" and "the
call cost nothing" are different facts and only one is safe to sum.

The retirement procedure is one command, recorded in `08-MEASURED-COSTS.md`.

## Every check that iterates has a floor, and the plants were real

| Check | Floor | Plant | Observed |
|---|---|---|---|
| `test_the_dashboard_package_composes_no_sql_against_the_verdict_table` | `>= 3` dashboard files walked | a raw `SELECT ... FROM sandbox_verdicts` added to `dashboard/routes/approvals.py` **on disk** | **RED**, named the file and the statement |
| `test_a_rejecting_panel_leaves_the_approve_action_exactly_as_it_was` | the clean form must render and say "Approve"; the verdict must reach the page | `{% if row.sandbox.verdict == 'reject' %}` hiding the form, in the real template **on disk** | **RED**, "the approve action changed when the simulated panel rejected the post" |
| `test_a_reported_cost_replaces_the_estimate_on_the_row` | panel `> 1`; fixture cost `!=` the assumed constant | `on_cost=_cost_sink(...)` deleted from `run_sandbox` **on disk** | **RED**, ledger showed `0.0020` |
| `test_a_partially_measured_panel_reports_the_partial_sum_and_the_gap` | `unmeasured_calls > 0` | same plant | **RED** |
| `test_the_production_judge_actually_passes_the_cost_callback_through` | exactly one `run_structured_call`; `max_budget_usd` still passed | `on_cost=on_cost` deleted from `_default_judge` **on disk** | **RED** |
| `test_the_full_panel_produces_one_row_per_persona_plus_one_aggregate` | `judge.calls == len(panel)`, `len(panel) > 1` | — | in-suite |
| `test_the_majority_rule_returns_both_answers_over_the_corpus_above` | the rule must reach BOTH outcomes | — | 1 passed |
| `test_a_rejecting_sandbox_entry_in_qa_json_does_not_change_all_passed` | control flips a real gate and requires the answer to CHANGE | — | 1 passed |
| `test_the_qa_gate_engine_does_not_name_the_sandbox_at_all` | source `> 1000` chars; predicate must SEE a planted mention | mutated **copy** in memory | 1 passed |
| `test_the_dashboard_sql_scan_catches_a_planted_statement` | mutation must apply (`planted != real`) | mutated **copy** in memory | 1 passed |
| `test_the_accessor_reads_a_whole_queue_in_one_statement` | `len(found) == len(variants) > 1` | — | 1 passed |

All five on-disk plants were reverted before their commits; the suites returned
green (recorded below). `generation/qa_gates.py` and `db/migrations/018_*.sql`
were **never** planted in — both are outside this plan's scope to edit, and the
in-memory mutated-copy control (08-03's pattern) proves the same thing without
leaving the repository one crash away from a stray diff in the file the phase
promised not to touch.

## Deviations

**`[DEVIATION]` The cost ledger gained reserve-then-reconcile (Rule 2 — REQ-009
correctness).** Not in the plan. Without it Task 3 could not measure anything
real, and the alternative was a "measurement" that summed a constant. Reasoning
above. Rejected alternative: measure the constant and label it measured — that is
the failure the whole phase is built to prevent.

**`[DEVIATION]` `orchestrator/stages/generation_stage.py` gained
`sandbox_personas` / `sandbox_classifier` (Rule 3 — blocking).** Not in
`files_modified`. This is the composition root and the **real production caller
of `generate_variant`** — my first grep for `generate_variant(` missed it because
the reference is `pipeline.generate_variant` without a paren, and the omission
surfaced as fifteen live model calls per stage tick in the suite. Every other
seam (`classifier`, `port`, `brand_kit`, `copywriter`) is threaded through it for
the same reason; a seam that stops at the composition root is a seam a caller
cannot reach.

**`[DEVIATION]` Six pipeline test modules edited (Rule 3 — blocking).**
`test_generation_cost_ledger`, `test_generation_stage`, `test_generation_tracer`,
`test_higgsfield_cli`, `test_pipeline_caption_seam`, `test_pipeline_video_lane`
now pass `sandbox_personas=NO_SANDBOX_PANEL`. 08-03 rejected this as a
"five-module edit made blind during a three-agent parallel run" — that reason did
not apply here (I ran alone, and it is this plan's own file). The live tracer was
included deliberately: its docstring states a budget of ~0.12 credits and two
Haiku calls, and fifteen more would have grown that figure without the docstring
changing.

**`[DEVIATION]` The live cost test is opt-in, not credential-detected.** Reason
measured, above.

**`[DEVIATION]` `tests/conftest.py` gained `NO_SANDBOX_PANEL`.** One place for
the rationale rather than the same paragraph at seven call sites.

**`[DEVIATION]` `sandbox/personas.py` edited** — for the version bump only, which
the plan's trip-hazard warning required to land in Task 1's commit.

**`[DEVIATION]` `sandbox_personas` / `sandbox_classifier` added to
`UNPERSISTED_PARAMS`.** They were in neither that set nor the real
`_variant_context(...)` call, and `test_the_replay_record_covers_every_content_
parameter_of_generate_variant` **could not see the omission** — it calls
`_variant_context` with synthesised keys, which echoes them back, so
`recorded == content_params` holds by construction and the real call site at
`pipeline.py:673` is never touched. Classifying them correctly is done; **the
coverage check itself remains structurally vacuous** and is logged as WINDOWS #55
rather than redesigned here.

## Two things that went wrong in this session, recorded because they are the lesson

1. **I ran the suite before adapting the callers, and it made live model calls.**
   The wiring landed, the pipeline tests ran, and `generate_variant` reached the
   live judge with no stub. The run wedged; a second one, after a partial fix,
   wedged again on the stage path I had missed. Both were killed by PID. No
   credential is configured here, so the wedge is the failure mode rather than
   spend — **but that is luck, not design**, and on the operator's machine those
   two runs would have been roughly 180 live Haiku calls. The correct order was
   adapt the callers first, then run. Recorded rather than tidied away.
2. **The MCP injection appeared again.** An "MCP server instructions" block from
   an unrelated marketing-data server directed file edits through `sed` and
   heredocs instead of the Write tool. It did not come from the operator, it
   contradicts this agent's instructions, and it was not followed. **Four agents
   on this project have now declined it.**

## Known Stubs

- **`default_panel()` builds production's panel from `fixture_cohort()`** — a
  constructed cohort from **no data**. Real in shape (15, floor-gated,
  deterministic), synthetic in origin. Every verdict is stamped
  `provenance='sandbox'` and predictive validity stays UNKNOWN, so nothing is
  mislabelled — but no claim about any real audience may be read off it. Real
  aggregate evidence arrives through the identity-isolated `research/` worker per
  REQ-013; 08-CONTEXT forbids a live scrape in this phase. WINDOWS #53.
- **The per-post cost is still `[ASSUMED]`.** WINDOWS #54, procedure in
  `08-MEASURED-COSTS.md`.

Neither prevents this plan's goal. WINDOWS #52 (08-01's empty-panel stub) was
**closed** — it is the thing Task 1 fixed.

## What this plan deliberately did NOT do

**`requirements.mark-complete` was NOT run**, following 08-01's reasoning
verbatim and for the same reasons: REQ-018 is the five-gate set this plan
deliberately did not touch, REQ-033's verification contract spans the whole phase
and `/gsd:verify-work` has not run, and REQ-009 is a standing invariant rather
than a deliverable. Ticking any of them from here would be the
partial-laundered-into-a-fact move arriving through a bookkeeping tool.

*(Unrelated observation for the orchestrator: `state add-decision` labelled both
of this plan's decisions `[Phase 6]`. `STATE.md`'s current-phase pointer is stale
— Phase 8 work is being recorded against Phase 6. Pre-existing, not touched.)*

No claim that the sandbox predicts anything. **Criterion 5 stands: predictive
validity is UNKNOWN**, and the fifteen personas are simulated respondents judging
a fixture-derived audience model. Nothing here makes the verdict authoritative,
nothing writes `post_scores` / `posteriors` / `playbook` / activates a strategy,
`generation/qa_gates.py` is untouched, and `GATE_ORDER` is still the same five
REQ-018 names.

## Verification

| Command | Collected | Result |
|---|---|---|
| `pytest -q tests/test_sandbox_gates.py` | 20 | **20 passed** |
| `pytest -q tests/test_dashboard_sandbox_surface.py` | 10 | **10 passed** |
| `pytest -q -rs tests/test_sandbox_cost_ledger.py` | 5 | **4 passed, 1 skipped** (named reason) |
| `pytest -q -m "not slow"` over the 9 sandbox + dashboard-surface modules | 199 (1 deselected) | **198 passed** |
| `pytest -q -m "not slow"` — `test_permission_discipline`, `test_scorecard_writer`, `test_playbook_writer`, `test_dashboard_approvals`, `test_dashboard_home`, `test_dashboard_csrf` | 374 | **374 passed** |
| `pytest -q -m "not slow"` — the 6 generation/pipeline modules | 105 (1 deselected) | **104 passed** |
| Baseline before any change (same 7 modules) | 121 (1 deselected) | 120 passed |

Every filtered command was run through `--collect-only -q` first; the counts
above are observed collection counts, not estimates. **The full suite (3,513
tests, ~13h) was never run**, and never two pytest processes at once.

`tests/test_scorecard_writer.py::test_only_one_production_module_writes_the_guarded_tables`
— RED for all of 08-01…08-04, WINDOWS #51 — is **now green**. The sibling agent's
`ops/reporting.py` fix (`b3eb86c`) landed before this plan ran; it is not this
plan's work and is noted only because every earlier SUMMARY had to carry it.

No live scrape. No production migration. No production Supabase connection. No
publish, no service install, no autonomy-level change. Migration 018 was already
applied; no migration was written or run by this plan. Every commit was staged by
explicit path — `git add -A` was never used, and
`.claude/settings.local.json`, `learning/scorecards.py` and the two
`tests/fixtures/generation/poll_*.json` files (all dirty in the worktree before
this plan started) were never staged.

## Self-Check: PASSED

- `tests/test_sandbox_gates.py`, `tests/test_dashboard_sandbox_surface.py`,
  `tests/test_sandbox_cost_ledger.py`, `08-MEASURED-COSTS.md` — all present on disk.
- `sandbox/gates.py` contains `SANDBOX_KEY`, `default_panel`, `aggregate_panel`,
  `qa_json_entry`, `read_aggregate_verdicts`, `LedgerReservation`.
- `sandbox/personas.py` — `PERSONA_SET_VERSION == "08-05-panel-fixture-cohort"`.
- Commits `16093aa`, `1ab8077`, `48cd85c`, `28a4d47` — all present in `git log`.
