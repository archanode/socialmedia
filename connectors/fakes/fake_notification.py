"""
The notification fake: the operator's pager and the approval channel.

Grounding
---------
Partially grounded, and the parts differ:

  `[E]` The REQUEST shape is taken from RESEARCH §7, which specifies raw `httpx`
        against the Telegram Bot API: `sendMessage` with `chat_id`, `text`, and
        `reply_markup.inline_keyboard` carrying two buttons whose `callback_data`
        is `approve:{content_item_id}` / `reject:{content_item_id}`. That is this
        repo's own researched design, so the fake records exactly it -- a test
        can assert the callback_data encoding without a live bot.

  `[M]` The RESPONSE envelope. §7's `poll_updates` reads `resp.json()["result"]`,
        so a `result` key is evidenced; `ok` and `message_id` are Telegram's
        documented envelope but were not transcribed into this repo, so they are
        marked rather than asserted as fact.

Why `page()` is the one method that records instead of returning
----------------------------------------------------------------
Plan 01-06's service-context canary and every future alert test need to assert
"the operator WAS paged" without a Telegram bot token existing. `pages` is that
assertion surface. It is a list of the full call, not a counter, because "was
paged" is a weaker claim than "was paged with the failure that actually
happened", and a counter can only support the weaker one.

`page()` under `partial_write`
------------------------------
It returns None, because the port returns None -- there is no id-bearing body to
corrupt. It still RECORDS the page, and the three raising modes still raise: a
pager that cannot reach the operator must fail loudly, since the caller is
already in a failure path and a silently dropped page is how a 3am outage
becomes a 9am discovery. `tests/test_fakes.py` covers this asymmetry explicitly
rather than exempting `page` from the matrix.
"""

from __future__ import annotations

import itertools
from typing import Any

from connectors.fakes.base import FakeAdapterBase
from connectors.ports import FailMode

__all__ = ["FakeNotificationPort"]


class FakeNotificationPort(FakeAdapterBase):
    """A NotificationPort implementation with no transport."""

    # PLACEHOLDER envelope shape; Telegram's real error body is
    # {"ok": false, "error_code": ..., "description": ...} but was not
    # transcribed into this repo, so only the untyped marker is used.
    error_payload = {"ok": False, "description": "PLACEHOLDER_telegram_error"}
    error_status = None

    def __init__(self, fail_mode: FailMode = "none") -> None:
        super().__init__(fail_mode)
        self._ids = itertools.count(1)
        #: Every page, in order, for assertion by other plans' tests.
        self.pages: list[dict[str, Any]] = []
        #: Every approval request, in order.
        self.approvals: list[dict[str, Any]] = []

    def page(self, title: str, body: str, **meta: Any) -> None:
        self._record("page", title=title, body=body, meta=dict(meta))
        # Recorded before the raise: a page that failed to send is still a page
        # that was attempted, and a test asserting "we tried to alert" needs it.
        self.pages.append({"title": title, "body": body, "meta": dict(meta)})
        self._fail_if_configured()

    def request_approval(self, text: str, content_item_id: int) -> dict:
        self._record("request_approval", text=text, content_item_id=content_item_id)
        self._fail_if_configured()

        # `[E]` The sendMessage body RESEARCH §7 builds, recorded verbatim so a
        # test can assert the callback_data encoding the poll loop parses.
        request = {
            "text": text,
            "reply_markup": {
                "inline_keyboard": [
                    [
                        {"text": "Approve", "callback_data": f"approve:{content_item_id}"},
                        {"text": "Reject", "callback_data": f"reject:{content_item_id}"},
                    ]
                ]
            },
        }
        self.approvals.append(request)

        if self._partial:
            # Sent-looking, with no message to attach a callback to -- so the
            # approval can never be resolved and a caller that assumes it will
            # be waits forever.
            return {"ok": True, "result": {"message_id": None}, "request": request}

        return {
            # `[M]` envelope: `result` is evidenced by RESEARCH §7's
            # `resp.json()["result"]`; `ok` and `message_id` are Telegram's
            # documented shape, untranscribed here.
            "ok": True,
            "result": {"message_id": next(self._ids)},
            "request": request,
        }
