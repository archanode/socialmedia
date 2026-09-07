"""
The learning tier: the governed write paths, and the governed reads.

`scorecards` was built in Phase 5 and held EARLY on purpose. REQ-007's rule is
"no agent other than Growth & Analytics has write access to `agent_scorecards`
or `post_scores`", and the only version of that rule which is checkable from the
first row ever written is one that exists before the first row. A single-writer
chokepoint added after Phase 6's scorer would be a chokepoint added after the
code that would have needed to route through it -- which is how a chokepoint
becomes one path among several.

Phase 6 added five siblings across four plans, and two of them are governed more
tightly than `scorecards` is:

    scoring     (06-01, 06-02, 06-05) REQ-004's maturation gate, REQ-020's
                percentile/log/winsorize composite, REQ-019's two total
                exclusions, the reward pool, and the own-evidence a set of
                scored publications carries. Writes `post_scores` THROUGH
                `scorecards.write_post_score`, never around it.
    posteriors  (06-01, 06-03) the ONLY writer of `posteriors` AND the only
                reader of its statistical columns. Also REQ-022's hierarchical
                shrinkage and the confidence bandit.
    playbook    (06-01) the ONLY writer of `playbook` AND the only reader of its
                statistical columns.
    evidence    (06-02) REQ-005's variance-derived stopping rule, and
                `OwnEvidence` -- a closed type carrying no blended parameters,
                constructible in one place, so "gate on our own observations" is
                a shape the API has rather than a rule a caller follows.
    step_change (06-04) REQ-024's rolling-median break detection, the
                cross-asset classification and the durable freeze state.
    agent_kpis  (06-05) REQ-007's scorecards, computed. The caller
                `scorecards`' access control was built ahead of, and the one
                place this package's Growth-row absence is recorded rather than
                routed around.

That second clause is REQ-006, and it does NOT apply to `scorecards`. REQ-007
restricts WHO WRITES, so reads there stay legal everywhere and a read ban would
have been routed around within a week. REQ-006 restricts HOW A BELIEF MAY BE
READ -- "no code path may read a playbook entry as a boolean" -- and a typed
accessor nothing is forced to use guarantees nothing. Both halves are scanned by
`tests/test_playbook_writer.py`, whose docstring carries the argument in full.

Nothing here makes a model call, and nothing here may. Grading is a measurement
Growth performs on external KPIs (REQ-007); this package is where the result of
that measurement becomes a row.

Nothing here has ever run against real data. Production holds zero rows in
`post_scores`, `posteriors` and `playbook` (re-verified 2026-09-07).
"""

from __future__ import annotations
