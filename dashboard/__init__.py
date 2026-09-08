"""
The operator's dashboard: a second FastAPI service, beside the orchestrator.

D-56: this runs as its OWN NSSM service (`MediaSystemDashboard`), separate from
`MediaSystemOrchestrator` and its APScheduler loop. Sharing a process would mean
every dashboard restart -- shipping a UI fix, say -- restarts the pipeline, and
an unhandled exception in a web handler could take the scheduler down with it.
On an unattended box that is the failure mode you least want.

Two consequences this package is built around:

* **No shared in-memory state with the orchestrator.** Everything shown here
  comes from Postgres, which is correct anyway: Supabase is the system of
  record.
* **The health panel must report the ORCHESTRATOR's build, not its own** -- a
  dashboard reporting its own version would show green while the pipeline ran an
  hour-old build. That is 07-04's problem, recorded here because it is the
  defect this process split introduces.

This package is a CALLER of the business logic, never a home for it. Anything
that decides something belongs below both surfaces -- in `ops/` or `publish/` --
so the scheduled pipeline and the dashboard reach the same code, not two copies
of it.
"""
