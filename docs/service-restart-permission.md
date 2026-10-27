# Letting the build harness restart the orchestrator

Operator, 2026-09-27: *"i want to grant you the ability to restart the service,
and for you to automatically restart it after every update or anytime it needs
restarting."*

Until then every deploy needed a human to run a command in an elevated prompt.
Over two days that happened six times, and twice the service sat on stale code
for hours — including one stretch where the running build had a duplicate
detector that could not tell two puzzle cards apart.

## The grant

Run **once**, from an **elevated** PowerShell:

```powershell
sc.exe sdset MediaSystemOrchestrator "D:(A;;CCLCSWRPWPDTLOCRRC;;;SY)(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;BA)(A;;CCLCSWLOCRRC;;;IU)(A;;CCLCSWLOCRRC;;;SU)(A;;RPWPLCRC;;;S-1-5-21-1910712111-1150405571-513378560-1001)"
```

That is the service's existing descriptor with **one ACE appended** for
`mobiledesk\dangh`. Verify it took:

```powershell
sc.exe sdshow MediaSystemOrchestrator
```

## What the new ACE grants, and what it deliberately does not

`RPWPLCRC` is four rights:

| | | |
|---|---|---|
| `RP` | `SERVICE_START` | start it |
| `WP` | `SERVICE_STOP` | stop it |
| `LC` | `SERVICE_QUERY_STATUS` | see whether it is running |
| `RC` | `READ_CONTROL` | read this descriptor |

**`DC` (`SERVICE_CHANGE_CONFIG`) is not in that list and must never be added.**
This service runs as `LocalSystem`. Anyone who can change its configuration can
point `binPath` at any executable and have Windows run it as SYSTEM on the next
start — that is not "restart the service", it is a local privilege escalation
with a service manager doing the work. `WD`/`WO` (write the DAC, take ownership)
are out for the same reason: either one is `DC` with an extra step.

Administrators keep full control, which is where the ability to change
configuration belongs.

## What it does NOT change about the trust model

The harness could already put code into production — it writes the repo, and the
operator restarts. This removes the human step, not the human's exposure. What
it genuinely removes is the *pause*: a moment where somebody notices that new
code is going live.

That pause has caught things. In the session that produced this document, a
first attempt at loosening the chroma-key threshold was committed and then
reverted after a guard test refused it; a recorded reason was mangled by shell
expansion and had to be corrected; and a test written to prove a cause refuted
it instead. None of those reached production, but the gap between commit and
restart is where two of them were noticed.

So the replacement for the pause is that `restart_orchestrator`:

* **refuses while work is in flight** rather than warning. A generation killed
  mid-render is money already spent — item 173 was lost that way to a
  ten-second vendor blip on 2026-09-25.
* **confirms the new build is actually running** by waiting for a fresh
  `orchestrator.started` event and comparing the sha. An exit code of 0 means
  the service manager accepted the request, not that the process came back on
  the code you meant. That distinction is the entire subject of the
  `orchestrator.stale_build` check.
* **requires a reason**, recorded as `orchestrator.restarted`. An unattended
  process restarting a service with no account of why is what
  `ops/regenerate.py` and `ops/publish_recover.py` both refuse to permit.

## Who may call it

**The build harness may.** A supervised session, deploying code it wrote and
tested, with every action in a transcript.

**The maintainer may not.** Its charter says so — *"It does NOT commit to main
and does NOT restart the service"* — and the argument is measured. Four defects
were fixed by that agent's loop on 2026-09-23 and the diagnosis was wrong on
three of them at first pass. An unattended agent that can both patch and restart
can put its own wrong diagnosis into production between two alerts, and the step
after "restart the service" here is "publish to real brand accounts".

**It became a lock on 2026-10-27.** The full-auto change of 2026-10-02 (9569f45)
let the maintainer commit its own patches, which the operator chose, and also
restart the service after a patch and on a stale build, which nobody had argued
for. The operator kept the ban: the restart calls were removed from
`maintenance/autofix.py`, and a committed patch is now reported as RESTART NEEDED
until a human or a supervised session restarts. The lock is
`tests/test_service_control.py::test_the_maintainer_cannot_reach_the_restart`,
which fails if any module in `maintenance/` imports `ops.service_control`.

## Undoing it

Restore the original descriptor — the same string without the trailing ACE:

```powershell
sc.exe sdset MediaSystemOrchestrator "D:(A;;CCLCSWRPWPDTLOCRRC;;;SY)(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;BA)(A;;CCLCSWLOCRRC;;;IU)(A;;CCLCSWLOCRRC;;;SU)"
```

`restart_orchestrator` then fails with a refusal naming this file, and deploys
go back to needing an elevated prompt.
