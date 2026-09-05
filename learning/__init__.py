"""
The learning tier's write paths. Built in Phase 5, called from Phase 6.

Today this package holds exactly one module, `scorecards`, and it holds it
EARLY on purpose. REQ-007's rule is "no agent other than Growth & Analytics has
write access to `agent_scorecards` or `post_scores`", and the only version of
that rule which is checkable from the first row ever written is one that exists
before the first row. A single-writer chokepoint added after Phase 6's scorer
would be a chokepoint added after the code that would have needed to route
through it -- which is how a chokepoint becomes one path among several.

Nothing here makes a model call, and nothing here may. Grading is a measurement
Growth performs on external KPIs (REQ-007); this package is where the result of
that measurement becomes a row.
"""

from __future__ import annotations
