# Phase 8 — the sandbox's per-post cost

**Status: NOT MEASURED. `08-RESEARCH.md`'s Assumption A1 keeps its `[ASSUMED]` tag.**

Written 2026-09-08 by Plan 08-05, which was instructed to retire that tag with a real figure.
It could not, and this file says so plainly rather than leaving a number that looks measured.

---

## The figure today, and exactly what kind of figure it is

| Quantity | Value | Tier |
|---|---|---|
| Per-persona call | `SANDBOX_LLM_COST_USD = "0.0020"` | **`[ASSUMED]`** — extrapolated from `generation/qa_gates.py`'s measured Haiku figures |
| Panel size (`default_panel()`, observed) | **15** personas | `[V]` — measured, `build_personas(fixture_cohort())` |
| Per-post total | **$0.030** | **`[ASSUMED]`** — an extrapolation multiplied by a real count, which is still an extrapolation |

D-62's instruction is unchanged and still outstanding: *"Measure the real figure on the first run
and record it; do not carry the estimate forward as though it were measured."*

## Why it was not measured

`tests/test_sandbox_cost_ledger.py::test_the_real_per_post_cost_at_fifteen_personas` exists, runs
the real 15-persona panel against `orchestrator.agent_stage.run_structured_call` for real, and
**SKIPPED** in this environment with the reason:

> `SANDBOX_COST_MEASUREMENT` is not set. This test makes fifteen REAL Haiku 4.5 calls and spends
> real money (REQ-009), and a credential-less call in this environment was measured HANGING rather
> than failing, so it is opt-in rather than credential-detected.

Two facts behind that, both **measured in this session, not assumed**:

1. **No model credential is present.** Neither `ANTHROPIC_API_KEY` nor `CLAUDE_CODE_OAUTH_TOKEN` is
   set in this environment.
2. **A credential-less call HANGS; it does not fail.** Twice during this plan's execution, a
   `generate_variant` run that reached the sandbox's live judge spawned a `claude.exe` child and
   wedged indefinitely — no error, no timeout, no output — until the process was killed. This is
   why the live test is gated on an explicit opt-in rather than on credential detection alone: a
   credential check protects against a *fast failure*, and this failure is not fast. It is also
   marked `slow`, alongside the Phase 3 tracer.

## What WAS built, and why it matters more than the number

Until this plan the measurement was **impossible in principle**, not merely unperformed. Every
sandbox `cost_ledger` row was written at the constant `SANDBOX_LLM_COST_USD` and nothing ever
revised it — so a live "measurement" run would have summed the constant and reported the
`[ASSUMED]` figure back as a measured one. That is exactly the laundering CLAUDE.md names as this
project's most likely death, and it is not hypothetical: **04-VERIFICATION measured
`research/tagging.py` ledgering $0.0050 for a call the SDK refused at $0.10**, leaving REQ-009's
rolling-sum breaker reading a number 20x too small.

`sandbox/gates.py` now uses `strategy/__init__.py`'s reserve-then-reconcile shape:

- `_record_llm_cost` writes the row **before** the call (WR-05) at the assumed ceiling and returns a
  `LedgerReservation`.
- `_cost_sink` replaces that estimate with `ResultMessage.total_cost_usd` the moment the SDK
  reports, from inside the call — so a call that reports a cost and *then* fails (a budget refusal)
  still leaves its measurement on the row.
- A reported `None` updates **nothing**. The reservation stands at its ceiling, because "no
  measurement was available" and "the call cost nothing" are different facts and only one is safe
  to sum. `SandboxRun.unmeasured_calls` counts them.

Four tests prove the mechanism without spending anything, and all four were **observed RED** against
the reconciliation removed from `sandbox/gates.py` on disk.

## How the operator retires the `[ASSUMED]` tag

One command, on a machine with a model credential:

```
set SANDBOX_COST_MEASUREMENT=1
python -m pytest -q -s -m slow tests/test_sandbox_cost_ledger.py
```

It judges **one** fixture variant, **once**, with the real 15-persona panel — bounded by
`SANDBOX_MAX_BUDGET_USD` per call, no retry loop, not a production cadence. It prints:

```
MEASURED sandbox panel cost: personas=N total_usd=... unmeasured_calls=... assumed_total_usd=...
```

Record `total_usd` in the table at the top of this file, replace `SANDBOX_LLM_COST_USD` with
`total_usd / personas`, and change the tier column to `[V]`. **If `unmeasured_calls` is not 0, say
so beside the figure** — a partial sum reported as a total is the same defect in a smaller costume.

## What must NOT happen to this file

Do not fill the table from a vendor price list, a token estimate, or a reasonable-looking guess.
`[ASSUMED]` here is a true statement about the state of the world. A plausible number in its place
would be a false one, and every downstream cost model would inherit it as fact — including
REQ-009's cap, which is the control standing between this system and an unattended spend.
