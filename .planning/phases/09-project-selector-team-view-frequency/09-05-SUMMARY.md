---
phase: 09-project-selector-team-view-frequency
plan: 05
subsystem: strategy
tags: [frequency-override, req-012, req-033, d-64]

requires:
  - "09-02: migration 019 + strategy/frequency.py constants"
provides:
  - "strategy/frequency.py::set_frequency_override -- refuses {1,2,3,7} posts/week at the live exploration floor by calling the allocator's own band arithmetic; refuses a missing reason (D-64); INSERT-only supersession"
  - "strategy/frequency.py::resolve_effective_frequency -- most recent override plus its age, None when none exists"
affects: [09-06]

actuals:
  tokens: unknown
  tasks: 3
  commits: 1

key-decisions:
  - "The refused set is DERIVED from strategy.allocator.exploration_share at the live floor, never a hardcoded list -- change the floor in invariants.yaml and the refusal set moves itself (F-2)."
  - "Supersession via new row, never UPDATE -- the history is the audit trail."

key-files:
  modified:
    - strategy/frequency.py
  created:
    - tests/test_frequency_override.py

# NOTE: retroactive SUMMARY, written 2026-09-11 during the full-system review;
# code shipped in commit 48cf18d without one.
---

The override business logic landed on 09-02's constants: band-arithmetic
refusals that name the arithmetic, provenance-complete rows, and a resolver
that reports age so a stale override is visible for what it is.
