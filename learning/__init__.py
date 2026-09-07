"""
The learning tier: the governed write paths, and the governed reads.

`scorecards` was built in Phase 5 and held EARLY on purpose. REQ-007's rule is
"no agent other than Growth & Analytics has write access to `agent_scorecards`
or `post_scores`", and the only version of that rule which is checkable from the
first row ever written is one that exists before the first row. A single-writer
chokepoint added after Phase 6's scorer would be a chokepoint added after the
code that would have needed to route through it -- which is how a chokepoint
becomes one path among several.

Phase 6 (plan 06-01) added three siblings, and one of them is governed more
tightly than `scorecards` is:

    scoring     REQ-004's maturation gate and REQ-020's percentile/log/
                winsorize composite. Writes `post_scores` THROUGH
                `scorecards.write_post_score`, never around it.
    posteriors  the ONLY writer of `posteriors` AND the only reader of its
                statistical columns.
    playbook    the ONLY writer of `playbook` AND the only reader of its
                statistical columns.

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
`post_scores`, `posteriors` and `playbook` (verified 2026-09-06).

Nothing here makes a model call, and nothing here may. Grading is a measurement
Growth performs on external KPIs (REQ-007); this package is where the result of
that measurement becomes a row.
"""

from __future__ import annotations
