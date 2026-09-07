---
phase: 06-learning-loop
plan: 04
subsystem: strategy
tags: [req-023, req-024, req-005, req-006, promotion, demotion, rollback, step-change, freeze, mutation-testing, constructed-data, fail-closed, cas]
status: complete

requires:
  - phase: 05-agent-team-and-strategy-cascade
    provides: "strategy/cascade.py activate_strategy -- the BOOTSTRAP door, its active_exists refusal, its CAS-with-rowcount discipline (UF-2) and the docstring naming the reinstatement path this plan builds"
  - phase: 06-learning-loop
    plan: 01
    provides: "migration 014's strategy_freezes table; config/settings.py get_step_change_freeze_cycles + FreezeWindowNotSet, get_step_change_sensitivity + StepChangeSensitivityNotSet, get_playbook_rule_threshold + PlaybookRuleThresholdNotSet; tests/test_playbook_writer.py's three-rule single-ACCESSOR scan; conftest's strategy_freezes truncation"
  - phase: 06-learning-loop
    plan: 02
    provides: "learning/evidence.py evidence_verdict -- the SINGLE threshold-consultation symbol -- plus OwnEvidence, own_evidence() and its construction token"
  - phase: 06-learning-loop
    plan: 03
    provides: "learning/posteriors.py credible_interval and PosteriorRecord; the lesson that a COUNT cannot see a ROUTE"
provides:
  - "strategy/promotion.py promote_challenger: the evidence-gated CHANGE door, challenger -> active with the incumbent superseded in one CAS'd transaction and parent_version_id chained"
  - "strategy/promotion.py demote_strategy: the mirror image, same two numbers, opposite side of the support bar"
  - "strategy/promotion.py rollback_strategy: two status flips and an event, provably free of any computation -- the writer strategies.status's unused 'rolled_back' has waited for since migration 002"
  - "strategy/promotion.py rollback_rate + RollbackRateUnmeasurable: REQ-023's health metric, typed-refusing on a missing denominator"
  - "learning/step_change.py detect_step_changes / record_freeze / active_freeze / StepChangeVerdict: REQ-024's rolling-median break detection, cross-asset classification and durable freeze state"
  - "tests/test_step_change.py StatementRecorder: a delegating connection that remembers every SQL string, reusable wherever a route needs asserting"
  - "tests/test_strategy_promotion.py LosesTheRace: a proxy that manufactures a lost CAS race deterministically"
affects: [06-05]

actuals:
  tokens: 62000
  tasks: 3
  commits: 5

tech-stack:
  added: []
  patterns:
    - "an evidence SEAM (`evidence_for: Callable[[ids], OwnEvidence]`) so 'which set decided' is a recordable ARGUMENT rather than an intention"
    - "two governance numbers consulted at ONE place each, with `adopting=True/False` selecting which side of the second one is required -- symmetry as a parameter rather than as two code paths"
    - "a compare-and-swap helper (`_swap`) shared by all four transitions, so three public functions add ONE writer of `strategies.status` between them"
    - "a freeze window COPIED ONTO THE ROW at detection time, so a later operator change cannot retroactively re-window a freeze already in force"
    - "a robust break statistic whose SPREAD reference is deliberately a different series from its LEVEL reference, because overlapping windows are autocorrelated"
    - "a single-writer scan matched on `UPDATE <table> SET <column>` rather than on a literal VALUE, so a parameterised write cannot slip past it"

key-files:
  created:
    - learning/step_change.py
    - strategy/promotion.py
    - tests/test_step_change.py
    - tests/test_strategy_promotion.py
  modified:
    - tests/test_strategy_stage_full.py

key-decisions:
  - "The evidence gate needed a SECOND number and it was missing. `evidence_verdict` is a credible-interval WIDTH rule, so it is blind to DIRECTION: 60 held-out posts that consistently failed give half-width 0.0235, identical to 60 that succeeded. The first draft would have adopted a change its own held-out data had just refuted. `get_playbook_rule_threshold` (REQ-006's ~80% line, null and fail-closed) is now the support half -- promote requires `posterior_prob >= bar`, demote requires `< bar`, SAME bar, opposite sides, which is what makes REQ-023's symmetry literal rather than rhetorical"
  - "The step-change baseline SPREAD is measured on DAILY values, not on the rolling medians. Taking it from the medians -- the obvious choice, and what shipped first -- gives a MAD of 2.99 against 31.91, because consecutive 30-day windows share 29 days and their MAD measures how far the window SLID. Ordinary noise then read as a 4.40-MAD break and froze a healthy channel. Measured, not reasoned"
  - "Promotion does NOT reuse `activate_strategy`, and this deviates from the orchestrator's brief. Reusing it would require weakening two refusals it makes by design -- `active_exists` and `not_a_draft` -- both of which a promotion has. The PLAN's own key_links forbids exactly that ('promotion NEVER weakens activate_strategy's active-exists refusal, it is the separate door with the evidence lock'). Instead the two doors PARTITION the space: promotion refuses with `no_incumbent` and names activate_strategy, so no input is correct for both"
  - "Contemporaneity for the cross-asset clause is membership of the SAME DETECTION RUN, not a tunable window. The check fires monthly, so everything one run finds broke inside one cycle; a correlation window would have been a second governance number nobody asked for"
  - "`evidence_refs` is NOT rewritten by promotion. It keeps meaning research-finding ids; the publications that decided the change go in the `strategy.promoted` event. Two id spaces in one column would make the provenance of a citation unanswerable afterwards"
  - "Rollback is deliberately UNGATED by both the evidence bar and the freeze. Requiring evidence to withdraw something is the asymmetry REQ-023 forbids pointed the other way; and a freeze must stop new attributions, not trap the system inside a change it already regrets"
  - "An asset- or portfolio-level strategy (`channel_id IS NULL`) is blocked by a freeze on ANY of its channels. The fail-open reading would have left REQ-024's freeze bypassable by editing the strategy one level up"

metrics:
  duration: "~5h"
  completed: 2026-09-07
  suite_before: 3052
  suite_after: 3113
  live_cost_usd: 0.00
---

# Phase 6 Plan 04: Promotion, demotion, rollback and the step-change freeze Summary

REQ-023's family exists and REQ-024's mechanism fires: an evidence-gated challenger replaces its
incumbent in one compare-and-swapped transaction, demotion is the literal mirror image across the
same two numbers, rollback is a proven pure data operation with its frequency reportable, and an
injected platform step-change freezes the right channel for the operator's window while leaving an
unbroken sibling alone.

**Every proof in this plan ran against CONSTRUCTED rows and CONSTRUCTED evidence.** `post_scores` 0,
`posteriors` 0, `metrics_timeseries` 0, `playbook` 0, `strategies` 0 in production (re-verified
2026-09-07). Both live runs of Phase 5's cascade were correctly blocked by the critique, so **no
strategy has ever been promoted by this system and no platform shift has ever been observed by it.**
Criterion 1's full sentence — a real strategy change from measured KPI data — is deferred and is
named as deferred below.

## What was built

| Artefact | What it does |
|---|---|
| `promote_challenger` | The evidence-gated CHANGE door. Six gates in a fixed order, then two CAS'd UPDATEs in one transaction: incumbent → `superseded`, challenger → `active` with `parent_version_id` chained to the row it replaced |
| `demote_strategy` | The mirror image. Same precision target, same support bar, opposite side of it. Active → `superseded`, parent → `active` |
| `rollback_strategy` | Two status flips and an event. Computes nothing, reads no belief table, and the module imports neither `statistics` nor `math` so there is nothing in scope to compute with |
| `rollback_rate` | Rollbacks over promotions in a window, from `events`. `RollbackRateUnmeasurable` on zero promotions — never a confident `0.0` |
| `detect_step_changes` | Per-channel 30-day rolling median, robust break detection against the operator's multiplier, sustained-departure dating, cross-asset classification |
| `record_freeze` / `active_freeze` | The one writer and the one reader of `strategy_freezes`. `released_at IS NULL` is the predicate; expiry is calendar months from `detected_at` |

## The finding that changed the design: sufficiency is not support

`learning/evidence.py`'s `evidence_verdict` answers exactly one question — is our own held-out
evidence precise enough to act on? It is a credible-interval **width** rule, so it is blind to
direction. Measured on the constructed sets:

| held-out set | posterior | half-width | sufficient? |
|---|---|---|---|
| 60 consistent successes | 0.9839 | 0.0235 | yes |
| **60 consistent failures** | **0.0161** | **0.0235** | **yes** |
| 6 successes + 6 failures | 0.5000 | 0.2130 | no |

**The first draft of `promote_challenger` gated on that alone, and would therefore have adopted a
change its own held-out posts had just refuted** — with a narrow interval and a clean audit trail
saying the evidence was sufficient. That is not a subtle failure; it is the learning loop reliably
learning backwards.

`config.settings.get_playbook_rule_threshold` was already there and its docstring already said so:
*"NOT the whole promotion gate. REQ-005 additionally requires enough of our OWN evidence… This one
answers 'is the belief strong', never 'is there enough evidence to act on it'."* So the gate now
consults both, and the second number is where REQ-023's symmetry stops being rhetoric:

```
promote  requires  sufficient  AND  posterior_prob >= support bar
demote   requires  sufficient  AND  posterior_prob <  support bar
```

The **same** bar, opposite sides, resolved at one place. `test_evidence_that_clears_a_promotion_also_clears_a_demotion`
uses two held-out sets of identical size and identical unanimity, so their half-widths are
bit-identical (0.0235) and the only thing that can differ is which side of the bar the posterior
falls on. Demotion also inherits the sufficiency half, which means **a single bad month cannot
withdraw a strategy** — REQ-005's "a single bad post never triggers a rewrite" pointed at the undo
direction, which is the direction it is easiest to forget because withdrawing feels like the
cautious option and is not.

`playbook_rule_threshold` is null on disk, so **both directions refuse in production today**, and
so does the precision target. Two null governance numbers stand between this module and a live
promotion. Both are the operator's.

## The step-change spread estimator the suite rejected on its first run

REQ-024 says "each channel's own 30-day rolling median is tracked as a time series and step-changes
are flagged" and specifies no method. The obvious implementation — and the one shipped first — took
the baseline spread from the rolling medians themselves, on the reasonable argument that the recent
number is a rolling median so its reference should be too.

**It produced false positives on pure noise, and `test_an_injected_step_change_is_detected_and_an_unbroken_series_is_not`
caught it on the first run.** Consecutive 30-day windows share 29 of their 30 days, so consecutive
rolling medians are nearly the same number by construction and their MAD measures how far the
*window slid*, not how much the *channel varies*. On a constructed series at 1000 with ±6% daily
noise and no break at all:

| spread source | MAD | departure | verdict at sensitivity 3.0 |
|---|---|---|---|
| baseline rolling medians | 2.99 | **4.40 MADs** | **BREAK — wrong** |
| baseline daily values | 31.91 | 0.34 MADs | no break |

A freeze that fires on nothing stops the learning loop and, from the outside, looks exactly like a
system that is working. The same series carrying a real 60% break reads 22.3 MADs under the
daily-value spread, so the discrimination is not marginal. The recent LEVEL is still a 30-day
rolling median (REQ-024's tracked statistic, unchanged); the REFERENCE is the baseline period's
day-to-day variability.

`test_the_same_series_breaks_at_one_sensitivity_and_not_at_another` runs ONE series at two
multipliers derived from its own measured departure, so the multiplier is proven load-bearing rather
than decorative — a detector that ignored it would return the same verdict twice.

## The single-writer scan that passed while three new doors opened

`tests/test_strategy_stage_full.py` carried
`test_activation_is_the_only_path_to_active_in_the_strategy_package`: a regex for
`status = 'active'` on a line containing `SET`, asserting exactly one hit, in `cascade.py`. Its
docstring's claim was "one function, so REQ-005's boundary lives in one place."

`strategy/promotion.py` moves the status through a **placeholder** — `SET status = %s`. The old scan
was re-run against the finished module and **PASSED**, while promotion, demotion's reinstatement and
rollback's had all just been added. A control that reports one door while four exist is worse than
no control, because it gets quoted.

Fixed at the **scan**, not by writing four literal UPDATE strings to make the old regex fire — which
would have been building the module around a test's blind spot. The replacement matches
`UPDATE strategies SET status` however the value arrives, asserts the enclosing **functions** are
exactly `{cascade.activate_strategy, promotion._swap}`, and carries a planted-module test aimed
specifically at the placeholder shape. `test_strategy_stage_full.py` now delegates to it, so
deleting the new test breaks two files.

Note what the allowlist buys: three public transitions add **one** writer between them, because they
all route through `_swap`.

## Rollback: the route, asserted

06-03's conclusion was *"the numeric result of a reordering is the same numbers"*. Rollback is that
shape and worse — a rollback that restored the right values by **re-deriving** them produces a
database indistinguishable from a correct one, and every count-based assertion stays green.

`test_rollback_is_two_status_flips_and_an_event_and_nothing_else` therefore asserts four things
about the STATEMENTS, via a delegating `StatementRecorder`:

1. no statement mentions `posteriors`, `playbook`, `post_scores` or `metrics_timeseries` — nothing
   was read, so nothing was re-derived;
2. exactly two UPDATEs, both against `strategies`, both carrying a CAS predicate;
3. exactly one event insert, and it comes **after** both UPDATEs (UF-2's lesson);
4. the belief tables hold identical row counts before and after.

Mutation (c) — have rollback "refresh" the playbook entry it restores — turned (1) and (4) red while
`test_rollback_restores_the_prior_version_and_writes_the_unused_status` **stayed green**, because
every value it checks was still correct. That is the whole argument for asserting the route.

## Mutation battery — seven mutations, outcomes verbatim

Every mutation was RUN and reverted, and every failure message was read rather than its colour
counted. Baseline for these runs: `tests/test_strategy_promotion.py` + `tests/test_step_change.py`,
59 tests before the survivor was closed, 61 after.

| # | Mutation | Predicted | Measured |
|---|---|---|---|
| a | delete the `active_freeze` consultation from `promote_challenger` only | the freeze-blocks-promotion test red, promotion units green | **3 failed, 56 passed.** `test_an_unexpired_freeze_blocks_a_promotion_that_would_otherwise_clear`, `test_the_freeze_is_consulted_before_any_evidence_is_computed` and `test_an_asset_level_strategy_is_blocked_by_a_freeze_on_any_of_its_channels`, all "DID NOT RAISE PromotionRefused". Every promotion unit test green, and `test_a_demotion_is_frozen_by_the_same_consultation` green — demotion kept its own consultation, which is what makes this a WIRING failure and not a module failure |
| b | give demotion its own inline threshold, equal in value to promotion's | the structural same-symbol assertions red, behaviour identical | **3 failed, 56 passed.** `test_promotion_and_demotion_both_route_through_the_one_threshold_symbol` red ("DID NOT RAISE Sentinel"); `test_the_module_imports_exactly_one_threshold_symbol_and_both_paths_reach_it` red (`AssertionError: {'promote_challenger'}`); and unpredicted, `test_both_directions_refuse_while_the_support_bar_is_unset` red with `TypeError: '>=' not supported between instances of 'float' and 'NoneType'` — the inline copy also lost the fail-closed resolution, which is itself the argument for one place. **Every behavioural demotion test stayed GREEN**, exactly as the requirement's concern predicts |
| c | `rollback_strategy` also refreshes the playbook entry it "restores" | the table-count invariance test red | **2 failed, 57 passed.** `test_rollback_is_two_status_flips_and_an_event_and_nothing_else` red ("rollback moved belief state"); `test_rollback_computes_nothing_because_there_is_nothing_to_compute_with` red on the call set. `test_rollback_restores_the_prior_version_and_writes_the_unused_status` stayed GREEN — the values were all still correct |
| d | validate promotion on the UNION of motivating and held-out sets | the held-out-decides test red | **4 failed, 55 passed.** `test_the_held_out_set_DECIDES_and_the_union_would_have_decided_otherwise` red ("DID NOT RAISE PromotionRefused"); `test_the_HELD_OUT_set_is_what_the_gate_is_handed` red on the recorded argument; plus `test_promotion_refuses_under_evidenced_and_names_the_gap` (`'unsupported' == 'insufficient_evidence'`) and `test_sufficient_evidence_AGAINST_the_change_refuses_the_promotion` |
| e | `active_freeze` treats a null `released_at` as released | the unexpired-blocks test red | **8 failed, 51 passed** across both files: five promotion freeze tests "DID NOT RAISE PromotionRefused", and `test_the_freeze_is_unexpired_inside_its_window_and_expired_after`, `test_a_released_freeze_no_longer_blocks`, `test_a_freeze_on_one_channel_does_not_freeze_its_sibling` all `assert None is not None` |
| f | classify any two-CHANNEL drop as platform_wide, ignoring the asset boundary | the one-asset test red | **1 failed, 58 passed.** `test_two_channels_of_ONE_asset_dropping_together_stays_channel_side`: "channel 1 was classified 'platform_wide'; both broken channels belong to asset 1". Nothing else moved — the mutation is precisely scoped and so is the test |
| **g** | **discard `_swap`'s rowcount (UF-2 verbatim, threat T-06-19)** | **the CAS discipline is proven, something goes red** | **ALL 59 PASSED. SURVIVOR.** |

### The survivor, and how it was closed

Mutation (g) was **not in the plan's list**. It was added because the plan's threat register lists
T-06-19 — "a lost promotion race recorded as a success (the UF-2 shape, new writer)" — as
`mitigate`, with the mitigation named as "per-statement CAS rowcount checks before any event write",
and because its failure mode is silent.

It survived every one of 59 tests.

The reason is precise and worth carrying: `test_rollback_is_two_status_flips_and_an_event_and_nothing_else`
asserts the CAS **predicate** is present in the SQL string (`AND status = %s`), and it still was.
**Nothing asserted the rowcount was consulted.** A predicate whose result is discarded is
decoration, and the two are indistinguishable by reading the statement — which is exactly how UF-2
shipped in the first place.

Closed with **two new tests**, and the existing route assertion was left byte-for-byte as it was,
because reworking it to also cover the rowcount would have hidden the fact that it could not:

- `LosesTheRace`, a delegating connection that runs a competing status write the first time it sees
  one, so the CAS predicate no longer matches and the real statement affects zero rows. This is the
  only way to reach the branch — two pytest runs against this Postgres deadlock on the fixture
  TRUNCATE, so a genuinely concurrent test is unavailable, and what is being proven is what the code
  does with a rowcount of zero, which this produces exactly.
- `test_a_LOST_RACE_is_refused_and_leaves_no_event_behind` and
  `test_a_LOST_RACE_during_a_rollback_is_refused_the_same_way`. Both assert `reason == 'lost_race'`
  **and that no event exists** — the half UF-2 was actually about, since a refused transition that
  had already written its event leaves the forensic trail asserting a change the database never
  made.

Both go red under (g) ("DID NOT RAISE PromotionRefused") and green after revert.

## Deviations from Plan

**1. [Rule 3 — Blocking] Task 2 was executed before Task 1.** `strategy/promotion.py` imports
`active_freeze` from `learning/step_change.py`; building promotion first would have meant an
unimportable module or a stub that then needed replacing. Commit order is `85a8f5a` (step_change),
`325fe9e` (promotion), matching the dependency rather than the plan's numbering. No content moved
between the tasks.

**2. [Rule 2 — Missing critical functionality] The gate consults a SECOND governance number.** The
plan's behaviour block describes promotion as gated on "a cleared evidence verdict". Measured, that
is insufficient in the strict sense: a width rule cannot tell adoption from refutation, and the
first draft would have promoted on 60 consistent held-out failures. `get_playbook_rule_threshold` is
now the support half. It is an existing, fail-closed, operator-owned key — no new number was
invented — and it makes demotion a genuine mirror image rather than a second policy. Full reasoning
above. Commit `325fe9e`.

**3. [Rule 1 — Bug] `tests/test_strategy_stage_full.py`'s single-writer scan was rewritten.** Not in
the plan's files-modified list. Forced by the discovery that the old scan cannot see a parameterised
status write and passed against the finished module. Commit `aed8895`.

**4. [Deviation from the orchestrator's instruction, argued rather than taken silently] Promotion
does NOT reuse `activate_strategy`.** The spawning instruction said "Reuse that; do not build a
second activation path." Reusing it is not possible without weakening it: `activate_strategy`
refuses a non-`draft` row and refuses when an incumbent exists, and a promotion has both. The
PLAN's own `key_links` states the opposite requirement in as many words — *"promotion NEVER weakens
activate_strategy's active-exists refusal, it is the separate door with the evidence lock"* — and
`cascade.py`'s own docstring names this path as Phase 6's. So the two doors **partition** the space
instead: promotion refuses with `no_incumbent` and names `activate_strategy` in the refusal, there
is no input for which both are correct, `strategy/cascade.py` is not modified, and the guarantee the
instruction was protecting (a countable, named set of writers) is preserved by the rearmed scan —
which is now *stronger* than the one it replaced.

**5. [Rule 1 — Bug] The step-change spread estimator was changed after its first test run.** Caught
by the suite, not by review. Full numbers above. Commit `85a8f5a` ships the corrected version; the
rejected one is recorded in the module docstring with its measurements so nobody re-derives it.

## Known Stubs

None. Every function in both modules is wired to the database and exercised end to end; nothing
returns a placeholder value and no component receives mock data. The two things that do NOT run in
production are governance refusals (`playbook_rule_threshold`, `evidence_thresholds`,
`step_change_sensitivity`, `step_change_freeze_cycles` are all null and all raise), which are the
intended behaviour and are asserted as such by four dedicated tests.

## Deferred, and why — refusals, not omissions

**Criterion 1's full sentence: a REAL strategy change from MEASURED KPI data.** Not closed, not
claimable. Production holds zero `post_scores` rows, so no held-out set of real publications exists;
zero strategies are active outside the constructed fixtures; and two governance numbers are null.
What is closed is the mechanism, on constructed rows, and every test file says so in its module
docstring before anything else.

**REQ-024's cross-asset clause in LIVE form.** Needs at least two REAL, independent assets on the
same platform. Production has exactly one (`ginrummysuper`; `uat-brand` is a test fixture). Per
06-RESEARCH this is a **business decision, not a technical one**, and it is logged as an operator
dependency. The mechanism is proven against two CONSTRUCTED assets and may not be quoted as evidence
about live platform behaviour.

**The freeze is not yet WIRED to a monthly check.** `detect_step_changes` has no scheduled caller;
06-05 owns that. Two consequences worth naming: `detect_step_changes` raises
`StepChangeUnmeasurable` for any requested channel whose series is too short (the fail-closed
direction — silently omitting a channel would let a caller see a clean run it could not distinguish
from a run that looked at nothing), so the eventual caller must choose which channels to ask about;
and nothing releases a freeze today, so `released_at` has a reader and no writer outside tests.

**No directional test at the exact bar.** `is_break` uses strictly-greater-than and the support
comparison uses `>=`; both are deliberate and documented, and neither boundary has a test sitting
exactly on it. Noted rather than fixed, because a boundary test on a null governance number would be
asserting a value nobody has chosen.

## Evidence discipline

Every statistical choice in this plan is `[ASSUMED]`. The rolling-median/MAD break rule is standard
robust time-series practice; REQ-024 states the property and specifies no method, and neither does
the brief. The sensitivity multiplier's VALUE, the freeze window's VALUE and the support bar's VALUE
are all operator decisions with no evidence behind any particular number, all null on disk, all
refusing.

`[V]` appears nowhere in this plan's output. Two numeric claims here were **measured** and are
labelled as measurements of CONSTRUCTED data, which is not the same thing as evidence about the
world: the 2.99-vs-31.91 MAD comparison, and the 0.0235-half-width identity between 60 successes and
60 failures. Both are arithmetic facts about series this repository wrote.

## Verification

| Run | Result |
|---|---|
| `tests/test_step_change.py` | 22 passed |
| `tests/test_strategy_promotion.py` | 39 passed |
| `tests/test_strategy_stage_full.py` | 47 passed (unchanged; one test replaced by one test) |
| Chunk `tests/test_[a-f]*.py` | **993 passed**, 12 deselected — baseline exactly |
| Chunk `tests/test_[g-q]*.py` | **1070 passed**, 31 deselected — baseline exactly |
| Chunk `tests/test_[r-z]*.py` | **1050 passed**, 10 deselected (989 before, +61) |
| Total non-slow | **3113**, 0 failing (baseline 3052, +61) |

Baseline re-established exactly: 993 + 1070 + 989 = 3052 before, 993 + 1070 + 1050 = 3113 after. The
+61 is 22 (`test_step_change.py`) + 39 (`test_strategy_promotion.py`), both of which sort into the
`[r-z]` chunk, so `[a-f]` and `[g-q]` landing on the baseline unchanged is the expected result and is
what happened. `tests/test_strategy_stage_full.py` is unchanged at 47 because one test was replaced
by one test.

Runtimes, for the next executor's planning: `[a-f]` 8m21s, `[g-q]` 13m19s, `[r-z]` **26m40s** —
`[r-z]` alone is longer than the other two together, and `test_strategy_stage_full.py` accounts for
12m50s of it on its own.

## Self-Check: PASSED

All five files present on disk:

- `learning/step_change.py`, `strategy/promotion.py`, `tests/test_step_change.py`,
  `tests/test_strategy_promotion.py` — created;
- `tests/test_strategy_stage_full.py` — modified.

All five commits present in `git log`: `85a8f5a` (step_change + its spread-estimator correction),
`325fe9e` (promotion + the gate's second number), `aed8895` (the rearmed single-writer scan),
`8e9822d` (the mutation survivor closed), plus this summary's own docs commit.
