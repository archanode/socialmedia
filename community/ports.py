"""
The comment-INGESTION port: listing comments on posts THIS system published.

Why this file exists apart from `connectors/ports.py`
-------------------------------------------------------
`connectors/ports.py` holds the outbound platform surfaces (publish, reply,
notify). This port is community-lane INBOUND plumbing and lives beside its one
consumer, `community/ingest.py` -- a deliberate ownership seam, not a style
choice: the connectors file is another workstream's, and a port whose contract
is still `[M]` should sit where the code that defines its needs can keep the
two in one diff.

REQ-003, in the signature
---------------------------
The port lists comments FOR A PUBLICATION ID -- a row in OUR `publications`
table -- never for an arbitrary post URL, a hashtag, or somebody else's
account. There is no method that could enumerate content this system did not
publish, so the ingestion path cannot even ASK the question whose answer would
be outbound engagement. `platform_post_id` rides along because that is what a
live provider will key on, but the caller derives it from the publications row,
and `community/replies.py` re-verifies the publication before any reply spend.

D-08 honesty about the shape
------------------------------
No provider's comment-list response has ever been observed by this project:
Zernio's per-account price bundles "inbox (comments + DMs)" and that sentence
is the whole of what is known (`connectors/fakes/fake_reply.py` records the
same absence for the send side). So `FetchedComment` is OUR STORAGE CONTRACT
-- the minimal fields `own_post_comments` persists and the reply prompt reads
-- and explicitly NOT a transcription of any vendor envelope. When a live
adapter is written it maps the vendor's shape into this one at the transport
boundary; widening this class is the visible act that records what was
actually observed.

The live side FAILS CLOSED, by name
-------------------------------------
`NoLiveCommentsSource` is the production default until a transport exists. It
raises `CommentsSourceUnavailable` on every call -- loudly, with the go-live
instruction in the message -- rather than returning an empty list, because "no
comments" and "nobody can fetch comments" are different facts and only one of
them is data (the same distinction `research/digest.py::SkippedSource` exists
for). Wiring the Zernio inbox or the Graph API comments edge here is the
go-live step.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from typing import Protocol, runtime_checkable

__all__ = [
    "CommentsPort",
    "CommentsSourceUnavailable",
    "FetchedComment",
    "NoLiveCommentsSource",
    "NoLiveReplyTransport",
]


@dataclasses.dataclass(frozen=True)
class FetchedComment:
    """
    One comment as the ingestion path stores it. See the module docstring:
    this is a storage contract, not a vendor transcription.

    NO AUTHOR FIELDS, deliberately (Brief SA2's aggregate-and-discard applied
    structurally): the reply prompt reads the body and nothing else, so
    nothing else is carried. `body` is HOSTILE third-party text (T-05-16);
    it travels verbatim here and is folded/refused at the prompt boundary in
    `community/replies.py`.
    """

    platform_comment_id: str
    body: str
    #: When the platform says it was written; None when the provider omits it.
    commented_at: dt.datetime | None = None


class CommentsSourceUnavailable(RuntimeError):
    """
    The comment source could not answer. NOT "there were no comments".

    Typed so `community/ingest.py` can record the outage as a skipped source
    instead of writing a quiet week -- `research/tagging.py`'s
    `TaggingUnavailable` shape, for its reason.
    """


@runtime_checkable
class CommentsPort(Protocol):
    """
    Listing comments on ONE publication this system published.

    One method, and the only one there will ever be here: a second method
    that read anything not keyed by our own publication would be the
    enumeration surface REQ-003 exists to keep unbuildable.
    """

    def list_comments_on_own_post(
        self,
        *,
        publication_id: int,
        platform_post_id: str,
        since: dt.datetime | None,
    ) -> tuple[FetchedComment, ...]:
        """
        Every comment on the publication newer than `since` (all, when None).

        Raises `CommentsSourceUnavailable` when the source cannot answer.
        Returning `()` asserts the post genuinely has no new comments.
        """
        ...


class NoLiveCommentsSource:
    """
    The production placeholder: every call refuses, loudly and by name.

    TODO(go-live -- transport decision, ask-first per CLAUDE.md since both
    candidates are paid/audited surfaces): wire ONE of
      * the Zernio bridge inbox (D-29's provider; its price bundles
        "inbox (comments + DMs)" but no endpoint shape has been observed), or
      * the Meta Graph API comments edge for the owned Facebook page,
    as a `CommentsPort` adapter, transcribing the real response shape into
    `FetchedComment` at that boundary. Until then this class keeps the
    ingestion path honest: it can be scheduled today and will surface as a
    recorded outage, never as a silent zero-comment week.
    """

    def list_comments_on_own_post(
        self,
        *,
        publication_id: int,
        platform_post_id: str,
        since: dt.datetime | None,
    ) -> tuple[FetchedComment, ...]:
        raise CommentsSourceUnavailable(
            f"no live comment source is wired (publication {publication_id}, "
            f"platform post {platform_post_id!r}). The port contract is proven "
            f"against community/fakes.py; wiring the Zernio inbox or the Graph "
            f"comments edge is the go-live step -- see "
            f"community/ports.py::NoLiveCommentsSource."
        )


class NoLiveReplyTransport:
    """
    The production placeholder for the OUTBOUND half: every send refuses.

    Pairs with `NoLiveCommentsSource`. While no live comment source is wired
    the reply half of `community.ingest.poll_own_post_comments` has nothing to
    act on (no comments are ever stored), so this is never actually called --
    but the poll requires a `reply_port`, and a placeholder that SILENTLY
    succeeded would be the dangerous shape: it would mark comments 'replied'
    without a reply ever leaving the building. So it raises `PlatformError`,
    which the poll treats as a transport failure and records without retrying
    (a retry that re-drafts risks a double reply from a brand account, per the
    ingest module's own REQ-001 reasoning).

    TODO(go-live): replace with the D-29 bridge reply adapter once its response
    shape is observed -- the same swap, and the same ask-first gate, as
    `NoLiveCommentsSource`.
    """

    def reply_to_comment_on_own_post(
        self,
        *,
        publication_id: int,
        platform_comment_id: str,
        text: str,
    ) -> None:
        from connectors.ports import PlatformError

        raise PlatformError(
            f"no live reply transport is wired (publication {publication_id}, "
            f"comment {platform_comment_id!r}). Wiring the D-29 bridge reply "
            f"adapter is the go-live step -- see "
            f"community/ports.py::NoLiveReplyTransport."
        )
