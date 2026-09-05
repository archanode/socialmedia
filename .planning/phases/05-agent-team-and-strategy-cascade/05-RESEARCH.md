# Phase 5: Agent team and strategy cascade - Research

**Researched:** 2026-09-05
**Domain:** Multi-agent orchestration (Claude Agent SDK), schema-enforced falsifiability, statistical
governance gates (correlation ceiling, exploration quota, self-grading prevention)
**Confidence:** MEDIUM — the mechanical patterns (Pydantic-as-gate, AST-scan-as-enforcement,
hook-gating) are HIGH confidence because they are the codebase's own established precedent, verified
by reading the actual source this session. The multi-agent-orchestration literature this domain
otherwise pulls from is largely `[F]`/LOW — see the sycophancy section — and two governance numbers
this phase depends on (the correlation ceiling, and whether Opus escalation belongs here at all) are
genuinely undefined anywhere in the project and are flagged rather than invented.

No CONTEXT.md exists for this phase yet (`/gsd:discuss-phase 5` has not run) — this research was
requested standalone ahead of it. There is therefore no `<user_constraints>` block below; the
constraints in force are CLAUDE.md (project-wide, checked in Project Constraints) and the ROADMAP's
six success criteria, which the planner should treat as locked pending discuss-phase.

## Summary

Phase 5's hardest problem is not "how do I call an LLM seven times" — it is that **almost none of
this phase's governing numbers exist yet**, and the codebase already has a strong, consistent answer
for what to do about that: **fail closed with a named, typed exception, and make the operator write
the number into `config/invariants.yaml`.** `exploration_floor: null` and `competitor_median_min_n:
null` are the precedent; this phase adds a third ungoverned number (the pairwise-correlation ceiling,
which is not defined **anywhere** in the brief, the requirements, or the roadmap — confirmed by
reading REQUIREMENTS.md REQ-021 and the roadmap's own criterion 5 in full) and inherits a fourth that
is already null (`exploration_floor`).

The second hardest problem is architectural, not statistical: **the ROADMAP's phrase "seven standing
agents as programmatic `AgentDefinition` entries" does not mean what it sounds like it means.** The
Claude Agent SDK's actual `AgentDefinition` type (confirmed against the current official docs,
`[CITED: code.claude.com/docs/en/agent-sdk/subagents]`) is a **subagent delegation mechanism**: a
parent agent decides, turn by turn, whether to invoke a named subagent through the `Agent` tool. That
is genuinely open-ended, LLM-driven control flow — exactly what CLAUDE.md's cost rule forbids for
per-post work. The codebase has already built, and proven, a different pattern for "one specialist,
one bounded answer": `orchestrator.agent_stage.run_structured_call` (`generation/copy.py`'s
Copywriter, `research/tagging.py`'s classifier) — one prompt in, one schema-validated object out, no
tool loop, no turn budget to overrun. **Every one of the seven standing agents that runs per-post or
per-cycle-as-a-function should be this pattern, not the SDK's subagent mechanism.** Only the
CMO's monthly cascade kickoff plausibly needs a real multi-turn session (it may need to read research
findings via Read/Grep before writing constraints), and even that does not need the `Agent` tool —
`run_agent_stage` already exists for exactly this shape (one fresh session, one stage, structured
output, dead-lettered on failure) and Phase 5 should extend it, not introduce SDK subagents.

The third finding, and the most load-bearing for planning: **the tool-restriction story is already
mostly solved, and solved more strongly than "restrict tools per agent" implies.** `agents/options.py`
is the sole chokepoint for `ClaudeAgentOptions` (verified by reading it — a static AST test enforces
this), and it **structurally forbids** any gated tool (publish, spend, delete) from ever appearing in
any allowlist, for any caller, full stop — enforced in `_validate_extra`, independent of which
"agent" is asking. Publish is already pre-registered as a gated tool name
(`publish/guard.py:72`, `GATED_TOOL_NAME = "publish_content_item"`) with a comment stating "Phase 5's
hook delegates HERE instead of reimplementing them." So "the Art Director never gets the publish
tool" is **already true of every agent in this system**, before Phase 5 writes a line of code — the
work is choosing *which* `extra_allowed` tools each per-agent call site passes to `build_agent_options`,
not building a new restriction mechanism.

**Primary recommendation:** implement the seven standing agents as typed Python records (name, model,
system-prompt builder, Pydantic output schema, `extra_allowed` tool list) consumed by deterministic
orchestrator code that calls `run_structured_call` (bounded, per-post/per-tactic) or `run_agent_stage`
(the CMO's monthly cascade kickoff) — never the SDK's `agents={}` subagent mechanism. Enforce REQ-011
in the Pydantic schema the CMO/SMM output must validate against, not in the database. Enforce REQ-007
with a D-05-style single-writer chokepoint module plus an AST scan (the `test_audio_rights.py`
pattern), because Supabase's service-role connection carries `BYPASSRLS` — confirmed by reading
`db/client.py`'s own docstring — which rules out database-GRANT enforcement outright. Treat the
correlation ceiling and the Opus-escalation question as operator decisions the code refuses to guess,
exactly as `competitor_median_min_n` was left in Phase 4.

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| Falsifiable-hypothesis enforcement (REQ-011) | Agent Output Schema (Pydantic) | Database (`strategies_active_needs_evidence` CHECK) | The schema is what makes "rejected by the schema, not by review" literally true — it runs before a row is ever attempted. The DB CHECK only fires for `status='active'` and is a second, narrower net. |
| Growth-only scorecard writes (REQ-007) | Orchestrator (single-writer Python module) | — (DB-level grants ruled out) | `db/client.py` confirms the pooled connection is Supabase service-role with `BYPASSRLS` — RLS is never evaluated. A second, restricted Postgres role would need its own connection, breaking the D-05 single-chokepoint design. An AST-scanned single-writer module is the same tier the D-05/REQ-025/REQ-026 precedents already use. |
| Tool restriction per agent (publish/spend/delete) | Agent Options Chokepoint (`agents/options.py`) | PreToolUse Hook (`tools/hooks/gates.py`) | Already built and already agent-agnostic: gated names cannot enter *any* allowlist, checked statically. The hook is defense in depth for a dropped registration, not the primary control. |
| Exploration floor as calendar quota (REQ-012) | Orchestrator (calendar-slot allocator) | Database (`content_items.is_exploration`, indexed) | The quota is a *construction-time* property of the generated calendar, not a runtime filter — it must be enforced where the calendar rows are built, then merely counted where they are stored. |
| Pairwise attribute decorrelation (criterion 5) | Orchestrator (fractional-factorial calendar generator) | Database (`content_attributes` read for audit) | Decorrelation is a design property of how the calendar *assigns* attribute combinations to slots; the DB is read-only evidence for the audit test, not where the property is enforced. |
| `content_attributes` before publish (criterion 4) | Publish Guard (`publish/guard.py` / `publish/orchestrator.py`) | Database (`content_attributes` PK on `content_item_id`) | Precedent: `publish/orchestrator._require_provenance` already re-verifies a D-50-style lineage condition immediately before the bytes are read (Phase 3). The attributes-exist check belongs beside it, not in a new location. |
| Rubric-bound critique | Orchestrator (sequential bounded calls) | Agent Output Schema (per-specialist verdict) | Each specialist's critique is itself a bounded `run_structured_call` against its own domain schema — no shared conversation, no debate loop, matching the cost rule. |

## Project Constraints (from CLAUDE.md)

These are locked by CLAUDE.md and are not Claude's discretion:

- **Model assignment is fixed, not proposed:** Sonnet 5 for CMO, SMM, Copywriter, Growth. Haiku 4.5
  for Art Director, Video Producer, and all classification/tagging/moderation. Opus 5 **only** for
  quarterly strategy resets. `[CITED: CLAUDE.md]`. See Open Question 2 below — the roadmap's own
  cadence table (Brief §B2 Stage 7) places "quarterly, prompt rewriting" in the **learning loop's**
  cadence pyramid (Phase 6), and Phase 5's cascade runs **monthly, with emergency re-run on a
  step-change** (Brief §B2 Stage 2) — never quarterly. Opus may therefore have no call site in Phase
  5 at all.
- **Static-content-first, variable-content-last** prompt structure, for caching. Already the pattern
  in `generation/copy.py::build_copy_prompt` and `research/tagging.py::_build_system_prompt` — extend
  it, do not re-derive it.
- **Cost rule (the phase's spine):** stages 3-5 (which includes this phase's per-post/per-cycle
  outputs) are deterministic workflows calling specialists as bounded functions, never open-ended
  agent deliberation per post. Multi-agent deliberation is reserved for stages 1-2 (research, monthly
  strategy). This is what rules out the SDK's `agents={}` subagent mechanism for anything that runs
  more than monthly.
- **REQ-010 permission discipline:** `dontAsk` only, publish/spend/delete hook-gated and never
  allowlisted. Already enforced structurally in `agents/options.py` (verified this session) — Phase 5
  must not add a second `ClaudeAgentOptions` construction site; it must call `build_agent_options`,
  extending it only if a genuinely new capability (e.g., `agents=`) is required, per the module's own
  documented policy ("a future phase... changes this file... rather than passing a keyword at a call
  site").
- **`config/invariants.yaml` is human-edited only** (REQ-008). This phase reads at least four
  governance numbers from it (`exploration_floor`, plus a new correlation-ceiling key this research
  proposes) and must not invent defaults for any of them in code.

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| REQ-007 | Agents never grade themselves; only Growth writes `agent_scorecards`/`post_scores` | Single-writer chokepoint + AST scan design below (BYPASSRLS rules out DB grants); self-grading refusal design in "Don't Hand-Roll" |
| REQ-011 | Falsifiable strategy — schema rejects a narrative-only strategy | `Hypothesis`/`StrategyOutput` Pydantic design in "Code Examples"; mechanical disconfirmability criteria explained |
| REQ-012 | Exploration floor as an explicit calendar quota, survives a confident bandit | Calendar-slot-allocation pattern (construction-time, not sampling-time) in "Architecture Patterns"; `get_exploration_floor()` already exists and fails closed |
| REQ-021 | `content_attributes` before publish; calendar decorrelated below a ceiling | Publish-guard extension point identified; correlation-ceiling gap documented as Open Question 1 with a concrete proposal |
</phase_requirements>

## Standard Stack

### Core

No new external package is required for this phase. Confirmed by reading `requirements.txt`
(`claude-agent-sdk==0.2.144`, already pinned) and `pyproject.toml` — Pydantic, psycopg and the
Claude Agent SDK already cover everything the roadmap's scope line describes.

| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| `claude-agent-sdk` | 0.2.144 (pinned, `requirements.txt`) `[VERIFIED: requirements.txt]` | `query`, `ClaudeAgentOptions`, `HookMatcher` — already the sole mechanism every prior phase used | Already the project's only agent runtime; introducing a second would violate the D-05-style chokepoint philosophy this codebase applies everywhere |
| `pydantic` | already a dependency | Every agent output schema, including the new `Hypothesis`/`StrategyOutput`/`TacticOutput` models this phase adds | REQ-030's "structured output everywhere" is already Pydantic-only across the codebase |

### Supporting

| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| (none new) | — | — | — |

### Alternatives Considered

| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| `run_structured_call` per specialist (bounded function) | SDK `agents={}` subagent delegation | Rejected for anything running more than monthly: subagents are invoked through the model's own `Agent` tool-use decision inside one open-ended session, which is exactly the "open-ended deliberation per post" CLAUDE.md's cost rule forbids. It is the *correct* mechanism for a one-off, human-triggered "review this" query — not for a scheduled pipeline stage. |
| Single-writer chokepoint + AST scan for REQ-007 | Postgres GRANT/REVOKE on a second, restricted role | Rejected given the current stack: the pooled connection is the Supabase **service role**, which carries `BYPASSRLS` — confirmed in `db/client.py`'s own docstring, meaning RLS is *never evaluated*, not evaluated-and-passed. A second role would need its own connection, which conflicts with D-05's single-chokepoint design unless that chokepoint itself is deliberately extended to support multiple roles — a bigger, riskier change than an AST scan for a Phase-5-sized problem. |
| Correlation ceiling: Cramér's V (per pair) | Chi-squared p-value only | A p-value answers "is there SOME association" and gets arbitrarily small with enough posts even for a trivial effect size; Cramér's V is bounded [0,1] and is what a ceiling like "stay below 0.3" can actually mean in the way REQ-021's wording ("stays below the defined ceiling") implies. `[ASSUMED]` — no source in this project specifies the statistic; this is an engineering recommendation, not a verified requirement. |

**Installation:** none required.

**Version verification:** `claude-agent-sdk==0.2.144` confirmed via `requirements.txt`, which itself
documents `pip index versions claude-agent-sdk` returning it as latest at pin time. Not re-verified
live this session — no reason to; the codebase already runs against it in five prior phases.

## Package Legitimacy Audit

Not applicable. This phase installs no new external packages — confirmed against `requirements.txt`
and `pyproject.toml`, both read this session. If planning surfaces a need for one (e.g., a
correlation/statistics helper), run the Package Legitimacy Gate at that time; `scipy` (already
present transitively in many Python environments but **not currently a project dependency** — not
found in `requirements.txt`) would be the obvious candidate for Cramér's V and should go through the
gate before being added, since the phase can equally compute it by hand from `content_attributes`
counts with no new dependency (small closed vocabularies, not large-N contingency tables).

## Architecture Patterns

### System Architecture Diagram

```
                         MONTHLY CASCADE (Stage 2/3 — genuinely deliberative, bounded turns)
research_findings ──┐
trend_signals        ├──> [CMO: run_agent_stage, Sonnet 5]
competitor_medians ──┘         │  reads findings via Read/Grep (own session, own budget)
                                │  writes StrategyOutput (Pydantic) -> Pydantic REJECTS
                                │  a narrative-only object before any DB write is attempted
                                ▼
                    strategies (level='portfolio', status='draft')
                                │
                                ▼
                [SMM per asset: run_structured_call, Sonnet 5]
                    reads CMO's binding constraints_json (not narrative)
                    writes StrategyOutput at level='asset'/'channel'
                                │
                                ▼
        [Copywriter / Art Director / Video Producer / Growth / Community Manager:
         run_structured_call, one bounded call EACH, own domain schema]
                    each returns a TacticOutput or a rubric-bound CritiqueVerdict
                    against ONLY its own domain's constraints_json slice
                                │
                                ▼
                    tactics (owner_agent=<role>, target_kpi, mechanism, eval_window_days)
                                │
                                ▼
        [Calendar allocator — ORCHESTRATOR CODE, no agent call]
            fractional-factorial slot assignment over content_attributes vocabulary
            15-25% of weekly slots flagged is_exploration=true (construction-time quota)
                                │
                                ▼
                    content_items (planned_for, is_exploration)
                                │
                                ▼
        PER-POST GENERATION (Stage 4 — deterministic, bounded functions, EXISTING Phase 3 code)
                    generate_copy() / generate_variant() — UNCHANGED by this phase
                                │
                                ▼
        [content_attributes WRITTEN — before the publish guard is ever reached]
                                │
                                ▼
                publish/guard.py::enforce_publish_invariants
                    EXTENDED to also refuse when content_attributes has no row
                    for this content_item_id (new refusal, same function, same
                    pattern D-41 already uses for REQ-001/REQ-002)
                                │
                                ▼
                          publications (unchanged path)

                         MEASURE/SCORE (write path — REQ-007's boundary)
        metrics_timeseries ──> [learning/scorecards.py — THE ONLY module that
                                 INSERTs/UPDATEs agent_scorecards or post_scores]
                                 called ONLY from a Growth-attributed stage;
                                 refuses if asked to score Growth's own agent_role
                                 AST-scanned: no other module may contain the
                                 literal table names in a write statement
```

### Recommended Project Structure

```
agents/
├── options.py            # UNCHANGED — the sole ClaudeAgentOptions chokepoint (extend only if truly needed)
├── schemas.py             # UNCHANGED — json_schema() helper
├── roster.py              # NEW — the seven standing agents as typed records (name, model,
│                          #        AGENT_ROLE string, extra_allowed tools, prompt builder ref)
├── hypotheses.py           # NEW — Hypothesis / StrategyOutput / TacticOutput Pydantic models (REQ-011)
strategy/
├── cmo.py                  # NEW — CMO cascade kickoff (run_agent_stage, monthly + step-change re-run)
├── cascade.py               # NEW — top-down constraint propagation (asset -> channel -> domain)
├── critique.py               # NEW — rubric-bound critique, one bounded call per specialist domain
calendar/
├── allocator.py              # NEW — fractional-factorial slot construction + exploration quota
├── correlation_audit.py        # NEW — the criterion-5 audit test's production-code counterpart
learning/
├── scorecards.py               # NEW — THE ONLY writer of agent_scorecards / post_scores (REQ-007)
community/
├── replies.py                   # NEW — Community Manager reply tool(s); MUST lead every method
│                                #        name with `reply_` per the existing engagement-scan
│                                #        convention in tests/test_permission_discipline.py
publish/
├── guard.py                      # EXTENDED — add the content_attributes-exists refusal
```

### Pattern 1: Bounded specialist call, not subagent delegation

**What:** Every standing agent except the CMO's monthly kickoff is one `run_structured_call`
(prompt in, Pydantic schema out, no tool loop). This is the existing Copywriter/Tagging pattern,
applied to six more roles.
**When to use:** Any per-post, per-tactic, or per-critique call — i.e. everything running more often
than monthly.
**Example:**
```python
# Pattern verified against generation/copy.py (read this session) and
# orchestrator/agent_stage.py::run_structured_call (read this session).
from orchestrator.agent_stage import run_structured_call

def art_director_brief(prompt: str, *, max_budget_usd: float) -> ImageBriefOutput:
    return run_structured_call(
        prompt,
        ImageBriefOutput,
        system_prompt=ART_DIRECTOR_SYSTEM_PROMPT,  # static-first, per CLAUDE.md
        model="claude-haiku-4-5",                  # CLAUDE.md's fixed assignment
        max_budget_usd=max_budget_usd,
        on_cost=cost_sink,                          # measured, not estimated — 04-VERIFICATION's lesson
    )
```
`run_structured_call` RAISES `StructuredCallFailed` on any non-success outcome
(`orchestrator/agent_stage.py:247-364`, read this session) — the caller must not swallow it into a
silent "no brief" state, matching the tagging module's documented reasoning for why this property
matters (`research/tagging.py:376-417`).

### Pattern 2: The CMO's monthly session, via `run_agent_stage`, not SDK subagents

**What:** The one genuinely multi-turn, deliberative call in this phase. It needs to read multiple
research artifacts before committing to binding constraints, which a single bounded prompt cannot do
cheaply (the research would have to be pre-flattened into the prompt, defeating the purpose of giving
the CMO judgment at all).
**When to use:** Monthly cascade kickoff, plus an emergency re-run on a detected step-change
(Phase 6's concern to *detect*; Phase 5 only needs to be re-invokable).
**Example:**
```python
# Pattern verified against orchestrator/agent_stage.py::run_agent_stage (read this session).
# This is a STAGE, not a bounded call: it owns the terminal transition of a
# pipeline_stages row and must be invoked from inside a claimed stage, per that
# module's own contract ("The caller must have already claimed the stage.").
output = await run_agent_stage(
    conn, run_id, stage_id,
    prompt=cmo_prompt(asset_id),           # static framing first, per-asset findings last
    schema=StrategyOutput,
    extra_allowed=(),                       # Read/Grep/Glob only — CMO does not need extras
    max_budget_usd=settings.CMO_MAX_BUDGET_USD,
    system_prompt=CMO_SYSTEM_PROMPT,
)
```
Note this deliberately does **not** pass `agents=` — there is no such parameter on
`build_agent_options` today (verified by reading `agents/options.py:153-229` in full), and adding one
is a decision that changes the sole chokepoint, not something a Phase-5 call site should do quietly.

### Pattern 3: Falsifiability as a Pydantic gate (REQ-011)

**What:** A hypothesis is only mechanically disconfirmable if a later, purely mechanical process
(Stage 6 in Phase 6) can evaluate it without human judgment about what the words meant. That requires
four properties, not three: a **target metric drawn from a closed, already-measured vocabulary**
(not a free-text KPI name a model can invent), a **direction**, a **threshold**, and a **window**. The
closed-vocabulary constraint is the one the roadmap's own wording ("KPI-tied") does not spell out but
that a schema needs to be checkable at all — "KPI-tied" to a KPI nobody measures is not disconfirmable,
it is unfalsifiable by omission.
**When to use:** Every `StrategyOutput` and `TacticOutput` the cascade emits.
**Example:**
```python
from typing import Literal
from pydantic import BaseModel, Field, model_validator

# Closed vocabulary tied to what post_scores/metrics_timeseries ACTUALLY store.
# post_scores columns confirmed by reading db/migrations/002_full_schema.sql:466-479:
#   percentile_rank, composite_score, breakout (BOOLEAN), negative_signal_flag (BOOLEAN)
KPI_VOCABULARY = ("percentile_rank", "composite_score", "breakout_rate")

class Hypothesis(BaseModel):
    model_config = {"extra": "forbid"}
    claim: str = Field(min_length=10, max_length=280)
    target_kpi: Literal[KPI_VOCABULARY]          # cannot invent an unmeasured metric
    predicted_direction: Literal["increase", "decrease"]
    threshold: float                              # e.g. 0.60 for a 60th-percentile claim
    evaluation_window_days: int = Field(gt=0, le=180)
    baseline_ref: str = Field(min_length=1)       # what population this is measured against

    @model_validator(mode="after")
    def _threshold_is_in_range_for_its_kpi(self) -> "Hypothesis":
        if self.target_kpi in ("percentile_rank", "breakout_rate") and not (0.0 <= self.threshold <= 1.0):
            raise ValueError(
                f"{self.target_kpi} is a proportion; threshold {self.threshold} is out of [0,1]"
            )
        return self

class StrategyOutput(BaseModel):
    model_config = {"extra": "forbid"}
    constraints: dict[str, object] = Field(min_length=1)   # binding, not narrative (REQ-027)
    hypotheses: list[Hypothesis] = Field(min_length=1)      # REQ-011: empty -> ValidationError
```
A model that returns `{"constraints": {...}, "hypotheses": []}` — or omits `hypotheses` — fails
Pydantic validation before `strategies` is ever written to, which is what "rejected by the schema,
not by review" means mechanically. The `strategies_active_needs_evidence` CHECK constraint
(`db/migrations/002_full_schema.sql:261-262`, read this session:
`CHECK (status <> 'active' OR jsonb_array_length(evidence_refs) > 0)`) is a **different, narrower**
guarantee — it only fires for `evidence_refs` at `status='active'`, not for `hypotheses_json` at any
status — so the Pydantic gate is load-bearing and the DB constraint does not substitute for it.

### Pattern 4: Single-writer chokepoint for REQ-007, verified by AST scan

**What:** Because `db/client.py`'s pooled connection uses the Supabase service-role credential, which
carries `BYPASSRLS` (confirmed: `db/client.py:7-14`, read this session — quoted verbatim: *"Supabase's
service-role credential carries the BYPASSRLS attribute, so Row Level Security policies are never
evaluated for this connection -- not evaluated and passed, not evaluated at all."*), Postgres-level
GRANT/REVOKE cannot be the enforcement layer without a second, differently-privileged connection —
which the D-05 chokepoint philosophy this codebase applies everywhere argues against introducing for
one phase's one table pair. The enforcement point is therefore a **single Python module**, verified
the same way `tests/test_permission_discipline.py` verifies the D-05 connection chokepoint and the
same way `tests/test_audio_rights.py` verifies the audio-rights AST scan (both read this session).
**When to use:** Every write to `agent_scorecards` or `post_scores`.
**Example:**
```python
# learning/scorecards.py — the ONLY module permitted to contain these two
# table names in an INSERT/UPDATE statement. A static test
# (tests/test_scorecard_writer.py, modeled on test_audio_rights.py's AST scan)
# parses every production .py file and fails if either literal appears in a
# write statement outside this module.

GROWTH_AGENT_ROLE = "growth_analytics"  # the AGENT_ROLE convention already used
                                          # by copy.py/pipeline.py/tagging.py

class SelfAssessmentRefused(ValueError):
    """REQ-007: Growth may not write its own scorecard through this path."""

def write_scorecard(conn, *, agent_role: str, asset_id: int, period: str,
                     kpi_json: dict, verdict: str) -> int:
    if agent_role == GROWTH_AGENT_ROLE:
        raise SelfAssessmentRefused(
            f"{GROWTH_AGENT_ROLE!r} cannot receive a scorecard through the path "
            f"it uses to grade others (REQ-007). Growth's own oversight, if any, "
            f"must come from a mechanism this function does not provide."
        )
    row = conn.execute(
        "INSERT INTO agent_scorecards (agent_role, asset_id, period, kpi_json, verdict) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (agent_role, asset_id, period, json.dumps(kpi_json), verdict),
    ).fetchone()
    return int(row[0])
```
This resolves the requirement's own wording precisely: "no `AgentDefinition` other than Growth &
Analytics has write access" is satisfied because only Growth's stage ever calls `write_scorecard`
(checkable by grepping call sites), and "Growth cannot write its own scorecard row through the same
path it writes others'" is satisfied by the `agent_role == GROWTH_AGENT_ROLE` refusal **inside the
one function**, which holds regardless of which stage calls it.

### Pattern 5: Rubric-bound critique without a debate loop

**What:** Each specialist reviews a draft against **only its own domain's constraints slice**, in one
bounded call, and returns a typed verdict. No shared conversation, no back-and-forth.
**When to use:** After the CMO's draft, before it becomes `active`.
**Example:**
```python
class CritiqueVerdict(BaseModel):
    model_config = {"extra": "forbid"}
    agent_role: Literal["copywriter", "art_director", "video_producer",
                          "growth_analytics", "community_manager"]
    conflicts: list[str] = Field(default_factory=list, max_length=10)
    approves: bool

# One bounded call PER specialist, run_structured_call, each with a prompt built
# from ONLY that agent's slice of constraints_json — never the whole document.
```
This is the "evaluator-optimizer pattern" the brief names (`MEDIA_SYSTEM_BRIEF.md:506`, read this
session) and it is architecturally identical to Pattern 1 — a critique is just a `TacticOutput`-shaped
bounded call with a narrower prompt. No new mechanism is needed beyond scoping the prompt correctly.

### Anti-Patterns to Avoid

- **Using SDK subagent delegation (`agents={}` + the `Agent` tool) for anything per-post.** This is
  the single highest-risk mistake available in this phase: it looks like exactly what the roadmap's
  words describe ("`AgentDefinition` entries") and it is genuinely open-ended, model-decided,
  multi-turn control flow — the literal shape CLAUDE.md's cost rule forbids for stages 3-5.
- **Adding a second `ClaudeAgentOptions` construction site.** `tests/test_permission_discipline.py`
  already has a static tripwire for this pattern of guarantee (verified for the D-05 connection
  chokepoint and for `PERMISSION_MODE`); a Phase-5-specific test extending the same technique to
  `build_agent_options` calls is cheap insurance.
- **Reading `agent_scorecards`/`post_scores` writes as "fine because Growth wrote them" without a
  code-level refusal for Growth's own row.** REQ-007's verification text explicitly separately tests
  this — "and that Growth cannot write its own scorecard row through the same path it writes others'"
  — so a single check for "is the caller Growth" is insufficient; the refusal must be based on **whose
  row is being written**, not who is calling.
- **Inventing a correlation-ceiling number and writing it as a hardcoded constant.** The
  `competitor_median_min_n`/`exploration_floor` precedent is explicit: an ungoverned number that gates
  a decision belongs in `config/invariants.yaml`, `null` until an operator sets it, with the code
  refusing rather than guessing (see Open Question 1).

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Per-agent tool restriction | A new permission layer, a new hook, a new "AgentDefinition registry" enforcing tool lists | The existing `agents/options.py` chokepoint's `extra_allowed` parameter, already validated against `FORBIDDEN_ALLOWLIST_TOOLS` and `is_gated()` | It already exists, is already tested, and is already stronger than a per-agent list — gated tools cannot enter ANY allowlist regardless of which "agent" is asking |
| Publish-tool gating for agents | A second REQ-001/REQ-002 enforcement path triggered from an agent's tool call | `publish/guard.py::enforce_publish_invariants`, already documented as the delegation target for "Phase 5's hook" (D-41, `publish/guard.py:14`) | The module's own docstring names this exact use; duplicating the check anywhere else creates the "two readings of one payload" failure class this codebase calls out by name elsewhere (WINDOWS #21) |
| Cost ledger writes for the seven agents' LLM calls | A new ledger-writing helper per agent | The existing pattern: check-cap -> INSERT reservation -> call -> reconcile-on-`on_cost`, copied verbatim from `generation/copy.py`/`research/tagging.py` | Both existing call sites already solved the "the ledger must record ENOUGH, never too little" problem (04-VERIFICATION's $0.0050-vs-$0.10 finding); re-deriving it risks reintroducing that exact defect |
| A statistics library for the correlation ceiling | `scipy`/`pandas` for a five-attribute, small-cardinality categorical correlation | Hand-rolled Cramér's V over `content_attributes` group counts (closed vocabularies of 5-8 values each, per `content_attributes` columns) | The contingency tables here are tiny (a handful of categories per attribute); a dependency exists for problems two orders of magnitude larger than this one |

**Key insight:** almost every mechanism this phase needs already exists in the codebase in a form
built for an earlier phase's near-identical problem (single chokepoint, fail-closed governance
number, AST-scanned invariant, ledger reservation-then-reconcile). The actual net-new work is
(1) writing the seven agents' prompts/schemas, (2) the calendar allocator, and (3) the two genuinely
new enforcement points (scorecard single-writer, content_attributes-before-publish). Treating this as
"build a multi-agent framework" over-scopes it.

## Common Pitfalls

### Pitfall 1: Reading "AgentDefinition" as an instruction to use the SDK's subagent mechanism
**What goes wrong:** A plan that defines `agents={"copywriter": AgentDefinition(...), ...}` and drives
the cascade by prompting a top-level agent to "delegate to the right specialist" reintroduces
open-ended, per-post model-decided control flow — the SDK docs themselves note subagents are invoked
"through the Agent tool" at the model's discretion, with Opus 5 in particular "delegat[ing] to
subagents more readily than earlier models" `[CITED: code.claude.com/docs/en/agent-sdk/subagents]`.
**Why it happens:** The roadmap's own scope line uses the SDK's exact type name, which reads as an
instruction rather than a loose gloss.
**How to avoid:** Treat "programmatic ... entries in versioned Python, not loose markdown" as the
actual requirement (a typed Python record per agent, not a markdown file) and treat "AgentDefinition"
as the roadmap author's shorthand for "not ad-hoc," not as a mandate for the SDK's literal class.
**Warning signs:** Any call site passing `agents=` to `ClaudeAgentOptions`, or `"Agent"` appearing in
an `extra_allowed`/`allowed_tools` list for a per-post stage.

### Pitfall 2: A correlation ceiling nobody defined, discovered at plan-review or verify-work time
**What goes wrong:** The roadmap's criterion 5 says "stays below the defined ceiling" as if one
exists. It does not — checked directly in REQ-021's full text, the roadmap's own Phase 5 section, and
`config/invariants.yaml` (no correlation-related key of any kind). A plan that writes a hardcoded
threshold (e.g., "Cramér's V < 0.3") without flagging it as an operator decision repeats exactly the
`$0.0050`-constant-echoed-as-measurement failure CLAUDE.md names as this project's most likely cause
of death — a plausible number, never verified, treated as settled.
**Why it happens:** The number "sounds like" an engineering default (0.3 is a commonly-cited
"moderate association" cutoff for Cramér's V in general statistics use), which makes it tempting to
just pick.
**How to avoid:** Add `pairwise_correlation_ceiling: null` to `config/invariants.yaml` (mirroring
`competitor_median_min_n`), have the correlation-audit function raise a named
`CorrelationCeilingNotConfigured` when it is unset, and record the proposed value (0.3, `[ASSUMED]`)
as a recommendation for the operator, not a constant in code.
**Warning signs:** Any Python file containing a bare float compared against a correlation statistic
with no read from `config/settings.py`.

### Pitfall 3: The exploration floor enforced as a sampling filter instead of a construction-time quota
**What goes wrong:** REQ-012 is explicit that the floor must be "allocated as explicit calendar slots
... not left to sampling-algorithm discretion that can be quietly starved as confidence grows," and
the roadmap's criterion 3 explicitly tests this "after the bandit is driven to high confidence." A
design that computes `is_exploration` by checking whether the bandit's confidence in a chosen
attribute combination is below some threshold, at the moment each post is generated, is exactly the
starvable pattern the requirement forbids — as the bandit's overall confidence rises, fewer and fewer
combinations would qualify, and the 15-25% band would silently collapse.
**Why it happens:** "Exploration" sounds like a bandit-arm-selection concept, so exploration logic
gets written where bandit logic lives.
**How to avoid:** Allocate a fixed count of exploration slots (15-25% x weekly post count, rounded)
at calendar-construction time, **before** any attribute combination is chosen for those slots, and
only *then* let the (Phase 6) bandit or the calendar allocator pick attribute combinations the model
is least confident about for those specific slots. The slot count is the invariant; which
combinations fill it can vary.
**Warning signs:** `is_exploration` computed from a confidence/posterior value at generation time
rather than assigned at calendar-construction time.

### Pitfall 4: Testing "no `AgentDefinition` other than Growth writes agent_scorecards" against Growth's own module, missing the self-grading clause
**What goes wrong:** A test that asserts only `learning/scorecards.py` contains the two table
literals passes even if `write_scorecard` happily writes a row for `agent_role="growth_analytics"`
when Growth's own stage calls it — satisfying the letter of "no OTHER agent" while missing "Growth
cannot write its own scorecard row through the same path it writes others'" (REQUIREMENTS.md's own
verification text, quoted).
**Why it happens:** The two clauses look like restatements of each other; they are not — one is about
*who calls*, the other is about *whose row is written*.
**How to avoid:** Test both independently: an AST/grep scan for the single-writer property, and a
direct unit test that `write_scorecard(agent_role="growth_analytics", ...)` raises regardless of
caller.
**Warning signs:** A single test named something like `test_only_growth_writes_scorecards` standing
in for both clauses.

### Pitfall 5: Multi-agent "debate" literature treated as settled evidence for the critique design
**What goes wrong:** Much of the public "multi-agent debate reduces LLM error" literature is
vendor-adjacent or has no disclosed methodology comparable to this project's own `[V]/[E]/[M]/[F]`
discipline. Citing it as a reason to add a second critique round, or cross-specialist debate, imports
an unverified claim into an architecture decision.
**Why it happens:** The pattern is popular in blog-post and framework-marketing content, which is
exactly the genre CLAUDE.md's evidence discipline exists to filter out.
**How to avoid:** The brief's own justification for rubric-bound (single-round, own-domain-only)
critique is sufficient and does not depend on the debate literature: it resists sycophancy ("agents
agreeing with whoever asserted first") specifically *because* it removes the opportunity to see and
agree with another agent's assertion at all. See "State of the Art" below for the honest tagging of
what is and is not evidenced here.
**Warning signs:** A plan citing "research shows multi-agent debate improves accuracy by X%" with no
named, disclosed-methodology source.

## Code Examples

### Content-attributes-before-publish refusal (criterion 4)

```python
# publish/guard.py extension — same function family as enforce_publish_invariants,
# same fail-closed-before-any-platform-call contract D-41 already established.
class AttributesNotSet(PublishRefused):
    """REQ-021: content_attributes must be written before publish is attempted."""

def enforce_attributes_present(conn, content_item_id: int) -> None:
    row = conn.execute(
        "SELECT 1 FROM content_attributes WHERE content_item_id = %s",
        (content_item_id,),
    ).fetchone()
    if row is None:
        raise AttributesNotSet(
            f"content_item {content_item_id} has no content_attributes row. "
            f"REQ-021 requires attributes written BEFORE publish, not inferred "
            f"after — the schema's own PK (content_item_id) makes 'before or "
            f"never' the only two states this table can be in for a row."
        )
```
`content_attributes` has no `id` column and is keyed on `content_item_id` alone
(`db/migrations/002_full_schema.sql:333-344`, read this session — quoted:
`content_item_id  BIGINT PRIMARY KEY REFERENCES content_items(id) ON DELETE RESTRICT`), which is
itself a structural argument for "written before or never" — there is no ON CONFLICT UPDATE path that
would let a late write masquerade as an on-time one without an explicit second statement.

### Exploration-quota calendar allocation (construction-time, REQ-012)

```python
import math

def allocate_exploration_slots(total_weekly_posts: int, floor: float) -> int:
    """
    floor comes from config.settings.get_exploration_floor(), which ALREADY
    raises InvariantNotSet when config/invariants.yaml's exploration_floor is
    null (confirmed: config/settings.py:110-118, read this session) -- this
    function does not need its own fail-closed branch, it inherits one.
    """
    if not (0.15 <= floor <= 0.25):
        raise ValueError(
            f"exploration_floor {floor} is outside REQ-012's 15-25% band; "
            f"this is a governance value, not a free parameter."
        )
    return math.ceil(total_weekly_posts * floor)
```
This is deliberately the *only* place the floor is consulted for slot-count purposes; which attribute
combination fills each allocated slot is a separate, later decision (Pattern in Pitfall 3 above).

## State of the Art

| Old Approach (what the roadmap's wording could be misread as) | Current Approach (this codebase's actual pattern) | When Changed | Impact |
|--------------|------------------|--------------|--------|
| SDK `agents={}` + `Agent` tool, model decides delegation per turn | `run_structured_call`/`run_agent_stage`, orchestrator decides sequencing, one bounded call per specialist | Established in Phase 3 (`generation/copy.py`) and Phase 4 (`research/tagging.py`); this phase extends it rather than introducing something new | Keeps cost linear in post/tactic count rather than in "however many turns the model decides to take" |
| Multi-round agent debate for critique quality | Single-round, own-domain-only rubric critique | Brief §B2, written into the design from the start (not a later correction) | Resists sycophancy without the cost/latency the debate literature itself concedes it costs |

**Deprecated/outdated:** nothing in this phase's own history — it has not been built yet. The "old
approach" column above is a plausible misreading, not a prior implementation this project shipped and
walked back.

**On the sycophancy claim specifically, tagged honestly per CLAUDE.md's evidence discipline:**
"Agents agreeing with whoever asserted first" as a documented LLM failure mode is `[E]`-adjacent —
sycophantic behavior under social pressure/majority framing is measured in disclosed studies of RLHF'd
models, but the brief cites no specific named study for this exact claim, and this research did not
locate one meeting this project's own `[V]`/`[E]` bar in the time available. It is tagged `[M]` here:
plausible, consistent with general LLM behavior research, not independently confirmed against a named
methodology in this session. **What is not `[M]`** is the architectural conclusion: a design with no
shared conversation between specialists cannot exhibit "agreeing with whoever asserted first" *by
construction*, regardless of how strong the underlying sycophancy literature turns out to be — the
single-round rubric-bound pattern is defensible on cost and determinism grounds alone, independent of
the citation's strength.

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | A pairwise correlation ceiling of ~0.3 (Cramér's V) is a reasonable operator default to propose | Pitfall 2, Open Question 1 | If the real risk tolerance is tighter (e.g., 0.15), a calendar that "passes" at 0.3 could still be meaningfully confounded for the causal reads REQ-021/Brief §A5 depend on; if looser, the phase could reject calendars that are actually fine, wasting generation slots |
| A2 | Opus 5 has no call site in Phase 5 at all (quarterly resets belong to Phase 6's cadence pyramid, not Phase 5's monthly cascade) | Project Constraints, Open Question 2 | If wrong, a plan that never wires an Opus code path would leave CLAUDE.md's model assignment nominally unimplemented for one tier, discoverable only at a later phase's audit |
| A3 | The CMO's monthly session is the only standing agent that needs `run_agent_stage` (multi-turn); all six others are bounded `run_structured_call`s | Architecture Patterns 1-2 | If the SMM or Growth genuinely need to read multiple research rows interactively rather than receiving them pre-flattened in a prompt, a bounded call would either overflow its budget or need an artificially large single prompt; would need re-architecting to a session-based call |
| A4 | Sycophancy-in-critique-loops is at best `[M]` confidence, not `[E]`, absent a located disclosed-methodology study specific to this claim | State of the Art | If a stronger source exists and was missed, the architectural conclusion is unaffected (see State of the Art's closing paragraph), but the evidence tag in a downstream plan or prompt comment would be overstated if copied from here without re-checking |
| A5 | `scipy` is unnecessary and a hand-rolled Cramér's V over small closed vocabularies is sufficient | Standard Stack, Don't Hand-Roll | If the correlation audit needs to run over much larger attribute cardinalities than `content_attributes`' current ~5-8 values per column, a hand-rolled implementation could become a real maintenance burden worth trading for the dependency |

**If this table is empty:** not applicable — five assumptions recorded above; all need operator or
planner confirmation before being treated as locked.

## Open Questions

1. **What is the pairwise-attribute-correlation ceiling REQ-021/criterion 5 refer to, and what exact
   statistic is "pairwise correlation" for categorical attributes?**
   - What we know: `content_attributes` has eight columns (`hook_type`, `format`, `topic_cluster`,
     `cta_type`, `length_bucket`, `time_block`, `uses_trend_audio`, `template_id`), all plain `TEXT`
     with no CHECK-enforced vocabulary (confirmed: `db/migrations/002_full_schema.sql:44-53,321-344`,
     read this session — the porting-rules comment explicitly says these columns are "left open" and
     a vocabulary "would fabricate governance no requirement has defined yet"). No file in this
     project defines a correlation statistic, a ceiling value, or even which pairs of the 28 possible
     column pairs matter most.
   - What's unclear: whether "pairwise correlation" means Cramér's V (this research's proposal),
     mutual information, or a simpler co-occurrence-rate check; and whether the ceiling should be
     uniform across all 28 pairs or attribute-pair-specific (e.g., `hook_type` x `time_block` — the
     exact example the brief gives, "question-hooks must not always land on Tuesdays" — may warrant a
     tighter ceiling than a pair with less causal-confound risk).
   - Recommendation: add `pairwise_correlation_ceiling: null` to `config/invariants.yaml`
     (fail-closed, same pattern as `competitor_median_min_n`), propose Cramér's V at 0.3 as the
     starting number for operator confirmation (`[ASSUMED]`, A1 above), and scope the audit to run
     over a generated quarter's worth of `content_items`/`content_attributes` rows (matching
     `research/scoring.py::WINDOW_DAYS = 90`'s precedent for what "a window" means elsewhere in this
     codebase, though a calendar quarter and a 90-day trailing research window are not the same
     concept and should not be silently conflated).

2. **Does Opus 5 have any call site in Phase 5, or is CLAUDE.md's model-assignment line entirely a
   Phase 6 concern?**
   - What we know: CLAUDE.md states "Opus 5 only for quarterly strategy resets" as a blanket,
     project-wide rule. The brief's own cadence pyramid (Brief §B2 Stage 7, read this session) places
     "Quarterly / Strategic / Positioning, pillar mix, agent charters, LOO calibration / Prompt
     rewriting, human sign-off" as part of **Stage 7 — Optimize**, which the roadmap assigns entirely
     to **Phase 6 (Learning loop)**. Phase 5's own cascade (Stage 2) is explicitly "monthly, cascading;
     emergency re-run on a step-change" — never quarterly.
   - What's unclear: whether "quarterly strategy reset" is meant to describe a *different* event than
     Phase 5's monthly cascade (in which case Phase 5 genuinely has no Opus call site and should say so
     rather than leave the model assignment silently half-implemented), or whether the roadmap intends
     every fourth monthly cascade run to use Opus as a lightweight approximation of "quarterly," which
     would need to be an explicit decision recorded somewhere.
   - Recommendation: plan Phase 5 with **no** Opus call site, and record explicitly (in the plan or in
     a decision log) that CLAUDE.md's Opus line is satisfied by Phase 6, not Phase 5 — so a later
     reader does not treat its absence here as an oversight.

3. **What does "a full cycle... to a populated calendar with content items" (criterion 1) mean given
   Phase 4's research pipeline cannot produce real findings today?**
   - What we know, verified independently this session against 04-VERIFICATION.md and
     04-SECURITY.md: `competitor_median_min_n` is `null` and refuses scoring; production is at
     migration 004 (missing `competitor_medians`/`selector_store`, which exist only in the test
     project); no residential proxy exists so the scraper cannot run; the one live-proven signal is
     TikTok Creative Center trend data (3 real rows, reproduced independently in 04-VERIFICATION). A
     Phase 5 cycle run today would have real trend data, zero real competitor outlier data, zero real
     tagged patterns, and real own-performance data only if `metrics_timeseries` has matured rows
     (Phase 2 has exactly one published Instagram post as of this session, per 03-VERIFICATION's
     production query).
   - What's unclear: whether Phase 5's own verification should be run against this genuinely-degraded
     real input (in which case the CMO's cascade needs to handle "most research sections are empty"
     gracefully, mirroring `research/digest.py`'s honest-empty-section pattern) or against
     constructed/seeded research rows that simulate a healthy Phase 4 output (in which case the
     verification is testing the cascade's mechanics, not its behavior on real degraded data — an
     important distinction to be explicit about, per this project's own repeated lesson about not
     laundering constructed inputs into claims about live behavior).
   - Recommendation: plan for BOTH — a construction-time proof (seeded research rows, proving the
     cascade mechanism) and an explicit note (mirroring 04-VERIFICATION's own framing) that a live run
     against Phase 4's actual current output would produce a real but sparse calendar, and that this
     is a known, disclosed limitation rather than a Phase 5 defect.

4. **Does `generate_voiceover`'s Phase 3 fix (T-03-23, the `model=job_type` narrowing in
   `_existing_jobs`) hold once Phase 5 actually wires a Video Producer that calls it in production?**
   - What we know: `generation/pipeline.py:569-572` and `:930-949` (read this session, quoted) confirm
     the fix is in place and load-bearing: *"`model` NARROWS the match, and passing it is mandatory
     anywhere the result is zipped against prompts (WR-11 / T-03-23)."* `03-VERIFICATION.md` records
     this as `FIXED` under WR-11. This is a Phase 3 fix, not a Phase 5 one, and the trap CLAUDE.md
     names is specifically "Phase 5 wiring it is the event that arms" a *now-fixed* bug — meaning the
     fix predates Phase 5's wiring by design, not by luck.
   - What's unclear: whether any Phase-5-introduced caller of `generate_voiceover` might zip its
     result against prompts positionally in a NEW call site that does not go through the already-fixed
     `_existing_jobs(..., model=job_type)` path, reintroducing the same class of bug in new code rather
     than the old.
   - Recommendation: any Phase 5 Video Producer call site that touches `generation_jobs` rows for a
     variant must pass `model=` explicitly wherever it queries `_existing_jobs`, and the plan should
     include a regression test mirroring `tests/` coverage for T-03-23 scoped to the new call site.

## Environment Availability

No new external dependency. `claude-agent-sdk==0.2.144` is already installed and used by every prior
phase (`requirements.txt`, confirmed this session). The SDK's subagent-depth/concurrency env caps
(`CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH`, `CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS`) are already set at
process start per REQ-009 (Phase 1, `01-05`) — irrelevant to this phase's design if the
subagent-avoidance recommendation above is followed (no call site ever passes `agents=`), but they
remain a correct safety net if a future session ignores that recommendation.

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| `claude-agent-sdk` | All seven agents' bounded/session calls | Yes | 0.2.144 (pinned) | — |
| Residential proxy | Real competitor/pattern research feeding the CMO | No | — | Cascade must tolerate degraded/empty research sections (Open Question 3) |
| `competitor_median_min_n` operator value | Real outlier data feeding the CMO/Growth | No (null) | — | Same as above |
| `pairwise_correlation_ceiling` operator value | Criterion 5's audit | Does not exist yet | — | Code refuses (fail-closed) until set — this phase's own responsibility to add the key and the refusal, not merely to consume it |

**Missing dependencies with no fallback:** none block *building* this phase — every gap above has a
designed fail-closed fallback (refuse and page, or degrade-and-disclose) rather than blocking
implementation.

**Missing dependencies with fallback:** all four rows above; see each row's Fallback column.

## Validation Architecture

### Test Framework

| Property | Value |
|----------|-------|
| Framework | pytest, already the project standard across Phases 1-4 |
| Config file | none new — existing `tests/conftest.py` (session-scoped DB lock, `MEDIA_DB_SECRET_ENTRY` test-DB pattern) applies unchanged |
| Quick run command | `pytest -q tests/test_<new_file>.py` (per-file, per this project's own "run in chunks" convention for the full suite) |
| Full suite command | `pytest -q tests/` (currently ~2,041 non-slow tests; run in 3 chunks per prior phases' documented `statement_timeout` behavior) |

### Phase Requirements -> Test Map

| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|-------------|
| REQ-011 | A narrative-only `StrategyOutput` fails Pydantic validation | unit | `pytest tests/test_hypotheses.py::test_a_narrative_only_strategy_fails_validation -x` | Wave 0 |
| REQ-011 | `target_kpi` outside `KPI_VOCABULARY` is refused | unit | `pytest tests/test_hypotheses.py::test_an_unmeasured_kpi_name_is_refused -x` | Wave 0 |
| REQ-007 | Only `learning/scorecards.py` contains the two table literals in a write statement | static/AST | `pytest tests/test_scorecard_writer.py::test_only_the_chokepoint_module_writes_these_tables -x` | Wave 0 |
| REQ-007 | Growth's own row is refused via the same function it uses for others | unit | `pytest tests/test_scorecard_writer.py::test_growth_cannot_write_its_own_scorecard -x` | Wave 0 |
| REQ-012 | A generated week's calendar has `is_exploration=true` in the 15-25% band | unit | `pytest tests/test_calendar_allocator.py::test_the_exploration_band_holds -x` | Wave 0 |
| REQ-012 | The band holds even when a stubbed bandit reports high confidence for every combination | unit | `pytest tests/test_calendar_allocator.py::test_the_band_survives_a_confident_bandit -x` | Wave 0 |
| REQ-021 | Publish is refused with no `content_attributes` row | unit | `pytest tests/test_guard.py::test_publish_refuses_without_content_attributes -x` | Wave 0 |
| REQ-021 (criterion 5) | Pairwise correlation over a generated quarter stays below the configured ceiling, and the check refuses (not defaults) when the ceiling is unset | unit | `pytest tests/test_correlation_audit.py::test_the_audit_refuses_with_no_ceiling_configured -x` | Wave 0 |
| Tool restriction | No `extra_allowed` entry passed to any Phase-5 agent call site names a gated tool | static/AST | `pytest tests/test_permission_discipline.py::test_no_phase5_call_site_widens_the_allowlist -x` | Wave 0 (extends existing file) |

### Sampling Rate

- **Per task commit:** the relevant new test file(s), quick run.
- **Per wave merge:** full non-slow suite in the project's established 3-chunk pattern.
- **Phase gate:** full suite green, plus a live (or seeded-and-disclosed, per Open Question 3) cascade
  run before `/gsd:verify-work`.

### Wave 0 Gaps

- [ ] `tests/test_hypotheses.py` — covers REQ-011
- [ ] `tests/test_scorecard_writer.py` — covers REQ-007
- [ ] `tests/test_calendar_allocator.py` — covers REQ-012
- [ ] `tests/test_correlation_audit.py` — covers criterion 5
- [ ] `config/invariants.yaml` addition: `pairwise_correlation_ceiling: null` (operator-owned key, code-added, value operator-set)
- [ ] Extension to `tests/test_permission_discipline.py` for Phase-5 call sites (framework exists, needs new assertions)

## Security Domain

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V2 Authentication | No | This phase adds no new external auth surface — agents call through the already-`dontAsk`-gated SDK path |
| V3 Session Management | Yes | REQ-031's one-session-per-stage discipline extends to every new `run_agent_stage`/`run_structured_call` site; no new session-continuity parameter may be introduced (`agents/options.py` already pins `resume=None`, `continue_conversation=False`) |
| V4 Access Control | Yes | REQ-007's single-writer chokepoint + refusal-on-self IS this phase's access-control control; REQ-010's tool-allowlist chokepoint already covers the rest |
| V5 Input Validation | Yes | Every agent output is Pydantic-validated (`extra="forbid"` on all new models, matching `CopySet`/`PostTags`'s existing pattern) |
| V6 Cryptography | No | Not applicable — no new cryptographic material |

### Known Threat Patterns for this stack

| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| A specialist's critique prompt smuggling another domain's constraints into its own scope, widening what it can approve | Elevation of Privilege | Build each critique prompt from ONLY that agent's slice of `constraints_json` (Pattern 5) — never the whole document, mirroring `generation/copy.py`'s PROHIBITION_OPEN/CLOSE delimiter discipline for the same class of risk |
| A hostile or malformed research finding (competitor caption, trend identifier) reaching the CMO's prompt and being echoed into `constraints_json`/`hypotheses_json` as if authoritative | Tampering | `research/digest.py`'s `SingleLine`-sanitization precedent (UF-2 fix, verified this session) is the model: any free-text field surfaced from research into a strategy document must be sanitized the same way before it can reach a downstream renderer or Telegram message |
| A Phase-5 call site widening `extra_allowed` to include a gated tool name, bypassing REQ-010 through a new code path rather than a dropped hook | Elevation of Privilege | Already structurally prevented by `agents/options.py::_validate_extra` (verified this session) — the risk is a FUTURE refactor of that file, not this phase's own call sites, provided they go through `build_agent_options` unmodified |
| Growth's scorecard-writing stage being invoked with a forged `agent_role` for a post it did not actually score, laundering an unmeasured verdict as measured | Repudiation | `write_scorecard` should be called only from Growth's own bounded stage output, with `agent_role` sourced from a closed vocabulary (the seven standing agents' `AGENT_ROLE` constants) rather than a free string the caller supplies |

## Sources

### Primary (HIGH confidence — read this session, in this repository)

- `orchestrator/agent_stage.py` (full file) — `run_agent_stage`, `run_structured_call`, `StructuredCallFailed`
- `agents/options.py` (full file) — the sole `ClaudeAgentOptions` chokepoint, `_validate_extra`, `FORBIDDEN_ALLOWLIST_TOOLS`
- `tools/hooks/gates.py` (full file) — `is_gated`, `gate_privileged_tools`, the REQ-010 token-boundary matcher
- `publish/guard.py` (lines 1-150) — D-41, `GATED_TOOL_NAME`, `DISCLOSURE_FIELDS`
- `db/client.py` (lines 1-80) — the D-05 chokepoint docstring, BYPASSRLS statement
- `db/spend_guard.py` (lines 1-100) — fail-closed-via-subclass pattern (`SpendCapNotConfigured`/`SpendCapExceeded`)
- `db/migrations/002_full_schema.sql` (full file) — `strategies`, `tactics`, `content_items`, `content_attributes`, `content_variants`, `agent_scorecards`, `post_scores`, `posteriors`, `playbook`
- `config/invariants.yaml` (full file) — `exploration_floor: null`, `competitor_median_min_n: null`, evidence thresholds
- `generation/copy.py` (full file) — the Copywriter's existing bounded-call implementation
- `research/tagging.py` (full file) — the tagging classifier's ledger-reservation and vendor-error-typing pattern
- `generation/pipeline.py` (T-03-23 region, lines 561-1028) — the `_existing_jobs`/`model=` fix
- `generation/voices.py` (lines 1-100, 175+) — `generate_voiceover`, `AGENT_ROLE = "video_producer"`
- `tests/test_permission_discipline.py` (lines 100-750, targeted) — the REQ-003 engagement-token scanner, the `reply_` naming precedent
- `.planning/ROADMAP.md`, `.planning/REQUIREMENTS.md` — Phase 5 section, REQ-007/011/012/021 in full plus REQ-005/009/010/030/031
- `.planning/phases/04-research-engine/04-VERIFICATION.md`, `04-SECURITY.md` — what Phase 4 actually delivers into Phase 5
- `.planning/phases/03-generation-pipeline/03-VERIFICATION.md` — T-03-23/WR-11 fix status, production DB state
- `MEDIA_SYSTEM_BRIEF.md` (§B1, §B2, §B3, lines 440-540 and 880-945) — the seven-agent roster, cascade design, invariants list

### Secondary (MEDIUM confidence)

- `[CITED: code.claude.com/docs/en/agent-sdk/subagents]` — `AgentDefinition` field table, tool-restriction
  semantics ("A tool you leave out isn't in the subagent's session at all"), Opus-5-delegates-more-readily note. Fetched
  this session via WebFetch; official first-party documentation.
- `[CITED: platform.claude.com/docs/en/agent-sdk/python]` (redirects to the same `code.claude.com` host) —
  general `ClaudeAgentOptions`/`AgentDefinition` shape, cross-checked against the actual installed
  `agents/options.py` in this repo and found consistent (this repo does not yet use `agents=`, matching
  the "deliberately absent parameters" documentation in that module).

### Tertiary (LOW confidence)

- Sycophancy-in-critique-loops as a documented LLM failure mode: `[M]`, per State of the Art's honest
  accounting — plausible, consistent with general LLM behavior literature, but no single disclosed-methodology
  study specific to this exact claim was located and verified in this session. Do not upgrade to `[E]`
  without locating and reading that source directly.
- The 0.3 Cramér's-V correlation ceiling proposed for the operator: `[ASSUMED]`, general statistics
  convention, not sourced from this project or from any platform-specific research.

## Metadata

**Confidence breakdown:**
- Standard stack: HIGH — no new dependencies, everything verified against files read this session
- Architecture: MEDIUM — the bounded-call vs. subagent-delegation distinction is HIGH confidence
  (verified against both the codebase and official SDK docs), but the seven agents' exact prompt/schema
  content is genuinely new design work this research scaffolds rather than verifies
- Pitfalls: HIGH for the mechanical ones (correlation ceiling absence, exploration-floor construction-time
  requirement — both directly verified against config/requirements text), MEDIUM for the sycophancy-related
  one (depends on literature this research could not fully verify)

**Research date:** 2026-09-05
**Valid until:** 30 days for the architectural/mechanical findings (stable, this-codebase-specific);
re-verify immediately if `/gsd:discuss-phase 5` locks a different tool-restriction or agent-invocation
approach, since large parts of this document are contingent on "use the existing bounded-call pattern"
being confirmed rather than overridden.
