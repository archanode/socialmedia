---
phase: 07-dashboard-graduation-and-hardening
plan: 03
subsystem: ops
tags: [nssm, windows-service, d-56, req-009, req-010, parameterisation, authoring-only]
status: complete

requires:
  - phase: 01-foundations-and-ops-skeleton
    provides: "ops/install_service.ps1 itself — Assert-Elevated / Resolve-Nssm / Invoke-Nssm, the Fail-not-throw exit contract, the LocalSystem + machine-scoped-secrets rationale, AppExit Default Restart + AppThrottle 1500, and the -VerifyOnly canary/restore dance (WR-10's finally)"
  - phase: 07-dashboard-graduation-and-hardening
    plan: 01
    provides: "dashboard/main.py — the second service's entry module, which is what makes the singular→plural transition real rather than hypothetical"
provides:
  - "ops/install_service.ps1: installs A media-system service, named by required -ServiceName and -EntryModule. No default can target the live orchestrator any more."
  - "ops/install_service.ps1 -LogFile: a second service can have its own nssm log instead of interleaving into logs/service.log"
  - "tests/test_install_service_script.py: the standing guard against a convenience default coming back"
  - "The REQ-009 subagent-cap question for a non-agent-calling service, answered in writing next to the code (T-07-10)"
affects: [07-05, 07-06]

actuals:
  tokens: 31000
  tasks: 2
  commits: 2

tech-stack:
  added: []
  patterns:
    - "required-argument-by-Fail, not [Parameter(Mandatory)]: a missing argument exits 1 with a sentence instead of prompting, because a prompt is a hang for anything wrapping the script"
    - "asymmetric fail-closed: parameters whose absence would target the WRONG SERVICE are required; a parameter whose absence merely costs interleaved log lines keeps its historical default, and the asymmetry is stated where both are declared"
    - "restore-what-was-installed: a -VerifyOnly that restores a literal is only correct while one instance exists"
    - "non-vacuity proven by running the new assertions against the PRE-change file, not asserted in prose"

key-files:
  created:
    - tests/test_install_service_script.py
  modified:
    - ops/install_service.ps1
    - tests/test_service_setup.py
    - .planning/phases/07-dashboard-graduation-and-hardening/07-OPERATOR-ACTIONS.md

decisions:
  - "PROMOTE, not add-alongside: one script parameterised by which service, rather than a second copy of the crash-loop and secret-proof logic"
  - "-ServiceName and -EntryModule required with no default; refusal is an exit-1 from Fail(), never a console prompt"
  - "The -VerifyOnly restore had to be parameterised too — the plan named only the install call site, and a literal left in the restore is the same defect one door along"
  - "REQ-009 caps: the dashboard does not need them (it constructs no SDK query) but the script still applies them to every service, because an applied ceiling is inert and an omitted one is fail-open"
  - "-LogFile added as an OPTIONAL parameter defaulting to logs/service.log — changing the live orchestrator's log path unattended was the larger risk"

metrics:
  duration: ~35 minutes
  completed: 2026-09-08
---

# Phase 7 Plan 03: NSSM Service Parameterisation Summary

`ops/install_service.ps1` now installs **a** media-system service named by two required
arguments, instead of installing the orchestrator by default — so D-56's second service is
the same proven script with different arguments, and no forgotten flag can reconfigure the
live pipeline.

## The assumption_delta decision: PROMOTE (as planned)

The plan's `<assumption_delta_decision>` chose promotion over add-alongside, and execution
confirmed it rather than merely following it. The evidence for promotion is in what the
change touched: the entry module was hardcoded in **four** places — the `Invoke-Nssm
install` call, the `AppParameters` set, the `-VerifyOnly` restore, and the restore's
recovery instructions. A sibling script would have had to copy the `finally`-based restore
that WR-10 was written to fix, and copies of a fix are where the fix goes to die.

**Rejected: add-alongside**, for the plan's stated reason (the canary is a general
"can this identity read its secrets" proof, not an orchestrator-specific one) plus one
found during execution: the second script would have needed its own copy of the WR-10
`finally`, and that block already has a two-incident history.

## What changed

**Both identity parameters are required, and refusal is an exit code.** `$ServiceName`
lost its `"MediaSystemOrchestrator"` default; `$EntryModule` is new and has none.
Enforcement is an explicit `Fail()` (exit 1, naming what is missing) rather than
`[Parameter(Mandatory)]` — Mandatory *prompts on the console*, and for a scheduled task
or a batch wrapper a prompt is an indefinite hang. The script already reasons this way
about `throw` vs `Fail` (a top-level throw exits 0, so a wrapper reads refusal as
success); a prompt is the third state and the worst of the three. The guard sits **after**
`Assert-Elevated` deliberately, so an unelevated operator with a typo is told about the
blocker they will hit every time.

**The `-VerifyOnly` restore was the real find.** The plan named the `Invoke-Nssm install`
call site. But the `finally` block also put back the literal `-m orchestrator.main` — so
`-VerifyOnly -ServiceName MediaSystemDashboard` would have "restored" the dashboard to
running the **orchestrator**: two copies of the pipeline on one machine, produced by the
one flag whose entire promise is that it changes nothing. That is 07-RESEARCH's Pitfall 3
reached through a third door, and it is exactly the shape of WR-10. Fixed and tested.

**REQ-009 / T-07-10, answered in writing.** On the merits the dashboard does not need the
subagent caps: `dashboard.main` runs uvicorn, queries Postgres and calls Telegram, and
never constructs a Claude Agent SDK query. In the script they are still applied to every
service, because these are **caps**: applied to a process that spawns nothing they are two
environment variables nobody reads, while omitted from a process that later gains an agent
call they are uncapped fan-out. Applying is the fail-safe direction. The comment says both
halves, so the next reader does not infer from their presence that the dashboard is an
agent caller.

## Deviations from Plan

### 1. `[DEVIATION — Rule 1]` The `-VerifyOnly` restore had to be parameterised too

The plan's Task 1 named only the `Invoke-Nssm install` argument. Leaving the restore's
literal would have shipped the defect described above. Also parameterised: the
`AppParameters` set (line 313), the `RESTORE INCOMPLETE` recovery instructions, and the
final summary's `Command:` line. Covered by
`test_required_params_survive_the_verify_only_restore`.

### 2. `[DEVIATION — Rule 3]` `tests/test_service_setup.py` was edited (not in `files_modified`)

Three of its assertions were invalidated **by construction** by the plan's own required
change: two asserting the literal `"-m orchestrator.main"` in the `-VerifyOnly` restore,
and `test_the_service_runs_the_venv_interpreter_not_a_system_python` asserting the literal
anywhere in the file. That module is `install_service.ps1`'s own test file, so it is inside
this plan's ownership boundary even though the frontmatter did not list it.

**Retargeted, not relaxed** — the precedent that file already sets for itself ("inverted
rather than deleted"). Each now asserts `"-m $EntryModule"`, and the venv test additionally
asserts the orchestrator's explicit `-EntryModule orchestrator.main` example still exists.
The requirement each protects is unchanged; only the spelling of the module moved from a
literal to a required argument. Rejected alternative: adding `-m orchestrator.main` to a
doc comment purely to keep the old substring green — that would have laundered a passing
grep into evidence of a property that no longer holds.

### 3. `[DEVIATION — Rule 2]` `-LogFile` added; two services were about to share one log

Nothing in the plan mentioned logs. Both services would have appended to
`logs\service.log` — a uvicorn traceback in the file `HANDOFF.md` tells the operator to
read when the *pipeline* misbehaves, at the moment they least want a wrong turn.

Added as an **optional** parameter defaulting to the historical path, and the asymmetry
with the two required parameters is deliberate and documented at the declaration: a
forgotten `-LogFile` costs interleaved lines; a forgotten `-ServiceName` reconfigures the
live orchestrator. Making it required would have been consistent but useless friction;
changing the *default* would have silently moved the running orchestrator's log away from
the path `HANDOFF.md`, `notify/telegram.py` and `ops/verify_service_secret.py` all name —
a live-operational change an unattended run should not make. A relative `-LogFile`
resolves against the repo root, not the caller's cwd (an elevated shell sits anywhere; a
log in `System32` is a log nobody finds).

### 4. `[DEVIATION — Rule 2]` `07-OPERATOR-ACTIONS.md` item 1 updated

Its command was already correct for the two required flags (it predicted this plan's
shape). Added `-LogFile logs\dashboard.log`, a note on why the two required flags have no
defaults, and the `-VerifyOnly` form — with the warning that passing `-VerifyOnly` with the
**orchestrator's** name re-points the live pipeline at the canary for the duration.

### 5. `[DEVIATION — process]` `.planning/WINDOWS.md` was not appended to

No defect was found that warranted an entry. Had one been, it would still have been
recorded in this file rather than the shared ledger this run: four executors are running in
parallel against a single markdown file whose entries carry a running `open_count`, and
four concurrent appends produce a merge conflict or a wrong count. Flagging the constraint
rather than silently skipping it.

## Authentication gates

None.

## Verification

**Every filtered command below is reported with its collection count**, per Wave 1's
finding that `pytest tests/test_outbox.py -k approve` collected zero and reported PASS.

| Command | Collected | Result |
|---|---|---|
| `pytest tests/test_install_service_script.py --collect-only -q` | 9 | — |
| `pytest tests/test_install_service_script.py -q` | 9 | **9 passed** |
| `pytest tests/test_install_service_script.py -q -k required_params` (plan's Task 1 verify) | **6 of 9, 3 deselected** | **6 passed** |
| `pytest tests/test_service_setup.py --collect-only -q` | 21 | — |
| `pytest tests/test_service_setup.py -q` (3 deselected, below) | 18 of 21 | **18 passed** |

Three `test_service_setup.py` tests were **deselected by name**, not skipped by a filter
that might have hidden more:

- `test_both_invocation_forms_refuse_cleanly_when_not_elevated` — it **executes
  `install_service.ps1`**. The elevation guard stops it, but this plan's scope forbids
  running the script at all, and the module's own docstring records the 2026-08-31 incident
  where a `pytest` run from an admin shell reconfigured the live service and left it
  stopped. Not worth re-testing that guard from an unattended agent.
- `test_the_canary_reads_the_secret_and_records_it_from_the_interactive_context` and
  `test_the_canary_never_records_the_secret_value` — both run the real canary against the
  database and the secret store. Unrelated to this change, and the suite's advisory lock is
  contended by three sibling executors.

**Non-vacuity was proven, not assumed.** All eight substantive new assertions were run
against `git show HEAD~2:ops/install_service.ps1` (the pre-change file) before committing:
all eight FAILED, each with the message naming its own property. A ninth test
(`test_the_install_script_exists`) is a trivial existence check and is excluded from that
count.

**The script parses.** `[System.Management.Automation.Language.Parser]::ParseFile` returned
`PARSE OK` with zero errors — the PowerShell parser's own verdict, obtained **without
executing the script** (ParseFile builds an AST and runs nothing). This catches the class of
error regex tests cannot: the `Fail` messages were rewritten to single quotes after the
parse check exposed that a backtick inside a double-quoted PowerShell string is an escape
character, so `` `-ServiceName` `` would have printed with the backticks eaten.

**Nothing was installed, started, stopped or reconfigured.** No `nssm`, no `Set-Service`,
no `Start-Service`. The orchestrator service was not touched. No production database
connection was opened.

## Known Stubs

None. Nothing in this plan is placeholder: the script is the one an operator will run, and
the tests assert properties of it rather than of a future version.

Two boundaries, absent rather than stubbed:

- **The dashboard service is not installed.** That is 07-OPERATOR-ACTIONS item 1, by design
  (D-56 + the phase's unattended-run contract), not an omission this plan should close.
- **`-VerifyOnly` was not run for either service.** It re-points a live service definition;
  it requires elevation; and running it against the orchestrator would take the pipeline
  off auto-start for the duration.

## Threat Flags

None new. Register dispositions discharged:

- **T-07-09** (a dashboard install overwriting `MediaSystemOrchestrator` via a stale
  default) — *mitigated*. There is no default to be stale: the failure mode is now an
  exit-1 naming the missing argument. Two tests stand guard on the absence, and one on the
  enforcement being `Fail()` rather than a prompt (a prompt would have converted a silent
  wrong install into a silent hang — a different failure, not a fix).
- **T-07-10** (dashboard granted subagent caps it does not need) — *accepted*, and now
  accepted **in writing at the code**, with the reasoning both ways. Reclassified while
  writing it: the register calls this "widening its effective capability", which is
  backwards. These are ceilings — applying one never widens anything, and the only real
  risk in the choice runs the other way, toward omission.

## Self-Check: PASSED

- `ops/install_service.ps1` — FOUND, parses clean
- `tests/test_install_service_script.py` — FOUND, 9 tests collected
- `tests/test_service_setup.py` — FOUND, 18/21 passing (3 deselected by name)
- `.planning/phases/07-dashboard-graduation-and-hardening/07-OPERATOR-ACTIONS.md` — FOUND
- Commits `f17628f` and `c261de1` — both verified in `git log`
- Post-commit deletion check on both commits: no files deleted
