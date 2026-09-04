"""
The TikTok Creative Center fake -- grounded, unlike its predecessor.

Grounding
---------
`[V]` EVERY envelope this fake emits is loaded at construction time from
      `tests/fixtures/research/creative_center/`, which holds verbatim response
      bodies captured from the live anonymous surface on 2026-09-04. Nothing
      here is transcribed by hand and nothing is composed. `fake_research.py`
      next door is the counter-example and says so in its own first line --
      "EVERY SHAPE IN THIS FILE IS A PLACEHOLDER `[M]`" -- because when it was
      written no research source had been measured. One now has been.

      Loading from the files rather than copying them into this module is the
      load-bearing part: `tests/test_trend_velocity.py` asserts the emitted key
      set is a subset of the fixtures' key set, and a copy could drift from its
      original without either the copy or the test noticing.

Why the fail modes map the way they do
--------------------------------------
The base class's four modes were designed against publishing APIs, where the
dangerous shape is "a 200 with the id missing". A read-only research source has
no id, so the mapping needs stating rather than assuming:

  `none`           the observed 30-day envelope, three real hashtags.
  `partial_write`  THE OBSERVED EMPTY ENVELOPE -- HTTP 200, `items: []`,
                   `BaseResp.StatusCode: 0`, a perfectly well-formed success
                   containing nothing. This is `fake_research.py`'s documented
                   hazard, no longer hypothetical: it is what the live surface
                   actually returns for an unrecognised country code, and it is
                   the shape that shows up months later as "the trend_signals
                   table stopped growing and nobody noticed".
  `4xx`            the surface's REJECTION shape, which arrives as **HTTP 200**
                   carrying `{"code": 40101, "msg": "no permission"}`. The mode
                   is named for the semantic class, not the status line, because
                   this surface does not use the status line for refusals -- and
                   a fake that answered 403 here would have taught the client to
                   look in the wrong place.
  `timeout`        the transport raises, as the base class requires.
  `network_reset`  ditto.

Rate limiting is a SEPARATE constructor argument (`retry_after`), not a fail
mode, because `FailMode` is a closed Literal shared by every fake and a throttle
is not one of the five things it names.
"""

from __future__ import annotations

import json
import pathlib
from typing import Any

import httpx

from connectors.fakes.base import FakeAdapterBase
from connectors.ports import FailMode

__all__ = ["FIXTURE_DIR", "FakeCreativeCenter", "load_fixture"]

#: Where the captured envelopes live. Under `tests/` because they are test
#: fixtures; loaded from production-adjacent code only by this fake, which is
#: itself only ever constructed by tests.
FIXTURE_DIR = (
    pathlib.Path(__file__).resolve().parents[2]
    / "tests"
    / "fixtures"
    / "research"
    / "creative_center"
)

TRENDING_FIXTURE = "hashtag_list_30d_us.json"
LONG_WINDOW_FIXTURE = "hashtag_list_90d_us.json"
EMPTY_FIXTURE = "hashtag_list_empty_unknown_country.json"
REFUSAL_FIXTURE = "retired_creative_radar_api_no_permission.json"
SHAPE_CHANGE_FIXTURE = "hashtag_list_missing_items_empty_request.json"


def load_fixture(name: str) -> dict[str, Any]:
    """
    Read one captured envelope. Raises if it is missing -- deliberately.

    A fake that fell back to a hardcoded body when a fixture went missing would
    keep every test green while quietly becoming ungrounded, which is the
    failure this whole arrangement exists to prevent.
    """
    path = FIXTURE_DIR / name
    if not path.is_file():
        raise FileNotFoundError(
            f"Creative Center fixture {name!r} is missing from {FIXTURE_DIR}. "
            f"This fake has no composed fallback on purpose -- re-capture with "
            f"tests/test_creative_center.py::test_live_creative_center_end_to_end "
            f"(-m slow)."
        )
    return json.loads(path.read_text(encoding="utf-8"))


class FakeCreativeCenter(FakeAdapterBase):
    """
    A `ResearchPort` over the captured Creative Center envelopes.

    Two ways to use it, both driving the same fail-mode configuration:

    * `fetch(query)` -- the port method, for port-level conformance tests.
    * `as_transport()` -- an `httpx.MockTransport` that can be handed to
      `research.creative_center` through its injected client, so the REAL
      client code (headers, retry, Retry-After parsing, envelope validation)
      runs against these bodies. That is the point: a fake that bypassed the
      production parser would prove the fake works.
    """

    #: The surface's own rejection body, loaded rather than typed. `error_status`
    #: is None because this surface does not signal refusal in the status line --
    #: the base class's docstring says to leave it None where one "has not
    #: actually been observed", and here one actively does not exist.
    error_status = None

    def __init__(
        self,
        fail_mode: FailMode = "none",
        *,
        retry_after: float | None = None,
        envelope: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(fail_mode)
        #: Set to make the transport answer HTTP 429 with a `Retry-After`
        #: header. Not a FailMode: `FailMode` is a closed Literal shared across
        #: every fake, and a throttle is not one of the five things it names.
        self.retry_after = retry_after
        self._envelope = envelope if envelope is not None else load_fixture(TRENDING_FIXTURE)
        self._empty = load_fixture(EMPTY_FIXTURE)
        self._refusal = load_fixture(REFUSAL_FIXTURE)
        #: Every HTTP request the transport saw, for assertion.
        self.requests: list[dict[str, Any]] = []

    # -- class-level error payload, loaded once ------------------------------

    @property
    def error_payload(self) -> dict[str, Any]:  # type: ignore[override]
        return self._refusal

    # -- the port ------------------------------------------------------------

    def body_for_mode(self) -> dict[str, Any]:
        """The envelope this fake's configuration should answer with."""
        if self.fail_mode == "4xx":
            return self._refusal
        if self._partial:
            return self._empty
        return self._envelope

    def fetch(self, query: dict) -> dict:
        """
        `ResearchPort.fetch`. Returns the envelope plus what was asked for.

        The query is echoed back for the reason `fake_research.py` gives and
        which is not a placeholder: research results are worthless without
        knowing what was asked, and `research_findings` stores the two together
        precisely so provenance stays reconstructable.

        `result_count` is the id-shaped field the failure matrix keys on. Under
        `partial_write` it is None while `envelope` is a complete, valid,
        successful, EMPTY body -- which is the honest model of this source's
        worst failure, since there is no id here to null.
        """
        self._record("fetch", query=query)
        self._fail_if_configured()

        envelope = self.body_for_mode()
        return {
            "query": dict(query),
            "envelope": envelope,
            "result_count": None if self._partial else len(envelope.get("items") or []),
        }

    # -- the transport seam --------------------------------------------------

    def as_transport(self) -> httpx.MockTransport:
        """
        An `httpx.MockTransport` serving this fake's configured behaviour.

        Hand the resulting client to `fetch_trending_hashtags(client=...)` or
        `snapshot_trends(client=...)` and the production request path runs
        unmodified -- there is no test-mode branch anywhere in
        `research/creative_center.py`, which is the standing rule here.
        """

        def handler(request: httpx.Request) -> httpx.Response:
            self.requests.append(
                {
                    "method": request.method,
                    "url": str(request.url),
                    "headers": dict(request.headers),
                    "body": json.loads(request.content or b"{}"),
                }
            )
            if self.fail_mode == "timeout":
                raise httpx.ReadTimeout("simulated Creative Center timeout", request=request)
            if self.fail_mode == "network_reset":
                raise httpx.ConnectError("simulated ambiguous network reset", request=request)
            if self.retry_after is not None and len(self.requests) == 1:
                return httpx.Response(
                    429,
                    headers={"Retry-After": str(self.retry_after)},
                    json={"code": 429, "msg": "too many requests"},
                    request=request,
                )
            return httpx.Response(200, json=self.body_for_mode(), request=request)

        return httpx.MockTransport(handler)

    def client(self) -> httpx.Client:
        """Convenience: an `httpx.Client` wired to `as_transport()`."""
        return httpx.Client(transport=self.as_transport())
