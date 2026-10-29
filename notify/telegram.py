"""
The live NotificationPort: raw httpx against the Telegram Bot API (RESEARCH §7).

    python -m notify.telegram --test        # sends ONE real page, for the human check
    python -m notify.telegram --check       # confirms both secrets are readable, sends nothing

Why raw httpx and not python-telegram-bot
------------------------------------------
RESEARCH §7 checked the dependency-weight objection and found it did not hold --
`python-telegram-bot`'s only mandatory dependency is `httpx`, which is already
pinned here. It is still the wrong tool: its value is the
`Application`/handler/webhook/job-queue framework, and the job queue is itself a
second APScheduler instance next to the one this process already runs. What D-21
actually needs is "send a message, and later receive a button press" -- two HTTP
calls. Raw httpx adds zero dependencies and zero unused surface.

The token is a URL path segment, and that is a security problem
----------------------------------------------------------------
Telegram puts the bot token in the URL: `api.telegram.org/bot<TOKEN>/sendMessage`.
So `httpx`'s own `raise_for_status()` produces
`Client error '401 Unauthorized' for url 'https://api.telegram.org/bot<TOKEN>/...'`
-- the token, verbatim, in an exception message that would land in the NSSM log
file, in any dead_letter row that records the error, and in every traceback.

Nothing in this module lets an httpx exception escape. Every failure is
re-raised as a `TelegramError` whose message has been scrubbed, with
`from None` so the chained original -- which carries `.request.url` -- is
dropped rather than merely hidden. That is threat T-01-22, and it is a default
of the library rather than a mistake somebody has to make.

Secrets are read at CALL TIME (D-22)
------------------------------------
Not cached on the instance, not passed to the constructor. Two reasons: an
operator who rotates the bot token must not have to restart the service, and a
constructor argument is an invitation for a caller to source the token from an
env var or a config file, which is exactly what D-22 forbids. The cost is one
Credential Manager read per call, which is microseconds and local.

Approvals are LIVE -- this section used to say they were scaffolding
--------------------------------------------------------------------
These four methods were written in Phase 1 as scaffolding (D-21, D-28), and this
docstring said so, including the sentence "Nothing in Phase 1 consumes a
callback." That sentence was true when written and stopped being true on
2026-08-27, when commit `7ada896` wired `publish/orchestrator.py::approve_and_
begin` to consume exactly these callbacks. On 2026-08-31 that path published
this system's first and so far only real post. The claim survived four months
of reading because it was specific, confident, and nobody re-checked it --
which is the same failure mode `requirements.txt` records for the
`claude-agent-sdk` pin.

Current fact: `request_approval`, `poll_updates`, `answer_callback_query` and
`from_operator` are all consumed in production by `publish/orchestrator.py`'s
approval flow. Phase 7 adds a SECOND consumer -- the dashboard -- which reaches
the same finalization transaction through `approve_and_begin_now` rather than
through this module; `notifier=None` is a supported silent mode there precisely
so loading a web page does not page the operator's phone.

`from_operator` is the T-01-23 spoofing control and it is load-bearing, not
advisory: Telegram delivers updates from ANY chat the bot is in, so a consumer
that parses `callback_data` without this check lets anyone who finds the bot
approve this system's publications. `_await_operator_decision` calls it on every
update it acts on.
"""

from __future__ import annotations

import argparse
import html
import logging
import re
import sys
from typing import Any, Sequence

import httpx
from ops.secrets import get_secret

logger = logging.getLogger(__name__)

__all__ = [
    "API_BASE",
    "CHAT_ID_ENTRY",
    "KEYRING_SERVICE",
    "MAX_MESSAGE_CHARS",
    "TIMEOUT_SECONDS",
    "TOKEN_ENTRY",
    "TelegramError",
    "TelegramNotConfigured",
    "TelegramNotifier",
]

KEYRING_SERVICE = "media-system"
TOKEN_ENTRY = "telegram_bot_token"
CHAT_ID_ENTRY = "telegram_chat_id"

API_BASE = "https://api.telegram.org"

# A pager on the failure path must not block it. 10s is RESEARCH §7's figure.
TIMEOUT_SECONDS = 10.0

# Long polling: the server holds the request open for up to POLL_SECONDS, so the
# client timeout has to exceed it or every poll ends in a client-side timeout.
POLL_SECONDS = 30
POLL_TIMEOUT_SECONDS = 35.0

# Telegram rejects a sendMessage over 4096 characters outright. A dead_letter
# payload with a traceback is comfortably over it -- so without truncation the
# pager fails on precisely the failures worth paging about.
MAX_MESSAGE_CHARS = 4096
_TRUNCATION_SUFFIX = "\n[truncated]"

_REDACTION = "<REDACTED>"

#: File suffixes previewed through `sendVideo` rather than `sendPhoto`. The set
#: is what this pipeline actually produces (ffmpeg emits .mp4; the rest are the
#: common container spellings a hand-made `run_submit` post might carry), not an
#: attempt at completeness -- an unknown suffix falls back to sendPhoto and, if
#: Telegram refuses it, to the text-only ask, which is the behaviour every
#: preview had before this existed.
VIDEO_PREVIEW_SUFFIXES = frozenset({".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"})


# ---------------------------------------------------------------------------
# httpx logs the token, by default, at INFO
# ---------------------------------------------------------------------------
#
# `[V] observed this session`: with the module's own logging clean, a page still
# produced this record --
#
#   INFO httpx: HTTP Request: POST
#   https://api.telegram.org/bot<TOKEN>/sendMessage "HTTP/1.1 200 OK"
#
# httpx's client logs every request line at INFO, and Telegram's token is a URL
# path segment. Under NSSM that INFO record goes straight into
# logs\service.log, so the bot token would be sitting in plaintext in a log file
# on disk after the very first successful page. Nothing in this module produced
# it and no amount of care in this module's own log calls would have prevented
# it. That is threat T-01-22 arriving as a LIBRARY DEFAULT.
#
# The fix is a redacting filter on httpx's logger rather than silencing it:
# silencing loses the request/response diagnostics that make a paging failure
# debuggable, and it would also silence httpx for every other future caller. The
# pattern matches Telegram's documented token shape (`<bot_id>:<secret>`) so the
# filter needs no access to the secret itself.
_BOT_TOKEN_IN_URL = re.compile(r"/bot\d+:[A-Za-z0-9_\-]+")


class _RedactBotToken(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            return True
        if "/bot" in message:
            # Collapse args into the already-rendered message. Rewriting
            # record.msg alone would leave the token in record.args, and any
            # structured/JSON handler reads args.
            record.msg = _BOT_TOKEN_IN_URL.sub("/bot" + _REDACTION, message)
            record.args = ()
        return True



def install_token_log_filter() -> None:
    """
    Idempotently attach the redacting filter to httpx's logger.

    Called at import of this module: the leak exists from the first request, so
    the guard has to be in place before any caller can make one, and relying on
    an application to remember a setup call is relying on the thing that will be
    forgotten.
    """
    httpx_logger = logging.getLogger("httpx")
    if not any(isinstance(f, _RedactBotToken) for f in httpx_logger.filters):
        httpx_logger.addFilter(_RedactBotToken())


install_token_log_filter()


class TelegramNotConfigured(RuntimeError):
    """A required Telegram secret is absent from the machine-scoped secret store."""


class TelegramError(RuntimeError):
    """A Telegram API call failed. The message is scrubbed of both secrets."""


def _scrub(text: str, *secrets: str | None) -> str:
    """Replace every occurrence of each secret with a redaction marker."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, _REDACTION)
    return text


def _fit(text: str, limit: int = MAX_MESSAGE_CHARS) -> str:
    """
    Truncate to Telegram's limit without cutting an HTML entity in half.

    Cutting mid-entity (`&am`) or mid-tag (`<b`) produces text Telegram's HTML
    parser rejects with a 400 -- turning "the page was too long" into "the page
    never arrived", which is a strictly worse failure.
    """
    if len(text) <= limit:
        return text
    cut = text[: limit - len(_TRUNCATION_SUFFIX)]
    amp = cut.rfind("&")
    if amp != -1 and ";" not in cut[amp:]:
        cut = cut[:amp]
    lt = cut.rfind("<")
    if lt != -1 and ">" not in cut[lt:]:
        cut = cut[:lt]
    return cut + _TRUNCATION_SUFFIX


def format_page(title: str, body: str, meta: dict[str, Any]) -> str:
    """
    Build the HTML message body. Everything caller-supplied is escaped.

    Escaping is not politeness -- a Python error string routinely contains
    `<class 'RuntimeError'>`, which is not valid HTML, and Telegram answers 400
    rather than delivering it mangled.
    """
    lines = [f"<b>{html.escape(str(title))}</b>", html.escape(str(body))]
    if meta:
        lines.append("")
        lines.extend(
            f"{html.escape(str(key))}={html.escape(str(value))}"
            for key, value in meta.items()
        )
    return _fit("\n".join(lines))


class TelegramNotifier:
    """
    NotificationPort over the Telegram Bot API.

    `transport` exists solely so tests can hand in an `httpx.MockTransport`.
    There is deliberately no way to inject the token or the chat id -- see the
    module docstring.
    """

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        service: str = KEYRING_SERVICE,
    ) -> None:
        self._transport = transport
        self._service = service

    # -- secrets -------------------------------------------------------------

    def _secret(self, entry: str) -> str:
        value = get_secret(entry)
        if not value:
            raise TelegramNotConfigured(
                f"No {entry!r} in the machine-scoped secret store under service "
                f"{self._service!r}. Store it with:  .venv\\Scripts\\python.exe "
                f"ops/store_secret.py {entry}"
            )
        return value.strip()

    def check_configured(self) -> None:
        """Raise TelegramNotConfigured unless both secrets are readable."""
        self._secret(TOKEN_ENTRY)
        self._secret(CHAT_ID_ENTRY)

    # -- transport -----------------------------------------------------------

    def _call(
        self,
        method: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        timeout: float = TIMEOUT_SECONDS,
    ) -> dict[str, Any]:
        # Fetched OUTSIDE the try: a missing secret is a configuration error and
        # must surface as TelegramNotConfigured, not be rewritten into a
        # transport error by the handler below.
        token = self._secret(TOKEN_ENTRY)
        chat_id = get_secret(CHAT_ID_ENTRY)

        url = f"{API_BASE}/bot{token}/{method}"
        try:
            with httpx.Client(transport=self._transport) as client:
                if files is not None:
                    # MULTIPART, for sendPhoto. `params` carries the form fields
                    # beside the file rather than going on the query string:
                    # a caption is arbitrary operator-facing text and a URL is
                    # the wrong place for it. Checked before `json_body` because
                    # the two are mutually exclusive and a file upload cannot be
                    # expressed as a JSON body.
                    response = client.post(
                        url, data=params or {}, files=files, timeout=timeout
                    )
                elif json_body is not None:
                    response = client.post(url, json=json_body, timeout=timeout)
                else:
                    response = client.get(url, params=params or {}, timeout=timeout)
                response.raise_for_status()
                payload = response.json()
        except Exception as exc:  # noqa: BLE001 -- deliberately broad, see below
            # Broad on purpose. The point is not to classify the failure, it is
            # to guarantee that NO exception carrying the URL (and therefore the
            # token) escapes this module. A narrower except would leave whatever
            # httpx raises next release as an uncovered leak.
            #
            # `from None` rather than `from exc`: the chained httpx exception
            # holds `.request.url`, so chaining would put the token back into
            # the traceback that this line exists to keep it out of.
            raise TelegramError(
                f"Telegram {method} failed: {_scrub(str(exc), token, chat_id)}"
            ) from None

        if isinstance(payload, dict) and payload.get("ok") is False:
            # A 200 with ok=false is Telegram's shape for some errors. Treating
            # it as success would report a page as delivered that never was.
            raise TelegramError(
                f"Telegram {method} returned ok=false: "
                f"{_scrub(str(payload.get('description', payload)), token, chat_id)}"
            )

        # Length and method only. Never the text (it can quote a payload), never
        # the chat id, never the token.
        logger.info(
            "telegram %s ok (%d bytes sent%s)",
            method,
            len(str(json_body or params)),
            f", {sorted(files)} uploaded" if files else "",
        )
        return payload

    # -- NotificationPort ----------------------------------------------------

    def page(self, title: str, body: str, **meta: Any) -> None:
        chat_id = self._secret(CHAT_ID_ENTRY)
        self._call(
            "sendMessage",
            json_body={
                "chat_id": chat_id,
                "text": format_page(title, body, meta),
                "parse_mode": "HTML",
                # An alert with a link preview unfurling under it is noise, and
                # a preview fetch is an outbound request nobody asked for.
                "disable_web_page_preview": True,
            },
        )

    def request_approval(
        self,
        text: str,
        content_item_id: int,
        *,
        media_path: str | None = None,
        media_paths: Sequence[str] | None = None,
    ) -> dict:
        """
        Ask the operator, showing them the thing they are being asked about.

        WHY THE IMAGE IS SENT. Before this, the approval was a single line --
        "Publish content item 15 to 1 channel(s)?" -- with Approve and Reject
        under it. The operator's words on 2026-09-10, after approving the first
        fully generated post: "I want to see the post itself (text and image) on
        the telegram request, otherwise what am I even approving?" They are
        right, and it is not a cosmetic point: REQ-001 makes this human decision
        the transaction boundary for publishing, and D-39 rejected auto-approval
        precisely so the approval row encodes a real decision. An approval given
        without sight of the content is the same empty row by another route.

        TWO MESSAGES, and the split is deliberate. Telegram caps a photo CAPTION
        at 1024 characters and a message at 4096, and the caption under review
        is routinely longer than 1024 -- the first Facebook post's ran to ~700
        and Instagram carousels run longer. Truncating the very text being
        approved is the one thing this must not do. So the photo goes first with
        a short header, and the FULL text follows in its own message carrying
        the buttons.

        The buttons live on exactly ONE message. Two sets would give the
        operator two callback_data payloads for one decision, and
        `_await_operator_decision` would answer whichever arrived first while
        the other spun in the client.

        A missing or unreadable file does NOT block the approval. The operator
        still needs to be asked; they simply get the text-only form, which is
        what every caller got before this existed. Failing here would convert a
        preview problem into an unpublishable post.
        """
        chat_id = self._secret(CHAT_ID_ENTRY)
        keyboard = {
            "inline_keyboard": [
                [
                    {
                        "text": "Approve",
                        "callback_data": f"approve:{content_item_id}",
                    },
                    {
                        "text": "Reject",
                        "callback_data": f"reject:{content_item_id}",
                    },
                ]
            ]
        }

        if media_paths and len(media_paths) >= 2:
            # A CAROUSEL (2026-10-06): every slide, as one album, so the
            # operator approves the post and not just its cover. Same fail-open
            # rule as the single photo -- a preview problem must never become
            # an unpublishable post -- and the keyboard stays on its own
            # message below, for the one-set-of-buttons reason above.
            try:
                self._send_preview_album(chat_id, media_paths, content_item_id)
            except Exception as exc:  # noqa: BLE001 - see the docstring
                logger.warning(
                    "approval preview album not sent for item %s (%s); asking "
                    "with text only",
                    content_item_id,
                    type(exc).__name__,
                )
        elif media_path:
            try:
                self._send_preview_photo(chat_id, media_path, content_item_id)
            except Exception as exc:  # noqa: BLE001 - see the docstring
                logger.warning(
                    "approval preview photo not sent for item %s (%s); asking "
                    "with text only",
                    content_item_id,
                    type(exc).__name__,
                )

        return self._call(
            "sendMessage",
            json_body={
                "chat_id": chat_id,
                "text": html.escape(str(text)),
                "parse_mode": "HTML",
                "reply_markup": keyboard,
                # The caption under review frequently contains the attribution
                # link. An unfurled preview of the store page under it is noise
                # over the text the operator is trying to read.
                "disable_web_page_preview": True,
            },
        )

    def _send_preview_photo(
        self, chat_id: str, media_path: str, content_item_id: int
    ) -> dict:
        """
        Upload the actual bytes, not a URL.

        A URL would need the asset to be publicly reachable before the operator
        has approved publishing it, which inverts the gate. `sendPhoto` /
        `sendVideo` with a multipart file has no such requirement, and the
        bytes are the ones on disk about to be published.

        VIDEO GOES THROUGH sendVideo, and the branch is the fix, not a
        nicety. Every preview used to go through `sendPhoto`, so an mp4 got a
        400 from Telegram, the caller's fail-open handler downgraded the ask to
        text-only, and the operator approved every VIDEO post blind -- on
        exactly the media type they can least judge from a caption. The method
        is picked from the file extension because that is what is knowable
        here: the variant's asset_path is a local file the pipeline named, and
        an extension this table does not know falls back to sendPhoto, which is
        the pre-existing behaviour for exactly those files.
        """
        import pathlib as _pathlib

        path = _pathlib.Path(media_path)
        is_video = path.suffix.lower() in VIDEO_PREVIEW_SUFFIXES
        with path.open("rb") as handle:
            return self._call(
                "sendVideo" if is_video else "sendPhoto",
                params={
                    "chat_id": chat_id,
                    "caption": f"Item {content_item_id} - review the caption below",
                },
                files={("video" if is_video else "photo"): (path.name, handle)},
            )

    def _send_preview_album(
        self, chat_id: str, media_paths: Sequence[str], content_item_id: int
    ) -> dict:
        """
        A carousel's slides as ONE `sendMediaGroup` album, uploaded as bytes.

        Bytes for `_send_preview_photo`'s reason: a URL would need the slides
        public before the operator has approved publishing them. Each file is
        attached as `attach://slideN` in a multipart body, which is Telegram's
        documented way to upload several files in one media-group call.

        Telegram albums hold 2..10 items -- the same bounds migration 036 puts
        on `media_paths` -- so nothing is truncated for a valid carousel; the
        slice is a guard against a caller that was not held to the contract.
        The caption goes on the FIRST item only, which is where Telegram shows
        an album's caption. No buttons: a media group cannot carry an inline
        keyboard, which is the other reason the keyboard has its own message.
        """
        import contextlib
        import json as _json
        import pathlib as _pathlib

        slides = [_pathlib.Path(p) for p in list(media_paths)[:10]]
        with contextlib.ExitStack() as stack:
            files: dict[str, Any] = {}
            media: list[dict[str, Any]] = []
            for index, path in enumerate(slides):
                name = f"slide{index}"
                files[name] = (path.name, stack.enter_context(path.open("rb")))
                entry: dict[str, Any] = {"type": "photo", "media": f"attach://{name}"}
                if index == 0:
                    entry["caption"] = (
                        f"Item {content_item_id} - carousel, {len(slides)} slides "
                        f"- review the caption below"
                    )
                media.append(entry)
            return self._call(
                "sendMediaGroup",
                params={"chat_id": chat_id, "media": _json.dumps(media)},
                files=files,
            )

    def send_buttons(self, text: str, reply_markup: dict[str, Any]) -> dict:
        """
        One HTML message with an inline keyboard. The share queue's card.

        The caller owns the markup (`publish/share_queue.build_share_card`) and
        escapes its own text; this method only delivers it. Link previews are
        off for `page`'s reason: the card links a post and a group, and two
        unfurled previews would bury the buttons.
        """
        chat_id = self._secret(CHAT_ID_ENTRY)
        return self._call(
            "sendMessage",
            json_body={
                "chat_id": chat_id,
                "text": _fit(text),
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
                "reply_markup": reply_markup,
            },
        )

    # -- Phase 7 scaffolding -------------------------------------------------

    def poll_updates(self, offset: int | None = None) -> list[dict[str, Any]]:
        """
        Long-poll getUpdates. Returns raw updates, unfiltered.

        Unfiltered on purpose: `offset` bookkeeping must advance past updates
        from other chats too, or a single stray message from a stranger wedges
        the poll loop forever re-reading the same batch. Filtering is
        `from_operator`'s job, applied by whoever ACTS on an update.
        """
        params: dict[str, Any] = {"timeout": POLL_SECONDS}
        if offset is not None:
            params["offset"] = offset
        payload = self._call(
            "getUpdates", params=params, timeout=POLL_TIMEOUT_SECONDS
        )
        return list(payload.get("result", []))

    def answer_callback_query(
        self, callback_query_id: str, text: str | None = None
    ) -> dict:
        """
        Acknowledge a button press.

        Telegram spins the button until this is called, so an approval flow that
        forgets it looks broken to the operator even when it worked.
        """
        body: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text is not None:
            body["text"] = html.escape(str(text))
        return self._call("answerCallbackQuery", json_body=body)

    def from_operator(self, update: dict[str, Any]) -> bool:
        """
        T-01-23: is this update from the stored operator chat?

        Telegram delivers updates from every chat the bot is in. A consumer that
        acts on `callback_data` without this check lets anyone who finds the bot
        approve this system's publications.
        """
        expected = str(self._secret(CHAT_ID_ENTRY))
        for key in ("callback_query", "message", "edited_message"):
            item = update.get(key)
            if not isinstance(item, dict):
                continue
            chat = item.get("message", {}).get("chat") if key == "callback_query" else item.get("chat")
            if isinstance(chat, dict) and str(chat.get("id")) == expected:
                return True
        return False


# ---------------------------------------------------------------------------
# CLI -- the human check for ROADMAP criterion 3
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="notify.telegram")
    parser.add_argument(
        "--test",
        action="store_true",
        help="send ONE real page to the operator chat (the end-of-phase human check)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="confirm both secrets are readable; sends nothing",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    notifier = TelegramNotifier()

    if args.check:
        notifier.check_configured()
        print("OK: telegram_bot_token and telegram_chat_id are both readable.")
        return 0

    if args.test:
        import datetime
        import socket

        notifier.page(
            "media-system: test page",
            "If you are reading this on your phone, ROADMAP criterion 3's "
            "human-visible half is satisfied. Sent by `python -m notify.telegram "
            "--test`; no pipeline failed.",
            host=socket.gethostname(),
            sent_at=datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
        )
        print("Sent. Check the operator's Telegram chat.")
        return 0

    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
