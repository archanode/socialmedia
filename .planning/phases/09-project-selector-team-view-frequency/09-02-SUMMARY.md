---
phase: 09-project-selector-team-view-frequency
plan: 02
subsystem: db
tags: [migration, governance, provenance, pytest]

requires: []
provides:
  - "db/migrations/019_frequency_override.sql -- frequency_overrides table with value/reason/author/timestamp per D-64 and the provenance CHECK per D-65"
  - "strategy/frequency.py stub -- FREQUENCY_OVERRIDE_TABLE and HUMAN_DIRECTED constants"
  - "tests/test_frequency_override_migration.py -- three-way agreement (migration text, live constraint, Python constant)"
affects: [09-05, 09-06]

actuals:
  tokens: unknown
  tasks: 3
  commits: 1

key-files:
  created:
    - db/migrations/019_frequency_override.sql
    - strategy/frequency.py
    - tests/test_frequency_override_migration.py
  modified:
    - .planning/REQUIREMENTS.md

key-decisions:
  - "REQ-033 names three provenance classes (measured, synthetic, human-directed) instead of the original binary (D-65)."
  - "Supersession-by-new-row storage shape settled here so 09-05's business logic never UPDATEs."

# NOTE: this SUMMARY was written retroactively on 2026-09-11 during the
# full-system review session; the code shipped in commit 18e9cb7 without one.
---

Migration 019 and the frequency constants landed with the three-way agreement
test (migration CHECK text ↔ live pg_constraint ↔ HUMAN_DIRECTED constant),
following migration 018's established discipline. Executed before this SUMMARY
was written; verified against the tree and the test suite on 2026-09-11.
