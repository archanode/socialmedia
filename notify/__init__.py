"""
The operator's channel, and the composition root's factory for it.

This package is the ONE place in the codebase that knows Telegram exists
(D-21/D-28). Everything upstream of it -- the state machine, the health job, the
reaper -- depends on `connectors.ports.NotificationPort` and cannot tell a live
adapter from `FakeNotificationPort` from the no-op below. That is D-10's
"transport change and nothing else", enforced by there being nothing else to
change.

Why a no-op notifier exists at all
----------------------------------
`resume_run` has to page when a stage fails, and every crash-resume test written
in plan 01-01 calls it with two arguments. Giving the parameter a no-op default
keeps those valid without making the state machine's notification behaviour
optional-by-omission at the composition root -- `orchestrator/main.py` always
passes a real one.

Why `build_notifier()` fails closed
-----------------------------------
Same rule as the spend guard and `config/settings.py`: a missing secret raises
rather than degrading to "notifications off". A pager that silently does nothing
is indistinguishable from a system with nothing to report, and the night that
distinction matters is the night nobody is looking. The orchestrator therefore
refuses to start rather than run blind.

The one deliberate escape hatch is `MEDIA_LIVE_PAGING=0`. The automated test
suite sets it for every subprocess it launches, because a suite that pages a
real phone on every run gets muted, and a muted alert channel is a broken alert
channel that passes all its tests.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Sequence

__all__ = [
    "LIVE_PAGING_ENV",
    "NotifierNotConfigured",
    "NullNotifier",
    "build_notifier",
]

logger = logging.getLogger(__name__)

#: Set to 0/false/off/no to force the no-op notifier. Test seam only.
LIVE_PAGING_ENV = "MEDIA_LIVE_PAGING"

_DISABLED_VALUES = {"0", "false", "off", "no"}


class NotifierNotConfigured(RuntimeError):
    """No usable notification channel is configured, so nothing may start."""


class NullNotifier:
    """
    A NotificationPort that goes nowhere. Structurally a port, deliberately.

    `page` is a no-op because the callers that page are already inside a failure
    path and must not acquire a second failure mode. `request_approval` RAISES,
    because the failure modes are not symmetric: a dropped page loses
    information, while a fabricated approval would return "the human said yes"
    when no human was asked -- and something downstream would then publish.
    """

    def page(self, title: str, body: str, **meta: Any) -> None:
        logger.warning("page suppressed (no notifier configured): %s", title)

    def request_approval(
        self,
        text: str,
        content_item_id: int,
        *,
        media_path: str | None = None,
        media_paths: Sequence[str] | None = None,
    ) -> dict:
        raise NotifierNotConfigured(
            "request_approval was called on the null notifier. An approval "
            "cannot be faked -- configure Telegram or do not ask."
        )

    # The approval conversation (WR-03). These are unreachable in practice --
    # `request_approval` raises before any of them can be called -- but they are
    # on the port, and a class that satisfies `isinstance` while missing them is
    # exactly the hole WR-03 was: the check passes and the publish path dies
    # later, after the approvals row is written.
    #
    # They answer the way the null notifier answers everything: nothing was
    # asked, so nothing was said. `from_operator` returns False rather than
    # True, because the asymmetry in the class docstring applies here too -- a
    # fabricated "yes, that was the operator" is the failure that publishes.

    def poll_updates(self, offset: int | None = None) -> list[dict[str, Any]]:
        logger.warning("poll_updates called on the null notifier; returning none")
        return []

    def answer_callback_query(
        self, callback_query_id: str, text: str | None = None
    ) -> dict:
        return {"ok": False, "description": "null notifier: nothing to acknowledge"}

    def from_operator(self, update: dict[str, Any]) -> bool:
        return False


def live_paging_disabled() -> bool:
    return os.environ.get(LIVE_PAGING_ENV, "").strip().lower() in _DISABLED_VALUES


def build_notifier():
    """
    Return the notifier this process should use. Raises if none is usable.

    Called once at the composition root (`orchestrator/main.py`) so a missing
    secret stops startup rather than surfacing as a page that never arrives.
    """
    if live_paging_disabled():
        logger.warning(
            "%s is set -- using the null notifier. Nothing will reach the "
            "operator.",
            LIVE_PAGING_ENV,
        )
        return NullNotifier()

    # Imported here rather than at module scope so that importing `notify` costs
    # nothing and pulls in no transport.
    from notify.telegram import TelegramNotConfigured, TelegramNotifier

    notifier = TelegramNotifier()
    try:
        notifier.check_configured()
    except TelegramNotConfigured as exc:
        # `from None`: the underlying exception's message is already
        # secret-free, but chaining it here would put the same text twice into
        # every traceback for no benefit.
        raise NotifierNotConfigured(str(exc)) from None
    return notifier
