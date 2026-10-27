"""
Mark planned video items as UGC, by hand: `content_attributes.template_id = 'ugc'`.

OPERATOR, 2026-10-26: the UGC format family is gated on `template_id: ugc`
(`generation/ugc.py`). Selection by an asset's `ugc_video.share` is the steady
state; this is how the operator FORCES one -- to see the first UGC post now
rather than waiting for the share to come round, or to put a specific planned
item into the family.

    python -m ops.mark_ugc --asset ginrummysuper --next 2          # dry run
    python -m ops.mark_ugc --asset ginrummysuper --next 2 --apply
    python -m ops.mark_ugc --asset word-match --items 412 415 --apply

WHAT IT WILL MARK, and every condition is a reason the item could not
otherwise be built as UGC:

  * `kind = 'video'` -- a UGC post is a people video.
  * status `planned` or `draft`, and NO variant yet -- an item already
    generating or generated is not re-routed under it.
  * a `content_attributes` row whose `template_id` is empty (or already `ugc`)
    -- a template another lane chose (a cut plan `B1:H05`, a cross-promotion
    `tpl:...`) is never overwritten.
  * a TACTIC -- the art-directed lane reaches the platform through
    `content_items.tactic_id`, and an operator-scheduled item has none, so it
    would be refused as undirected the moment it was claimed.

Dry run by default, like the other ops scripts: it prints what it would mark
and writes nothing until `--apply`.
"""

from __future__ import annotations

import argparse
import sys
from typing import Any, Sequence

from db.client import get_conn, log_event
from generation import ugc

#: Statuses the generation stage starts work from
#: (`generation_stage.GENERATION_INPUT_STATUSES`), restated to keep this script
#: importable without the stage's heavy imports; a test pins the two together.
MARKABLE_STATUSES = ("planned", "draft")

_ELIGIBLE_SQL = """
    SELECT i.id, i.status, a.format, a.template_id, i.planned_for
      FROM content_items i
      JOIN assets s ON s.id = i.asset_id
      JOIN content_attributes a ON a.content_item_id = i.id
     WHERE s.slug = %s
       AND i.kind = 'video'
       AND i.status = ANY(%s)
       AND i.tactic_id IS NOT NULL
       AND (a.template_id IS NULL OR a.template_id = '' OR a.template_id = %s)
       AND NOT EXISTS (SELECT 1 FROM content_variants v WHERE v.content_item_id = i.id)
"""


def eligible(conn: Any, asset_slug: str, *, items: Sequence[int] = (), next_n: int | None = None) -> list[dict]:
    """The items that may be marked, oldest planned first."""
    sql = _ELIGIBLE_SQL
    params: list[Any] = [asset_slug, list(MARKABLE_STATUSES), ugc.TEMPLATE_ID]
    if items:
        sql += " AND i.id = ANY(%s)"
        params.append([int(i) for i in items])
    sql += " ORDER BY COALESCE(i.planned_for, i.created_at), i.id"
    if next_n is not None:
        sql += " LIMIT %s"
        params.append(int(next_n))
    rows = conn.execute(sql, params).fetchall()
    return [
        {"id": r[0], "status": r[1], "format": r[2], "template_id": r[3], "planned_for": r[4]}
        for r in rows
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ops.mark_ugc", description=__doc__.split("\n\n")[0])
    parser.add_argument("--asset", required=True, help="asset slug, e.g. ginrummysuper")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--items", nargs="+", type=int, help="content item ids to mark")
    target.add_argument("--next", type=int, dest="next_n", help="mark the next N eligible video items")
    parser.add_argument("--apply", action="store_true", help="write; without it this is a dry run")
    args = parser.parse_args(argv)

    if args.next_n is not None and args.next_n < 1:
        parser.error("--next must be at least 1")

    with get_conn() as conn:
        rows = eligible(conn, args.asset, items=args.items or (), next_n=args.next_n)
        if args.items:
            missing = sorted(set(args.items) - {r["id"] for r in rows})
            for item_id in missing:
                print(
                    f"  skip {item_id}: not an eligible video item for {args.asset} "
                    f"(needs kind=video, status planned/draft, no variant yet, a tactic, "
                    f"and an empty template_id)",
                    file=sys.stderr,
                )
        if not rows:
            print(f"nothing to mark for {args.asset}")
            return 1 if args.items else 0
        for r in rows:
            already = ugc.is_ugc(r["template_id"])
            print(
                f"  item {r['id']}  {r['format'] or '-':<12} planned {r['planned_for'] or '-'}"
                f"{'  (already ugc)' if already else ''}"
            )
        if not args.apply:
            print(f"dry run: {len(rows)} item(s) would be marked ugc. Re-run with --apply.")
            return 0
        ids = [r["id"] for r in rows if not ugc.is_ugc(r["template_id"])]
        if ids:
            conn.execute(
                "UPDATE content_attributes SET template_id = %s "
                "WHERE content_item_id = ANY(%s) AND (template_id IS NULL OR template_id = '')",
                (ugc.TEMPLATE_ID, ids),
            )
            log_event(conn, "ops.ugc_marked", asset_slug=args.asset, content_item_ids=ids)
        conn.commit()
        print(f"marked {len(ids)} item(s) ugc for {args.asset}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
