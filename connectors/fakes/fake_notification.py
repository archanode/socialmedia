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
from typing import Any, Sequence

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

    def request_approval(
        self,
        text: str,
        content_item_id: int,
        *,
        media_path: str | None = None,
        media_paths: Sequence[str] | None = None,
    ) -> dict:
        # `media_path` is RECORDED rather than ignored: the whole point of the
        # preview is that the operator sees what they are approving, and a fake
        # that dropped it would let a caller stop passing it with every test
        # still green.
        # `media_paths` (a carousel's slides, 2026-10-06) is recorded for the
        # same reason, and only when given, so a single-media call records
        # exactly what it recorded before carousels existed.
        self._record(
            "request_approval",
            text=text,
            content_item_id=content_item_id,
            media_path=media_path,
            **({"media_paths": list(media_paths)} if media_paths else {}),
        )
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

        # Queue the operator's press so `poll_updates` has something to return.
        # WR-03: queued HERE, which makes this fake instantaneous -- see
        # SlowOperatorNotifier in tests/test_publish_idempotency.py for the
        # subclass that models a human, and CR-01 for what the instantaneous
        # version hid.
        if self.decision is not None:
            pending = getattr(self, "_pending_updates", [])
            update_id = len(pending) + len(self.approvals)
            pending.append(
                {
                    "update_id": update_id,
                    "callback_query": {
                        "id": f"cb-{update_id}",
                        "data": f"{self.decision}:{content_item_id}",
                        "message": {"chat": {"id": self.chat_id}},
                    },
                }
            )
            self._pending_updates = pending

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

    def send_buttons(self, text: str, reply_markup: dict[str, Any]) -> dict:
        """The share queue's card, recorded so a test can assert its buttons."""
        self._record("send_buttons", text=text, reply_markup=reply_markup)
        self._fail_if_configured()
        return {"ok": True, "result": {"message_id": next(self._ids)}}

    # -- The approval conversation (WR-03) ---------------------------------
    #
    # These three exist because `publish/orchestrator._await_operator_decision`
    # calls them. Before WR-03 the only object implementing them was a class
    # local to one test module, so the SHARED fake satisfied
    # `isinstance(..., NotificationPort)` and then crashed the publish path --
    # after the approvals row had been written.
    #
    # Modelled on `notify/telegram.py`'s real semantics rather than on what is
    # convenient. Two of those semantics are load-bearing:
    #
    #   * `poll_updates` returns updates from EVERY chat, because Telegram
    #     delivers them from every chat the bot is in. `from_operator` is what
    #     separates them (T-01-23). A fake that only ever produced operator
    #     updates would make that gate untestable and therefore decorative.
    #   * An acknowledged offset DROPS the update. Without that the poll loop
    #     re-reads the same batch forever.
    #
    # `decision` is settable so a test can model a rejection or -- with None --
    # an operator who never answers, which is the case CR-01 hid.

    #: Which button the operator "presses". None means they never answer.
    decision: str | None = "approve"
    #: The chat the fake's updates arrive from; set to something else to model
    #: a stranger who found the bot.
    chat_id: int = 1
    #: The chat `from_operator` recognises.
    operator_chat: int = 1

    def poll_updates(self, offset: int | None = None) -> list[dict[str, Any]]:
        pending = getattr(self, "_pending_updates", [])
        batch = [u for u in pending if offset is None or u["update_id"] >= offset]
        self._pending_updates = [u for u in pending if u not in batch]
        return batch

    def answer_callback_query(
        self, callback_query_id: str, text: str | None = None
    ) -> dict:
        self._record(
            "answer_callback_query", callback_query_id=callback_query_id, text=text
        )
        return {"ok": True}

    def from_operator(self, update: dict[str, Any]) -> bool:
        # The same traversal notify/telegram.py performs.
        for key in ("callback_query", "message", "edited_message"):
            item = update.get(key)
            if not isinstance(item, dict):
                continue
            chat = (
                item.get("message", {}).get("chat")
                if key == "callback_query"
                else item.get("chat")
            )
            if isinstance(chat, dict) and str(chat.get("id")) == str(self.operator_chat):
                return True
        return False
