"""
The generation-backend fake.

EVERY SHAPE IN THIS FILE IS A PLACEHOLDER `[M]`.

Read that literally. No generation provider's request or response has been
transcribed by this project yet: SPIKE-001 is the spike that fetches Higgsfield's
live API and pricing, and CLAUDE.md already flags Higgsfield tier pricing as
`[M]` needing live verification. Writing a confident-looking `{"data": {"job_id":
..., "status": "processing", "progress": 0.4}}` here would fabricate exactly the
kind of precision D-08 forbids -- and it would be worse than useless, because
Phase 3 would code against it and only discover the mismatch against a live
endpoint.

So the shape below is minimal on purpose. It carries only what the PORT needs to
be a meaningful contract (a submit that returns a handle, a poll that resolves
it), and it announces its own provisionality in the payload itself: every
response includes `"_shape": "PLACEHOLDER"`. A caller that ends up depending on
these keys will find that marker in its own logs.

What IS load-bearing here, independent of the shapes
-----------------------------------------------------
The failure behaviour. Generation is the slowest, most expensive and most
timeout-prone external call in the system, and `partial_write` -- a job accepted
with no usable id -- is a genuinely observed failure class for async media APIs.
Those four modes are real regardless of which provider wins, which is why this
fake is worth having before its shapes are known.
"""

from __future__ import annotations

import itertools

from connectors.fakes.base import FakeAdapterBase
from connectors.ports import FailMode, PlatformError

__all__ = ["FakeGenerationBackend"]


class FakeGenerationBackend(FakeAdapterBase):
    """A GenerationPort implementation with no transport and no pinned shapes."""

    # PLACEHOLDER: no provider error body has been transcribed. The payload says
    # so rather than guessing a code, so a caller that switches on
    # `payload["error"]["code"]` fails visibly here instead of silently later.
    error_payload = {"error": "PLACEHOLDER_provider_error"}
    error_status = None

    def __init__(self, fail_mode: FailMode = "none") -> None:
        super().__init__(fail_mode)
        self._ids = itertools.count(1)
        self.submitted: dict[str, dict] = {}

    def submit(self, request: dict) -> dict:
        self._record("submit", request=request)
        self._fail_if_configured()

        if self._partial:
            # Accepted-looking, unusable. The caller cannot poll this.
            return {"_shape": "PLACEHOLDER", "data": {"job_id": None, "status": "queued"}}

        job_id = f"fake-job-{next(self._ids)}"
        self.submitted[job_id] = dict(request)
        return {"_shape": "PLACEHOLDER", "data": {"job_id": job_id, "status": "queued"}}

    def poll(self, job_id: str) -> dict:
        self._record("poll", job_id=job_id)
        self._fail_if_configured()

        if self._partial:
            # "Done", with nothing to fetch.
            return {
                "_shape": "PLACEHOLDER",
                "data": {"job_id": job_id, "status": "succeeded", "asset_url": None},
            }

        if job_id not in self.submitted:
            # Unknown handles are an error, not an empty result: a poll loop
            # that treats "no such job" as "not ready yet" spins forever.
            raise PlatformError(
                f"unknown job_id {job_id!r}", payload={"error": "PLACEHOLDER_not_found"}
            )

        return {
            "_shape": "PLACEHOLDER",
            "data": {
                "job_id": job_id,
                "status": "succeeded",
                "asset_url": f"placeholder://asset/{job_id}",
            },
        }
