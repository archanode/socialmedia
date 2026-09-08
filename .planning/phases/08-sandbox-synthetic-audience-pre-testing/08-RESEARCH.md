# Phase 8: Sandbox — Synthetic Audience Pre-Testing - Research

**Researched:** 2026-09-08
**Domain:** In-repo architecture research (no new external service/library domain) — a pre-publish
content-judging stage that must be structurally incapable of feeding the learning loop.
**Confidence:** MEDIUM — the mechanism patterns below are HIGH confidence (read directly from
shipped, tested code this session); the domain claim about LLM-simulated-audience validity is
LOW/`[M]` and is reported as such, never upgraded.

## Summary

Phase 8 has no CONTEXT.md. `.planning/ROADMAP.md`'s **### Phase 8** section (read in full this
session) is the authoritative scope statement, and it already reads as a design document: three
named decisions (D-53.1/.2/.3), six success criteria, a scope-detail paragraph, and an explicit
`[M]` caveat about LLM-simulated-audience validity. This research does not re-derive that design; it
grounds it in the actual, currently-shipped codebase so the planner can write tasks against real
files, real functions, and real precedent rather than inventing patterns.

**The central finding: Phase 8 is not a new architectural species.** Every one of its six criteria
has a close, already-built, already-tested analog elsewhere in this repository:

- Criterion 2 ("no code path reaches `post_scores`/`posteriors`/`playbook`/strategy activation") is
  REQ-007's `tests/test_scorecard_writer.py` pattern almost verbatim — a two-rule AST scan (Rule W:
  string-literal writes; Rule D: composed SQL) over every production file except one named
  chokepoint, non-vacuity-tested against the chokepoint itself, mutation-tested with a planted
  violation. This is quoted in full below because criterion 2 lives or dies on copying it correctly.
- The provenance requirement (criterion 4) is migration 014's pattern verbatim: a closed-vocabulary
  `TEXT NOT NULL` column with a named `CHECK` constraint, cross-checked three ways (module constant,
  migration file text, live constraint) so `apply_pending`'s never-rerun property cannot let the
  three drift apart.
- The "prior, never a KPI" wall (criterion 2) already has a working precedent one layer over in
  `learning/evidence.py`'s `OwnEvidence` construction-token pattern: a type that can only be built in
  one place, so "read the sandboxed number, not the real one" is a `TypeError` at the call site
  rather than a rule a caller has to remember.
- The fail-closed governance-key idiom (criterion 6, and every null key in `config/invariants.yaml`)
  is uniform across the whole project: `null` → a **named** `InvariantNotSet` subclass → every stage
  that would consult it refuses, logs a `*.refused` event, and the refusal reason distinguishes "not
  configured" from every other failure mode.
- Gate composition (a stage that judges and can refuse) is `generation/qa_gates.py::run_gates`,
  cheapest-first, short-circuiting, with every gate name always present in the output dict so a
  missing key and a failed gate are never confused.

**Primary recommendation:** build the sandbox as a **new, parallel judgment stage that mirrors
`generation/qa_gates.py`'s shape** (a `GateResult`-like verdict object, a `run_sandbox`-like engine,
a JSON column on `content_variants` or a sibling table) rather than folding it into `run_gates`
itself — REQ-018's five gates are a closed, requirement-defined set and QA/compliance is a different
question from audience prediction. Reuse the REQ-007 AST-scan pattern unmodified for criterion 2, the
migration-014 provenance-column pattern unmodified for criterion 4, and the null-invariant pattern
unmodified for criterion 6's calibration gate. No new third-party package is needed for the
mechanism; personas are typed Python records and judgment calls go through the existing
`orchestrator.agent_stage.run_structured_call` seam on Haiku 4.5, exactly like `qa_gates.py` already
does.

**What this research does NOT resolve:** how many personas, where exactly the sandbox sits relative
to the five QA gates in the pipeline, what "reject" means operationally, and — the largest gap — that
**Phase 8 has no requirement ID.** REQUIREMENTS.md's highest defined requirement is REQ-032; the
ROADMAP's "plus a new provenance requirement" for this phase was never assigned a number. This is
listed first under "Decisions the planner must make" because a plan cannot honestly complete its
`must_haves` traceability table without one.

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| REQ-006 | Learnings are posteriors, not claims; no code path may read a playbook entry as a boolean. | Constraining, not implemented by this phase. The sandbox must never write anything `learning/playbook.py` or `learning/posteriors.py` could read as evidence. See "The provenance pattern" and "The single-ACCESSOR / single-WRITER precedent" below. |
| REQ-007 | Agents never grade themselves; Growth & Analytics is the sole writer of `agent_scorecards`/`post_scores`. | Constraining, not implemented by this phase. D-53.1 is REQ-007 applied one level up ("a score the system generates, about content the system generated, judged by an audience the system invented, is self-assessment however it is dressed"). Criterion 2's own text names the REQ-007 writer-chokepoint scan as the pattern to copy — see "The REQ-007 AST scan, quoted in full" below. |
| — (unassigned) | "A new provenance requirement" per ROADMAP's `Requirements:` line for Phase 8 — never given an ID. REQUIREMENTS.md's highest defined ID is REQ-032. | **Gap, not support.** The planner cannot write a complete `must_haves` traceability row without a REQ ID. Recommend the planner (or a `/gsd:phase` edit before planning) assigns REQ-033 covering "sandbox verdicts are structurally distinguishable from measured evidence, and persona tuning is gated on calibration error against real KPIs" — i.e., D-53.3 and criteria 4 and 6 together. See Decision D1 below. |
</phase_requirements>

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| Persona definition & storage (aggregate, versioned) | Backend / DB | — | Typed Python records + a Postgres table, same tier as `agents/roster.py` role definitions and `config/assets/*.yaml` brand records — governance-adjacent data, not runtime state. |
| Persona-vs-post judgment call (the simulated response) | API / Backend | — | A single bounded Haiku 4.5 call via `orchestrator.agent_stage.run_structured_call`, same tier and same seam as `generation/qa_gates.py`'s vision/aesthetic/safety calls. Never an agent loop (CLAUDE.md stages 3-5 rule). |
| Verdict persistence (pre-publish) | Database / Storage | — | A JSONB column or sibling table keyed to `content_variants`/`content_items`, written **before** publish (criterion 3). Same tier as `qa_json`. |
| Reject / rank decision consumed by the generation pipeline | API / Backend | — | `orchestrator/stages/generation_stage.py` or `ops/submit.py`'s `_publishable_variant`-style gate, same tier as the five QA gates' `all_passed` check. |
| Governance keys (persona tuning permission, calibration thresholds) | Database / Storage (`config/invariants.yaml`) | API / Backend (readers) | Same tier as every other null-fail-closed invariant — human-edited only, read via `config/settings.py` accessors. |
| Provenance enforcement (REQ-006/REQ-007 walls) | API / Backend | Database / Storage (CHECK constraints) | Two-tier by precedent: a Python single-ACCESSOR/single-WRITER module is the enforcement tier (RLS is decorative — `db/client.py`'s service-role connection carries `BYPASSRLS`), backed by a DB-level closed-vocabulary CHECK for the values that *do* get written. |
| Calibration measurement (sandbox score vs. real KPI) | Backend (batch/offline) | — | Not stages 3-5 territory — this runs against **matured** `post_scores` rows (which do not exist in production today), so it is closer in cadence to Phase 6's monthly/quarterly cadence than to per-post generation. |

## Standard Stack

**No new third-party package is required for the mechanism.** This phase is architecture over the
existing stack, not a new integration:

- Personas: typed Python (`dataclasses`/Pydantic), following `agents/roster.py` and
  `learning/posteriors.PosteriorRecord`'s pattern (frozen dataclasses, no `__bool__`/`__len__` where
  the object could be misread as a boolean).
- Judgment calls: `claude_agent_sdk` via the existing `orchestrator.agent_stage.run_structured_call`
  seam — **do not** import `claude_agent_sdk.query` directly; `tests/test_permission_discipline.py`
  asserts `query` appears in exactly one module (`orchestrator/agent_stage.py`), and a second import
  site breaks that tripwire (this is exactly the trap `generation/qa_gates.py`'s own docstring
  documents avoiding).
- Persistence: plain `psycopg` through `db/client.py`'s D-05 chokepoint, matching every other module
  in this repo. `[VERIFIED: db/client.py module docstring, read this session via
  learning/scorecards.py:9-19]`: "Supabase's service-role credential carries the BYPASSRLS attribute,
  so Row Level Security policies are *never evaluated* for this connection." This rules out a DB-role
  based enforcement tier for personas/verdicts, same as it ruled it out for REQ-007.

### Package Legitimacy Audit

**Not applicable — no external packages are being installed by this phase.** If the planner's design
introduces a numerical/statistics helper for the calibration-error metric (criterion 6), prefer the
project's own hand-rolled precedent (`learning/posteriors.py`'s Beta CDF via Lentz's continued
fraction — "this project has no scipy") over adding a dependency; that precedent exists specifically
because this project has decided against adding `scipy` for exactly this class of problem
`[CITED: learning/posteriors.py:207-222, read this session]`.

## Architecture Patterns

### System Architecture Diagram

```
                 Phase 3 pipeline output                Phase 4/5 aggregate competitor data
                 (content_variants row,                  (research/tagging.py-style aggregate
                  asset_path, caption_text)               tagging over PUBLIC posts, min-n gated)
                        │                                          │
                        ▼                                          ▼
              ┌───────────────────┐                    ┌───────────────────────┐
              │  generate_variant  │                    │  persona construction   │
              │  (pipeline.py)     │                    │  (NEW: sandbox/personas)│
              │  ── run_gates ──── │                    │  aggregate-only,        │
              │  (5 QA gates,      │                    │  no individual scraped  │
              │   existing)        │                    │  attribute (criterion 1)│
              └─────────┬─────────┘                    └───────────┬────────────┘
                        │ passed QA                                 │ persona set
                        ▼                                           ▼
              ┌─────────────────────────────────────────────────────────────┐
              │  NEW: run_sandbox(variant, personas)                          │
              │  — mirrors run_gates' shape: cheapest-first N-persona loop,   │
              │    each a bounded Haiku call via run_structured_call          │
              │  — produces a verdict: REJECT / RANK-SCORE, per persona       │
              │    and/or aggregated (Decision D5)                           │
              │  — writes verdict BEFORE publish (criterion 3), with a        │
              │    provenance tag distinguishing it from measured evidence    │
              └─────────┬─────────────────────────────┬─────────────────────┘
                        │ verdict persisted             │ verdict persisted
                        ▼                                ▼
              ┌───────────────────┐          ┌─────────────────────────────┐
              │ generation_stage /  │          │  sandbox_verdicts (or        │
              │ submit_variant      │          │  content_variants.sandbox_  │
              │ consult verdict for │          │  json) — a NEW table/column,│
              │ reject/rank ONLY    │          │  never read by REQ-006/007's│
              │ (never a KPI)       │          │  chokepoints                │
              └─────────┬───────────┘          └──────────────┬──────────────┘
                        │ selected variant                      │ (later, offline)
                        ▼                                       ▼
              ┌───────────────────┐          ┌─────────────────────────────┐
              │ Phase 2 publish    │          │  calibration job (criterion 6)│
              │ path (unchanged)   │          │  compares sandbox verdict to │
              └─────────┬───────────┘          │  MATURED post_scores rows;  │
                        │                       │  REFUSES to tune personas   │
                        ▼                       │  until real KPIs exist, and │
              ┌───────────────────┐            │  REFUSES any tuning driven  │
              │ REQ-004 maturation │───────────▶│  by sandbox scores alone     │
              │ window closes      │  matured   │  (fail-closed, like every    │
              │                    │  post_scores│  other governance key)      │
              └───────────────────┘  row exists └─────────────────────────────┘
                                                        │
                                    STRUCTURALLY BLOCKED (criterion 2, AST-scanned):
                                    NO path from run_sandbox's verdict to
                                    post_scores / posteriors / playbook / strategy activation
```

### Recommended Project Structure

Follow the existing per-domain top-level package convention (`generation/`, `learning/`, `research/`,
`strategy/`) rather than nesting under `generation/`:

```
sandbox/                       # NEW top-level package — MUST be added to
                                # tests/test_permission_discipline.py::PRODUCTION_PACKAGES
                                # or every AST scan in the repo silently stops covering it
                                # (this has happened 9 times before — see Pitfall 1 below)
├── personas.py                # PersonaRecord (frozen dataclass), construction from
                                # aggregate competitor data, versioning + calibration-set
                                # provenance (D-53.3's "every persona version records the
                                # calibration set it was fit against")
├── gates.py                   # run_sandbox(...), mirrors generation/qa_gates.py's shape:
                                # SandboxVerdict dataclass, per-persona bounded Haiku calls,
                                # reject/rank aggregation
├── calibration.py             # calibration-error computation against MATURED post_scores;
                                # the persona-tuning gate (criterion 6), built on the
                                # OwnEvidence-construction-token pattern from
                                # learning/evidence.py
└── __init__.py

tests/
├── test_sandbox_writer.py     # criterion 2's AST scan — copy tests/test_scorecard_writer.py's
│                               # Rule W / Rule D / prose-exclusion / non-vacuity structure
│                               # almost line for line, retargeted at sandbox's own table(s)
│                               # PLUS the four REQ-007/REQ-006 tables as the forbidden set
├── test_sandbox_provenance.py # criterion 4 — mirrors tests covering migration 014's
│                               # evidence_source / prior_source columns
└── test_sandbox_calibration.py # criterion 6 — mutate the calibration gate, watch a named
                                 # test go red (mirrors learning/evidence.py's mutation (a)/(b)
                                 # discipline)

db/migrations/
└── 0NN_sandbox_verdicts.sql   # new table (Decision D4), closed-vocabulary provenance column,
                                 # named CHECK constraint, following migration 014's exact shape
```

### Pattern 1: The REQ-007 AST scan, quoted in full (criterion 2's required mechanism)

**What:** A two-rule static scan over every production file except one named chokepoint, refusing
any write to a set of "guarded tables," with a prose exclusion so the chokepoint can explain the rule
in its own docstring without tripping it, and two non-vacuity tests so the exclusion cannot silently
come to shield nothing.

**When to use:** Exactly criterion 2 — "no code path by which its output reaches `post_scores`,
`posteriors`, `playbook` or a strategy activation." This is the ROADMAP's own instruction: "Asserted
the way REQ-007's writer chokepoint is."

**The scan itself**, `[VERIFIED: tests/test_scorecard_writer.py:60-334, read this session]`:

```python
# tests/test_scorecard_writer.py — Rule W (string-literal writes) and Rule D (composed SQL)
GUARDED_TABLES = ("agent_scorecards", "post_scores")      # restated, not imported —
                                                            # "a scan that takes its list of
                                                            # forbidden things FROM the thing
                                                            # it is scanning can be disarmed
                                                            # by editing the thing it scans"
CHOKEPOINT = "learning/scorecards.py"

_WRITE_VERBS = r"insert\s+into|update|delete\s+from|truncate(?:\s+table)?"
_WRITE_RE = re.compile(
    rf"\b(?:{_WRITE_VERBS})\s+(?:only\s+)?(?:public\.)?[\"']?"
    rf"(?:{'|'.join(GUARDED_TABLES)})\b"
)

def guarded_table_writes(tree: ast.Module, source: str) -> list[tuple[str, str]]:
    found = []
    prose = _prose_ids(tree)   # docstrings + raise/assert text — so a module MAY
                                # NAME the guarded tables to explain why it must not write them
    for node in ast.walk(tree):
        if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and id(node) not in prose
                and _WRITE_RE.search(_normalize(node.value))):
            found.append(("W", _normalize(node.value)[:120]))
    if any(table in source for table in GUARDED_TABLES):        # Rule D: composed SQL
        for node in ast.walk(tree):                              # cannot be read by Rule W
            if not isinstance(node, ast.Call): continue          # at all ("INSERT INTO " + t)
            if _call_name(node) not in ("execute", "executemany"): continue
            if not node.args: continue
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                continue
            found.append(("D", f"line {node.lineno}: composed SQL"))
    return found
```

For the sandbox: `GUARDED_TABLES` should widen to cover **the sandbox's own new
`sandbox_verdicts`-style table as well as the four REQ-006/REQ-007 tables** (`post_scores`,
`posteriors`, `playbook`, and `strategies` for activation) — the scan needs to prove BOTH that
nothing outside the sandbox writes the sandbox's own table (a REQ-007-style single-writer discipline
for the new table) AND that the sandbox module itself never writes any of the four governed tables.
Two non-vacuity tests are required, following `test_the_chokepoint_itself_would_be_flagged_if_it_
were_scanned` (proves the exclusion still shields something real) — one for each direction.

**The planted violation, quoted verbatim** `[VERIFIED: tests/test_scorecard_writer.py:255-286, read
this session]`:

```python
@pytest.mark.parametrize("source", [
    'conn.execute("INSERT INTO agent_scorecards (agent_role) VALUES (%s)", (r,))',
    'conn.execute("UPDATE post_scores SET composite_score = %s WHERE publication_id = %s", (s, p))',
    # ... TRUNCATE, schema-qualified, multi-line, adjacent-literal-concatenation variants
])
def test_the_scan_catches_a_real_write(source: str):
    hits = guarded_table_writes(ast.parse(source), source)
    assert hits, f"the scan missed {source!r}"
```

### Pattern 2: The provenance-column pattern (criterion 4)

**What:** A `TEXT NOT NULL DEFAULT '<conservative-value>'` column plus a named `CHECK` constraint
naming a closed vocabulary, with Python-side constants that are asserted three ways against drift.

**When to use:** Exactly criterion 4 — "provenance is a column, not a comment."

**Example**, `[VERIFIED: db/migrations/014_learning_provenance.sql:140-165, read this session,
quoted verbatim]`:

```sql
ALTER TABLE playbook
    ADD COLUMN IF NOT EXISTS evidence_source TEXT NOT NULL DEFAULT 'own';
ALTER TABLE playbook
    ADD CONSTRAINT playbook_evidence_source_vocabulary
        CHECK (evidence_source IN ('own', 'competitor_prior', 'blended'));

ALTER TABLE posteriors
    ADD COLUMN IF NOT EXISTS prior_source TEXT NOT NULL DEFAULT 'uninformative';
ALTER TABLE posteriors
    ADD CONSTRAINT posteriors_prior_source_vocabulary
        CHECK (prior_source IN ('uninformative', 'competitor'));
```

The migration's own comment (quoted, load-bearing): **"`DEFAULT 'own'` is the conservative direction
for a column that is about to exist on a table with no rows: it means a writer that forgets to say
where the evidence came from claims OUR evidence, which is the claim `n_obs` can immediately
contradict."** For a new `sandbox_verdicts` table there is no equivalently "safe" default in the same
direction, because a sandbox verdict is *never* real evidence — recommend the new table's provenance
column has **no default at all** (`NOT NULL`, no `DEFAULT`), forcing every writer to say `'sandbox'`
explicitly, so a forgetful writer gets a constraint violation rather than a silent mislabel.

Python-side, the accessor module restates the vocabulary as constants
(`EVIDENCE_SOURCE_OWN = "own"`, etc.) and a dedicated test asserts three-way agreement between the
constants, the migration file's text, and the live `CHECK` — because `db.migrate.apply_pending`
never re-runs an applied file, so once a migration has run, its **file** could be edited to say
anything and a database-only assertion would still pass
`[VERIFIED: db/migrations/014_learning_provenance.sql:112-121, read this session]`. Copy this
three-way-agreement test for the sandbox's own provenance column.

### Pattern 3: The construction-token pattern (for criterion 6's "own evidence only" gate)

**What:** A frozen dataclass whose `__post_init__` checks a private sentinel object passed as the
first `InitVar`, so the object can only be constructed by one function in one module — turning "don't
hand the gate the wrong kind of number" from a rule a caller must remember into a `TypeError` at the
call site.

**When to use:** Criterion 6's calibration gate needs exactly this shape: a persona-tuning function
must only ever be called with a `CalibrationEvidence`-like object that was built by comparing sandbox
verdicts to **matured, measured** `post_scores`, never with a sandbox-verdict-only object dressed up
to look like one.

**Example**, `[VERIFIED: learning/evidence.py:246-350, read this session, quoted with the load-bearing
lines]`:

```python
_OWN_EVIDENCE_TOKEN = object()   # module-private; "grep _OWN_EVIDENCE_TOKEN lists every
                                  # route to a gate input -- there is one"

class OwnEvidenceForged(Exception):
    """Somebody built an OwnEvidence without going through own_evidence()."""

@dataclasses.dataclass(frozen=True)
class OwnEvidence:
    _token: dataclasses.InitVar[object]     # FIRST, so a positional call cannot skip it
    # ... fields, deliberately WITHOUT the blended alpha/beta anywhere on the object
    def __post_init__(self, _token: object) -> None:
        if _token is not _OWN_EVIDENCE_TOKEN:
            raise OwnEvidenceForged(
                "OwnEvidence was constructed outside learning.evidence.own_evidence(). "
                "That function is the ONLY place the prior is subtracted..."
            )

def own_evidence(record: PosteriorRecord) -> OwnEvidence:
    # THE ONE PLACE the subtraction happens; a consistency check against n_obs
    # makes any future version that skips the subtraction fail LOUDLY, not silently.
    ...
```

For Phase 8: build `sandbox.calibration.CalibrationEvidence` the same way — constructible only from a
join of sandbox verdicts against **matured** `post_scores` rows, with the sandbox-only numbers absent
from the object entirely (not merely unused), so a persona-tuning function that types `evidence:
CalibrationEvidence` cannot be handed a sandbox score alone even by an implementer who is not
thinking about D-53.3 at that moment.

### Pattern 4: The fail-closed governance-key idiom (criterion 6's "until real KPIs exist, refuse")

**What:** `null` in `config/invariants.yaml` → a getter in `config/settings.py` raises a **named**
subclass of `InvariantNotSet` → every consumer either lets it propagate or catches the named subclass
specifically (never a bare `except Exception`) → a `*.refused` event is logged with the reason.

**Example**, `[VERIFIED: config/settings.py:56-120 and db/spend_guard.py:173-197, read this session]`:

```python
class InvariantNotSet(Exception):
    """A required invariant is null. Callers are expected to let this propagate
    and refuse the work."""

class CreditFloorNotConfigured(CreditBalanceRefusal):   # CreditBalanceRefusal
    """No reserve floor is set, so no generation stage may launch."""           # subclasses
    reason = "credit_floor_not_configured"                                      # SpendCapExceeded
```

Six of these subclasses already exist purely so a **dead-letter reader can tell "nobody has chosen a
shrinkage strength" from "nobody has chosen a spend cap" without matching on message text**
`[VERIFIED: config/settings.py:82-93, read this session, quoted]`. For Phase 8, this pattern needs at
minimum two new keys/exceptions:

- a governance key gating **whether personas may be tuned at all** (e.g.
  `persona_tuning_requires_calibration: true` is not itself the gate — the gate is structural, per
  D-53.3's "until real KPIs exist, personas cannot be tuned at all. Fail-closed."), and
- possibly a calibration-error threshold below which a persona change is "legitimate" (D-53.3: "A
  change that raises sandbox scores while leaving calibration flat or worse must be REJECTED").

Both should ship `null`/absent and refuse via a named `InvariantNotSet` subclass, following the
uniform comment shape every existing null key in `config/invariants.yaml` already uses (rationale,
what fails-closed means, why no default was invented) — see `config/invariants.yaml`'s
`playbook_rule_threshold` and `pooling_shrinkage_k` entries for the closest analogs
`[VERIFIED: config/invariants.yaml:211-234, 342-360, read this session]`.

### Pattern 5: Gate composition (`run_gates`'s shape, for the sandbox engine itself)

**What:** An ordered tuple of gate names iterated at runtime (so the documented order and the actual
order cannot drift), cheapest-first, short-circuiting, every gate name always present in the output
dict whether it ran, passed, failed, or was skipped, with `skipped != passed`.

**Example**, `[VERIFIED: generation/qa_gates.py:55, 273-284, 969-991, read this session]`:

```python
GATE_ORDER: tuple[str, ...] = ("spec", "phash", "vision_qa", "aesthetic", "safety")

@dataclasses.dataclass(frozen=True)
class GateResult:
    gate: str
    passed: bool
    detail: dict[str, Any] = dataclasses.field(default_factory=dict)
    skipped: bool = False
    def to_json(self) -> dict[str, Any]:
        return {"passed": self.passed, "skipped": self.skipped, **self.detail}

def all_passed(verdicts: dict[str, dict[str, Any]]) -> bool:
    return all(
        name in verdicts
        and verdicts[name].get("passed") is True
        and not verdicts[name].get("skipped")
        for name in GATE_ORDER
    )
```

A sandbox engine judging N personas should adopt the identical discipline: every persona's verdict is
always present in the output (never a silently-missing key for "the model call failed"), and an
aggregation function (analogous to `all_passed`) makes the reject/rank decision from the verdict dict
alone — never from a side channel.

### Anti-Patterns to Avoid

- **Folding the sandbox into `run_gates` as a sixth gate.** REQ-018 names five gates as a closed,
  requirement-defined set (`GATE_ORDER` is iterated, not just documented, and a sixth silent addition
  would violate that closure). The ROADMAP's own language ("a sixth gate analog... or if it genuinely
  shouldn't, say why") anticipates this question. The right analogy is **structural similarity**, not
  **literal membership** — build a parallel `run_sandbox` with the same shape, called from the same
  place `run_gates` is called, but keep it a separate concern so REQ-018's own five-gate contract
  stays closed and auditable.
- **A caller-identity check as the self-grading defence.** REQ-007's clause 2 precedent
  (`learning/scorecards.py`) proves this fails: "Growth grading Growth" passes any check keyed on
  *who is calling*, because Growth is the legitimate caller. The lesson transfers directly: **a
  sandbox-verdict provenance check must key on the ROW's own provenance column, never on which
  module wrote it** — a module-identity check would pass the exact case (an accidental write from the
  sandbox module itself into `post_scores`) that the whole phase exists to prevent.
- **A permissive default on the provenance column.** Migration 014's `DEFAULT 'own'` is safe only
  because it is the direction `n_obs` can immediately contradict. A sandbox's provenance column has
  no such safe default (see Pattern 2 above) — do not copy the `DEFAULT` clause, only the `CHECK`
  clause.

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Single-writer/single-accessor enforcement for a governed table | A new bespoke scanning framework | The exact two-rule (W/D) AST scan pattern in `tests/test_scorecard_writer.py`, retargeted | Already mutation-tested against 7+ real evasion shapes (composed SQL, multi-line literals, schema-qualified names, adjacent-literal concatenation). A fresh implementation would need to rediscover all of them. |
| Beta-distribution credible intervals (if the calibration metric needs one) | A hand-rolled normal approximation, or a new `scipy` dependency | `learning/posteriors.py`'s `credible_interval`/`_regularized_incomplete_beta` (Lentz's continued fraction) | This project has already decided against `scipy` for this exact class of problem and built and tested an exact alternative. |
| Governance-key fail-closed semantics | A `None`-check scattered at each call site | `config/settings.py`'s `InvariantNotSet` subclass-per-key pattern | Uniform across 10+ existing keys; a dead-letter reader distinguishes refusal reasons by exception type, not by parsing a message string. |
| Bounded, schema-constrained model calls | A direct `claude_agent_sdk.query` import | `orchestrator.agent_stage.run_structured_call` | The ONLY module allowed to import `query` (enforced by `tests/test_permission_discipline.py`); reusing it is mandatory, not a convenience. |

**Key insight:** every "don't hand-roll" item above is not a generic library-avoidance recommendation
— it is a **specific, already-shipped, already-tested module in this repository** that a second
implementation would either duplicate imperfectly or (in the `query` case) literally cannot duplicate
without breaking an existing tripwire.

## Common Pitfalls

### Pitfall 1: A new package that never gets added to `PRODUCTION_PACKAGES`
**What goes wrong:** Every AST-based safety scan in this repository (`test_permission_discipline.py`
and everything that reuses its `production_files()` helper, including the REQ-007 scan) walks a
maintained tuple, `PRODUCTION_PACKAGES`. A new top-level package not added to that tuple is invisible
to every one of those scans — not flagged, not excluded-with-a-reason, just absent.
**Why it happens:** the package and its plan land in the same PR/commit, but the list update is a
one-line addition easy to forget amid the "real" work.
**How to avoid:** the plan's first task should add `sandbox` to `PRODUCTION_PACKAGES` in the same
commit that creates the package, and the plan should note the drift check that catches an omission —
`test_the_production_package_list_covers_every_package_on_disk` — as the thing that must go green
before anything else is trusted.
**Warning signs:** `[VERIFIED: tests/test_permission_discipline.py:52-77, read this session]` — this
comment names the history explicitly: **"the eighth time" a package's own commit forgot to list it**
(Community Manager, Phase 5), and **"the ninth time"** (`dashboard/`, Phase 7 — "left red for two
waves"). This is not a hypothetical risk; it is the single most repeated defect class in this
project's own history.

### Pitfall 2: Treating "reject" as sufficient without defining what it blocks
**What goes wrong:** D-53.1 permits the sandbox to "reject content, rank it for diversity, and
propose attribute combinations" but forbids it from "promoting content, scoring it, or firing a
strategy change." Without an operational definition, an implementer can build a REJECT verdict that
functions exactly like a hard QA-gate failure — which is fine — or one that silently degrades
`is_selected` computation in a way that is functionally a score. `qa_gates.py`'s own precedent
(`all_passed` — "a variant failing ANY gate is never selected") shows the safe shape: a boolean
gate outcome consumed by selection logic, never a continuous number written anywhere near
`post_scores`.
**Why it happens:** "rank it for diversity" is a continuous signal by nature (some ordering is
implied), and it is tempting to store that ordering as a score-shaped column.
**How to avoid:** keep the ranking signal typed distinctly from anything `learning/` could read —
e.g. a `sandbox_rank: int` used only within one generation cycle's candidate set, never persisted
alongside a KPI-shaped column, and covered by the same AST scan as the reject verdict.
**Warning signs:** any column name that could plausibly be typed `float` and compared against a
threshold the same way `post_scores.composite_score` or `posteriors.alpha`/`beta` are.

### Pitfall 3: Building the calibration gate against a fixture instead of `post_scores`' real maturation semantics
**What goes wrong:** REQ-004's maturation window (10 days TikTok, 3 days Instagram) already governs
when a post may be scored at all. A calibration job comparing sandbox verdicts to "real" KPIs must
read `post_scores` **only via the existing REQ-006 accessor** (`learning/posteriors.read_posterior` /
a new equivalent for `post_scores`), never via a raw `SELECT`, or it re-opens the exact unguarded-read
hole `tests/test_playbook_writer.py`'s Rule R exists to close (a bare `SELECT composite_score` reaching
a caller that treats a legitimate `0.0` as "no signal").
**Why it happens:** `post_scores` currently has no dedicated read-accessor module (only the
REQ-007 single-writer `learning/scorecards.py`); a calibration job is a plausible first caller that
reaches for a raw query because no typed reader exists yet.
**How to avoid:** confirm with the planner whether a `learning/scorecards.py`-adjacent typed reader
for `post_scores` needs to be built as part of this phase or a prerequisite, rather than assuming one
exists.
**Warning signs:** any `conn.execute("SELECT ... FROM post_scores ...")` outside `learning/`.

### Pitfall 4: Assuming Phase 3's generation pipeline works end to end
**What goes wrong:** planning sandbox integration tasks that assume a machine-generated,
gate-passed, published post already exists to test against.
**Why it happens:** the ROADMAP's Phase 3 line reads as "done" at a glance; it is not.
**How to avoid:** see "The artifacts under test" section below — build and test the sandbox against
**fixtures** (constructed `content_variants` rows, the same way Phase 6 proved its entire mechanism
against constructed `posteriors`/`playbook` rows with zero production data), exactly as Phase 6 did.
Do not gate Phase 8's plan on a live Phase 3 publish.
**Warning signs:** a task description that says "generate a real post, then run it through the
sandbox" as a *required* step rather than an optional/deferred one.

## The artifacts under test (research focus 1)

**Phase 3 is `gaps_found`, 3/5 criteria met, and its two headline live criteria (1 and 5) have never
executed against a real vendor call.** `[VERIFIED: .planning/phases/03-generation-pipeline/
03-VERIFICATION.md, read in full this session]`, quoted: **"generation_jobs holds ZERO rows, all four
content_variants rows carry label='hand-written', and the single published publication traces to a
hand-written item. No machine-generated artifact exists in production, let alone a published one."**

What DOES exist and is real, tested code (not aspirational):

- `generation/pipeline.py::generate_variant` (lines 449–890, confirmed present this session) — the
  full brief→hf.exe→composite/assemble→`run_gates`→`embed_manifest`→one `UPDATE content_variants` flow,
  proven end-to-end against **synthesized/fixture inputs** in the test suite (2,041 tests passing as
  of the Phase 3 verification session).
- `content_variants` schema, `[VERIFIED: db/migrations/002_full_schema.sql:348-362, read this
  session, quoted]`:
  ```sql
  CREATE TABLE IF NOT EXISTS content_variants (
      id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      content_item_id   BIGINT NOT NULL REFERENCES content_items(id) ON DELETE RESTRICT,
      label             TEXT NOT NULL,
      asset_path        TEXT,
      caption_text      TEXT,
      generation_job_id BIGINT,
      qa_json           JSONB NOT NULL DEFAULT '{}',
      is_selected       BOOLEAN NOT NULL DEFAULT false
  );
  ```
  There is **no existing column for a sandbox verdict** — this confirms a new migration is needed
  (Decision D4).
- `generation/qa_gates.py::run_gates` is fully built, and — unusually for this phase's evidence base
  — **six of its tests ran against the LIVE Haiku model this session's Phase-3-verification session,
  not fixtures**, including both hazard artifacts and a clean control with cross-controls
  `[VERIFIED: 03-VERIFICATION.md lines 216-231, read this session]`. This is the strongest live
  evidence in the whole project for "a bounded Haiku call judging a generated image works as
  designed" — directly relevant to the sandbox's own persona-judgment calls, which are the same shape
  (bounded `run_structured_call`, Haiku 4.5, a Pydantic result schema).

**Conclusion for planning:** the sandbox CAN and SHOULD be built and tested against fixtures the same
way Phase 6 was ("every proof against constructed rows... production has zero KPI observations").
Do not plan a task that depends on a live Phase 3 publish existing. `content_variants` rows can be
constructed directly in tests exactly as `tests/test_scorecard_writer.py`'s `seeded_publication`
fixture constructs a `publications` row from scratch.

## The four tables the sandbox must never reach (research focus 4)

`[VERIFIED, read this session]`:

- `post_scores` and `agent_scorecards` — single writer `learning/scorecards.py`, enforced by
  `tests/test_scorecard_writer.py`'s Rule W/Rule D scan (quoted above under Pattern 1). Reading is
  legal everywhere; writing is not.
- `playbook` and `posteriors` — **single ACCESSORS**, not merely single writers.
  `learning/playbook.py` and `learning/posteriors.py` are each the *only* module permitted to
  perform a **statistical read** (not just a write) of their table, enforced by
  `tests/test_playbook_writer.py`'s Rule R. This is a stricter rule than REQ-007's, and the module
  docstrings are explicit that the REQ-007 precedent ("reading is legal everywhere") does **not**
  transfer: `[VERIFIED: learning/playbook.py:7-33, read this session, quoted]` — **"REQ-006
  restricts HOW A BELIEF MAY BE READ, and the typed object below prevents a boolean read only for
  callers who go through it."** `SELECT count(*)` and `SELECT id` remain legal everywhere (existence
  and cardinality cannot misread a belief).
- Strategy activation — `strategy/cascade.py::activate_strategy` is the write path; per
  `.planning/ROADMAP.md`'s Phase 6.1 section (read this session), **it currently refuses to activate
  a draft when an incumbent exists at all** ("nobody has written" the promotion policy) — so today
  there is no live strategy-activation call for the sandbox to accidentally reach, but the AST scan
  must still cover the module and function name so a future writer is caught.

**For the sandbox's own scan:** the forbidden-table list should be
`("post_scores", "agent_scorecards", "posteriors", "playbook")` plus a name-based check that
`strategy.cascade.activate_strategy` (or whatever supersedes it after Phase 6.1) is never called from
the sandbox package. Follow REQ-006's stricter "no statistical read either" standard, not REQ-007's
"reads are fine" standard, for `posteriors`/`playbook` specifically, since a sandbox verdict reading
a real posterior to "calibrate itself" without going through the calibration gate would be exactly
the laundering path D-53.3 forecloses.

## Provenance persistence (research focus 5)

No existing migration provides a home for a sandbox verdict. The closest analog is migration 014's
provenance-column pattern (Pattern 2 above), and the closest sibling table shape is `qa_json` on
`content_variants` (a `JSONB NOT NULL DEFAULT '{}'` column keyed by gate/persona name) versus a
dedicated table like `strategy_freezes` (migration 014(e), a first-class table when the concept needs
its own row-level lifecycle — `released_at IS NULL` as the live predicate, not a status column that
could disagree with a timestamp).

**Recommendation, not yet a locked decision (see D4):** a sandbox verdict has more shape in common
with `strategy_freezes` than with `qa_json` — it needs its own `id`, a foreign key to the judged
`content_variants`/`content_items` row, a `predicted_at` timestamp (criterion 3: "writes its
prediction before the post is published"), a `provenance` column (`NOT NULL`, no default, per Pattern
2's reasoning above), and — later — a nullable `matured_kpi_ref`/join point for the calibration job.
A dedicated table also makes the REQ-007-style single-writer AST scan's job easier: one well-known
table name, rather than a `JSONB` blob whose internal keys a scan cannot statically verify the shape
of the way it can verify a table name in a SQL string.

## Fail-closed idioms (research focus 6)

Three named in the ROADMAP — the spend guard, the egress harness, the brand-kit loader — all share
one shape, confirmed by reading all three this session:

1. **A named exception hierarchy**, always rooted so a broad `except <Base>` still catches every
   fail-closed reason. `SpendCapNotConfigured` subclasses `SpendCapExceeded` specifically so "every
   call site that refuses on `SpendCapExceeded`... refuses here too, without having to know this
   class exists" `[VERIFIED: db/spend_guard.py:117-126, quoted]`.
2. **An unmeasured value is `None`, never a stand-in zero.** `research/egress.py::publisher_egress_ip`
   returns `None` on failure, explicitly not "a zero, never an empty string standing in for an
   address, and never a cached last-known value" `[VERIFIED: research/egress.py:126-138, quoted]`.
   `db/spend_guard.py`'s `CreditBalanceRefusal.balance` is the identical idiom one file over.
3. **Every refusal is logged under a shared event category** (`spend.refused`,
   `generation.phash_hash_unreadable`-style categories) with a `reason` field distinguishing the
   specific cause, consumed by the health/paging job — never a bare exception with no forensic trail.

`generation/brand_kit.py::BrandKitIncomplete` follows the same shape at the exception-class level
(`[VERIFIED: generation/brand_kit.py:109, 267, 397, 401, 409 — grep-confirmed this session]`, message
naming the exact missing fields).

**For Phase 8:** the two new governance keys (persona-tuning permission, calibration threshold — see
Pattern 4 above) should each get a **named** `InvariantNotSet` subclass in `config/settings.py`,
follow the exact comment template every existing null key uses in `config/invariants.yaml` (what it
gates, why null is the safe default, what the operator is trading when they set a value), and their
refusal should log under a new or existing shared category (`sandbox.tuning_refused` is consistent
with `spend.refused`'s naming).

## Cost and model assignment (research focus 7)

CLAUDE.md's stages 3-5 rule ("deterministic workflows calling specialists as bounded functions —
**not** open-ended agent deliberation per post") and model assignment ("classification and
simulated response are Haiku") are both already satisfied by the exact call shape
`generation/qa_gates.py::_default_classifier` uses:

```python
# [VERIFIED: generation/qa_gates.py:660-695, read this session, quoted]
def _default_classifier(image_path, *, prompt, schema):
    from orchestrator.agent_stage import run_structured_call
    return run_structured_call(
        f"Inspect the image at {image_path}. Read it, then answer.",
        schema, system_prompt=prompt, model=GATE_MODEL,
        max_budget_usd=GATE_MAX_BUDGET_USD,
    )
GATE_MODEL = "claude-haiku-4-5"
GATE_MAX_BUDGET_USD = 0.25
```

**Cost at realistic persona counts, computed not measured (no persona call has ever been made in
this codebase — `[ASSUMED]`, extrapolated from qa_gates.py's own measured figures):** Phase 3's live
gate run measured roughly cents-per-call at Haiku 4.5 rates for a vision-plus-schema call
(`GATE_MAX_BUDGET_USD = 0.25` is a ceiling, not an observed cost; `run_gates`'s `llm_cost_usd`
default of `Decimal("0.0100")` per call is the project's own conservative ledger figure for a
comparable bounded Haiku call `[VERIFIED: generation/qa_gates.py:848, 858-863, quoted]`). At N
personas per post, judged once each, cost scales linearly at roughly that same per-call figure — for
5 personas per post at a daily cadence across, say, 2 channels, that is ~10 calls/day, comparable in
order of magnitude to the QA gates' own 2-calls-per-variant budget. **This is an extrapolation from
one project's own measured analog, not a vendor-quoted or independently benchmarked figure — tag
`[ASSUMED]` and confirm with the planner/operator before committing to a persona count**, per REQ-009's
per-query `max_budget_usd` requirement and the shared spend cap (`spend_cap_usd: 300` /
`spend_cap_window_days: 7`). Every sandbox call must write its own `cost_ledger` row, following
`run_gates`'s `_record_llm_cost` pattern (write BEFORE the call, per WR-05's precedent — "a call
which crashed still consumed tokens and a ledger written afterwards misses precisely those"
`[VERIFIED: generation/qa_gates.py:943-953, quoted]`).

**Agent role for the ledger:** `qa_gates.py`'s default `agent_role="art_director"` is the closest
existing precedent for "a non-agent bounded call still needs an `agents.roster.AGENT_ROLES` value for
`cost_ledger.agent_role`." `agents/hypotheses.py`'s `AgentRole` is a **closed** `Literal` of seven
values (`cmo`, `smm`, `copywriter`, `art_director`, `video_producer`, `growth_analytics`,
`community_manager`) `[VERIFIED: agents/hypotheses.py:151-159, read this session, quoted]` — there is
no eighth "sandbox" role, and adding one is a schema-touching decision (widening a `Literal` that
`agents/roster.py::AGENT_ROLES` derives from and that REQ-007's `write_scorecard`/`write_post_score`
validate against). **Recommend reusing `art_director`** (closest thematic fit — judging generated
creative) rather than widening the roster, unless the planner has a specific reason to add an eighth
role.

## The calibration gate (research focus 8)

`learning/evidence.py`'s three mechanisms transfer near-directly:

1. **The construction-token pattern** (Pattern 3 above) for the object a persona-tuning function
   accepts — build a `CalibrationEvidence` type that can only be constructed by joining sandbox
   verdicts against **matured** `post_scores` rows, exactly mirroring `own_evidence(record)`'s "the
   ONE PLACE the prior comes off."
2. **The variance-derived stopping rule is NOT directly reusable for calibration itself** — REQ-005's
   rule answers "have we observed enough of OUR OWN posts to trust a belief about an attribute";
   criterion 6 needs a different question answered — "does this persona version's prediction error,
   against real outcomes, justify a change." The closer precedent is REQ-023's promotion/demotion
   symmetry check: `[VERIFIED: 06-VERIFICATION traceability line for REQ-023, read this session]` —
   "promotion and demotion read the same threshold... asserted STRUCTURALLY, not by two numbers
   agreeing." Persona-tuning's analog: the same calibration-error computation must gate both "this
   change is legitimate" and "this change should be rejected," through one shared function, so the
   symmetry is structurally enforced rather than coincidentally equal.
3. **The `evidence_thresholds` empty-dict-vs-null distinction** is directly reusable prose precedent:
   `config/invariants.yaml`'s comment on `evidence_thresholds` (quoted in full above, read this
   session) distinguishes "an empty dict is a legitimate stored value" from "consulting a missing key
   raises" — the same distinction likely applies to a per-KPI or per-persona-attribute calibration
   threshold, if the design ends up needing one per persona rather than one global number.

**What is NOT reusable:** REQ-023's rollback-as-pure-data-operation (`strategies.status =
'rolled_back'`) has no persona analog yet — the ROADMAP does not ask for a persona "rollback," only a
refusal to tune without calibration evidence. Do not over-borrow rollback machinery unless the
planner decides personas need versioned rollback too (a reasonable extension, but not in the six
criteria as written).

## The `[M]` caveat, taken seriously (research focus 9)

The ROADMAP's own text (quoted in full above) already states the caveat correctly and at the right
confidence tier: LLM-simulated audience response is `[M]` at best, with three named specific failure
modes (low variance, training-data-stereotype reproduction, prompt-framing sensitivity). This
research did not find a primary, disclosed-methodology source in this project's existing corpus
confirming or refuting those three claims for *this* project's own use case (persona simulation of a
mobile-gaming/social-content audience) — no such study is cited anywhere in the brief, REQUIREMENTS,
or the phase's own ROADMAP text, and none was located this session. **The claim stays `[M]`/LOW
confidence and is not upgraded here.**

**What would falsify it, per the phase's own design:** criterion 3 (verdict persisted before
publish, so it CAN be correlated against real KPIs later) and criterion 5 (predictive validity
reported as UNKNOWN with no real data, updated only when real data exists) together are exactly the
falsification protocol — the phase is explicitly built so the claim gets tested empirically rather
than asserted. **What effect size would be meaningful is an open question this research cannot
answer** — REQUIREMENTS.md and the brief specify no minimum correlation/calibration-error target for
"the sandbox is worth keeping," and inventing one here would be exactly the `[M]`-into-fact laundering
CLAUDE.md warns against. Flag this for the planner/operator as a genuine open decision (D8 below),
not something research can responsibly default.

## Runtime State Inventory

Not applicable — Phase 8 is greenfield (new package, new tables), not a rename/refactor/migration.
Confirmed by search this session: `grep -rli "persona|sandbox"` over `*.py`/`*.sql` (excluding
`.planning/` and `test_*` files) returns only unrelated matches (`community/replies.py`,
`dashboard/auth.py`, `generation/voices.py` — none semantically related to audience personas or a
sandbox stage). No prior sandbox/persona code, table, or config key exists anywhere in this
codebase to migrate away from.

## Decisions the planner must make

1. **D1 — Assign a requirement ID.** REQUIREMENTS.md's highest defined ID is REQ-032
   `[VERIFIED: .planning/REQUIREMENTS.md, grep-confirmed this session]`. The ROADMAP's "plus a new
   provenance requirement" was never assigned a number. Recommend REQ-033 covering D-53.3's
   provenance-and-calibration-gate substance (criteria 4 and 6 together), added to REQUIREMENTS.md
   before or during planning so the plan's `must_haves` traceability table is complete.

2. **D2 — Persona count and construction method.** The ROADMAP names "personas as typed records in
   versioned Python, generated by bounded calls" but does not say how many, nor precisely which
   aggregate competitor-data fields feed construction. `research/tagging.py`'s
   `PATTERN_MIN_EXAMPLES = 5` / `PATTERN_MIN_CREATORS = 2` trust-floor pattern is the closest existing
   precedent for "how much aggregate data is enough to build a trustworthy X" and is a reasonable
   floor to adapt, but this is the planner's/operator's call, not research's to invent.

3. **D3 — Per-persona or aggregated verdict, and how aggregated.** Criterion 2 says "the sandbox can
   REJECT a post and can RANK a set" without specifying whether REJECT is unanimous-persona,
   majority-persona, or worst-persona-wins, nor whether RANK is a per-persona vector or a single
   aggregate score. `qa_gates.py`'s `all_passed` (every gate must pass, no partial credit) is one
   defensible precedent for REJECT; there is no existing precedent in this codebase for aggregating
   N independent judge opinions into one rank.

4. **D4 — Verdict persistence shape: dedicated table vs. JSONB column.** See "Provenance persistence"
   above. Research leans toward a dedicated table (closer to `strategy_freezes` than to `qa_json`)
   for AST-scannability and clean provenance/maturity joins, but this is a real schema decision with
   migration-numbering consequences (current head is migration 017 —
   `[VERIFIED: db/migrations/ directory listing, read this session]` — the next sandbox migration
   would be 018).

5. **D5 — Where the sandbox sits relative to the five QA gates in the pipeline.** Before `run_gates`
   (cheaper rejects go first, mirroring `run_gates`'s own cheapest-first philosophy — a post the
   sandbox would reject need not spend QA-gate model calls)? After (only QA-clean variants reach
   audience judgment, avoiding wasted persona calls on a garbled-text render)? Or entirely parallel
   (independent verdict, consulted only at selection time)? `qa_gates.py`'s own architecture argues
   for ordering by cost, but the sandbox's persona calls are likely comparable in cost to the vision
   gates, not cheaper — so "before QA" saves nothing and "after QA" is probably correct, but this is
   not settled by precedent alone.

6. **D6 — What "reject" means operationally.** Hard block (never selectable, analogous to
   `is_selected` computation) vs. flag-for-review (surfaced to the operator's approval queue,
   analogous to Phase 7's approval flow) vs. both depending on severity. D-53.1 permits "reject" but
   the ROADMAP text does not specify the UX/control-flow consequence.

7. **D7 — Structural enforcement of "no identifiable individual attribute" (criterion 1).** The
   ROADMAP names this as needing structural enforcement, "not by convention," matching this project's
   consistent pattern (REQ-008's two-layer enforcement, REQ-010's hook-gated tools). The concrete
   mechanism is undecided: a Pydantic schema for `PersonaRecord` that structurally has no field
   capable of holding a name/handle/individual-post-reference (the type-shape defence, matching
   `OwnEvidence`'s "the blended alpha/beta are ABSENT, not merely unused")? Or a runtime scan of
   persona-construction inputs? The type-shape defence is the stronger, cheaper-to-verify precedent
   in this codebase and is recommended, but needs the planner to enumerate exactly which fields a
   `PersonaRecord` may and may not carry.

8. **D8 — What calibration-error threshold or effect size would make the sandbox "worth keeping."**
   Named explicitly in research focus 9 above as unanswerable from existing project documents.
   Recommend treating this the same way `pairwise_correlation_ceiling` and
   `step_change_sensitivity` were treated in Phase 5/6 — ship it `null`, fail-closed, an explicit
   operator decision, rather than inventing a number research cannot source.

9. **D9 — Whether persona construction itself needs its own governance floor**, analogous to
   `competitor_median_min_n` (Phase 4) — a minimum aggregate-post count before a competitor's
   audience data may seed a persona, preventing a two-post competitor from producing a confident
   persona.

## Common Pitfalls (summary — see full entries above)

See the five pitfalls documented in-line above under "Common Pitfalls": (1) the `PRODUCTION_PACKAGES`
omission trap, (2) rank-signal scope creep into score-shaped storage, (3) unguarded `post_scores`
reads in the calibration job, (4) planning against a Phase-3 live event that has not happened, and
the provenance-default trap under Pattern 2/Anti-Patterns.

## Code Examples

See the five worked patterns under "Architecture Patterns" above — each is quoted verbatim from a
file read this session, with the exact file and line range cited. No additional examples are needed;
duplicating them here would risk drift between the quoted snippet and its source.

## State of the Art

Not applicable in the usual sense (this is not a framework-version-drift domain) — the relevant
"state of the art" question is internal to this project: **the single-writer/single-accessor
discipline this project uses for REQ-006/REQ-007 was itself refined mid-project** (06-01's finding
that REQ-006 needed a stricter "single ACCESSOR" rule than REQ-007's "single WRITER, reads are free"
rule, because a boolean-truthiness misread is possible on read, not just on write). The sandbox
should be planned against the **stricter** (REQ-006-style) standard from the start, not the looser
REQ-007 standard, given D-53.1's explicit "however it is dressed" framing — the phase's own author
is already anticipating and forbidding the laundering paths that took this project several sessions
to discover for REQ-006.

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | Per-persona-call cost is comparable in order of magnitude to `qa_gates.py`'s measured vision-gate call cost (~$0.01–0.25/call) | Cost and model assignment | If actual persona-simulation calls need longer prompts (full persona description + full post content) or larger structured-output schemas, real cost could be materially higher; budget planning should re-measure rather than trust this extrapolation |
| A2 | Reusing `art_director` as the `agent_role` for sandbox cost-ledger rows is acceptable rather than adding an eighth `AgentRole` | Cost and model assignment (D2 in research focus 7) | If the operator wants sandbox spend separately attributable in `cost_ledger` reports, sharing a role with QA gates conflates the two in any per-role rollup |
| A3 | A dedicated `sandbox_verdicts` table is the right persistence shape rather than a JSONB column on `content_variants` | Provenance persistence / Decision D4 | If the operator strongly prefers minimizing new tables (following `qa_json`'s precedent), a JSONB approach is also structurally valid but makes the AST scan's job harder (cannot statically verify a JSONB key never gets copied into a governed table's INSERT) |
| A4 | Calibration-error computation belongs in a new `sandbox/calibration.py` rather than in `learning/` | Architecture Patterns / Recommended Project Structure | If REQ-006/REQ-007's package-boundary conventions are read strictly, a calibration job that reads `post_scores` might need to live inside `learning/` to stay within the single-accessor package, in which case the package boundary drawn here is wrong and the planner should verify against the actual chokepoint's package, not merely its module name |

**If this table is empty:** N/A — see above; four assumptions are logged, all flagged for
operator/planner confirmation before being treated as locked.

## Open Questions

1. **What requirement ID covers this phase's provenance/calibration substance?**
   - What we know: REQUIREMENTS.md tops out at REQ-032; the ROADMAP names "a new provenance
     requirement" with no ID.
   - What's unclear: whether the planner should add REQ-033 to REQUIREMENTS.md as part of this
     plan, or whether that is a separate `/gsd:phase`/requirements-editing step first.
   - Recommendation: raise with the operator before finalizing the plan's `must_haves` table (see D1).

2. **What effect size or calibration-error threshold makes the sandbox worth keeping long-term?**
   - What we know: the ROADMAP explicitly defers this to "a later phase" and forbids assuming an
     answer now.
   - What's unclear: everything about the number itself.
   - Recommendation: ship the relevant invariant `null`, fail-closed, per D8 above — do not let the
     plan invent a number.

3. **Does `post_scores` need a dedicated typed reader before the calibration job can be built safely?**
   - What we know: `learning/scorecards.py` is the single WRITER; no equivalent single-ACCESSOR
     reader module for `post_scores` currently exists the way `learning/posteriors.py` and
     `learning/playbook.py` are accessors for their tables.
   - What's unclear: whether this phase should build that reader, or whether it's a prerequisite for
     Phase 6/6.1 that Phase 8 can piggyback on once it exists.
   - Recommendation: verify current state of `learning/` before planning — if no such reader exists,
     the plan needs a task for it (owned by whichever phase touches `post_scores` reads first).

## Environment Availability

Skipped — this phase introduces no new external tool, service, runtime, or CLI dependency. It reuses
the existing Claude Agent SDK / Haiku 4.5 path (`orchestrator.agent_stage.run_structured_call`),
already proven live this session against Phase 3's QA gates, and the existing Supabase Postgres
connection via `db/client.py`. No probe commands were run because there is nothing new to probe.

## Validation Architecture

### Test Framework

| Property | Value |
|----------|-------|
| Framework | pytest, `[CITED: repo-wide convention, confirmed via tests/ directory this session]` |
| Config file | none dedicated to this phase yet — see Wave 0 |
| Quick run command | `pytest -q tests/test_sandbox_*.py` (new files, Wave 0) |
| Full suite command | `pytest -q` (project convention; **do NOT run the full suite in this research session or in early plan waves** — it is 3,513 tests / ~13 hours per this phase's own task instructions) |

### Phase Requirements → Test Map

| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|-------------|
| REQ-006 (constraining) | No statistical read of `playbook`/`posteriors` from sandbox package | unit (AST scan) | `pytest tests/test_sandbox_writer.py::test_only_sandbox_writes_its_own_verdict_table -x` | ❌ Wave 0 |
| REQ-007 (constraining) | No write to `post_scores`/`agent_scorecards` from sandbox package | unit (AST scan) | `pytest tests/test_sandbox_writer.py::test_sandbox_never_writes_the_guarded_tables -x` | ❌ Wave 0 |
| — (REQ-033, proposed) | Sandbox verdict provenance column present and closed-vocabulary | unit + migration | `pytest tests/test_sandbox_provenance.py -x` | ❌ Wave 0 |
| — (REQ-033, proposed) | Persona tuning refuses on sandbox-only signal, permits on calibration error | unit (mutation-tested gate) | `pytest tests/test_sandbox_calibration.py -x` | ❌ Wave 0 |
| Criterion 1 | No identifiable-individual field reachable in a `PersonaRecord` | unit (type/schema scan) | `pytest tests/test_personas.py::test_persona_schema_has_no_individual_identifying_field -x` | ❌ Wave 0 |
| Criterion 3 | Verdict persisted before publish call | integration | `pytest tests/test_sandbox_pipeline.py::test_verdict_is_written_before_the_publish_call -x` | ❌ Wave 0 |
| Criterion 5 | Predictive validity reports UNKNOWN with no real KPI data | unit | `pytest tests/test_sandbox_calibration.py::test_reports_unknown_with_no_matured_scores -x` | ❌ Wave 0 |

### Sampling Rate
- **Per task commit:** `pytest -q tests/test_sandbox_*.py tests/test_personas.py`
- **Per wave merge:** full suite (accepting the ~13-hour cost is a plan-time decision the planner
  should surface explicitly, likely via a chunked run following Phase 3's own three-chunk precedent
  — `[VERIFIED: 03-VERIFICATION.md Test Execution table, read this session]`)
- **Phase gate:** full suite green (chunked) before `/gsd:verify-work`

### Wave 0 Gaps
- [ ] `tests/test_sandbox_writer.py` — REQ-006/REQ-007's AST-scan pattern, retargeted (criterion 2)
- [ ] `tests/test_sandbox_provenance.py` — migration-014-pattern provenance column tests (criterion 4)
- [ ] `tests/test_sandbox_calibration.py` — the calibration gate, mutation-tested (criterion 6)
- [ ] `tests/test_personas.py` — persona schema/construction, structural no-individual-data proof
      (criterion 1)
- [ ] `tests/test_sandbox_pipeline.py` — wiring into `generation_stage.py`/`ops/submit.py`
      (criterion 3, and D5/D6's eventual resolution)
- [ ] Migration file: `db/migrations/018_sandbox_verdicts.sql` (or the next free number at plan time
      — confirm current head before writing, it was 017 as of this research session)

## Security Domain

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---------------|---------|-------------------|
| V2 Authentication | no | Sandbox has no external-facing auth surface; internal pipeline stage only |
| V3 Session Management | no | Same |
| V4 Access Control | yes | The REQ-006/REQ-007-style single-writer/single-accessor AST scan IS this phase's access-control mechanism (DB-level RLS is decorative per `db/client.py`'s BYPASSRLS finding — the enforcement tier is Python, not the database) |
| V5 Input Validation | yes | Persona construction from aggregate competitor data must validate against the "no identifiable individual" structural constraint (criterion 1) — Pydantic/dataclass schema shape is the control, following `OwnEvidence`'s field-absence pattern |
| V6 Cryptography | no | Nothing in this phase touches secrets, tokens, or cryptographic material |

### Known Threat Patterns for this stack

| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| A sandbox verdict laundered into a real posterior via an unguarded read (REQ-006's own named failure mode) | Tampering / Information Disclosure of governance integrity | Single-ACCESSOR AST scan (Rule R equivalent) over `playbook`/`posteriors`, exactly as built for REQ-006 |
| A sandbox module accidentally writing `post_scores`/`agent_scorecards` (REQ-007's own named failure mode) | Elevation of Privilege (self-grading) | Single-writer AST scan (Rule W/D), exactly as built for REQ-007 |
| Persona construction scraping/storing an identifiable individual's data (GDPR, Medialogix Ltd, Malta — D-53.2) | Information Disclosure | Structural type-shape defence in `PersonaRecord` (no field capable of holding individual-identifying data), not a runtime filter alone |
| Persona tuning driven by sandbox scores in a Goodhart loop (D-53.3's named failure) | Tampering with the governance signal itself | Construction-token-gated `CalibrationEvidence` type + null-fail-closed governance key, exactly as built for `OwnEvidence`/REQ-005 |
| A new top-level package silently exempt from every existing AST scan (this project's most-repeated real defect — Pitfall 1) | Elevation of Privilege via omission | Add `sandbox` to `PRODUCTION_PACKAGES` in the same commit that creates the package; verify `test_the_production_package_list_covers_every_package_on_disk` passes |

## Sources

### Primary (HIGH confidence — read directly this session, file:line cited inline throughout)
- `.planning/ROADMAP.md` (Phase 8 section, lines 604–701) — the authoritative scope statement
- `.planning/REQUIREMENTS.md` (REQ-005, REQ-006, REQ-007, REQ-012, REQ-013 full text and
  traceability-table entries; confirmed REQ-032 is the highest defined ID)
- `.planning/STATE.md` (header table, Current Position section)
- `./CLAUDE.md` (model assignment, stages 3–5 cost rule, evidence-tag discipline)
- `.planning/phases/03-generation-pipeline/03-VERIFICATION.md` (full file)
- `generation/qa_gates.py`, `learning/scorecards.py`, `learning/playbook.py`, `learning/posteriors.py`,
  `learning/evidence.py`, `db/spend_guard.py`, `research/egress.py`, `generation/brand_kit.py`,
  `config/settings.py`, `config/invariants.yaml`, `orchestrator/agent_stage.py`,
  `agents/hypotheses.py`, `tests/test_scorecard_writer.py`, `tests/test_permission_discipline.py`
  (grep-confirmed sections), `db/migrations/002_full_schema.sql`,
  `db/migrations/011_content_attributes_complete.sql`, `db/migrations/014_learning_provenance.sql`,
  `publish/guard.py` (grep-confirmed sections)

### Secondary (MEDIUM confidence)
- None consulted — this research required no external web lookups or third-party documentation; the
  entire domain is in-repo architecture research.

### Tertiary (LOW confidence)
- The cost extrapolation in "Cost and model assignment" (Assumption A1) — explicitly tagged
  `[ASSUMED]` in that section, not independently measured.
- The LLM-simulated-audience-validity `[M]` claim itself — carried forward from the ROADMAP's own
  tagging, no primary source located this session to confirm or refute it further.

## Metadata

**Confidence breakdown:**
- Reusable mechanism patterns (AST scans, provenance columns, fail-closed idioms, construction
  tokens): HIGH — every pattern quoted verbatim from code read this session, with file:line citations
- Architecture placement (where the sandbox sits, table vs. JSONB): MEDIUM — grounded in precedent but
  genuinely undecided; flagged as planner decisions (D3–D6), not researched-and-recommended-with-high-confidence
- Cost/persona-count figures: LOW — extrapolated, explicitly flagged `[ASSUMED]`
- LLM-simulated-audience predictive validity: LOW/`[M]` — carried forward from the ROADMAP's own
  honest caveat, not upgraded

**Research date:** 2026-09-08
**Valid until:** 30 days (stable in-repo architecture; re-verify if Phase 3, 5, or 6.1 lands
significant schema changes to `content_variants`, `posteriors`, or `playbook` before Phase 8 is
planned)
