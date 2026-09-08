---
phase: 06
slug: learning-loop
status: gaps_found
gaps_dispositioned: 2026-09-08
verified: 2026-09-08
verified_at_commit: 03034d8
criteria_total: 7
criteria_met: 2
criteria_partial: 2
criteria_blocked: 1
criteria_not_met: 2
score: 2/7 ROADMAP success criteria MET; 2 PARTIAL, 1 BLOCKED, 2 NOT MET
depends_on_satisfied: false
behavior_unverified: 0
overrides_applied: 0
suite:
  command: "pytest -q -m 'not slow' in three chunks, serially"
  selected: 3203
  chunk_a_f: "993 passed / 12 deselected / 8:11"
  chunk_g_q: "1153 passed / 31 deselected / 29:18"
  chunk_r_z: "1045 passed, 12 FAILED / 10 deselected / 26:10"
  failures_reproduce: false
  failures_note: >-
    All 12 failures are in tests/test_worker_launch.py and
    tests/test_tracer_pipeline.py, every one a child process exiting
    3221225794 (0xC0000142, STATUS_DLL_INIT_FAILED) -- a Windows subprocess
    spawn failure under a long session, not an assertion. Re-run in isolation:
    36 passed in 10.00s. The brief's "3,203 non-slow, 0 failing" is CONFIRMED;
    the count matches exactly. Nothing in Phase 6 failed at any point.
gaps:
  - truth: "Criterion 1 -- a strategy change is triggered by MEASURED KPI data, validated on a held-out set disjoint from the posts that motivated it, and promoted"
    status: failed
    reason: >-
      Two independent reasons, both measured here against the production
      database. (1) NO MEASURED KPI DATUM EXISTS ANYWHERE. metrics_timeseries
      0, post_scores 0, posteriors 0, playbook 0, strategies 0, cost_ledger 0,
      content_attributes 0. pipeline_runs holds 890 rows and every one is
      pipeline_type='tracer' -- no learning run and no strategy run has ever
      existed. Both publications were deleted from the platforms before any
      metric was collected and both carry metrics_state NULL. Every view count
      in every proof was invented by tests/seeded_learning.py. (2) T-06-15 is
      open and it is structural, not a data gap: the holdout is selected by
      TIME only, so on the only production path the gate is fed posts produced
      under the INCUMBENT and stamped attribute="strategy", value="id:N" -- a
      label, not a filter. What is validated is the channel's recent form. The
      literal words of the criterion ("disjoint from the posts that motivated
      it") are satisfied by _temporal_split; the sentence they belong to is
      not, because the validated population is not the challenger's.
    artifacts:
      - path: "orchestrator/stages/learning_stage.py:840-857"
        issue: "_temporal_split's SELECT has no attribute predicate -- every scored post under the asset/channel, split on matured_at >= created_at"
      - path: "orchestrator/stages/learning_stage.py:978-986"
        issue: "evidence_for stamps attribute='strategy', value=f'id:{id}' on a set nothing filtered"
      - path: "production database"
        issue: "post_scores 0, metrics_timeseries 0, strategies 0; 890 pipeline_runs, all type 'tracer'"
    missing:
      - "REQ-011's Hypothesis extended with a structured content_attributes predicate, plus the Phase-5 cascade that populates it -- a cross-phase design change, correctly refused inside Phase 6"
      - "Months of real posting with closed maturation windows; the phase's own ROADMAP 'Depends on' line asked for this and it was not waited for"
  - truth: "Criterion 2 -- the same system, fed pure noise at the same volume, does NOT fire a change"
    status: partial
    reason: >-
      The shipped negative result is REAL and I replicated its control myself:
      with `_cleared_verdict` replaced by a pass-through (both halves of the
      evidence gate removed, nothing else changed), pure noise PROMOTED on all
      three named seeds -- 4/10, 5/10, 5/10 successes, matching 06-05's
      reported figures exactly. The refusals are the gate refusing.
      BUT THE NULL DOES NOT SURVIVE A CHANGE OF NOISE MODEL. I fed the same
      pipeline, the same block sizes, the same governance values, effect=0.0
      everywhere, values drawn from a ZERO-DRIFT RANDOM WALK in log space
      instead of i.i.d. lognormal draws. 2 of 6 seeds PROMOTED a challenger on
      pure noise (seeds 11 and 101, both 10/10 holdout successes). AR(1)
      phi=0.85 promoted 0 of 6 but pushed the success count to 8/10 on three
      seeds, one step from the bar. The shipped i.i.d. leg gave 4-6/10 on all
      six. Real platform metrics are autocorrelated; i.i.d. draws are the one
      noise model under which this gate cannot fire.
    artifacts:
      - path: "tests/seeded_learning.py:cycle_plan"
        issue: "draw = BASE_VALUE * math.exp(rng.gauss(0, LOG_SIGMA)) -- independent draws, no serial dependence, the only regime tested"
      - path: "learning/scoring.py:1612-1657"
        issue: "the CR-02(iii) minority guard counts all-time scored posts on the channel with no 90-day and no `kind` predicate, while the ranks come from _comparator_values' trailing-90-day same-kind window -- the two populations differ (see New Findings NF-1)"
      - path: "orchestrator/stages/learning_stage.py:668-690"
        issue: "a detected channel-side RISE is reported and deliberately not frozen (CR-03's fix). In both promoting random-walk seeds the detector DID see the exogenous level shift and classified it 'rise', so the one control that noticed was the one told not to act"
    missing:
      - "A noise battery over at least one autocorrelated regime, at the same volume, kept in the non-slow suite beside the i.i.d. one"
      - "T-06-15 closed -- an attribute-scoped holdout is what makes an exogenous channel-level trend distinguishable from a challenger's effect"
  - truth: "Criterion 5 -- a thin channel's posterior sits between its own raw rate and the pooled rate, while a channel with strong consistent contrary evidence is not shrunk to the pool"
    status: failed
    reason: >-
      The arithmetic is right and it is not about channels. I read the
      production `posteriors` table: its columns are id, scope, attribute,
      value, alpha, beta, n_obs, updated_at -- there is NO channel key and no
      platform key, so two different channels holding a belief about the same
      attribute=value are the SAME ROW. 06-03's "thin" and "strong" channels
      are two attribute VALUES standing in for two channels, which the phase
      states plainly. `shrunk_rate` has ZERO production callers (grep outside
      tests/ returns its own def and __all__), and `pooling_shrinkage_k` is
      null -- I executed get_pooling_shrinkage_k() and it raises
      ShrinkageStrengthNotSet. Three blockers, one of them a schema change.
    artifacts:
      - path: "production database, information_schema.columns"
        issue: "posteriors(id, scope, attribute, value, alpha, beta, n_obs, updated_at) -- no channel key"
      - path: "learning/posteriors.py:752"
        issue: "shrunk_rate -- no production caller"
      - path: "config/invariants.yaml:234"
        issue: "pooling_shrinkage_k: null"
    missing:
      - "A migration giving posteriors a channel/platform key"
      - "An operator value for pooling_shrinkage_k"
      - "Two real channels with matured volume"
  - truth: "Criterion 7 -- an injected platform step-change freezes strategy updates for that channel for the defined window"
    status: failed
    reason: >-
      BLOCKED, three ways, and the first is not an operator item. (1) THE
      strategy_freezes TABLE DOES NOT EXIST IN PRODUCTION. I executed the
      stepcheck stage's own first database read against production --
      `SELECT count(*) FROM strategy_freezes WHERE released_at IS NULL` -- and
      it raises UndefinedTable. Migration 014 is pending. There is no freeze
      because there is nowhere to write one, and the stage dead-letters on its
      third stage the moment the trigger is flipped, with or without data.
      (2) "THE DEFINED WINDOW" IS DEFINED NOWHERE: I executed
      get_step_change_sensitivity() and get_step_change_freeze_cycles() and
      both raise. Every proof supplied 3.0 and 2 as test arguments. (3) The
      cross-asset clause needs two real assets with 60+ days of series on one
      platform; production has zero metrics_timeseries rows and no TikTok
      channel at all.
    artifacts:
      - path: "production database"
        issue: "strategy_freezes ABSENT; posterior_folds ABSENT; playbook.evidence_source ABSENT; posteriors.prior_source ABSENT; playbook.posterior_prob/ci_low/ci_high still NULLABLE. db.migrate.pending_migrations() returns 014, 015, 016"
      - path: "config/invariants.yaml:254,287"
        issue: "step_change_freeze_cycles: null, step_change_sensitivity: null"
      - path: "learning/step_change.py:864-883 vs orchestrator/stages/learning_stage.py:686-688"
        issue: "WARN-4 open -- active_freeze's docstring says a second break extends a freeze; the only production caller skips an already-frozen channel, so it cannot"
    missing:
      - "db.migrate 014 -> 016 against production, BEFORE learning_trigger_enabled is flipped"
      - "Operator values for step_change_sensitivity and step_change_freeze_cycles"
  - truth: "The ROADMAP 'Depends on' clause -- enough accumulated real post data for the windows to have closed"
    status: failed
    reason: >-
      Not satisfied, and it is a stated part of the phase contract. Zero
      metrics_timeseries rows. Two publications ever, one 'failed' and one
      'published', both metrics_state NULL, both deleted from the platforms
      before a window could close. The phase was executed ahead of its own
      declared precondition, which is why five of seven criteria can only be
      argued at mechanism level.
    artifacts:
      - path: "production database"
        issue: "metrics_timeseries 0; publications 2 (ids 1,2), metrics_state NULL on both"
    missing:
      - "Real posting, real collection, closed windows"
  - truth: "Open code-review and security findings that fire on the unattended path"
    status: partial
    reason: >-
      Checked against the tree, not the commit log. All five Criticals are
      genuinely fixed -- I verified CR-02(iii)'s HoldoutNotAMinority, CR-03's
      FREEZE_DIRECTIONS = (DIRECTION_DROP,), CR-05's unique index in migration
      015, CR-01's posterior_folds in 016, and WR-07's per-channel retry loop
      in _detect_dropping_refusals. STILL OPEN in the tree: WR-03 (playbook is
      append-only AND write-only -- a plain INSERT with no ON CONFLICT, always
      status="hypothesis", nothing anywhere writes 'validated', and both
      readers have no production caller), WR-04 (SUCCESS_PERCENTILE's "the
      median needs no invented number" justification is transferred to a
      winsorized composite), WR-12 (_stage_output still returns {} and
      run_posteriors still does .get(..., []) -- grep for
      "scoring_output_present" returns nothing), WR-13 (no recency bound on
      either query -- a channel whose collection stopped is judged forever),
      IN-01..IN-05. T-06-15 is open and blocking by the security audit's own
      verdict.
    artifacts:
      - path: "learning/playbook.py:228-246 + orchestrator/stages/learning_stage.py:415-431"
        issue: "WR-03 -- always status='hypothesis', plain INSERT, no ON CONFLICT. is_a_rule_in_force can never return True in production"
      - path: "orchestrator/stages/learning_stage.py:325-343"
        issue: "WR-12 -- a lost handoff and a quiet month are indistinguishable in output_json"
      - path: "orchestrator/stages/learning_stage.py:506-513, learning/step_change.py:362-370"
        issue: "WR-13 -- neither query bounds max(collected_at)"
    missing:
      - "A resolution section in 06-REVIEW.md recording which of the 13 warnings the fix pass closed and which it did not"
      - "An operator disposition on T-06-15: documented accepted risk naming a follow-on phase, or blocking"
  - truth: "REQUIREMENTS.md checkboxes agree with REQUIREMENTS.md's own status rows"
    status: failed
    reason: >-
      REQ-004, REQ-005, REQ-006, REQ-019, REQ-022, REQ-023 and REQ-024 all
      carry `- [x]` in the requirement list while their own rows in the status
      table read "Partial". REQ-020 was correctly downgraded to `- [~]` on
      2026-09-07 for exactly this reason -- a verification clause unreachable
      in production. Six requirements sit in the same position and were not
      downgraded. REQ-006's case is the sharpest: its verification text
      REQUIRES the playbook NOT NULLs, and in production posterior_prob,
      ci_low and ci_high are all still NULLABLE.
    artifacts:
      - path: ".planning/REQUIREMENTS.md:55,62,69,456,495,505,517"
        issue: "`- [x]` against status rows that say Partial"
    missing:
      - "Six checkboxes downgraded to `[~]`, on the precedent REQ-020 already set"
deferred:
  - truth: "Criterion 1's live half, criterion 5's live half, criterion 6's negative signal, criterion 7's live cross-asset clause"
    addressed_in: "Phase 7 tail / operator action, not a later phase of this milestone"
    evidence: >-
      Phase 7 is 'Dashboard, graduation and hardening' and claims none of
      these. They are blocked on real posting volume, a schema change, a
      connector that does not exist, and a business decision -- none of which
      a later phase of this roadmap owns.
human_verification:
  - test: "Decide T-06-15: accepted risk naming a follow-on phase, or blocking"
    expected: "A written disposition, and if accepted, the phase that owns closing it"
    why_human: >-
      It cannot be closed inside Phase 6 -- agents.hypotheses.Hypothesis
      carries no structured attribute predicate, so closing it means extending
      REQ-011's schema and the Phase-5 cascade. It is the one open item that
      makes criterion 1 unmeetable even after data arrives, and my random-walk
      probe shows it is also what makes criterion 2's null fragile.
  - test: "Run db.migrate 014 -> 016 against production BEFORE flipping learning_trigger_enabled, and keep the two as one operation"
    expected: "Production at 016, then the flip -- never the flip first"
    why_human: >-
      Verified directly: strategy_freezes and posterior_folds do not exist,
      playbook's three NOT NULLs are not applied, posteriors has no unique
      index and no provenance columns. Today that is fail-closed by crash --
      the stepcheck stage's first read raises UndefinedTable. Per migration
      016's own comment, if these bodies ever run at 013 with errors
      suppressed, the double-fold is undetectable afterwards.
  - test: "Set or decline the eight null governance keys"
    expected: "Numbers, or an explicit decision to keep refusing"
    why_human: >-
      REQ-008 makes config/invariants.yaml operator-only. I executed all ten
      getters (the eight new ones plus exploration_floor and
      pairwise_correlation_ceiling) and every one raised. Nothing in this
      phase has ever run on a path that read a real operator value. The day
      those numbers are written is the day the whole T-06 register goes live,
      with T-06-15 open.
  - test: "Rule on SUCCESS_PERCENTILE = 0.5 against the winsorized composite (WARN-7 / WR-04)"
    expected: "Either a ruling that the median of the composite is the intended bar, or a governance key"
    why_human: >-
      The justification ('the median is the one cut point that requires no
      invented number') is about a percentile rank; the quantity it is
      compared against at learning/scoring.py:1600 is 0.7*central +
      0.3*trend, winsorized. Empirically the i.i.d. leg lands at 4-6 of 10, so
      the drift is small -- but it is Claude's discretion sitting inside the
      one gate that decides promotions.
  - test: "Decide whether the negative-signal proxy is commissioned, or the typed absence stands"
    expected: "A decision, recorded"
    why_human: >-
      negative_signal_flag is hardcoded False and negative_signal_unmeasurable
      hardcoded True at the only writer (learning/scoring.py:1003-1004). The
      veto is real and its input does not exist. A comment-sentiment proxy
      would put an unvalidated [M] correlation inside the reward function --
      exactly what CLAUDE.md forbids -- so this is not a coding decision.
  - test: "Read the random-walk probe result and decide whether criterion 2 is closed"
    expected: "Either an amended criterion naming the noise model, or a second regime added to the battery"
    why_human: >-
      2 of 6 driftless-random-walk seeds promoted a challenger with no effect
      injected anywhere. Whether that means the criterion is unmet or that the
      criterion was always about i.i.d. noise is a judgement about what the
      roadmap sentence was for.
---

# Phase 06: Learning Loop — Verification Report

**Phase Goal (ROADMAP):** A strategy change fires from evidence, validates on held-out data,
and can be rolled back as a data operation. Then it is deliberately fed noise and shown
**not** to fire.

**Depends on:** Phase 5, **plus enough accumulated real post data for the windows to have
closed.** That clause is part of the contract and it is **not satisfied** — see below.

**Verified:** 2026-09-08 at `03034d8` (post code-review, fix pass and security audit).
**Status:** gaps_found — **2 of 7 success criteria MET**, 2 PARTIAL, 1 BLOCKED, 2 NOT MET.

**Verification method.** Direct code reading with file:line citations; **read-only queries
against the production Supabase project** (`schema_migrations`,
`information_schema.columns`, `pg_indexes`, row counts, `events`, `pipeline_runs`, the
roster); **twelve shipped functions executed in my own process** (all ten fail-closed
governance getters, the three cadence triggers, `pending_migrations`, `credible_interval`);
the full non-slow suite run in three chunks serially; and **two behavioural experiments run
against the shipped pipeline through `create_run`/`resume_run`** — an independent
replication of 06-05's evidence-gate mutation, and a noise-regime experiment the phase's own
artifacts name as untested.

Every SUMMARY, REVIEW and SECURITY claim below was treated as a hypothesis to falsify. Where
this report agrees it says what it measured itself. **Three findings are recorded nowhere in
the phase's own artifacts** and are set out under *New Findings*.

---

## The suite, measured

| Chunk | Result | Time |
|---|---|---|
| `tests/test_[a-f]*.py` | 993 passed, 12 deselected | 8:11 |
| `tests/test_[g-q]*.py` | 1153 passed, 31 deselected | 29:18 |
| `tests/test_[r-z]*.py` | 1045 passed, **12 failed**, 10 deselected | 26:10 |
| **Total selected** | **3,203** | 63:39 |

**The brief's "3,203 non-slow, 0 failing" is confirmed, and the count matches exactly.** The
12 failures are all in `tests/test_worker_launch.py` and `tests/test_tracer_pipeline.py` and
every one is a child process exiting `3221225794` = `0xC0000142` (STATUS_DLL_INIT_FAILED) —
a Windows subprocess-spawn failure under a long session, not an assertion. Re-run in
isolation: **36 passed in 10.00s.** Nothing in Phase 6 failed at any point. Recorded because
a future reader running the suite in one session should expect to see it.

---

## The distinction this document exists to make

The brief asked for proven-live to be separated from proven-against-constructed-inputs. In
this phase that separation is nearly the whole document, and there is no *proven live* row
at all.

| Tier | What is in it |
|---|---|
| **Proven LIVE** | **Nothing.** Not one number in this phase was measured from a platform. `metrics_timeseries` 0, `post_scores` 0, `posteriors` 0, `playbook` 0, `strategies` 0, `content_attributes` 0, `agent_scorecards` 0, `experiments` 0, `cost_ledger` 0. `pipeline_runs` holds 890 rows and **every one is `pipeline_type='tracer'`** — no learning run and no strategy run has ever existed. Zero `learning.*`, `strategy.promoted`, `strategy.rolled_back` or `strategy.demoted` events. The two publications ever made were deleted from the platforms; both carry `metrics_state` NULL. |
| **Proven with the production path PATCHED** | **Every criterion-1, -2, -3 and -7 proof in the repository.** `supply_governance(monkeypatch)` replaces `resolve_step_change_sensitivity`, `resolve_freeze_cycles`, `resolve_promotion_governance` and `_now` in every cycle test. It has to — all four numbers are null and refuse — and the phase says so in the helper's own docstring. It is still the same tier Phase 5's `resolve_exploration_floor` patch occupied. |
| **Proven against CONSTRUCTED inputs** | REQ-004's maturation gate; the composite, winsorization and breakout arithmetic; the reward-pool exclusion; the Beta update, credible interval and own-evidence subtraction; the shrinkage formula; the step-change detector and freeze; promotion, demotion, rollback and the CAS; the temporal split; the three single-ACCESSOR AST scans; the noise battery. |
| **Proven against production's SCHEMA to be unreachable** | The whole pipeline. Production is at migration **013**; `db.migrate.pending_migrations()` returns 014, 015 and 016. `strategy_freezes` and `posterior_folds` do not exist; `playbook.evidence_source` and `posteriors.prior_source` do not exist; `playbook.posterior_prob`, `ci_low` and `ci_high` are still NULLABLE; there is no unique index on `posteriors(scope, attribute, value)`. I executed the stepcheck stage's own first database read against production and it raises `UndefinedTable`. **Fail-closed by crash, verified rather than assumed.** |

`06-SECURITY.md`'s DV-1 — "nothing in this register has faced real or hostile input" — holds,
and this report converts one of its untested limits into a measurement.

---

## Criterion-by-Criterion Verdict

### Criterion 1: A strategy change is triggered by measured KPI data, validated on a held-out set disjoint from the posts that motivated it, and promoted

**Status: NOT MET.** Two independent reasons; the second survives the arrival of data.

*What would have to be true.* A KPI datum measured from a platform; a challenger; a holdout
that is about the challenger and disjoint from what motivated it; a promotion.

*What I checked.* Production row counts, read directly: `metrics_timeseries` 0,
`post_scores` 0, `strategies` 0. `pipeline_runs` grouped by type: `('tracer','completed',890)`
and nothing else. **No measured KPI datum exists anywhere in this repository**, so the
criterion's first clause has no subject. The phase says this in `CRITERION_EVIDENCE[1]
.not_proven` and in `NO_NUMBER_IN_THIS_PHASE_WAS_MEASURED`; I confirm it independently.

*The second reason, and it is the one that matters after data arrives.*
`_temporal_split` (`orchestrator/stages/learning_stage.py:840-857`) selects **every** scored
post under the asset or channel and splits on `matured_at >= created_at`. There is no
attribute predicate in the SQL. `run_promotion`'s `evidence_for` closure (`:978-986`) then
stamps the verdict `attribute="strategy", value=f"id:{strategy_id}"` — a label describing
what the verdict is *about*, not a filter that selected the rows. And a challenger is by
definition not `active`, so every post in the holdout was produced **under the incumbent**.

The literal words "disjoint from the posts that motivated it" *are* satisfied — the temporal
cut is disjoint by construction, and it is a better answer than a random 70/30 partition, as
the docstring argues. The sentence they sit in is not: the gate promotes a challenger on
evidence about the channel's recent form. This is CLAUDE.md's laundering shape arriving
through a promotion gate with a clean audit trail, and the security audit is right that it
cannot be fixed inside Phase 6 — `agents.hypotheses.Hypothesis` carries `claim` and
`baseline_ref` (prose), `target_kpi`, `predicted_direction`, `threshold`,
`evaluation_window_days` and an unschema'd `constraints: dict[str, Any]`, and **nothing on
it names a `content_attributes` column or value.**

**Criterion 1 cannot be MET with T-06-15 open**, independently of the data question.

---

### Criterion 2: The same system, fed pure noise at the same volume, does NOT fire a change. This negative result is as much the deliverable as the positive one

**Status: PARTIAL — met against synthetic i.i.d. noise, falsified under autocorrelated noise
at the same volume.**

This is the criterion the phase claims it closes most completely, and it is the one I spent
the most measurement on. Three separate questions.

#### (a) Is the null result an artefact of the fixture? No. I replicated the control.

The claim is that one builder produces both legs, differing in one argument, and that
removing the detector makes noise promote. I checked the structure by reading
`tests/seeded_learning.py`: `cycle_plan` is pure, the generator is drawn once in fixed order
for **every** post including the holdout, and the effect is applied afterwards as a
multiplication — so the two plans genuinely cannot diverge in any subsequent draw.
`test_the_two_fixtures_differ_in_the_injected_effect_and_in_nothing_else` asserts that field
by field. That part is as advertised.

Then I ran the mutation myself. I replaced `strategy.promotion._cleared_verdict` with a
pass-through that calls `evidence_verdict` and raises nothing — both halves of the evidence
gate removed, everything else identical — and drove the three named seeds through
`create_run`/`resume_run`:

| Seed | promoted | holdout successes | reason |
|---|---|---|---|
| 11 | **1** | 4 / 10 | — |
| 2027 | **1** | 5 / 10 | — |
| 90210 | **1** | 5 / 10 | — |

**Pure noise promoted on all three seeds with the gate removed.** The success counts (4, 5,
5) reproduce 06-05-SUMMARY's "4-5 successes of 10" exactly. The refusals in the shipped
battery are the gate refusing, not a fixture that could never have promoted. **06-05's
headline control is real and I confirm it.**

#### (b) How much does the null result discriminate? Less than it reads.

I computed the gate's promotable region myself, using the shipped `credible_interval` and
`UNINFORMATIVE_BASE`, at the battery's own `TEST_PRECISION = (0.9, 0.15)` and
`TEST_SUPPORT_THRESHOLD = 0.80`:

| n (holdout) | success counts that PROMOTE | minimum success rate | P(promote) if each post is a coin flip |
|---|---|---|---|
| 8 | 8 only | 1.000 | 0.0039 |
| **10** | **10 only** | **1.000** | **0.00098** |
| 12 | 11–12 | 0.917 | 0.0032 |
| 20 | 17–20 | 0.850 | 0.0013 |
| 30 | 25–30 | 0.833 | 0.00016 |
| 40 | 33–40 | 0.825 | 0.000021 |

**At the battery's own n = 10, the only outcome that promotes is 10 of 10.** Nine of ten is
supported (0.8333) but not sufficient (half-width 0.1655 > 0.15); zero of ten is sufficient
(0.1169) but not supported. So the negative result at this volume is the statement *"noise
did not produce ten unanimous successes"*, whose probability under a fair coin is **0.098%**.
Three seeds is a ~0.3% chance of even one firing.

Two consequences worth stating plainly. First, the null is nearly certain by arithmetic —
which is what a *good* gate looks like, so this is not an accusation, but it does mean the
observed null is a consequence of the design rather than an independent discovery about it.
Its value is as a regression, which is exactly what the phase claims for it. Second, **the
noise leg exercises only the REQ-005 sufficiency half.** For every success count from 1 to 9
the refusal must be `insufficient_evidence`; `unsupported` can fire only at 0 of 10. All six
i.i.d. runs I made refused with `insufficient_evidence`. REQ-006's ~80% support bar is never
reached by the negative leg. The test's `EVIDENCE_GATE_REASONS` frozenset accepts both and
its docstring says "which one fires is a property of the draw"; at n = 10 that is not so.

#### (c) Is it noise, or is it *this* noise? — the decisive experiment

`06-SECURITY.md` DV-1 and `CRITERION_EVIDENCE[2].not_proven` both name the limit: the battery
feeds **lognormal i.i.d. draws**, and real platform metrics are autocorrelated, seasonal and
occasionally adversarial. Both record it as untested. I tested it.

Same builder, same block sizes (10 history / 4 motivating / 10 holdout), same 68-day span,
same governance values, same `create_run`/`resume_run` path, **`effect = 0.0` everywhere and
no lift applied to any block**. The only change is the value generator: instead of
independent draws, a zero-drift AR(1) in log space, `x_t = φ·x_{t-1} + ε`, with the step
variance chosen to match the shipped marginal spread.

| Regime | seed 11 | 2027 | 90210 | 7 | 13 | 101 | **promoted** |
|---|---|---|---|---|---|---|---|
| i.i.d. (shipped) | 4/10 | 5/10 | 5/10 | 4/10 | 6/10 | 6/10 | **0 / 6** |
| AR(1) φ=0.85 | 8/10 | 4/10 | 7/10 | 2/10 † | 8/10 | 8/10 | **0 / 6** |
| random walk φ=1.0 | **10/10 ✗** | 5/10 | 8/10 | 3/10 | 8/10 | **10/10 ✗** | **2 / 6** |

† refused `channel_frozen` — the step-change detector saw a drop and froze the channel. The
freeze works in the drop direction, on a series with no drop in it.

**Two of six driftless-random-walk seeds promoted a strategy change on pure noise**, through
the intact gate, at the same volume, under the same four governance values, with nothing
injected anywhere. Under AR(1) the gate held, but three of six seeds sat at 8 of 10 — one
step from a bar that needs 10.

And the detail that ties this to the rest of the phase: **in both promoting seeds the
step-change detector DID see the exogenous level shift.** It classified it `rise`, and
CR-03's fix — correct on its own terms, because freezing a channel for improving would refuse
the promotion of the strategy that caused the improvement — means a rise is reported and
deliberately not frozen. Under T-06-15, where the holdout is the *channel* rather than the
*challenger*, an exogenous rise and a challenger's success are the same observation. The one
control that noticed the drift is the one that was told not to act on it. That is not a
defect in CR-03's fix; it is the cost of leaving T-06-15 open, and it is measurable.

**Verdict.** The negative result is genuine, reproducible, and correctly controlled — I
confirmed all three. It is a statement about **lognormal i.i.d. draws**, and i.i.d. is the
one noise model under which this gate structurally cannot fire, because success is a rank
against the post's own channel and independent draws rank at chance. Say it plainly:
**criterion 2 is met against synthetic noise, not met against noise of the shape the
criterion's own purpose implies.** My regimes are synthetic too — this does not show the gate
fails on real data, it shows the null does not survive the first step toward realism, which
is precisely what "as much the deliverable as the positive one" was written to protect
against.

---

### Criterion 3: Rolling back the promoted change restores the prior active strategy version as a data operation — no re-derivation — and rollback frequency is recorded as a health metric

**Status: MET at mechanism level.** The only criterion here whose full sentence does not
need platform data, because a rollback *is* a pure data operation over `strategies`.

*What I checked.* `rollback_strategy` (`strategy/promotion.py:816`) walks
`parent_version_id`, flips two statuses through the shared `_swap` compare-and-swap and
writes one event. It is proven by **route**, not by values —
`test_rollback_is_two_status_flips_and_an_event_and_nothing_else` records the statements
executed and their order through a delegating connection, and
`test_rollback_computes_nothing_because_there_is_nothing_to_compute_with` asserts no belief
table is touched. That is the right shape: a rollback that re-derived the correct values
would leave a database indistinguishable from a correct one.

The health-metric clause is genuinely **wired**, and it is the one of 06-REVIEW WR-02's five
unwired mechanisms that the fix pass closed: `_rollback_health`
(`learning_stage.py:1073-1167`) calls `rollback_rate` after every decision in `run_promotion`
is made and writes it to `output_json`. Nothing branches on it, which is why wiring it was
safe. An empty window records `RollbackRateUnmeasurable` rather than a comforting 0.0 —
correct, and REQ-023's own warning is that near-zero reads as health.

*Two caveats, neither of which unseats the verdict.* `rollback_strategy` has **no production
caller and no operator entry point** — `ops/` contains no rollback command, so today it is
invocable only from a Python REPL. That is deliberate (an unattended job that withdrew
strategies on its own judgement is an elevation of privilege) but "an operator can roll back"
is currently a claim about a library function. And no real promotion has ever been rolled
back, because none has happened.

---

### Criterion 4: A day-2 TikTok post cannot reach `post_scores`; a safety pull on the same post succeeds

**Status: MET at mechanism level.** A refusal property, provable without platform data, and
the proof is a wall rather than a path.

*What I checked.* `score_publication` (`learning/scoring.py:918-1005`) raises
`SafetyExcluded` first, then `NotYetMatured` at `:950` — **before** `_latest_reading`,
**before** `_comparator_values`, and before `write_post_score`. The window comes from
`maturation_window_days(platform)`, imported from `metrics/collector.py`, never restated.
`write_post_score` (`learning/scorecards.py:253`) is the **only** `INSERT INTO post_scores`
in the tree, and `score_publication` is its only caller — so this is a single door with the
gate in front of it, not one guarded path among several.

*What I add.* Production has **no TikTok channel at all** (`channels` holds one Instagram
channel on asset 1 and one Instagram plus one Facebook on asset 6), so no real day-2 TikTok
post has ever been offered to the scorer. And today nothing can reach `post_scores` by any
route: `write_post_score` writes `negative_signal_unmeasurable`, a column migration 014 has
not applied. Both facts strengthen the refusal rather than weaken it.

---

### Criterion 5: A thin channel's posterior sits between its own raw rate and the pooled rate, while a channel with strong consistent contrary evidence is not shrunk to the pool

**Status: NOT MET.** The arithmetic is right and it is not about channels.

*What I checked, against the production schema rather than the tests.* `posteriors` has
columns `id, scope, attribute, value, alpha, beta, n_obs, updated_at`. **There is no channel
key and no platform key.** Two different channels holding a belief about the same
`attribute=value` are the same row. `run_posteriors` writes `scope='global'` on every row it
writes and says so in its docstring. So 06-03's "thin channel" and "strong channel" are two
attribute **values** standing in for two channels — a faithful test of `w = n/(n+k)` and not
a test of the requirement's subject. The phase states this in
`CRITERION_EVIDENCE[5].not_proven`; I confirm it from the live schema.

Two further blockers: `shrunk_rate` (`learning/posteriors.py:752`) has **zero production
callers**, and `pooling_shrinkage_k` is null — I executed `get_pooling_shrinkage_k()` and it
raises `ShrinkageStrengthNotSet`. `shrunk_rate` also refuses when no parent belief exists,
and since every writer writes the parent scope, there is nothing below `global` to shrink.

---

### Criterion 6: A safety-gate failure removes a post from the reward pool entirely; a high-engagement post carrying a negative-signal flag does not reinforce its attributes

**Status: PARTIAL.** Clause one is closed at mechanism level; clause two has no input and
never can have, with the connectors this system has.

*Clause one.* `SafetyExcluded` is raised at `learning/scoring.py:932` reading Phase 3's
verdict off `content_variants.qa_json`, **before** REQ-004's gate and before any metric is
touched. No `post_scores` row is written — not a smaller one. The exclusion fires even on an
unmatured post, which is right: waiting ten days changes nothing about a failed gate. MET.

*Clause two.* The veto exists at the fold, removes flagged rows entirely and before
winsorization (so a vetoed spike cannot even set the cap), and is asserted on posterior
deltas rather than pool membership — a real proof of a real mechanism. **But
`negative_signal_flag` is a literal `False` at the only writer** (`learning/scoring.py:1003`),
beside `negative_signal_unmeasurable=True` at `:1004`. The only place in the tree where the
flag becomes true is a test's hand-written `UPDATE`. The bridge provider's documented
analytics carry no unfollow, see-less, sentiment or report field; a second source — Meta's
Graph API negative feedback — was checked against primary docs during this phase, found
false, and withdrawn. **That withdrawal is the right call and it should not be re-litigated
from memory.** The typed absence is the honest ship; the criterion is still half unmet.

---

### Criterion 7: An injected platform step-change freezes strategy updates for that channel for the defined window

**Status: BLOCKED.** The mechanism is genuinely proven across the state-machine seam; three
things stand between it and the criterion, and the first is not an operator item.

*The mechanism is real and I did not have to take it on trust.*
`test_a_freeze_written_by_stepcheck_blocks_the_same_runs_promotion` drives one run through
`create_run`/`resume_run`, and the freeze the run **wrote** is the freeze the run **read** —
a seam a pair of isolated unit tests cannot cover. My own probe corroborated it accidentally:
under AR(1) seed 7 the detector found a drop, froze the channel, and the promotion stage
refused with `channel_frozen`. The classification rule (`_classify`,
`learning/step_change.py:650`) groups by `(platform, direction)` and requires **two distinct
assets**, which is the right boundary — two channels of one asset falling together is one
brand's bad month.

*Blocker 1 — there is nowhere to write a freeze.* `strategy_freezes` is created by migration
014, which is pending. I executed the stepcheck stage's own first database read against
production:

```
SELECT count(*) FROM strategy_freezes WHERE released_at IS NULL
  -> UndefinedTable: relation "strategy_freezes" does not exist
```

That call sits on `run_stepcheck`'s **early-return path**, so the learning pipeline
dead-letters on its third stage the moment `learning_trigger_enabled` is flipped, with or
without data. Fail-closed by crash, measured rather than reasoned.

*Blocker 2 — "the defined window" is defined nowhere.* `get_step_change_sensitivity()` raises
`StepChangeSensitivityNotSet`; `get_step_change_freeze_cycles()` raises `FreezeWindowNotSet`.
Both were executed. Every proof in the phase supplied `3.0` and `2` as test arguments.

*Blocker 3 — no series.* `_eligible_channels` needs 60 days of `metrics_timeseries` per
channel and production holds zero rows.

*Two open behaviours worth carrying forward.* WARN-4 is confirmed in the tree:
`active_freeze`'s docstring says a second break extends a freeze, and the only production
caller skips an already-frozen channel, so through that path it cannot. WR-13 is open: neither
`_eligible_channels` nor `_channel_verdict` bounds `max(collected_at)`, so a channel whose
collection stopped months ago carrying a drop in its final window is re-detected, frozen,
expired and re-frozen forever.

---

## New Findings — recorded nowhere in this phase's own artifacts

### NF-1 — the CR-02(iii) minority guard counts a different population from the one the ranks came from, so CR-02(c)'s steady state is still reachable and still silent

CR-02(c) is the review's deepest finding: success is a percentile rank against a population
the holdout is a member of, so once the holdout fills the comparison window its success rate
is pinned near 0.5 and REQ-006's ~0.80 bar becomes unclearable — returning `unsupported`
forever, with a clean audit trail claiming the evidence was sufficient and against the
challenger. The fix pass closed part (iii): `_require_holdout_is_a_minority` now refuses by
name. **It does not cover the case CR-02(c) described.**

The ranks come from `_comparator_values` (`learning/scoring.py:840-887`), whose SQL filters
`p.published_at >= now - COMPARISON_WINDOW_DAYS` (90 days) **and** `i.kind = %s`. The guard
(`:1636-1648`) counts:

```sql
SELECT count(*) FROM post_scores s JOIN publications p ON p.id = s.publication_id
 WHERE p.channel_id IN (...) AND s.composite_score IS NOT NULL
```

**No date predicate and no `kind` predicate.** Its pool is every scored post the channel has
ever had, of any kind. Writing `H` for scored posts before the challenger and `K` for after,
the guard passes iff `2K ≤ H + K`, i.e. **iff `K ≤ H`** — while the degenerate regime begins
as soon as `K` covers 90 days. On any channel with more than ~90 days of scored history
before the challenger was created, there is a long interval in which the ranks are computed
almost entirely against holdout posts and the guard is silent. At four posts a week that is
from month 3 after challenger creation until roughly the point where post-challenger volume
overtakes all prior history.

The guard's own docstring names the approximation and calls the direction "safe" — safe
meaning it never refuses a healthy holdout. For a guard whose purpose is to refuse a
regime in which the answer has inverted, the direction it errs in is the other one. **The
consequence — that CR-02's named steady state passes the guard on any mature channel — is
stated in no artifact.** The cheap repair is to add the same two predicates the comparator
query uses.

### NF-2 — at the battery's own n, only unanimity can promote, and the negative leg therefore never exercises REQ-006's support bar

Set out with the table in criterion 2(b). At n = 10 the promoting set is `{10}`; success
counts 1–9 can only produce `insufficient_evidence`, and `unsupported` requires 0 of 10.
`EVIDENCE_GATE_REASONS` accepts both and the file's comment says which fires "is a property
of the draw"; at this volume it is a property of the arithmetic. All six i.i.d. runs I made
refused with `insufficient_evidence`. The claim "the refusals name the evidence gate" holds;
the narrower true statement is that they name **one half** of it.

### NF-3 — six requirement checkboxes disagree with their own status rows

`.planning/REQUIREMENTS.md` carries `- [x]` for REQ-004, REQ-005, REQ-006, REQ-019, REQ-022,
REQ-023 and REQ-024, while each of their rows in the status table reads **Partial**. REQ-020
was correctly downgraded to `- [~]` on 2026-09-07 because one verification clause is
unreachable in production. REQ-006 is in exactly that position and was not downgraded: its
verification text *requires* `playbook.posterior_prob`, `ci_low` and `ci_high` to be NOT
NULL, and I read the production schema — all three are still nullable. Its second clause
("surfaced to agent context labelled as a hypothesis") is served by
`render_for_agent_context`, which has **zero production callers**. REQ-024's row is Partial
against a table that does not exist in production. The checkbox is what a reader scans.

---

## Disposition of the new findings — 2026-09-08

Recorded here rather than in a fresh document, because a verification whose findings are closed
somewhere else is a verification a later reader will trust for the wrong reason.

**NF-1 — CLOSED IN CODE.** `_require_holdout_is_a_minority` now counts the pool with the ranks'
own predicates: same channel, same `kind`, inside the trailing `COMPARISON_WINDOW_DAYS`, scored —
a mirror of what `_comparator_values` actually selects — and it compares **per kind**, because a
still image and a thirty-second video do not share a distribution and therefore do not share a
majority test. The finding's arithmetic was exact: against an all-time all-kind count the guard
reduced to `post_challenger <= pre_challenger`, so it was quietest in precisely the steady state
its own docstring names. `HoldoutNotAMinority` now carries the `kind` it refused on, and the stage
records it in `output_json`.

**NF-2 — ACKNOWLEDGED, NOT CLOSED, AND IT SHOULD NOT BE.** At n=10 the only promoting outcome is
10/10 and P(promote | coin-flip) = 0.098%. That is a true and useful characterisation of what the
negative leg proves — it exercises REQ-005's sufficiency half and never reaches REQ-006's support
bar — but the fix is a larger battery, and a larger battery is a cost decision on a test that
already runs in the standing suite. Left named rather than quietly widened.

**NF-3 — CLOSED, AND THE FINDING ITSELF NEEDED ONE CORRECTION.** Its header says six and its body
lists **seven**: REQ-004, 005, 006, 019, 022, 023, 024. Checked one by one against the status
table — **REQ-004's row reads "Met (06-01)", not Partial.** It carries a caveat (*proven against
CONSTRUCTED rows*), which is true of most of this phase and is not the same as a Partial verdict.
So the real set is **six**, matching the header and not the list: REQ-005, 006, 019, 022, 023, 024.
All six are now `[~]`.

Two things were added that the finding did not ask for and that are the reason it happened:

- **`[x]`, `[~]` and `[ ]` had no legend anywhere.** `[~]` had been used exactly once, explained
  inline under REQ-020. A private convention is how six requirements came to read as complete to a
  milestone audit. `.planning/REQUIREMENTS.md` now defines all three at the top, and states which
  side wins when the checkbox and the table disagree: **the table is right and the checkbox is the
  bug.**
- **REQ-006's note carries all three failing clauses**, not just the null key — the nullable
  `playbook` columns and the zero-caller `render_for_agent_context` came from this finding and are
  the substantive half of it.

**Criterion 2's noise-model result — RECORDED, NOT FIXED.** Filed in WINDOWS. Widening the standing
battery to AR(1) and random-walk regimes would turn a green regression red on the day it lands, and
the honest reading is that this is a **known limit of the negative proof**, not a defect to paper
over: the criterion holds against i.i.d. draws and does not survive a change of noise model. The
composition it exposed — the step-change detector saw the drift and classified it a `rise`, CR-03
reports rather than freezes a rise, and under T-06-15 an exogenous rise and a challenger's success
were the same observation — is materially narrowed by T-06-15's closure, since the holdout is now
attribute-filtered and a platform-wide lift no longer arrives as a challenger's evidence. **Narrowed
is not closed.** It wants a re-run against the new gate before anyone calls it gone.

---

## Requirements Coverage

| Requirement | Checkbox | Status row | My verdict | Evidence |
|---|---|---|---|---|
| REQ-004 maturation | `[x]` | Partial | **MET (mechanism)** | Gate at `scoring.py:950` before any read or write; `write_post_score` the single door |
| REQ-005 evidence threshold | `[x]` | Partial | **PARTIAL** | Threshold is variance-derived with no laundered constant (verified: `first_sufficient_n` computes from the series); `evidence_thresholds` is `{}` and `get_evidence_precision` raises. "Observations of the relevant attribute" is unmet — T-06-15 |
| REQ-006 posteriors not claims | `[x]` | Partial | **PARTIAL** | Typed `PlaybookEntry` with no `__bool__`/`__len__`; Rule R forbids a statistical read outside the accessor. But the NOT NULLs are **not in production**, nothing writes `validated`, `is_a_rule_in_force` raises, and no reader has a production caller |
| REQ-007 no self-grading | — | (Phase 5) | **PARTIAL** | The row-keyed refusal is real; `write_agent_scorecards_for_period` has no production caller, so no scorecard is ever written |
| REQ-019 composite guardrails | `[x]` | Partial | **PARTIAL** | Safety exclusion total and correctly ordered; the negative-signal veto's input is a hardcoded `False` |
| REQ-020 percentile scoring | `[~]` | PARTIAL | **PARTIAL** | Correctly downgraded already. `retier_channel` unwired, no follower count exists |
| REQ-022 hierarchical pooling | `[x]` | Partial | **NOT MET** | No channel key in `posteriors`; `shrunk_rate` unwired; `pooling_shrinkage_k` null |
| REQ-023 promotion/demotion/rollback | `[x]` | Partial | **PARTIAL** | One threshold symbol, both directions, structurally asserted — genuinely good. `demote_strategy` deliberately unwired, and the reason is honest: with T-06-15 open it would withdraw essentially every active strategy. Rollback MET; symmetry unwired |
| REQ-024 step-change freeze | `[x]` | Partial | **BLOCKED** | No `strategy_freezes` table in production; both numbers null |

**On `demote_strategy` staying unwired:** this is the right call and it deserves saying. The
asymmetry REQ-023 forbids is real and present — promotion is wired, demotion is not — but
wiring demotion today would be worse, because `_cleared_verdict(adopting=False)` withdraws
when the posterior is *not* supported, and CR-02(c) leaves that posterior near 0.5 wherever
it is measurable. The fix is T-06-15, not a second call site.

---

## Anti-Patterns and Open Findings in the Tree

| File | Finding | Severity | Impact |
|---|---|---|---|
| `learning/scoring.py:1636-1648` | **NF-1** — minority guard's pool has no date or `kind` predicate | 🛑 Blocker | CR-02(c)'s steady state passes the guard on any mature channel |
| `orchestrator/stages/learning_stage.py:840-857` | T-06-15 — holdout not attribute-scoped | 🛑 Blocker | Criterion 1 unmeetable; criterion 2's null fragile |
| production schema | 014/015/016 pending | 🛑 Blocker | Pipeline dead-letters; six mitigations exist only in the suite's DB |
| `learning/playbook.py:228-246` | WR-03 — append-only *and* write-only, always `hypothesis` | ⚠️ Warning | `is_a_rule_in_force` can never return True; twelve contradictory rows per attribute-value per year |
| `learning/scoring.py:186-199, :1600` | WR-04 / WARN-7 — `SUCCESS_PERCENTILE`'s justification transferred to a different quantity | ⚠️ Warning | Small empirically (i.i.d. leg lands 4-6/10) and inside the gate that decides promotions |
| `learning_stage.py:325-343` | WR-12 open — `_stage_output` returns `{}`; no `scoring_output_present` | ⚠️ Warning | A lost handoff and a quiet month are indistinguishable |
| `learning_stage.py:506-513`, `step_change.py:362-370` | WR-13 open — no recency bound | ⚠️ Warning | A dead channel is frozen forever on data six months stale |
| `step_change.py:864-883` | WARN-4 — docstring says a second break extends a freeze; the caller skips frozen channels | ℹ️ Info | Documentation drift in a governance path |
| `.claude/settings.json` | No `permissions.deny` for `config/invariants.yaml` | ⚠️ Warning | REQ-008's headline is broader than its enforcement; the build harness is uncovered |

No `TBD`, `FIXME` or `XXX` markers appear in the phase's files.

---

## What the phase got right, and it is not a small list

Stated because a report this negative should say what it is not saying.

- **The honesty apparatus is the best in this project so far.** `CRITERION_EVIDENCE` requires
  a `not_proven` field with no default; `NO_NUMBER_IN_THIS_PHASE_WAS_MEASURED` says the
  sentence no individual fixture can see; `PHASE_6_REFUSALS` is an inventory that is
  *executed*, keyed by getter rather than by null value so `{}` is visible where a null scan
  is not; the criterion map is **parsed off ROADMAP.md** rather than transcribed. I found
  nothing laundered anywhere in this phase — every gap I identified independently was already
  named in a docstring, a `not_proven` field or the security audit, except the three under
  *New Findings*.
- **The refusals are real.** All ten governance getters raise, executed in my process. Every
  proof that needed a number supplied it explicitly at a call site that says so.
- **`resolve_promotion_governance` returning `(None, None)` is a genuinely good design.** It
  keeps `get_evidence_precision` at exactly one production caller, and a control test caught
  the first draft that broke it.
- **The five Criticals are fixed in the tree**, not in the commit message. CR-01's
  `posterior_folds` natural key, CR-02(iii)'s named refusal, CR-03's `FREEZE_DIRECTIONS`,
  CR-04's zero-MAD refusal, CR-05's unique index, and WR-07's per-channel retry that
  deliberately shrinks the batch rather than splitting it — all present and all reasoned in
  their own docstrings.
- **The fixture resize (`SPAN_DAYS` 47 → 68) was the right response** to discovering that a
  stage could not run, and the test now asserts positively that the stepcheck stage judged
  the channel — so a future shortening fails rather than quietly narrowing "end to end".

---

## Gaps Summary

Phase 6 built the learning loop's mechanism carefully, documented its own limits better than
any phase before it, and **was executed before the precondition its own roadmap entry names**
— "enough accumulated real post data for the windows to have closed". Production holds zero
KPI observations of any kind and has never run a single learning or strategy pipeline. Every
number in the phase was invented by a fixture.

Two criteria are met, both of them properties of code rather than claims about the world: the
maturation refusal (4) and the rollback data operation plus its health metric (3). Two are
partial: the noise negative (2) and the reward-pool guardrails (6). Three are unmeetable
today: the triggered-and-validated promotion (1), hierarchical pooling across channels (5),
and the step-change freeze (7).

The single most consequential open item is **T-06-15**, and this verification adds a second
reason to close it. It was already known to make criterion 1 unmeetable. It also makes
criterion 2's negative result fragile: because the holdout is the channel rather than the
challenger, any exogenous drift in the channel's numbers reads as the challenger working —
and I measured that, with two of six driftless-random-walk seeds promoting a strategy change
on pure noise through the intact gate. In both of them the step-change detector saw the
drift, classified it a rise, and correctly declined to freeze.

Nothing here is dangerous today. `learning_trigger_enabled` is false, all ten governance
numbers refuse, and the schema is four migrations behind so the pipeline crashes rather than
runs. The ordering is the whole safety story and it must be written where an operator will
read it: **migrate 014 → 016 first, then set the numbers, and do not flip the trigger until
T-06-15 has a disposition.**

---

_Verified: 2026-09-08 at `03034d8`_
_Verifier: Claude (gsd-verifier)_
_Probes run in this session: 10 governance getters executed; 3 cadence triggers read;
`pending_migrations()` executed against production; 4 production schema probes; the gate's
promotable region computed from the shipped `credible_interval` at n = 4…40; the evidence-gate
mutation replicated over 3 seeds; 18 pipeline runs over 3 noise regimes × 6 seeds. Scratch
probe module deleted; working tree unchanged._
