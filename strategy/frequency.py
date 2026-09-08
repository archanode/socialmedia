"""
D-64's override table, and D-65's third provenance class.

This module carries only the two constants Plan 09-05's writer and Plan
09-06's dashboard route both need to agree on with migration 019 and with
each other -- `FREQUENCY_OVERRIDE_TABLE` and `HUMAN_DIRECTED`. The business
logic itself -- `set_frequency_override` (the one writer, validating against
the exploration-band arithmetic before it writes anything) and
`resolve_effective_frequency` (the calendar's read, "most recent row for this
channel, else the cascade's own `posts_per_week`") -- is Plan 09-05's job.
That plan EXTENDS this file; it does not replace it, so the constants below
stay the single place both the schema-agreement test and the future writer
import from.

`HUMAN_DIRECTED` is the Python-side leg of REQ-033's (D-65) three-way
agreement: migration 019 declares `CHECK (provenance IN ('human-directed'))`
by name (`frequency_overrides_provenance_vocabulary`), the live constraint
enforces it, and this constant is what a writer actually passes. All three
are compared directly in `tests/test_frequency_override_migration.py`, the
same discipline `sandbox.gates.SANDBOX_PROVENANCE` established for 018.
"""

from __future__ import annotations

#: The table migration 019 creates. Named here so a caller never has to spell
#: the table name as a string literal at a second call site.
FREQUENCY_OVERRIDE_TABLE = "frequency_overrides"

#: REQ-033's (D-65) third provenance class: an operator decided this value
#: directly, as opposed to MEASURED (the world did it) or SYNTHETIC (the
#: system imagined it). This is the one value `frequency_overrides.provenance`
#: is ever allowed to hold -- every row in this table is human-directed.
HUMAN_DIRECTED = "human-directed"
