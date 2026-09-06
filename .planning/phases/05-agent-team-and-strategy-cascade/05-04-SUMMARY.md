---
phase: 05-agent-team-and-strategy-cascade
plan: 04
subsystem: strategy
tags: [req-003, req-005, req-011, rubric-critique, domain-slicing, community-manager, call-count-formula, activation-policy, resume-safety, dark-trigger, mutation-testing]
status: complete

requires:
  - phase: 05-agent-team-and-strategy-cascade
    plan: 01
    provides: "agents/roster.py AgentSpec + ROSTER; agents/hypotheses.py CritiqueVerdict/StrategyOutput/TacticOutput; strategy/__init__.py reservation-then-reconcile ledger + insert_strategy; strategy/cascade.py bounded-call shape; orchestrator/stages/strategy_stage.py with all four stage names registered; the $0.10-$0.29 per-call measurement"
  - phase: 05-agent-team-and-strategy-cascade
    plan: 02
    provides: "strategy/allocator.py build_week_calendar with the fractional-factorial design and its one-transaction week"
  - phase: 05-agent-team-and-strategy-cascade
    plan: 03
    provides: "tests/conftest.py SEEDED_ATTRIBUTES; the content_attributes-before-publish precondition every seeded publication now owes"
  - phase: 02-publish-path
    provides: "connectors/ports.py the port-as-Protocol convention + FailMode; connectors/fakes/base.py FakeAdapterBase; publications/content_items schema"
  - phase: 03-generation-pipeline
    provides: "generation/copy.py PROHIBITION_OPEN/CLOSE delimiter discipline -- the positional-assertion pattern both new prompt builders copy"
  - phase: 04-research-engine
    provides: "research/digest.py SingleLine, the canonical third-party-text fold"
provides:
  - "strategy/critique.py: five specialists, five slices, five bounded calls. slice_constraints_for + critique_draft + CritiqueOutcome/CritiqueBlocked"
  - "agents/hypotheses.py CONSTRAINT_DOMAINS + CASCADE_MECHANICAL_KEYS: the constraints contract the slicer routes on and the charters produce"
  - "agents/roster.py critic_roles()/tactic_roles(): roster-DERIVED role sets, which is what makes the call-count assertion not a number checking itself"
  - "strategy/cascade.py expected_model_calls(channels): the per-run cost shape as a formula, asserted against a recording fake"
  - "strategy/cascade.py activate_strategy + ActivationRefused: the ONLY path to status='active', with REQ-005's boundary in one function"
  - "community/: the Community Manager, reply_-prefixed only, behind a D-10 port with a fake and no live adapter"
  - "config strategy_trigger_enabled + the gated monthly registration: the cascade ships dark"
  - "orchestrator/main.py trigger_strategy_pipeline + trigger_emergency_strategy_rerun"
affects: [05-05, 06-learning-loop]

actuals:
  tokens: 48000
  tasks: 3
  commits: 4

tech-stack:
  added: []
  patterns:
    - "a constraints CONTRACT (domain key -> owning role) declared in the schema module, so the slicer and the charters that produce the keys are one convention rather than two readings"
    - "fail-closed SLICING: a key nobody owns reaches NO critic and is reported -- broadcasting an unrecognised key to everyone is the smuggling channel itself"
    - "an architectural claim and an evidentiary one kept apart in the same docstring, with the [M] one explicitly forbidden from being restated as evidence"
    - "a cost CONSTANT replaced by a FORMULA over the roster, asserted against a recording fake and parametrized over three widths so the shape is asserted rather than one point"
    - "a blocked gate recorded as a frozen dataclass rather than raised, because the outcome must be persisted alongside the evidence that produced it"
    - "a port whose method returns None because no response shape has ever been observed -- a recorded absence in place of a transcription header"
    - "a transport double that answers by WHAT WAS ASKED (schema title + charter) rather than by call position, so a repeated stage succeeds and an invocation count becomes the only thing that can fail"

key-files:
  created:
    - strategy/critique.py
    - community/__init__.py
    - community/replies.py
    - connectors/fakes/fake_reply.py
    - tests/test_strategy_critique.py
    - tests/test_community_replies.py
    - tests/test_strategy_stage_full.py
  modified:
    - agents/hypotheses.py
    - agents/roster.py
    - strategy/cascade.py
    - orchestrator/stages/strategy_stage.py
    - orchestrator/scheduler.py
    - orchestrator/main.py
    - config/invariants.yaml
    - config/settings.py
    - connectors/ports.py
    - tests/seeded_strategy.py
    - tests/test_strategy_cascade.py
    - tests/test_permission_discipline.py
    - tests/test_no_text_render_bypass.py

key-decisions:
  - "CritiqueBlocked is a frozen dataclass RECORD, not an exception. A blocked critique is a legitimate cycle outcome -- drafts stay draft, tactics and calendar still run -- so it must be PERSISTED into output_json alongside all five verdicts. An exception would either abort the stage (losing the four verdicts that are the evidence) or be caught and unpacked at its single call site, which is a record wearing a raise"
  - "Critics do NOT reuse the roster's system_prompt. That charter instructs a TacticOutput with an owner_agent stamp; a critic returns a CritiqueVerdict, so reusing it would tell the model to produce an object the schema then refuses -- a dead letter we caused ourselves. The MODEL still comes from the roster, so CLAUDE.md's table keeps one point of contact"
  - "Growth alone is shown the draft's hypotheses, and that IS its slice: target_kpi, threshold and evaluation_window_days are measurement objects and nobody else's domain. Asserted in both directions -- Growth's prompt contains them, the other four prompts do not"
  - "critic_roles() is derived as 'the roster minus the authors' rather than listed. The CMO wrote the draft and the SMM narrowed it, so neither reviews it -- REQ-007's nobody-grades-their-own-work boundary drawn one level up. tactic_roles() is derived from output_schema is TacticOutput, which is why Growth is excluded BY ITS TYPE"
  - "expected_model_calls is a FUNCTION of the roster and the channel count, not a constant. A constant would be a number checking itself: adding a seventh agent would change the real cost and leave the assertion green. A test proves the formula moves when the roster does"
  - "The critique round is per RUN, not per channel -- the critics review the PORTFOLIO draft, which is one document however many channels hang off it. Asserted on the ledger at three channels, so a compensating change elsewhere cannot hide it"
  - "activate_strategy returns 'already_active' rather than refusing an active row. A crash between two levels' activations leaves the first active, and the re-driven stage must finish the job rather than report its own earlier work as an obstacle"
  - "The calendar's idempotency key is the CHANNEL-week, not the tactic-week. A second run writes new channel strategies and new tactics, so a tactic-keyed check finds nothing and plans a second week on top of the first. Found by a test that expected a refusal and got 'completed'"
  - "CALENDAR_TACTIC_ROLE = copywriter, chosen and documented rather than 'whichever tactic ran last'. content_items holds ONE tactic_id and a channel now has four; copy is the only domain that applies to 100% of slots. Phase 6 grading a post by its tactic_id is grading it by its copy direction alone, and the docstring says so"
  - "ReplyPort.reply_to_comment_on_own_post returns None. No provider's reply response shape has ever been observed by anybody on this project -- the Zernio price line is the whole of what is known, [M] -- and D-08 forbids inventing one. The narrowest honest contract, not a fabricated reply_id"
  - "No new generate_voiceover or generation_jobs call site was introduced (RESEARCH Open Question 4). The Video Producer writes a tactics row and nothing else, so T-03-23's positional-zip trap is never armed by this phase. Recorded as a test over both touched packages, not as a sentence"

metrics:
  duration: "~5h"
  completed: 2026-09-06
  suite_before: 2462
  suite_after: 2559
  new_tests: 97
  live_cost_usd: 0.00
---

# Phase 5 Plan 04: Full cascade breadth, rubric critique, and the Community Manager Summary

Five specialists now review a draft strategy against **only their own domain's slice**, the
cascade fans out across every active channel with a **per-run call count that is a formula
rather than a constant**, activation stops exactly where REQ-005 says it must, and the
Community Manager can reply to a comment on our own post and structurally cannot do anything
else. The whole thing ships dark.

## What was built

| Artefact | What it does |
|---|---|
| `strategy/critique.py` | `slice_constraints_for` (fail-closed), `critique_draft` (five bounded calls, no shared conversation), `CritiqueOutcome`/`CritiqueBlocked`. Per-role critique charters distinct from the roster's tactic charters |
| `agents/hypotheses.py` | `CONSTRAINT_DOMAINS` (domain key → owning role) and `CASCADE_MECHANICAL_KEYS`. The constraints contract, declared once |
| `agents/roster.py` | `critic_roles()` / `tactic_roles()`, both DERIVED; `AUTHORING_ROLES`; the CMO and SMM charters now instruct the domain-key shape, built from `CONSTRAINT_DOMAINS` rather than typed out |
| `strategy/cascade.py` | `cascade_asset_level` / `cascade_channel_level` split out; `expected_model_calls(channels)`; `activate_strategy` + `ActivationRefused`; `bounded_specialist_call` promoted from private with schema/charter overrides |
| `community/` | `ReplyDraft`, own-post verification, one bounded Haiku call, one injected port. One public function, `reply_`-prefixed |
| `connectors/ports.py` + `fakes/fake_reply.py` | The fifth port and its fake, contract-grounded by recorded absence |
| `orchestrator/stages/strategy_stage.py` | All four bodies widened: multi-channel cascade, five-critic critique with activation, per-domain tactics, per-channel calendar with channel-week idempotency |
| `config` + `scheduler` + `main` | `strategy_trigger_enabled: false`, the gated monthly cron, `trigger_strategy_pipeline`, `trigger_emergency_strategy_rerun` |

97 new tests. Suite **2,462 → 2,559** non-slow, 0 failing. **Zero model calls; $0.00.**

## The per-run call-count constant, and its arithmetic

`strategy.cascade.expected_model_calls(channels)`:

```
  1                                the CMO's monthly session      (run_agent_stage)
+ 1                                the SMM's asset level          (once per run)
+ channels                         the SMM's channel level        (once per channel)
+ len(critic_roles())              the critique round             (once per run)
+ channels * len(tactic_roles())   one tactic per domain per channel
```

With today's roster (`critic_roles()` = 5, `tactic_roles()` = 4):

| Channels | Calls |
|---|---|
| 1 | 12 |
| 2 | **17** |
| 3 | 22 |

**It is a function, not a constant, and that is the whole point.** A constant would be a number
checking itself — adding a seventh agent would change the real cost and leave the assertion
green. `test_the_formula_moves_when_the_roster_does` removes `video_producer` from `ROSTER` and
asserts the answer drops by exactly `1 + channels`.

`test_the_observed_call_count_equals_the_formula` is parametrized over **1, 2 and 3 channels**,
so what is asserted is the SHAPE. A change that made the critique per-channel would still match
at one channel; it fails at two. And `test_the_critique_round_is_per_run_not_per_channel` reads
the count off `cost_ledger` at three channels rather than inferring it from the total, so a
compensating change elsewhere cannot hide it.

**What this does NOT say.** It does not say what a run costs. The only cost measurements this
project has are 05-01's two live runs — $0.10–$0.29 per bounded Sonnet call, the same call
varying nearly 3× between runs minutes apart, $0.8387 for five calls. Seventeen calls at that
range is single-digit dollars, and that sentence is an extrapolation, written as one, in
`config/invariants.yaml`'s comment on the flag. Nothing in the codebase reads it as a figure.

## The budget ceilings are derived, and say what from

Every new call site uses **$0.60**, imported from `strategy/cascade.py` where the derivation
lives, not re-chosen:

- Highest single-call cost ever measured: **$0.29** (smm asset, run 1).
- Observed run-to-run variance on the same call: **~3×**.
- A guessed **$0.30** ceiling refused a normal call live on 2026-09-05.
- So: roughly 2× the highest observation. `test_..._the_derived_ceiling` asserts
  `>= 2 * 0.29` rather than `== 0.60`, so the relationship to the measurement is what is
  checked, not the number.

`community/replies.py` reuses the same figure and explains why it is **not** scaled down for a
Haiku call: nothing has measured a Haiku call through this SDK either, the variance is 3×, and
a ceiling set too low costs a refused reply while one set too high is bounded by REQ-009's
rolling-sum breaker — which is the control that actually caps spend. A test asserts the file
still contains the `$0.10-$0.29` provenance string, so a future edit cannot leave the number
without its derivation.

**The recorded absence still stands.** A budget refusal arrives as `ResultError` with no
`ResultMessage`, so `on_cost` never fires and the reservation stays at its ceiling with
`strategy.model_cost_unmeasured` written. `test_a_failed_critic_still_leaves_its_ledger_row`
asserts both halves — the row at `Decimal("0.60")` and exactly one absence event.

## Criterion: each critic sees only its own slice — demonstrated, not asserted

The fixture carries **every** domain, each with a distinct sentinel token, so a leak names which
domain leaked into which critic. Then, through the **real** `critique_draft`:

- `test_a_sentinel_planted_in_the_copy_slice_never_reaches_the_art_director` — the plan's named
  test, and it asserts the absence of **every** other domain's token, not just copy's.
- `test_the_untrusted_slice_lives_inside_the_delimited_region` — positional, per
  `generation/copy.py`'s discipline. "The token is in the prompt" is true of a correct prompt
  and of one that pasted the draft into the instructions; only the region tells them apart.
- `test_only_the_growth_critic_is_shown_the_draft_hypotheses` — asserted in both directions.
- `test_no_prompt_carries_another_critics_verdict` — the architectural claim as a test. A run
  where the first critic dissents produces prompts **byte-identical** to a run where it does
  not.
- `test_a_key_nobody_owns_goes_to_no_critic_at_all` — fail-closed. The instinct to broadcast an
  unknown key IS the smuggling channel: a drafting model that invents `ops_override` would get
  it in front of all five.

### The sycophancy claim, kept where RESEARCH put it

Two statements, and only one is evidence. Both are in `strategy/critique.py`'s docstring, apart:

**Architectural, holds by construction:** there is no shared conversation. No critic can see,
quote or agree with another's verdict because no critic is ever shown one. "Agreeing with
whoever asserted first" is not a risk this design mitigates — it is a behaviour the design
cannot express. Checkable, and checked.

**Evidentiary, and `[M]`:** that sycophancy-in-critique-loops is a documented LLM failure mode
at all. 05-RESEARCH (Assumption A4) looked for a named, disclosed-methodology source meeting
this project's `[V]`/`[E]` bar and did not find one. The docstring forbids restating it as
evidence and records that the single-round design is chosen on **cost and determinism** — five
bounded calls with a counted total versus a loop whose length a model decides — and would remain
right if the sycophancy literature turned out to be worthless.

## The activation policy, and its exact refusal wording

`strategy.cascade.activate_strategy` is the only path to `status='active'`
(`test_activation_is_the_only_path_to_active_in_the_strategy_package` asserts exactly one
`SET status = 'active'` in the package).

| Situation | Result |
|---|---|
| Nothing active at this level | `"activated"` — bootstrap, not a change |
| This exact row already active | `"already_active"` — idempotent, for resume |
| Row is not a draft | `ActivationRefused(reason="not_a_draft")` |
| `evidence_refs` empty | `ActivationRefused(reason="no_evidence")` |
| A DIFFERENT row is active at this level | `ActivationRefused(reason="active_exists")` |

The `active_exists` message, verbatim:

> refusing to activate strategy {id}: strategy {incumbent} is already active at the {level!r}
> level for this (asset, channel). Replacing an active strategy is a STRATEGY CHANGE, and
> REQ-005 forbids one below the evidence threshold — that path is Phase 6's evidence-gated
> promotion, not this cascade's. The draft stays draft.

**Where the boundary actually falls, and why it is not obvious.** REQ-005 forbids a strategy
*change* below the evidence threshold. Activating where nothing is active is not a change —
there is no prior strategy for it to be a change *from*, and refusing it would leave a system
that can never have a first strategy. Replacing something active is a change, and the gating for
that needs measured posteriors that do not exist yet.

Writing `challenger` instead of refusing was rejected: the status vocabulary has that value, but
what makes something a challenger is an experiment design nobody has written, and inventing one
here would put Phase 6's policy in the file of whoever typed it.

`no_evidence` refuses *before* `strategies_active_needs_evidence` can fire, deliberately — the
CHECK would surface as a raw Postgres error inside a stage transaction, and an operator reading
a dead letter needs "this cascade read no research", not a constraint name. A degraded cycle
still completes: drafts, tactics and a full calendar, asserted.

## REQ-003 and the Community Manager

The own-post check **is** the rule, not validation around it. By name, "reply to comment X" on
our post and on a stranger's are the same call; the only thing distinguishing them is whether X
hangs off a `publications` row this system wrote with `status='published'`.

It runs first — before the ledger, before the model call, before the port — and
`test_the_refusal_costs_nothing` asserts on the **ledger row count**, because a refusal that
happened after the draft would still raise and a `pytest.raises` check would stay green while
the money was spent and a draft nobody may send existed.

**The tripwire covers the package**, added in the commit that created it (the eighth package,
and the drift check is why it is not the eighth time it was forgotten). Teeth demonstrated
twice: over a synthetic module shaped like `replies.py` that grew one extra method — which is
how this rule would actually be broken, not by somebody writing `def spray_comments()` — and
over the real package. `PHASE_5_PACKAGES` also gained `community`, so the no-subagent scan
covers it.

**No outbound surface exists.** One public function, `reply_`-prefixed, asserted by inspecting
the module namespace with a non-vacuity probe (planting `notify_followers` turns it red). One
port method, itself `reply_`-prefixed. One AST-asserted call site. And
`test_nothing_in_this_repository_calls_the_reply_path_unattended` scans five packages for a
caller: there is none, because whether the system answers comments on a schedule is an operator
decision about the account's voice and risk that has not been made.

**Haiku stays labelled discretion.** CLAUDE.md's table assigns this role no tier. The model is
read off the roster's `discretion_note`-carrying entry, never restated, and a test asserts the
note exists.

## Mutation verification — twelve run, twelve reverted

### Task 1 — the critique round

| # | Mutation | Result |
|---|---|---|
| A | whole `constraints_json` handed to every critic | **RED** — the sentinel test, on its primary assertion |
| B | short-circuit on the first blocking verdict | **RED — 3**, incl. the all-verdicts and prompt-identity tests |
| C | `StructuredCallFailed` swallowed into `approves=true` | **RED — 2** — a failed call read as approval |
| D | wrong-role verdict accepted as this critic's | **RED** — the signature test |
| E | unclaimed keys silently unreported | **RED — 2** — both report tests |

### Task 2 — the Community Manager

| # | Mutation | Result |
|---|---|---|
| F | `status != 'published'` disabled | **RED — 2** — pending and failed |
| G | own-post check moved AFTER the draft | **RED — 2** — the ledger-row count and the drafted-anyway assertion |
| H | comment body not folded | **RED** — the newline-forging test |
| I | `community` removed from `PRODUCTION_PACKAGES` | **RED — 3**, incl. the by-name coverage test |

### Task 3 — breadth, activation, resume, the flag

| # | Mutation | Result |
|---|---|---|
| J | activation allowed to replace an active row | **RED** — the refusal test |
| K | `resume_run`'s completed-skip disabled | **RED, but on `StageClaimFailed`** — see below |
| K2 | completed stages reset to pending and re-executed | **RED, but on `'failed' != 'completed'`** — see below |
| L | the monthly trigger registered unconditionally | **RED** — the dark-flag test |

### K and K2: the assertion that had never gone red, recorded verbatim

The plan asked for "re-invoke the CMO on resume — the invocation-count test must fail." It
did not.

**K** disabled `if status == "completed": continue` in `resume_run`. Two tests went red on
`StageClaimFailed: stage 1 ('strategy_cascade') ... is not claimable (status 'completed')` —
the state machine's own claim guard fires first, so the assertion never ran.

**K2** made completed stages re-executable by resetting them to `pending`. Both tests went red
on `assert 'failed' == 'completed'` — the positional script ran out, the re-executed CMO was
handed a critic's verdict payload, and the run dead-lettered.

**So the test noticed both mutations without NAMING either.** `executions.count(STAGE_CASCADE)
== 1` was never the failing assertion, and it would have stayed green with a longer script. This
is 05-03's `_prose_ids` shape exactly — a test that can only fail through something other than
its operative claim — and it was closed the same way: **a new direct test, not a reshaped
assertion.**

Doubling the positional script does not fix it, because a resume restarts at call index 4, not
0. What does is `SchemaRoutedQuery`, a transport that answers by **what was asked** — routing on
the JSON-schema title in the options and, for the two per-role schemas, on which charter the
options carry. Under it a repeated stage gets correct answers and *succeeds*, the run completes,
and the count is the only thing left that can notice.

`test_the_resume_does_not_re_invoke_the_cmo_even_when_a_second_call_would_work` counts CMO
invocations directly. **K2 re-applied: RED on `assert 2 == 1`**, its primary assertion, with the
message naming the cost — a second monthly session, a second month's money, a second portfolio
strategy for the same month.

## The finding the tests produced, not the reasoning

**The calendar's idempotency key was wrong, and only running it showed that.**

`_week_already_planned` was first keyed on `(tactic_id, week_start)` — the obvious key, since
`content_items.tactic_id` is the only link a content item has. It is correct for the resume case
and **wrong for the case that matters more**: a second run writes new channel strategies and a
new set of tactics, so a tactic-keyed check finds nothing and plans a second week on top of the
first. Twenty posts for a week somebody sized at ten, with nothing in either row saying which
week they belong to. An emergency re-run days after the monthly cascade is exactly that
scenario, and it is a supported operation.

Caught by `test_a_partially_planned_week_is_refused_rather_than_topped_up`, which expected a
refusal and got `'completed'`. The key is now the **channel**-week, joined through
`tactics → strategies`, and `test_a_second_run_in_the_same_week_does_not_double_the_calendar`
was added for the scenario the fix exists for.

A **partial** count is refused rather than topped up: `build_week_calendar` writes a week in one
transaction, so a partial week cannot come from a crash, and adding the missing slots would
paper over whatever did produce it.

**A second, smaller one.** `test_nothing_detects_a_step_change_and_calls_the_rerun_automatically`
first used a text search and flagged `orchestrator/scheduler.py` — whose *comment* explains that
the emergency path deliberately bypasses the flag. The flag-the-prose trap, whose obvious fix is
deleting the explanation. Narrowed to `ast.Call`, with a non-vacuity probe.

## Deviations from Plan

### 1. [Design] `CritiqueBlocked` is a record, not an exception

The plan's artifact list exports `CritiqueBlocked` and says a blocking verdict is "recorded with
the role and conflicts". Shipped as a frozen dataclass. A blocked critique is a legitimate cycle
outcome that must be persisted into `output_json` alongside the four other verdicts; an
exception would either abort the stage (losing the evidence) or be caught and unpacked at its
one call site. It also keeps `strategy/critique.py` free of a dependency cycle with
`cascade.py`, where the consequence lives.

Two separate maps — `conflicts_by_role` and `failures_by_role` — because a specialist objecting
and a critic that never answered are facts an operator acts on differently, and collapsing them
would let "the model was unreachable" read as "the copywriter objected".

### 2. [Design] The reply port lives in `connectors/`, not in `community/`

The plan put the port in `community/replies.py`. It is in `connectors/ports.py` with its fake in
`connectors/fakes/fake_reply.py` — the house D-10 convention the plan's own `read_first` points
at. `connectors/ports.py`'s docstring now says five ports.

### 3. [Rule 2 — Missing critical] `bounded_specialist_call` promoted from private

`_bounded_call` was private to `cascade.py` and holds the reservation-then-reconcile ORDER whose
duplication 04-VERIFICATION measured at 20× under-recording. Both new call sites (critique,
replies) need it, so it is package-public with optional `schema`/`system_prompt` overrides
rather than copied. The model still comes from the roster in every case.

### 4. [Design] `cascade_asset_strategy` split rather than replaced

The tracer's two-call function survives and 51 existing tests keep driving it; the stage body
now calls `cascade_asset_level` once and `cascade_channel_level` per channel. Re-deriving the
asset level per channel would give a three-channel asset three asset strategies, each channel
narrowing a different parent, and the lineage walk would read as three complete trees.

### 5. [Rule 1 — Bug] REQ-005 was NOT marked complete, and the tooling's tick was reverted

The plan's frontmatter lists `requirements: [REQ-003, REQ-005, REQ-011]`, and
`requirements mark-complete` duly ticked REQ-005's checkbox in `.planning/REQUIREMENTS.md`.
**That was reverted.** REQ-005's own verification contract reads: *"test feeds n below threshold
and asserts no strategy transition fires"* — an evidence threshold computed from an attribute's
observed variance, over ~20–30 observations. Nothing here computes one, because nothing in this
system has 20–30 matured observations of anything.

What this plan did is respect REQ-005's **boundary**: activation refuses to replace an active
strategy and defers to the gated path by name. Ticking the box would launder "we stopped at the
line" into "we implemented the rule" — the `[M]`-into-fact failure mode in a different costume,
and REQ-005 would then read as satisfied to the milestone audit while the threshold that
actually protects the system does not exist.

REQ-003 and REQ-011 were already `[x]` from earlier plans and are untouched. `REQUIREMENTS.md`
is therefore unchanged by this plan.

### 6. [Design] Existing tracer assertions updated, not deleted

`test_a_whole_strategy_run_produces_a_populated_calendar` asserted `enforced is False` and one
tactic. Both were true statements about a tracer and are now false. Updated to assert the new
truths (five verdicts, `enforced is True`, three activations, one tactic per domain) so the
tracer's own run cannot regress to recording-only — rather than deleted, which would have
removed the only single-channel end-to-end assertion.

## Known Stubs

| Stub | File | Why, and what resolves it |
|---|---|---|
| No live reply transport; `ReplyPort` returns `None` | `connectors/ports.py`, `connectors/fakes/fake_reply.py` | No provider's reply response shape has ever been observed — Zernio's "inbox (comments + DMs)" price line is the whole of what is known, `[M]`. D-08 forbids inventing one, so the port is the narrowest honest contract. A later plan transcribes a real endpoint and widens the one signature |
| No caller invokes `reply_to_comment_on_own_post` | `community/replies.py` | By design, and asserted by a five-package scan. An unattended reply cadence is an operator decision about the account's voice and risk |
| Nothing detects a step-change to call `trigger_emergency_strategy_rerun` | `orchestrator/main.py` | Detection needs matured outcomes against an evidence threshold (REQ-004, REQ-005) — Phase 6's learning loop. The entry point exists; a caller wired before the detector would be a re-run fired on a rule nobody wrote. Asserted by AST |
| `content_items.tactic_id` records the COPYWRITER tactic only | `orchestrator/stages/strategy_stage.py::CALENDAR_TACTIC_ROLE` | The schema holds one tactic per item and a channel now has four. Copy is the only domain applying to 100% of slots, which is the one non-arbitrary choice available. Documented that Phase 6 grading a post by its `tactic_id` is grading it by its copy direction alone; the honest fix, if needed, is a link table |

## The two gaps that are not stubs

**`exploration_floor` is still null.** Every test here supplies 0.20 explicitly and says so. No
calendar has ever been built on the production invariant path. Unchanged from 05-01, and the
operator item is unchanged: a number in 0.15–0.25 makes the calendar stage runnable unattended.

**`strategy_trigger_enabled` is false and the cascade is dark.** Third application of T-03-22,
and its own reason: the other two flags gate jobs that spend money or touch third parties, this
one gates a job that **writes governance** — constraints every level below is bound by, promoted
to `active` when the critique passes. Also: nothing downstream consumes a calendar yet
(`generation_trigger_enabled` is false too), so a tick today would pay for a plan nobody
executes.

## Threat Flags

None. Every trust boundary this plan crosses was in its `<threat_model>` and each has a test:
T-05-14 (cross-domain smuggling) is the sentinel/delimiter group plus mutation A; T-05-15
(outbound engagement in `community/`) is the extended scanner with two demonstrations plus
mutation I; T-05-16 (hostile comment text) is the fold-and-delimit group plus mutation H;
T-05-17 (unattended spend) is the dark-flag group plus mutation L; T-05-18 (ungated activation)
is the activation group plus mutation J.

No stub, skipped test or unrun `<verify>` was left behind that is not listed above, so nothing
was appended to `.planning/WINDOWS.md`.

## Verification

| Check | Result |
|---|---|
| `tests/test_strategy_critique.py` | 33 passing |
| `tests/test_community_replies.py` | 24 passing |
| `tests/test_strategy_stage_full.py` | 36 passing |
| `tests/test_strategy_cascade.py` | 52 passing |
| `tests/test_permission_discipline.py` | 44 passing |
| Chunk 1 (`test_[a-f]*`) | **917** passing (was 893) |
| Chunk 2 (`test_[g-q]*`) | **737** passing (was 733) |
| Chunk 3 (`test_[r-z]*`) | **905** passing (was 836) |
| **Non-slow total** | **2,559 passing, 0 failing** (baseline 2,462) |
| Live cost | **$0.00** — no model call in any task |

## Self-Check: PASSED

All seven created source/test files present on disk (`strategy/critique.py`,
`community/__init__.py`, `community/replies.py`, `connectors/fakes/fake_reply.py`,
`tests/test_strategy_critique.py`, `tests/test_community_replies.py`,
`tests/test_strategy_stage_full.py`). All four task commits present in `git log`:
`bf71cac` (task 1), `6fac5a4` (task 2), `540760c` (task 3), `42ee919` (the
survivor-closing test). `community` present in `PRODUCTION_PACKAGES` and in
`PHASE_5_PACKAGES`; `strategy_trigger_enabled: false` present in
`config/invariants.yaml`.
