# Phase 8 — CONTEXT

**Captured 2026-09-08.** Two decisions from the operator, taken against `08-RESEARCH.md`'s findings.
Seven further decisions the research surfaced are defaulted here and marked `[DEFAULTED]` so they
can be overruled cheaply. D-53's three decisions from the ROADMAP are LOCKED and are not reopened.

---

## D-61 — The sandbox is ADVISORY. It never blocks a publish.

**Operator, 2026-09-08.** The sandbox scores, ranks, writes its verdict, and surfaces concerns on
the approval queue. **It never stops a post.** The operator decides.

**Why.** The ROADMAP states plainly that LLM-simulated audience response is `[M]` at best as a
predictor — simulated respondents show low variance, reproduce training-data stereotypes, and shift
with prompt framing. Criterion 5 requires reporting predictive validity as UNKNOWN until real KPIs
exist. Giving an unvalidated signal veto power over content on a live brand page inverts that
honesty: you would never see the posts it killed, so the error would be invisible and uncorrectable.

**⚠ THIS AMENDS CRITERION 2, AND THE AMENDMENT IS RECORDED RATHER THAN ABSORBED.** The ROADMAP's
criterion 2 reads *"The sandbox can REJECT a post and can RANK a set"*, and D-53.1 says the sandbox
*"may reject content"*. Under D-61 the sandbox still **produces a `reject` verdict** — persisted,
surfaced, and available for correlation — but that verdict **does not gate the publish path**.

Read precisely: *"can reject"* is now *"can return a rejecting verdict"*, not *"can prevent a
publish"*. That is a genuine narrowing of the phase's stated scope. **Criterion 2's second half —
no code path from sandbox output to `post_scores` / `posteriors` / `playbook` / strategy activation
— is UNCHANGED and remains the harder, more important half.** The verification must judge criterion
2 against this amended reading and say so, not quietly score the original text as met.

**Nothing is lost for calibration.** Verdicts are written before publish (criterion 3) whether or
not they block, so correlation data accumulates from day one either way. What D-61 removes is
authority, not measurement.

## D-62 — 15–20 personas per post

**Operator, 2026-09-08**, choosing the larger panel over a 5–7 default at roughly 3× per-post LLM
spend.

**Why it is coherent with D-61, which is how it should be read.** Cost was the reason to prefer a
small panel and the low-variance finding was the reason to doubt a large one — but both objections
assumed the sandbox had authority. Under D-61 it has none, so the larger panel buys **more
calibration signal per post** for criterion 3's eventual correlation rather than more veto power.
The operator is buying more measurement OF the sandbox, not more influence FOR it.

**Cost is still real and still capped.** Every persona call writes to `cost_ledger` tagged by asset
and agent role (REQ-009), and the €500/mo per-asset cap in
`config/assets/ginrummysuper.yaml` binds it like everything else. Model assignment is **Haiku 4.5**
per CLAUDE.md — classification and simulated response. **Per-post cost figures in `08-RESEARCH.md`
are `[ASSUMED]`, extrapolated from `qa_gates.py`'s measured Haiku costs; no persona call has ever
been made in this codebase.** Measure the real figure on the first run and record it; do not carry
the estimate forward as though it were measured.

**Bounded calls, never deliberation.** CLAUDE.md's cost rule for stages 3–5 is binding: this runs
per post, so it must be a deterministic workflow calling specialists as bounded functions. Fifteen
to twenty personas make that rule *more* load-bearing, not less — an open-ended agent loop per
persona per post is how cost scales with volume × 20.

---

## Defaulted — overrule cheaply

- **`[DEFAULTED]` REQ-033 written.** Phase 8 had no requirement ID; the ROADMAP promised "a new
  provenance requirement" that was never written. REQ-033 is now in `REQUIREMENTS.md`: synthetic
  signal is structurally distinguishable from measured evidence and can never become evidence.
- **`[DEFAULTED]` A dedicated verdict table, not a JSONB column.** AST-scannability is the reason —
  criterion 2's scan needs a named table to guard, and a JSONB blob inside an existing row is
  exactly the shape Rule W is structurally blind to.
- **`[DEFAULTED]` The sandbox is a PARALLEL stage, not a sixth QA gate.** REQ-018 names a **closed
  five-gate set**; adding a sixth would silently redefine a requirement. It follows
  `qa_gates.py`'s `GATE_ORDER` / `GateResult` / short-circuit *shape* without joining the set.
- **`[DEFAULTED]` "No identifiable individual attribute" (criterion 1) is enforced by TYPE SHAPE**,
  not a runtime filter — the persona record simply has no field an individual attribute could
  occupy, following `OwnEvidence`'s field-absence pattern. A runtime filter is a blocklist, and this
  project has already learned twice what blocklists miss.
- **`[DEFAULTED]` Persona tuning is fail-closed via a null governance key**, matching every other
  tunable here. With no real KPIs, every tuning attempt refuses (D-53.3), and the refusal is by name.
- **`[DEFAULTED]` Verdicts persist BEFORE publish** — criterion 3 is explicit that a prediction
  written after the fact is worthless. This ordering is a correctness property, not a convenience.
- **`[DEFAULTED]` Built and tested against FIXTURES.** Production holds zero generation jobs and
  zero machine-generated posts, and Phase 3 is `gaps_found` 3/5. Phase 6 proved its entire mechanism
  on constructed rows with no production data; this phase does the same. Do not plan around a live
  Phase 3 publish.

## Open, deliberately unanswered

- **What calibration error makes the sandbox worth keeping?** Left `null` per this project's
  null-invariant discipline. Answering it before any real KPI exists would be inventing a threshold
  to clear.
- **Does `post_scores` need a dedicated single-ACCESSOR reader** before the calibration job can read
  matured KPIs? None exists today, unlike `playbook` and `posteriors`. Planner decides.

## Out of scope

- Anything requiring real KPIs: the tuning half (D-53.3), and any statement about predictive
  validity beyond UNKNOWN (criterion 5).
- The operator deliverables still outstanding (brand spec, Singular links) — they gate Phase 3.
