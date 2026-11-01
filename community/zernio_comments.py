"""
The live comment transport: Zernio's inbox comments endpoints, both halves.

    GET  /v1/inbox/comments/{postId}?accountId=   list a post's comments
    POST /v1/inbox/comments/{postId}              {accountId, message, commentId}

`[VERIFIED live 2026-10-30]` the GET answers 200 on this account's plan (no
Inbox add-on needed) for Facebook and Instagram posts published through Zernio,
keyed by the Zernio post id we already store as `publications.platform_post_id`.
Entries carry `id`, `message`, `createdTime` and `from.isOwner`. The POST is
`[CITED]` docs.zernio.com/comments/reply-to-inbox-post, with `Idempotency-Key`
support; it has not been observed live, and the first live reply is that
observation.

REQ-003, here
---------------
Both methods take OUR publication id and resolve the post and account from OUR
`publications`/`accounts` rows, so neither can be pointed at somebody else's
post. And OUR OWN comments are dropped at this boundary (`from.isOwner`): every
post carries the system's own first comment (the install link, D-71), and an
ingest that stored it would have the Community Manager answering itself.

Why the reply sends an Idempotency-Key
----------------------------------------
`community/ingest.py` never retries a failed send (a doubled reply from a brand
account is the worse failure). The key covers the other half: a reply that
landed but whose response was lost in transit. Zernio replays the original
response for the same key and body for 24 hours instead of posting twice.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from community.ports import CommentsSourceUnavailable, FetchedComment
from connectors.ports import PlatformError

__all__ = ["ZernioOwnPostComments"]

#: Comments read per post per poll. A small page's posts carry a handful; the
#: cap only bounds a pathological thread.
LIST_LIMIT = 50


def _parse_time(value: Any) -> dt.datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    # Meta answers `+0000`, which fromisoformat rejects before 3.11's wider
    # parser on some inputs; normalise it to `+00:00`.
    if len(text) >= 5 and text[-5] in "+-" and text[-4:].isdigit():
        text = f"{text[:-2]}:{text[-2:]}"
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.timezone.utc)


class ZernioOwnPostComments:
    """
    `CommentsPort` and the reply transport, over one DB connection.

    `publisher_factory(account_id, platform)` exists so tests can hand in a
    client over an `httpx.MockTransport`; production uses `ZernioPublisher`.
    """

    def __init__(self, conn: Any, publisher_factory: Any = None) -> None:
        self._conn = conn
        if publisher_factory is None:
            from connectors.zernio_client import ZernioPublisher

            publisher_factory = ZernioPublisher
        self._factory = publisher_factory

    def _resolve(self, publication_id: int) -> tuple[Any, str, str]:
        row = self._conn.execute(
            "SELECT ch.platform, p.platform_post_id, acc.credential_ref "
            "  FROM publications p "
            "  JOIN channels ch ON ch.id = p.channel_id "
            "  JOIN accounts acc ON acc.channel_id = ch.id "
            " WHERE p.id = %s AND p.status = 'published' "
            " ORDER BY acc.id DESC LIMIT 1",
            (publication_id,),
        ).fetchone()
        if row is None or not row[1] or not (row[2] or "").strip():
            raise PlatformError(
                f"publication {publication_id} has no published post or no "
                f"Zernio account to read it through"
            )
        platform, post_id, account_id = row[0], str(row[1]), str(row[2]).strip()
        return self._factory(account_id=account_id, platform=platform), post_id, account_id

    # -- CommentsPort ---------------------------------------------------------

    def list_comments_on_own_post(
        self,
        *,
        publication_id: int,
        platform_post_id: str,
        since: dt.datetime | None,
    ) -> tuple[FetchedComment, ...]:
        try:
            client, post_id, account_id = self._resolve(publication_id)
            payload, _status, _rl = client._request(
                "GET",
                f"/v1/inbox/comments/{post_id}",
                params={"accountId": account_id, "limit": LIST_LIMIT},
            )
        except PlatformError as exc:
            raise CommentsSourceUnavailable(str(exc)) from None

        out: list[FetchedComment] = []
        for entry in payload.get("comments") or ():
            if not isinstance(entry, dict):
                continue
            author = entry.get("from") if isinstance(entry.get("from"), dict) else {}
            if author.get("isOwner") is True:
                continue
            comment_id = str(entry.get("id") or "").strip()
            body = str(entry.get("message") or "").strip()
            if not comment_id or not body:
                continue
            created = _parse_time(entry.get("createdTime"))
            if since is not None and created is not None and created <= since:
                continue
            out.append(
                FetchedComment(
                    platform_comment_id=comment_id, body=body, commented_at=created
                )
            )
        return tuple(out)

    # -- reply transport ------------------------------------------------------

    def reply_to_comment_on_own_post(
        self,
        *,
        publication_id: int,
        platform_comment_id: str,
        text: str,
    ) -> None:
        client, post_id, account_id = self._resolve(publication_id)
        client._request(
            "POST",
            f"/v1/inbox/comments/{post_id}",
            json_body={
                "accountId": account_id,
                "message": text,
                "commentId": platform_comment_id,
            },
            headers={
                "Idempotency-Key": f"reply-{publication_id}-{platform_comment_id}"
            },
        )

    # -- the D-71 first comment, checked after publish ------------------------

    def sent_first_comment(self, *, publication_id: int) -> str | None:
        """
        The `firstComment` this post was published with, read back from Zernio.

        `[VERIFIED live 2026-10-30]` `GET /v1/posts/{id}` echoes it under
        `platforms[].platformSpecificData.firstComment`. Read back rather than
        rebuilt, so the check compares against what was actually sent.
        """
        client, post_id, _account_id = self._resolve(publication_id)
        payload, _status, _rl = client._request("GET", f"/v1/posts/{post_id}")
        post = payload.get("post") if isinstance(payload.get("post"), dict) else payload
        for entry in post.get("platforms") or ():
            if isinstance(entry, dict) and entry.get("platform") == client.platform:
                data = entry.get("platformSpecificData") or {}
                text = data.get("firstComment") if isinstance(data, dict) else None
                return text.strip() if isinstance(text, str) and text.strip() else None
        return None

    def own_comment_bodies(self, *, publication_id: int) -> list[str]:
        """Bodies of OUR OWN comments on the post (`from.isOwner`)."""
        client, post_id, account_id = self._resolve(publication_id)
        payload, _status, _rl = client._request(
            "GET",
            f"/v1/inbox/comments/{post_id}",
            params={"accountId": account_id, "limit": LIST_LIMIT},
        )
        return [
            str(entry.get("message") or "")
            for entry in payload.get("comments") or ()
            if isinstance(entry, dict)
            and isinstance(entry.get("from"), dict)
            and entry["from"].get("isOwner") is True
        ]

    def comment_on_own_post(self, *, publication_id: int, text: str) -> None:
        """
        Post a top-level comment on OUR post: the same POST as a reply, with no
        `commentId`. `[CITED]` docs.zernio.com; the first live call is the
        observation. The key makes a lost response safe to retry.
        """
        client, post_id, account_id = self._resolve(publication_id)
        client._request(
            "POST",
            f"/v1/inbox/comments/{post_id}",
            json_body={"accountId": account_id, "message": text},
            headers={"Idempotency-Key": f"first-comment-{publication_id}"},
        )
