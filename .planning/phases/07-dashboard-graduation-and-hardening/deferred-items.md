# Phase 7 — deferred items

Out-of-scope discoveries logged rather than fixed, per the executor scope boundary.

---

## From 07-04 (backup restore-and-verify), 2026-09-08

Two permanent tripwires in `tests/test_permission_discipline.py` were RED when 07-04 ran
its regression sweep. **Neither is caused by 07-04** — both come from sibling Wave-2 work
still in flight in the shared working tree, so 07-04 logged them instead of editing files
another plan owns.

| Test | Failure | Owner |
|------|---------|-------|
| `test_no_forbidden_permission_mode_appears_in_production_code` | `publish/orchestrator.py: 'auto'` — a forbidden permission-mode literal. Last touched by `ca2cdfe feat(07-02)`. | 07-02 |
| `test_the_production_package_list_covers_every_package_on_disk` | `dashboard` is a Python package on disk that no scan in that file reaches. Introduced by `79fd088 feat(07-01)`. | 07-01 |

**Why the second one matters more than it looks.** The test's own message says it: adding
`dashboard` to `PRODUCTION_PACKAGES` is what makes the REQ-003 automated-engagement scan,
the REQ-010 permission-mode scan and the SQL-composition scan reach that package at all.
Until it is listed, the dashboard — a package that takes network input and writes to
`publications` — is outside every one of those checks while the suite reports green on
them. That is the exact "silence is what plan 02-01's `publish/` gap was made of" failure
the drift check exists to prevent.

**Note on the first one:** `'auto'` may well be an autonomy-level vocabulary value (D-58)
rather than a Claude Agent SDK permission mode, in which case the fix is to narrow the
scan, not to rename the value. Whoever closes it should establish which it is rather than
assuming — silently widening an allowlist to make a REQ-010 tripwire pass is the failure
mode that tripwire exists to catch.

**One thing 07-04 DID fix rather than defer**, because 07-04 caused it:
`test_the_known_secret_list_covers_every_entry_constant_in_production` went red on
`supabase_db_url_test`, which `ops/backup.py` now reads as production code. Added to
`ops/store_secret.KNOWN` in the same commit.
