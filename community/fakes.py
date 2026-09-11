"""
The comment-source fake: contract-grounded the only way an unobserved
surface can be -- against OUR OWN storage contract, with the absence recorded.

`connectors/fakes/fake_reply.py`'s posture, applied to the read side: no
provider's comment-list response has ever been observed (Zernio's price
bundles "inbox (comments + DMs)"; that sentence is everything known), so this
fake proves properties of OUR code -- that `community/ingest.py` polls the
right publications at the right cadence, stores idempotently, hands `since`
cursors back correctly, and routes qualifying comments through the real reply
path -- and deliberately proves nothing about any vendor's field names.
"""

from __future__ import annotations

import datetime as dt

from community.ports import CommentsSourceUnavailable, FetchedComment

__all__ = ["FakeCommentsSource"]


class FakeCommentsSource:
    """
    Answers `list_comments_on_own_post` from a scripted dict, recording calls.

    `comments_by_publication` maps publication_id -> list of `FetchedComment`.
    `fail` makes every call raise `CommentsSourceUnavailable`, the one failure
    the port contract names. Calls are recorded BEFORE any failure, for
    `FakeAdapterBase._record`'s reason: a call that failed still happened.
    """

    def __init__(
        self,
        comments_by_publication: dict[int, list[FetchedComment]] | None = None,
        *,
        fail: bool = False,
    ) -> None:
        self.comments_by_publication = comments_by_publication or {}
        self.fail = fail
        #: (publication_id, platform_post_id, since) per call, in order.
        self.calls: list[tuple[int, str, dt.datetime | None]] = []

    def list_comments_on_own_post(
        self,
        *,
        publication_id: int,
        platform_post_id: str,
        since: dt.datetime | None,
    ) -> tuple[FetchedComment, ...]:
        self.calls.append((publication_id, platform_post_id, since))
        if self.fail:
            raise CommentsSourceUnavailable(
                f"scripted outage for publication {publication_id}"
            )
        comments = self.comments_by_publication.get(publication_id, [])
        if since is not None:
            comments = [
                c
                for c in comments
                if c.commented_at is None or c.commented_at > since
            ]
        return tuple(comments)
