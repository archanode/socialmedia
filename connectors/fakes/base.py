"""
The failure-injection machinery every fake shares (D-09).

Why this is shared rather than copied into each fake
----------------------------------------------------
Four fakes, four fail modes. Written out by hand that is sixteen branches, and
the failure mode of hand-written duplication is not that it is verbose -- it is
that one of the four quietly ends up implementing three modes instead of four,
and nothing says so. `tests/test_fakes.py` parametrizes over
FAIL_MODES x every fake precisely to make such an omission a test failure, and
this base class is what makes passing that matrix the default rather than an
achievement.

Note the one thing this class does NOT do: decide what a partial write looks
like. `partial_write` is a 200-shaped body with a missing id, and what "the id"
is differs per platform (`publish_id`, `job_id`, `approval_id`). Each fake
supplies its own, from its own transcribed shape. Centralizing that would mean
inventing a generic response envelope, which is exactly the "fake that invents
its own shape proves nothing" failure D-08 names.
"""

from __future__ import annotations

from typing import Any

from connectors.ports import FAIL_MODES, FailMode, PlatformError


class FakeAdapterBase:
    """
    Base for every fake in this package.

    `fail_mode` is a constructor argument and is never mutated afterwards: the
    code under test must not be able to tell a configured fake from a live
    adapter having a bad day, and a settable flag invites a test to flip it
    mid-run, which is a thing no real platform does.

    `calls` records every invocation, in order, for assertion.
    """

    #: Overridden per fake -- the platform's own error body for the 4xx mode.
    error_payload: dict[str, Any] = {}
    #: Overridden per fake -- the HTTP status where one has actually been
    #: observed, None where it has not. Do not invent one.
    error_status: int | None = None

    def __init__(self, fail_mode: FailMode = "none") -> None:
        if fail_mode not in FAIL_MODES:
            # Rejecting an unknown mode loudly matters more than it looks: a
            # typo'd `fail_mode="timout"` would otherwise silently configure a
            # fake that never fails, and the test asserting failure handling
            # would pass while exercising the happy path.
            raise ValueError(
                f"unknown fail_mode {fail_mode!r}; expected one of {FAIL_MODES}"
            )
        self.fail_mode: FailMode = fail_mode
        self.calls: list[dict[str, Any]] = []

    # -- internals used by every fake ---------------------------------------

    def _record(self, method: str, **kwargs: Any) -> None:
        """
        Record the call BEFORE any failure is raised.

        Deliberate: a timed-out request is one the platform may well have
        processed. A fake that only recorded successful calls would model a
        world in which failures never have side effects, which is the false
        assumption the whole outbox primitive exists to defend against.
        """
        self.calls.append({"method": method, **kwargs})

    def _fail_if_configured(self) -> None:
        """Raise for the three raising modes. `partial_write` returns instead."""
        if self.fail_mode == "timeout":
            raise TimeoutError("simulated platform timeout")
        if self.fail_mode == "4xx":
            raise PlatformError(
                "simulated platform rejection",
                payload=self.error_payload,
                status=self.error_status,
            )
        if self.fail_mode == "network_reset":
            raise ConnectionResetError("simulated ambiguous network reset")

    @property
    def _partial(self) -> bool:
        return self.fail_mode == "partial_write"
