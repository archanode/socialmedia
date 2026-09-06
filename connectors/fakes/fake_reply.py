"""
The reply-sending fake. Contract-grounded by RECORDED ABSENCE, not by invention.

What is transcribed here: nothing, and that is the honest answer
------------------------------------------------------------------
Every other fake in this package copies field names out of a vendor's published
docs and cites the fetch date. This one cannot. The bridge provider's reply
surface is `[M]`: CLAUDE.md records that Zernio's per-account price bundles
"inbox (comments + DMs)", and that sentence is the whole of what is known. No
endpoint path, no request body, no response envelope, no error shape has been
observed by anybody on this project.

D-08's rule is that a fake which invents its own shape proves nothing. Applied
here, the consequence is not "write a plausible fake anyway" -- it is that
`ReplyPort.reply_to_comment_on_own_post` returns None, so there is no shape to
invent. This fake records the attempt, honours the shared `FailMode` vocabulary,
and returns nothing. When a later plan transcribes a real reply endpoint, the
port signature widens once and this file gains a transcription header like every
sibling's.

What it therefore DOES prove, which is the part worth having: that
`community/replies.py` verifies the publication before it calls the port, that
it calls the port exactly once, and that it behaves correctly when the send
fails. Those are properties of OUR code and they do not depend on the
provider's field names.

REQ-003, structurally
-----------------------
One method. Its name leads with `reply_`, so
`tests/test_permission_discipline.py`'s engagement scanner permits it; a method
that INITIATED contact would be caught by that scanner in this file exactly as
it would be anywhere else in the tree. There is nothing to exempt because there
is nothing to exempt it from.
"""

from __future__ import annotations

from typing import Any

from connectors.fakes.base import FakeAdapterBase


class FakeReplyTransport(FakeAdapterBase):
    """
    Records every reply attempt, in order, and fails as configured.

    `partial_write` is a no-op distinguishable from `none` only by the fail mode
    itself, and that is a faithful consequence of the port returning nothing:
    the "200-shaped body with the id missing" hazard needs a body with an id in
    it. Recorded here rather than silently treated as success, so the day a
    response shape IS transcribed, this is the paragraph that has to change.
    """

    error_payload: dict[str, Any] = {}
    #: No reply error status has ever been observed from any provider. None
    #: rather than a plausible 400 -- see the module docstring.
    error_status: int | None = None

    def reply_to_comment_on_own_post(
        self,
        *,
        publication_id: int,
        platform_comment_id: str,
        text: str,
    ) -> None:
        self._record(
            "reply_to_comment_on_own_post",
            publication_id=publication_id,
            platform_comment_id=platform_comment_id,
            text=text,
        )
        self._fail_if_configured()
        return None
