---
phase: 09-project-selector-team-view-frequency
plan: 06
subsystem: dashboard
tags: [frequency-override, calendar, csrf, d-63.2]

requires:
  - "09-04: the Team view's nav/base plumbing"
  - "09-05: set_frequency_override / resolve_effective_frequency"
provides:
  - "POST /frequency/{channel_id}/override -- CSRF-protected, caught by the live route-table walker"
  - "The Frequency tab -- override age surfaced wherever the effective value shows"
  - "orchestrator/stages/strategy_stage.py::run_calendar override seam -- effective frequency resolved once per channel after plan_from_constraints; the cascade's own posts_per_week stays visible alongside, never overwritten (D-63.2)"
affects: [09-07]

actuals:
  tokens: unknown
  tasks: 3
  commits: 1

key-files:
  created:
    - dashboard/routes/frequency.py
    - dashboard/templates/frequency.html
    - dashboard/templates/frequency_section.html
    - tests/test_dashboard_frequency.py
  modified:
    - dashboard/templates/base.html
    - dashboard/app.py
    - orchestrator/stages/strategy_stage.py
    - tests/test_strategy_cycle.py

# NOTE: retroactive SUMMARY, written 2026-09-11 during the full-system review;
# code shipped in commit cc597c6 without one.
---

One resolution path for a channel's effective posting frequency: cascade value
unless overridden, both visible, proven both ways in tests rather than assumed
from the seam existing.
