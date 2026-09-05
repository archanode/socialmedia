---
phase: 05-agent-team-and-strategy-cascade
plan: 02
subsystem: strategy
tags: [req-012, req-021, exploration-quota, fractional-factorial, cramers-v, fail-closed, mutation-testing, construction-order]
status: complete

requires:
  - phase: 05-agent-team-and-strategy-cascade
    plan: 01
    provides: "strategy/allocator.py allocate_exploration_slots + exploration_slot_indices + build_week_calendar's one-transaction writer; agents/hypotheses.py ChannelVocabulary; tests/seeded_strategy.py"
  - phase: 02-publish-path
    provides: "db/migrations/002_full_schema.sql content_items / content_attributes"
  - phase: 01-foundation
    provides: "config/settings.py InvariantNotSet and the fail-closed getter shape (get_competitor_median_min_n)"
provides:
  - "strategy/allocator.py: assign_attribute_combinations -- a pairwise-balanced greedy design replacing 05-01's correlated round-robin, plus design_week_index / design_cycle_window"
  - "the Phase 6 bandit SEAM, narrowed by construction: it places combinations, it cannot resize the quota or perturb the design"
  - "strategy/correlation.py: cramers_v, contingency_table, audit_calendar_correlation over the 15 categorical pairs, returning per-pair evidence"
  - "config/invariants.yaml pairwise_correlation_ceiling: null + config/settings.py get_pairwise_correlation_ceiling + CorrelationCeilingNotConfigured"
affects: [05-03, 05-04, 05-05, 06-learning-loop]

actuals:
  tokens: 61000
  tasks: 2
  commits: 4

tech-stack:
  added: []
  patterns:
    - "a construction-ORDER invariant proven by a recording stub, with a pure-reorder mutation (identical output) as the proof that the numeric assertion alone is insufficient"
    - "a bandit seam whose influence is a PERMUTATION of an already-built design, so a learned signal cannot move a statistical guarantee"
    - "asserting a property's SCOPE in both directions -- the quarter is decorrelated AND one week is not -- so the caveat cannot silently go stale"
    - "a named InvariantNotSet subclass, so a caller can distinguish which invariant is unset without matching message text"
    - "an AST literal-scan narrowed by an allowlist of the statistic's DEFINITIONAL bounds, with the narrowing proved non-vacuous against four plausible thresholds"

key-files:
  created:
    - strategy/correlation.py
    - tests/test_calendar_allocator.py
    - tests/test_correlation_audit.py
  modified:
    - strategy/allocator.py
    - config/invariants.yaml
    - config/settings.py
    - orchestrator/stages/strategy_stage.py
    - tests/test_strategy_cascade.py

key-decisions:
  - "The bandit's influence is a PERMUTATION of the week's designed combinations, not a choice among new ones. It picks which designed combination sits in an exploration slot; it cannot introduce a combination the design did not produce. That is what keeps the quarter's decorrelation guarantee true no matter what Phase 6 learns -- a permutation leaves every contingency table identical"
  - "The design cycle is 13 weeks and the audit window is a quarter, deliberately the same number. A balance cycle longer than the audit window would be audited mid-cycle, i.e. at its least balanced"
  - "The balance counters reset at each cycle boundary while the tie-break rotation uses the ABSOLUTE slot index, so consecutive quarters are different designs rather than the same 13 weeks replayed. Template convergence (T-05-09) is an Instagram-originality compliance concern, not only a statistical one"
  - "A rolling trailing-13-week design was built and MEASURED as a fix for the straddling-window weakness, and rejected: 0.66 worst pair against the block design's 0.24. Each week then optimises against a history the next week does not share, so the weeks stop composing into a design"
  - "cramers_v counts USED rows and columns, not declared ones. A 3x3 table whose observations all landed in one row is a one-row table; treating it as 3x3 gives a finite denominator and a confident 0.0 for the strongest confound there is"
  - "CorrelationAudit.passed is False when any pair is UNMEASURABLE, not only when one is over the ceiling. A pass is a positive claim that all 15 pairs were checked; offenders and unmeasurable stay separate fields so the two failures remain distinguishable"
  - "CorrelationCeilingNotConfigured lives in config/settings.py beside the reader that raises it (config cannot import strategy) and is re-exported by strategy.correlation"

metrics:
  duration: "~4h"
  completed: 2026-09-06
  suite_before: 2267
  suite_after: 2397
  new_tests: 130
  live_cost_usd: 0.00
---

# Phase 5 Plan 02: Exploration quota and correlation audit Summary

The exploration quota is now fixed before the word "confidence" is spoken — proven by a mutation
that changed the order and *nothing else*, and went red anyway — and the calendar's attribute
design is decorrelated to 0.03–0.07 Cramér's V over a quarter, judged against a ceiling this
project has never defined and which therefore ships null and refuses.

## What was built

| Artefact | What it does |
|---|---|
| `strategy/allocator.py` (rewritten half) | `assign_attribute_combinations` — a pairwise-balanced greedy design over the six categorical `content_attributes` columns, replayed per 13-week cycle. Plus `design_week_index` (cycle position from the date, not from stored state) and `design_cycle_window` (so an audit can align) |
| the bandit seam | An optional callable. It ranks; the ranking decides *which designed combination* occupies an exploration slot. It cannot resize the quota and cannot introduce a combination outside the design |
| `strategy/correlation.py` | Hand-rolled Cramér's V with the formula, its source and its caveats in the docstring; `contingency_table` with refusing lookups; `audit_calendar_correlation` over all 15 pairs in an explicit half-open window, returning per-pair evidence |
| `config/invariants.yaml` | `pairwise_correlation_ceiling: null`, with the operator-facing comment block copied from `competitor_median_min_n`'s structure |
| `config/settings.py` | `get_pairwise_correlation_ceiling` and `CorrelationCeilingNotConfigured(InvariantNotSet)` |

130 new tests. Suite 2,267 → 2,397 non-slow, 0 failing.

## Criterion 3: the quota is an ORDER property, and the order is what was tested

REQ-012's substance is that the floor must survive a bandit driven to high confidence. The
numeric band alone cannot establish that — an allocator that consulted confidence first and then
computed a count that happened to land in band would pass every count assertion in the file.

So the proof is a **call-order-recording stub**. `allocate_exploration_slots` is wrapped to record
`"quota"`; the bandit records `"bandit"`; the test asserts `events[0] == "quota"`, asserts the
bandit was actually reached (a test that never reaches it proves nothing), and asserts the count.

**Mutation a2 is the one that matters.** Computing the *same* count, unchanged, after the bandit
had been consulted — a pure reorder with byte-identical output — turned five tests red **on the
order assertion only**. Every numeric assertion in the file stayed green, which is exactly the
coincidence the brief said must still fail.

A second, structural half backs it up: `assign_attribute_combinations` — the only function the
bandit is visible to — takes no floor, and its source contains neither `allocate_exploration_slots`
nor `get_exploration_floor`. There is no code path from confidence to slot count at all. That
assertion stayed green under both order mutations, and honestly so: it is a claim about a
different function.

## Criterion 5: a real audit, a real negative, and a ceiling that does not exist

**The ceiling is defined nowhere.** Verified again this session against REQUIREMENTS.md's REQ-021
text, the roadmap's Phase 5 section, and `config/invariants.yaml`. It ships `null`, the getter
raises `CorrelationCeilingNotConfigured`, and 0.3 appears in this repository in exactly two
places: the invariants comment (labelled `[ASSUMED]`, Assumption A1) and as an explicit test
argument. `test_the_only_place_zero_point_three_appears_is_prose` walks every AST float constant
in `strategy/` to keep it that way.

**Measured decorrelation** (this session, 2026-09-06, on the seeded vocabulary — 3/3/2/2/2/3
levels — worst of 15 pairs):

| Window | 4 posts/wk | 10 posts/wk | 21 posts/wk |
|---|---|---|---|
| Aligned quarter (13 wk from a cycle boundary) | **0.072** | **0.033** | **0.027** |
| Straddling quarter (starts mid-cycle) | **0.244** | 0.086 | 0.045 |
| **One week** | — | **0.775** | — |

Three things follow, and the second is the finding of this plan.

1. **The one-week figure is asserted, not just documented.** `test_one_week_is_NOT_decorrelated_and_the_module_says_so` requires the worst weekly pair to be *above* 0.10 and pins the word "quarter-scope" in the module docstring. A change that made a single week look orthogonal would announce itself rather than quietly invalidating the caveat.

2. **A straddling 13-week window at four posts a week reaches 0.244.** Under the 0.3 that 05-RESEARCH proposes — but the margin is mostly luck, and it is the only place today's design comes near any plausible operator ceiling. Cause: the balance counters reset at the cycle boundary, so a straddled window sees two truncated designs instead of one complete one. `design_cycle_window` was added so a caller can align, and the figure is pinned in a test with an explicit note that it is a measurement, not a target.

3. **A rolling trailing-13-week variant was tried as a fix and is worse: 0.66 at four posts a week.** Built and measured before being rejected, not reasoned away. Each week then optimises against a history the next week does not share, so the weeks stop composing into a design at all. Recorded in the allocator docstring so nobody re-proposes it.

**The negative half.** `test_a_collapsed_calendar_fails_the_same_audit_and_names_the_pair` writes a
quarter with `hook_type` pinned to `time_block` — Brief §A5's own example — and asserts the audit
reports that pair at V = 1.0, names it in `describe()`, and leaves the other 14 pairs below the
ceiling. The audit localises the confound rather than condemning the calendar. The collapsed rows
are written by hand rather than by breaking the allocator, so the negative case cannot pass because
of a mutation somebody left behind — and their SHAPE was checked against the real writer: same six
columns, same vocabulary, one item per slot, every attributes row present.

## Mutation verification: six mutations, one survivor, recorded in full

### Task 1 — the allocator

| # | Mutation | Result |
|---|---|---|
| a | Count computed AFTER the bandit and gated on confidence | RED — 5 tests, on the ORDER assertion |
| a2 | **Pure reorder: the SAME count, computed after the bandit** | **RED — 5 tests, on the order assertion ONLY** |
| b | Rotation collapsed: `time_block` pinned to the chosen `hook_type` | RED — 7 tests (`question only ever landed in {'morning'}`, plus every quarter measurement at V = 1.0) |
| c | Degraded-bandit path drops the exploration slots | RED — all 4 refusal shapes (raises / None / string / nan) |

### Task 2 — the audit

| # | Mutation | Result |
|---|---|---|
| a | The null ceiling path returns a permissive `0.3` | RED — 6 tests |
| b | **Column index looked up in the ROW attribute's level list** | **PARTIAL SURVIVOR — see below** |
| b' | Soft-failing mis-key: `index.get(value, 0)` | RED — 8 tests, incl. the refusal test on its primary assertion |
| c | The audit keeps its verdict and discards the per-pair evidence | RED — 4 tests, incl. a **green** audit for a fully confounded calendar |

### Survivor b, verbatim, and why the plan's prediction about it was wrong

The plan specified the mis-keyed tally in place of a transpose, on the reasoning that a transpose
is invariant under Cramér's V while a mis-key "scrambles the JOINT distribution while leaving n
intact, shifting chi-squared … so the worked-example test (V pinned to 6 places) and the
perfectly-associated-table test both go red."

**Both of those tests stayed green.** Replacing

```python
counts[row_index[row_value]][column_index[column_value]] += 1
```

with `row_index[column_value]` left
`test_the_worked_example_matches_the_hand_computed_value_to_six_places` passing, because that
example's two axes share the vocabulary `("lo", "hi")` **in the same order**, so the mis-key
resolves to an identical index. And
`test_a_perfectly_associated_table_measures_one` built its table directly, bypassing the tally
entirely — it could not have been affected at all.

The general fact underneath, and it is the useful part: **Cramér's V is invariant under every
injective re-indexing, not merely under transposition.** χ² and `min(r, c)` both survive any
relabelling of the axes. So a mis-key that *resolves* is a permutation and V does not move; the
only mis-keys the statistic can see are the ones that crash. The plan's own argument against the
transpose applies, unchanged, to its replacement.

The six tests that did go red all did so by `KeyError` — a crash, which any mutation to that line
would have produced. So the tally's correctness was never actually under test.

**Closed by three new direct tests**, asserting on the **counts matrix** — the evidence V discards:

* `test_each_axis_is_indexed_by_its_OWN_level_list` — the two axes share a vocabulary in
  *different* orders, the exact configuration where a resolving mis-key mis-places. Expected
  `((20, 10), (40, 30))`; the mutant produces `((10, 20), (30, 40))`. The same test also asserts
  V is *unchanged* between the two orderings, pinning the invariance that makes the counts
  assertion necessary.
* `test_every_cell_of_a_three_by_two_tally_lands_where_it_belongs` — an asymmetric table, cell by
  cell.
* `test_a_perfect_association_built_from_pairs_measures_one` — perfect association *through* the
  tally rather than from a hand-built table.

Mutation b was re-applied; the first goes red on its primary assertion with the predicted
mis-placement. No existing assertion was reshaped.

**Mutation b' is the one that would actually have shipped.** A hand-rolled builder using
`index.get(value, 0)` folds unknown levels into column 0 — n intact, joint distribution scrambled,
nothing raised, no symptom anywhere. It is caught by
`test_an_attribute_value_outside_the_declared_vocabulary_is_refused_not_bucketed`, which is why
the lookups refuse rather than default.

## Deviations from Plan

**1. [Rule 1 — Bug] The AST literal-scan flagged its own bounds check**

- **Found during:** Task 2, first run of `test_no_strategy_module_compares_a_correlation_against_a_bare_number`
- **Issue:** The scan flagged `0.0 < resolved_ceiling <= 1.0` in `strategy/correlation.py` — the
  range validation on a *caller-supplied* ceiling. Exactly the "flag the prose, delete the
  explanation" trap `agents/options.py` warns about and 05-01's deviation 6 hit.
- **Fix:** Narrowed by an allowlist, `STATISTIC_BOUNDS = (0, 1)` — Cramér's V's *definitional*
  bounds, not a chosen threshold. Any other number is a threshold somebody picked.
- **Guarded against becoming a no-op** by `test_the_literal_scanner_catches_a_real_hardcoded_ceiling`,
  parametrised over 0.3 / 0.15 / 0.5 / 0.99 in all three comparison shapes, plus
  `test_the_literal_scanner_does_not_flag_a_settings_read_or_a_range_check`.
- **Commit:** 8be6ad4

**2. [Design] The bandit permutes; it does not select**

The plan's behaviour block said exploration slots "draw combinations the bandit ranks LEAST
confident" and exploit slots "draw from the strategy's tactic-derived combinations". No
tactic-derived combination set is plumbed anywhere today — the strategy's contribution to the
calendar *is* the vocabulary, which comes down the cascade and which the design draws from. So
exploit slots take their designed combination, and the bandit's influence is confined to
permuting the week's own multiset.

This is stricter than the plan asked for and it buys the guarantee: a permutation cannot change a
contingency table, so no amount of Phase 6 learning can move the quarter's Cramér's V. Asserted by
`test_a_confident_bandit_moves_which_combination_explores_not_how_many`, which checks that ranked
and unranked weeks are permutations of each other.

**3. [Design] `week_index` and `design_cycle_window` added to the allocator's surface**

The plan's signature was `assign_attribute_combinations(vocabulary, slots, week_index, bandit)`.
Two additions: `design_week_index(week_start)` derives the cycle position from the date rather
than a stored counter (a crash-resumed run must not restart the design), and
`design_cycle_window` exists because of the straddling measurement above. `build_week_calendar`
defaults `week_index` from `week_start`, so `orchestrator/stages/strategy_stage.py` needed only a
new `design_week_index` field in its stage output.

**4. [Design] `chi_squared` is a separate exported function**

Split out so the worked-example test can pin the intermediate (χ² = 50/63 exactly) as well as the
result. A test that only checks V cannot say whether a discrepancy came from the statistic or
the normalisation.

## Two null invariants, and what they mean for the operator

Both are deliberate and both refuse. Neither is a stub.

| Key | State | What refuses | What it costs today |
|---|---|---|---|
| `exploration_floor` | `null` (05-01) | `strategy_stage.resolve_exploration_floor` → the calendar stage | REQ-012 is built and proven under an explicitly supplied floor, **not in force**. Every test in both new files supplies its own and says so |
| `pairwise_correlation_ceiling` | `null` (this plan) | `audit_calendar_correlation` with no explicit ceiling | REQ-021's audit is built and proven under an explicitly supplied ceiling, **not in force**. Nothing in the pipeline calls the audit yet |

**Operator item.** Writing a number in 0.15–0.25 to `exploration_floor` makes the calendar stage
runnable unattended. Writing a Cramér's V ceiling to `pairwise_correlation_ceiling` makes the
correlation audit runnable. For the second one, the research recommends 0.3 and labels it
`[ASSUMED]`; the measured context is in the table above — today's design sits at 0.03–0.07 on an
aligned quarter, so the number chosen is a statement about how much **drift** to tolerate, not
about whether the current design is acceptable. A 0.10 ceiling would pass today and catch a
straddled low-volume quarter; 0.3 would pass both.

## Known Stubs

| Stub | File | Why, and what resolves it |
|---|---|---|
| The correlation audit has no caller in the pipeline | `strategy/correlation.py` | By plan — this plan builds the measurement, not the stage that runs it. The ceiling is null so a caller today would only ever see a refusal. **05-04** owns wiring it into the cascade's stage output; Phase 6 owns acting on it |
| The bandit parameter has no production caller | `strategy/allocator.py` | By plan — **Phase 6** owns the bandit. The seam and its call-order guarantee are built and tested against a stub so the guarantee predates the thing it constrains |
| Entropy floor / novelty injection not built | `strategy/allocator.py` (docstring) | REQUIREMENTS.md's own dependency table routes REQ-012's entropy clause to **Phase 6**. Recorded as a boundary in the module docstring rather than silently omitted |

## Threat Flags

None. Each of the plan's four threats has a test:

| Threat | Test |
|---|---|
| T-05-06 (quota starved as confidence grows) | `test_the_quota_is_fixed_before_the_bandit_is_ever_consulted` + `test_the_assignment_function_itself_cannot_reach_the_floor`, mutation a2 |
| T-05-07 (an invented ceiling hardcoded as governance) | `test_no_strategy_module_compares_a_correlation_against_a_bare_number`, `test_the_only_place_zero_point_three_appears_is_prose`, mutation 2a |
| T-05-08 (a bare pass with no evidence) | `test_a_quarter_from_the_allocator_passes_under_an_explicit_ceiling` (per-pair values and n), the degenerate-table refusals, mutation 2c |
| T-05-09 (template convergence) | `test_the_design_repeats_no_earlier_than_its_cycle_and_differs_across_cycles`, `test_the_design_rotates_across_weeks_rather_than_repeating`, mutation 1b |

## Verification

| Check | Result |
|---|---|
| `tests/test_calendar_allocator.py` | 87 passing |
| `tests/test_correlation_audit.py` | 43 passing |
| `tests/test_strategy_cascade.py` | 52 non-slow passing (tracer green against the rewritten allocator) |
| Chunk 1 (`test_[a-f]*`) | 867 passing |
| Chunk 2 (`test_[g-q]*`) | 732 passing |
| Chunk 3 (`test_[r-z]*`) | 798 passing |
| **Non-slow total** | **2,397 passing, 0 failing** (baseline 2,267) |
| `grep -n "pairwise_correlation_ceiling" config/invariants.yaml config/settings.py` | key + getter both present |
| Live cost | **$0.00** — no model call in either task, and none may be added to the allocator |

## Self-Check: PASSED

All five created/modified artefacts present on disk; all three task commits present in `git log`
(5a7f7c6, 8be6ad4, 007bea0); `pairwise_correlation_ceiling` present as a null key at
`config/invariants.yaml:192` and as `get_pairwise_correlation_ceiling` at `config/settings.py:258`.
