"""
The Facebook group share queue from the command line (operator 2026-11-30).

"Lets move the queue for group shares ... also to this chat so I can bulk
approve here." The Telegram card and the dashboard's /shares page stay; this
is a third front end over the SAME functions (`publish.share_queue`), so a
decision made here is recorded exactly as a tap there would be, with
`decided_via` / `verified_by` saying where it came from.

WHAT IT NEVER DOES: share anything. Sharing into a group stays a human act in
Facebook -- Meta removed the Groups API in v19, and automating the share
breaks Meta's Terms as well as REQ-003/REQ-013/D-29 (CLAUDE.md, migration 039).
`done` records that the operator ALREADY shared; it is not a share button.

Usage:
    python -m ops.shares status              # one-line digest: what is waiting on you
    python -m ops.shares groups [--brand SLUG] [--status candidate]
    python -m ops.shares set-group 3 5 7 --status joined --promo-rule allowed
    python -m ops.shares tasks [--brand SLUG]
    python -m ops.shares done 12 13 14       # you shared these in Facebook
    python -m ops.shares skip 15
    python -m ops.shares declined 16         # the group rejected it; pauses the group
"""

from __future__ import annotations

import argparse
from typing import Any

from db.client import get_conn
from publish.share_queue import (
    PROMO_RULES,
    ROSTER_STATUSES,
    record_share_outcome,
    roster_rows,
    share_queue_rows,
    update_group,
)

VIA = "cli"
VERIFIED_BY = "operator:cli"
OUTCOMES = {"done": "shared", "skip": "skipped", "declined": "declined"}


def _asset_id(conn: Any, slug: str | None) -> int | None:
    if slug is None:
        return None
    row = conn.execute("SELECT id FROM assets WHERE slug = %s", (slug,)).fetchone()
    if row is None:
        raise SystemExit(f"no brand with slug {slug!r}")
    return int(row[0])


def status_digest(conn: Any) -> dict[str, Any]:
    """What is waiting on the operator: pending share tasks, and groups to review."""
    tasks = share_queue_rows(conn)
    candidates = [r for r in roster_rows(conn) if r["status"] == "candidate"]
    return {
        "pending_task_ids": sorted(r["id"] for r in tasks),
        "oldest_expiry": min((r["expires_at"] for r in tasks), default=None),
        "candidate_group_ids": sorted(r["id"] for r in candidates),
    }


def cmd_status(conn: Any, args: argparse.Namespace) -> None:
    d = status_digest(conn)
    ids = d["pending_task_ids"]
    if ids:
        print(f"SHARES WAITING: {len(ids)} task(s) {ids}, "
              f"first expires {d['oldest_expiry']:%a %d %b %H:%M} UTC")
    else:
        print("No share tasks waiting.")
    if d["candidate_group_ids"]:
        print(f"{len(d['candidate_group_ids'])} group(s) still 'candidate' (not joined, "
              f"so they get no tasks): {d['candidate_group_ids']}")


def cmd_groups(conn: Any, args: argparse.Namespace) -> None:
    rows = roster_rows(conn, asset_id=_asset_id(conn, args.brand))
    if args.status:
        rows = [r for r in rows if r["status"] == args.status]
    if not rows:
        print("No groups.")
        return
    for r in rows:
        members = r["member_count"] if r["member_count"] is not None else "?"
        print(f"#{r['id']:<4} {r['brand'][:18]:18} {r['status']:9} "
              f"rule={r['promo_rule'] or 'unchecked':18} members={members:<7} "
              f"shared={r['shared']} declined={r['declined']}")
        print(f"      {r['name']}  {r['url']}")
        if r["notes"]:
            print(f"      notes: {str(r['notes'])[:160]}")


def cmd_set_group(conn: Any, args: argparse.Namespace) -> None:
    for group_id in args.ids:
        with conn.transaction():
            update_group(conn, group_id, status=args.status,
                         promo_rule=args.promo_rule, verified_by=VERIFIED_BY)
        print(f"#{group_id}: status={args.status or '(unchanged)'} "
              f"rule={args.promo_rule or '(unchanged)'}")


def cmd_tasks(conn: Any, args: argparse.Namespace) -> None:
    rows = share_queue_rows(conn, asset_id=_asset_id(conn, args.brand))
    if not rows:
        print("No pending share tasks.")
        return
    for r in reversed(rows):  # oldest first: the order to work through them
        print(f"task #{r['id']}  {r['brand']}  ->  {r['group_name']}  "
              f"(expires {r['expires_at']:%a %d %b %H:%M} UTC)")
        print(f"  group: {r['group_url']}")
        print(f"  post:  {r['post_url']}")
        print(f"  intro: {r['intro_text']}")
        print()


def cmd_outcome(conn: Any, args: argparse.Namespace) -> None:
    outcome = OUTCOMES[args.command]
    for task_id in args.ids:
        print(f"task #{task_id}: {record_share_outcome(conn, task_id, outcome, via=VIA)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ops.shares", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="one-line digest of what is waiting")

    g = sub.add_parser("groups", help="list the group roster")
    g.add_argument("--brand")
    g.add_argument("--status", choices=ROSTER_STATUSES)

    s = sub.add_parser("set-group", help="bulk-update groups")
    s.add_argument("ids", type=int, nargs="+")
    s.add_argument("--status", choices=ROSTER_STATUSES)
    s.add_argument("--promo-rule", choices=PROMO_RULES)

    t = sub.add_parser("tasks", help="pending share tasks, oldest first")
    t.add_argument("--brand")

    for verb in OUTCOMES:
        o = sub.add_parser(verb, help=f"mark tasks {OUTCOMES[verb]}")
        o.add_argument("ids", type=int, nargs="+")

    args = parser.parse_args(argv)
    if args.command == "set-group" and not (args.status or args.promo_rule):
        parser.error("set-group needs --status and/or --promo-rule")
    with get_conn() as conn:
        {"status": cmd_status, "groups": cmd_groups, "set-group": cmd_set_group, "tasks": cmd_tasks}.get(
            args.command, cmd_outcome
        )(conn, args)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
