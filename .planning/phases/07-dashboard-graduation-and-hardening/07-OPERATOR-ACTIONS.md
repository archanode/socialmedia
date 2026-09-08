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

## 2. Apply migration 017 — READ THIS BEFORE RUNNING IT

Migration 017 adds the `channels.autonomy_level` CHECK constraint and its vocabulary. It is written
and tested **against the test database only**.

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
