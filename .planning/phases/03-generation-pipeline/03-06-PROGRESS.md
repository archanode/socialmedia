---
phase: 03-generation-pipeline
plan: 06
status: in_progress
completed_tasks: [1]
partial_tasks: [2]
not_started_tasks: [3]
blocked_on:
  - what: "The real brand kit for ginrummysuper"
    where: "config/assets/brand/ginrummysuper/"
    missing: [body_font, headline_font, logo, palette]
    who: operator
  - what: "Two live Instagram posts (ROADMAP criteria 1 and 5)"
    who: operator
    why: "Irreversible, outward-facing, to an account with 1,885 followers; needs the real kit AND explicit approval"
last_updated: 2026-09-03
---

# Phase 3 Plan 06 — PROGRESS, not a summary

**This plan is NOT complete and must not be recorded as complete.** Task 1 is
built and committed. Task 2's `submit_variant` half is built and committed; its
brand-kit half is blocked on an operator delivery. Task 3 has not been started
and is gated twice over.

## What is done

| Commit | What |
|---|---|
| `fd3118f` | the spend guard reconciles against the LIVE vendor balance |
| `5945bf3` | generation is a crash-resumable, spend-guarded pipeline stage (Task 1) |
| `e827615` | `submit_variant` — the variant-aware publish entry point (Task 2, first half) |

**Suite: 1,432 passing non-slow, 46 deselected slow, 0 failing** (baseline 1,368 — **+64**).
**Credits spent: zero.** Nothing here generates; the port is a fake returning a
locally synthesized PNG, and the live-balance reader is injected in every test.

### The spend-guard change this plan owns (REQ-009's shared-pool half)

The gap, restated once so it is not re-derived later: `cost_ledger` records every
credit *this system* spends. The Higgsfield pool is shared with the operator's
manual Studio use — measured 2026-09-03, ~219 credits (about 19% of the monthly
allowance) moved in one ordinary day with no ledger row. A guard summing its own
ledger against a cap therefore authorises a generation stage against an already
drained pool; REQ-009's graceful refusal never fires and the run dies mid-cycle
on a hard vendor error instead.

- `higgsfield_cli.credit_balance()` reads the live balance from `workspace list`,
  from the workspace `generate` will actually bill (config.json's id first, the
  listing's `is_selected` second, a lone workspace third, otherwise refuse).
- `spend_guard.check_credit_floor()` refuses in three distinguishable ways —
  floor unset, balance unreadable, balance at or below the floor — each a
  **subclass of `SpendCapExceeded`**, so `orchestrator/state_machine.py`'s
  existing handler pages and leaves the run resumable without being edited.
- **An unreadable balance refuses.** That inversion is the entire point: "we
  could not ask the vendor" must never become "plenty of credits".
- A permitted launch logs `spend.reconciled` carrying the live balance *beside*
  the ledger sum. Their divergence is the shared-pool drift, and it cannot be
  reconstructed afterwards because nothing records manual use.

### Task 1 — the generation stage

`orchestrator/stages/generation_stage.py`, registered as pipeline type
`generation` with the single stage `generate`.

The failure it is built against is not a crash but a plausible success:
re-entering `generate_variant` after a kill created a second variant, a second
`generation_jobs` row and a second **paid** generation, and every row afterwards
looked correct. So the submit **counter**, not the artifact, is the load-bearing
assertion in half the new tests.

- `provider_job_id` is committed in the same statement that records the submit
  response; `variant_context` (headline, caption, shot list, layout, vendor
  params) is committed on the variant's first job row — a resume needs more than
  a handle, and regenerating the brief would publish different words than the
  ones the gates judged.
- `wait=False` polls once and raises `GenerationPending`, which is deliberately
  **not** a `GenerationFailed` subclass and is re-raised before the failure
  handler, so a render outlasting a tick never writes `failed` or an `error`.
- Resume runs **before** submit. Starting new work while an unexamined in-flight
  job sits there risks tripping the cap and never collecting bytes already paid
  for.
- A gate failure is an **outcome**: `dead_letter` carrying `qa_json`,
  `is_selected` false, the item marked so no later tick regenerates it, and the
  stage completes. Regenerating a refused item is a credit loop wearing a
  retry's costume.
- The scheduler trigger is registered only when `generation_trigger_enabled` is
  true in `invariants.yaml`, which ships **false** (T-03-22). Absent reads as
  off.

### Task 2 — `submit_variant`

Four structural refusals (T-03-21), all **before** `approve_and_begin` so the
operator is never paged to authorise a post that cannot happen: no selected
variant / no bytes / no caption; missing gate verdicts; a failed or **skipped**
gate, or a failed caption verdict; and no `generation_jobs` lineage on *this*
variant (D-50). `qa_gates.all_passed` is checked last as the single authority,
so the enumerated reasons can go stale without opening a hole.

Everything downstream is untouched. Phase 3 feeds the publish path; it does not
modify it.

## What is NOT done, and why

### The real brand kit — operator delivery

Measured just now, not assumed:

```
load_brand_kit('ginrummysuper')
  -> BrandKitIncomplete: missing ['body_font', 'headline_font', 'logo', 'palette']
     under config\assets\brand\ginrummysuper
```

That directory does not exist. **The list above IS the delivery request** — it is
generated by the loader from what the loader looks for, so it cannot drift from
the code. Expected filenames are in the exception message.

Nothing here was faked, downloaded, generated or substituted. 03-04 built
`BrandKitIncomplete` to refuse precisely so an off-brand render cannot succeed
quietly; routing around it with a placeholder logo or a free font stand-in would
defeat the control that plan exists to provide, and the resulting post would be
wrong in a way only a human holding the style guide would catch — after
publication.

`submit_variant` itself needs no brand kit, which is why it was separable and is
built in full. The brand-kit tests continue to run against
`tests/fixtures/generation/brandkit/` (verified loading: logo.png,
fonts/headline.otf, fonts/body.otf, a four-colour palette).

### Task 3 — the two live posts. NOT STARTED.

Gated twice: on the real brand kit above, and on explicit operator approval. It
publishes two irreversible posts to a live Instagram account with 1,885
followers. It was not begun, not partially begun, and no live generation credit
was spent.

## Open operator decisions — surfaced, deliberately not settled

Three, and none of them is an executor's call.

1. **`higgsfield_credit_usd_rate: 0.033` is still UNRATIFIED.** Carried forward
   verbatim from 03-01 and untouched here. It is the conservative bound (Ultra
   $99/mo annual over the 3,000-credit base tier; higher tiers grant 6,000 and
   9,000 for the same money, so the true marginal rate is at most this).
   Overestimating trips the breaker early; underestimating trips it late, which
   is the only direction that costs money. Credits are a sunk subscription
   resource, so whether the true marginal cost is this figure, `$0`, or something
   needing its own ledger column is governance. **The mechanism is reversible by
   construction**: raw credits are preserved verbatim in
   `generation_jobs.request_json.cost` with `rate_ratified: false`, so any USD
   figure is recomputable from history without re-running a generation, and a
   test asserts that flag cannot silently flip.

2. **`higgsfield_credit_reserve_floor` is NEW and ships `null` — fail-closed.**
   This is the credit balance below which no generation stage may launch: the
   headroom deliberately left for the operator's own hand use. It is not an
   engineering number, so the file does not invent one, and until it is set every
   generation stage launch refuses. That blocks nothing today (the trigger is
   off; Task 3 is operator-gated anyway) and it forces the decision at the moment
   it first matters. Two framings, both written into `invariants.yaml`, neither
   chosen:
   - a **per-asset** reserve, matching the €500/mo per-asset cap framing; or
   - a **portfolio** reserve, matching how Higgsfield actually meters — the pool
     is not divided by asset.

   The second matches how the vendor bills; the first matches how this system
   attributes. They are different controls.

3. **Per-asset €500/mo cap vs a portfolio guard** (03-RESEARCH Open Question 2)
   is unchanged and unanswered. It is the same shape as (2) and should probably
   be decided together with it.

## Carried forward from earlier plans, still true

- **REQ-018 stays Partial.** 03-05's reason is unchanged and was not earned down
  here: the four non-spec gates run on video but judge ONE frame, so a cut clean
  at 0:01 with luck iconography at 0:12 passes safety. Multi-frame sampling
  multiplies model calls by the sample count — an operator cost decision.
- **A self-signed C2PA manifest reading `Valid` is not platform-recognised AI
  disclosure** (`[M]`, untested). D-49's caption route remains the control, and
  `submit_variant` refuses a variant with an empty caption for exactly that
  reason.
- **`faster-whisper` must not come back.** It segfaults on this machine (exit
  139, ctranslate2 4.8.2); a segfault is not an exception, so a `try/except`
  fallback would be false.

## Known stubs introduced here

| Stub | File | Reason / resolving work |
|---|---|---|
| `brief_for` has no production default, so an unattended tick starts nothing | `orchestrator/stages/generation_stage.py` | Deliberate, not deferred work. What a post is ABOUT is Stage 3's output (Phase 5's calendar). A default would be this stage inventing creative direction — deriving a scene prompt from whatever prose is nearest — which is invisible once published. A tick with no brief source resumes what is in flight (free and correct) and starts nothing |
| `run_gates` still bills a fixed `llm_cost_usd` per model call | `generation/qa_gates.py` | Inherited from 03-01, untouched. The metering review was scheduled for this plan's Task 3, which is not started |
| `generate_variant` still does not call `generate_voiceover` itself | `generation/pipeline.py` | Inherited from 03-05. Callers pass the `audio_source`/`audio_path` pair today |

## Mutation verification

Every tripwire added here was watched failing.

| Mutation | Result |
|---|---|
| `balance <= floor` -> `balance < floor` | **1 red** — the boundary test |
| Unreachable vendor returns a large default instead of refusing | **1 red** |
| `credits or 0` in the balance parser | **2 red** |
| Resume re-submits (ignore the persisted handle) | **4 red** |
| In-flight items not excluded from the submit pass | **2 red** |
| Stage skips the live-balance reconciliation | **3 red** |
| A gate failure crashes the stage instead of dead-lettering | **1 red** |
| D-50 lineage unchecked | **3 red** — the hand-written case stayed green, and correctly: it is caught by the missing-verdicts check first |
| A skipped gate counts as passed | **1 red**, and it failed on the gate NAME rather than the refusal — `all_passed` still caught it, which is the layered defence working as documented |
| `submit_variant` inserts its own variant, `run_submit` style | **1 red** |

The replay-record coverage check is derived from `inspect.signature` rather than
typed out, and has a test of its own that feeds it a dropped field.

## What a later session must do to close this plan

1. Operator delivers `config/assets/brand/ginrummysuper/` — logo lockups, a
   `brand.yaml` palette, and the licensed headline and body fonts **with their
   licence file**. Re-run `tests/test_brand_kit.py` against the real kit.
2. Operator sets `higgsfield_credit_reserve_floor` in `config/invariants.yaml`
   and rules on the credit rate and the per-asset-vs-portfolio cap.
3. Task 3: the two live posts, with the pre-flight-the-irreversible habit from
   02-07 — read-only payload verification before the real call — and
   `verify_manifest` re-run on bytes re-downloaded from the public storage URL
   for both artifacts.
