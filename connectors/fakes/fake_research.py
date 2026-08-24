"""
The research-backend fake.

EVERY SHAPE IN THIS FILE IS A PLACEHOLDER `[M]`, for the same reason as
`fake_generation.py`: no research source has been transcribed yet. What the
research port will actually sit in front of is still open -- competitor scraping,
TikTok's Creative Center Top Ads database (which CONTEXT notes a Business account
unlocks, useful for research even though it grants no publishing access `[V]`),
or a paid signal API. Inventing one's response body now would pin the port to a
source that has not been chosen.

Two things here are NOT placeholders and are worth stating
----------------------------------------------------------
1. `fetch` returns a RESULT SET, not a single item, and the envelope carries the
   query back. Research results are worthless without knowing what was asked --
   `research_findings` in §B5 stores the query alongside the finding for exactly
   this reason, and a port that dropped it would make provenance unreconstructable.

2. The `partial_write` mode returns a well-formed envelope with `results: []`
   and a null id. That is the shape of the most dangerous research failure: a
   scrape whose selectors broke returns 200 with nothing in it, and a caller
   that treats empty-as-normal silently stops learning. This is the failure that
   would otherwise show up months later as "the trend signals table stopped
   growing and nobody noticed" -- the same silent-stall class the outbox's
   generation counter exists to catch.
"""

from __future__ import annotations

import itertools

from connectors.fakes.base import FakeAdapterBase
from connectors.ports import FailMode

__all__ = ["FakeResearchBackend"]


class FakeResearchBackend(FakeAdapterBase):
    """A ResearchPort implementation with no transport and no pinned shapes."""

    # PLACEHOLDER: no source's error body has been transcribed.
    error_payload = {"error": "PLACEHOLDER_source_error"}
    error_status = None

    def __init__(self, fail_mode: FailMode = "none", results_per_query: int = 3) -> None:
        super().__init__(fail_mode)
        self._ids = itertools.count(1)
        self.results_per_query = results_per_query

    def fetch(self, query: dict) -> dict:
        self._record("fetch", query=query)
        self._fail_if_configured()

        if self._partial:
            return {
                "_shape": "PLACEHOLDER",
                "data": {"query_id": None, "query": dict(query), "results": []},
            }

        query_id = f"fake-query-{next(self._ids)}"
        return {
            "_shape": "PLACEHOLDER",
            "data": {
                "query_id": query_id,
                # Echoed back: a finding without its question is not evidence.
                "query": dict(query),
                "results": [
                    {
                        "id": f"{query_id}-{i}",
                        "source": "PLACEHOLDER",
                        "summary": f"placeholder result {i} for {query!r}",
                    }
                    for i in range(1, self.results_per_query + 1)
                ],
            },
        }
