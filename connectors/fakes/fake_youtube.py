"""
The YouTube Data API v3 fake -- doc-grounded, and saying so.

Grounding, and its honest class
-------------------------------
`[V]` against Google's PUBLISHED response bodies; `[M]` against the live
surface. Every envelope this fake emits is loaded at construction from
`tests/fixtures/research/youtube/`, which holds bodies copied from the official
`channels.list`, `playlistItems.list`, `videos.list` and error references on
2026-09-04. Nothing here is composed and nothing has a fallback.

That is D-10's definition of contract-grounded -- "request/response shapes copied
from real API docs" -- and it is deliberately a WEAKER claim than
`fake_creative_center.py` next door, whose envelopes are verbatim bytes off the
live wire. The difference is that a doc-grounded fake proves the client parses
the shape Google documents; it does not prove Google still sends it. No YouTube
API key exists on this machine yet (`ops/store_secret.py`, `youtube_api_key`), so
a live capture is not available to make the stronger claim, and the weaker one is
stated rather than blurred. `tests/test_youtube.py`'s live test upgrades these
files to captured envelopes the moment a key is stored.

Two seams, because the SDK is the client
-----------------------------------------
`research/youtube.py` drives `google-api-python-client`, not `httpx`, so the
`httpx.MockTransport` seam `fake_creative_center.py` uses does not reach here.
The equivalent is httplib2's: `build(..., http=...)` accepts any object with a
`request()` method returning `(httplib2.Response, bytes)`, which is exactly what
`as_http()` returns. The PRODUCTION request path -- discovery-built method
construction, header injection, `HttpError` raising, retry policy -- runs
unmodified against these bodies. There is no test-mode branch in
`research/youtube.py`, which is the standing rule in this tree.

`fetch()` is the `ResearchPort` conformance seam, for `tests/test_fakes.py`'s
fail-mode matrix.

Why the fail modes map the way they do
--------------------------------------
The base class's four modes were designed against publishing APIs. Restated for
a read-only, quota-metered source:

  `none`           the documented channels/playlistItems/videos chain, three
                   videos with three different view counts.
  `partial_write`  A CHANNEL THAT RESOLVES AND THEN HAS NOTHING. HTTP 200,
                   `items: []`, `pageInfo.totalResults: 0` on the uploads
                   playlist. No id to null on a read-only source, so the honest
                   analogue is the missing RESULT SET -- and this one is not
                   hypothetical, it is what a channel with no uploads returns.
  `4xx`            HTTP **403** carrying `reason: "quotaExceeded"`. Unlike
                   Creative Center, this surface DOES use the status line, and
                   the fake says so by answering 403 rather than a 200 with a
                   refusal in the body. Two sources, two different refusal
                   conventions, both captured rather than assumed.
  `timeout`        the transport raises, per the base class.
  `network_reset`  ditto.

`unresolvable` and `backend_error` are SEPARATE constructor arguments rather
than fail modes, for `fake_creative_center.py`'s reason: `FailMode` is a closed
Literal shared by every fake, and "the handle matched no channel" is not one of
the five things it names. It is also not an error -- it is a 200.
"""

from __future__ import annotations

import json
import pathlib
from typing import Any

import httplib2

from connectors.fakes.base import FakeAdapterBase
from connectors.ports import FailMode

__all__ = ["FIXTURE_DIR", "FakeYouTube", "load_fixture"]

#: Where the doc-grounded envelopes live. Under `tests/` because they are test
#: fixtures; imported from production-adjacent code only by this fake, which is
#: itself only ever constructed by tests.
FIXTURE_DIR = (
    pathlib.Path(__file__).resolve().parents[2]
    / "tests"
    / "fixtures"
    / "research"
    / "youtube"
)

CHANNELS_FIXTURE = "channels_list_forhandle.json"
CHANNELS_UNRESOLVABLE_FIXTURE = "channels_list_unresolvable_handle.json"
PLAYLIST_ITEMS_FIXTURE = "playlist_items_list.json"
PLAYLIST_ITEMS_EMPTY_FIXTURE = "playlist_items_empty.json"
VIDEOS_FIXTURE = "videos_list.json"
QUOTA_ERROR_FIXTURE = "error_quota_exceeded.json"
BACKEND_ERROR_FIXTURE = "error_backend_error.json"


def load_fixture(name: str) -> dict[str, Any]:
    """
    Read one documented envelope. Raises if missing -- deliberately.

    A fake that fell back to a hardcoded body when a fixture went missing would
    keep every test green while quietly becoming ungrounded, which is the whole
    failure this arrangement exists to prevent.
    """
    path = FIXTURE_DIR / name
    if not path.is_file():
        raise FileNotFoundError(
            f"YouTube fixture {name!r} is missing from {FIXTURE_DIR}. This fake "
            f"has no composed fallback on purpose -- see that directory's "
            f"README for the reference each file was copied from."
        )
    return json.loads(path.read_text(encoding="utf-8"))


class _FakeHttp:
    """
    An httplib2-shaped transport over the fixtures, routed by API path.

    `google-api-python-client` needs an object with `request()` returning
    `(httplib2.Response, bytes)`. That is the whole contract; `build(http=...)`
    with `static_discovery=True` never touches the network for discovery either,
    so nothing here reaches out.
    """

    def __init__(self, owner: "FakeYouTube") -> None:
        self._owner = owner

    def request(
        self,
        uri: str,
        method: str = "GET",
        body: Any = None,
        headers: dict[str, str] | None = None,
        redirections: int = 1,
        connection_type: Any = None,
    ) -> tuple[httplib2.Response, bytes]:
        owner = self._owner
        owner.requests.append(
            {"uri": uri, "method": method, "headers": dict(headers or {})}
        )

        if owner.fail_mode == "timeout":
            raise TimeoutError("simulated YouTube Data API timeout")
        if owner.fail_mode == "network_reset":
            raise ConnectionResetError("simulated ambiguous network reset")
        if owner.dns_failure:
            # httplib2 converts `socket.gaierror` into this, and its MRO is
            # (ServerNotFoundError, HttpLib2Error, Exception, ...) -- it is NOT
            # an `OSError`, which is the entire point of the case. See
            # `research/youtube.py::_execute` and 04 review WR-02.
            raise httplib2.ServerNotFoundError(
                "Unable to find the server at youtube.googleapis.com"
            )

        status, payload = owner.response_for(uri)
        content = json.dumps(payload).encode("utf-8")
        response = httplib2.Response(
            {"status": str(status), "content-type": "application/json"}
        )
        response.reason = "OK" if status == 200 else "Error"
        return response, content


class FakeYouTube(FakeAdapterBase):
    """
    A `ResearchPort` over the documented YouTube Data API v3 envelopes.

    Two ways to use it, both driven by the same configuration:

    * `fetch(query)` -- the port method, for port-level conformance.
    * `as_http()` -- an httplib2-shaped transport to hand to
      `research.youtube.build_youtube_client(http=...)`, so the real client code
      runs against these bodies.
    """

    #: The surface's own quota-refusal status. 403, and stated as OBSERVED IN
    #: THE DOCUMENTED ERROR REFERENCE rather than invented: unlike Creative
    #: Center, this API signals refusal in the status line, and a fake that
    #: answered 200-with-a-body here would teach the client to look in the
    #: wrong place.
    error_status = 403

    def __init__(
        self,
        fail_mode: FailMode = "none",
        *,
        unresolvable: bool = False,
        backend_error: bool = False,
        dns_failure: bool = False,
    ) -> None:
        super().__init__(fail_mode)
        #: A DNS lookup failure -- `httplib2.ServerNotFoundError`, which is what
        #: httplib2 turns `socket.gaierror` into. The single most common
        #: transient in an unattended 3am job, and NOT an `OSError`, so it
        #: escaped `_execute`'s transport handler until 04 review WR-02.
        #:
        #: A constructor flag rather than a `FailMode`, following
        #: `fake_creative_center`'s precedent: `FailMode` is a closed Literal
        #: shared by every fake, and a YouTube-transport-specific failure does
        #: not belong in a vocabulary the publishing fakes also read.
        self.dns_failure = dns_failure
        #: The handle matches no channel: HTTP 200, `items: []`. Not a fail
        #: mode, because it is not a failure -- it is an answer.
        self.unresolvable = unresolvable
        #: HTTP 500 `backendError`, the retryable-transport shape, distinct from
        #: the quota refusal which must NOT be retried today.
        self.backend_error = backend_error

        self._channels = load_fixture(CHANNELS_FIXTURE)
        self._channels_empty = load_fixture(CHANNELS_UNRESOLVABLE_FIXTURE)
        self._playlist_items = load_fixture(PLAYLIST_ITEMS_FIXTURE)
        self._playlist_items_empty = load_fixture(PLAYLIST_ITEMS_EMPTY_FIXTURE)
        self._videos = load_fixture(VIDEOS_FIXTURE)
        self._quota_error = load_fixture(QUOTA_ERROR_FIXTURE)
        self._backend_error = load_fixture(BACKEND_ERROR_FIXTURE)

        #: Every HTTP request the transport saw, for assertion. Populated with
        #: the URI and the HEADERS, because the API key's whole hygiene story
        #: is which of those two it travels in.
        self.requests: list[dict[str, Any]] = []

    # -- class-level error payload, loaded rather than typed -----------------

    @property
    def error_payload(self) -> dict[str, Any]:  # type: ignore[override]
        return self._quota_error

    # -- the port ------------------------------------------------------------

    def body_for_mode(self) -> dict[str, Any]:
        """The `channels.list` envelope this configuration answers with."""
        if self.fail_mode == "4xx":
            return self._quota_error
        if self._partial:
            return self._playlist_items_empty
        if self.unresolvable:
            return self._channels_empty
        return self._channels

    def fetch(self, query: dict) -> dict:
        """
        `ResearchPort.fetch`. Returns the envelope plus what was asked for.

        The query is echoed back because a research result is worthless without
        knowing what was asked, and `research_findings` stores the two together
        precisely so provenance stays reconstructable.

        `result_count` is the id-shaped field the failure matrix keys on. Under
        `partial_write` it is None while the envelope is a complete, valid,
        successful, EMPTY body -- the honest model of this source's worst
        failure, since a read-only endpoint has no id to null.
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

    def response_for(self, uri: str) -> tuple[int, dict[str, Any]]:
        """
        `(status, body)` for one request URI, routed by API path.

        Routing on the path rather than on call order is deliberate: call order
        is exactly what the quota tests are asserting about, and a transport
        keyed to it would answer differently as soon as the code under test
        changed the thing being measured.
        """
        if self.fail_mode == "4xx":
            return 403, self._quota_error
        if self.backend_error:
            return 500, self._backend_error

        path = uri.split("?", 1)[0]
        if path.endswith("/channels"):
            if self.unresolvable:
                return 200, self._channels_empty
            return 200, self._channels
        if path.endswith("/playlistItems"):
            if self._partial:
                return 200, self._playlist_items_empty
            return 200, self._playlist_items
        if path.endswith("/videos"):
            return 200, self._videos
        if path.endswith("/search"):
            # Deliberately unimplemented rather than quietly answered.
            # `search.list` costs 100 units against a 10,000/day quota, and
            # `research/youtube.py` keeps it out of the default flow entirely.
            # A fake that served it would let a regression reintroduce the
            # 100-unit call and still go green.
            raise AssertionError(
                "the fake was asked for search.list, which costs 100 units and "
                "is not part of the default ingestion flow"
            )
        raise AssertionError(f"unrouted YouTube API path: {path}")

    def as_http(self) -> _FakeHttp:
        """An httplib2-shaped transport serving this fake's configuration."""
        return _FakeHttp(self)
