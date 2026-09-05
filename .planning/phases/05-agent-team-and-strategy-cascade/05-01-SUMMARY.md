---
phase: 05-agent-team-and-strategy-cascade
plan: 01
subsystem: strategy
tags: [req-011, falsifiability, pydantic-gate, agent-roster, cascade, exploration-floor, content-attributes, cost-ledger, mutation-testing, tracer]
status: complete

requires:
  - phase: 01-foundation
    provides: "orchestrator/state_machine.py create_run/claim_stage/resume_run; orchestrator/agent_stage.py run_agent_stage + run_structured_call; agents/options.py build_agent_options chokepoint; agents/schemas.py StageOutput + json_schema; config/settings.py fail-closed invariant readers; db/client.py log_event; db/spend_guard.py check_spend_cap"
  - phase: 02-publish-path
    provides: "db/migrations/002_full_schema.sql strategies / tactics / content_items / content_attributes / cost_ledger"
  - phase: 03-generation-pipeline
    provides: "generation/copy.py COPY_MODEL + AGENT_ROLE and the bounded-specialist pattern; generation/pipeline.py AGENT_ROLE; tests/test_generation_cost_ledger.py ledger-ORDER discipline"
  - phase: 04-research-engine
    provides: "research/tagging.py TAGGING_MODEL and the reservation-then-reconcile ledger shape; research/digest.py SingleLine fold; research_findings / trend_signals tables"
provides:
  - "agents/hypotheses.py: REQ-011's mechanical gate. A narrative-only strategy cannot be CONSTRUCTED, so it cannot reach an INSERT"
  - "agents/roster.py: the seven standing agents as frozen typed records with CLAUDE.md's model table pinned structurally"
  - "strategy/ package: the cascade spine -- CMO session, SMM asset+channel levels, specialist tactics, Growth critique, calendar allocator"
  - "orchestrator/stages/strategy_stage.py: PIPELINES['strategy'] registered with all four stage names, resume-safe"
  - "orchestrator/agent_stage.py: on_cost and owns_transition, so a resume_run-driven body can use run_agent_stage without double-transitioning"
  - "tests/seeded_strategy.py: constructed cascade inputs, labelled as constructed in the file that holds them"
affects: [05-02, 05-03, 05-04, 05-05, 06-learning-loop]

actuals:
  tokens: 51200
  tasks: 3
  commits: 4

tech-stack:
  added: []
  patterns:
    - "closed vocabulary as an explicit Literal with the runtime tuple derived by typing.get_args -- one spelling that a static checker and the runtime both see"
    - "a KPI_MEASUREMENT_SITES map, so 'the vocabulary is closed AND already measured' is one checkable fact rather than a paragraph"
    - "an optional narrative field declared precisely so the narrative-only refusal is attributable to the missing hypothesis, not to extra='forbid'"
    - "owns_transition=False: a stage driver that performs no transition and raises with the dead-letter payload interpolated into the message"
    - "governance inputs (attribute vocabulary, posts_per_week) come DOWN the cascade from the channel strategy; the allocator has no defaults and refuses"
    - "exploration slot COUNT fixed before any slot is filled, and spread evenly so the quota is not a Monday phenomenon"
    - "call ORDER asserted from the events table's IDENTITY id, because four fast stages tie on the transaction clock"

key-files:
  created:
    - agents/hypotheses.py
    - agents/roster.py
    - strategy/__init__.py
    - strategy/cmo.py
    - strategy/cascade.py
    - strategy/allocator.py
    - orchestrator/stages/strategy_stage.py
    - tests/seeded_strategy.py
    - tests/test_hypotheses.py
    - tests/test_agent_roster.py
    - tests/test_strategy_cascade.py
  modified:
    - orchestrator/agent_stage.py
    - orchestrator/stages/__init__.py
    - tests/test_permission_discipline.py
    - tests/test_no_text_render_bypass.py

key-decisions:
  - "Opus 5 has NO Phase 5 call site. CLAUDE.md reserves it for quarterly strategy resets; this cascade is monthly and the quarterly reset lives in Phase 6's cadence pyramid. Recorded in roster.py's docstring and asserted on record FIELDS, so the prose explaining it cannot satisfy the test that checks it"
  - "community_manager gets Haiku 4.5 as Claude's discretion, carried in a discretion_note field. CLAUDE.md's table does not assign this role; reply drafting is high-volume and moderation-adjacent, which is the tier the table names for moderation. A test asserts only ONE roster entry carries a discretion note"
  - "composite_score's threshold is bounded [0,1] as a CONTRACT the Phase 6 scorer must satisfy, not as a measurement. Nothing implements the scorer; REQ-020 defines the score as percentile-relative, which is what the bound follows from. Without it, threshold=-999999 was schema-valid -- falsifiable in form, unfalsifiable in substance"
  - "AgentSpec carries system_prompt (the static charter), NOT a prompt_builder callable. A callable would require agents/roster.py to import strategy/, which already imports roster; a dotted-path string is a reference no type checker can follow. The static/variable split also puts the cacheable prefix where the role is defined"
  - "cascade_asset_strategy makes TWO SMM calls, not the one the plan sketched. One call cannot honestly produce both an asset and a channel row: the second would be a copy of the first under a different level, or a slice this function invented"
  - "run_agent_stage gained owns_transition=False rather than the CMO dropping to run_structured_call. The two rejected alternatives cost either a second dead_letter row per fault, or the REQ-031 session fingerprint -- the only attribution this system keeps for a deliberative session"
  - "The attribute vocabulary and posts_per_week are read off the CHANNEL STRATEGY's constraints and the allocator refuses when either is missing. REQ-021's attribute analysis is only valid if the vocabulary was chosen before the outcomes were seen"
  - "The calendar's attribute assignment is a deterministic offset round-robin and is CORRELATED BY CONSTRUCTION. Stated in the module docstring: no attribute-level result may be read off a calendar this function built. 05-02's fractional factorial is what makes REQ-021's ceiling meetable"

metrics:
  duration: "~3h"
  completed: 2026-09-05
  suite_before: 2057
  suite_after: 2267
  live_cost_usd: 0.8387
---

# Phase 5 Plan 01: Strategy cascade tracer Summary

Seeded research findings travelled the whole cascade spine against live Sonnet on day one —
portfolio strategy, asset and channel strategies, a Copywriter tactic, a Growth critique and a
ten-slot calendar with its `content_attributes` rows — and a narrative-only answer was proven,
in that same live path, to be incapable of becoming a row.

## What was built

| Artefact | What it does |
|---|---|
| `agents/hypotheses.py` | REQ-011's gate. `Hypothesis` / `StrategyOutput` / `TacticOutput` / `CritiqueVerdict` / `ChannelVocabulary`, all `extra='forbid'`, closed KPI Literal, threshold range-checked for all three KPIs plus an explicit non-finite refusal |
| `agents/roster.py` | The seven standing agents as frozen `AgentSpec` records: role, model, output schema, static charter, `extra_allowed=()`. Three decisions recorded in the docstring |
| `strategy/__init__.py` | The package's two shared writers: the reservation-then-reconcile ledger shape, and the single `strategies` INSERT that owns `version` and `parent_version_id` |
| `strategy/cmo.py` | The one agent SESSION in the phase. Findings loaded, folded to one line, prompt assembled static-first, ledgered, driven through `run_agent_stage` |
| `strategy/cascade.py` | Bounded SMM asset and channel calls, the specialist tactic call, the Growth critique, and `plan_from_constraints` — which refuses to guess the calendar's inputs |
| `strategy/allocator.py` | REQ-012's quota, fixed at construction time; `content_items` and `content_attributes` written in one transaction. No model call, and none may be added |
| `orchestrator/stages/strategy_stage.py` | `PIPELINES['strategy']` with all four stage names registered from day one, each body re-deriving its inputs from the database |

## Criterion 2, demonstrated rather than asserted

The requirement's wording is a claim about *where* the refusal happens — "rejected by the schema,
not by review". Three things make that literally true, and each is tested separately:

1. **The object cannot be constructed.** `tests/test_hypotheses.py` tries all three shapes a model
   has for saying "no hypothesis" — an empty list, an omitted key, and a sentence — and each fails
   through a different Pydantic mechanism (`too_short`, `missing`, `list_type`). One test covering
   "the empty case" would have left two live.

2. **The caller cannot obtain one.** `run_agent_stage` and `run_structured_call` both call
   `schema.model_validate()` internally; neither can return an unvalidated object. Task 3's AST
   scan asserts these are the **only two** doors into a model from `strategy/`, which is what turns
   a property of two functions into a property of the package.

3. **It holds in the live path.** `test_a_narrative_only_answer_dead_letters_the_cascade_stage`
   drives `resume_run` with a scripted transport returning polished prose, and asserts zero
   `strategies` rows, zero `tactics` rows, zero `content_items` rows, and exactly **one** dead
   letter for the one fault.

The narrative-only payload used throughout carries plausible constraints, so the refusal cannot be
attributed to a missing constraints object. And `StrategyOutput` declares an optional `narrative`
field for the same reason: without it the payload would be refused for using an undeclared key —
a true refusal for the wrong reason, and one that would keep passing if `min_length=1` were
deleted. Each test asserts on the error's field location, so a rejection that moved cause turns red.

## The live tracer, and exactly what it does and does not prove

`test_live_one_strategy_cycle_end_to_end` is slow-marked and spends real money. It ran twice.

| What | Status |
|---|---|
| research findings | **SEEDED.** Constructed in `tests/seeded_strategy.py`, labelled there and in the test |
| CMO portfolio strategy | LIVE Sonnet through `run_agent_stage` |
| SMM asset + channel strategies | LIVE Sonnet through `run_structured_call` |
| Growth critique | LIVE, verdict recorded in the stage's `output_json`, deliberately not enforced |
| Copywriter tactic | LIVE, written to `tactics` |
| calendar | Production allocator, ten slots, two exploration, ten attributes rows |
| state machine | PRODUCTION `create_run` → `resume_run` |
| exploration floor | **SUPPLIED BY THE TEST** (0.20). See the gap below |

The findings are seeded because Phase 4 cannot produce real ones today — `competitor_median_min_n`
is null so outlier scoring refuses, the REQ-017 canary is unreachable, and scraping needs an
unpurchased proxy (04-VERIFICATION). **This is evidence about the cascade, not about live
research.** 05-05 owns the degraded-live proof.

## Measured cost, both runs, including the run that failed

From `cost_ledger` after reconciliation. These are measurements of two runs on 2026-09-05, not
constants, and nothing in the codebase reads them as one.

| Call | Run 1 | Run 2 |
|---|---|---|
| cmo (`run_agent_stage`, Sonnet) | $0.2878 | $0.1017 |
| smm asset | $0.2697 | $0.2012 |
| smm channel | $0.2164 | $0.1628 |
| growth critique | **REFUSED at $0.30** | $0.1488 |
| copywriter tactic | not reached | $0.2242 |
| **whole cascade** | — | **$0.8387** |

Two findings, and the second is the more useful one.

**A bounded Sonnet call through this SDK costs $0.10–$0.29** — far above what the prompt sizes
suggest. *Why* is **not measured.** Fixed Claude Code harness overhead dwarfing our own prompt is
the plausible explanation, and a plausible explanation is not a finding. What is measured is the
total, and it is the number 05-04 has to plan against before it fans the cascade out across
specialists and channels: five calls is ~$0.84, and 05-04's shape is more.

**The same call varied nearly 3x between two runs minutes apart.** That is what made run 1's
`$0.30` critique ceiling — a number I had guessed — refuse a normal call. Ceilings are now $0.60,
roughly 2x the highest observation, and they are refusal thresholds rather than forecasts; REQ-009's
rolling-sum breaker is what bounds total spend.

**The failure was the most valuable part of run 1.** The budget refusal surfaced as `ResultError`
raised out of the SDK's own iterator, so no `ResultMessage` ever arrived, so `on_cost` was never
invoked. The reservation therefore stood at its ceiling and `strategy.model_cost_unmeasured` was
written — the absence recorded *as an absence* rather than replaced by a plausible number. That
path had been designed and unit-tested; run 1 exercised it live, unplanned.

## Mutation verification

Ten mutations. Eight died as intended; **two survived or nearly survived, and each got a NEW direct
test** rather than a reshaped assertion. Both survivors are recorded verbatim.

### Task 1 — the REQ-011 gate

| # | Mutation | Result |
|---|---|---|
| A | `hypotheses` `min_length=1` → `0` | RED — narrative-only test |
| B | Literal widened with a fourth invented KPI `brand_resonance` | RED — one-spelling test |
| C | threshold range check disabled | RED — 15 tests |
| D | **explicit `math.isfinite` refusal disabled** | **SURVIVED — 99 passed** |
| E | D, plus the range check rewritten as `threshold < low or threshold > high` | RED — nan accepted outright |

**Survivor D, verbatim.** Replacing `if not math.isfinite(self.threshold):` with
`if False and not math.isfinite(self.threshold):` left the whole file green, because
`0.0 <= nan <= 1.0` is `False` and the range check happens to catch nan too. That makes the explicit
check look like dead code — and mutation E showed what the next person to "simplify" the range
check into the equally readable `if threshold < low or threshold > high` would ship: a gate that
accepts `nan`, because nan compares `False` against both bounds.

Closed by `test_the_non_finite_refusal_is_explicit_and_not_incidental`, which pins the refusal to
its own message rather than to the fact that something raised.

**Near-survivor B.** Mutation B did turn the one-spelling test red — but
`test_every_kpi_in_the_vocabulary_is_grounded_in_a_measured_column` stayed **green**, because it
loops over three column names it hardcodes rather than over the vocabulary. It therefore proved the
three known KPIs are grounded and proved nothing about a fourth. Closed by adding
`KPI_MEASUREMENT_SITES` and `test_every_kpi_in_the_vocabulary_has_a_named_measurement_site`, which
derives its work from `KPI_VOCABULARY`.

### Task 3 — the tracer's seams

| # | Mutation | Result |
|---|---|---|
| a | calendar registered before tactics | RED — order test and registration test |
| b | attributes INSERT skipped for exploration slots only | RED — orphan count 2 |
| c | CMO ledger INSERT moved after the model call | RED — ordering test |
| d | a failed asset level falls through and chains the child anyway | RED, but **only on a secondary assertion** |

**Mutation c is worth recording for what stayed green.**
`test_every_cascade_call_site_writes_its_own_ledger_row` — the PRESENCE test — passed with the
reservation moved after the call. That is exactly the reason the ordering test exists, and it is
the same shape `tests/test_generation_cost_ledger.py`'s docstring warns about: a row written after
a successful call satisfies "a row exists" on every green path and vanishes on precisely the path
where the money was still spent.

**Near-survivor d, verbatim.** Wrapping the asset level in `try: ... except CascadeFailed:
asset_row = portfolio` turned exactly one assertion red, and only the incidental one —
`caught.value.level == "asset"` saw `"channel"`, because that test's scripted stream clamps and
fails the second call too. **Had the channel call succeeded, the mutation would have written a
channel row parented straight to the portfolio, skipping a level, and the suite would have stayed
green.** That row is the dangerous artefact: a recursive walk up `parent_version_id` terminates
cleanly on it, so the chain reads as a complete strategy tree with an asset level nobody wrote.

Closed by two new tests — `test_a_failed_asset_level_cannot_leave_a_channel_row_chained_past_it`
(scripts the asset call to fail and the channel call to succeed) and
`test_no_channel_row_may_skip_the_asset_level` (the chain invariant as a property of the stored
rows). Mutation d was re-applied and both went red on their primary assertions.

## Deviations from Plan

### Auto-fixed and design deviations

**1. [Rule 3 - Blocking] `run_agent_stage` could not be used from a `resume_run`-driven body**

- **Found during:** Task 2
- **Issue:** `run_agent_stage` OWNS the terminal transition and its own docstring forbids
  registering it as a `STAGE_REGISTRY` body — but the plan requires the CMO to be a stage inside a
  pipeline `resume_run` drives. A registered body calling it with the default would transition the
  same stage twice, and on the failure path the second transition marks a dead-lettered stage
  `completed`.
- **Fix:** Added `owns_transition: bool = True` to `run_agent_stage`, in the chokepoint, which is
  the policy `agents/options.py` states for exactly this situation. `False` performs no transition
  and raises `AgentStageFailed` with the full dead-letter payload attached *and* interpolated into
  the message, so the single row `resume_run` writes carries the same forensics. Default unchanged;
  all 28 pre-existing `agent_stage` tests pass untouched.
- **Rejected alternatives, both recorded in the docstring:** letting the body re-raise costs a
  second `dead_letter` row and a doubled `retry_count` per fault; dropping to `run_structured_call`
  costs the REQ-031 session fingerprint and `extra_allowed`.
- **Commit:** dc8d5a5

**2. [Rule 2 - Missing critical] `run_agent_stage` had no `on_cost`**

- **Found during:** Task 2, anticipated by the plan
- **Fix:** Added with `run_structured_call`'s exact contract — fires for every outcome that
  produced a `ResultMessage` including the failing ones, `None` means record an absence, never
  invoked when no `ResultMessage` arrived.
- **Commit:** dc8d5a5

**3. [Design] `AgentSpec.system_prompt` instead of `prompt_builder`**

The plan named a `prompt_builder` callable field. It cannot exist: `agents/roster.py` would have to
import `strategy/`, which already imports roster. A dotted-path string is a reference no type
checker can follow. Splitting the prompt at the static/variable boundary gets the same result with
the layering intact, and puts the cacheable prefix where the role is defined. Recorded in the
dataclass docstring.

**4. [Design] Two SMM calls, not one**

The plan specified one SMM call writing both the asset and channel rows. A single call cannot
honestly produce both: the channel row would be a copy of the asset row's constraints under a
different `level` — a fabricated row a later reader would take for a channel decision somebody
made — or a slice this function invented. Cost of the extra call is ~$0.16–0.20 measured.

**5. [Rule 3 - Blocking] `test_no_text_render_bypass.py`'s drift guard**

A second inclusion-list guard (beyond `PRODUCTION_PACKAGES`) caught the new package. Logged as
irrelevant to that tripwire on a **checkable** ground, proved by a new test rather than a comment:
no module under `strategy/` imports `generation` at all. The revisit condition is written down —
the calendar's attribute values are model-chosen strings, and feeding them into a per-post brief is
the obvious next step, at which point `strategy` moves into `SCANNED_PACKAGES`.

**6. [Rule 1 - Bug] The gated-name scan flagged its own explanation**

The first draft of `test_no_gated_tool_name_is_written_into_the_cascade` used `is_gated()` directly,
whose regex matches the words anywhere in a string. It flagged `agents/options.py` for the sentence
explaining why publish is gated — the exact "flag the prose, delete the explanation" trap that
file's own docstring warns about. Narrowed to identifier-shaped constants, with
`test_the_gated_name_scanner_still_catches_a_real_tool_name` so the narrowing cannot turn the check
into a no-op.

**7. [Prompting] Five charters now name their own role value**

`TacticOutput.owner_agent` and `CritiqueVerdict.agent_role` are closed Literals, and a live model
guessing wrong dead-letters the stage. Each specialist charter now states its exact role string.
Not a schema change — the schema already refused the wrong value; this stops the refusal firing on
a live call that meant the right thing.

## Known Stubs

| Stub | File | Why, and what resolves it |
|---|---|---|
| Attribute assignment is a deterministic offset round-robin, **correlated by construction** | `strategy/allocator.py::assign_attributes` | Tracer-thin by plan. Stated in the module docstring: no attribute-level result may be read off a calendar this function built. **05-02** replaces it with a fractional-factorial design; REQ-021's decorrelation ceiling is 05-02's to meet |
| The Growth critique is recorded, not enforced | `orchestrator/stages/strategy_stage.py::run_critique` | Tracer-thin by plan; the stage output carries `"enforced": False` so it cannot read later as a control that quietly does nothing. **05-04** adds the breadth (one specialist per domain) and the consequence (a conflicting verdict blocking promotion to `active`) |
| One channel only; `_require_single_channel` refuses on 0 or >1 | `orchestrator/stages/strategy_stage.py` | Refuses rather than silently picking the first, which would give the other channels a strategy nobody wrote. **05-04** fans out |
| One specialist (Copywriter) only | `strategy/cascade.py::cascade_tactics` | The signature already takes the role, so 05-04 is a caller change |

## The gap that is not a stub: `exploration_floor` is null

`config/invariants.yaml` ships `exploration_floor: null`, so
`strategy_stage.resolve_exploration_floor()` raises `InvariantNotSet` and the calendar stage fails
closed. This is the `competitor_median_min_n` rule applied again, and it is deliberate — but it
means:

**No calendar has ever been built on the production invariant path.** Every test, and the live
tracer, supplies 0.20 explicitly and says so. `test_the_calendar_stage_refuses_while_the_exploration_floor_is_unset`
asserts the refusal, and asserts that the three `strategies` rows upstream still exist — a
fail-closed governance number stops the calendar, not the cascade.

**Operator item:** writing a number in 0.15–0.25 to `exploration_floor` is what makes the calendar
stage runnable unattended. Until then REQ-012 is *built and proven under an explicit floor*, not
*in force*.

## Threat Flags

None. Every trust boundary this plan crosses was in the plan's `<threat_model>`, and each has a
test: T-05-01 (hostile findings text) is
`test_hostile_finding_text_is_folded_to_one_line_before_it_enters_the_prompt`, T-05-02
(narrative-only laundering) is the criterion-2 group, T-05-03 (cost as a constant) is the ledger
group plus the live absence event, T-05-04 (`extra_allowed` widening / SDK subagents) is the AST
scan, T-05-05 (unbounded CMO session) is the per-call ceiling proven live by run 1's refusal.

## Verification

| Check | Result |
|---|---|
| `tests/test_hypotheses.py` | 109 passing |
| `tests/test_agent_roster.py` | 41 passing |
| `tests/test_strategy_cascade.py` | 51 non-slow + 1 live passing |
| `tests/test_permission_discipline.py` | 41 passing |
| Chunk 1 (`test_[a-f]*`) | 737 passing |
| Chunk 2 (`test_[g-q]*`) | 732 passing |
| Chunk 3 (`test_[r-z]*`) | 798 passing |
| **Non-slow total** | **2,267 passing, 0 failing** (baseline 2,057) |
| Live tracer | green, $0.8387 measured |

## Self-Check: PASSED
