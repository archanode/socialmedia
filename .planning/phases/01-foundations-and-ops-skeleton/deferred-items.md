# Deferred items — Phase 01

Out-of-scope discoveries logged during execution. Not fixed by the discovering plan.

---

## D-ITEM-01: `clean_ops_tables` TRUNCATEs a SHARED remote database — concurrent test runs destroy each other

**Found during:** plan 01-05 execution, 2026-08-24.
**Owner:** `tests/conftest.py` (created by plan 01-01). Not fixed here per the scope boundary — the
file belongs to another plan and plan 01-03 was actively editing the test tree at the time.

### What happened

The plan's verification command failed once with:

```
tests/test_structured_output.py::test_every_invocation_carries_the_schema_the_budget_and_dont_ask
IndexError: list index out of range     # stage_ids was empty
run_and_stage = (<psycopg.Connection ...>, 1, [])
```

`create_run` had returned a run id, but the `pipeline_stages` rows for that run had vanished before
the very next `SELECT`. Three consecutive re-runs then passed (`28 passed` each time), so the failure
is a race, not a defect in the code under test.

### Root cause

`tests/conftest.py::clean_ops_tables` runs:

```sql
TRUNCATE dead_letter, pipeline_stages, pipeline_runs, events RESTART IDENTITY CASCADE
```

against the **single shared Supabase instance**. There is no local Postgres in this architecture
(Docker rejected by D-19, Supabase is the only Postgres by D-01/D-04), so every test process on every
machine points at the same database. Two pytest processes running at once — which is exactly what
wave-based parallel plan execution produces, and what happened here with plan 01-03 running
concurrently — will truncate each other's rows mid-test.

### Why this matters beyond one flaky run

The isolation-by-truncation choice is deliberate and well-reasoned (documented in `conftest.py`: the
crash-resume proof needs genuinely COMMITTED state, so the usual wrap-in-a-transaction-and-roll-back
trick would make that test vacuous). The choice is right. What is missing is that it assumes a single
test process, and nothing enforces that assumption. The failure mode is the worst kind: intermittent,
unreproducible on re-run, and it looks like a bug in whichever test happened to lose the race.

### Suggested fixes (for whoever owns this)

1. **A cross-process mutex around the whole session.** `pg_advisory_lock` on a fixed key, taken in the
   session-scoped fixture and held for the run. Serialises test processes instead of letting them
   interleave. `db/migrate.py` already uses this pattern for the migration runner.
2. **Per-process row namespacing.** Tag rows with a run-scoped discriminator and delete by that tag
   rather than truncating. Preserves parallelism but touches the schema.
3. **Refuse to start if another suite is running.** Cheapest and most honest: an advisory `try_lock`
   that fails the session with a clear message rather than corrupting a peer's data.

Option 1 is the smallest change consistent with the existing code.

### Impact on plan 01-05's results

None of 01-05's reported numbers depend on the race. Final state after the incident:
`130 passed` for the plan's four test files, and the two DB-touching files passed 3/3 consecutive
clean runs afterwards.
