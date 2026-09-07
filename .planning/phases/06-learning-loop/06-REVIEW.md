---
phase: 06-learning-loop
reviewed: 2026-09-07T23:40:00Z
depth: deep
files_reviewed: 14
files_reviewed_list:
  - learning/scoring.py
  - learning/posteriors.py
  - learning/evidence.py
  - learning/playbook.py
  - learning/step_change.py
  - learning/agent_kpis.py
  - learning/__init__.py
  - strategy/promotion.py
  - orchestrator/stages/learning_stage.py
  - orchestrator/stages/strategy_stage.py
  - orchestrator/main.py
  - orchestrator/scheduler.py
  - config/settings.py
  - db/migrations/014_learning_provenance.sql
findings:
  critical: 5
  warning: 13
  info: 5
  total: 23
status: issues_found
---

# Phase 6: Code Review Report

**Reviewed:** 2026-09-07T23:40:00Z
**Depth:** deep
**Files Reviewed:** 14
**Status:** issues_found

## Summary

The five things this phase most loudly claims are, checked directly, true. The statistical
kernels are right. What is wrong sits one layer out from every place a test was pointed.

Sound, verified, and not re-litigated below:

- **The incomplete-beta implementation is correct.** `_regularized_incomplete_beta`
  (`learning/posteriors.py:268-289`) is the standard Lentz/NR formulation and its second
  branch is genuinely equivalent — the `front` factor is symmetric under
  `(a,b,x) -> (b,a,1-x)`, so `1 - front*betacf(b,a,1-x)/b` is the right continuation, not a
  transcription that happens to pass at two points. Bisection at `1e-12` over `[0,1]` in 200
  iterations converges to machine precision. Checked by hand, not taken from the tests.
- **The own-evidence subtraction and its audit are airtight.**
  `own_evidence` (`learning/evidence.py:303-350`) is the only construction route:
  `grep _OWN_EVIDENCE_TOKEN` returns four hits, all inside `learning/evidence.py`, and
  `__post_init__` refuses a hand-built instance. The audit
  (`implied == n_obs`) holds identically for `update_posterior`-written and
  `seed_prior`-written rows, so removing the subtraction does break it.
- **The single-ACCESSOR scan derives its scope from disk.**
  `tests/test_playbook_writer.py:680,1013-1022` takes its file set from
  `PRODUCTION_PACKAGES`, which `tests/test_permission_discipline.py:140-144` cross-checks
  against `rglob`, and its own constants are AST-asserted literal-only (`:983-1008`).
  Rule R's limit is genuinely pinned. This one is as advertised.
- **The eight fail-closed getters refuse, and none is shadowed.**
  `config/settings.py:399-680`. Every one reads through `load_invariants().get(key)`, so an
  absent key and a null key take the same path; each also range-checks after the null check,
  so a zero or out-of-band value refuses too. `evidence_thresholds` refuses on the missing
  ENTRY rather than on the empty dict, which is the shape that key needed. No test or
  production helper supplies a default.
- **The step-change spread estimator's correction is right.** Baseline and recent windows are
  disjoint (`boundary = latest - 30d`, `learning/step_change.py:390-396`), so the
  autocorrelation the 06-04 fix was about is genuinely gone.

The pattern in what follows: **the phase proved each mechanism at the seam it built and did
not check what happens to that mechanism over time, over a crash, or when the operator
finally sets the key.** Four of the five Criticals are invisible today only because a
governance number is null, and every one of them fires on the day it stops being null.

---

## Critical Issues

### CR-01: `run_posteriors` is the one learning stage with no idempotency guard — an interrupted resume double-counts every observation into the beliefs

**File:** `orchestrator/stages/learning_stage.py:326-361`, `learning/scoring.py:1600-1651`,
`learning/posteriors.py:456-468`

`orchestrator/state_machine.py:16-20` states the contract: *"re-entering an interrupted stage
may re-run a body that already performed an external side effect once… A stage whose body is
naturally idempotent needs only (1)."* Three of the four learning stages are naturally
idempotent and it is clearly deliberate — `run_scoring` is protected by `post_scores`'
primary key plus the `LEFT JOIN … s.publication_id IS NULL` candidate query,
`run_stepcheck` by the already-frozen skip (`learning_stage.py:586-588`), `run_promotion` by
`_require_status` plus `_swap`'s CAS.

`run_posteriors` has nothing. Its body is a pure accumulation:

```python
# learning/posteriors.py:456-468
"UPDATE posteriors SET alpha = %s, beta = %s, n_obs = %s, ..."
(record.alpha + successes, record.beta + failures, record.n_obs + successes + failures, ...)
```

driven by `fold_scored_publications`, which re-derives the whole tally from
`scored_publication_ids` on every entry (`learning_stage.py:326-336`). These connections are
autocommit (`strategy/promotion.py:45` says so), so each `update_posterior` commits
independently. A crash after the fourth of six attribute updates — Windows Update, a Supabase
network blip mid-monthly-run — leaves the reaper marking the stage `interrupted`,
`resume_run` re-claims it (`state_machine.py:547`), and the fold runs again over the same
publication ids. Attributes 1-4 are counted twice.

Nothing detects it afterwards. `own_evidence`'s provenance audit compares `n_obs` against the
own-evidence mass and **both** were doubled, so it stays consistent. The corruption is in the
direction that promotes: `n_obs` and the interval narrow as if twice the evidence existed, so
REQ-005's sufficiency threshold clears on half the observations it was meant to require —
permanently, because there is no way to un-fold.

`write_playbook_entry` is re-run in the same loop, so the retry also duplicates every playbook
row (see WR-03).

**Fix:** give the fold a natural key and make the stage a no-op on re-entry. Cheapest correct
version: write the fold's result set to the stage row first and check it on entry —

```python
def run_posteriors(run_id, stage_id, conn):
    prior = _stage_output(conn, run_id, STAGE_POSTERIORS)
    if prior.get("fold_committed"):
        return {**prior, "reentered": True}
    ...
    output["fold_committed"] = True
```

That is still not atomic. The durable version is a `posterior_folds(run_id, publication_id)`
table written in the same transaction as each `update_posterior`, with
`fold_scored_publications` skipping ids already present — the outbox primitive
`state_machine.py:16` names, applied to the one stage in this pipeline that needs it.

---

### CR-02: The promotion holdout is every scored post of the asset, is not restricted to the challenger's attributes, and its success rate is pinned near 0.5 by construction — so the support bar becomes unclearable once the holdout fills the comparison window

**File:** `orchestrator/stages/learning_stage.py:643-662` and `:782-791`,
`learning/scoring.py:1514-1576`, `:196`, `:1502`, `strategy/promotion.py:473`

Three separate things compose into one wrong-but-plausible answer.

**(a) The evidence is not about the challenger.** `_temporal_split` selects every
`post_scores` row under the asset (or channel) and splits it on `matured_at >= created_at`.
`evidence_for` then stamps it `attribute="strategy", value=f"id:{strategy_id}"` — a *label*,
not a filter. Nothing anywhere restricts the holdout to posts carrying the challenger's
attributes. REQ-005 requires "~20-30 observations **of the relevant attribute**"; the gate is
handed observations of the channel.

**(b) The holdout posts were made under the incumbent.** The challenger is `status =
'challenger'` — by definition not active — so every post that matured after its `created_at`
was produced by the strategy the challenger wants to replace. The gate therefore measures
"did the incumbent's recent posts beat the channel's own median" and promotes the challenger
when the answer is yes.

**(c) The bar is applied to a quantity whose expected value is 0.5.** Success is
`capped_composite >= SUCCESS_PERCENTILE` (`scoring.py:1502`), and the composite is a weighted
average of two percentile ranks of a post against *its own channel's other posts*
(`scoring.py:909-915`). Over any channel's own window the ranks average 0.5 by construction.
`promote_challenger` requires `posterior_prob >= support_threshold`
(`promotion.py:473`), REQ-006's ~0.80 line, where `posterior_prob = (1+s)/(2+n)`.

So promotion needs ~80% of held-out posts to beat the *same pool they are members of*. That
is achievable only while the holdout is a minority of its own comparator window — which
06-05 found empirically and recorded as open consequence 3, framed as "the system will
under-detect the boldest changes". The sharper statement is the one that matters: the
comparison window is 90 days (`scoring.py:166`, `RETENTION_DAYS`) and the holdout only ever
grows. Ninety days after a challenger is created, **every** post in the window is a holdout
post, the success rate is exactly ~0.5 by definition, `posterior_prob → 0.5`, and sufficiency
eventually clears as `n` grows. The steady state of this gate is `reason="unsupported"`,
forever, for every challenger — with a clean audit trail saying the evidence was sufficient
and against it.

The paired experiment cannot see this: `tests/seeded_learning.py` builds one 47-day window
once (`SPAN_DAYS = 47.0`) with the holdout deliberately sized to 10 of 24
(06-05's "the holdout must be a MINORITY of its own comparator pool"). A fixture that has to
be sized for the gate to be clearable is the finding, not the workaround.

**Fix:** two changes, and (i) is the load-bearing one.
(i) Filter the holdout to publications whose `content_attributes` actually match the
challenger's hypotheses, and stamp the verdict with that attribute rather than
`f"id:{strategy_id}"` — REQ-005 is per-attribute and the gate must be too.
(ii) Score the holdout against a comparator population that **excludes** the holdout, or
define success against a fixed reference (the pre-challenger baseline's composite
distribution) rather than against a pool the holdout is a member of. A rank statistic cannot
be used as an absolute bar against a population containing itself.
Until (ii) is settled, `promote_challenger`'s support comparison should refuse when
`len(holdout) > 0.5 * comparator_pool_size` with a named reason, so the degenerate regime
refuses loudly instead of returning `unsupported` for the wrong reason.

---

### CR-03: A step-change *rise* freezes the channel, so the learning loop freezes itself on its own successes — and the governance key's own docstring says the multiplier is for drops

**File:** `learning/step_change.py:408-409`, `orchestrator/stages/learning_stage.py:565-595`,
`strategy/promotion.py:386-414`, `config/settings.py:531-533`

`_channel_verdict` sets `is_break = departure_mads > sensitivity` on the **absolute**
departure, and `direction` is recorded afterwards as a label:

```python
# learning/step_change.py:407-409
departure_mads = _departure(recent_median, baseline_median, baseline_mad)
is_break = departure_mads > sensitivity
direction = DIRECTION_DROP if recent_median < baseline_median else DIRECTION_RISE
```

`run_stepcheck` then freezes on any `verdict.is_break` with no direction filter
(`learning_stage.py:566-595`), and `_require_not_frozen` blocks promotion on any active
freeze regardless of direction or classification (`promotion.py:399-414`).

The consequence is self-defeating: **a channel that starts performing markedly better gets
its strategy updates frozen**, and the promotion of the strategy that produced the
improvement is refused with `channel_frozen`. That is the exact moment the loop exists for.

This is not hypothetical and it was known. `tests/seeded_learning.py:227-234` says so
verbatim: *"The alternative — a long series carrying a 5x lift — would have the detector call
the improvement a platform step-change and freeze the promotion, which is a REAL
interaction."* The fixture is sized at `SPAN_DAYS = 47.0` specifically so
`MINIMUM_SPAN_DAYS = 60` is never reached and the detector cannot see the injected effect. So
criterion 1's end-to-end proof holds **because the step-change stage was structurally unable
to run**. That fact appears in a test fixture comment and in no SUMMARY, no requirement row,
and no stage output.

The requirement does not ask for this. REQ-024 is written entirely about drops — "a
simultaneous **drop** across unrelated assets", "rather than attributing a platform shift to a
content decision" — and the operator-facing contract agrees:
`config/settings.py:531-533` documents `step_change_sensitivity` as *"How many standard
deviations **below trailing mean** counts as a step-change."* The operator will set that
number believing it governs drops.

**Fix:** make direction part of the break test, not a label on it. In
`_channel_verdict`, either compute the signed departure and require
`recent_median < baseline_median` for `is_break`, or add an explicit
`freeze_on: tuple[str, ...] = (DIRECTION_DROP,)` parameter that `run_stepcheck` passes. Keep
detecting rises and keep reporting them in `output["breaks"]` — a rise is worth an operator's
attention — but do not write a `strategy_freezes` row for one. And correct
`get_step_change_sensitivity`'s docstring to say MADs from the median (see WR-10).

---

### CR-04: `_departure` returns `inf` when the baseline MAD is zero, so any flat-baseline channel is frozen at every sensitivity — and nothing can release the freeze

**File:** `learning/step_change.py:336-348`, `:405-408`; module docstring `:106-113`

```python
def _departure(value, centre, spread):
    gap = abs(value - centre)
    if spread > 0:
        return gap / spread
    return math.inf if gap > 0 else 0.0
```

`math.inf > sensitivity` is true for every finite multiplier an operator can set. So a
channel whose baseline daily medians are constant is classified a step-change on any nonzero
movement whatsoever, and `run_stepcheck` freezes it.

The module names this and dismisses it as a weak test bed: *"a perfectly flat history makes
any change a structural one… no test in this repository constructs a flat baseline"*
(`:106-113`). That is an admission that a reachable production branch is untested, and the
production shape that reaches it is ordinary rather than exotic. A new or low-traffic channel
whose daily median of `tiktok.views` is the same small integer — very plausibly `0` — for the
baseline period has `MAD = 0` by arithmetic, not by pathology. The daily median is a *median
of a day's posts*, so a channel posting once a day on a metric that has not moved produces it
directly.

The blast radius is what makes this Critical rather than a curiosity: `run_stepcheck` writes
the freeze, `promote_challenger` and `demote_strategy` both refuse under it, **nothing in the
codebase writes `strategy_freezes.released_at`** (06-05 open consequence 2 — `active_freeze`
is the only reader and there is no writer outside tests), and when the window expires the next
monthly cycle re-detects the same flat baseline and re-freezes. A low-variance channel is
locked out of the learning loop indefinitely, and from the outside it looks like a governed
system working correctly.

**Fix:** refuse rather than fire. A zero-spread baseline means the reference distribution is
degenerate, which is `StepChangeUnmeasurable`'s exact job in this module —

```python
if baseline_mad <= 0.0:
    raise StepChangeUnmeasurable(
        f"channel {channel_id}'s baseline daily values have zero spread "
        f"(median {baseline_median}); a MAD of 0 makes every movement infinitely "
        f"many MADs, so this series cannot discriminate a break from noise."
    )
```

and let `run_stepcheck`'s existing `detector_refused_after_prefilter` branch record it. Also
build the release path REQ-024 implies: a `release_freeze` writer plus an operator route, so
a freeze is not a one-way door.

---

### CR-05: `posteriors` has no unique constraint on `(scope, attribute, value)`, so `update_posterior`'s `SELECT … FOR UPDATE` locks nothing on the insert path — duplicate belief rows, silent evidence loss, and the one-way seed door bypassed

**File:** `learning/posteriors.py:410-468` and `:528-543`, `:374-380`;
`db/migrations/002_full_schema.sql:487-503`

The docstring states the hazard and then does not close it:

> *"There is no `ON CONFLICT` clause because `posteriors` has no unique constraint on
> (scope, attribute, value) — only a lookup index — so the read-then-write runs inside one
> transaction rather than pretending a constraint exists."* (`:412-415`)

A transaction does not help. `SELECT … FOR UPDATE` takes row locks; when the row does not
exist there is nothing to lock, so at READ COMMITTED two concurrent callers both see
`existing is None` and both INSERT. The result is two rows for one belief. Then:

- `read_posterior` (`:374-380`) has no `ORDER BY` and no `LIMIT` and calls `.fetchone()`, so
  every subsequent read picks an arbitrary one of the two. Half the system's evidence about
  that attribute silently disappears from every gate, every bandit score and every pooled
  rate — and `own_evidence`'s audit passes, because whichever row is read is internally
  consistent.
- `seed_prior`'s `PriorAlreadySeeded` refusal (`:534-542`) is defeated by the same race. That
  is the one-way door built specifically to contain CLAUDE.md's named worst failure; the same
  competitor evidence can be folded in twice with nothing on either row recording it.

The window is not theoretical even with `trigger_learning_pipeline` driving assets in
sequence: `run_posteriors` is autocommit and re-entrant (CR-01), an operator resuming a run by
hand while the scheduled job is live, or a second run created deliberately, both reach it. And
the scheduler's own reasoning for the 8th-of-month cadence
(`learning_stage.py:172-180`) is that two governance writers must not share a window — the
same reasoning applies here and was not applied.

**Fix:** one migration line, then let the database do it.

```sql
-- 015
CREATE UNIQUE INDEX IF NOT EXISTS uq_posteriors_key
    ON posteriors (scope, attribute, value);
```

and rewrite `update_posterior`'s insert branch as
`INSERT … ON CONFLICT (scope, attribute, value) DO UPDATE SET alpha = posteriors.alpha + …`,
`seed_prior`'s as `ON CONFLICT … DO NOTHING` followed by a rowcount check that raises
`PriorAlreadySeeded`. Add `ORDER BY id LIMIT 1` to `read_posterior` regardless — a query whose
result depends on physical row order should not exist in a module about beliefs.

---

## Warnings

### WR-01: `demote_strategy` has no production caller, so REQ-023's symmetry is unwired in exactly the direction the requirement was written to protect

**File:** `strategy/promotion.py:692-770`; `orchestrator/stages/learning_stage.py:794-804`

`grep -rn demote_strategy --include=*.py .` outside `tests/` returns three hits, all inside
`strategy/promotion.py` itself: the docstring, `__all__`, and the `def`. `run_promotion` calls
`promote_challenger` and nothing else — the module docstring even says it is "the ONLY
production caller of `promote_challenger`" and never mentions demotion.

The whole argument of REQ-023 is that *"a challenger strategy is demoted on the same evidence
threshold that promoted it — asymmetry biases the system toward accumulating bad changes."*
The phase built a beautiful structural proof that the two directions share one threshold
symbol (mutation (b), 06-04) and then wired only one of them. The scheduled loop can adopt and
can never withdraw, which is the asymmetry, arrived at through wiring rather than through a
second threshold.

`learning_stage.py:47-51` states the standard this violates in as many words: *"a mechanism
with zero production call sites is a mechanism that exists in the tests only, and a green
suite cannot tell the two apart."*

**Fix:** add a demotion pass to `run_promotion` over `status = 'active'` strategies for the
asset, using the same `_temporal_split` / `holdout_evidence` seam with `adopting=False`, and
record its refusals the same way. (Do this after CR-02 — with today's success definition a
demotion pass would withdraw essentially every strategy the moment sufficiency clears, since
`posterior_prob` sits at ~0.5 and the bar is ~0.80.)

### WR-02: Four more REQ-bearing mechanisms have no production caller

**Files:** as listed

| Symbol | File | Requirement it carries | Consequence |
|---|---|---|---|
| `write_agent_scorecards_for_period` | `learning/agent_kpis.py:239` | REQ-007 — "Growth scores every post **and every agent**" | No scorecard is ever written outside tests. 06-05's partition table lists REQ-007 as proven "this plan"; the pipeline never calls it |
| `shrunk_rate` | `learning/posteriors.py:689` | REQ-022 — hierarchical pooling | No pooled rate influences any decision. The bandit reads `n_obs` only; the fold writes `scope='global'` only. Pooling is inert |
| `rollback_rate` | `strategy/promotion.py:878` | REQ-023 — "rollback frequency is logged as a health metric" | Never computed, never logged. The metric the requirement calls the alarm on the whole proposal process has no reader |
| `retier_channel` | `learning/scoring.py:1099` | REQ-020 — "accounts are re-tiered as they grow" | `channels.follower_tier` is never written, so `tier_benchmark_channels` (`:1143-1155`) always takes the "no follower_tier" degradation and every `Benchmark` is permanently `own_channel` |

REQUIREMENTS.md marks REQ-020 **COMPLETE**. Its third verification clause — "a channel's tier
reclassification changes its benchmark" — is unreachable in production: no follower count
exists anywhere in the system (`scoring.py:1062-1068` says so), so no caller can supply
`retier_channel`'s argument.

**Fix:** either wire each one (a `learning_scorecards` stage for REQ-007 is the obvious one,
between `posteriors` and `stepcheck`), or downgrade the corresponding REQUIREMENTS.md rows
from COMPLETE/Partial-mechanism to "built, unwired", naming the missing caller. Do not leave
both the code and the requirement row asserting a live mechanism.

### WR-03: `playbook` is append-only — every monthly run inserts a fresh row per attribute-value, nothing ever writes `validated`, and nothing in production ever reads it

**File:** `orchestrator/stages/learning_stage.py:338-361`, `learning/playbook.py:170-249`,
`:120-144`, `:252-328`

`run_posteriors` calls `write_playbook_entry` once per belief moved, every run, always with
`status="hypothesis"` (`:359`). `write_playbook_entry` is an unconditional INSERT with no
natural key and no upsert. After a year of monthly runs the table holds twelve rows per
attribute-value, with twelve different posteriors, all `hypothesis`, all live.
`read_playbook_entries` returns all of them and `render_for_agent_context` would render all of
them — twelve contradictory beliefs about the same attribute in one prompt.

Two further consequences:
- Nothing anywhere writes `status = 'validated'`, so `is_a_rule_in_force` (`:120-144`) can
  never return `True` for any row. The property that answers REQ-006's "rule in force"
  question is dead.
- `read_playbook_entries` and `render_for_agent_context` have **no production caller**
  (grep: only `learning/playbook.py` and tests). REQ-006's verification clause — "a test
  asserts a 0.62-posterior entry is surfaced to agent context labelled as a hypothesis" — is
  satisfied by a test of a function nothing calls. The playbook is write-only in production.

**Fix:** make the write an upsert on `(scope, asset_id, hypothesis)` that moves
`posterior_prob`/`ci_low`/`ci_high`/`n_obs` and stamps `last_reaffirmed_at`, backed by a
unique index; and either wire `render_for_agent_context` into the agent-context builders or
record REQ-006's agent-context clause as unwired.

### WR-04: `SUCCESS_PERCENTILE` gates a composite, not a percentile — the "the median needs no invented number" justification does not hold for the quantity it is compared against

**File:** `learning/scoring.py:186-196`, `:940`, `:1502`

The constant's docstring is explicit: *"A scored post counts as a SUCCESS for the Beta update
at or above this rank… 0.5 — above the channel's own trailing median… the median is the one
cut point that requires no number to be invented; any other threshold would be a constant
nothing in this project sources, i.e. exactly the `[M]`-into-fact move the evidence discipline
forbids."*

`PublicationScore.is_success` (`:940`) does compare a percentile rank. But the value that
actually reaches the posteriors — `build_reward_pool` at `:1502` — compares the **winsorized
composite**:

```python
is_success=capped_value >= SUCCESS_PERCENTILE
```

`composite = 0.7*central + 0.3*trend` (`:287-293`). `0.5` is the median of a percentile rank
by definition; it is *not* the median of a 70/30 blend of two correlated ranks, one of which
has had its top tail pulled down by winsorization first. It is an invented constant on that
quantity, and the winsorization biases it downward systematically. The stage output
(`learning_stage.py:386-393`) does describe it correctly as "WINSORIZED composite_score >=
0.5", so the two records of the same rule already disagree.

This is the review's own lens turned on the phase: a constant whose *justification* was
transferred from a different statistic is exactly the laundering the evidence discipline
forbids.

**Fix:** decide which quantity carries the rule and make both sites use it. If the composite
is the reward signal (06-02's `[ASSUMED]` reading), compute the cut point as the run's own
median composite rather than the literal `0.5`, and rename the constant — `SUCCESS_PERCENTILE`
naming a composite threshold is the drift made permanent.

### WR-05: `channel_scoreboard` can return NaN, which `json.dumps` writes as the bare token `NaN` into a JSONB column and fails the stage

**File:** `learning/scoring.py:1331-1342`, `:1047-1048`;
`orchestrator/state_machine.py:305-310`; `db/migrations/001_ops_core.sql:74`

```python
# learning/scoring.py:1336-1342
return ChannelScoreboard(..., central_metric=float("nan"), ...)
```

That value flows into `ScoringPass.as_output()["channel_metrics"]` (`:491-500`) and then into
`json.dumps(output or {}, default=str)` (`state_machine.py:310`). `json.dumps` defaults to
`allow_nan=True` and emits the bare literal `NaN`, which is not valid JSON. The column is
`output_json JSONB`, so Postgres rejects it and the scoring stage fails.

Reachable: `touched` (`:1047`) is the channels of publications scored **this pass**, while
`channel_scoreboard` counts `post_scores` rows for publications published within the trailing
90 days (`:1327-1329`). Nothing bounds a candidate's own age — `score_publication` checks only
that the window has *closed*, never that the post is inside the comparison window — so a long-
deferred publication that finally finds two matured comparators is scored, contributes its
channel to `touched`, and is itself outside the scoreboard's window. If the channel has no
other scored post inside 90 days (its recent posts were safety-excluded, say), `rows` is empty
and the NaN is written.

The run self-heals on resume (the re-run's `_unscored_candidates` returns nothing, `touched` is
empty), so the cost is a dead-lettered monthly run and a paged operator rather than data loss.

**Fix:** `central_metric: float | None = None` on the empty branch — `posts=0` already
distinguishes it, and `None` serialises. Guard the seam too:
`json.dumps(output or {}, default=str, allow_nan=False)` in `state_machine.py`, so the next
NaN is a Python error naming the field rather than a Postgres syntax error naming a byte
offset.

### WR-06: the "sustained departure" rule is documented, tested for its date, and not enforced

**File:** `learning/step_change.py:71-74`, `:411-424`

The module docstring's rule 5: *"SUSTAINED: the break is dated at the EARLIEST recent day from
which every subsequent day also clears the bar. **A single day over the line is not a
step-change, and this is where that is enforced.**"*

It is not enforced. `is_break` is decided at `:408` from the latest day alone. The
backward walk at `:418-424` runs only `if is_break:` and assigns `break_at` — the inline
comment concedes it: *"A single day over the line leaves `break_at` at the latest day, which
is honest."* Honest about the date; the verdict is still a break.

The mitigation the docstring claims — a single excursion cannot freeze a channel — does not
exist. The rolling median damps this in practice, which is why it has never surfaced, but the
control an operator would read the docstring and rely on is decorative. This is the phase's
own lesson (a `break_at` field is not a sustained check, just as a CAS predicate is not a
rowcount).

**Fix:** require a minimum sustained run before declaring the break —

```python
sustained_days = [d for d in recent_days
                  if _departure(medians[d], baseline_median, baseline_mad) > sensitivity]
is_break = bool(sustained_days) and _is_trailing_run(sustained_days, median_days)
```

with the required run length either derived (the whole recent window) or made explicit. If a
one-day rule is actually wanted, delete rule 5 from the docstring instead.

### WR-07: one borderline channel makes `detect_step_changes` refuse for an entire platform, silently skipping detection for every healthy channel on it

**File:** `orchestrator/stages/learning_stage.py:540-562`, `learning/step_change.py:530-542`,
`:374-383`

`detect_step_changes` builds its verdicts in a list comprehension (`step_change.py:530-541`),
so the first channel that raises `StepChangeUnmeasurable` aborts the whole call.
`run_stepcheck` catches it, records one `skipped_channels` entry naming every eligible channel,
and `continue`s to the next platform — no channel on that platform is judged this cycle.

The pre-filter is supposed to make this unreachable, but its span computation is not the
detector's. `_eligible_channels` uses
`max(m.collected_at)::date - min(m.collected_at)::date + 1` — a cast evaluated in the
**session timezone** — while `_daily_medians` (`step_change.py:296-310`) buckets by
`.astimezone(dt.timezone.utc).date()`. On any non-UTC session a channel sitting exactly on the
60-day boundary passes the filter and fails the detector. `_channel_verdict`'s second refusal
(no baseline value, `:397-403`) can also fire after the filter passes on a gappy series.

The failure is fail-open on the requirement: promotion proceeds unfrozen, and the run
completes. The gap is visible in `output_json`, which is better than nothing and is not a
control.

**Fix:** make `detect_step_changes` per-channel-tolerant *without* losing its fail-closed
property — return `(verdicts, unmeasurable)` rather than raising for one channel, so the
caller sees both halves and one short series cannot blind a platform. And fix the timezone
mismatch: `(max(m.collected_at AT TIME ZONE 'UTC')::date - min(...)::date) + 1`.

### WR-08: `ConfidenceBandit.as_output()` can report `ranked` for a week the allocator declined — the compensating record fails in the case it was built for

**File:** `learning/posteriors.py:843-854`, `:871-896`; `strategy/allocator.py:471-477`;
`orchestrator/stages/strategy_stage.py:1059-1071`

`_rank_by_confidence` swallows every exception from the callable and returns `None`
(= declined, design order used):

```python
# strategy/allocator.py:471-474
try:
    value = bandit(dict(combination))
except Exception:
    return None
```

`ConfidenceBandit.__call__` adds each score to `self._scores` *before* any later call can
raise (`posteriors.py:853`). It reads the database on every uncached lookup
(`:828-841`), so a connection reset, a statement timeout or an aborted transaction on the
fifth of ten combinations raises — the allocator declines and uses design order, while
`_scores` already holds four values. If two of those differ, `outcome` (`:882-886`) returns
`"ranked"`, `strategy_stage.py:1071` sees `!= "ranked"` is false, and **no
`strategy.calendar_bandit_declined` event is written** for a week the bandit did not rank.

That is precisely threat T-06-13 — "a bandit that contributed nothing looks exactly like one
that worked" — reappearing inside the control built to detect it. The class docstring's
"NEVER RAISES on a missing belief" is true and is not the same claim as "never raises".

**Fix:** have the record reflect the allocator's verdict rather than reconstruct it. Either
`build_week_calendar` returns whether `_rank_by_confidence` produced an order (and
`run_calendar` records that), or `ConfidenceBandit` catches its own database errors, sets a
`self.errored` flag and returns `0.0`, with `outcome` returning `"declined"` whenever
`errored` is set.

### WR-09: `ShrunkRate` carries the parent's provenance and not the child's, and `raw_rate` is the child's blended Beta mean — competitor pseudo-observations flow into the shrunk number undiscounted and unlabelled

**File:** `learning/posteriors.py:594-634`, `:749-762`, `:576-586`

The containment claim is about the *weight*: `w = n_obs/(n_obs+k)` reads own observations only,
so "a competitor seed moves WHERE the pool starts and leaves a thin channel's weight
bit-identical" (06-03). True, and proven.

`raw_rate` is a different number. It is `child.mean = alpha/(alpha+beta)`
(`:198-200`, used at `:754`), which includes every competitor pseudo-observation
`seed_prior` put into `prior_alpha`/`prior_beta`. With a `competitor_prior_weight` ceiling of
25 and 30 own observations, `w = 0.545` and the "own" half of the shrunk rate is still ~45%
somebody else's audience — and `ShrunkRate` exposes `parent_is_competitor_seeded`
(`:623-633`) with no equivalent for the child. A downstream reader holding a `ShrunkRate`
cannot tell.

The module's own comment at `:583-586` acknowledges the substitution and argues it does not
matter *at n = 0*, which is true and is the only case it addresses.

**Fix:** carry `child_prior_source` and `child_prior_mass` on `ShrunkRate` beside the parent's,
so the contamination is answerable from the object. Consider making `raw_rate` the own-evidence
mean — `(1 + (alpha - prior_alpha)) / (2 + (alpha - prior_alpha) + (beta - prior_beta))`, the
same subtraction `learning/evidence.own_evidence` already performs and audits — with the
blended mean kept alongside and labelled.

### WR-10: `get_step_change_sensitivity`'s docstring describes a different statistic from the one the detector computes, and the operator sets the number from that docstring

**File:** `config/settings.py:531-533` vs `learning/step_change.py:291-293`, `:405-408`

> *"How many standard deviations below trailing mean counts as a step-change."*

The detector uses **median absolute deviations from the median**, in **both** directions. MAD
and σ differ by roughly 1.48× for Gaussian data, so an operator translating a familiar
"3 sigma" intuition into this key sets a bar ~1.5× tighter than they intend — and, per CR-03,
one that also fires upward. Nothing else in the tree tells them otherwise; the correct
description exists only in `learning/step_change.py`'s docstring, which is not where a
governance key gets set from.

**Fix:** rewrite the getter docstring to name the statistic (`|recent 30-day rolling median −
baseline median| / MAD(baseline daily values)`), state the direction rule after CR-03 is
settled, and point at `learning/step_change.py`'s "THE DETECTION RULE, STATED IN FULL"
section.

### WR-11: `holdout_evidence` fabricates the `PosteriorRecord` it hands to `own_evidence`, so the provenance audit is vacuous on the only production path

**File:** `learning/scoring.py:1564-1576`, `learning/evidence.py:325-340`

`own_evidence`'s audit compares the own-evidence mass against `n_obs` and refuses when they
disagree — the mechanism that made mutation (b) fail loudly. It is a real guarantee **for rows
read out of `posteriors`.**

`holdout_evidence` does not read a row. It constructs a `PosteriorRecord` with
`alpha = 1 + successes`, `beta = 1 + failures`, `n_obs = successes + failures`,
`prior_alpha = prior_beta = 1.0` — both sides of the audited identity computed from the same
two locals, one line apart. The check cannot fail by construction, and this is the only path
`run_promotion` uses.

The construction token still guarantees the *shape* (nothing can hand the gate a blended
`PosteriorRecord`), which is worth having. What it does not guarantee here is what the audit's
docstring claims: that the gate refuses "evidence whose origin it cannot account for". The
origin of promotion evidence is `build_reward_pool`, and it is unaudited.

**Fix:** state the limit in `holdout_evidence`'s docstring — it half-does, at `:1547-1549`,
but frames the vacuity as a feature — and move the real check to where the origin actually
is: assert in `holdout_evidence` that `successes + failures == len(pool.observations)` and
that `len(pool.observations) + len(pool.vetoed)` accounts for every id passed in, so a pool
that silently dropped rows (a `composite_score IS NULL`, a missing `post_scores` row) is a
refusal rather than a smaller `n`.

### WR-12: `_stage_output` returning `{}` makes a missing scoring output fold zero publications and report success

**File:** `orchestrator/stages/learning_stage.py:275-283`, `:326-327`

```python
if row is None or row[0] is None:
    return {}
```

`run_posteriors` then reads `scoring_output.get("scored_publication_ids", [])` and folds
nothing. The stage completes, `output_json` says `publications_folded: 0`, and that is
indistinguishable from a month in which nothing matured. Given the resume path re-enters
stages and `output_json` is only written on completion (`state_machine.py:305`), a run that
crashed *inside* `complete_stage` for the scoring stage is exactly the shape that produces
this.

**Fix:** distinguish absent from empty. Raise if the row exists and `output_json` is NULL while
the stage status is `completed`; and record `"scoring_output_present": bool(scoring_output)` in
`run_posteriors`' output so an operator can tell a quiet month from a lost handoff.

### WR-13: neither the pre-filter nor the detector bounds a series' recency, so a channel whose collection has stopped is judged forever on its last window

**File:** `orchestrator/stages/learning_stage.py:425-434`, `learning/step_change.py:362-370`,
`:385-390`

Both queries filter `collected_at <= now` and nothing else. `latest` is the last day that has
a rolling median, whenever that was. A channel that went `unreadable` six months ago and
carries a real drop in its final window will be re-detected as a break on every monthly run,
frozen, expire, and be re-frozen — permanently, on data that stopped moving half a year ago,
and about a channel nothing is publishing to.

**Fix:** require the series to reach the present. In `_eligible_channels`, add
`HAVING max(m.collected_at) >= %s` with `now - ROLLING_WINDOW_DAYS`; in `_channel_verdict`,
refuse with `StepChangeUnmeasurable` when `latest` is older than one rolling window, naming
the staleness.

---

## Info

### IN-01: `BREAKOUT_PERCENTILE = 0.9` against `MIN_COMPARATORS = 2` makes the breakout rate meaningless at the floor

**File:** `learning/scoring.py:181`, `:185`, `:916`

With exactly two comparators `_percentile_rank` can only return `{0, 0.25, 0.5, 0.75, 1.0}`,
so "above the 90th percentile" collapses to "beat both" — an outcome with probability ~1/3
under the null. `ChannelScoreboard.breakout_rate` and `AgentPeriodKPIs.breakout_rate` are then
reported as REQ-020's second tracked metric on that basis. `MIN_COMPARATORS`' own docstring
makes the right argument ("a percentile over one comparator… is undefined rather than
imprecise") and stops one comparator short of applying it to the 90th percentile.
Consider a separate `MIN_COMPARATORS_FOR_BREAKOUT` (10 is the smallest population where a 90th
percentile names one observation) and reporting `breakout=None` below it.

### IN-02: `run_scoring` and `run_stepcheck` are portfolio-wide while `run_promotion` is per-asset, and only one of the three says so

**File:** `orchestrator/stages/learning_stage.py:286-307`, `:402-424`, `:716-737`

`_eligible_channels`' docstring explains at length why stepcheck must span every asset.
`score_newly_matured` also spans every asset (`scoring.py:955-963` has no asset predicate)
and nothing records that — so with N active assets, asset 1's run scores everyone's posts and
folds them into global posteriors, and assets 2..N's runs fold nothing while reporting
`publications_folded: 0`. Harmless today (one asset, global scope) and surprising the first
time the roster grows. Record the scope in the docstring and in `output_json`.

### IN-03: `_rolling_medians` computes over the days that exist, not over 30 calendar days

**File:** `learning/step_change.py:313-333`

The warm-up guard checks the *span* reaches back 30 days; the window is then
`[daily[d] for d in days if window_start <= d <= day]`. A series with gaps (collection runs
weekly after day 7 — `metrics/collector.py`'s own cadence) yields a "30-day rolling median"
over four or five values. Still a defensible robust statistic; not the one the docstring
describes, and it interacts with WR-06's absent sustained check.

### IN-04: `first_sufficient_n` and `confidence_signal` are exported with no caller outside tests

**File:** `learning/evidence.py:438`, `learning/posteriors.py:899`

Both are legitimate as citable, database-free reference implementations — `first_sufficient_n`
is how REQ-005's "8 vs 28" derivation is demonstrated. Worth a docstring line saying so, so a
future reader does not wire the wrong one of the two `confidence_signal` /
`make_confidence_bandit` entry points.

### IN-05: stale forward references in shipped docstrings

**File:** `orchestrator/stages/learning_stage.py:63-71`, `:154-164`, `learning/playbook.py:41`

The governance-seams block still names *"`resolve_evidence_precision` and
`resolve_support_threshold`… All four raise today"* — both were deleted in 06-05 (commit
`c763153`) and replaced by `resolve_promotion_governance`, which raises nothing.
`TRACER_CREDIBLE_LEVEL`'s docstring still says *"no promotion path reads it, because there is
no promotion path"*; there is one, `:683`. Small, and this is the class of drift that got
`learning/scorecards.py`'s "reading is legal everywhere" quoted into the wrong requirement.

---

_Reviewed: 2026-09-07T23:40:00Z_
_Reviewer: Claude (gsd-code-reviewer)_
_Depth: deep_
