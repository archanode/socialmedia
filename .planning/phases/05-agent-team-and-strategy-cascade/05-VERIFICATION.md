---
phase: 05
slug: agent-team-and-strategy-cascade
status: gaps_found
verified: 2026-09-06
verified_at_commit: 9635c46
criteria_total: 6
criteria_met: 3
criteria_partial: 1
criteria_blocked: 1
criteria_not_met: 1
score: 3/6 ROADMAP success criteria MET; 1 PARTIAL, 1 BLOCKED, 1 NOT MET
behavior_unverified: 0
overrides_applied: 0
gaps:
  - truth: "Criterion 1 — a cycle completes from research findings to a populated calendar with content items"
    status: partial
    reason: >-
      The mechanism is proven end to end through the production state machine, and two live
      cascades ran on the only research Phase 4 can produce. But the calendar leg has NEVER
      executed on the production path: EVERY cycle proof in the repository — the seeded cycle,
      05-01's live tracer and 05-05's degraded-live cycle — monkeypatches
      `resolve_exploration_floor` out, because `exploration_floor` is null and the real
      resolver raises. Verified independently by executing the shipped function. And the
      production database holds ZERO `strategies` rows, ZERO `strategy.*` events and ZERO
      `cost_ledger` rows: the cascade has never run there at all. Both live runs were blocked
      by the critique — correctly — so no live cascade has produced an activatable strategy.
    artifacts:
      - path: "tests/test_strategy_cycle.py:916"
        issue: "monkeypatch.setattr(strategy_stage, 'resolve_exploration_floor', ...) inside the degraded-LIVE test — the production refusal is patched out of the phase's headline evidence"
      - path: "tests/test_strategy_cascade.py:1851"
        issue: "the same patch inside 05-01's live tracer; its own docstring names this as 'the honest statement of the gap'"
      - path: "orchestrator/stages/strategy_stage.py:934"
        issue: "`floor = resolve_exploration_floor()` is the first statement of run_calendar and raises InvariantNotSet today — the stage cannot complete unattended"
    missing:
      - "An operator value for `exploration_floor` in 0.15–0.25, after which one cycle run with NO monkeypatch"
      - "One cascade executed against the production database rather than the test project"
  - truth: "Criterion 3 — the week's calendar carries is_exploration=true slots within the 15–25% band"
    status: failed
    reason: >-
      BLOCKED on `exploration_floor: null`. I executed `resolve_exploration_floor()` and it
      raises `InvariantNotSet`; `run_calendar` cannot complete on the production path at all.
      Separately and newly measured here: `EXPLORATION_FLOOR_BAND` validates the FLOOR, not the
      resulting SHARE. `math.ceil` puts the share ABOVE criterion 3's 25% ceiling at 6 of the 21
      legal weekly volumes when the floor is 0.20 (slots 1, 2, 3, 6, 7, 11), and at 26 of the 63
      legal (slots x floor) combinations overall — 6 posts/week at floor 0.20 yields 33.3%. The
      phase discloses this (the test asserts `share <= high + 1/slots` and names the 5-slot/0.25
      case), so it is not laundered, but criterion 3's literal band is not what the code holds.
      Clause 2 — the quota survives a confident bandit — IS proven, by construction order plus a
      pure-reorder mutation.
    artifacts:
      - path: "config/invariants.yaml:179"
        issue: "`exploration_floor: null` — an operator governance number, unset"
      - path: "strategy/allocator.py:205-222"
        issue: "EXPLORATION_FLOOR_BAND bounds the input floor; nothing bounds `math.ceil(slots * floor) / slots`, which exceeds 0.25 across a third of the legal input space"
    missing:
      - "An operator value for `exploration_floor`"
      - "A decision on whether criterion 3's 25% ceiling binds the SHARE (which would force a minimum weekly volume) or only the floor"
  - truth: "Criterion 5 — pairwise attribute correlation across a generated quarter stays below the defined ceiling"
    status: failed
    reason: >-
      Three independent reasons, all verified in this session. (1) `pairwise_correlation_ceiling`
      is null — I executed `get_pairwise_correlation_ceiling()` and it raises
      `CorrelationCeilingNotConfigured`; criterion 5's "defined ceiling" is defined nowhere.
      (2) `audit_calendar_correlation` has ZERO production callers — grep across the tree returns
      only `strategy/correlation.py` itself and test modules, so nothing it measures reaches
      `pipeline_stages.output_json`. (3) 05-REVIEW WR-06 is UNFIXED: `_load_window` still filters
      on `ci.asset_id` alone, pooling every channel of an asset whose vocabularies are chosen
      independently per channel, and `contingency_table` is still called with no
      `row_levels`/`column_levels`, so the out-of-vocabulary refusal that was built never runs on
      this path. Reason 3 is a code defect, not an operator item — which is why this is NOT MET
      rather than merely blocked. WR-04 also stands: `run_calendar` plans ONE week and the
      cadence is monthly, so "a generated quarter" is ~3 weeks in production, not the 13
      consecutively-planned weeks the 0.03–0.07 measurement was taken over.
    artifacts:
      - path: "config/invariants.yaml:223"
        issue: "`pairwise_correlation_ceiling: null`"
      - path: "strategy/correlation.py:431"
        issue: "audit_calendar_correlation — zero production callers; the control cannot fire"
      - path: "strategy/correlation.py:410-428"
        issue: "WR-06 open — the window pools all channels of an asset, making `channel` a hidden variable that can drive V toward 1.0 for reasons unrelated to the design"
      - path: "strategy/correlation.py:475-479"
        issue: "WR-06 second half — contingency_table called with no declared levels; the vocabulary refusal is never exercised in production"
      - path: "orchestrator/stages/strategy_stage.py:935"
        issue: "WR-04 open — one week per monthly run, so the quarter the audit would read is not the quarter that was measured"
    missing:
      - "An operator value for `pairwise_correlation_ceiling`"
      - "A production caller: the audit wired into a stage so its verdict reaches output_json"
      - "WR-06 closed: scope the window to one channel and pass the channel's declared vocabulary as levels"
      - "WR-04 resolved: either plan the whole month or re-measure the design at one-week-per-month"
  - truth: "Open code-review warnings that fire on the unattended path"
    status: partial
    reason: >-
      Checked against the tree rather than the commit log. WR-04, WR-05, WR-06, WR-11, IN-03,
      IN-04, IN-05 and IN-06 are open, and WR-10's index half is open — I read
      `pg_indexes` on the production database directly: there is no unique index on the lineage
      key and none enforcing one active row per level. WR-10's rowcount half IS fixed (UF-2).
      05-REVIEW.md's frontmatter still reads `status: issues_found` with no resolution section.
    artifacts:
      - path: "publish/guard.py:651-654"
        issue: "WR-05 open — `SELECT 1` proves a row exists, not that it is complete. Confirmed at the schema level: all six categorical columns of `content_attributes` are NULLABLE in the production database, so an all-NULL row satisfies REQ-021's guard"
      - path: "strategy/allocator.py:404"
        issue: "IN-01 half-open — `assert all(item is not None ...)` is still load-bearing control flow that vanishes under `python -O`. The sibling assert in strategy/cmo.py is gone"
      - path: "strategy/allocator.py:341-344"
        issue: "IN-05 open — the bandit's `except Exception: return None` degrades silently with no event; a Phase 6 bandit that always raises degrades every week forever and nothing records it"
    missing:
      - "A resolution section in 05-REVIEW.md recording which findings the fix passes closed and which they did not"
      - "The two unique indexes WR-10 specifies, or an explicit decision not to add them"
deferred:
  - truth: "A cycle on HEALTHY real research (criterion 1's strongest form)"
    addressed_in: "Phase 4 tail (operator unblocks), not a later phase"
    evidence: "competitor_median_min_n null + unpurchased residential proxy + unreachable REQ-017 canary — 04-VERIFICATION's three open causes, unchanged"
  - truth: "REQ-005's evidence threshold (20–30 matured observations)"
    addressed_in: "Phase 6"
    evidence: "ROADMAP Phase 6 success criteria 1 and 2; REQUIREMENTS.md traces REQ-005 to Phase 06. Phase 5 respects the BOUNDARY (activate_strategy refuses to replace an active strategy) and 05-04 deliberately reverted a mark-complete. Correctly still unticked."
  - truth: "A scorecard row actually written and scored"
    addressed_in: "Phase 6"
    evidence: "ROADMAP Phase 6 scope: 'agent scorecards on input KPIs only'. Phase 5 built the access control ahead of the caller; production agent_scorecards = 0, post_scores = 0"
human_verification:
  - test: "Set or decline `exploration_floor` (a number in 0.15–0.25)"
    expected: "A number, or an explicit decision to keep refusing"
    why_human: "REQ-008 makes config/invariants.yaml operator-only. Until it is set, criterion 3 has no production path and criterion 1's calendar leg stays monkeypatched in every proof."
  - test: "Set or decline `pairwise_correlation_ceiling`, and decide whether the 25% exploration ceiling binds the SHARE"
    expected: "A ceiling number, plus a ruling on whether ceil-rounding above 25% at small weekly volumes is acceptable"
    why_human: "The ceiling is a statement about tolerated attribute drift that this project has never made; 0.3 is a textbook convention, and an aligned-vs-straddling quarter measures 0.07 vs 0.244. The rounding question forces either a minimum posts_per_week or an amended criterion."
  - test: "Read the two degraded-live cascades' drafts and the critics' objections end to end"
    expected: "A judgement on whether the blocked verdicts were right and whether the CMO charter or the sparse input is what needs changing"
    why_human: "05-VALIDATION's Manual-Only row 'Strategy drafts are worth acting on' is still open. Two live runs, two blocked rounds; whether that is the control working or the charter failing is not decidable from code."
  - test: "Decide whether the critique round should run per level (option (a) in NOT_REVIEWED_REFUSAL)"
    expected: "Either accept that asset and channel rows stay `draft` forever, or authorise (1 + channels) extra five-critic rounds per run"
    why_human: "Recurring spend of roughly $0.42–$0.55 per additional round on an n=2 measurement. The fix pass explicitly declined to make this call."
  - test: "Flip `strategy_trigger_enabled` — or confirm it stays false"
    expected: "Stays false until the two null keys are set"
    why_human: "This is the one recurring job that writes governance rather than data. The flip is the event that makes the whole 21-threat register live."
---

# Phase 05: Agent Team and Strategy Cascade — Verification Report

**Phase Goal (ROADMAP):** A full cycle runs research → strategy → tactics → a populated
calendar, and every strategy object contains falsifiable KPI-tied hypotheses that schema
validation enforces.

**Verified:** 2026-09-06 at `9635c46` (post code-review, review-fix, security-audit and
security-fix — the pre-fix tree was not verified)
**Status:** gaps_found — 3 of 6 success criteria MET, 1 PARTIAL, 1 BLOCKED, 1 NOT MET

**Verification method:** direct code inspection with file:line citations; the full non-slow
suite run in three chunks in this session; **direct read-only queries against the production
Supabase project**, including `pg_indexes`, `pg_constraint` and `information_schema.columns`;
and **seven behavioural probes executed against the shipped functions** — the exploration-floor
resolver, the correlation-ceiling getter, the delimiter-forgery helper against eight
constructed payloads, the REQ-011 schema gate, the exploration allocator across its whole legal
input space, and the scorecard refusal's keying.

This report treats every SUMMARY.md, REVIEW.md and SECURITY.md claim as a hypothesis to
falsify. Where it agrees it says so and names the evidence it gathered itself. Two of its
findings — the monkeypatch that runs through every cycle proof including the live ones, and the
exploration share that exceeds its own band by arithmetic — are recorded nowhere in the phase's
own artifacts.

---

## The distinction this document exists to make

The task brief asked for proven-live to be separated from proven-against-constructed-inputs
explicitly. Here it is, and there is a third column the phase's own accounting does not have:
**proven only with a production refusal patched out.**

| Tier | What is in it |
|---|---|
| **Proven LIVE** | Twelve real model calls per cascade, twice, on real (degraded) Phase-4 research: a real digest built by `snapshot_trends` → `deliver_digest` over live-captured Creative Center bodies. REQ-011 cleared by live Sonnet and Haiku at every level, both runs, first try. The five-critic round ACTING — three real objections that no scripted verdict could have produced. Measured cost read off `cost_ledger`: $1.6285 and $1.3047. |
| **Proven with the production path PATCHED** | **The calendar leg of every cycle in this repository.** `resolve_exploration_floor` is monkeypatched in the seeded cycle, in 05-01's live tracer (`test_strategy_cascade.py:1851`) and in 05-05's degraded-live cycle (`test_strategy_cycle.py:916`). No calendar has ever been built by code that read the invariant. |
| **Proven against CONSTRUCTED inputs** | The REQ-011 gate, the roster, the critique slicer, the exploration quota's construction order, the whole Cramér's V machinery, the scorecard single-writer scan and self-grading refusal, the attributes-before-publish seam, resume-before-create, and the five delimiter-forgery refusals. |
| **NOT proven at all** | **Anything in the production database.** Zero `strategies` rows, zero `strategy.*` events, zero `cost_ledger` rows. The correlation audit (no caller). The reply path (no caller). Any scorecard row. Any published cascade-planned item. Any adversarial input that was not constructed by the auditor. |

`05-SECURITY.md`'s six Deferred Verifications are accurate and, on two points, understated. Its
central sentence — DV-1, "nothing in this phase has faced adversarial input" — holds: I
confirmed `build_cmo_prompt` has never seen third-party text from a real research run, because
`strategy_trigger_enabled` and `research_trigger_enabled` are both false.

---

## Criterion-by-Criterion Verdict

### Criterion 1: A cycle completes from research findings through CMO portfolio strategy, asset strategy, channel strategy and domain strategies, to a populated calendar with content items

**Status: PARTIAL.** The mechanism is genuinely proven and the live legs are real work. The
production path has never executed, and cannot today.

**What would have to be true, and what I checked:**

*The chain exists and is driven by the production state machine.* Confirmed by reading
`orchestrator/stages/strategy_stage.py`: `STAGE_NAMES = [cascade, critique, tactics, calendar]`
registered as `PIPELINES['strategy']` at `:1061`, and both cycle tests drive it through
`create_run` → `resume_run` rather than calling the bodies. The fan-out is
`1 + 1 + channels + len(critic_roles()) + channels * len(tactic_roles())`, a formula over the
roster (`strategy/cascade.py:645`), not a constant — so a second critique round or a retry loop
turns a test red rather than showing up on a bill.

*"Domain strategies" — a naming point worth stating.* No row in `strategies` ever carries
`level='domain'`, although the CHECK constraint permits it (verified against production's
`pg_constraint`). The criterion's "domain strategies" are realised as `tactics` rows, one per
specialist domain per channel, written by `cascade_tactics`. That is a defensible reading of the
roadmap's own scope line ("one tactic per specialist domain"), but the artifact and the
criterion's noun do not share a table.

*The CR-03 fix is real and I verified it in the tree, not in the commit message.*
`_activate_reviewed_drafts` is gone; `_activate_the_critiqued_draft`
(`strategy_stage.py:582-683`) promotes ONLY the portfolio row and records every other level
under `NOT_REVIEWED_REFUSAL`, with a `strategy.levels_not_promoted_unreviewed` event.
`_report_unclaimed_keys_at_every_level` now runs the unclaimed-key scan at every level. **The
two assertions that pinned the old behaviour are correctly inverted** — I read the diff at
`4ec377d`: `set(activated.values()) == {"activated"}` over four rows became
`critique["activated"] == {str(portfolio[1]): "activated"}` plus a per-level status assertion
of `{portfolio: active, asset: draft, channel: draft}`, with a comment naming the defect the old
assertion encoded. The live test's branch was inverted the same way, and gained a third branch
for approved-but-unevidenced. **`CRITERION_EVIDENCE[1]` does not encode the old behaviour** —
its `proven` text speaks only to the chain and the inputs, and criterion 1 does not require
activation.

*How much of this has run for real — the part that decides the criterion.* I queried the
production project directly rather than trusting any SUMMARY:

```
schema_migrations: 001 … 010          <-- including 010_strategy_run_linkage (2026-09-06)
strategies        0 rows
tactics           0 rows
content_attributes 0 rows
content_items     4 rows  (all tactic_id=NULL, all is_exploration=false — Phase 3 hand-writes)
pipeline_runs     765, ALL pipeline_type='tracer'
events            no 'strategy.*' category at all
cost_ledger       0 rows
```

**The cascade has never run in production.** Both live cascades ran against the test project.
Production is at migration 010, so 04-VERIFICATION's four-migrations-behind finding is closed —
but the structural cause is not: `db/migrate.py` still has **no caller outside the test suite**
(grep for `db.migrate` returns `db/migrate.py`, `tests/conftest.py` and two test modules).
WINDOWS entry 33 predicted this would recur "the next time a phase adds a migration"; Phase 5
added 010 and a human applied it by hand.

**And the finding this report exists to add.** Every cycle proof in the repository patches out
the production refusal:

```
tests/test_strategy_cycle.py:176      seeded mechanism cycle
tests/test_strategy_cycle.py:484      the critique-cannot-be-dropped test
tests/test_strategy_cycle.py:916      the DEGRADED-LIVE cycle
tests/test_strategy_cascade.py:1851   05-01's LIVE tracer
      monkeypatch.setattr(strategy_stage, "resolve_exploration_floor", lambda: 0.20)
```

I executed the real resolver: `InvariantNotSet: exploration_floor is null in
config/invariants.yaml.` It is the FIRST statement of `run_calendar`
(`strategy_stage.py:934`), so the stage cannot begin. The phase's docstrings say this plainly
and 05-05-SUMMARY's own table records the floor as "SUPPLIED, 0.20" for both live runs — so this
is disclosed, not hidden. What is nowhere written down is the consequence: **criterion 1's final
clause, "to a populated calendar with content items", has been demonstrated only by code that
was handed a value the production code refuses to supply.**

**The live outcome, stated exactly.** Both live runs were blocked at the critique, and the
blocks were correct — Growth caught a `composite_score` compared across two different formula
bases (the degradation itself, caught in a live draft rather than in a design review), and a
`maturation_window_days.facebook = 3` the CMO had inferred by platform analogy and presented
alongside two sourced values. The test asserts activation OBEYS the verdict rather than
demanding approval, which is the right shape. **The mechanism is proven; the outcome is not. No
live cascade has produced an activatable strategy.**

---

### Criterion 2: A strategy object with only narrative and no disconfirmable, KPI-tied, time-bounded hypothesis fails schema validation — rejected by the schema, not by review

**Status: MET.** This is the criterion with the least distance between what is claimed and what
is true, and I verified it by execution rather than by reading.

```
StrategyOutput(narrative="a fine plan", hypotheses=[], constraints={"copy": {}})
  -> ValidationError

Hypothesis(threshold=nan)  -> ValidationError      Hypothesis(threshold=1.5)  -> ValidationError
Hypothesis(threshold=inf)  -> ValidationError      Hypothesis(threshold=-0.1) -> ValidationError
```

Non-finite is refused **before** the range test, so `nan` cannot slip through a comparison that
is False in both directions. `min_length=1` on `hypotheses`, a closed `TargetKPI` Literal, and
`StageOutput` pinned `extra="forbid", frozen=True`.

**Load-bearing at the seam, not only in isolation.** An AST scan asserts `run_agent_stage` and
`run_structured_call` are the only two doors into a model from `strategy/`, and both call
`schema.model_validate()` internally — so no unvalidated object can reach the `strategies`
INSERT. Every production call site passes `call_fn=None`/`query_fn=None`, so the injectable
seams are test-only, and `_require` catches an injected double anyway.

**Proven in the live path in both directions.** A narrative-only answer dead-letters the cascade
stage and writes no row; and a real Sonnet and a real Haiku cleared the gate at every level on
both degraded-live runs — every `target_kpi` inside the closed vocabulary, every threshold in
`[0, 1]`, every window in `[1, 180]`, no schema failure, no dead letter.

Nothing outstanding.

---

### Criterion 3: The generated week's calendar carries `is_exploration=true` slots within the 15–25% band, and the quota still holds after the bandit is driven to high confidence

**Status: BLOCKED, and the band clause has a defect the phase discloses but does not resolve.**

**Clause 2 — the quota survives a confident bandit — is PROVEN**, and it is the strongest piece
of engineering in the phase. It is a construction-ORDER property, not a numeric one:
`build_week_calendar:481-483` computes `allocate_exploration_slots` and
`exploration_slot_indices` before `assign_attribute_combinations` is reached, and
`assign_attribute_combinations` takes no floor and has no path to settings. Confirmed by reading
both signatures. The pure-reorder mutation — the same count, computed after the bandit,
byte-identical output — went red on the order assertion alone while every numeric assertion
stayed green. A band check could not have seen it.

**Clause 1 — the band — is BLOCKED, and separately does not hold as written.**

*Blocked.* `resolve_exploration_floor()` raises `InvariantNotSet` (executed). `run_calendar`
cannot complete. `config/invariants.yaml:179` ships `exploration_floor: null`.

*And this, measured here.* `EXPLORATION_FLOOR_BAND = (0.15, 0.25)` validates the **input floor**
(`allocator.py:205-217`). Nothing validates the **resulting share**, which is
`math.ceil(slots * floor) / slots`. I ran the shipped function across the whole legal input
space (`posts_per_week` is bounded 1..21 by `MAX_POSTS_PER_WEEK`):

```
slots= 4 floor=0.20 -> 1 explore = 25.0%     slots= 6 floor=0.20 -> 2 explore = 33.3%
slots= 7 floor=0.20 -> 2 explore = 28.6%     slots=10 floor=0.20 -> 2 explore = 20.0%
slots=14 floor=0.20 -> 3 explore = 21.4%     slots=50 floor=0.20 -> 10 explore = 20.0%
```

At the mid-band floor of 0.20, **6 of the 21 legal weekly volumes land above criterion 3's 25%
ceiling** (slots 1, 2, 3, 6, 7, 11). Across all three band values, **26 of the 63 legal
(slots × floor) combinations do.** Six posts a week — the figure a live critic itself reasoned
about in run 2 — gives 33.3%.

This is **disclosed, not laundered**: `test_the_exploration_share_stays_in_req_012s_band`
asserts `share <= high + 1/slots` and its docstring names the 5-slot/0.25 case at 40% outright,
with a good argument that `round` would be worse (a 10-slot week at 10% while reading as
compliant). But the criterion says "within the 15–25% band", and at a third of the legal input
space the code does not do that. Whether the ceiling is meant to bind the share — which would
imply a minimum weekly volume — or only the floor is an operator ruling that has not been made.

---

### Criterion 4: Every content item has a `content_attributes` row written before publish; publishing is refused without one

**Status: MET**, at both halves, with two caveats that do not unseat it.

**The producer half.** `build_week_calendar` (`allocator.py:500-548`) writes
`_insert_content_item` and `_insert_content_attributes` for every slot inside ONE
`conn.transaction()`. I read it: there is no path that commits an item without its attributes.

**The publish half.** `enforce_attributes_present` is called from exactly one place —
`publish/orchestrator.py:772`, inside `_publish_one_channel`, after `enforce_publish_invariants`
and before upload — so both `ops/submit.py` entry points inherit it. Grep confirms one
production call site. It is read-only with no repair path, deliberately: an inferred attribute
row is indistinguishable in the table from one chosen before the outcome was known.

**"Before or never" is a property of the schema, and I verified that against the live database
rather than the migration file.** `content_attributes_pkey` is `UNIQUE (content_item_id)` — the
primary key IS the item id, there is no surrogate id, so the table holds zero or one row per
item and no `ON CONFLICT DO UPDATE` shape lets a late write masquerade as an on-time one.

**Caveat 1 — WR-05 is open and worse than the review states.** The guard is `SELECT 1`: it
proves a row exists, not that it is populated. I checked the production schema:

```
content_attributes: content_item_id NOT NULL | hook_type NULL | format NULL |
                    topic_cluster NULL | cta_type NULL | length_bucket NULL |
                    time_block NULL | uses_trend_audio NOT NULL | template_id NULL
```

**All six categorical columns are nullable.** An all-NULL attributes row satisfies REQ-021's
guard completely. Today both writers (`build_week_calendar` and `run_submit`) populate all six,
so nothing exploits it — but the invariant is held by two call sites' discipline rather than by
the schema or the guard.

**Caveat 2 — nothing has been published through it.** Production's four `content_items` all have
`tactic_id = NULL` (hand-written in Phase 3) and **zero** attributes rows; item 4 was published
in Phase 2, before the guard existed. So the guard has never admitted or refused a real publish.
That is a scope note, not a failure: it means production's existing items are now unpublishable,
which is the guard working.

---

### Criterion 5: Pairwise attribute correlation across a generated quarter stays below the defined ceiling

**Status: NOT MET.** Three independent reasons, and only one of them is an operator's to fix.

**1. There is no defined ceiling.** Executed:

```
get_pairwise_correlation_ceiling()
  -> CorrelationCeilingNotConfigured: pairwise_correlation_ceiling is null in
     config/invariants.yaml. ... an unset ceiling is not a ceiling of 1.0, and REQ-021's
     'defined ceiling' has never been defined anywhere in this project
```

"Below the defined ceiling" cannot be true while no ceiling is defined. The refusal is the right
behaviour and the exception text is exemplary; it does not make the criterion met.

**2. The audit has zero production callers.** Grep across the tree for
`audit_calendar_correlation` returns `strategy/correlation.py` (definition and docstrings),
`strategy/allocator.py` (a docstring), and test modules. **No stage calls it.** Nothing it
measures reaches `pipeline_stages.output_json`. 05-SECURITY's DV-2 says so and is accurate;
`REQUIREMENTS.md`'s REQ-021 entry, by contrast, still says "nothing in the pipeline calls the
audit yet (**05-04 wires it**)" — **05-04 did not wire it**, and that sentence is now a stale
forward reference in the traceability table, which is the document most likely to be read as
current.

**3. WR-06 is unfixed, and it is a code defect rather than a deferral.** I read
`_load_window` (`correlation.py:410-428`): it still filters on `ci.asset_id` alone. Each channel
gets its own `vocabulary` from its own SMM call, so pooling two channels makes *channel* a
hidden variable that determines several attributes at once and can drive Cramér's V toward 1.0
for reasons that have nothing to do with the design. And `contingency_table` is still called at
`:475-479` with no `row_levels`/`column_levels`, so 05-02's mutation-hardened property — "a
value outside the declared vocabulary is refused, not bucketed" — is never exercised on this
path. **Even with a ceiling set and a caller wired, the number the audit produced would not be
the number the criterion asks about.**

**4. WR-04, also open, undermines the measurement's scope.** `run_calendar` plans exactly one
week (`_next_week_start()`, `strategy_stage.py:935`) and there is no other caller of
`build_week_calendar`. `STRATEGY_DAY_OF_MONTH = "1"`. So production plans roughly 3 weeks per
quarter, not the 13 consecutively-planned weeks over which 0.03–0.07 was measured. The measured
guarantee describes a calendar this pipeline does not produce.

What IS proven, and it is real work: an aligned quarter of the production design measures
0.027–0.072 worst-pair Cramér's V; a deliberately collapsed quarter measures 1.0 with the
offending pair named; a straddling window measures 0.244; the statistic is hand-rolled, refuses
degenerate tables rather than returning a confident 0.0, and an AST scan forbids any correlation
constant in `strategy/`. All of that is against constructed calendars, under an explicitly
supplied ceiling.

---

### Criterion 6: No agent other than Growth & Analytics can write `agent_scorecards` or `post_scores`

**Status: MET.** Two clauses, two different mechanisms, and I confirmed each independently.

**Clause 2, by source inspection of the shipped function:**

```
write_scorecard keys the refusal on the ROW:  "if subject == GROWTH_AGENT_ROLE"  -> True
write_scorecard consults `scored_by` for the refusal:                            -> False
SelfAssessmentRefused is a subclass of NotTheScoringRole:                        -> False
```

That is exactly right and the reasoning is not obvious: **when Growth grades Growth, the caller
IS the legitimate one**, so a caller-identity check answers YES on precisely the call that must
be refused. Keying on the row is the only check that can refuse it. And keeping
`SelfAssessmentRefused` off `NotTheScoringRole`'s inheritance chain means a self-grade cannot be
misread by a handler as a permissions problem.

**Clause 1, and I proved its sibling scan has teeth by accident.** The single-writer AST scan
derives its file list from `PRODUCTION_PACKAGES`, drift-checked against disk in both directions.
Database grants were ruled out by a measured fact rather than a preference: `db/client.py`'s
pooled connection is the Supabase service role carrying `BYPASSRLS`, so RLS is never evaluated
at all.

While gathering evidence for this report I left four unregistered query scripts in the repo
root. **Two governance tests went red on them** —
`test_connections_are_constructed_only_inside_the_db_module` named all four
`psycopg.connect` sites by file and line, and
`test_the_cascade_scan_scope_covers_every_module_that_joins_the_cascade` caught the one that
imported from `agents/`. That is an unplanned live mutation test of the D-05 chokepoint scan
against files it had never seen, and both scans passed it. Removing the scripts returned
`tests/test_permission_discipline.py` to **55 passed**.

**Two caveats, both already recorded by the phase and both accurate.** It is a compile-time
control on a runtime rule, and `BYPASSRLS` means no second tier exists (DV-4). And Growth has no
external grader — nothing oversees the overseer. Production `agent_scorecards` and `post_scores`
are both empty; Phase 6 owns the caller.

---

## Findings measured here, recorded nowhere in the phase's own artifacts

1. **Every cycle proof patches out the production calendar refusal**, including both live ones.
   Individually each docstring is honest about it; collectively it means the phase's headline
   claim rests on a patched path, and no artifact says that sentence.

2. **The exploration share exceeds its own band by arithmetic** at a third of the legal input
   space. The rounding rule is disclosed and argued; the gap between it and criterion 3's
   literal words is not.

3. **`content_attributes`' six categorical columns are nullable in production**, so REQ-021's
   guard passes an all-NULL row. WR-05 called this "checks that a row exists, not that it is
   complete"; the schema check shows there is no second line of defence behind it either.

4. **`REQUIREMENTS.md`'s REQ-021 entry says "05-04 wires it" of the correlation audit.**
   05-04 did not. The traceability table is the document a later phase reads as current.

5. **The migration runner still has no production caller.** Production reached 010 by hand.
   WINDOWS entry 33 predicted exactly this recurrence, and `.planning/WINDOWS.md` remains
   **unwritable** (entry 32's `"kind": "structural-gap"` is outside the ledger's vocabulary), so
   nothing new can be recorded there — including anything found in this phase.

6. **`community/replies.py::reply_to_comment_on_own_post` has zero production callers.** No
   stage invokes it. This makes UF-6 (no idempotency, no write-ahead marker on a public reply)
   currently unreachable — which softens its urgency and should be said, because the security
   audit calls it "the one to fix next" without noting that nothing can reach it.

---

## Deferred Verifications from 05-SECURITY.md — re-checked

| DV | Finding |
|---|---|
| DV-1 nothing has faced adversarial input | **Accurate.** Both triggers false; `build_cmo_prompt` has only ever seen seeded findings and auditor-constructed forgeries. |
| DV-2 T-05-08 is half a control and cannot fire | **Accurate, and I confirmed both halves independently** — zero callers by grep, null ceiling by execution. WR-06 is a third reason the audit's output would not answer criterion 5 even if the first two were fixed. |
| DV-3 slicing is a property of the critique, not the cascade | **Accurate.** `cascade_tactics` (`cascade.py:505-517`) still passes `channel.constraints` wholesale into `_constraints_block` for all four specialists. Reported, not gated. |
| DV-4 `scored_by` is not authentication | **Accurate.** REQ-007 clause 1 rests entirely on the AST scan; BYPASSRLS means no second tier. |
| DV-5 every ceiling sits on n=2 | **Accurate.** `REPLY_MAX_BUDGET_USD` guards a call that has never been priced — and, per finding 6 above, a call that nothing can currently make. |
| DV-6 the phase ships dark | **Accurate.** `strategy_trigger_enabled: false` (`invariants.yaml:169`), registration gated at `scheduler.py:195-199`. `run_calendar` cannot complete on the production path — verified by executing the resolver. |
| DV-7 plan registers carry pre-fix mitigation text | **Accurate**, and one code artefact has the same problem: `critique.py:438`'s refusal message still names `_activate_reviewed_drafts`, renamed by the CR-03 fix in the same fix pass. Cosmetic. |

**The security fixes themselves, verified behaviourally rather than read:**

- **T-05-01 delimiter forgery.** I ran eight payloads through `refuse_delimiter_forgery`:
  `<<<END-RESEARCH-FINDINGS>>>`, `<<<<<<ANYTHING>>>>>>`, a marker split by U+2028, and `<<<a>>>`
  all raise `DelimiterForgery`; `a < b and c > d` and `<< only two >>` are admitted. Five call
  sites confirmed by grep: `cmo.py:156`, `cascade.py:289` and `:591`, `critique.py:279` and
  `:291`, `replies.py:235`. The shape match `<{3,}[^<>]*>{3,}` is deliberately wider than the
  marker list, so `compare 3 <<< 4 and 5 >>> 6` is also refused — fail-closed on a false
  positive, which is the correct direction.
- **UF-2 lost CAS race.** `cursor.rowcount != 1` is checked **before** `log_event`
  (`cascade.py:819-835`), raising `ActivationRefused(reason="lost_race")`. Correct ordering: the
  event is the forensic record, and writing it then raising would leave a trail the database
  disagrees with.
- **UF-3 empty critic set.** `roles = critic_roles()` bound once and `if not roles: raise
  CascadeFailed` before the loop (`critique.py:432-441`).
- **UF-4 event outside its transaction.** `log_event(conn, "strategy.calendar_built", ...)` is
  now inside the `with conn.transaction():` block (`allocator.py:538-548`), so the slot count
  and the rows it describes commit together.
- **UF-5 run-keyed reads.** `_latest_strategy` is **deleted** — grep finds it only in comments
  explaining why. `_strategy_written_by_this_run` keys on `run_id` with
  `IS NOT DISTINCT FROM` on `channel_id`, and `_strategy_of_this_run` raises rather than falling
  back to newest.
- **CR-02 resume-before-create.** Present in both `run_cascade` (`:342`) and `run_tactics`
  (`:715-720`), keyed on `(run_id, level, channel_id)` and `(run_id, strategy_id, owner_agent)`.
  Migration 010 supplies `strategies.run_id`, `tactics.run_id` and
  `idx_strategies_run_level`, and is applied in production.

---

## Code Review Findings — status in the current tree

`05-REVIEW.md`'s frontmatter still reads `status: issues_found` (3 critical, 12 warning, 6 info)
with no resolution section. Checked against the code, not the commit log.

| Finding | Status | How I checked |
|---|---|---|
| CR-01 undelimited constraints in three prompts | **FIXED** | Five `refuse_delimiter_forgery` call sites; eight payloads probed |
| CR-02 re-execution on interrupted-stage resume | **FIXED** | Resume-before-create in both bodies; migration 010 in production |
| CR-03 activation wider than the critique | **FIXED** | `_activate_the_critiqued_draft`; production statuses asserted per level; both pinning assertions inverted |
| WR-01 torn week measured against a moving target | **FIXED** | `_recorded_slot_count` reads the designed figure from the in-transaction event |
| WR-02 `evidence_refs` records what was shown, not cited | **FIXED** | `cited` threaded through `scripted_cycle`; live leg asserts subset |
| WR-03 `time_block` has no causal link | not re-checked | Design question, out of this report's scope |
| **WR-04 one week per monthly run** | **OPEN** | `_next_week_start()` at `:935`; no other `build_week_calendar` caller; `STRATEGY_DAY_OF_MONTH = "1"` |
| **WR-05 guard checks existence, not completeness** | **OPEN, and confirmed at the schema level** | `SELECT 1` at `guard.py:651`; all six categorical columns nullable in production |
| **WR-06 audit pools channels, derives levels from observations** | **OPEN** | `_load_window` filters on `asset_id` only; `contingency_table` called with no declared levels |
| WR-07 scan scope hand-maintained; `Task` not refused | **FIXED** | `FORBIDDEN_ALLOWLIST_TOOLS` carries `task`/`agent`/`subagent`; scope derived from `PRODUCTION_PACKAGES` and drift-checked — and demonstrated on my own stray files |
| WR-08 `write_post_score` accepts NULL `matured_at` | not re-checked | Phase 6 surface |
| WR-09 / UF-6 reply path has no idempotency | **OPEN**, and unreachable | No production caller; `port.reply...` then `log_event` with no marker |
| **WR-10 no lineage/active uniqueness; rowcount discarded** | **HALF FIXED** | Rowcount check present (UF-2). I read production `pg_indexes`: **neither** unique index exists |
| WR-11 "narrow, never widen" verified by nothing | **OPEN** | Prompt instruction only |
| WR-12 empty critic set reads as approval | **FIXED** | UF-3 |
| **IN-01 assert as control flow** | **HALF FIXED** | `strategy/cmo.py`'s assert is gone; `allocator.py:404` remains |
| IN-02 narrative's stated persistence | not re-checked | Docstring accuracy |
| **IN-03 production-dead code** | **OPEN** | `cascade_asset_strategy:300`, `critique_strategy:565`, `TRACER_SPECIALIST_ROLE` default at `:487` all still exported |
| **IN-04 `get_exploration_floor` does not validate** | **OPEN** | `settings.py:127-134` returns `float(value)` bare |
| **IN-05 bandit degrades silently** | **OPEN** | `except Exception: return None` at `allocator.py:341-344`, no event |
| **IN-06 stale forward references** | **OPEN** | `allocator.py:160` still says "05-02 draws it from the channel's platform" |

---

## Requirements Coverage

| Requirement | REQUIREMENTS.md status | This session's finding |
|---|---|---|
| REQ-011 Falsifiable strategy | `[x]` Met (05-01) | **Confirmed by execution.** The tick is earned. |
| REQ-007 Agents never grade themselves | `[x]` Met (05-03) | **Confirmed.** Row-keyed refusal and non-inheriting exception verified in source; the sibling AST scan demonstrated teeth against files it had never seen. |
| REQ-012 Exploration floor | `[ ]` **Partial (05-02)** | **Correctly unticked, and the entry is accurate.** Adds: the band bounds the input, not the output share. |
| REQ-021 Attributes + decorrelation | `[ ]` **Partial (05-02)** | **Correctly unticked.** But the entry says "05-04 wires it" of the audit — **05-04 did not**, and the audit still has no caller. That sentence should be withdrawn. |
| REQ-005 Evidence threshold | `[ ]` Pending (Phase 06) | **Correctly unticked and NOT re-ticked.** 05-04's revert stands; `activate_strategy` respects the boundary by refusing to replace an active strategy and naming REQ-005, which is not the same as implementing the threshold. |
| REQ-003 No automated outbound engagement | `[x]` Complete (02-04) | **Re-confirmed, and currently stronger than claimed.** `community/` has one public function, `reply_`-prefixed, and it has **zero production callers**. No like/follow/DM surface exists, including through `connectors/ports.ReplyPort`. |
| REQ-009 Spend capped in code | Partial | Phase 5's call sites reserve-then-reconcile; `expected_model_calls` is a roster-derived formula asserted against a recording fake. 24 live calls, all priced, zero `strategy.model_cost_unmeasured`. Production `cost_ledger` is empty. |
| REQ-008 invariants read-only | `[x]` | Holds and is load-bearing here: all four null keys refuse rather than defaulting, and `build_agent_options` refuses `Write`/`Bash`/`Task` in any allowlist for any caller. |

No orphaned requirements: ROADMAP names REQ-007, REQ-011, REQ-012 and REQ-021 for Phase 5, and
all four appear in the plans and in the traceability table. REQ-003 and REQ-005 appear in
05-04's plan without being roadmap-mandated for this phase; both are handled honestly.

**Scope-detail deviations, none of them criteria:**

- **"Ephemeral per-cycle research scouts: competitor, pattern, trend/velocity,
  own-performance."** Grep for `scout` across the codebase returns **nothing**. These were
  realised in Phase 4 as the four deterministic sections of `research/digest.py`, not as agents.
  That is arguably the better design (no model in digest assembly is AST-enforced), but the
  roadmap's artefact does not exist under that name.
- **"Tools restricted per agent at the definition level."** `AgentSpec.extra_allowed` exists and
  every one of the seven ships `()`. The restriction is therefore uniform rather than per-agent:
  the Art Director never gets the publish tool because **no** agent does. Stronger than the
  scope describes, achieved differently.

---

## Test Execution

Run directly in this session against the real networked test project, in three chunks, serially
(two concurrent runs deadlock on the fixture's TRUNCATE — the fourth session to lose time to
this).

| Chunk | Result |
|---|---|
| `tests/test_[a-f]*.py` | **922 passed**, 12 deselected (5m31s) |
| `tests/test_[g-q]*.py` | **811 passed**, 31 deselected — 809 on the first pass plus 2 self-inflicted failures, re-run clean after removing my scripts (8m55s) |
| `tests/test_[r-z]*.py` | **973 passed**, 10 deselected (24m25s) |
| **Total** | **2,706 passed, 0 failed** — 922 + 811 + 973, matching the collection count exactly |

`pytest --collect-only -q -m "not slow"` → **2,706 collected, 53 deselected** out of 2,759.
**The 2,706 figure in the task brief is confirmed independently.** The eleven Phase-5 test files
account for **562** non-slow tests of that total.

**The two failures were mine, and they are worth recording as evidence rather than as noise.**
`test_connections_are_constructed_only_inside_the_db_module` and
`test_the_cascade_scan_scope_covers_every_module_that_joins_the_cascade` both went red on the
four query scripts I had left in the repo root, naming each by file and line. That is the D-05
chokepoint tripwire and the WR-07 scope check working against inputs neither had ever seen.
Removing the scripts returned the file to 55 passed.

**Slow tests were NOT run.** Per the brief and 04-VALIDATION's run-hygiene note, `-m slow`
spends real money and one test rewrites committed fixtures. The two degraded-live cascades are
therefore taken from 05-05-SUMMARY's reconciled `cost_ledger` figures rather than reproduced;
their *code* was verified by reading, and their headline gap — the monkeypatched floor — was
found by reading rather than by running.

---

## Anti-Patterns

Scanned `strategy/`, `agents/`, `learning/`, `community/`, `publish/guard.py` and
`orchestrator/stages/strategy_stage.py` for `TBD` / `FIXME` / `XXX` / `HACK` / `TODO`:
**none found.** No debt markers, no placeholder returns, no stubbed handlers.

Two documentation-integrity notes, held to the same standard the phase applies elsewhere:

- `strategy/critique.py:438`'s refusal message names `_activate_reviewed_drafts`, a function the
  same fix pass renamed.
- `strategy/allocator.py:160` still carries "05-02 draws it from the channel's platform" as a
  forward commitment; 05-02 has happened and it does not.

One structural note: `.planning/WINDOWS.md` has been **unwritable since entry 32** (an invalid
`"kind": "structural-gap"` that the validator reads before every append). The ship gate reads
that ledger, so it keeps evaluating stale entries while every defect found since goes
unrecorded — including all of Phase 5's. This is logged in the phase's own
`deferred-items.md` and is not Phase 5's to fix, but it means the ledger cannot be used as
evidence about this phase either way.

---

## Human Verification Required

1. **`exploration_floor`.** A number in 0.15–0.25, or an explicit decision to keep refusing.
   This is the single highest-leverage unblock in the phase: it is the only thing standing
   between criterion 3 and a verdict, and the only reason criterion 1's calendar leg is
   monkeypatched in every proof. REQ-008 makes it operator-only.
2. **`pairwise_correlation_ceiling`, and the rounding ruling.** Two decisions in one sitting.
   The ceiling is a statement about tolerated attribute drift this project has never made —
   0.3 is a textbook convention, an aligned quarter measures 0.07 and a straddling one 0.244.
   Separately: does criterion 3's 25% bind the SHARE? If yes, `MAX_POSTS_PER_WEEK`'s lower end
   needs a floor; if no, the criterion needs amending.
3. **Read the two blocked live cascades end to end.** 05-VALIDATION's "Strategy drafts are worth
   acting on" is still open, and the two runs give it real material: Growth caught a
   cross-formula KPI comparison and an invariant laundered from a platform analogy. Whether the
   right response is a charter change, a better input, or nothing is a judgement.
4. **The per-level critique decision.** Accept that asset and channel rows stay `draft`
   permanently, or authorise `(1 + channels)` extra five-critic rounds per run at roughly
   $0.42–$0.55 each on an n=2 measurement. `NOT_REVIEWED_REFUSAL` records both options with
   their costs; the fix pass explicitly declined to choose.
5. **`strategy_trigger_enabled` stays false.** Recommended without reservation — see below.

---

## Gaps Summary

The engineering here is of the same standard as Phase 4's and its self-reporting is again more
honest than most verification documents. The post-fix tree is materially better than the
reviewed one: all three Criticals are genuinely closed, all four unregistered security findings
are closed, and the CR-03 fix inverted the two test assertions that had encoded the bug rather
than deleting them — which is the harder and more honest of the two available moves.

**Three criteria are MET** — 2, 4 and 6. Criterion 2 is met outright and I verified it by
execution. Criteria 4 and 6 are met as rules, and both are built ahead of the callers that will
exercise them.

**One is PARTIAL** — criterion 1. The cascade mechanism is proven through the production state
machine and two live runs did real work on real degraded research. But the production database
holds zero strategies, zero strategy events and zero ledger rows; and **every cycle proof in the
repository, including both live ones, monkeypatches out the production calendar refusal.** No
calendar has ever been built by code that read the invariant.

**Two are not met, and the causes are different in kind:**

- **Criterion 3 is BLOCKED** on one operator number, plus a rounding rule that puts the share
  above its own stated ceiling across a third of the legal input space. The blocked half will
  clear the day the number is written; the rounding half needs a ruling.
- **Criterion 5 is NOT MET** on three independent grounds. Two are operator- or wiring-shaped
  (null ceiling, no caller). The third — WR-06's pooled window and underived levels — is a code
  defect that would make the audit's answer the wrong number even after the other two are fixed.

**Nine review findings remain open in the tree** (WR-04, WR-05, WR-06, WR-09/UF-6, WR-10's index
half, WR-11, IN-03, IN-04, IN-05, IN-06), and `05-REVIEW.md` still carries `issues_found` with no
resolution section. Two of them — WR-05's nullable columns and WR-06's pooled window — bear
directly on criteria this report is grading.

**Recommendation: do not flip `strategy_trigger_enabled`.** Beyond the two null keys the phase
already names, an unattended monthly cascade today would fail at `run_calendar` on the very
first run (`resolve_exploration_floor` raises before anything else happens), would write
governance rows into a database that has never seen one, and would do so through a migration
path with no production caller. The phase is right to ship dark, and the dark flag is the reason
its entire 21-threat register is survivable.

---

*Verified: 2026-09-06*
*Verifier: Claude (gsd-verifier)*
*Evidence gathered independently: the full 2,706-test non-slow suite run in three chunks, seven
behavioural probes executed against shipped functions, direct read-only queries against the
production Supabase project including its indexes, constraints and column nullability, and an
unplanned live mutation test of the D-05 chokepoint scan.*
