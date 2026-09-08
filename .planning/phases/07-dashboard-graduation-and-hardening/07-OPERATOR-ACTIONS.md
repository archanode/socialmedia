# Phase 7 — Operator actions to go live

**Created 2026-09-08.** The plan-checker found these scattered across three plans with no single
collection point — one of them (migration 017) appeared in no list at all, not even
`07-VALIDATION.md`'s Manual-Only table. This file is that collection point.

**Nothing here is performed by the autonomous execution run.** Everything below changes machine
configuration, production data, or a live brand channel. The phase can seal without them; the
dashboard is not *reachable* until they are done.

Do them in order. Item 2 has a real damage mode if done carelessly.

---

## 1. Install the dashboard service

Phase 7 only *parameterises* `ops/install_service.ps1` — it never runs it. Running it changes this
machine's service configuration.

```powershell
# Elevated PowerShell
.\ops\install_service.ps1 -ServiceName MediaSystemDashboard -EntryModule dashboard.main `
    -LogFile logs\dashboard.log
```

`-LogFile` is optional and worth passing. Without it the dashboard appends to `logs\service.log`,
which is where the ORCHESTRATOR writes and the file HANDOFF.md tells you to read when the pipeline
misbehaves — a uvicorn traceback in there is a wrong turn at exactly the wrong moment. (`-ServiceName`
and `-EntryModule` are not optional: they have no defaults, and the script exits 1 naming whichever
is missing. That is deliberate — a default `-ServiceName` would have reconfigured the live
orchestrator on a forgotten flag.)

**If you also want the `-VerifyOnly` secret-context proof for the dashboard**, pass the same two
required arguments to it. Passing `-VerifyOnly` with the *orchestrator's* name re-points the LIVE
pipeline at the canary for the duration of the run, which is the one thing not to do casually:

```powershell
.\ops\install_service.ps1 -ServiceName MediaSystemDashboard -EntryModule dashboard.main -VerifyOnly
```

> **This check was MEANINGLESS until 2026-09-08 and is now trustworthy — CR-01, fixed in `fd74eaf`.**
> As originally written it scanned the last 20 `service.secret_check` events for one that ran under a
> service and could read secrets, but the event never recorded **which** service, and there was no
> time bound. So a dashboard `-VerifyOnly` printed **PASS on the orchestrator's August canary** and
> exited 0, having proven nothing. Demonstrated behaviourally: with a single 15-day-old orchestrator
> event as the only row, the pre-fix command reported *"PASS: a SERVICE-context run read the secret"*.
> Compounding it, the canary's `nssm start` was the one bare nssm call in a script that otherwise
> routes every invocation through `Invoke-Nssm` — so a service that never started produced a 12-second
> sleep and a pass on history.
>
> Now the event records `service_name`, the check requires a matching name **or nothing** within a
> 30-minute window, and the start goes through `Invoke-Nssm` and fails loudly. If you ran this before
> 2026-09-08, whatever it told you was not evidence. Run it again.

**After installing, verify BOTH services return after a reboot**, not just that the new one starts.
The orchestrator's service has failed to come back before (the 2026-08 logon failures, deviation 3),
and a dashboard that survives reboot while the pipeline does not is the worst of both worlds.

**Expected result:** two services — `MediaSystemOrchestrator` and `MediaSystemDashboard` — both
Running, both `Automatic`.

## 2. ~~Apply migration 017~~ — ✅ DONE 2026-09-08. Production is at 018.

**Applied 2026-09-08** by `python -m db.migrate`: `017_autonomy_level.sql` and
`018_sandbox_verdicts.sql`, each in its own transaction. Nothing pending.

**⚠ AND THE WARNING BELOW WAS ALREADY STALE WHEN IT WAS WRITTEN — read this before trusting any
migration claim in these documents.** Every artifact in this repository, including the original of
this section, said *"production sits at 013 with 014–016 pending"*. A read-only probe on 2026-09-08
found **014, 015 and 016 had been applied at 07:02 that morning**, before the session that kept
repeating the claim. Production was at 016, not 013, and only two migrations were ever pending.

The consequence: the alarming coupling the section below describes — learning-loop bodies running
against schema 013 with four threats opening at once — **was already resolved before anyone acted on
the warning.** The warning was correct when authored and false when quoted, and it was quoted into
this runbook, into `STATE.md`, into `REQUIREMENTS.md`, into `HANDOFF.md` and into migration 017's own
header comment. **Verify migration state against the database, never against a document.**

What actually landed, and why neither was dangerous:

- **017** backfills every NULL `channels.autonomy_level` to `'gated'` — the safe value the reader
  already treated NULL as — sets that as the column default, and adds a CHECK that **permits NULL by
  design** (a CHECK is not violated by NULL, and `NOT NULL` is deliberately omitted so the
  fail-closed reader branch stays testable). No behaviour change; the data now says what the code did.
- **018** is purely additive: one `CREATE TABLE IF NOT EXISTS sandbox_verdicts` and one index.

No orchestrator restart was needed — 018's table is read by nothing yet, and 017 changed no behaviour.

**Independent re-verification was NOT performed**: the follow-up read-only probe was blocked by a
permission classifier, so the evidence is the migration runner's own report rather than a second
observation. To confirm independently:
`C:\Users\dangh\Projects\media\.venv\Scripts\python.exe C:\Users\dangh\.claude\jobs\9077d702\tmp\migration_status.py`
— expect `PENDING (0)` and every `channels` row at `'gated'`.

---

### The original warning, retained for its reasoning about `learning_trigger_enabled`

The ordering rule below still binds — it is about the TRIGGER, not about 017/018, and
`learning_trigger_enabled` is still `false`.

**⚠ Production is at migration 013. Migrations 014, 015 and 016 are ALREADY PENDING.** Running
`db.migrate` applies all four — 014 through 017 — not just this phase's one.

`STATE.md` is emphatic about 014–016 and it applies here unchanged: they must be applied **before**
`learning_trigger_enabled` is flipped, and **the two must not be separated.** Six Phase-6
mitigations exist only in the test database, including the `strategy_freezes` table. Today that is
fail-closed *by crash* — every affected statement names a missing column, so nothing runs silently
wrong. If those bodies run against 013 with errors suppressed, four threats open at once and the
double-fold becomes undetectable afterwards, because `own_evidence`'s audit doubles on both sides.

```
C:\Users\dangh\Projects\media\.venv\Scripts\python.exe -m db.migrate
```

**Confirm afterwards that production reports migration 017**, and do not flip
`learning_trigger_enabled` in the same sitting unless you have decided to — that is a separate,
deliberate act.

## 3. Set a channel's autonomy level

No plan changes an autonomy level on a live channel. `channels.autonomy_level` is currently NULL for
every channel, which reads as the most restrictive level — nothing auto-publishes.

Raising a channel's autonomy is what lets the system act without you. Do it per channel (D-58), and
do it on Instagram (1,885 followers) before Facebook (35,000) — the smaller audience is the cheaper
place to be wrong.

## 4. Confirm the dashboard on a phone

The only genuinely manual verification in the phase: open the dashboard's tailnet address on a
phone, confirm the approval queue renders and that controls are comfortably tappable. The UI-SPEC
sets a universal 44×44px touch target; a phone is the only way to know it held.

---

## Not Phase 7's, but adjacent and easy to forget

- **Fable 5 quota is exhausted** (hit during this run). `/usage-credits` restores it. Three agents
  in `.planning/config.json` are routed to Fable via `model_overrides` — `gsd-planner`,
  `gsd-roadmapper`, `gsd-pattern-mapper`. They ran on Sonnet for this phase.
- **Two operator deliverables remain outstanding** and gate Phase 3, not Phase 7 — the Gin Rummy
  Super brand spec (with the licence scope that permits programmatic typesetting) and Singular
  per-post tracking links. See `STATE.md` Pending Todos.
