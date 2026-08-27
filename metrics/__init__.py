"""
The metrics warehouse: our own copy of numbers the platforms will delete.

REQ-016 in one sentence -- Instagram retains Insights for only 90 days `[V]`, so
a number we did not store before day 90 is a number that no longer exists
anywhere. `metrics_timeseries` is therefore the system of record, and
`metrics/collector.py` is what keeps it that way.
"""

from __future__ import annotations

__all__: list[str] = []
