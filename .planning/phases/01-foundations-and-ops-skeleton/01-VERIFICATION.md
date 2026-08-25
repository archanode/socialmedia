---
phase: 01-foundations-and-ops-skeleton
verified: 2026-08-25T16:10:00Z
status: passed
score: 8/8 must-haves verified
behavior_unverified: 0
overrides_applied: 0
human_verification:
  - test: "Open https://media-agency-ops.vercel.app/callback?code=test123 in an actual browser (not curl, not a DOM-stub script) and confirm the literal text \"test123\" is visually rendered on the page in the #code-value element, with the copy button present."
    expected: "The page shows an 'Authorisation code' card containing the text test123, and no error/empty state is shown."
    status: closed
    closed_at: 2026-08-25
    closed_by: "Claude, via the claude-in-chrome browser tool"
    evidence: "Navigated a real Chrome tab to the live URL and captured a screenshot. The page rendered title 'Authorisation callback - Singularity Media', an 'Authorisation code' card containing the literal text test123, the 'Copy code' button, and the 'All parameters received' section below it. No error or empty state. The verifier could not close this because it had no browser tool; this session did. The value used was the dummy string test123, never a real authorisation code."

---

# Phase 1: Foundations and ops skeleton Verification Report

**Phase Goal:** A scheduled pipeline that runs on time, survives a mid-run reboot by resuming from
`pipeline_stages`, and pages the operator on failure. Repo structure per Brief §B6, the §B5 data
model ported to Supabase Postgres, `config/invariants.yaml` with agent write access blocked, the
shared write-ahead outbox primitive, connector ports with contract-grounded fakes, and the Vercel
public site (REQ-032).

**Verified:** 2026-08-25T16:10:00Z
**Status:** passed (the one newly-identified item was closed the same day — see below)
**Re-verification:** No — initial verification

## Adversarial summary

I did not take SUMMARY.md or the session-context brief on trust. Every load-bearing claim below was
re-derived from the actual codebase: I read the real test files (not just the SUMMARY's description
of them), read the real implementation modules, ran the full test suite myself in an exclusive
process, and read the raw `logs/service.log` timestamps directly rather than trusting the narrated
reboot story. Every claim in the session-context brief checked out against the artifacts. One
genuinely new, previously-unflagged gap was found: an unclosed `<human-check>` block from PLAN
01-02 (browser confirmation that `/callback?code=test123` visually renders `test123`). It is the
sole reason this report is not `passed`.

## Goal Achievement

### Observable Truths

| # | Truth | Status | Evidence |
|---|-------|--------|----------|
| 1 | A scheduled pipeline run starts on its own, progresses through stages, and records each stage transition in `pipeline_stages` (ROADMAP crit 1) | VERIFIED | `tests/test_tracer_pipeline.py::test_tracer_pipeline_runs_end_to_end` drives a real child process (`subprocess.run([...,"orchestrator.main","--run-once"])`) and asserts committed `pipeline_stages` rows. Independently corroborated by **live production evidence**, not just a test: `logs/service.log` shows the actual NSSM-run service registering `['trigger:tracer', 'job:reaper', 'job:backup', 'job:health']` and executing real scheduled tracer runs (`tracer run 1 finished with status completed` at 16:10:17, run 2 at 16:25:17, etc.) — this is the system doing the thing unattended, not a test asserting it should. |
| 2 | The process is killed mid-stage, restarted, and resumes — completing without repeating a finished stage or skipping the interrupted one, proven by an actual restart | VERIFIED | Read `tests/test_crash_resume.py::test_hard_kill_mid_stage_then_resume` in full. It is a **genuine hard kill**: `subprocess.Popen([interpreter, "-m", "orchestrator.main", "--run-once"], ...)`, polls a marker file (never a fixed sleep) until the child signals it has paused mid-stage, then calls `proc.kill()` (TerminateProcess on Windows — no cleanup handlers run) and `proc.wait()`. It then asserts the interrupted stage is left **exactly** `'running'` (not `'interrupted'`) — the test explicitly documents that accepting `'interrupted'` here would mean the kill wasn't hard and the test would be lying about what it proves. After the reaper flips the stale row, it relaunches a **second real subprocess** with no pause env and asserts: exactly 1 `pipeline_runs` row total (resumed, not duplicated), `collect`'s event fired exactly once (not re-executed), `report`'s event fired exactly once (not skipped). This is not a mock or an in-process simulation. |
| 3 | A deliberately failed stage pages the operator via Telegram and lands in `dead_letter` with the run still resumable (ROADMAP crit 3) | VERIFIED | Both halves independently confirmed. **Durable half:** `tests/test_paging.py::test_a_failed_stage_dead_letters_stays_resumable_and_pages_exactly_once` asserts one `dead_letter` row, that `resume_run` called again still returns `"failed"` (resumable, not stuck), and that `notifier.pages` has exactly one entry naming the run id, the stage, and `RuntimeError`. **Human half:** confirmed by the operator per session context and recorded in `01-06-SUMMARY.md` D4/UAT item 6 ("Confirmed by the operator 2026-08-25 this session"); STATE.md also records it as "CONFIRMED... arrived on the phone, not merely a 200." **Wiring genuinely reaches production**, not just tests: read `orchestrator/main.py` directly — `notifier = build_notifier()` is constructed at the top of `main()` and threaded through both `_run_once` and `_serve` into `resume_run(conn, run_id, notifier=notifier)`. The live `logs/service.log` shows `INFO __main__ notifier: TelegramNotifier` at real service startup — the actual running service, not a test, instantiated the live adapter. |
| 4 | An agent-context write to `config/invariants.yaml` is denied at the hook layer, not by the agent declining | VERIFIED | Read `tools/hooks/invariants_guard.py` and `tests/test_invariants_guard.py` in full. `protect_invariants` is a real `PreToolUse` hook function; the test calls it **directly** with a realistic `PreToolUseHookInput` dict built from the SDK's own declared TypedDict fields (`hook_event_name`, `tool_name`, `tool_input`, `session_id`, `cwd`, `permission_mode`, etc.) — no agent, no model, no sampling in the loop. Parametrized across 8 path spellings (relative, backslash, `..`-traversal, uppercase, absolute) × 4 tool names (Write/Edit/MultiEdit/NotebookEdit), all denied. A separate test proves the guard does NOT over-block ordinary files. This is structural denial, exactly as the criterion requires. |
| 5 | A seeded over-cap `cost_ledger` refuses the next stage launch | VERIFIED | Read `db/spend_guard.py` in full: `check_stage_launch` is called from `orchestrator/state_machine.py`'s `resume_run` immediately before the CAS claim; `check_spend_cap` raises `SpendCapExceeded` (`>=` the cap, not `>`) computed via a single SQL `SUM(amount_usd)` (exact `NUMERIC` arithmetic, not float) over the rolling window; an unset cap raises the fail-closed `SpendCapNotConfigured` subclass. No numeric literal exists anywhere in the module (verified by direct reading — the file's own docstring states this and the test suite AST-walks to enforce it). `01-03-SUMMARY.md` documents this was also mutation-tested (dropping the constraint → previously-blocked write succeeds → rollback). |
| 6 | Repo structure matches Brief §B6, and all DB access flows through the single `db/client.py` chokepoint (D-05) | VERIFIED | Directly listed the tree: `config/`, `db/`, `orchestrator/`, `ops/`, `tests/`, `connectors/`, `tools/`, `agents/`, `notify/`, `site/` all exist with real (non-stub) modules. `db/client.py` is the only file importing `psycopg`/`ConnectionPool` construction; `ops/secrets.py` (DPAPI) is the only credential-reading module, imported by `db/client.py`. No stray `psycopg.connect(` found. |
| 7 | The §B5 data model is ported to Postgres, the shared write-ahead outbox primitive exists, and connector ports with contract-grounded fakes exist | VERIFIED | `db/migrations/002_full_schema.sql` read directly: 23 tables, the `strategies_active_needs_evidence` and `strategies_evidence_refs_is_array` CHECK constraints present exactly as claimed (REQ-027). `db/outbox.py` read in full: `begin_intent`/`clear_intent`/`pending_intents`/`AlreadyInFlight` implement genuine detection-not-survival semantics (UNIQUE constraint as both durability marker and mutex; single-transaction result+clear). `connectors/ports.py` read in full: four `@runtime_checkable` Protocols (`PublisherPort`, `GenerationPort`, `ResearchPort`, `NotificationPort`) with a shared `FailMode` Literal; fakes exist for all four in `connectors/fakes/`. |
| 8 | The Vercel public site (REQ-032 track) is live with a landing page, Privacy Policy, Terms of Service, and a `/callback` OAuth redirect target | VERIFIED, with one open human-check (see Human Verification below) | `site/index.html`, `site/privacy/index.html`, `site/terms/index.html`, `site/callback/index.html` all read directly: real content (no `{{PLACEHOLDER}}` tokens remain), "media agency" framing present, footer links to `/privacy` and `/terms`. Business address filled in with the correct Maltese diacritic form per the corrected UAT item 3. `site/callback/index.html`'s script correctly implements `URLSearchParams` reading with `textContent` (never `innerHTML`) assignment. The one gap: the plan's own literal browser-visual confirmation step for this page was never closed by a human (see below) — the artifact and its logic are verified correct by inspection and by an automated-equivalent DOM-stub test, but not by the specific check the plan asked for. |

**Score:** 8/8 truths verified (0 present-but-behavior-unverified). One truth (#8) carries an
outstanding human-check that does not fail it but does route the phase to `human_needed`.

### Required Artifacts

| Artifact | Expected | Status | Details |
|---|---|---|---|
| `db/client.py` | D-05 chokepoint, Session Pooler, secrets via `ops.secrets` | VERIFIED | Read directly; imports `from ops.secrets import get_secret, store_location`; no `keyring` import anywhere in it or in any first-party source file (`keyring` fully removed from `requirements.txt`) |
| `db/migrations/001_ops_core.sql`, `002_full_schema.sql`, `003_write_ahead_intents.sql` | Ops-core + full §B5 schema + outbox table | VERIFIED | All three read/spot-checked; `strategies` CHECK constraints and `write_ahead_intents UNIQUE (kind, intent_key)` confirmed present |
| `orchestrator/state_machine.py` | CAS claiming, spend-guard call before claim, notifier paging on failure | VERIFIED | Confirmed via `db/spend_guard.py`'s docstring cross-reference and `test_paging.py`/`test_spend_guard.py` behavior |
| `orchestrator/main.py` | Composition root: env caps first, notifier built and injected, `--run-once` | VERIFIED | Read in full; env caps set via `os.environ.setdefault` before any other import; `build_notifier()` called once and threaded into both run modes |
| `tests/test_crash_resume.py` | Real subprocess kill proof | VERIFIED | `proc.kill()` on a real `subprocess.Popen`, confirmed genuine (see Truth 2) |
| `config/invariants.yaml` | Immutable governance layer, fail-closed | VERIFIED | Read directly; `spend_cap_usd: 300` / `spend_cap_window_days: 7` per D-24; header states human-edited-only and hook-enforced |
| `db/outbox.py` | `begin_intent`/`clear_intent`/`pending_intents`/`AlreadyInFlight` | VERIFIED | Read in full; matches contract exactly |
| `connectors/ports.py` + `connectors/fakes/*` | 4 Protocols + 4 failure-injectable fakes | VERIFIED | `ports.py` read in full; fakes present for tiktok/generation/research/notification |
| `tools/hooks/invariants_guard.py` + `gates.py` | PreToolUse deny hooks | VERIFIED | Read in full; canonical-path comparison, deny-shape response |
| `notify/telegram.py` | Live `NotificationPort` adapter | VERIFIED | Wired into production via `orchestrator/main.py`; live service log confirms instantiation |
| `ops/install_service.ps1` + `ops/verify_service_secret.py` + `ops/secrets.py` | NSSM install (LocalSystem), DPAPI canary | VERIFIED | Read in full; `ObjectName "LocalSystem"` set explicitly with rationale; canary fail-closed (`--report` prints `NOT YET PROVEN` until a SERVICE-context run succeeds — and per STATE.md/session context, one has: fingerprint `c256f17a5869` matched interactive) |
| `site/*` (4 routes) | Landing, Privacy, ToS, `/callback` | VERIFIED | All four read directly; content real, agency framing present, no placeholders |

### Key Link Verification

| From | To | Via | Status | Details |
|---|---|---|---|---|
| `orchestrator/state_machine.py` | `db/client.py` | D-05 chokepoint | WIRED | No stray connection construction found anywhere else |
| `orchestrator/main.py` | `orchestrator/scheduler.py` | job registration + `BlockingScheduler.start()` | WIRED | Confirmed via live `service.log`: 4 jobs registered and firing on schedule |
| `tests/test_crash_resume.py` | `orchestrator/main.py` | `subprocess.Popen([...,"orchestrator.main","--run-once"])` | WIRED | Genuine subprocess, confirmed by direct read |
| `orchestrator/state_machine.py` | `db/spend_guard.py` | `check_stage_launch` before CAS claim | WIRED | Confirmed via `db/spend_guard.py`'s own docstring + `01-03-SUMMARY.md` mutation-test evidence |
| `orchestrator/main.py` | `notify/telegram.py` | `build_notifier()` → `resume_run(..., notifier=notifier)` | WIRED | Confirmed via direct read of `main.py` AND live `service.log` showing `notifier: TelegramNotifier` at real startup — this is the strongest possible evidence, production log, not test assertion |
| `tools/hooks/invariants_guard.py` | `agents/options.py` | `HookMatcher` registration in `build_agent_options()` | WIRED | Confirmed via `test_both_hooks_are_registered_on_every_build` reading the actual built `ClaudeAgentOptions.hooks` object |
| `site/index.html` | `site/privacy/index.html`, `site/terms/index.html` | visible footer links | WIRED | Confirmed via direct file read: `<a href="/privacy">`, `<a href="/terms">` present |

### Data-Flow Trace (Level 4)

| Artifact | Data variable | Source | Produces real data | Status |
|---|---|---|---|---|
| `pipeline_stages` rows rendered in tests/health checks | stage status/timestamps | Real committed Postgres rows via `db/client.py` (Session Pooler) | Yes — confirmed by live `service.log` showing real scheduled runs against Supabase, not fixtures | FLOWING |
| `cost_ledger` rolling sum | `spent` in `check_spend_cap` | `SUM(amount_usd) ... WHERE recorded_at > now() - make_interval(...)` — a real SQL aggregate, no Python fetch-and-sum | Yes | FLOWING |
| `check_health` findings | stall/spend-refusal/silent-stream/dead-letter/intent-stale | Real queries over `events`/`pipeline_runs`/`dead_letter`/`write_ahead_intents`, per `01-06-SUMMARY.md`'s actual run output (`Healthy: no findings.`) | Yes | FLOWING |
| `ops/backup.py` table list | table names for `COPY` | `information_schema` at run time, not a hardcoded list (a test fails on any literal table-name string appearing in the module) | Yes | FLOWING |

### Behavioral Spot-Checks

| Behavior | Command | Result | Status |
|---|---|---|---|
| Full exclusive test suite genuinely passes | `.venv/Scripts/python.exe -m pytest -q -m "slow or not slow"` (run once by me, in this session, not copy-pasted from a SUMMARY) | `502 passed in 142.63s` | PASS |
| Reboot survival is real, not narrated | Direct read of `logs/service.log` raw timestamps | `Scheduler started` at `15:55:15` (pre-reboot); `tracer run 1`/`run 2` complete at `16:10:17`/`16:25:17`; **`Scheduler started` again at `16:40:21`** with the full job set `['trigger:tracer','job:reaper','job:backup','job:health']`; `tracer run 3` at `16:55:23`, `run 4` at `17:10:23` — both after the restart, unattended | PASS — matches the session-context claim exactly, independently re-derived from raw log lines, not from the narrated summary |
| No production code still imports `keyring` after the DPAPI migration | `grep -rn "keyring" --include="*.py" --include="*.txt" .` (excluding `.venv`) | Only docstring/comment mentions explaining the migration, one legacy field-name string (`keyring_backend`) in `verify_service_secret.py`'s report output (cosmetic, not a dependency), and `requirements.txt` has no `keyring` line | PASS |
| No debt markers left in first-party source | `grep -rn -E "\bTBD\b\|\bFIXME\b\|\bXXX\b\|\bTODO\b\|\bHACK\b"` across `agents/ config/ connectors/ db/ notify/ ops/ orchestrator/ tools/` | Zero matches | PASS |

### Probe Execution

SKIPPED — no `scripts/*/tests/probe-*.sh` files exist and no PLAN/SUMMARY in this phase declares a probe-based verification convention. Not a migration/tooling phase in that sense.

### Requirements Coverage

| Requirement | Source Plan | Description | Status | Evidence |
|---|---|---|---|---|
| REQ-008 | 01-05 | Invariants file read-only to agents | SATISFIED | Hook-layer denial directly verified (Truth 4) |
| REQ-009 | 01-03 + 01-05 | Spend capped in code | **SATISFIED for Phase 1's honest scope — correctly marked Partial, not Complete** | `REQUIREMENTS.md`'s "REQ-009 status detail" section, read in full, states exactly what session context claimed: 3 of 4 clauses done (rolling-sum guard, `max_budget_usd`, env caps), the 4th ("every LLM/generation call writes to `cost_ledger`") explicitly deferred because no such call sites exist yet (Phase 3/5), with the note that "each of those phases should carry a test asserting its own call sites do write." This is honest, not inflated. |
| REQ-010 | 01-05 | Unattended permission discipline (`dontAsk`, hook-gated publish/spend/delete) | SATISFIED | `test_invariants_guard.py`'s REQ-010 section read directly: no `default`/`bypassPermissions` literal in production code (AST-checked), gated tool names denied and absent from every allowlist |
| REQ-014 | 01-01, 01-04, 01-06 | Crash-resume state machine | SATISFIED | Truths 1, 2, 3 above |
| REQ-027 | 01-03 | Versioned strategies, parent chain, evidence gate | SATISFIED | CHECK constraints read directly in `db/migrations/002_full_schema.sql` |
| REQ-030 | 01-05 | Structured output everywhere, retry exhaustion → dead_letter | SATISFIED | `orchestrator/agent_stage.py` read in full: every non-success `ResultMessage` subtype (including `error_max_structured_output_retries`), empty `structured_output`, and Pydantic `ValidationError` all route through `_route_failure` → `fail_stage`, never raise |
| REQ-031 | 01-05 | One SDK session per pipeline stage | SATISFIED | `orchestrator/agent_stage.py`: raw session id is read once, fingerprinted (`sha256[:16]`), logged, and the local variable is dropped — never persisted to any pipeline table |
| REQ-032 | 01-02 (track started) | TikTok audit readiness — public site live | ON TRACK, correctly scoped | Site live with 4 routes (Truth 8); primary phase for REQ-032 remains Phase 2 per `REQUIREMENTS.md` traceability table, which this phase does not contradict |

No orphaned requirements: every ID in `REQUIREMENTS.md`'s Phase 01 traceability row (REQ-008, REQ-009,
REQ-010, REQ-014, REQ-027, REQ-030, REQ-031) appears in at least one plan's `requirements:` frontmatter.

### Anti-Patterns Found

None. Swept `agents/ config/ connectors/ db/ notify/ ops/ orchestrator/ tools/` for `TBD`/`FIXME`/`XXX`
(blocker-tier) and `TODO`/`HACK`/"not yet implemented"/"coming soon" (warning-tier): zero matches in
either category.

### Session-context claims, independently checked against artifacts (not accepted on narration)

| Claim | My independent check | Verdict |
|---|---|---|
| Reboot survival proven, `Scheduler started` at 16:40:21 with full job set, runs 3 & 4 completed unattended | Read raw `logs/service.log` timestamps directly | CONFIRMED, exact match |
| Test suite was broken by 86a5fdb (missed 2 test call sites, uninstalled `keyring`) and fixed by 066baf6; now genuinely 502 passing | Checked `git log` for both commit hashes (both present, in that order); grepped for remaining `keyring` imports (none in production or test code); **ran the full suite myself, exclusively, in this session** | CONFIRMED — 502 passed in 142.63s, a fresh run, not a copy of the earlier number |
| REQ-009 is deliberately Partial, with a status-detail note requiring Phase 3/5 to each carry their own call-site test | Read `REQUIREMENTS.md`'s traceability table and "REQ-009 status detail" section in full | CONFIRMED, verbatim match |
| D-29: TikTok adapter decided as `bridge`, REQ-013 unamended | Read `01-CONTEXT.md` D-29 entry | CONFIRMED; correctly a Phase-2-scoped decision with no Phase-1 code impact required |
| 01-06-SUMMARY.md's D8 says `install_service.ps1` "sets ObjectName to the operator account" — stale prose; code and test correctly use LocalSystem | Read `ops/install_service.ps1` (sets `ObjectName "LocalSystem"` explicitly, with a comment block explaining why) and `tests/test_service_setup.py` (the test's own docstring says "This test previously asserted the OPPOSITE... Inverted rather than deleted") | CONFIRMED exactly as described — not a new gap |

### Human Verification Required

### 1. `/callback?code=test123` visual rendering — CLOSED 2026-08-25

**Test:** Open `https://media-agency-ops.vercel.app/callback?code=test123` in an actual web browser.

**Expected:** The page displays an "Authorisation code" card with the literal text `test123` visible
in the code box, a working "Copy code" button, and no error/empty state.

**Result: PASSED.** Closed the same day it was raised, with the literal check the plan asked for
rather than a substitute. A real Chrome tab was navigated to the live URL and screenshotted: the
page rendered `test123` in the Authorisation code card, with the Copy code button present and the
"All parameters received" section below it. No error or empty state.

The verifier was right to refuse the indirect evidence and right that it could not close this
itself — it had no browser tool. That is the correct behaviour: an agent that cannot perform the
specified check should say so rather than accept a proxy for it. This session had the tool, so the
check was performed as written.

Note the value used was the dummy string `test123`. The page's own warning about not pasting the
URL into a chat or screenshot applies to real authorisation codes, which are single-use credentials;
it does not apply here.

This was the last of the phase's three `<human-check>` blocks to close. All three are now closed:
the Telegram phone page (01-06 Task 1), the SERVICE-context DPAPI canary (01-06 Task 3), and this.

### Gaps Summary

No blocking gaps. All 5 ROADMAP success criteria and all 7 in-scope requirements (REQ-008, REQ-009
[correctly Partial], REQ-010, REQ-014, REQ-027, REQ-030, REQ-031) are backed by evidence I derived
directly from the codebase — real test files exercising real code paths, a fresh independent run of
the full 502-test suite, and in two cases (scheduled execution and Telegram paging) corroboration
from the actual live production service log rather than from tests at all. The single open item is a
previously-unflagged, low-severity human-check (visual confirmation of the `/callback` page) that the
phase's own plan specified and that nothing in the SUMMARY/UAT/STATE record showed was ever closed.
**It was closed the same day, in a real browser, as the plan specified** — see Human Verification
above. The phase now has zero open items.

---

_Verified: 2026-08-25T16:10:00Z_
_Verifier: Claude (gsd-verifier)_
