---
phase: 03-generation-pipeline
plan: 01
subsystem: generation
tags: [higgsfield, c2pa, pillow, imagehash, haiku, subprocess, provenance, qa-gates]

requires:
  - phase: 01-foundation
    provides: "config/settings.py fail-closed invariant readers, db/spend_guard.py, agents/options.py (dontAsk + max_budget_usd), orchestrator/agent_stage.py structured-output machinery, ops/secrets.py machine-scoped ACL helper"
  - phase: 02-publish-path
    provides: "publish/upload.py upload_asset(content_uuid, path) as the storage path this feeds; connectors/ports.py GenerationPort; connectors/tiktok_oauth.py _scrub/_fingerprint precedent; connectors/payload_builders.py builder-refuses precedent"
provides:
  - "generation/ package: the SOLE source of publishable media (D-50), proven end to end on live infrastructure"
  - "HiggsfieldCLI: GenerationPort over the vendored hf.exe with a finally-block credential watch, workspace preamble and live cost dry-run"
  - "build_generation_brief: REQ-025's single prompt constructor, structurally enforced by an AST tripwire"
  - "c2pa_embed: embed-last C2PA manifest with same-process read-back, ordering pinned in both directions"
  - "qa_gates: five cheapest-first verdicts into content_variants.qa_json, short-circuiting before any model spend"
  - "orchestrator.agent_stage.run_structured_call: the sanctioned second caller of the SDK query entrypoint"
  - "tests/fixtures/generation/: verbatim live CLI envelopes for plan 03-02's fake"
affects: [03-02, 03-03, 03-04, 03-05, 03-06, publish, learning-loop]

actuals:
  tokens: 43500
  tasks: 3
  commits: 3

tech-stack:
  added: [Pillow 12.3.0, imagehash 4.3.2, c2pa-python 0.37.8, "faster-whisper 1.2.1 (pinned, installed by 03-05)"]
  patterns:
    - "finally-block credential watch around every vendor-CLI invocation"
    - "embed-last provenance with same-process read-back verification"
    - "cheapest-first gate engine with short-circuit and skipped-is-not-passed semantics"
    - "live dry-run pricing, never a static cost table"
    - "ledger-before-platform-call ordering, asserted by observing the fake at call time"

key-files:
  created:
    - generation/higgsfield_cli.py
    - generation/briefs.py
    - generation/c2pa_embed.py
    - generation/qa_gates.py
    - generation/compositing.py
    - generation/pipeline.py
    - tests/test_generation_tracer.py
    - tests/test_c2pa_embed.py
    - tests/test_generation_brief.py
    - tests/test_no_text_render_bypass.py
    - tests/test_generation_cost_ledger.py
    - tests/fixtures/generation/
  modified:
    - requirements.txt
    - config/invariants.yaml
    - config/settings.py
    - orchestrator/agent_stage.py
    - tests/test_permission_discipline.py

key-decisions:
  - "The spec gate checks ASPECT + EDGE BOUNDS, not an exact dimension whitelist — the vendor normalizes dimensions (1536² at quality 1.5k, 2048² at 2k default) and the planned whitelist rejected the pipeline's own correct output on the first live run"
  - "qa_gates reaches the model through orchestrator.agent_stage.run_structured_call, not claude_agent_sdk.query — the existing 'query lives in exactly one module' tripwire was obeyed rather than widened"
  - "Vision gates judge a 1024px inspection copy; a full 2048² composite overran the Agent SDK's 1MB per-message transport bound"
  - "higgsfield_credit_usd_rate = 0.033 is the CONSERVATIVE bound and is recorded UNRATIFIED; raw credits are preserved in generation_jobs.request_json so 03-06 can recompute history under any ratified model"
  - "The credit→USD getter went in config/settings.py, not the plan's db/settings.py, which does not exist"

patterns-established:
  - "Credential watch: after-snapshot and comparison in `finally`, original exception chained — a crash in the rotation window is correlated with a nonzero exit, so a success-only watch is decorative exactly where it should earn its place"
  - "Envelope fixtures captured live and committed, with the live test re-recording any newly-observed non-terminal status"
  - "Conservative poll semantics: anything not in a KNOWN-terminal set is still-running, bounded by timeout — never invent a failure the API did not report"
  - "Mutation verification recorded per tripwire, including which tests stayed GREEN under the mutation"

requirements-completed: [REQ-025, REQ-009, REQ-002, REQ-018]

coverage:
  - id: D1
    description: "One real image travels the whole pipeline on live infrastructure: brief → hf.exe submit/poll → composite → five QA gates (real Haiku) → C2PA embed → upload → a selected content_variants row"
    requirement: REQ-018
    verification:
      - kind: e2e
        ref: "tests/test_generation_tracer.py::test_live_tracer_one_image_end_to_end (pytest -m slow)"
        status: pass
    human_judgment: false
  - id: D2
    description: "REQ-025: build_generation_brief refuses text-render instructions and is structurally the only prompt constructor"
    requirement: REQ-025
    verification:
      - kind: unit
        ref: "tests/test_generation_brief.py (56 tests, parametrized over the deny-list itself)"
        status: pass
      - kind: unit
        ref: "tests/test_no_text_render_bypass.py::test_submit_is_only_ever_called_with_a_brief_built_by_the_builder"
        status: pass
    human_judgment: false
  - id: D3
    description: "REQ-009: every generation submit writes a cost_ledger row BEFORE the platform call, priced from the live dry-run, as exact Decimal; an over-cap ledger refuses before any subprocess"
    requirement: REQ-009
    verification:
      - kind: integration
        ref: "tests/test_generation_cost_ledger.py::test_the_ledger_row_is_written_before_the_platform_call"
        status: pass
      - kind: integration
        ref: "tests/test_generation_cost_ledger.py::test_an_over_cap_ledger_refuses_before_any_platform_call"
        status: pass
    human_judgment: false
  - id: D4
    description: "REQ-002: C2PA manifest with compositeWithTrainedAlgorithmicMedia embedded on the FINAL bytes, read back in-process; ordering pinned in both directions"
    requirement: REQ-002
    verification:
      - kind: unit
        ref: "tests/test_c2pa_embed.py::test_composite_then_sign_survives + ::test_sign_then_composite_destroys_the_manifest"
        status: pass
    human_judgment: false
  - id: D5
    description: "The credential-rotation hazard is detected, logged and paged even when the wrapped CLI call raises"
    requirement: REQ-009
    verification:
      - kind: unit
        ref: "tests/test_generation_tracer.py::test_watch_detects_rotation_when_the_call_ALSO_RAISED + ::test_torn_file_after_a_FAILED_call_chains_the_original_error"
        status: pass
    human_judgment: false
  - id: D6
    description: "Verbatim live CLI envelopes on disk for plan 03-02's contract-grounded fake"
    verification:
      - kind: other
        ref: "tests/fixtures/generation/ — submit, poll(queued/in_progress/completed), cost, model get, workspace list"
        status: pass
    human_judgment: false
  - id: D7
    description: "A self-signed C2PA manifest is NOT platform-recognised AI disclosure — the [M] boundary is preserved in code, docstrings and tests"
    requirement: REQ-002
    verification: []
    human_judgment: true
    rationale: "Whether Meta or TikTok surface an AI label from an untrusted issuer cannot be tested from here. It requires a live post inspected by a human, and it is deliberately NOT claimed. D-49's caption route remains the disclosure control."

duration: 95min
completed: 2026-09-03
status: complete
---

# Phase 3 Plan 01: Generation tracer Summary

**One real image walked the entire generation pipeline on live infrastructure for 0.12 credits
($0.0040) and a few cents of Haiku — and doing it for real found four things the plan and the
research had wrong, each of which would have shipped as a bug.**

## Performance

- **Duration:** ~95 min
- **Tasks:** 3 of 3
- **Files created/modified:** 26 files, +4,453 lines
- **Suite:** 954 passing (baseline 892), 0 failing
- **Live spend:** 0.36 Higgsfield credits total across three live runs (one probe, two tracer runs),
  ~$0.012 at the configured conservative rate. Balance observed 913.95 → the tracer's own budget
  was 0.12 as planned; the extra two runs are itemised under Deviations.

## Accomplishments

- **The architecture is proven end to end, not argued.** `generate_variant` took a scene prompt
  through the REQ-025 gate, the live CLI, a Pillow composite, all five QA gates against real
  Haiku 4.5, a C2PA embed and an upload, and wrote a `content_variants` row with `is_selected`
  true, one `generation_jobs` row and three `cost_ledger` rows. 73 seconds.
- **The credential-rotation hazard — the phase's #1 measured risk — is detected even when the CLI
  call crashes.** The after-snapshot runs in a `finally`, and a mutation proved that the version
  03-RESEARCH actually specifies passes the easy test and misses both cases it exists for.
- **REQ-025 and REQ-009 are structural, not conventional.** Four mutations, four red suites,
  each recorded below with which tests stayed green.
- **The live CLI's real response envelopes are on disk** for plan 03-02's fake, including the
  submit shape that the research got wrong.

## Task Commits

1. **Task 1: Package legitimacy sign-off** — `93b5985` (chore)
2. **Task 2: End-to-end tracer** — `69f07ac` (feat, tracer)
3. **Task 3: REQ-025 / REQ-009 structural enforcement** — `d6e6c64` (test)

## What running it for real found

This is the part worth reading. Every item below was written the way the plan or the research
specified, and was wrong in a way that only running it could reveal.

### 1. The submit envelope is an array of bare id strings

`generate create --json` prints `["81d675ea-5997-4e5b-852c-e4565cc28f2c"]`. 03-RESEARCH Pattern 1
ends `return json.loads(result.stdout)  # contains the job id to persist`, which reads naturally as
a dict you index by key. `payload["id"]` raises `TypeError: list indices must be integers`;
`payload.get("id")` raises `AttributeError` on a `str`. Both were live possibilities. Captured
verbatim as `tests/fixtures/generation/submit_text2image_soul_v2.json`, which is precisely the
WINDOWS-#4 class of defect this plan's fixture requirement exists to close.

`generate get` returns an **object**, not an array. The two verbs are asymmetric and the adapter
does not smooth that over, because 03-02's fake needs the fact.

### 2. The vendor chooses the dimensions, and the plan's spec gate rejected our own output

Same job type, same `--aspect-ratio 1:1`: **1536×1536** at `--quality 1.5k`, **2048×2048** at the
2k default, with an echoed `quality` string ("720p", "1080p") matching neither value sent. The
plan specified "dimensions match an allowed spec table entry"; built literally, that gate failed
the tracer's own correct image on run 1 and short-circuited every downstream gate.

Changed to **aspect ratio + edge bounds**. An exact whitelist against a size we do not control is
a gate that fires for vendor-side reasons unrelated to publishability, and a gate that fires for
the wrong reason is one somebody eventually widens until it never fires at all. Aspect+bounds is
the property that actually decides publishability and still refuses what the whitelist was for:
800×600 is 4:3 and fails, a 640×640 thumbnail is 1:1 and fails the floor.

Silver lining, and a real signal: the failing run proved the **cost short-circuit works in
production**. Spec failed, and zero `llm` ledger rows were written — no model was ever called.

### 3. c2pa rewrites the assertion label on read-back

Written as `c2pa.actions`, it reads back as **`c2pa.actions.v2`** — the Rust core normalizes to the
versioned spec label. `03-TOOLING-PROBE.md` did not catch this because it indexed `assertions[0]`
positionally. An exact-match lookup found nothing and reported `digital_source_type: None`, which
looks like "the manifest is fine, the read is broken" and is neither. Now prefix-matched, which
also survives a future `.v3`.

### 4. A 1 MB image overruns the Agent SDK's transport

The vision gate died with `CLIJSONDecodeError: JSON message exceeded maximum buffer size of
1048576 bytes`. The SDK reads the image over a line-delimited JSON stdout stream, so a base64'd
megabyte is ~1.4 MB on the wire. Raising the bound would treat a transport limit as the problem;
gates now judge a **1024px inspection copy**, which is also cheaper per call. The honest cost — a
defect visible only at full resolution can pass — is written into the constant, not discovered
later.

### 5. `queued` is a real poll status and did not appear until the second live run

Which is the entire argument for the poll loop's conservative reading: anything not in a
KNOWN-terminal set counts as still-running, bounded by a timeout. Treating an unrecognised status
as terminal would invent a failure the API never reported. `failed` / `canceled` / `cancelled`
remain `[M]` — inferred from help text, never witnessed — and the fixtures README says so.

## Mutation verification

The plan requires mutation-verified tripwires. Each was watched failing. **What stayed green
matters as much as what went red:**

| # | Mutation | Result |
|---|---|---|
| A | Bypass `_refuse_text_render` | **47 failed** |
| B | Move the `cost_ledger` INSERT after `port.submit()` | **1 failed** — the ordering test. The eight presence-based assertions stayed **GREEN**, which is exactly why presence is not enough: a row written afterwards is there on every happy path and gone on the one where the credits were still spent. |
| C | Take the after-snapshot out of `finally` (RESEARCH Pattern 2 verbatim) | **2 failed** — and the success-path rotation test stayed **GREEN**. The research's version passes the easy test and misses both cases the watch exists for. |
| D | Hand `submit()` a dict literal | **1 failed** — the AST tripwire |

## Two existing guards fired, and were obeyed rather than widened

- `test_permission_discipline.py`'s **package-drift check** caught `generation/` missing from
  `PRODUCTION_PACKAGES`. Added in the same commit as the package — the third time that guard has
  forced exactly this, and the reason it exists.
- **"the SDK `query` entrypoint is used in exactly one place"** caught `qa_gates` importing
  `claude_agent_sdk.query`. The tempting fix was to add this file to the tripwire's allowed set,
  which converts a structural guarantee into a list people append to. Instead the second *caller*
  got a second *function* in the sanctioned module: `orchestrator.agent_stage.run_structured_call`,
  a bounded schema-constrained call that **raises** rather than dead-lettering — a QA gate must
  never mistake "the model never answered" for "fine".

## Deviations from Plan

### [Rule 3 - Blocking] The credit-rate getter went into `config/settings.py`

- **Found during:** Task 2
- **Issue:** The plan names `db/settings.py`. That module does not exist; the invariants reader is
  `config/settings.py`, which is what `db/spend_guard.py` already calls.
- **Fix:** Added `get_higgsfield_credit_usd_rate()` there, fail-closed in the existing
  `get_spend_cap` style. **Commit:** `69f07ac`

### [Rule 1 - Bug] The spec gate's exact-dimension whitelist rejected valid output

- **Found during:** Task 2, first live run. Full reasoning above.
- **Fix:** aspect + edge bounds. **Commit:** `69f07ac`

### [Rule 1 - Bug] `verify_manifest`'s exact label match found nothing

- **Found during:** Task 2, `test_c2pa_embed.py`. Full reasoning above.
- **Fix:** prefix match on `c2pa.actions`. **Commit:** `69f07ac`

### [Rule 3 - Blocking] Full-size images overran the Agent SDK transport

- **Found during:** Task 2, second live run. Full reasoning above.
- **Fix:** `inspection_copy()` at 1024px, computed once and shared by both model gates.
  **Commit:** `69f07ac`

### [Rule 2 - Critical] `qa_gates` had to route through the sanctioned SDK entrypoint

- **Found during:** Task 3, when `test_permission_discipline` went red.
- **Fix:** `run_structured_call` in `orchestrator/agent_stage.py`. **Commit:** `d6e6c64`

### [Rule 1 - Bug] The first bare-command tripwire flagged innocent lines

- **Found during:** Task 3. Scanning every string constant flagged `PROVIDER = "higgsfield"` and
  the `.config / "higgsfield"` path segment — the word used correctly.
- **Fix:** the check now inspects **argv position zero of subprocess launchers**. This is HANDOFF's
  standing lesson about never searching a region you did not delimit; the AST delimits it.
  **Commit:** `d6e6c64`

### Extra live spend: 0.24 credits beyond the planned 0.12

Three live `generate create` calls rather than one, ~$0.012 total at the configured rate:

1. **A probe create before writing the adapter.** Deliberate. The submit envelope had to be
   measured before the poll loop was written against a guess, and finding #1 above is what that
   bought.
2. **The tracer's own run** (the planned 0.12).
3. **One re-run** to capture the `queued` fixture after the first tracer run revealed the status
   existed.

Recorded rather than absorbed, because credits are real money and "roughly the budget" is how a
budget stops meaning anything.

## Authentication Gates

None. The Higgsfield CLI was already authenticated on the operator profile (the task's
precondition, verified at start: `credentials.json` and `config.json` both present), and no token
rotation occurred during any run — `workspace list`'s before/after fingerprints were identical, so
the rotation path was exercised by injection in tests rather than by luck in production.

## Open Question carried forward, verbatim

**The Higgsfield credit → USD rate is UNRATIFIED.** `config/invariants.yaml` now carries
`higgsfield_credit_usd_rate: 0.033`, derived as Ultra $99/month annual over the 3,000-credit base
tier. It is the **conservative** bound: higher tiers of the same subscription grant 6,000 and 9,000
credits for the same money, so the true marginal rate is at most this and usually less.
Overestimating makes the REQ-009 breaker trip **early**; underestimating makes it trip late, which
is the only direction that costs money.

Credits are a sunk subscription resource. Whether a generation's true marginal cost is this derived
USD figure, `$0`, or something needing its own ledger column is an operator governance call, and
**plan 03-06 puts it in front of the operator**. This plan implements only the reversible mechanism:
raw credits are preserved verbatim in `generation_jobs.request_json` under a `cost` key
(`{credits, rate_used, amount_usd, rate_ratified: false}`), so any USD figure is recomputable from
history without re-running a single generation. `test_raw_credits_survive_verbatim_so_the_rate_stays_reversible`
asserts `rate_ratified is False`, so the flag cannot silently flip.

**Do not present this rate as settled.**

## The C2PA boundary, stated so nothing downstream launders it

Two things hide behind the word "valid", and the probe's §5 separated them:

- **Provenance is embedded and internally verifiable — `[V]`, measured.**
  `get_validation_state()` returns `Valid`: the signature verifies against the chain embedded
  beside it.
- **A platform reads it and shows an AI label — `[M]`, UNTESTED.** Our chain is self-signed and
  our signer is not on the C2PA trust list. Whether Meta or TikTok surface anything from an
  untrusted issuer is unverified.

`verify_manifest` returns an explicit `platform_recognised_disclosure: None` key so a caller cannot
read `validation_state == "Valid"` as a disclosure guarantee, the module docstring says it, and the
live tracer asserts it. **D-49's caption route remains the disclosure control.**

## Known Stubs

| Stub | File | Reason / resolving plan |
|---|---|---|
| Video branch of the spec gate raises `ToolUnavailable` | `generation/qa_gates.py` | ffprobe is not installed. **Plan 03-05** installs it and implements the branch. This is deliberately a raise, not a skip: a video silently passing an image spec check is a gate that reports green while checking nothing, which is worse than no gate because it is believed. |
| `run_gates` bills a fixed `llm_cost_usd` per model call rather than metering | `generation/qa_gates.py` | The SDK reports cost per query, but a gate that failed to produce output still consumed tokens, and a ledger that under-records on the failure path makes the breaker trip late. Conservative fixed figure now; **plan 03-06**'s cost review meters it. |
| Single hardcoded composite layout | `generation/compositing.py` | The layout system is **plan 03-04**. Building half of it here would build it twice; what this plan pins is the contract (background + brand kit → composited path) so 03-04 replaces the body without touching the pipeline. |
| Bounded sleep poll loop rather than stage-tick resume | `generation/pipeline.py` | The REQ-014 property lives in the `generation_jobs` row, which holds the job id from the moment of submit — a crash loses the wait, not the job. Nothing calls `generate create --wait`, which would leave nothing to resume from. Stage-tick resume is **plan 03-06**. |

None of these prevent this plan's goal. The tracer is genuinely end to end.

## Threat Flags

None. No new network endpoint, auth path or trust-boundary schema change beyond the three
boundaries the plan's threat model already registered (hf.exe subprocess, the result-URL download,
the Anthropic API). Mitigations for T-03-01 through T-03-05 and T-03-SC are all implemented and
test-covered.

## Self-Check: PASSED

All 26 files verified present on disk; all three commit hashes verified in `git log`. Full non-slow
suite re-run after the final commit: **954 passed, 0 failed**. The slow tracer passed live twice.
