"""
Re-time weeks that were planned before the time-block fix (2026-10-30).

    python -m ops.retime_planned            # dry run: print old -> new times
    python -m ops.retime_planned --apply

Before the fix every compound label (`weekday_evening`, `weekend_morning`,
`et_21_22`) fell to the 13:00 default, so both of a channel's daily posts were
planned a minute apart at one in the afternoon, and `weekend_*` slots sat on
Mondays. The weekly calendar tick plans a week ahead, so the week it already
wrote keeps the old times unless it is re-timed.

Only WHOLE weeks still entirely in the future are touched: a week whose first
slot has passed, or which has any item approved or published, is left alone,
because its slot indices no longer map onto days. Per (tactic, week) the items
are re-seated with `strategy.allocator.arrange_time_blocks` -- which only swaps
`time_block` values between slots of the same exploration class -- and
re-timed with `slot_planned_for`. Nothing else about an item changes.
"""

from __future__ import annotations

import argparse
import datetime as dt
from collections import defaultdict

#: Statuses a not-yet-published item can have and still be re-timed.
RETIMEABLE = ("planned", "generated", "gate_failed", "needs_reconciliation", "declined")


def _week_start(moment: dt.datetime) -> dt.datetime:
    """Midnight-UTC Monday of the AUDIENCE-local week `moment` falls in."""
    from strategy.allocator import AUDIENCE_TZ

    local = moment.astimezone(AUDIENCE_TZ).date()
    monday = local - dt.timedelta(days=local.weekday())
    return dt.datetime(monday.year, monday.month, monday.day, tzinfo=dt.timezone.utc)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ops.retime_planned", description=__doc__.split("\n\n")[0])
    parser.add_argument("--apply", action="store_true", help="write the new times (default: dry run)")
    args = parser.parse_args(argv)

    from db.client import get_conn, log_event
    from strategy.allocator import (
        AUDIENCE_TZ,
        arrange_time_blocks,
        slot_planned_for,
    )

    now = dt.datetime.now(dt.timezone.utc)
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT ci.id, ci.tactic_id, ci.planned_for, ci.is_exploration, ci.status, "
            "       ca.time_block, a.slug "
            "  FROM content_items ci "
            "  JOIN content_attributes ca ON ca.content_item_id = ci.id "
            "  JOIN assets a ON a.id = ci.asset_id "
            " WHERE ci.tactic_id IS NOT NULL AND ci.planned_for > %s "
            "   AND COALESCE(ci.is_test, false) = false "
            " ORDER BY ci.tactic_id, ci.planned_for, ci.id",
            (now,),
        ).fetchall()
        weeks: dict[tuple[int, dt.datetime], list[tuple]] = defaultdict(list)
        for row in rows:
            weeks[(row[1], _week_start(row[2]))].append(row)

        changed = 0
        for (tactic_id, week_start), items in sorted(weeks.items(), key=lambda kv: (kv[0][1], kv[0][0])):
            if week_start <= now or any(item[4] not in RETIMEABLE for item in items):
                continue
            slug = items[0][6]
            slots = len(items)
            exploring = frozenset(i for i, item in enumerate(items) if item[3])
            combos = [{"time_block": item[5]} for item in items]
            arranged = arrange_time_blocks(combos, slots, week_start, exploring)
            for index, item in enumerate(items):
                block = arranged[index]["time_block"]
                new_time = slot_planned_for(week_start, index, slots, block)
                if new_time == item[2] and block == item[5]:
                    continue
                old_local = item[2].astimezone(AUDIENCE_TZ).strftime("%a %H:%M")
                new_local = new_time.astimezone(AUDIENCE_TZ).strftime("%a %H:%M")
                print(f"{slug:18} item {item[0]:5}  {old_local} {item[5]:18} -> {new_local} {block}")
                changed += 1
                if args.apply:
                    conn.execute(
                        "UPDATE content_items SET planned_for = %s WHERE id = %s",
                        (new_time, item[0]),
                    )
                    if block != item[5]:
                        conn.execute(
                            "UPDATE content_attributes SET time_block = %s "
                            "WHERE content_item_id = %s",
                            (block, item[0]),
                        )
        if args.apply:
            log_event(conn, "strategy.retimed_planned_weeks", items=changed)
            print(f"{changed} item(s) re-timed.")
        else:
            print(f"{changed} item(s) would change; pass --apply to write.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
