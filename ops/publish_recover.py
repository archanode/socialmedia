"""
Resolve a stuck publish marker with what the operator actually observed (WR-07).

The dead end this closes
------------------------
A publish that times out leaves a `write_ahead_intents` row on purpose: a
timeout is a request that may well have landed, and clearing the marker would
erase the only evidence an attempt was in flight. The next run is then supposed
to probe the platform and find out.

In production it cannot. `ZernioPublisher` implements no `published_post_id`
probe -- deliberately, because Zernio documents no read surface keyed on a
caller-supplied reference, and a probe built on the analytics endpoint would
answer a different question and turn a known-unknown into a confident wrong
answer (02-04). So `_probe_published` raises `NeedsOperator`, and until this
module existed there was no operator verb to raise it TO: no way to inspect the
marker, no way to record an observation, and no way to clear it except
hand-written SQL against Supabase -- which is exactly the "clearing it blind"
the design forbids. Meanwhile `ops/health` fired `intent.stale` for that row on
every sweep, forever, teaching the operator to ignore it. That is the
alert-fatigue failure D-43 spends a paragraph guarding against elsewhere in this
same phase, arriving through a door nobody had checked.

What this does and does not do
------------------------------
It records an OBSERVATION. It never asks the platform and never infers: the
reason the marker is stuck is precisely that nobody can ask. `--evidence` is
mandatory for the same reason `ops/record_probe` makes it mandatory -- an
unevidenced resolution is an `[M]` laundered into a fact, arriving through the
operator rather than through the model, and the row it writes is one the system
will trust forever.

Both writes go through `clear_intent`, so the publications row and the marker
deletion land in ONE transaction (D-13). Resolving cannot half-happen.
"""

from __future__ import annotations

import argparse
import sys

import psycopg

from db.client import get_conn, log_event
from db.outbox import IntentNotFound, clear_intent, pending_intents
from publish.guard import idempotency_key_for
from publish.orchestrator import KIND

RESOLUTIONS = ("published", "not-published")


def _marker_for(conn: psycopg.Connection, content_item_id: int, channel_id: int):
    """The pending marker for this pair, or None. Read, never created."""
    key = idempotency_key_for(content_item_id, channel_id)
    for row in pending_intents(conn, KIND):
        if row["intent_key"] == key:
            return key, row
    return key, None


def _apply_published(content_item_id: int, channel_id: int, key: str, post_id: str):
    def apply(conn: psycopg.Connection) -> None:
        # ai_disclosed is True because the marker's existence proves it. The
        # guard runs unconditionally BEFORE begin_intent (D-41), so a marker can
        # only exist for a payload that already passed REQ-002. That is a fact
        # about the write order, not an assumption about the payload -- and it
        # is the only field here not sourced from the operator.
        conn.execute(
            "INSERT INTO publications "
            "(content_item_id, channel_id, idempotency_key, platform_post_id, "
            " ai_disclosed, status, published_at) "
            "VALUES (%s, %s, %s, %s, TRUE, 'published', now()) "
            "ON CONFLICT (idempotency_key) DO UPDATE SET "
            "  platform_post_id = EXCLUDED.platform_post_id, "
            "  status = 'published', "
            "  published_at = EXCLUDED.published_at, "
            "  error = NULL",
            (content_item_id, channel_id, key, post_id),
        )

    return apply


def _apply_not_published(content_item_id: int, channel_id: int, key: str, evidence: str):
    def apply(conn: psycopg.Connection) -> None:
        # `failed`, not "no row": the attempt happened and the forensic log
        # should say so. `_apply_publication`'s upsert promotes it to
        # `published` if a later attempt succeeds, so recording this does not
        # strand the item -- and the `status <> 'published'` clause means it can
        # never overwrite a real publication.
        conn.execute(
            "INSERT INTO publications "
            "(content_item_id, channel_id, idempotency_key, ai_disclosed, "
            " status, error) "
            "VALUES (%s, %s, %s, TRUE, 'failed', %s) "
            "ON CONFLICT (idempotency_key) DO UPDATE SET "
            "  status = 'failed', "
            "  error = EXCLUDED.error "
            "WHERE publications.status <> 'published'",
            (
                content_item_id,
                channel_id,
                key,
                ("resolved by operator as not published: " + evidence)[:1000],
            ),
        )

    return apply


def cmd_list(conn: psycopg.Connection) -> int:
    pending = pending_intents(conn, KIND)
    if not pending:
        print("No pending publish intents.")
        return 0

    print(str(len(pending)) + " pending publish intent(s):")
    print()
    for row in pending:
        print("  intent_key : " + str(row["intent_key"]))
        print("  attempt_id : " + str(row["attempt_id"]))
        print("  started_at : " + str(row["started_at"]))
        # The key is content_item:channel by construction, but it is PARSED
        # rather than assumed -- printing a command built from a mis-split key
        # hands the operator a wrong invocation, which is worse than printing
        # none at all.
        parts = str(row["intent_key"]).split(":")
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            base = (
                "python -m ops.publish_recover --content-item "
                + parts[0]
                + " --channel "
                + parts[1]
            )
            print(
                "  resolve    : "
                + base
                + " --resolve published --post-id <id> --evidence <what you saw>"
            )
            print(
                "               "
                + base
                + " --resolve not-published --evidence <what you saw>"
            )
        print()
    return 0


def cmd_resolve(conn: psycopg.Connection, args: argparse.Namespace) -> int:
    key, marker = _marker_for(conn, args.content_item, args.channel)
    if marker is None:
        print(
            "No pending publish intent for content item "
            + str(args.content_item)
            + " on channel "
            + str(args.channel)
            + " (key "
            + repr(key)
            + "). Nothing written -- run --list to see what is actually pending.",
            file=sys.stderr,
        )
        return 2

    if args.resolve == "published":
        apply = _apply_published(args.content_item, args.channel, key, args.post_id)
    else:
        apply = _apply_not_published(
            args.content_item, args.channel, key, args.evidence
        )

    try:
        clear_intent(conn, KIND, key, marker["attempt_id"], apply)
    except IntentNotFound:
        # Something else resolved it between the read and the write. Write
        # nothing: the other resolution is as authoritative as this one, and
        # racing it would produce two contradictory records of one publish.
        print(
            "The marker for "
            + repr(key)
            + " was resolved by something else while this command ran. "
            + "Nothing written.",
            file=sys.stderr,
        )
        return 3

    log_event(
        conn,
        "publish.recovered",
        content_item_id=args.content_item,
        channel_id=args.channel,
        idempotency_key=key,
        resolution=args.resolve,
        platform_post_id=args.post_id,
        evidence=args.evidence,
        source="operator",
    )
    print("Resolved " + key + " as " + args.resolve + ". Marker cleared.")
    return 0


def main(argv: list[str] | None = None, conn: psycopg.Connection | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m ops.publish_recover",
        description=(
            "Resolve a pending publish intent with what you observed on the "
            "platform. This never asks the platform itself."
        ),
    )
    ap.add_argument("--list", action="store_true", help="show pending publish intents")
    ap.add_argument("--content-item", type=int, help="content_items.id")
    ap.add_argument("--channel", type=int, help="channels.id")
    ap.add_argument(
        "--resolve",
        choices=RESOLUTIONS,
        help="what you observed: the post exists, or it does not",
    )
    ap.add_argument(
        "--post-id", help="the platform's post id; required with 'published'"
    )
    ap.add_argument(
        "--evidence",
        help="what you actually looked at. Required, non-empty -- an "
        "unevidenced resolution is a guess with a timestamp on it.",
    )
    args = ap.parse_args(argv)

    if args.list:
        if conn is not None:
            return cmd_list(conn)
        with get_conn() as owned:
            return cmd_list(owned)

    if args.resolve is None:
        ap.error("one of --list or --resolve is required")
    if args.content_item is None or args.channel is None:
        ap.error("--content-item and --channel are required with --resolve")
    if not (args.evidence or "").strip():
        ap.error(
            "--evidence is required: name what you looked at, so the row this "
            "writes can be re-checked by somebody who was not here"
        )
    if args.resolve == "published" and not (args.post_id or "").strip():
        ap.error(
            "--post-id is required with 'published': a publication row with no "
            "platform post id cannot be reconciled with anything, and is the "
            "same unknown state with more confidence attached to it"
        )
    if args.resolve == "not-published" and args.post_id:
        ap.error("--post-id makes no sense with 'not-published'")

    if conn is not None:
        return cmd_resolve(conn, args)
    with get_conn() as owned:
        return cmd_resolve(owned, args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
