"""
The Instagram Graph `business_discovery` fake -- doc-grounded, and saying so.

Grounding, and its honest class
-------------------------------
`[V]` against Meta's PUBLISHED `business_discovery` response shape; `[M]`
against the live surface. The envelopes below are composed from the documented
field set (`caption`, `like_count`, `comments_count`, `media_type`,
`media_url`, `permalink`, `timestamp`, plus the `followers_count` /
`media_count` account fields) and the documented error bodies.

That is the WEAKER of D-10's two grounding claims, the same one
`fake_youtube.py` makes and for the same reason: no live capture exists yet
because no token is stored on this machine. A doc-grounded fake proves the
client parses the shape Meta documents; it does NOT prove Meta still sends it.
`tests/test_instagram_graph.py`'s live test upgrades these to captured
envelopes the moment credentials are stored, exactly as the YouTube fake's
does. The claim is stated rather than blurred.

Why the fail modes map the way they do
--------------------------------------
The base class's four modes were designed against publishing APIs. Restated for
a read-only, rate-metered, per-target source:

  `none`           a business account with three media, three different
                   engagement totals, so an outlier test has a spread to find.
  `partial_write`  AN ACCOUNT THAT RESOLVES AND THEN HAS NOTHING: HTTP 200,
                   `media.data: []`. There is no id to null on a read-only
                   source, so the honest analogue of a partial write is the
                   200-shaped nothing -- which is precisely the failure
                   `research/creative_center.py` calls out by name, "a scrape
                   whose selectors broke returns 200 with nothing in it, and a
                   caller that treats empty-as-normal silently stops learning".
  `4xx`            error code 110, "user not found" -- what this edge actually
                   returns for a PERSONAL account, which is the single most
                   likely real failure: `business_discovery` sees business and
                   creator accounts only, and a competitor can switch at any
                   time without telling anyone. Scoped `competitor`, so the
                   ingest records it and continues.
  `timeout` /
  `network_reset`  transport, raised before any body exists.

THE AUTH FAILURE IS A SEPARATE CONSTRUCTOR FLAG, not a fail_mode, and that is
the point of it. Error 190 (expired token) and the rate-limit codes must stop
the WHOLE sub-stage rather than be recorded against whichever competitor
happened to be next in the loop -- retrying the remaining seven would spend the
same budget reproducing the same error. A fake that could only express
per-competitor failure could not test that distinction at all.
"""

from __future__ import annotations

from typing import Any

from connectors.fakes.base import FailMode, FakeAdapterBase

__all__ = ["FakeInstagramGraph"]

#: One documented media item. `like_count` and `comments_count` are the only
#: engagement numbers this edge exposes -- there is no reach and no impressions
#: here, and nothing downstream may read the outlier as if there were.
_MEDIA = [
    {
        "caption": "Three melds, one discard. Which would you keep?",
        "like_count": 412,
        "comments_count": 38,
        "media_type": "IMAGE",
        "media_url": "https://scontent.cdninstagram.com/v/fake-1.jpg",
        "permalink": "https://www.instagram.com/p/FAKE0000001/",
        "timestamp": "2026-09-12T14:03:11+0000",
        "id": "17900000000000001",
    },
    {
        "caption": "Sunday tournament results are in.",
        "like_count": 96,
        "comments_count": 4,
        "media_type": "VIDEO",
        "media_url": "https://scontent.cdninstagram.com/v/fake-2.mp4",
        "permalink": "https://www.instagram.com/p/FAKE0000002/",
        "timestamp": "2026-09-10T09:15:02+0000",
        "id": "17900000000000002",
    },
    {
        "caption": "New deck drop.",
        "like_count": 1740,
        "comments_count": 210,
        "media_type": "CAROUSEL_ALBUM",
        "media_url": "https://scontent.cdninstagram.com/v/fake-3.jpg",
        "permalink": "https://www.instagram.com/p/FAKE0000003/",
        "timestamp": "2026-09-08T18:40:55+0000",
        "id": "17900000000000003",
    },
]

#: Meta's documented error body for a username this edge cannot see. 110 is
#: what a PERSONAL account returns -- not 404 -- which matters because the
#: ingest must tell "cannot be seen" apart from "posted nothing".
_NOT_FOUND_ERROR = {
    "error": {
        "message": "Invalid user id",
        "type": "OAuthException",
        "code": 110,
        "fbtrace_id": "FAKEtrace110",
    }
}

#: Expired/invalid token. SOURCE-scoped: every remaining competitor answers
#: identically, so the loop must stop rather than record eight failures.
_AUTH_ERROR = {
    "error": {
        "message": (
            "Error validating access token: Session has expired"
        ),
        "type": "OAuthException",
        "code": 190,
        "fbtrace_id": "FAKEtrace190",
    }
}


class FakeInstagramGraph(FakeAdapterBase):
    """
    A `business_discovery` fake with the same call signature as the live fetch.

    `fetch_business_discovery` matches `research.instagram_graph`'s `fetch`
    seam exactly -- keyword-only `username`, `token`, `account_id`, `limit` --
    so the production ingest runs unmodified against it. There is no test-mode
    branch in `research/instagram_graph.py`, which is the standing rule here.
    """

    error_payload = _NOT_FOUND_ERROR
    error_status = 400

    def __init__(
        self,
        fail_mode: FailMode = "none",
        *,
        auth_expired: bool = False,
        media: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(fail_mode)
        self.auth_expired = auth_expired
        self._media = _MEDIA if media is None else media

    # -- the transport seam --------------------------------------------------

    def fetch_business_discovery(
        self, *, username: str, token: str, account_id: str, limit: int
    ) -> dict[str, Any]:
        from research.instagram_graph import InstagramGraphUnavailable

        self._record(
            "fetch_business_discovery",
            username=username,
            account_id=account_id,
            limit=limit,
        )

        if self.auth_expired:
            raise InstagramGraphUnavailable(
                f"Instagram Graph returned HTTP 400 for {username!r}: "
                f"{_AUTH_ERROR['error']['message']} (code 190)",
                scope="source",
            )

        if self.fail_mode == "4xx":
            raise InstagramGraphUnavailable(
                f"Instagram Graph returned HTTP 400 for {username!r}: "
                f"{_NOT_FOUND_ERROR['error']['message']} (code 110)",
                scope="competitor",
            )

        self._fail_if_configured()

        media = [] if self._partial else self._media[:limit]
        return {
            "business_discovery": {
                "followers_count": 48213,
                "media_count": 1204,
                "media": {"data": media},
                "id": "17841400000000000",
            },
            "id": account_id,
        }

    # -- ResearchPort conformance -------------------------------------------

    def fetch(self, query: dict) -> dict:
        """
        `ResearchPort.fetch`, for `tests/test_fakes.py`'s fail-mode matrix.

        THE TWO SEAMS FAIL DIFFERENTLY, ON PURPOSE, and the split is the honest
        way to serve two contracts that genuinely want different things.

        `fetch_business_discovery` above models THE LIVE ADAPTER: it raises
        `InstagramGraphUnavailable` with the scope that decides whether the
        ingest records one competitor and continues or stops the whole
        sub-stage. That distinction is the entire reason this source is safe to
        compute a median from, so the fake has to be able to express it.

        `fetch` is the PORT seam, and the matrix's contract is cross-cutting:
        every fake in this package, at the port, honours the same four modes
        with the same base-class exceptions. A fake that raised its own type
        there would be exempting itself from the guarantee the matrix exists to
        make.

        So this records the call, applies the base modes, and returns the
        `result_count` shape the other read-only fakes return -- a read-only
        source has no id to null, per `fake_creative_center`'s reasoning.
        """
        self._record("fetch", query=dict(query))
        self._fail_if_configured()

        media = [] if self._partial else self._media
        envelope = {
            "business_discovery": {
                "followers_count": 48213,
                "media_count": 1204,
                "media": {"data": media},
                "id": "17841400000000000",
            },
            "id": str(query.get("account_id") or "fake-account"),
        }
        return {
            "query": dict(query),
            "envelope": envelope,
            # None, not 0, under `partial_write` -- `fake_youtube.fetch`'s
            # convention. The matrix asks whether the call yielded a USABLE
            # result identifier, and a 200-shaped nothing must answer no; a 0
            # is a count somebody could act on.
            "result_count": None if self._partial else len(media),
        }
