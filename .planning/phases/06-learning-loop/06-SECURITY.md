---
phase: 06-learning-loop
audited: 2026-09-08
audited_at_commit: 38aa40c
asvs_level: 1
verified_at_depth: 2
block_on: high
threats_total: 24
threats_closed: 23
threats_open: 0
verdict: SECURED
disposition_at: 2026-09-08
---

# Phase 6 — Security audit

**Verdict: SECURED as of 2026-09-08.** Audited post-fix at `38aa40c` as OPEN_THREATS — 22 of 24 closed, one blocking (T-06-15), one below threshold — at ASVS L1 with **L2 depth on the promotion/evidence chain and the freeze path**. T-06-15's disposition below closed it in code rather than on paper, taking the register to 23 of 24 with the twenty-fourth below threshold.

## T-06-15 — DISPOSITION, 2026-09-08

**Neither option as offered.** The choice put to the operator was *accepted risk with a named follow-on* or *leave blocking*, and a documentary accepted risk was the wrong instrument here: DV-8 below already states that **the day an operator writes the governance numbers is the day this register goes live**. Promotion refuses today for reasons that have nothing to do with this threat — every key is null — so an accepted risk would have sat silently between the operator's next obvious action and a promotion decided on channel-wide evidence with a clean audit trail. Nothing would have stood in the gap.

**The gate side was closed in code instead.** The threat was never that the gate is bypassed; it is that the gate is fed the wrong population. So the population is now selected:

- `learning_stage._attribute_predicate` reads a `content_attributes` predicate off the challenger's own `constraints_json`, validates its keys against `strategy.correlation.CATEGORICAL_COLUMNS`, and **refuses by name when there is none.** There is no permissive default — "no predicate" and "every post on the channel" select the same rows, and those rows *were* the defect. A malformed predicate is refused too, naming the offending column, because being silently ignored is the dangerous direction.
- `_temporal_split` puts the predicate in the `WHERE` clause **for the holdout**. The verdict's `attribute="strategy"` label now describes rows a filter chose.
- **The motivating side stays unfiltered, deliberately.** It exists to be excluded — it is what REQ-023's "disjoint from the posts that motivated it" is disjoint *from* — and what motivated a challenger is the incumbent's performance. Filtering it would shrink the exclusion set and weaken the guarantee.

**What this does not close, and the artefacts must not claim it does.** The held-out posts were made under the **incumbent**. What the predicate selects is REQ-012 exploration-slot posts carrying the challenger's attribute combination, published while the incumbent ran, so the evidence is about the **attributes** and not about the strategy's execution. No split closes that; it needs the challenger to have run.

**The upstream half is now Phase 6.1**, in ROADMAP: the Phase-5 cascade does not emit the key, so **every challenger in production takes the refusal today**. That is the intended state — promotion is unreachable by design rather than by accident — and it is recorded in WINDOWS so it is not later mistaken for a working promotion path.

All five code-review Criticals were verified fixed — CR-01 *better* than the review asked. The blocking threat is not one of them; it is the half of CR-02 the fix pass **refused with evidence**, and the refusal was correct.

## The blocking threat

**T-06-15 — the promotion gate is fed evidence about the wrong population.**

All three declared mitigations are present and execute: `_require_disjoint`, its refusal, and both mutations red. **The gate is not bypassed. It is fed the wrong thing.** `_temporal_split` selects *every* scored post under the asset/channel, and `evidence_for` stamps `attribute="strategy", value="id:N"` — **a label, not a filter**. So the holdout contains posts produced under the **incumbent**, and REQ-005's "observations of the relevant attribute" is unmet on the only production path.

This is CLAUDE.md's laundering shape arriving through a promotion gate: **evidence about a channel, presented with a clean audit trail, as evidence about a strategy.**

**The refusal to fix it here was right, and independently verified.** `agents.hypotheses.Hypothesis` carries `claim` and `baseline_ref` (prose), `target_kpi`, `predicted_direction`, `threshold`, `evaluation_window_days`, and an unschema'd `constraints: dict[str, Any]`. **Nothing on it names a `content_attributes` column or value**, so there is no structured predicate to filter a holdout by. Closing it means extending REQ-011's schema and the Phase-5 cascade that populates it — a design change across another phase's contracts, not a fix pass.

> **CORRECTION, 2026-09-08 (added during Phase 6.1 research; the paragraph above is left as written).**
> Two factual errors in the paragraph above, both found by direct read of `agents/hypotheses.py`:
>
> 1. **`constraints` is NOT on `Hypothesis`.** `Hypothesis` is declared at line 227;
>    `constraints: dict[str, Any]` is at line 336, on the **sibling class `StrategyOutput`**
>    (line 292). The conclusion — that nothing carries a structured `content_attributes`
>    predicate — is unaffected and stands; only the class name was wrong. `06-VERIFICATION.md`
>    repeats the same error at lines 58, 207 and 348.
> 2. **"extending REQ-011's schema" overstates the work.** `constraints_json` is unconstrained
>    JSONB, so this is Pydantic validation, **not DDL** — no migration is required.
>
> A third, larger correction belongs with this threat but was not knowable here: the sentence
> "the Phase-5 cascade that populates it" presumes Phase 5 produces challengers. It does not —
> nothing outside test fixtures ever writes `strategies.status = 'challenger'`. See ROADMAP
> §Phase 6.1, scope-widened 2026-09-08.

**Operator disposition required:** convert to a documented accepted risk naming a follow-on phase, or leave blocking. It cannot be closed inside Phase 6.

The third part of CR-02 *was* fixed: `_require_holdout_is_a_minority` refuses by name when the holdout is at least half the pool, so the degenerate steady state — where a holdout's success rate is ~0.5 **by construction** and the support bar is unclearable — now fails loudly instead of returning "unsupported" for the wrong reason.

## REQ-008 — the enforcement exists, and its headline is broader than it

The fix pass edited `config/invariants.yaml` (comment only, correcting σ→MAD, a ~1.48× error in a number an operator would set) and flagged it for veto rather than doing it silently.

**On the edit:** within intent, and the right call. REQ-008 exists so *"an agent optimizing a metric cannot raise its own spend cap"*. A comment correcting the unit moves the governance surface in the **opposite** direction — the old text invited a bar 1.48× tighter than intended, on a statistic that also fires upward. Leaving it would have been the more dangerous choice. No key, no value, no structure changed; all eight governance keys remain null.

**On the enforcement — the more important question.** It is real and two layers deep: a `PreToolUse` hook with path canonicalisation, and `_validate_extra` refusing every write-capable tool plus any allowlist entry containing `invariants`, on a `build_agent_options` with no `hooks`, no `permission_mode` and no `**kwargs`.

**But that machinery governs the agents the product runs.** The fix pass ran in the *build* harness, whose permissions come from `.claude/settings.json` — which contains only `enabledPlugins`, with no deny rule and no mention of `invariants`. Nothing stops a development session writing that file.

REQ-008's own verification clause is written to the narrower scope and both its clauses pass. So this is **not a broken control** — it is a **headline sentence broader than the enforcement beneath it**. "Read-only to agents" reads universal; what exists is "read-only to the pipeline's runtime agents", and Phase 6 is the first phase where an agent exercised the uncovered path.

Two cheap, independent remediations: a `permissions.deny` entry for `config/invariants.yaml` in `.claude/settings.json`, so the build harness inherits the rule the product has; and an amendment to REQ-008's text naming *which* agents.

## The schema is not in production, and that is the operator gate

Production stops at `013`. **014, 015 and 016 are all pending**, so six mitigations exist only in the suite's database: the posteriors provenance columns (T-06-01's actual mitigation), the playbook NOT NULLs and `evidence_source` (T-06-02), `negative_signal_unmeasurable` (T-06-10), the `strategy_freezes` table itself (T-06-18 — no table, no freeze), the posteriors unique index (the seed door's real lock), and the `posterior_folds` ledger (CR-01's fix).

**This is fail-closed by crash, not fail-open.** Every one of those statements names a missing column or table, so against production's schema the stage raises and dead-letters. There is no path where the pipeline runs and quietly operates without the constraint. Three independent reasons it is latent: the schema is absent, `learning_trigger_enabled: false`, and production holds zero rows in every table this phase reads.

**But the ordering is an operator gate and must be written down:** run `db.migrate` 014→016 **before** flipping `learning_trigger_enabled`, and do not separate the two. If these bodies ever run against a database at 013 with the errors suppressed, T-06-01, T-06-02, T-06-10 and T-06-18 all open at once — and per migration 016's own comment, **the double-fold is undetectable afterwards**, because `own_evidence`'s audit doubles on both sides.

## Closed — the load-bearing ones

| Threat | Sev | Why it holds |
|---|---|---|
| **T-06-07** provenance | high | `OwnEvidence` has one construction token, a `__post_init__` refusal, and one call site — `grep` outside tests returns exactly one hit |
| **T-06-01** prior laundering | high | Seed writes `n_obs=0` as a literal; the constructor subtracts the prior and audits `implied == n_obs` |
| **T-06-03** accessor scan | high | Rules W/D/R with constants AST-asserted literal-only, scope from `PRODUCTION_PACKAGES` cross-checked against `rglob`, planted-violation teeth including a `count(*)` negative control |
| **T-06-20** noise negative | high | Standing regression, not `slow`; same builder, same governance values, positive leg in the same test. Mutation (i): *"seed 11: pure noise fired a strategy change"* |
| **T-06-12** exploration quota | high | The bandit returns an index **order** only; the count is fixed before assignment, re-proven against the real implementation |
| **T-06-19** CAS | medium | `rowcount != 1` raises **before** `log_event` |
| **T-06-23** self-grading | medium | Refusal keyed on the **row's** `agent_role`. Unwired — see DV-6 |

**CR-03's fix verified:** detection stays direction-blind (that is what `|recent − baseline|` measures); the **freeze** is gated by two named constants, enforced twice, with the platform-wide carve-out correctly flagged `[ASSUMED]` and genuinely unreachable — it requires two distinct assets and the roster has one.

## Warnings worth acting on

**WARN-2 — REQ-009's model-call scan is weaker than its own docstring.** The scan claims to check *"the IMPORT GRAPH of every module the pipeline reaches"*. It is a **hand-maintained list of nine paths checking direct imports only**. `learning/scoring.py` imports `agents.roster`, which imports `research.tagging`, whose classifier drives a real Haiku call — and neither of those modules is in the list. **No violation today** (learning imports only a constant, and the phase genuinely spends $0), but this is the twice-burned hand-maintained-list shape, in the same repo where the accessor scan derives its scope from disk and drift-checks it.

**WARN-3 — freezes self-expire, but one path re-freezes forever.** Narrower than the review implied: `active_freeze` treats an elapsed unreleased row as historical. What is missing is an *early exit* — a false positive must be edited by hand. The genuinely indefinite case is a channel whose collection stopped months ago carrying a drop in its final window: re-detected, frozen, expired, re-frozen every cycle.

**WARN-6 — the playbook is append-only *and* write-only.** A plain `INSERT` with no `ON CONFLICT`, called once per belief per run, always `status="hypothesis"`. Twelve monthly runs give twelve contradictory live rows per attribute-value. **Nothing writes `validated`**, so `is_a_rule_in_force` can never return `True` — and the readers have no production caller.

**WARN-7 — the evidence discipline's own failure mode, inside the phase that enforces it.** `SUCCESS_PERCENTILE = 0.5` is justified as needing no invented constant *because it is the median of a percentile rank*. It is compared against the **winsorized composite** (`0.7·central + 0.3·trend`, tail pulled down first), whose median is not 0.5. The justification was transferred to a different quantity.

**WARN-4 — two files disagree.** `active_freeze`'s docstring says a second break extends a freeze; its only production caller skips an already-frozen channel, so through that path it cannot.

## Deferred Verifications

**DV-1 — nothing in this register has faced real or hostile input.** Every proof runs on one constructed fixture. The noise battery feeds **lognormal i.i.d. draws**; real platform metrics are autocorrelated, seasonal and occasionally adversarial. T-06-20 is closed against synthetic noise and untested against the thing it names.

**DV-2 — the entire Phase 6 schema is unapplied in production.** See above. Fail-closed by crash; the migration and the trigger flip are one operation.

**DV-3 — the fixture proving criterion 1 was, until `57fe221`, sized so the step-change stage could not run.** `SPAN_DAYS = 47` against `MINIMUM_SPAN_DAYS = 60`, deliberately, because a rise would have frozen the promotion. Now 68, with all four stages genuinely running. **Every 06-01…06-04 SUMMARY claim about criterion 1 was made while one of four stages was structurally inert, recorded only in a fixture comment.**

**DV-4 — T-06-02's threat and its control are both dormant.** No belief reaches agent context (no caller), `is_a_rule_in_force` raises while the threshold is null, nothing writes `validated`. Combined with WARN-6: the day this is wired, twelve contradictory hypotheses render into one prompt.

**DV-5 — T-06-15 is closed on its clauses and open on its vector.** All three mitigations execute; the evidence they gate is about the wrong population.

**DV-6 — four REQ-bearing mechanisms remain unwired, two carrying threat mitigations.** `write_agent_scorecards_for_period` (T-06-23's control), `demote_strategy` (T-06-16's symmetry — **deliberately** unwired and correctly so: with T-06-15 open, a demotion pass would withdraw essentially every active strategy the moment sufficiency cleared), `shrunk_rate`, `retier_channel`. REQ-020 was honestly downgraded COMPLETE→PARTIAL.

**DV-7 — the plan registers still carry pre-fix mitigation text**, most consequentially T-06-18's, written before CR-03/CR-04 changed what freezes. Code docstrings carry the current truth.

**DV-8 — every ceiling is null.** The executable refusal inventory pins each and names the production symbol it disables. **This register is latent, and the day an operator writes those numbers is the day it goes live** — with T-06-15 open and the schema pending.

## Next

1. ~~**Decide T-06-15**~~ — closed in code 2026-09-08; upstream half is Phase 6.1. See the disposition section.
2. ~~Add the `.claude/settings.json` deny rule~~ — done, with `tests/test_invariants_guard.py` witnesses so the rule cannot be silently dropped, and REQ-008's text amended to name both agent populations.
3. ~~Derive `LEARNING_PIPELINE_MODULES` from disk~~ — done. **WARN-2's claim was also corrected downward, which mattered more than the derivation.** The docstring said the scan checked "the IMPORT GRAPH of every module the pipeline reaches"; the true transitive closure from `learning_stage.py` is 38 first-party modules and it *does* reach `orchestrator/agent_stage.py`, `agents/roster.py` and `research/tagging.py` through the state-machine registry and the roster. A transitive scan would therefore go red for a true fact stated wrongly — **reachability through an import is not a call.** What is enforceable is that no module the loop is *made of* can reach a model, direct or through another owned module, and that is now what it says and what it asserts. That the loop spends nothing is a different claim with a different witness: `cost_ledger`.
4. **Do not flip `learning_trigger_enabled` before `db.migrate` runs 014→016.** Unchanged, and still the operator gate that matters most.
