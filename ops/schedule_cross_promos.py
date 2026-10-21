r"""
Plan the cross-promotion slots for a week now, rather than waiting for Thursday.

The weekly calendar tick (`strategy_stage.run_weekly_calendar_tick`) plans
next week's cross-promotions on its own; this is for the week already running
or a week the tick has not reached. Same planner, same idempotency
(`strategy.cross_promo.plan_week`): a slot already planned or already past is
skipped. Dry run by default; `--apply` writes.

    .venv\Scripts\python.exe -m ops.schedule_cross_promos --week-start 2026-10-19
    .venv\Scripts\python.exe -m ops.schedule_cross_promos --week-start 2026-10-19 --apply
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys

from db.client import get_conn
from strategy import cross_promo


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ops.schedule_cross_promos")
    parser.add_argument("--week-start", required=True, help="the week's Monday, YYYY-MM-DD")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    week_start = dt.date.fromisoformat(args.week_start)
    if week_start.weekday() != 0:
        print(f"{week_start} is not a Monday", file=sys.stderr)
        return 2
    with get_conn() as conn:
        with conn.transaction():
            rows = cross_promo.plan_week(conn, week_start, apply=args.apply)
    for r in rows:
        print(f"{r['planned_for']:%Y-%m-%d %H:%M}Z  {r['host']:<14} promotes {r['promote']:<14} "
              f"{r['template_id']}  {r.get('content_item_id', '(dry run)')}")
    print(f"{len(rows)} slot(s)" + ("" if args.apply else " -- dry run, nothing written. Re-run with --apply."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
