---
phase: 09-project-selector-team-view-frequency
plan: 07
subsystem: tests
tags: [ast-scan, req-007, non-vacuity]

requires:
  - "09-01: tests/test_dashboard_writer.py (the scan itself, landed in wave 1 per the amended scope)"
  - "09-03, 09-04, 09-06: the new dashboard files the scan must provably reach"
provides:
  - "FLOOR 2 file-presence assertions: the scan corpus provably reaches dashboard/routes/team.py, dashboard/routes/frequency.py, learning/team_view.py by name"
  - "A violation re-planted in one of the NEW files went RED naming its line, then was reverted -- the rules proven on the code they were added for"
affects: []

actuals:
  tokens: unknown
  tasks: 2
  commits: 1

key-files:
  modified:
    - tests/test_dashboard_writer.py

# NOTE: retroactive SUMMARY, written 2026-09-11 during the full-system review;
# code shipped in commit e63774b without one.
---

The dashboard writer scan is now provably non-vacuous over the files Phase 9
added: FLOOR 2 asserts the corpus reaches them, and a planted violation in a
new file failed the scan by line before being reverted.
