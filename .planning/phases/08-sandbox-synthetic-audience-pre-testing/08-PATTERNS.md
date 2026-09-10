# Phase 8: Sandbox, Synthetic Audience Pre-Testing - Pattern Map

**Mapped:** 2026-09-08
**Files analyzed (to be created):** 6 production modules, ~5 test files, 1 migration
**Analogs found:** 6 / 6 shape-level (this phase is greenfield — no file is being extended, every
analog is a **shape to copy**, not a file to modify)

This phase has no existing `persona`/`sandbox` code anywhere (`grep -rli "persona|sandbox"` over
`*.py`/`*.sql`, confirmed in `08-RESEARCH.md`, re-confirmed this session by reading the modules
named below directly). Every entry below is VERIFIED by reading the cited file this session, not
carried over from research without a check — line numbers below were re-read against the live file.

## File Classification

| New File (planned) | Role | Data Flow | Closest Analog | Match Quality |
|---|---|---|---|---|
| `sandbox/personas.py` | model | CRUD (construct + version) | `learning/posteriors.py` (`PosteriorRecord`) + `learning/evidence.py` (`OwnEvidence` field-absence) | role-match, no direct precedent for construction-from-aggregate-data |
| `sandbox/gates.py` | service | request-response (bounded LLM judgment) | `generation/qa_gates.py` (`run_gates`/`GATE_ORDER`/`GateResult`) | exact shape-match |
| `sandbox/calibration.py` | service | batch/transform | `learning/evidence.py` (`own_evidence`/`OwnEvidence` construction-token) | exact shape-match |
| `db/migrations/018_sandbox_verdicts.sql` | migration | — | `db/migrations/014_learning_provenance.sql` | exact shape-match |
| `config/settings.py` additions (2 new `InvariantNotSet` subclasses) | config | request-response | `config/settings.py` (existing `SpendCapNotConfigured`/`CorrelationCeilingNotConfigured`) | exact — same file, same idiom |
| `tests/test_sandbox_writer.py` | test | event-driven (static scan) | `tests/test_scorecard_writer.py` | exact shape-match |
| `tests/test_sandbox_provenance.py` | test | — | migration-014's three-way-agreement tests (same file, lines documented in Pattern 2 of research) | exact shape-match |
| `tests/test_sandbox_calibration.py` | test | — | `learning/evidence.py`'s mutation-tested construction-token tests | role-match |

## Pattern Assignments

### `sandbox/gates.py` — the persona-judgment engine (criterion 2/3, D5/D6)

**Analog:** `generation/qa_gates.py`

**The ordered-tuple + short-circuit shape** `[VERIFIED: generation/qa_gates.py:55, read this
session]`:
```python
GATE_ORDER: tuple[str, ...] = ("spec", "phash", "vision_qa", "aesthetic", "safety")
```

**The "companion verdict, not a sixth member" precedent — directly on point for D-DEFAULTED
"parallel stage, not a sixth gate"** `[VERIFIED: generation/qa_gates.py:57-67, read this session,
quoted in full because it is the closest thing in this codebase to a written rationale for the
exact structural move Phase 8 needs]`:
```python
#: Where the caption compliance verdict lands in the same dict.
#:
#: Deliberately NOT a sixth member of `GATE_ORDER`. REQ-018 names five gates over
#: the MEDIA, and the caption is a different artifact that is not always present
#: when the media is judged -- an image can be gated before its caption is
#: written. Padding `GATE_ORDER` with a gate that legitimately does not apply
#: would make `all_passed` fail every caption-less run, and the repair for that
#: is always to make the missing gate count as a pass, which is how a gate list
#: rots. So compliance is recorded UNDER ITS OWN KEY, present only when a
#: caption was supplied, and `all_passed` fails on it whenever it IS present.
COMPLIANCE_KEY = "compliance"
```
This is a stronger analog than the research's generic "mirror `run_gates`'s shape" recommendation:
`qa_gates.py` has already solved "a related verdict that must NOT join the closed five-gate set"
once, for `COMPLIANCE_KEY`. `sandbox/gates.py` should follow this exact precedent: a `SANDBOX_KEY`
(or equivalent), recorded under its own key/table, consulted by selection logic exactly the way
`COMPLIANCE_KEY` is, never appended to `GATE_ORDER`.

**The bounded-call idiom (D-62's discipline)** `[VERIFIED: generation/qa_gates.py:660-695, read
this session]`:
```python
def _default_classifier(
    image_path: pathlib.Path, *, prompt: str, schema: type[BaseModel]
) -> BaseModel:
    """
    Bounded, schema-constrained Haiku 4.5 call. NOT an agent loop.
    ...
    Goes through `orchestrator.agent_stage.run_structured_call`, NOT the SDK's
    `query` directly. `tests/test_permission_discipline.py` asserts that `query`
    appears in exactly one module ...
    """
    from orchestrator.agent_stage import run_structured_call
    return run_structured_call(
        f"Inspect the image at {image_path}. Read it, then answer.",
        schema, system_prompt=prompt, model=GATE_MODEL,
        max_budget_usd=GATE_MAX_BUDGET_USD,
    )
```
`generation/copy.py` confirms this is not a one-off — `[VERIFIED: generation/copy.py:319-321, read
this session]`: `from orchestrator.agent_stage import run_structured_call; return
run_structured_call(prompt, schema, model=COPY_MODEL, **kwargs)`. Every persona-vs-post call in
`sandbox/gates.py` (15–20 per post, D-62) must be one bounded call each through this same seam —
never a loop that re-invokes `query` or accumulates deliberation turns.

**Ledger-write-before-call ordering (WR-05 precedent, REQ-009)** `[VERIFIED:
generation/qa_gates.py:943-953, read this session]`:
```python
# BEFORE the call, not after (WR-05). ... a call which crashed still consumed
# tokens and a ledger written afterwards misses precisely those.
_record_llm_cost(conn, asset_id, agent_role, llm_cost_usd, "vision_qa")
vision, aesthetic = _gate_vision_and_aesthetic(...)
```
Copy this ordering exactly for each of the 15–20 persona calls: write the `cost_ledger` row, then
make the call. `agent_role` for these rows: `[VERIFIED: agents/hypotheses.py:150-151, read this
session]` `AgentRole = Literal[...]` is a **closed** seven-value literal with no eighth "sandbox"
value; research recommends reusing `art_director` (closest thematic fit) rather than widening the
roster — this is a planner decision (A2 in research's Assumptions Log), not one this pattern map
resolves.

---

### `sandbox/personas.py` — the persona record (criterion 1, D7)

**NO ANALOG EXISTS** for persona construction itself. The closest structural precedent is
**field-absence, not runtime filtering** — `learning/evidence.py`'s `OwnEvidence`:

`[VERIFIED: learning/evidence.py:246-259, 263-...,303, read this session — line numbers confirmed
live, matching research's citation]`:
```python
_OWN_EVIDENCE_TOKEN = object()   # grep _OWN_EVIDENCE_TOKEN lists every route to a gate
                                  # input -- there is one.

class OwnEvidenceForged(Exception):
    """Somebody built an OwnEvidence without going through own_evidence()."""

@dataclasses.dataclass(frozen=True)
class OwnEvidence:
    _token: dataclasses.InitVar[object]
    def __post_init__(self, _token: object) -> None:
        if _token is not _OWN_EVIDENCE_TOKEN:
            raise OwnEvidenceForged(...)

def own_evidence(record: PosteriorRecord) -> OwnEvidence:
    ...  # THE ONE PLACE the subtraction happens
```
The convention to establish: `PersonaRecord` (frozen dataclass) simply has **no field of a type
that could hold a name, handle, or individual-post reference** — the defence is "there is nowhere
to put it," not "we scan for it and reject it." Fields limited to aggregate categorical/numeric
attributes (age bracket, stated-interest category, aggregate engagement-rate bucket), each sourced
from `research/tagging.py`-style aggregate tagging, never from a per-account or per-post scrape.
`test_persona_schema_has_no_individual_identifying_field` should assert this by walking the
dataclass's field types, the same "prove absence, not filter presence" spirit as `OwnEvidence`'s
"the blended alpha/beta are ABSENT, not merely unused."

**NO ANALOG EXISTS** for a minimum-aggregate-count floor gating persona construction (D9, open) —
`research/tagging.py`'s `PATTERN_MIN_EXAMPLES`/`PATTERN_MIN_CREATORS` constants are the nearest
numeric-floor precedent in spirit only; this is a planner decision, not a file to copy from.

---

### `sandbox/calibration.py` — the calibration gate (criterion 6, D-53.3, REQ-033)

**Analog:** `learning/evidence.py`'s full construction-token pattern (same excerpt as above, reused
for a different type). Build `CalibrationEvidence` the same way: constructible **only** by a
function that joins sandbox verdicts against **matured** `post_scores` rows, with sandbox-only
numbers **absent from the object**, not merely unused — mirroring "the blended alpha/beta are
ABSENT" exactly.

**The null-invariant → named exception → fail-closed idiom**, confirmed as the uniform shape used
project-wide `[VERIFIED: config/settings.py:56-66, read this session]`:
```python
class InvariantNotSet(Exception):
    ...
class CorrelationCeilingNotConfigured(InvariantNotSet):
    ...
```
and the sibling hierarchy in the spend guard `[VERIFIED: db/spend_guard.py:88-196, read this
session — class names and `reason` attributes confirmed]`:
```python
class SpendCapExceeded(Exception): ...          # reason = "cap_exceeded"
class SpendCapNotConfigured(SpendCapExceeded): ...  # reason = "cap_not_configured"
class CreditBalanceRefusal(SpendCapExceeded): ...
class CreditFloorNotConfigured(CreditBalanceRefusal): ...  # reason = "credit_floor_not_configured"
```
Phase 8 needs two new keys/subclasses in `config/settings.py` following this exact shape: one
gating "personas may be tuned at all" (refuses until calibration evidence exists, D-53.3) and
possibly one for a calibration-error threshold — both shipped `null`/absent, both refusing via a
**named** subclass (never a bare `except Exception`), both logging under a `sandbox.*_refused`
category matching `spend.refused`'s naming.

---

### `db/migrations/018_sandbox_verdicts.sql` — provenance column + new table (criterion 4, REQ-033)

**Analog:** `db/migrations/014_learning_provenance.sql`

**Verified live** (confirms research's quote exactly) `[VERIFIED:
db/migrations/014_learning_provenance.sql:141-145, 156-160, read this session]`:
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
**Deviation to make deliberately:** unlike `evidence_source`'s `DEFAULT 'own'` (safe because it's
the direction `n_obs` can contradict), a sandbox verdict has no safe default direction — every row
IS synthetic. New table's provenance column: `provenance TEXT NOT NULL` (no `DEFAULT`), forcing
every writer to state `'sandbox'` explicitly; a forgetful writer gets a constraint violation, not a
silent mislabel. Copy the `CHECK`, drop the `DEFAULT`.

**Migration head confirmed this session:** `ls db/migrations` → highest is `017_autonomy_level.sql`.
Next free number is **018**.

**The three-way-agreement discipline** (constant vs. migration file text vs. live constraint,
because `apply_pending` never reruns an applied file) is the same file's own documented rationale —
copy the test shape, not shown again here since it is fully described in `08-RESEARCH.md` Pattern 2
and was independently confirmed present in the migration this session.

---

### `tests/test_sandbox_writer.py` — the AST scan (criterion 2, the phase's central artefact)

**Analog:** `tests/test_scorecard_writer.py` — **VERIFIED IN FULL THIS SESSION, both non-vacuity
tests are real, not merely described in research:**

- `test_the_scan_catches_a_real_write` (line 275) — parametrized over **7** evasion-shape source
  strings (plain literal, schema-qualified/quoted, multi-line triple-quoted, TRUNCATE, adjacent-
  literal Python-folded concatenation) `[VERIFIED: tests/test_scorecard_writer.py:255-286, read
  this session — 7 parametrize cases counted directly]`.
- `test_the_chokepoint_itself_would_be_flagged_if_it_were_scanned` (line 221) — asserts the
  chokepoint module (`learning/scorecards.py`) DOES trip Rule W, and that it writes **every** table
  in `GUARDED_TABLES`, not a subset `[VERIFIED: tests/test_scorecard_writer.py:221-252, read this
  session]`.

Both floors are real. **Confirming this is the single most load-bearing finding of this pattern
map**: copying the scan without them would exactly reproduce the defect this project just closed
(seven checks examining nothing).

The scan function itself `[VERIFIED: tests/test_scorecard_writer.py:1-65 docstring +
190-218, read this session]` — Rule W (regex over non-prose string constants) + Rule D (composed
SQL near a guarded-table mention) + prose exclusion (docstrings, `raise`/`assert` text) — matches
research's quoted excerpt exactly; `GUARDED_TABLES` and `CHOKEPOINT` are restated constants, not
imported from the scanned module, "so a scan that takes its forbidden-list FROM the thing it scans
can be disarmed by editing the thing it scans."

**Retargeting for Phase 8**, per REQ-033 clause 1 and the research's "four tables" section: widen
`GUARDED_TABLES` to `("post_scores", "agent_scorecards", "posteriors", "playbook")` plus a
name-based check on `strategy.cascade.activate_strategy`, AND add a **second scan direction**:
prove nothing outside `sandbox/` writes the new `sandbox_verdicts` table (REQ-007-style
single-writer for the new table itself) — two non-vacuity tests are needed, one per direction,
exactly per research's instruction.

**The stricter standard to apply:** `tests/test_playbook_writer.py`'s Rule R
(`[VERIFIED: tests/test_playbook_writer.py:673-702, 798, 969, read this session]`, comment: "the
next reader's instinct will be to 'simplify' Rule R back to" REQ-007's looser reads-are-free
standard, and the file argues against it) — Phase 8 must forbid **statistical reads**, not just
writes, of `posteriors`/`playbook` from the sandbox package, per REQ-006's stricter precedent
(existence/cardinality reads like `SELECT count(*)` remain legal).

---

## Shared Patterns

### Fail-closed null-invariant idiom
**Source:** `config/settings.py:56-66`, `db/spend_guard.py:88-196` (both VERIFIED this session)
**Apply to:** `sandbox/calibration.py`'s two new governance keys — named `InvariantNotSet` subclass
per key, `null` default, refusal logged under a `sandbox.*` category.

### Construction-token / field-absence pattern
**Source:** `learning/evidence.py:246-303` (VERIFIED this session)
**Apply to:** `sandbox/personas.py`'s `PersonaRecord` (field-absence for criterion 1) AND
`sandbox/calibration.py`'s `CalibrationEvidence` (construction-token for criterion 6/D-53.3).

### Two-rule AST scan (Rule W / Rule D) with mandatory non-vacuity floor
**Source:** `tests/test_scorecard_writer.py` (VERIFIED in full this session — both floor tests real)
**Apply to:** `tests/test_sandbox_writer.py`, retargeted per above, PLUS `tests/test_playbook_
writer.py`'s Rule R (statistical-read prohibition) for the `posteriors`/`playbook` half.

### Bounded LLM call + ledger-before-call
**Source:** `generation/qa_gates.py:660-695, 943-953`; `generation/copy.py:319-321` (VERIFIED this
session)
**Apply to:** every persona-judgment call in `sandbox/gates.py` — one bounded `run_structured_call`
per persona per post, ledger write immediately before, never a loop that re-imports `query`.

### Provenance column: CHECK, no default
**Source:** `db/migrations/014_learning_provenance.sql:141-160` (VERIFIED this session)
**Apply to:** `db/migrations/018_sandbox_verdicts.sql` — copy the `CHECK`, omit the `DEFAULT`.

## No Analog Found

| File / Concept | Role | Reason |
|---|---|---|
| `sandbox/personas.py` — persona construction from aggregate competitor data | model | No prior code builds a typed record FROM aggregate scraped/tagged data in this codebase; `research/tagging.py`'s aggregation exists but nothing downstream turns it into a persona-shaped record. Executor must establish the convention (frozen dataclass, field-absence defence, versioned). |
| `sandbox/personas.py` — minimum-aggregate-count floor before a persona may be built (D9) | validation | No existing gate answers "how much aggregate data is enough to trust a derived record" at this granularity; `PATTERN_MIN_EXAMPLES`/`PATTERN_MIN_CREATORS` in `research/tagging.py` is thematically close but numerically for a different purpose (pattern trust, not persona trust). Planner decision, not a copy target. |
| The simulation/ranking engine's REJECT vs. RANK aggregation rule (D3) | service | `qa_gates.py`'s `all_passed` (unanimous-pass-required) is one defensible precedent for REJECT; **no existing code in this repository aggregates N independent LLM-judge opinions into one rank.** Must be designed fresh. |
| The calibration job's typed reader for `post_scores` (Pitfall 3 / open question 3) | service | `learning/scorecards.py` is the single WRITER; there is no `learning/`-style single-ACCESSOR reader for `post_scores` today (unlike `playbook`/`posteriors`). If the planner does not treat building this reader as a prerequisite task, `sandbox/calibration.py` has nothing legal to read from. |

## Metadata

**Analog search scope:** `generation/qa_gates.py`, `generation/copy.py`, `learning/evidence.py`,
`learning/scorecards.py`, `learning/posteriors.py`, `config/settings.py`, `db/spend_guard.py`,
`db/migrations/014_learning_provenance.sql`, `tests/test_scorecard_writer.py`,
`tests/test_playbook_writer.py`, `agents/hypotheses.py`, `db/migrations/` directory listing.
**Files scanned/read directly this session:** 12 (all VERIFIED, none carried forward from research
without independent confirmation).
**Pattern extraction date:** 2026-09-08
