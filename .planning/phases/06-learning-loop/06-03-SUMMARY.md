---
phase: 06-learning-loop
plan: 03
subsystem: learning
tags: [req-022, req-006, req-005, req-012, shrinkage, empirical-bayes, bandit, provenance, mutation-testing, constructed-data, fail-closed]
status: complete

requires:
  - phase: 05-agent-team-and-strategy-cascade
    provides: "strategy/allocator.py assign_attribute_combinations + _rank_by_confidence (the bandit seam, its all-or-nothing decline and its construction-order guarantee); build_week_calendar's bandit= parameter; tests/test_calendar_allocator.py CallOrderRecorder and quota_watch; tests/test_strategy_stage_full.py wire/full_run_stream/open_run/stage_output; tests/seeded_strategy.py VOCABULARY"
  - phase: 06-learning-loop
    plan: 01
    provides: "learning/posteriors.py update_posterior/seed_prior/read_posterior/PosteriorRecord and the provenance columns; config/settings.py get_pooling_shrinkage_k + ShrinkageStrengthNotSet, get_competitor_prior_weight; tests/test_playbook_writer.py's three-rule single-ACCESSOR scan"
provides:
  - "learning/posteriors.py shrunk_rate: REQ-022's w = n/(n+k) empirical-Bayes shrinkage over channel -> platform -> global, walking to the first POPULATED parent"
  - "learning/posteriors.py shrinkage_weight: the citable formula as pure arithmetic, checkable without a database"
  - "learning/posteriors.py PoolingUnmeasurable + ShrunkRate: the degenerate refusal and the provenance-carrying result"
  - "learning/posteriors.py confidence_signal / make_confidence_bandit / ConfidenceBandit: the deterministic, provenance-blind confidence ranking Phase 5's seam takes, plus a per-week record of whether it ranked"
  - "orchestrator/stages/strategy_stage.py: run_calendar passes the real bandit and surfaces ranked-vs-declined per channel in output_json plus a strategy.calendar_bandit_declined event"
affects: [06-04, 06-05]

actuals:
  tokens: 20000
  tasks: 3
  commits: 5

tech-stack:
  added: []
  patterns:
    - "a governance number resolved at ONE point -- explicit argument or the fail-closed getter -- mirroring how the allocator resolves the exploration floor"
    - "a shrinkage weight that reads own n_obs and nothing else, so provenance containment is one arithmetic expression rather than a convention"
    - "a callable that carries its own audit record (ConfidenceBandit.as_output), so a caller can compensate a seam that degrades silently WITHOUT modifying the seam"
    - "'declined' defined by DISCRIMINATION (distinct scores) rather than by whether the callable answered -- an all-equal week is design order wearing a bandit's name"
    - "a per-RUN read cache with a per-WEEK record: one consistent read of the table across channels, honest counts per channel"
    - "an exact-displacement assertion, (1-w)*|raw-pool|, in place of a chosen tolerance"

key-files:
  created:
    - tests/test_posteriors.py
  modified:
    - learning/posteriors.py
    - orchestrator/stages/strategy_stage.py
    - tests/test_calendar_allocator.py
    - tests/test_strategy_stage_full.py

key-decisions:
  - "The bandit returns the MINIMUM own-n_obs across a combination's constituent attribute-value posteriors, not a Thompson draw and not a mean. CLAUDE'S DISCRETION per 06-RESEARCH A5, FLAGGED FOR OPERATOR REVIEW. The seam's contract is a stable RANKING; a stochastic draw from a thin posterior can read as more confident than a mature arm's draw that week and would shuffle exploration placement with no auditable reason"
  - "'Declined' means the bandit could not DISCRIMINATE (<= 1 distinct score), not that it failed to answer. With zero posteriors every combination scores 0.0, the sort is stable, and calling that 'ranked' would overstate what the learning loop contributed"
  - "shrunk_rate walks channel -> platform -> global to the first POPULATED parent rather than requiring the immediate one. `posteriors` has no platform-scoped writer today, so requiring the middle level would refuse on the shape production actually has, and hard-coding global would ignore a platform belief the moment one is written"
  - "raw_rate is the child's Beta MEAN, not an unsmoothed successes/n. That is the quantity this module has -- a row carrying a prior cannot yield the unsmoothed rate -- and w = 0 discards it at n = 0 where the difference would matter"
  - "Pooling refuses when BOTH sides hold n_obs = 0. Two pure priors pulled toward each other is a number that would be indistinguishable from a measured one afterwards"
  - "The competitor-pattern ADAPTER is deliberately NOT built. Three named blockers, recorded as a refusal rather than an omission"
  - "strategy_stage.py's one composed SQL was made a plain literal rather than excluded from rule D. The accessor scan armed on the new learning import and was right: a module in governed-table territory must not carry SQL the scan cannot read"

metrics:
  duration: "~4h"
  completed: 2026-09-07
  suite_before: 3011
  suite_after: 3052
  live_cost_usd: 0.00
---

# Phase 6 Plan 03: Hierarchical shrinkage and the confidence bandit Summary

REQ-022's mechanism half is closed against constructed rows at the requirement's own n=12 — a thin
channel lands strictly between its raw rate and the pool, a channel with strong consistent contrary
evidence stays an exactly-computed distance from its own rate — and Phase 5's deliberately narrow
bandit seam has a production-wired, deterministic, provenance-blind implementation whose influence
over REQ-012's quota is proven to be nil against the real object rather than against a stub.

**Every proof in this plan ran against CONSTRUCTED rows.** `metrics_timeseries` 0, `post_scores` 0,
`posteriors` 0, `playbook` 0 in production (re-verified 2026-09-07). Not one number here is evidence
about content, about attributes, or about what works. Every helper that builds a row is named
`constructed_belief` or `_seed_maximum_confidence`, every fixture docstring says so, and
`tests/test_posteriors.py`'s module docstring says it first. Criterion 5's LIVE half is not closed
and is named below as deferred.

## What was built

| Artefact | What it does |
|---|---|
| `shrunk_rate` | `w * raw + (1-w) * pool`, `w = n/(n+k)`, over `channel -> platform -> global`, walking to the first POPULATED parent. Refuses three degenerate cases by name |
| `shrinkage_weight` | The citable formula as pure arithmetic, public so it can be checked without a database. Validates `k` to the same rule the getter enforces |
| `ShrunkRate` | The number with every input still attached — both `n_obs`, the weight, and the parent's `prior_source` — so REQ-022's second clause is auditable after the fact |
| `PoolingUnmeasurable` | `cramers_v`'s refusal, extended: no child, no parent at any scope, or neither side holding one own observation |
| `confidence_signal` / `ConfidenceBandit` | Minimum own-`n_obs` across a combination's constituents. Deterministic, finite, never a bool, never raises on a missing belief, and blind to prior mass |
| `run_calendar` wiring | The bandit built once per run AFTER the floor, passed through the existing parameter, with ranked-vs-declined per channel in `output_json` and a `strategy.calendar_bandit_declined` event |

## REQ-022's two clauses, and why the second one is the whole test

Clause one is easy and nearly free: a 12-observation channel at raw `0.857` against a pool at
`0.098`, with `k = 25` supplied explicitly, shrinks to `0.344` — strictly inside the interval, and
nearer the pool, which is what `w = 12/37 = 0.324` means.

**A shrinkage that always pulled toward the pool would satisfy that and destroy the requirement.**
So clause two is not asserted as "it moved less". It is asserted as the exact displacement:

```
|shrunk - raw| == (1 - w) * |raw - pool|
```

At `n = 200, k = 25` that is `0.111 * 0.798 = 0.0887`, and the shrunk rate stays above the midpoint
between the two — an implementation ignoring `n` cannot satisfy both clauses at once. A third test
runs both channels at the SAME raw rate (12/14 = 0.857 and 166/194 = 0.856) against the SAME pool,
so the only thing that can differ between them is `n`.

The formula is pinned at three points rather than described: `w = 0` at `n = 0` (the shrunk rate IS
the pool), `w = 0.5` at `n = k` (exact midpoint), and strictly monotone in `n` across four values of
`k`. The midpoint alone would not have been enough — an inverted weight `k/(n+k)` also gives `0.5`
at `n = k`, which mutation (a) confirmed by leaving that one test green while killing nine others.

## What the `posteriors` schema still cannot express

`posteriors` is keyed `(scope, attribute, value)` and has **no channel column** — 06-01 recorded
this as a deferred item and it is still open. So two different channels cannot both hold a
`scope='channel'` belief about the same attribute-value. REQ-022's thin channel and its strong
counterpart are therefore constructed on two different attribute VALUES, each with its own parent.
That is a faithful test of the mechanism and it is **not** a test of two real channels. It is
written into `tests/test_posteriors.py`'s module docstring so no later reader can mistake one for
the other.

## The bandit: what it is, and what it deliberately is not

The roadmap says "Thompson sampling". 06-RESEARCH A5 measured that against the seam's actual
contract and found a mismatch, and this plan followed the research rather than the word. A classical
Thompson draw is a mechanism for CHOOSING an arm, not a stable confidence scalar: a single draw from
a thin posterior can land anywhere in its wide interval, including above a mature arm's draw that
week. Feeding that into `_rank_by_confidence` would shuffle which combinations explore week to week
in a way no operator reading `strategy.calendar_built` could reconstruct.

So the signal is the posterior's SHAPE: the **minimum own-`n_obs`** across the combination's
constituent attribute-value beliefs. A combination is only as evidenced as its least-evidenced
attribute, which is the conservative reading given REQ-005's per-attribute framing.

**The aggregation choice is Claude's discretion and is flagged here for operator review.** The
minimum is 06-RESEARCH A5's recommendation, not a measured fact. The alternative it names — inverse
credible-interval width — is equally defensible and would behave differently for a high-variance
attribute with many observations.

Three properties make the provenance boundary mechanical rather than aspirational:

1. The signal reads `n_obs` and nothing else. A combination whose every attribute is
   competitor-seeded with heavy `alpha`/`beta` scores **0.0** — tested directly, with
   `competitor_prior_weight` supplied explicitly because the key ships null and refuses every
   competitor seed today.
2. The shrinkage weight reads `n_obs` and nothing else. A competitor seed moves WHERE the pool
   starts and leaves a thin channel's weight bit-identical — asserted as an equality between a
   seeded-parent case and a plain-parent case with the same child.
3. `seed_prior` remains the only route by which a competitor-sourced belief can enter. A test pins
   the module's entire public surface, so a second construction route is a deliberate edit with a
   red test in front of it.

## REQ-012 against the real bandit, and the mutation that showed the first attempt was not enough

The first version of "REQ-012 re-proven against the real bandit" asserted that the exploration slot
COUNT, the committed exploration item count and the exploration slot INDICES were identical between
a week built with no bandit and the same week built with a maximally confident real one, at five
slot counts, with the permutation asserted both ways for non-vacuity.

**Mutation (d2) — consult the bandit before fixing the quota inside `build_week_calendar` — killed
Phase 5's recorder test and left all five of those parametrizations green.** Of course it did: the
numeric result of a reordering is the same numbers. Only the recorder can see order, and until this
plan the recorder had only ever watched a two-line closure.

`test_the_quota_is_fixed_before_the_REAL_bandit_is_ever_consulted` closes it: the production
`ConfidenceBandit` instance, **wrapped rather than re-implemented**, so the object whose order is
being asserted is the one production uses. Re-running (d2) turns it red at 4, 10 and 21 slots. The
distinction matters more with the real implementation than with the stub, because the real one reads
a table — "resolve the floor from what the bandit found" is a plausible future edit that would look
reasonable in review and whose count would still land in band.

`strategy/allocator.py` was not modified. The seam is Phase 5's and its decline behaviour is Phase
5's recorded decision; what this plan adds is caller-tier visibility.

## A finding about the empty table that was easy to assume wrong

An all-zero bandit does **not** leave the week alone. Every combination scores `0.0`, so
`_rank_by_confidence`'s index tie-break returns the identity ranking — and an identity ranking is
still a ranking. `assign_attribute_combinations` then moves design positions `0..N-1` into the
exploration slots. So today's empty `posteriors` table permutes every week it touches, into a
deterministic, design-order-derived arrangement that is not the unranked design.

That is exactly threat T-06-13's shape: the calendar changes, the change is attributable to a bandit
that knew nothing, and only the outcome record can say so. `test_an_all_zero_bandit_still_permutes_the_week_and_says_it_declined`
pins both halves. The genuinely unranked week is what a REFUSING bandit produces, which Phase 5
already proved and which this file now holds alongside — a declining-because-empty bandit and a
refusing one are different things.

## The scan that fired on the full run and was right

`tests/test_playbook_writer.py`'s **rule D** — no composed SQL in a module that touches
`playbook`/`posteriors`, on the fail-closed argument that "unscannable" belongs in the same branch
as "violating" — went red as soon as `strategy_stage.py` imported `make_confidence_bandit`. The
offending SQL was a long-standing f-string interpolating `_STRATEGY_COLUMNS` into the one
`strategies` read, nothing to do with governed tables.

**Fixed at the SQL, not at the scan.** No exclusion added, no rule narrowed. The constant had
exactly one consumer, so the shape guarantee `_strategy_row` needs comes from there being one query
rather than from a shared constant; the query is now a plain literal that both W and R can read, and
the comment above it says why. Found only by the full chunk run — the module's own tests could not
see it, which is 06-02's lesson repeating one plan later.

## Mutation battery — five mutations, outcomes verbatim

Every mutation was RUN and reverted. Nothing here is reasoned about.

| # | Mutation | Predicted | Measured |
|---|---|---|---|
| a | `w = k/(n+k)` (inverted weight) | monotone and midpoint tests red | **9 failed, 21 passed.** `test_the_weight_is_strictly_monotone_in_n` red at all four `k`; `test_a_channel_with_no_own_observations_is_exactly_the_pool` red (`assert 1.0 == 0.0`); both REQ-022 clause tests red; the direction test red. `test_at_n_equal_to_k_the_shrunk_rate_is_the_exact_midpoint` stayed GREEN — an inverted weight is also 0.5 at `n = k`, which is the documented reason the other two points exist |
| b | `confidence_signal` reads `alpha + beta` instead of `n_obs` | the competitor-seed test red | **4 failed, 26 passed.** `test_the_signal_ignores_prior_mass_entirely` red ("a combination whose every attribute is competitor-seeded and has zero own observations read as confident"); minimum test red (`7.0` vs the expected); two bandit tests red |
| c | aggregation `min` -> `mean` | the least-evidenced test red | **3 failed, 27 passed.** `test_the_signal_is_the_minimum_own_n_obs_across_the_constituents` red with `15.33` where `5.0` was expected. `test_one_missing_constituent_pulls_the_whole_combination_to_zero` stayed green, correctly — it targets the missing-row rule, not the aggregation |
| d1 | build the bandit BEFORE resolving the floor in `run_calendar` | the AST order assertion red | **1 failed.** `test_every_cycle_proof_in_this_repository_patches_the_production_refusal`: "the floor is no longer resolved at the top of run_calendar: ['asset_id = ...', 'channels = ...', 'bandit = make_confidence_bandit(conn)']" |
| d2 | consult the bandit before fixing the quota in `build_week_calendar` | Phase 5's order assertion red | **5 failed, 5 passed — AND A SURVIVOR.** `test_the_quota_is_fixed_before_the_bandit_is_ever_consulted` red at all five slot counts. `test_the_real_bandit_leaves_the_quota_byte_identical` **SURVIVED at all five**. Closed with a new direct test (see above), after which (d2) turns it red at 4, 10 and 21 |
| e | `make_confidence_bandit` raises on a missing belief | never-raises and stage-output tests red | **6 failed across three files.** `test_the_bandit_never_raises_on_missing_data`, `test_a_combination_with_no_belief_at_all_scores_zero`, `test_one_missing_constituent_pulls_the_whole_combination_to_zero`, `test_the_signal_is_deterministic_finite_and_never_a_bool`, `test_an_all_zero_bandit_still_permutes_the_week_and_says_it_declined`, and `test_the_calendar_stage_records_whether_the_bandit_ranked_or_declined` (`assert 0 == 1` — the bandit scored one combination instead of every slot). `test_a_bandit_that_can_rank_is_recorded_as_ranked` stayed green, correctly — every belief exists there, so nothing raises |

**One survivor, recorded and closed with a NEW direct test, not by reshaping an existing
assertion.** The survivor is the finding of this plan: a count-identity proof cannot see a
reordering, and REQ-012's guarantee is an ORDER property.

## Deviations from Plan

**1. [Rule 3 - Blocking] The `run_calendar` output test lives in `tests/test_strategy_stage_full.py`,
not `tests/test_calendar_allocator.py`.** The plan named the latter. Driving `run_calendar` through
the state machine needs `wire`, `full_run_stream`, `open_run` and `stage_output`, all of which live
in the full-stage file; duplicating them would have been a second copy of the cascade doubles.
Placing the test there also cost **zero** new exploration-floor patch sites — `wire` already patches
`resolve_exploration_floor`, so `EXPLORATION_FLOOR_PATCH_SITES` and its total of 11 are untouched
and the count literal stays a deliberate-edit gate. Commit `93b095c`.

**2. [Rule 3 - Blocking] `orchestrator/stages/strategy_stage.py`'s `_STRATEGY_COLUMNS` f-string
became a plain literal.** Not in the plan's files-modified list as a change of this kind. Forced by
rule D arming on the new `learning` import. Documented in full above. Commit `bad37bd`.

**3. [Rule 2 - Missing critical functionality] `ConfidenceBandit.start_week()`.** The plan says
"build the callable once per run" and "surface ranked-vs-declined per channel". Those conflict
without a reset: a cumulative `calls` would report "the bandit answered 30 times" about a ten-slot
week. `start_week` clears the per-week record and deliberately KEEPS the per-run read cache, so
every channel in one run is ranked against the same read of the table.

## Deferred, and why — refusals, not omissions

**Criterion 5's LIVE half.** Needs two real channels with matured, scored posts for the same
attribute. Production has exactly one asset with two channels and **zero** matured posts, and
`posteriors` has no channel column, so even with volume a channel-scoped belief has nowhere to
record which channel it is about. Two blockers, one of them schema.

**The competitor-pattern adapter — three named blockers.** Nothing reads `competitor_posts` into a
prior, and that is deliberate:

1. The residential proxy is unpurchased, so the scrape that would supply patterns does not run.
2. `competitor_median_min_n` is null and refuses.
3. `competitor_prior_weight` is null and refuses — **no competitor-seeded prior can be written at
   all today**, which is why every test exercising that path supplies the ceiling explicitly.

The one-way door is built and proven; what is absent is the thing that would walk through it. Per
06-RESEARCH A3, seeding may only ever initialize the TOP of the hierarchy's starting belief, once.
**No per-cycle blending path exists and none was built.** Competitor data is observational, not
experimental — a rival's post may succeed on audience or timing rather than on the attribute — and
that correlation must never become a causal claim about our content.

**`pooling_shrinkage_k` is null.** Every pooled rate in this repository was computed from an
explicitly-supplied `k`, said out loud in `POOLING_PROVEN_ONLY_UNDER_AN_EXPLICIT_K`, and a test goes
red the day an operator sets the key so the caveat cannot go stale. 06-RESEARCH A2's recommendation
— set `k` equal to REQ-005's own evidence-threshold figure so the two rules tell one story — is
`[ASSUMED]` and lives in the invariants comment, never as a number in code.

## Evidence discipline

Every statistical formula in this plan is `[ASSUMED]`. `w = n/(n+k)` is standard empirical-Bayes
shrinkage; neither REQUIREMENTS.md nor the brief specifies a formula, both state the property, and
no source is being cited for the arithmetic. The minimum-`n_obs` aggregation is 06-RESEARCH A5's
recommendation. Neither is a measured fact and neither may be written up as one. `[V]` appears
nowhere in this plan's output because nothing in it was measured against production data —
production has none.

## Verification

| Run | Result |
|---|---|
| `tests/test_posteriors.py` | 30 passed |
| `tests/test_calendar_allocator.py` | 108 passed (99 before, +9) |
| `tests/test_strategy_stage_full.py` | 47 passed (45 before, +2) |
| Chunk `tests/test_[a-f]*.py` | **993 passed**, 12 deselected |
| Chunk `tests/test_[g-q]*.py` | **1070 passed**, 31 deselected |
| Chunk `tests/test_[r-z]*.py` | **989 passed**, 10 deselected |
| Total non-slow | **3052** (baseline 3011, +41) |

Baseline re-established exactly: 3011 before, 3052 after, +41 = 30 (`test_posteriors.py`) + 9
(`test_calendar_allocator.py`) + 2 (`test_strategy_stage_full.py`).

Chunk `[g-q]` was run twice: once before the rule D fix (1 failed, 1069 passed) and once after
(1070 passed). The failure is the finding written up above, not a flake.

## Self-Check: PASSED

All six files present on disk. All four commits present in `git log`:
`85b5590` (shrinkage), `93b095c` (bandit + wiring), `db8132f` (survivor closed), `bad37bd` (rule D).
