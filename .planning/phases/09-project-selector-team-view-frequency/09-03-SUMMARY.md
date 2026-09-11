---
phase: 09-project-selector-team-view-frequency
plan: 03
subsystem: dashboard
tags: [asset-scope, leakage-audit, d-66]

requires:
  - "09-01: dashboard/asset_scope.py (the selector seam, reused unchanged)"
provides:
  - "ops/graduation.py::channel_autonomy_rows carries asset_id; /graduation scoped, two-asset containment tested"
  - "ops/submit.py::pending_approval_rows scoped through the same seam; /approvals two-asset-tested"
  - "Health and Backups surfaces visibly labeled portfolio-wide (D-66)"
affects: [09-07]

actuals:
  tokens: unknown
  tasks: 3
  commits: 3

key-files:
  modified:
    - ops/graduation.py
    - dashboard/routes/graduation.py
    - ops/submit.py
    - dashboard/routes/approvals.py
    - dashboard/templates/graduation.html
    - dashboard/templates/approvals_queue.html
    - dashboard/templates/health_section.html
    - dashboard/templates/backups_section.html
    - tests/test_dashboard_graduation.py
    - tests/test_dashboard_approvals.py

key-decisions:
  - "channel_autonomy_rows gained asset_id in the SELECT (the one read D-66 said could not be scoped without a SQL change)."
  - "Health/Backups stay unscoped BY DESIGN and now say so on every surface, including the composed home page."

# NOTE: retroactive SUMMARY, written 2026-09-11 during the full-system review;
# code shipped in commits 692d6b6, ee8ff75, 94f388c without one.
---

D-66's leakage audit is closed: the two remaining genuinely-unscoped reads are
scoped through 09-01's proven seam, and the two views that stay portfolio-wide
on purpose are labeled rather than silent. No new pattern invented.
