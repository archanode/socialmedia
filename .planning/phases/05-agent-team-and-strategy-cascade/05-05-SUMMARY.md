---
phase: 05-agent-team-and-strategy-cascade
plan: 05
subsystem: strategy
tags: [phase-gate, criterion-map, seeded-vs-live, degraded-live, null-key-inventory, req-007, req-011, req-012, req-021, mutation-testing, measured-cost]
status: complete

requires:
  - phase: 05-agent-team-and-strategy-cascade
    plan: 01
    provides: "tests/seeded_strategy.py CONSTRUCTED findings + payload builders; strategy/cmo.py run_cmo_cascade; orchestrator/stages/strategy_stage.py PIPELINES['strategy']; the $0.10-$0.29 per-call and $0.8387 five-call measurements the budget arithmetic rests on"
  - phase: 05-agent-team-and-strategy-cascade
    plan: 02
    provides: "strategy/allocator.py assign_attribute_combinations + design_week_index/design_cycle_window; strategy/correlation.py audit_calendar_correlation; config pairwise_correlation_ceiling: null + CorrelationCeilingNotConfigured"
  - phase: 05-agent-team-and-strategy-cascade
    plan: 03
    provides: "learning/scorecards.py write_scorecard + the REQ-007 refusal family; publish/guard.py enforce_attributes_present"
  - phase: 05-agent-team-and-strategy-cascade
    plan: 04
    provides: "strategy/cascade.py expected_model_calls + activate_strategy; strategy/critique.py critique_draft with CritiqueOutcome.as_output; tests/test_strategy_stage_full.py SchemaRoutedQuery (moved by this plan)"
  - phase: 04-research-engine
    provides: "research/creative_center.py snapshot_trends + the live-captured envelopes in tests/fixtures/research/creative_center/; research/digest.py deliver_digest + SkippedSource -- the degraded-live leg's entire real input"
provides:
  - "tests/test_strategy_cycle.py: the phase gate. Seeded mechanism cycle, degraded-live cycle, CRITERION_EVIDENCE (the six-criterion cross-check map), NULL_KEY_REFUSALS (the four-key refusal inventory)"
  - "tests/seeded_strategy.py SchemaRoutedQuery: one copy, moved out of a test module, with both reasons it exists recorded in its docstring"
  - "the measured cost of a full 12-call cascade: $1.6285 and $1.3047 on 2026-09-06"
affects: [06-learning-loop]

actuals:
  # chars/4 over the realized DIFF (77,038 chars), per ADR-2629's stated method.
  # Sibling plans in this phase appear to have measured whole changed FILES; on
  # that basis this plan is ~32,600. Both are recorded rather than one silently
  # chosen, because the estimate they calibrate is only comparable within a
  # method.
  tokens: 19260
  tasks: 2
  commits: 4

tech-stack:
  added: []
  patterns:
    - "a criterion map PARSED off ROADMAP.md rather than transcribed from it, so an upstream reword turns the gate red instead of leaving a stale map that reads as complete"
    - "an evidence record whose `not_proven` field has no default -- a criterion whose limits nobody wrote down reads as fully met to the next person"
    - "a caveat that self-clears: a criterion gated on a null key asserts the key IS STILL NULL, so setting it turns the test red and forces the note to be re-read rather than inherited"
    - "an inventory DERIVED from config/invariants.yaml in both directions, so a fifth null key added later with no refusal path cannot ship invisibly"
    - "getter_raises and surfaces_as kept apart, because a production path usually wraps the config reader's exception and an inventory recording one name sends somebody grepping for a name in neither the dead letter nor the code"
    - "asserting the CONSEQUENCE follows a live model's verdict rather than pinning the verdict -- a test that demanded approval would assert the models are agreeable"
    - "a degraded-live input built by the PRODUCTION research path (snapshot_trends -> deliver_digest) rather than hand-written, so the empty sections are named by the code that would name them in production"

key-files:
  created:
    - tests/test_strategy_cycle.py
  modified:
    - tests/seeded_strategy.py
    - tests/test_strategy_stage_full.py

key-decisions:
  - "The two cycles are SEPARATE TESTS with separate inputs, not one test with a flag. RESEARCH Open Question 3 asked for both proofs kept distinct; a parametrized single test would have made 'the cycle passes' one sentence covering two different claims, which is the laundering the whole phase is guarding against"
  - "The degraded-live leg's research is built by snapshot_trends + deliver_digest -- the PRODUCTION path -- over the response bodies captured live from Creative Center on 2026-09-04. Hand-writing a sparse findings row would have made the degradation something this test asserted rather than something the system produced, and the digest's own section headers are what name each skip"
  - "ONE channel in the live leg, not two. The fan-out is proven mechanically at 1, 2 and 3 channels in 05-04; what only live money can buy is whether real models clear REQ-011 on sparse input, and that is answered at 12 calls instead of 17"
  - "The production budget ceilings were NOT lowered for the live leg. 05-01 run 1 measured what a guessed-low ceiling costs: $0.30 refused a normal call, and the refusal arrives as ResultError with no ResultMessage, so the measurement is lost as well as the call. $0.60 is already derived from the highest observation times the observed variance"
  - "The live test does NOT assert that the critique approves. Whether five real critics approve a strategy written off three trend rows is a fact about the models and the input. What is asserted is that activation OBEYS the round in either direction -- and the round blocked on both runs, so the blocked branch is the one that actually executed"
  - "SchemaRoutedQuery moved from tests/test_strategy_stage_full.py into tests/seeded_strategy.py rather than copied. It is built entirely from that file's payload builders, and it now has two independent reasons to exist recorded in one docstring"
  - "CRITERION_EVIDENCE binds to the roadmap by KEYWORDS rather than by a verbatim copy of each criterion's text. A verbatim copy is a second reading that drifts; a keyword set fails when the roadmap stops saying the thing the entry keys off, without going red on a comma"

metrics:
  duration: "~4h"
  completed: 2026-09-06
  suite_before: 2559
  suite_after: 2593
  new_tests: 34
  live_cost_usd: 2.9332
  live_runs: 2
---

# Phase 5 Plan 05: The phase gate — two cycles, kept apart Summary

A whole cascade ran twice against real models on the only research Phase 4 can actually
produce — three real trend rows and one real digest whose competitor, pattern and
own-performance sections are **empty and say why** — and both times the five specialists
**blocked** it, on grounds that turn out to be correct. Alongside it, a seeded mechanism
cycle proves the wiring on constructed inputs, and one map now binds each of the six
ROADMAP criteria to the tests that prove it and to the sentence saying what it does not.

## What was built

| Artefact | What it does |
|---|---|
| `tests/test_strategy_cycle.py` (§1–4) | The **seeded mechanism cycle**: constructed findings through `create_run`/`resume_run` with scripted answers, read back from the database — three chained levels, five verdicts, a tactic per domain, a week with its attributes rows, one ledger row per call site asserted against `expected_model_calls`. Plus criterion 5 over the cycle's own quarter, criterion 6 against the roles the cycle actually invoked, and criterion 2 at the pipeline level |
| `tests/test_strategy_cycle.py` (§5) | The **degraded-live cycle**, slow-marked. Real trend rows via `snapshot_trends`, one real digest via `deliver_digest` with three `SkippedSource`s declared, then the whole cascade against live Sonnet and Haiku |
| `tests/test_strategy_cycle.py` (§6) | `NULL_KEY_REFUSALS` — every governance key that ships null, its getter, its production refusal path, the exception an operator sees, and the consequence. Checked against `config/invariants.yaml` in both directions |
| `tests/test_strategy_cycle.py` (§7) | `CRITERION_EVIDENCE` — the six criteria parsed off `ROADMAP.md`, each bound to named tests, named production symbols, what is proven, and what is not |
| `tests/seeded_strategy.py` | `SchemaRoutedQuery` moved here from a test module, so there is one copy |

34 new tests. Suite **2,559 → 2,593** non-slow, 0 failing.

---

## The two cycles, and exactly what each is evidence about

This is the distinction 05-RESEARCH Open Question 3 asked for, and it is structural — two
tests, two inputs, two docstrings — not a note at the bottom of one.

| | Seeded mechanism cycle | Degraded-live cycle |
|---|---|---|
| research findings | **CONSTRUCTED** — hand-written in `tests/seeded_strategy.py` | **REAL** — one `deliver_digest` row |
| trend signals | constructed | **REAL** — 3 rows staged by `snapshot_trends` from the bodies captured live on 2026-09-04 |
| competitor / pattern / own-performance | constructed, present | **EMPTY, and each names its own skip** |
| model calls | scripted dictionaries | **LIVE** Sonnet + Haiku, production ceilings |
| state machine | production `create_run` → `resume_run` | production `create_run` → `resume_run` |
| exploration floor | **SUPPLIED, 0.20** | **SUPPLIED, 0.20** |
| channels | 1 | 1 |
| cost | $0.00 | **$1.6285** and **$1.3047** |

**A healthy-live cycle is not proven by either, or by anything else in this repository.**
`CRITERION_EVIDENCE[1].not_proven` says so in the same structure that records the proofs,
so the gap is read alongside them.

---

## The degraded-live cycle: measured cost, both runs

Read off `cost_ledger` after reconciliation. **Measurements of two runs on 2026-09-06** —
not constants, and nothing in the codebase reads them as one. 05-01 measured the same call
varying nearly 3× between runs minutes apart, and these two runs are 25% apart on the total.

| Call | Run 1 | Run 2 |
|---|---|---|
| cmo (session, Sonnet) | $0.2855 | $0.2444 |
| smm asset | $0.1614 | $0.1730 |
| smm channel | $0.2671 | $0.2031 |
| copywriter critique | $0.1879 | $0.1308 |
| art_director critique | $0.0684 | $0.0586 |
| video_producer critique | $0.0342 | $0.0481 |
| growth_analytics critique | $0.2301 | $0.1499 |
| community_manager critique | $0.0331 | $0.0349 |
| copywriter tactic | $0.2024 | $0.1241 |
| art_director tactic | $0.0830 | $0.0597 |
| video_producer tactic | $0.0384 | $0.0388 |
| community_manager tactic | $0.0370 | $0.0393 |
| **12-call cascade** | **$1.6285** | **$1.3047** |
| calls the SDK did not price | **0** | **0** |

**Phase 5's total live spend across all five plans: $0.8387 (05-01, two runs) + $2.9332
(here, two runs) = $3.7719.** 05-02, 05-03 and 05-04 spent $0.00.

Three things this measures that were not known before.

**A 12-call cascade costs about $1.30–$1.63.** 05-04's formula gave the call COUNT and
said explicitly that it did not say what a run costs; this is the first measurement of a
full-breadth run. At two channels the formula gives 17 calls, so ~$1.9–$2.3 on the same
per-call distribution — **an extrapolation, written as one.**

**Per-call cost tracks the prompt, and the spread is wide.** The CMO session and the two
SMM calls are $0.16–$0.29; the Haiku critiques and tactics run $0.033–$0.083. The two
Sonnet specialists that see the most text — copywriter and growth_analytics — sit between
at $0.12–$0.23. 05-01's "$0.10–$0.29 for a bounded Sonnet call" holds; the Haiku figures
are **new**, and they are the first Haiku-through-this-SDK measurements this project has
outside 04-06's single tagging call.

**Every call was priced.** Zero `strategy.model_cost_unmeasured` events across 24 live
calls, so no reservation stood at its ceiling and the reconciliation path had nothing to
record as an absence. That is a fact about these runs, not a claim that the absence path
is unreachable — 05-01 reached it.

---

## The finding: the critique blocked both live runs, and it was right

**Never once on a scripted run. Both times on real input.** The five critics review only
their own domain's slice, and on live output they found internal inconsistencies that no
scripted verdict payload could have surfaced.

**Run 1 — Growth & Analytics alone dissented,** with three conflicts. Two are worth
recording verbatim in substance:

- The draft's hypothesis compared `composite_score` computed **this cycle** (with
  competitor-relative input missing, because the scrape did not run) against a baseline
  "scored prior to this data-gap cycle" — computed under the full formula. Growth's
  objection: *"Comparing the same KPI name across two different formula bases makes the
  threshold check unreadable: a delta could reflect the missing input, not a strategy
  effect."* **The critic caught the degradation itself** — the exact hazard
  04-VERIFICATION named, found in a live draft rather than in a design review.
- The draft asserted `maturation_window_days.facebook = 3` with no source. Growth:
  *"the invariant this field implements (REQ-004) fixes only tiktok=10 and instagram=3.
  The facebook value looks inferred by platform-family analogy ... which under this
  project's evidence-discipline rule should be tagged as an `[M]` prior ... rather than
  presented as a fixed invariant-equivalent number alongside the two sourced values."*
  **A live model tried to launder an inference into an invariant, and a live critic
  caught it by name.** It never reached a row: the round blocked and every level stayed
  `draft`.

**Run 2 — three critics dissented** (copywriter, art_director, growth_analytics):

- **art_director:** `min_exploration_variant_posts_per_week: 1` is a fixed minimum that
  contradicts REQ-012's *percentage* floor — *"e.g., 50 posts/week needs 7.5–12.5
  exploratory posts, not 1"*. A governance constant that would have silently under-served
  the quota at any real volume.
- **growth_analytics:** a 30-day evaluation window at 6 posts/week yields ~26 posts, but
  Instagram's 3-day maturation window means the last ~2–3 cannot be scored by day 30,
  dropping effective n below the draft's own `min_observations_before_strategy_change`.
  And the exploration-slot cohort at 20% of ~26 posts is ~5 observations — *"it cannot
  accumulate enough exploration-slot observations within its own evaluation window to
  clear the evidence threshold, so it cannot actually be adjudicated when the window
  closes."* **A REQ-004/REQ-005 interaction nobody had written down**, found by running.
- **copywriter:** `ai_disclosure_caption_required: true` and
  `disclosure_placement: "first_line_or_visible_overlay"` are mutually satisfiable in
  ways that contradict each other — a REQ-002-adjacent ambiguity in a draft's own
  constraints.

**What this does and does not establish.** It establishes that the rubric critique is a
control that ACTS: `enforced` is true, a blocked round leaves every level `draft`, the
conflicts are persisted, and the tactics and calendar still run. It does **not** establish
that a live cascade can produce an activatable strategy — **on today's degraded input it
has not done so once.** Whether that is the input's fault or the CMO charter's is an
operator judgment, and it is recorded here rather than resolved by loosening anything.

**The test does not demand approval,** deliberately. It asserts the consequence follows
the verdict in either direction; the blocked branch is the one that executed.

### REQ-011 cleared the live gate first try, both runs

Every level came back with at least one hypothesis, every `target_kpi` inside the closed
vocabulary, every threshold in `[0, 1]`, every window in `[1, 180]`. No schema failure, no
dead letter, on either run. The plan asked for a verbatim record if the live model failed
the gate; it did not.

---

## Mutation verification — five run, five reverted, one survivor closed

| # | Mutation | Result |
|---|---|---|
| a | one slot's `_insert_content_attributes` skipped deep in `build_week_calendar` | **RED — 3**, primary being `content items with no attributes row: [4]` |
| b | `STAGE_CRITIQUE` removed from `STAGE_NAMES` | **RED — 7, and not one on the verdicts assertion.** See below |
| c | exploration flags flipped `true` on six items after `build_week_calendar` returned | **RED** on the DB-vs-recorded cross-check (`assert 6 == 2`) |
| c2 | same COUNT, clustered on the first slots | **RED** on the even-spread assertion (`assert {0, 1} == {0, 5}`) |
| b′ | mutation b re-applied against the new direct test | **RED on its own primary assertion** |

### Mutation b, recorded verbatim: seven red tests that never named the fault

Removing the critique stage from `STAGE_NAMES` turned seven tests in this file red. **Every
single failure was `assert 'failed' == 'completed'`** — the run status. Not one was the
five-verdicts assertion the mutation was aimed at.

The cause is the positional script. With the critique stage gone, the five scripted
`CritiqueVerdict` answers slide forward into the four tactic calls, which refuse them as
`TacticOutput`s, so the run dead-letters at `strategy_tactics`. The suite noticed the
mutation without **naming** it — 05-04's K/K2 shape exactly, and it would have stayed
green under a longer script.

Closed the same way 05-04 closed K2: **a new direct test, not a reshaped assertion.**
`test_the_critique_round_is_a_stage_the_pipeline_cannot_quietly_drop` drives the run with
`SchemaRoutedQuery`, which answers by what was ASKED. Under it the mutated pipeline
**completes** — writing strategies, tactics and a full calendar with no critique round at
all — so the missing stage is the only thing left that can fail. Re-applied: RED on
`assert 'strategy_critique' in ['strategy_cascade', 'strategy_tactics', 'strategy_calendar']`,
with the message naming the cost: five specialist reviews and the activation gate skipped,
and nothing else noticing.

`SchemaRoutedQuery` was **moved** into `tests/seeded_strategy.py` rather than copied, and
its docstring now carries both measured instances of the failure it exists to prevent.

### Why c and c2 are two mutations

c forges the exploration SHARE (six of ten explore instead of two) and dies on the
cross-check between the database and what the calendar stage recorded at completion time.
c2 keeps the count and moves WHICH slots explore, clustering them on the first days — a
forgery a count check cannot see. It dies on the assertion that the exploring indices are
exactly `exploration_slot_indices(slots, exploration_slots)`, i.e. spread evenly. Without
c2, the even-spread assertion would have been decoration.

---

## The criterion cross-check map

`CRITERION_EVIDENCE` in `tests/test_strategy_cycle.py`. One place `/gsd:verify-work` reads
to find where each criterion is proven — and, equally, what each proof does not cover.

| # | Criterion (abridged) | Proven | **NOT proven** |
|---|---|---|---|
| 1 | A cycle completes research → portfolio → asset → channel → domain → populated calendar | MECHANISM on constructed inputs; LIVE on constructed inputs (05-01); **DEGRADED-LIVE** on real sparse input | **A cycle on HEALTHY real research.** Phase 4 cannot produce one |
| 2 | A narrative-only strategy fails schema validation, not review | Three separate claims tested apart: cannot be constructed, cannot be obtained unvalidated, holds in the live path. **Fully met** | Nothing outstanding |
| 3 | The week's calendar is 15–25% `is_exploration`, and the quota holds under a confident bandit | The quota is fixed before confidence is consulted (proven by a pure-reorder mutation with byte-identical output), and the share lands in band | **REQ-012 IN FORCE.** `exploration_floor` is null; every proof supplies 0.20 as a test argument |
| 4 | Every content item has `content_attributes` before publish; publish refused without one | Both halves: the producer writes the row in the item's own transaction, the publish path refuses before any connector. **Fully met** | No cascade-planned item has yet been published |
| 5 | Pairwise attribute correlation across a quarter below the defined ceiling | An aligned quarter measures 0.03–0.07 worst-pair; a collapsed one measures 1.0 and the audit names the pair; the audit refuses rather than defaulting | **THE CEILING ITSELF.** `pairwise_correlation_ceiling` is null; 0.3 is `[ASSUMED]` prose |
| 6 | Only Growth & Analytics writes `agent_scorecards` / `post_scores` | AST single-writer scan with demonstrated teeth, plus the row-keyed self-grading refusal, plus the same boundary in the roster. **Fully met** | Growth has no external grader |

The map is checked three ways, and each check exists because of a specific way a map goes
stale:

1. **Against `ROADMAP.md`**, parsed off disk. Criterion count and numbering must match, and
   each entry's keywords must still appear in the roadmap's own wording. A criterion added
   or reworded upstream turns the gate red instead of leaving a map that reads as complete.
2. **Against the test files**, by AST. Every named test function must exist and every named
   production symbol must import. Proved non-vacuous by
   `test_the_evidence_checker_reports_a_name_that_does_not_exist`.
3. **Against `config/invariants.yaml`.** A criterion gated on a null key must name the key
   **and the key must still be null.** The second half is the part that matters: when an
   operator sets `exploration_floor`, this test goes red and somebody has to re-read a
   caveat that has just become false. A caveat that outlives its gap understates what the
   system can do, which is the same disease as overstating it.

---

## The null-key refusal inventory

Four keys in `config/invariants.yaml` ship `null`. Each refuses on the production path and
each refusal names the key.

| Key | Getter raises | Production path | Operator sees | Consequence | Owner |
|---|---|---|---|---|---|
| `higgsfield_credit_reserve_floor` | `InvariantNotSet` | `db.spend_guard.check_credit_floor` | `CreditFloorNotConfigured` | No generation stage may launch | Phase 3 |
| `competitor_median_min_n` | `InvariantNotSet` | `research.scoring.compute_outlier_scores` | `ScoringConfigNotSet` | **No competitor findings can be produced. This is why the live cycle above is degraded and not merely sparse** | Phase 4 |
| `exploration_floor` | `InvariantNotSet` | `orchestrator.stages.strategy_stage.resolve_exploration_floor` | `InvariantNotSet` | The calendar stage fails closed and no week is planned. **REQ-012 is built and proven under a supplied floor; it is not in force** | **Phase 5** |
| `pairwise_correlation_ceiling` | `CorrelationCeilingNotConfigured` | `strategy.correlation.audit_calendar_correlation` | `CorrelationCeilingNotConfigured` | The REQ-021 audit refuses rather than judging against a default. **Criterion 5's "defined ceiling" is defined nowhere** | **Phase 5** |

`test_the_inventory_lists_exactly_the_keys_that_are_null_on_disk` derives the set from the
file, so a fifth null key added by a later phase with no refusal recorded turns this red —
and so does an operator finally setting one.

`getter_raises` and `surfaces_as` are separate columns because they usually differ. Two of
the four getters raise the base `InvariantNotSet` and the production path wraps it, so an
inventory recording only one name would send an operator grepping for a string that appears
in neither the dead letter nor the code.

### Operator actions outstanding, in the order they unblock things

1. **`exploration_floor`** — a number in 0.15–0.25. Until then the calendar stage cannot
   run unattended and no calendar has ever been built on the invariant path.
2. **`pairwise_correlation_ceiling`** — a number. This one is a real judgment, not a
   transcription: today's aligned design measures 0.03–0.07, but a 13-week window that
   straddles a design-cycle boundary measures **0.244** (05-02), which clears 0.3 with
   little room. Whatever number is chosen is a statement about tolerated attribute drift,
   and 0.3 is a textbook convention this project has never adopted.
3. **`competitor_median_min_n`** + a residential proxy + a reachable REQ-017 canary —
   Phase 4's tail. These three together are what stands between the degraded-live cycle
   above and a healthy one.
4. **`strategy_trigger_enabled`** — still `false`. The cascade ships dark, and it is the
   one recurring job that writes *governance* rather than data.

---

## What this plan explicitly does NOT close

Recorded here so the phase gate cannot be read as more than it is.

- **REQ-005 remains bounded, not implemented.** 05-04 deliberately reverted a
  `requirements mark-complete` tick and this plan does not restore it. Activation respects
  REQ-005's boundary — it refuses to replace an active strategy and defers to the gated
  path by name — but the evidence threshold itself needs 20–30 matured observations that do
  not exist.
- **`REQUIREMENTS.md` is unchanged by this plan, and that is a decision.** The plan's
  frontmatter lists `requirements: [REQ-007, REQ-011, REQ-012, REQ-021]`. REQ-007 and
  REQ-011 were already `[x]` from 05-03 and 05-01. **REQ-012 and REQ-021 were NOT ticked**
  and `requirements mark-complete` was not run for them: both are recorded as **Partial**
  in the traceability table for exactly the reason that still holds — `exploration_floor`
  and `pairwise_correlation_ceiling` are null, so REQ-012 is proven under a supplied floor
  rather than in force, and REQ-021's decorrelation half has no ceiling to be below.
  Ticking either would launder "we proved the mechanism" into "the rule is operating",
  which is 05-04's REQ-005 lesson in a different costume. The existing Partial entries
  already say what this plan would add.
- **REQ-012 is proven, not in force** (`exploration_floor` null).
- **Criterion 5's ceiling does not exist** (`pairwise_correlation_ceiling` null).
- **A healthy-live cycle is ungated on code and gated on operator unblocks.**
- **The live cascade has never produced an activatable strategy.** Two runs, two blocked
  rounds. The mechanism is proven; the outcome is not.
- **`unclaimed_constraint_keys`** is printed by the live test as of the final commit, but
  **neither of the two runs recorded above has a figure for it** — the print was added
  after both. A future run captures it; this one does not, and the absence is recorded
  rather than filled in.

## Deviations from Plan

### 1. [Design] `SchemaRoutedQuery` moved into `tests/seeded_strategy.py`

The plan permitted extending `tests/seeded_strategy.py` "only if the quarter-scale seed
needs helpers". It did not; this is a different reason. Mutation b's survivor could only be
closed with a schema-routed transport, 05-04 had already built one inside
`tests/test_strategy_stage_full.py`, and the alternatives were a second copy (which would
drift from the payload builders it is made of) or a gate file importing from another test
module. Moved, with both reasons in one docstring. `test_strategy_stage_full.py`'s 36 tests
pass untouched.

### 2. [Design] One channel in the live leg, not two

The plan's precondition budgeted "the 05-04 call-count constant", which at two channels is
17 calls. Run at one channel (12 calls). The fan-out is proven mechanically at 1, 2 and 3
channels; the live question is whether real models clear REQ-011 and produce coherent
constraints on sparse input, and one channel answers it for two thirds of the money.
Recorded as a choice.

### 3. [Design] The production budget ceilings were not lowered

The plan said "cap every call's `max_budget_usd` from the 05-01 measured figures with
headroom". The production ceilings already are exactly that — `$0.60` derived in
`strategy/cascade.py` from the highest measured single call ($0.29) times the observed ~3×
variance, with `test_..._the_derived_ceiling` asserting the relationship rather than the
number. Re-deriving a smaller one here would have been inventing a figure, and 05-01 run 1
measured what that costs.

### 4. [Design] The live test asserts the consequence, not the verdict

The plan's behaviour line reads "the cycle completed honestly ... drafts produced". Both
live runs blocked at the critique, which is a legitimate cycle outcome (05-04's
`CritiqueBlocked` is a record, not an exception) and produced exactly that: drafts,
tactics, a full calendar, conflicts persisted. Rather than pin `approved is True` — which
would assert the models are agreeable — the test asserts activation obeys the round in
either direction, and the blocked branch is the one that ran.

### 5. [Scope] "activation refused for want of evidence" was not re-run live

The plan's behaviour list includes "activation refused for want of evidence where none was
supplied". In the degraded-live cycle evidence IS supplied — the digest finding id — so
that path is not reachable there. It is proven in
`tests/test_strategy_stage_full.py::test_activation_with_no_evidence_is_refused_and_the_cycle_still_completes`
and cited from the criterion map rather than paid for again with live calls.

### 6. [Process] TDD gates do not apply to a test-only plan

Both tasks carry `tdd="true"` and both `<files>` lists contain only test files. Under the
Behaviour-Adding Task predicate (tdd + `<behavior>` + non-test source files) neither task is
behaviour-adding, so the RED/GREEN commit gate is not applicable — the artefact IS the test
battery. The equivalent proof is the mutation verification above: five mutations run against
the new tests, each demonstrated red, each reverted.

## Known Stubs

None introduced. This plan adds no production surface; `strategy/`, `agents/`,
`learning/`, `publish/` and `orchestrator/` are untouched by the four commits.

The stubs and gaps this plan **records** rather than creates are in "What this plan
explicitly does NOT close" above and in `CRITERION_EVIDENCE`'s `not_proven` fields, which
is the machine-checked copy.

## Threat Flags

None. The plan's three threats each have a test:

- **T-05-19** (constructed inputs laundered into live claims) — two separate tests with two
  separate inputs, CONSTRUCTED stated in the module docstring, both test docstrings and
  `tests/seeded_strategy.py`; plus `CRITERION_EVIDENCE[1].not_proven` naming the healthy-live
  gap in a field that cannot be defaulted away.
- **T-05-20** (live budget runaway) — the ledger-count assertion against
  `expected_model_calls(1)`, and the ceilings left at their derived values. Two runs, 24
  calls, no refusal.
- **T-05-21** (cost estimated but reported as measured) — every figure above is read from
  `cost_ledger` after reconciliation, the unpriced-call count is reported separately, and
  the one extrapolation in this document (two channels at ~$1.9–$2.3) is labelled as one.

## Verification

| Check | Result |
|---|---|
| `tests/test_strategy_cycle.py` | 34 non-slow + 1 live passing |
| `tests/test_strategy_stage_full.py` | 36 passing (unchanged after the move) |
| Chunk 1 (`test_[a-f]*`) | **917** passing |
| Chunk 2 (`test_[g-q]*`) | **737** passing |
| Chunk 3 (`test_[r-z]*`) | **939** passing (was 905) |
| **Non-slow total** | **2,593 passing, 0 failing** (baseline 2,559) |
| Degraded-live cycle | green twice, **$1.6285** and **$1.3047** measured |

## Self-Check: PASSED

`tests/test_strategy_cycle.py` (created), `tests/seeded_strategy.py` and
`tests/test_strategy_stage_full.py` (modified) all present on disk. All four commits
present in `git log`: `3190bda` (task 1), `91d1311` (the inventory), `6f5426e` (the live
leg), `3412103` (the consequence assertion). `git diff --name-only c43aca4 HEAD` lists
exactly those three test files and nothing else — the "no production surface" claim above
is checked, not asserted. `exploration_floor` and `pairwise_correlation_ceiling` confirmed
still `null` in `config/invariants.yaml`; `REQUIREMENTS.md` unchanged, REQ-005 still
unticked.
