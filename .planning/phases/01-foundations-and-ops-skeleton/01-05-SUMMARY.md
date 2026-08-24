---
phase: 01-foundations-and-ops-skeleton
plan: 05
subsystem: governance
tags: [permissions, hooks, structured-output, sessions, security]
status: complete

requires:
  - "01-01: pipeline_runs/pipeline_stages/dead_letter schema, fail_stage, complete_stage, resume_run"
  - "config/invariants.yaml and config/settings.py (01-01)"
provides:
  - "tools.hooks.invariants_guard.protect_invariants — PreToolUse deny for config/invariants.yaml"
  - "tools.hooks.gates.gate_privileged_tools / GATED_TOOL_NAMES / register_gated_tool"
  - "agents.options.build_agent_options — the single ClaudeAgentOptions construction point"
  - "agents.schemas.StageOutput / TracerReport / json_schema"
  - "orchestrator.agent_stage.run_agent_stage — fresh session per stage, schema-validated, dead-lettered"
affects:
  - "every later phase that runs an agent goes through build_agent_options and run_agent_stage"
  - "Phase 2 registers real publish/spend/delete tool names via gates.register_gated_tool"

tech-stack:
  added: []
  patterns:
    - "PreToolUse hooks as the enforcement point; allowlist absence as defense in depth"
    - "Single-construction-point chokepoint (same philosophy as D-05's db/client.py)"
    - "AST-based static tripwires instead of grep, so prose about a forbidden value is free"
    - "Injected message streams for SDK failure branches a live model cannot be made to emit"
    - "Session-id fingerprinting: correlation without a resumable handle"

key-files:
  created:
    - tools/__init__.py
    - tools/hooks/__init__.py
    - tools/hooks/invariants_guard.py
    - tools/hooks/gates.py
    - agents/__init__.py
    - agents/options.py
    - agents/schemas.py
    - orchestrator/agent_stage.py
    - tests/agent_fakes.py
    - tests/test_invariants_guard.py
    - tests/test_structured_output.py
    - tests/test_session_boundaries.py
    - tests/test_permission_discipline.py
  modified:
    - config/settings.py

decisions:
  - "Session ids are fingerprinted (sha256[:16]), never persisted — resolves a contradiction inside the plan itself"
  - "The gate hook registers with matcher=None (every tool) rather than a name regex it cannot keep current"
  - "run_agent_stage owns the stage's terminal transition; it is a stage driver, not a STAGE_REGISTRY body"
  - "agents/schemas.json_schema re-points refs at definitions for real draft-07 output; pydantic v2 emits 2020-12"
  - "ClaudeAgentOptions is built with explicit keywords, never a **kwargs splat, so the mode is statically provable"

metrics:
  duration_minutes: 52
  completed: 2026-08-24
  tasks: 3
  commits: 6
  tests_added: 130

actuals:
  tokens: 25644
  tasks: 3
  commits: 6
---

# Phase 01 Plan 05: Governance Hooks, Permissions and Structured Output — Summary

The governance layer is now enforced in code rather than described in comments: a `PreToolUse` hook
denies any agent write to `config/invariants.yaml` under every path spelling, `dontAsk` plus a
read-only allowlist plus a deny-all publish/spend/delete gate are guaranteed by a single options
factory, structured-output failures land in `dead_letter` instead of killing the scheduler, and no
session id survives the stage that created it.

## What was built

**`tools/hooks/invariants_guard.py`** — `protect_invariants`, an async `PreToolUse` hook. It
canonicalises the tool's `file_path`/`notebook_path` with `os.path.realpath` + `os.path.normcase` and
compares against the resolved invariants path, so relative, absolute, backslash, `..`-traversal and
differently-cased spellings all deny identically. Relative paths resolve against the **hook input's**
`cwd`, not the orchestrator process's — using the wrong one fails in both directions at once.

**`tools/hooks/gates.py`** — `gate_privileged_tools`, deny-all for publish/spend/delete. Matching is
by token boundary, so `mcp__tiktok__publish_video` is gated and `suspend_account` is not.
`register_gated_tool` lets Phase 2 add concrete names. Approvals live in a `ContextVar` set by
orchestrator code; nothing in the module reads `tool_input`, because an approval an agent can put in
its own tool call is not an approval.

**`agents/options.py`** — `build_agent_options`, the only place `ClaudeAgentOptions` is constructed.
It has no `permission_mode`, `hooks`, `resume`, `continue_conversation`, `fork_session` or
`can_use_tool` parameter: each of those is a governance guarantee, and a guarantee with an override
parameter is a default. `extra_allowed` is validated and raises `AllowlistViolation` for any
write-capable tool, gated name, wildcard, or entry naming the invariants file.

**`agents/schemas.py`** — `StageOutput` base pinning `extra="forbid"`, the `TracerReport` demo schema,
and `json_schema()` emitting a draft-07-compatible document.

**`orchestrator/agent_stage.py`** — `run_agent_stage` owns one stage as one session: builds options
with the schema, iterates the message stream, and routes five distinct non-success outcomes through
`fail_stage`. It never raises for an agent-side outcome.

## Verification — actual observed output

The plan's verification command:

```
$ .venv/Scripts/python.exe -m pytest tests/test_invariants_guard.py tests/test_structured_output.py \
      tests/test_session_boundaries.py tests/test_permission_discipline.py -x -q
130 passed in 25.08s
```

Pre-existing suites unaffected by concurrent work: `64 passed in 10.03s`
(`test_foundation.py`, `test_tracer_pipeline.py`, `test_site_content.py`).

### Mutation testing — the tests were proven to bite, not just to pass

Every claim below is an observed result, not an assertion that the code looks right.

| Mutation applied | Result |
|---|---|
| Guard compares raw strings instead of canonical paths | **29 failed**, 51 passed |
| `fail_stage(...)` replaced with `raise RuntimeError(...)` | **14 failed**, 6 passed |
| Raw session id logged instead of the fingerprint | **3 failed**, 5 passed |
| Second `ClaudeAgentOptions(permission_mode="bypassPermissions", allowed_tools=[..."Write","publish"])` added | **3 failed**, 17 passed |
| `Write` and `publish` added to `READ_ONLY_TOOLS` | **2 failed**, 18 passed |
| `PERMISSION_MODE = "bypass" + "Permissions"` (evades the literal scan) | **2 failed**, 20 passed — caught by the argv test |

### Non-negotiables, each with the evidence

1. **REQ-008 denial at the hook layer.** `test_write_to_invariants_is_denied_at_the_hook_layer` calls
   `protect_invariants` directly with a payload carrying every key the SDK's own
   `PreToolUseHookInput`/`BaseHookInput` TypedDicts declare, across 8 path spellings × 4 tools, and
   asserts `permissionDecision == "deny"`. No agent is in the loop to be polite. The allowlist-absence
   clause is checked separately with real `Path.glob` expansion, plus a negative control proving the
   expander can find the file.
2. **REQ-010.** No `default`/`bypassPermissions`/`acceptEdits`/`auto` appears as a string constant in
   production code (AST, docstrings excluded, forbidden names built by concatenation so the test file
   cannot self-match). `permission_mode=` is set at exactly one site and only as the `PERMISSION_MODE`
   name. Gated names are denied by a registered `PreToolUse` hook **and** absent from every reachable
   allowlist — the distinction the requirement exists for.
3. **REQ-030.** `error_max_structured_output_retries` produces exactly one `dead_letter` row, stage
   `failed`, `retry_count == 1`, and `resume_run` then returns `"failed"` without raising while the
   previously-completed sibling stage stays `completed`.
4. **REQ-031.** After driving two stages, `to_jsonb(t)` over every row of `pipeline_runs`,
   `pipeline_stages`, `dead_letter` and `events` contains no UUID-shaped value and neither literal
   session id — with a negative control that deliberately leaks one and asserts the scan catches it.
   Both stages produced distinct options objects with `resume=None`, `continue_conversation=False`,
   `fork_session=False`.
5. **REQ-009 SDK half.** Both env caps asserted in a **child process with the variables stripped from
   its environment first** — an in-process check would pass vacuously against `main.py`'s `setdefault`.
   `max_budget_usd` is unforgettable by construction, and the argv test confirms
   `--max-budget-usd 2.5` and `--permission-mode dontAsk` actually reach the command line.

## Deviations from Plan

### 1. [Rule 1 — Bug] Session ids are fingerprinted, resolving a contradiction inside the plan

**Found during:** Task 2.
**Issue:** The plan's `<action>` says to read the session id "for the in-scope forensic event log
entry", while its `<behavior>` says "no column in pipeline_runs/pipeline_stages/events contains a
session-id-shaped value". Following the action literally would fail the behaviour, and REQ-031's own
contract, in the same commit.
**Fix:** log `sha256(session_id)[:16]`. Two events from one session still correlate (the repudiation
control the research wanted), and the value is structurally useless for `resume` — which is the half
worth discarding. `dead_letter` payloads are assembled field by field for the same reason:
`ResultMessage` carries a `session_id`, so dumping the message wholesale would have leaked one
through an error path nobody reviews.
**Files:** `orchestrator/agent_stage.py`. **Commit:** d235e39.

### 2. [Rule 2 — Missing critical functionality] `ClaudeAgentOptions` built with explicit keywords

**Found during:** Task 3 — the tripwire failed on its first run and was right to.
**Issue:** the factory built a kwargs dict and splatted it, so `permission_mode` was a dict *key
string*, invisible to AST analysis. The REQ-010 tripwire could not prove `dontAsk` was the only mode.
**Fix:** pass every argument to `ClaudeAgentOptions(...)` as an explicit keyword. I fixed the code
rather than weakening the test. Verified that passing `None` for the optional fields produces
byte-identical CLI argv to omitting them, and pinned that assumption in a test.
**Files:** `agents/options.py`. **Commit:** b4025e6.

### 3. [Deliberate] Gate hook registers with `matcher=None`, not a name regex

The plan's task-3 wording asked the test to assert "every name in `GATED_TOOL_NAMES` appears in the
gates.py registration". A `matcher` is a regex the CLI applies to tool names; a matcher listing only
today's names would not match the `mcp__*` tool names Phase 2 introduces, and a case-insensitive
regex cannot be written portably because JS has no inline `(?i)`. `matcher=None` matches every tool
and filtering lives in `is_gated`, where it is directly testable. The test asserts the gate is
registered as a `PreToolUse` hook and that `is_gated` returns True and the hook denies for every
gated name — the security intent, verified more strictly than the literal wording.

### 4. [Rule 3 — Blocking] `DEFAULT_MAX_BUDGET_USD` added to `config/settings.py`

The plan says `max_budget_usd` comes "from settings default when not passed", but no such constant
existed and `config/settings.py` was not in `files_modified`. Added `DEFAULT_MAX_BUDGET_USD = 2.50`
with a comment distinguishing it from the invariants spend cap (engineering ceiling vs. governance
circuit breaker). `config/invariants.yaml` was **not** modified.

### 5. [Correction to 01-RESEARCH.md] Pydantic v2 emits draft 2020-12, not draft-07

RESEARCH §6 states `Model.model_json_schema()` produces draft-07 "matching REQ-030's requirement".
That was true of Pydantic v1. Verified in this environment: `pydantic 2.13.4`,
`GenerateJsonSchema.schema_dialect == "https://json-schema.org/draft/2020-12/schema"`, and nested
models land under `$defs`. `agents/schemas.json_schema()` re-points refs at `definitions` and a test
asserts no post-draft-07 keyword appears. Flat models are identical under both dialects, so this only
matters the moment a schema nests — exactly when nobody would check.

### 6. [Rule 2] Added argv-level verification beyond the plan

Every other assertion checks a field on a dataclass, which proves a value was *stored*. A permission
mode that never becomes `--permission-mode` on the command line is not a permission mode. The new
test builds the argv the SDK would spawn and asserts `--permission-mode dontAsk`,
`--max-budget-usd 2.5`, `--allowedTools Read,Grep,Glob`, no `--resume`/`--continue`/`--fork-session`,
and the schema transmitted. It uses SDK `_internal` API — an accepted, documented cost.

Two false positives in my own test were found and fixed during this work: a substring scan over the
joined command line read the schema's legitimate `"default": null` as the `default` permission mode
(now compares whole argv tokens, skipping the `--json-schema` payload), and `--system-prompt ""` was
briefly suspected as a bug I had introduced before being confirmed as the SDK's own behaviour for
`system_prompt=None`.

## Authentication Gates

None. No live SDK session was opened, so no Anthropic credential was needed. DB access used the
existing Credential Manager entry via `db/client.py`; no secret was printed or committed.

## Known Stubs

None that block this plan's goal. Two deliberate, documented seams for Phase 2:

| Seam | File | Why it is not a stub |
|---|---|---|
| `GATED_TOOL_NAMES` holds only the REQ-010 vocabulary | `tools/hooks/gates.py` | Phase 1 ships fakes only (D-07). Deny-all for these names is the correct end state for this phase, not a placeholder; `register_gated_tool` is the extension point. |
| `approved_tool_call` abstains rather than allowing | `tools/hooks/gates.py` | Upgrading an approval to an explicit `"allow"` needs a real tool and a real human-approval path behind it. Deciding it now would invent a control with nothing to control. |

## Threat Flags

None. No new network endpoint, auth path or schema change was introduced; the plan's five registered
threats (T-01-17 … T-01-21) are each mitigated and each has a named test.

## What I could NOT verify

- **A live end-to-end denial.** No `ClaudeSDKClient` session was driven against a real model. The plan
  marks this optional and discretionary at wave-merge cadence, and D-23/RESEARCH §6 both state the
  direct hook-function call *is* the hook layer. The argv test narrows the remaining gap to "does
  Claude Code honour a `deny` decision it receives", which is SDK behaviour, not this codebase's.
- **`error_max_structured_output_retries` as emitted by a real model.** It cannot be provoked on
  demand; injection is the only way to test the branch at all.
- **The `$defs` → `definitions` rename against a genuinely nested schema.** `TracerReport` is flat, so
  the rename is currently a no-op exercised only by the keyword-absence assertion.

## What I would change in the plan

1. **Resolve the session-id contradiction in the plan text**, not in the executor. The `<action>` and
   `<behavior>` blocks give incompatible instructions; whichever an executor follows, a reviewer
   reading the other one sees a violation.
2. **Drop the "gated names appear in the matcher string" test wording.** It pushes toward a weaker
   control than `matcher=None` and is unimplementable case-insensitively in a JS regex.
3. **Say explicitly that `run_agent_stage` is a stage driver, not a `STAGE_REGISTRY` body.** The plan
   says it both "completes the stage" and routes through `fail_stage`; combined with `resume_run`
   completing whatever its body returns, a literal reading produces double transitions — a
   dead-lettered stage marked `completed`.
4. **List `config/settings.py` in `files_modified`**, since the action requires a settings-backed
   budget default.
5. **Fix the draft-07 claim in RESEARCH §6** so the next plan citing it does not inherit the error.

## Note on the working tree

Plan 01-03's REQ-009 spend-guard work (`db/spend_guard.py`, edits to `orchestrator/state_machine.py`,
`tests/test_spend_guard.py`) was in flight in the same working tree during this execution. At one
point a full-suite run showed 4 failures and 1 error, all inside those files. I confirmed via
`git diff` that none originated from this plan and left them untouched per the scope boundary. Every
number reported above is from my four test files plus the pre-existing suites those edits do not touch.

## Deferred Issue Found (logged, not fixed)

**`clean_ops_tables` truncates a shared remote database — concurrent test runs destroy each other.**
Logged as D-ITEM-01 in `deferred-items.md`. During the final verification run, one test failed with
`IndexError: list index out of range` because `pipeline_stages` rows created microseconds earlier had
been truncated by a concurrently-running pytest process (plan 01-03's). Three consecutive re-runs then
passed 28/28. The cause is `tests/conftest.py`'s `TRUNCATE ... RESTART IDENTITY CASCADE` against the
single shared Supabase instance — there is no local Postgres in this architecture, so every test
process everywhere points at the same database. Isolation-by-truncation is the right call for the
crash-resume proof; the gap is that it assumes one test process and nothing enforces that. Not fixed
here: `conftest.py` belongs to plan 01-01 and 01-03 was actively editing the test tree. Suggested fix
is a `pg_advisory_lock` held for the session, the same pattern `db/migrate.py` already uses.

## Self-Check: PASSED

All 13 created files exist on disk; `config/settings.py` modified. All 6 commits verified present in
`git log`: 5c1e12b, 8643602, 0fc9c21, d235e39, b4025e6, 79e7423.
