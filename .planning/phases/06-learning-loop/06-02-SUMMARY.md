---
phase: 06-learning-loop
plan: 02
subsystem: learning
tags: [req-005, req-019, req-020, evidence-threshold, closed-type, fail-closed, ast-scan, mutation-testing, typed-absence, constructed-data]
status: complete

requires:
  - phase: 06-learning-loop
    provides: "06-01's learning/posteriors.py (PosteriorRecord with prior_alpha/prior_beta/n_obs provenance, exact Beta credible_interval, update_posterior as the only writer); learning/scoring.py's REQ-004 gate and [0,1] composite; config/settings.py get_evidence_precision and get_account_tier_boundaries; migration 014's post_scores.negative_signal_unmeasurable; orchestrator/stages/learning_stage.py's four registered stages"
  - phase: 05-agent-team-and-strategy-cascade
    provides: "tests/test_correlation_audit.py's AST literal-scan pattern and its teeth test; tests/test_permission_discipline.py PRODUCTION_PACKAGES; agents/hypotheses.py THRESHOLD_RANGE as the [0,1] cross-phase contract; the test-scoped-governance-value convention"
  - phase: 03-generation-pipeline
    provides: "generation/qa_gates.py GATE_ORDER, COMPLIANCE_KEY, all_passed and the GateResult.to_json verdict shape written to content_variants.qa_json"
  - phase: 04-research-engine
    provides: "connectors/fakes/fake_zernio.py ANALYTICS_FIELDS and INSTAGRAM_ANALYTICS_FIELDS -- the captured field list that is the EVIDENCE for REQ-019's absent signal source"
provides:
  - "learning/evidence.py: REQ-005's variance-derived stopping rule; OwnEvidence as a CLOSED type the gate accepts instead of a PosteriorRecord; evidence_verdict as the single threshold-consultation symbol 06-04's promotion AND demotion both import"
  - "learning/scoring.py: REQ-019's brand-safety floor (SafetyExcluded, read from Phase 3's verdict) and negative-signal veto (build_reward_pool), winsorize-before-update via injectable seams (fold_scored_publications), REQ-020's breakout rate, reach-based engagement rate and tier-relative benchmarks"
  - "tests/test_learning_evidence.py: the AST literal scan with teeth, the closed-type proofs, and the get_evidence_precision single-caller scan derived from disk"
affects: [06-03, 06-04, 06-05]

actuals:
  # chars/4 over the five files actually changed (199,877 chars), the same scale
  # the estimate used. Estimate was 55,000 with confidence low -- a ~9% under-run,
  # and not because the work was smaller: the mutation battery produced no
  # survivors and therefore no new tests, and that saving was spent on a fourth
  # commit fixing an architectural violation the full suite caught.
  tokens: 50000
  tasks: 3
  commits: 4

tech-stack:
  added: []
  patterns:
    - "a CLOSED type as the gate's only input: OwnEvidence carries no blended parameters at all and is constructible in exactly one place, enforced by a module-private construction token, so the wrong read is a TypeError rather than a rule a caller must remember"
    - "the subtraction and its audit in the SAME function, so a mutation that removes the subtraction breaks the audit and fails loudly instead of quietly clearing a threshold"
    - "a threshold as a STOPPING RULE parameterized by an operator precision target, so the count falls out of the data's own variance and no count literal exists to launder"
    - "an AST literal scan whose whitelist is by VALUE (0, 1, 2) over the whole parsed file, with a planted-function test proving the scope comes from disk rather than a maintained list of names"
    - "injectable seams on BOTH sides of an ordering requirement, so a test records the order rather than inferring it -- test_generation_cost_ledger's outbox technique applied to winsorize-before-update"
    - "a typed absence that FAILS if the absence ends: a test asserts the provider's captured field list still contains no negative signal, so the gap gets revisited deliberately rather than silently"
    - "a degradation LABELLED on the record (Benchmark.basis + reason) rather than inferred from a null, so 'we compared against the wrong population' is never silent"

key-files:
  created:
    - learning/evidence.py
    - tests/test_learning_evidence.py
  modified:
    - learning/scoring.py
    - tests/test_learning_scoring.py
    - orchestrator/stages/learning_stage.py

key-decisions:
  - "THE GATE DOES NOT ACCEPT A PosteriorRecord. Operator direction mid-plan, and it changed the design: 'read the own-evidence interval, never the blended one' was a rule a caller had to remember, and four previous controls in this project failed exactly that way (the single writer that had to become a single ACCESSOR, the delimiters that had to refuse forgery, the band that bounded its input instead of its output, the scanner whose package list stopped covering a package). evidence_verdict now takes OwnEvidence -- no blended alpha/beta on it in any form -- built only by own_evidence(), guarded by a construction token. A blended posterior at the call is a TypeError"
  - "The provenance audit lives INSIDE own_evidence(), beside the subtraction, and that placement is load-bearing rather than tidy. n_obs and the own-evidence mass are equal by construction under update_posterior/seed_prior, so a version of the function that skipped the subtraction immediately disagrees with n_obs and raises. Measured: mutation (b1) produced EvidenceProvenanceBroken naming the 18.0 mass against n_obs=0, not a wrong number"
  - "threshold_met is `observed_halfwidth <= target` and deliberately carries NO `n_obs > 0` conjunct. That conjunct would be redundant (own evidence at n_obs=0 is Beta(1,1), the widest interval there is) and would MASK mutation (b): a blended-interval gate would still refuse the competitor prior for the wrong reason, and the test would go green on a defect. The redundant check would have made the suite worse"
  - "The AST scan whitelists 0, 1 and 2 BY VALUE over the whole file, module level included. That is why own_evidence uses math.isclose rather than a tolerance literal -- a whitelist with room in it is a place to hide, and a smuggled count is likelier to arrive as a module constant than as an inline comparison"
  - "A MISSING qa_json verdict is NOT a safety failure, deliberately asymmetric with qa_gates.all_passed. That function requires every gate present and passing because it decides is_selected and 'we never checked' must not select. The reward-pool gate asks whether a RECORDED FAILURE exists; treating absence as failure would silently drain the pool of every pre-Phase-3 publication, and silent draining is the failure no test would ever surface as an error"
  - "A safety-failed publication is EXCLUDED even while unmatured, not deferred. Waiting ten days changes nothing about a failed gate, and a deferral is a row that comes back"
  - "The fold moved OUT of orchestrator/stages/learning_stage.py into learning/scoring.py. REQ-019's two guardrails have to hold at the boundary where a score becomes a belief, and a guardrail implemented in an orchestration body is a guardrail the next caller does not get. This is a fourth file beyond the plan's files_modified, and the reason is the requirement rather than convenience"
  - "The reward signal that gets winsorized is composite_score, and the success flag is computed from the WINSORIZED value. That is what makes the capping do anything: PublicationScore.is_success (uncapped, per-post) and the fold's success (capped) are allowed to disagree, and the disagreement IS the guardrail. [ASSUMED] -- the brief gives the 1-5% band [E] for 'trend inputs' and does not say what a reward signal is"
  - "negative_signal_flag ships with NO PROXY and a test that fails if the absence ends. Zernio's documented analytics carry no unfollow, see-less, sentiment or report field; the veto mechanism is real and total, the source is absent, and RESEARCH A6's comment-sentiment substitute is an operator decision this plan does not make"
  - "No follower count exists anywhere in this system -- checked across the schema, every connector and every metrics field. retier_channel therefore takes the count from its CALLER rather than inventing a source, and the absence is recorded in the module beside the negative-signal one"
  - "percentile_rank stays SAME-CHANNEL (REQ-020's own verification text) and the tier-relative figure is a SEPARATE Benchmark record. The two answer different questions -- 'how did this do for us' and 'how did this do for accounts our size' -- and collapsing them would lose the first the moment the second became available"

metrics:
  duration: "~3h"
  completed: 2026-09-07
  suite_before: 2951
  suite_after: 3011
---

# Phase 6 Plan 02: The Evidence Gate and the Reward Guardrails — Summary

REQ-005's threshold became a function of the data instead of a number, REQ-019's two exclusions
became total and mutation-proven, and the one input the gate could have misread became a type it
cannot be handed.

**Everything below runs on CONSTRUCTED rows.** Production holds zero `metrics_timeseries`, zero
`post_scores`, zero `posteriors` and zero `playbook` rows (verified 2026-09-06), and both
publications this system ever made were deleted from the platforms. No crossing point, no reward,
no percentile in this plan is evidence about content. It is evidence about mechanism.

## What was built

**`learning/evidence.py` — REQ-005 as a stopping rule.** The operator sets a precision target per
KPI, `(credible_level, target_halfwidth)`, and the threshold `n*` is whatever `n` that attribute's
own data needs before its own credible interval is that narrow. Measured against constructed
series at a test-scoped `(0.9, 0.15)`:

| Constructed series | Variance | Crosses at |
|---|---|---|
| all successes | 0 (lowest) | **n = 8** |
| alternating | 0.25 (highest) | **n = 28** |

That gap **is** "derived from the attribute's own observed variance". It also lands a coin-flip
attribute in the brief's "~20-30" neighbourhood without 20, 25 or 30 existing anywhere in the
module — which is the point, because a constant that happens to match is invisible to every
behavioural test (06-RESEARCH Pitfall 4, and mutation (a) below demonstrates it exactly).

**`learning/scoring.py` — REQ-019's two total exclusions and REQ-020's remaining breadth.** The
brand-safety floor reads Phase 3's verdict off the selected variant and refuses before REQ-004's
gate and before any metric is touched. The negative-signal veto sits at the fold and removes
flagged rows entirely — before winsorization, so a vetoed spike cannot even set the cap for
everyone else. Winsorization runs before the update and the order is *recorded*, not asserted.
Breakout rate is a second number beside the median composite. Engagement rate is reach-based with
the basis on the record. Tier re-classification moves the comparison set.

## The design change the operator directed, and what it bought

The plan said the gate must read the own-evidence interval `(alpha - prior_alpha, beta -
prior_beta)` and never the blended one. Mid-plan the operator pointed out that this is a rule a
caller has to remember, and that four controls in this project have already failed that way.

So `evidence_verdict` does not accept a `PosteriorRecord` at all. It accepts `OwnEvidence`:

- carries the own-observation counts and **no blended parameters in any form** — a field holding
  them would be a field somebody eventually reads;
- constructible in exactly one place, `own_evidence()`, enforced by a module-private token
  (`tests/test_prompt_delimiter_forgery.py`'s precedent: a marker that refuses forgery beats one
  that documents it);
- handing the gate a `PosteriorRecord` is a `TypeError` naming the reason.

What it bought is visible in the mutation results. Under the old design, mutation (b) would have
produced a *plausible wrong number*. Under this one it produces `EvidenceProvenanceBroken` naming
the 18.0 own-evidence mass against `n_obs=0` — because the subtraction and the audit that checks it
live in the same function, so removing one breaks the other. The defect cannot be quiet.

One thing I deliberately did **not** do: `threshold_met` carries no `n_obs > 0` conjunct. It would
be redundant (own evidence at `n_obs=0` is Beta(1,1), the widest interval there is) and it would
have **masked mutation (b)** — a blended-interval gate would still have refused the competitor
prior, for the wrong reason, and the test would have gone green on a live defect. The redundant
safety check would have made the suite worse.

## Mutation battery — five mutations, five killed, zero survivors

Each applied, run, and reverted. Failure messages were read, not just the colour.

**(a) Replace the derived threshold with a fixed count that matches a passing case.**
`threshold_met=evidence.n_obs >= 8` (8 being the measured low-variance crossing point).

> **28 of 30 tests stayed GREEN.** Killed only by
> `test_no_numeric_count_literal_exists_in_the_derivation_module` and
> `test_the_literal_scanner_catches_a_count_planted_in_the_real_module`:
> `AssertionError: learning/evidence.py carries non-structural numeric literals ['8']`

This is the plan's prediction landing exactly, and it is the whole argument for the scan. Every
behavioural proof — below-refuses, above-clears, the single-post pair, the competitor-prior gate,
small-n — passed against a hardcoded constant. Only the structural check saw it.

**(b1) Remove the subtraction so the gate consults the blended posterior.**
`own_alpha = record.alpha; own_beta = record.beta`, audit left in place. 4 failed / 26 passed.

> `test_a_confident_competitor_prior_cannot_clear_the_gate_at_zero_own_observations` —
> `EvidenceProvenanceBroken: posterior hook_type='question' claims n_obs=0 but its own-evidence
> mass is 18.0 ... or the prior was never subtracted. This gate refuses rather than measuring
> evidence whose origin it cannot account for.`

**(b2) Remove the subtraction AND defeat the audit** — the full defect, so the gate silently reads
the blended interval. 6 failed / 24 passed.

> `test_a_confident_competitor_prior_cannot_clear_the_gate_at_zero_own_observations` —
> `AssertionError: a competitor-seeded prior with a 0.85 mean and a live interval of [0.685, 0.955]
> cleared an OWN-evidence gate at n_obs=0. That is CLAUDE.md's named worst failure reached through
> arithmetic.`
> The verdict object in the failure output: `n_obs=0, posterior_prob=0.85,
> observed_halfwidth=0.1256685857647426, target_halfwidth=0.15, threshold_met=True`.

**(c) Change the negative-signal veto to a 0.5 down-weight.** Flagged rows kept in the pool with
their reward halved. 2 failed / 57 passed.

> `test_a_flagged_post_contributes_zero_observations_to_the_posterior` — `assert 4 not in {1,2,3,4}`
> `test_a_down_weighted_veto_would_be_visible_in_the_deltas` — `assert (4.0, 1.0, 3) == (5.0, 1.0, 4)`

Red on the **posterior deltas** (alpha 4→5, n_obs 3→4), which is what the plan asked for: a count
assertion alone would not distinguish a weight from a removal.

**(d) Move winsorization after the posterior fold.** 2 failed / 57 passed.

> `test_winsorization_runs_before_the_posterior_update` —
> `AssertionError: ['update', 'update', 'update', 'update', 'update', 'update'...` (the recorded
> call order, with every update ahead of the capping)
> `test_the_winsorized_reward_decides_success_not_the_raw_one` —
> `AssertionError: the top 5% must be pulled down to the body before success is decided.
> Obtained: 0.99, Expected: 0.1`

**(e) Silently reuse the previous tier when the boundaries are unset.** 1 failed / 58 passed.

> `test_the_tier_path_refuses_while_the_boundaries_are_unset` —
> `Failed: DID NOT RAISE TierBoundariesNotSet`

**No survivors, so the mutation battery itself added no tests.**

## What the full suite caught that the targeted runs could not

The first full-suite run after Tasks 1–3 came back **1 failed / 3,003 passed**:

> `tests/test_no_text_render_bypass.py::test_a_phase_five_package_cannot_reach_a_renderer[learning]`
> — `AssertionError: learning/ now reaches the generation package: {'learning/scoring.py': ['generation.qa_gates']}`

Reading Phase 3's QA verdict needs the gate names, and `from generation.qa_gates import GATE_ORDER,
COMPLIANCE_KEY` is the obvious way to get them without restating a list. It is also an
**architectural violation**, and the tripwire is right: that import graph is the *checkable ground*
for leaving `learning/` out of REQ-025's `SCANNED_PACKAGES` — a module that cannot import
`generation` cannot hand text to an image model. An import that wanted five strings would have
dragged the whole package into the scanned set.

The fix reads the verdict keys **off the stored `qa_json` row**, which is strictly better than the
import rather than a concession to it: a sixth gate added upstream is honoured the moment a row
carries one, with nothing to keep in step. `skipped` verdicts are excluded from the report, because
`run_gates` marks every gate after a failure as `passed=False, skipped=True` and naming five
failures for one buries the one that fired. The imported list still appears **in the test**, where
it is legal, so the per-gate exclusion is parametrized over `GATE_ORDER + COMPLIANCE_KEY` and the
two definitions are held against each other — plus a new direct test asserting nothing under
`learning/` imports `generation`, placed where the temptation lives rather than only in the tripwire
that found it. Commit `e04240a`.

This is the argument for running the whole suite rather than the plan's chunk: the defect was in a
file the plan named, caught by a test in a file the plan never mentions, on a rule neither the plan
nor RESEARCH refers to.

## The interval method, and its error at small n

`learning.posteriors.credible_interval` (06-01) is the **exact** equal-tailed interval — the
regularized incomplete beta by Lentz's continued fraction, bisected for the quantile — not a normal
approximation. 06-RESEARCH's Don't-Hand-Roll table rejects the approximation because it is
measurably wrong at very small n, "which is precisely when REQ-006 most needs the interval to be
honest", and small n is every n this project will have for months.

Measured at n = 1, 2, 3 against the closed form for Beta(n+1, 1), whose CDF is `x^(n+1)` and whose
q-quantile is therefore `q^(1/(n+1))` exactly:

| n | own-evidence half-width | agreement with closed form |
|---|---|---|
| 1 | 0.3755 | within 1e-9 (the bisection tolerance) |
| 2 | — | within 1e-9 |
| 3 | 0.3269 | within 1e-9 |

**The measured error is the bisection tolerance and nothing else.** At every one of these n the
verdict refuses, which is the honest answer: three posts is not evidence about an attribute.

## Flagged for the operator — three items, none of them mine to decide

**1. RESEARCH A1 is `[ASSUMED]` and awaits confirmation.** The credible-interval half-width
formulation is 06-RESEARCH's Assumption A1: standard statistics, sourced from no requirement, no
brief section and no measurement this project has taken. `MEDIA_SYSTEM_BRIEF.md:433` states the
*property* ("calibrated from that attribute's own observed variance rather than a fixed constant")
and gives no method. **This is a decision, not a default.** `evidence_thresholds` is `{}` on disk,
`get_evidence_precision` refuses, and every test supplies its precision explicitly and says so in
its name — so nothing in production can consult the rule until somebody has decided it is the right
rule *and* written the numbers.

**2. The negative-signal proxy (RESEARCH Open Question 3).** REQ-019 names four negative signals —
unfollows, "see less often", negative-sentiment ratio, reports. Zernio's documented analytics
contain none of them. The veto mechanism ships real, tested and total; the source ships absent, and
every scored row records `negative_signal_unmeasurable=true`. RESEARCH A6 raises a Haiku-classified
comment-sentiment ratio as a substitute. **I did not build it.** A proxy adopted here would encode
an unvalidated `[M]` correlation directly into the reward function that decides what the whole
system optimizes toward — CLAUDE.md's named worst failure aimed at the place it does most damage.
A test now fails if a negative-signal field ever appears in the provider's captured field list, so
the gap gets revisited deliberately rather than silently closed by a schema change nobody noticed.

*(Noted for the record only, and out of scope here: the operator has separately decided to read
negative feedback from Meta's Graph API as a second route. That connector is scoped elsewhere; this
plan ships the typed absence exactly as planned.)*

**3. The winsorized reward signal is `[ASSUMED]`.** The brief gives the 1–5% band `[E]` for "trend
inputs" and does not say what a reward signal is. This plan reads REQ-019's "the same winsorization
applied to the reward signal" as: winsorize the run's composite scores, then decide success from the
capped value. That is what makes the capping *do* anything — five spikes at 0.99 in a body of 0.10
stop counting as successes, and alpha stays at 1.0 where an uncapped update would have folded in
five. It is a defensible reading and it is not a sourced one.

## Requirement status

**REQ-005 — both verification clauses hold.** Behavioural: below the threshold the verdict is a
typed refusal naming the observed half-width, the target and `n_obs`; above it with a real effect it
clears. Structural: the crossing point moves with the series' own variance (8 vs 28), and no count
literal exists in the module at all, enforced by an AST scan with teeth. Beyond the text: the gate
cannot be handed a blended posterior, and `get_evidence_precision` is proven by a disk-derived scan
to have exactly one caller in the entire production tree. **Not complete as a requirement:**
`evidence_thresholds` is `{}`, so the production path refuses — correct, and not the same as met.
No promotion path consults the verdict yet; 06-04 owns that, and REQ-023's symmetry check will
assert that promotion and demotion both import this one symbol.

**REQ-019 — the mechanism is closed; one input does not exist.** Safety-gate failure removes a post
from the reward pool entirely (no `post_scores` row afterwards, not a smaller one). A
high-engagement post carrying `negative_signal_flag=true` contributes zero observations, proven on
posterior deltas. Winsorization is applied before the posterior update, proven by recorded call
order and by the arithmetic it changes. **Not complete:** nothing can produce a negative-signal
verdict from real platform data, and this plan deliberately did not invent one.

**REQ-020 — all three verification clauses now hold.** `percentile_rank` against same-channel,
same-format trailing history (06-01); breakout rate tracked separately from the central metric,
proven by two channels with identical medians and different rates; a channel's tier reclassification
changes its benchmark, proven by growing one channel across a boundary and watching the comparison
set move. Reach-based engagement rate with a labelled impressions fallback. **Caveats that stand:**
`account_tier_boundaries` is null so the production tier path refuses; no follower count exists
anywhere in this system, so `retier_channel` takes it from its caller; and
`CENTRAL_METRIC_BY_PLATFORM` remains `[UNVERIFIED]` against live payloads.

## Known Stubs

None. Every mechanism in this plan is fully wired to real data paths; what is missing is *data* and
two *operator numbers*, both of which fail closed and are recorded above rather than defaulted.

## Deviations from Plan

**1. [Rule 2 — missing critical functionality] The evidence gate takes a closed type instead of a
`PosteriorRecord`.** Operator direction received mid-Task-1, applied before the task was committed.
Rationale and consequence in "The design change the operator directed" above. Files:
`learning/evidence.py`, `tests/test_learning_evidence.py`. Commit `49566f2`.

**2. [Rule 3 — blocking] The fold moved into `learning/scoring.py`, so
`orchestrator/stages/learning_stage.py` is a fourth modified file** beyond the plan's
`files_modified`. REQ-019's guardrails have to hold at the seam where a score becomes a belief;
leaving the fold inline in a stage body would have made them properties of one caller. The stage now
calls `fold_scored_publications` and writes playbook entries from its result. Commit `9c2b75e`.

**3. Task 3 produced no diff, and a fourth commit was needed.** The mutation battery found no
survivors, so there were no new direct tests to add. The outcomes are recorded verbatim above; the
battery ran against commits `49566f2` and `9c2b75e` and every mutation was reverted with
`git checkout`. The fourth commit `e04240a` is the full-suite finding above — an architectural
violation (a `generation` import from `learning/`) that no test in this plan's own files could see.

**4. `learning/scoring.py` reads the QA gate names from the stored row rather than from
`generation.qa_gates`.** Forced by REQ-025's import-graph tripwire; the result is better than the
import would have been, and the imported list is still held against the production behaviour from
the test side. See "What the full suite caught".

## Threat Flags

None. No new network surface, no new auth path, no schema change, no new package (stdlib arithmetic
only, as the plan's `T-06-SC` predicted). Every threat in the register was mitigated as planned:
T-06-06 by the AST scan (mutation a), T-06-07 by the closed type (mutations b1/b2), T-06-08 by
winsorize-before-update (mutation d), T-06-09 by total exclusion at both gates (mutation c), T-06-10
by the typed absence with its own regression guard.

## Verification

- `tests/test_learning_evidence.py` — 30 passed
- `tests/test_learning_scoring.py` — 66 passed
- `tests/test_no_text_render_bypass.py` — 30 passed (the tripwire that found the import violation)
- Baseline re-established **before any change: 2,951 passed, 0 failing, 41m14s** — matching
  06-01's recorded figure exactly
- Full suite, non-slow, final: **3,011 passed, 0 failing**
- Spend: **$0.00.** No model call is reachable from any module this plan touched.

## Self-Check: PASSED

All six files verified present on disk (`learning/evidence.py`, `tests/test_learning_evidence.py`,
`learning/scoring.py`, `tests/test_learning_scoring.py`,
`orchestrator/stages/learning_stage.py`, this SUMMARY). All three code commits verified in
`git log`: `49566f2`, `9c2b75e`, `e04240a`. The final full-suite figure quoted above
(3,011 passed, 0 failing, 45m06s) is the run that finished after the last of them, not a
projection.
