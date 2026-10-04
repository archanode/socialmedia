"""
Schedule Gin Rummy Super's video posts for a run of days, from the operator's
video guide (GRS_VIDEO_SYSTEM_PROMPT.md).

OPERATOR, 2026-10-04: "create new video posts (stories/reels/video posts) for
gin rummy super channels for the next 2 weeks ... starting from tomorrow", at a
cadence of one reel and one story a day per platform, auto-approved.

WHAT THIS WRITES. Per day: one `reel` item (published by the publish tick to
Instagram AND Facebook -- one item, every channel whose platform lists the
format) and one `story_video` item (Instagram only: the format catalogue has no
Facebook video story, and Zernio's Facebook stories carry no caption, so the
caption-borne "Made with AI" disclosure REQ-002 requires on Facebook could not
ride on one). Each item gets a full `content_attributes` row whose
`template_id` is the cut plan (`B1:H05:2` = body, hook, headline index), so the
video that renders is the one scheduled here. `generation.grs_cut` reads it.

`tactic_id` IS NULL ON PURPOSE. The weekly calendar counts its own items
through tactic -> strategy -> channel (`_week_already_planned`); an extra
tactic-linked item makes that count disagree and the calendar tick raise.

THE TEST DESIGN, guide section 9: a week holds one body under several hooks, so
the hook is the only variable between those posts. Week one tests hooks on B1
(the KNOCK hand), week two on B2 (the opening-decision hand). The bonus bodies
(B3-B5) are the combinations the system is least sure of and are marked
`is_exploration` (REQ-012's quota is explicit slots, not sampling discretion).
No (hook, body) pair repeats, and no hook runs on two consecutive days.

Dry run by default; `--apply` writes. Refuses if any asset-6 video item is
already planned in the window, so a second run cannot double the schedule.

    .venv\\Scripts\\python.exe -m ops.schedule_grs_videos --start 2026-10-05 --days 14
    .venv\\Scripts\\python.exe -m ops.schedule_grs_videos --start 2026-10-05 --days 14 --apply
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from zoneinfo import ZoneInfo

from db.client import get_conn, log_event
from generation import grs_cut

ASSET_SLUG = "ginrummysuper"
NY = ZoneInfo("America/New_York")

#: The audience is mostly US; posting times are New York local.
STORY_LOCAL = dt.time(12, 0)   # midday
REEL_LOCAL = dt.time(20, 30)   # evening

#: One body per day per lane. Week one tests hooks on B1, week two on B2.
REEL_BODIES = ["B1", "B1", "B2", "B1", "B1", "B2", "B1",
               "B2", "B2", "B1", "B2", "B3", "B2", "B2"]
STORY_BODIES = ["B1", "B3", "B2", "B4", "B5", "B1", "B2",
                "B2", "B1", "B4", "B2", "B5", "B1", "B3"]

EXPLORATION_BODIES = {"B3", "B4", "B5"}

TOPIC = {"B1": "rules_strategy", "B2": "rules_strategy",
         "B3": "feature_highlight", "B4": "feature_highlight",
         "B5": "feature_highlight"}


#: Hook text that names a table moment only fits a body that SHOWS it -- the
#: guide's "bridge to gameplay". A "call GIN" hook over the reward chest
#: promises something the video never delivers.
KNOCK_WORDS = ("knock", "gin")
TABLE_WORDS = ("discard", "card would", "first move", "one card", "deadwood")
TABLE_BODIES = {"B1", "B2"}


def _fits(hook: grs_cut.Hook, body: str) -> bool:
    text = hook.text.lower()
    if any(w in text.replace("gin rummy", "") for w in KNOCK_WORDS):
        return body == "B1"
    if any(w in text for w in TABLE_WORDS):
        return body in TABLE_BODIES
    return True


def _assign(days: int, hooks: list[grs_cut.Hook]) -> list[dict]:
    """
    Deterministic plan: no repeated (hook, body), no hook two days running,
    every hook's text fits its body. Reels walk the primary hooks upward and
    stories take the spares first and then the primaries from the TOP down, so
    the two lanes overlap as little as the library allows.
    """
    primaries = [h for h in hooks if not h.hook_id.endswith("b")]
    spares = [h for h in hooks if h.hook_id.endswith("b")]
    reel_pool = primaries or hooks
    story_pool = spares + list(reversed(primaries))
    used_pairs: set[tuple[str, str]] = set()
    yesterday: set[str] = set()
    plan: list[dict] = []
    cursors = {"reel": 0, "story": 0}

    def pick(lane: str, pool: list[grs_cut.Hook], body: str, today: set[str]) -> grs_cut.Hook:
        for step in range(len(pool)):
            hook = pool[(cursors[lane] + step) % len(pool)]
            if (hook.hook_id, body) in used_pairs or not _fits(hook, body):
                continue
            if hook.hook_id in yesterday or hook.hook_id in today:
                continue
            cursors[lane] = (cursors[lane] + step + 1) % len(pool)
            return hook
        raise SystemExit(
            f"not enough distinct ready hooks to plan {lane} on {body} without "
            f"repeating a (hook, body) pair or a hook on consecutive days -- "
            f"{len(hooks)} ready. Source more hooks, or plan fewer days."
        )

    for day in range(days):
        today: set[str] = set()
        for lane, bodies, pool in (
            ("reel", REEL_BODIES, reel_pool),
            ("story", STORY_BODIES, story_pool),
        ):
            body = bodies[day % len(bodies)]
            hook = pick(lane, pool, body, today)
            used_pairs.add((hook.hook_id, body))
            today.add(hook.hook_id)
            plan.append({"day": day, "lane": lane, "body": body, "hook": hook,
                         "headline_index": day})
        yesterday = today
    return plan


def _planned_for(start: dt.date, day: int, local: dt.time) -> dt.datetime:
    date = start + dt.timedelta(days=day)
    return dt.datetime.combine(date, local, tzinfo=NY).astimezone(dt.timezone.utc)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ops.schedule_grs_videos")
    parser.add_argument("--start", required=True, help="first New York date, YYYY-MM-DD")
    parser.add_argument("--days", type=int, default=14)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    start = dt.date.fromisoformat(args.start)

    hooks = grs_cut.ready_hooks(ASSET_SLUG)
    if not hooks:
        print("no ready hooks in the manifest; nothing to schedule", file=sys.stderr)
        return 2
    plan = _assign(args.days, hooks)

    rows = []
    for entry in plan:
        story = entry["lane"] == "story"
        fmt = "story_video" if story else "reel"
        when = _planned_for(start, entry["day"], STORY_LOCAL if story else REEL_LOCAL)
        template = f"{entry['body']}:{entry['hook'].hook_id}:{entry['headline_index']}"
        # Resolve now so a bad plan fails here, not at 3am in the generation tick.
        cut = grs_cut.plan_for(0, ASSET_SLUG, fmt, template)
        rows.append({
            "when": when, "format": fmt, "template": template, "cut": cut,
            "exploration": entry["body"] in EXPLORATION_BODIES,
            "hook_type": entry["hook"].archetype or "reaction",
            "topic": TOPIC[entry["body"]],
            "length": "short" if story else "medium",
            "time_block": "midday" if story else "evening",
        })

    for r in rows:
        print(f"{r['when']:%Y-%m-%d %H:%M}Z  {r['format']:<11} {r['template']:<10} "
              f"{'explore ' if r['exploration'] else '        '}"
              f"hook={r['cut'].hook.text!r}  headline={r['cut'].headline!r}")
    explore = sum(r["exploration"] for r in rows)
    print(f"\n{len(rows)} items, {explore} exploration ({explore / len(rows):.0%}), "
          f"{len({r['cut'].hook.hook_id for r in rows})} distinct hooks")

    if not args.apply:
        print("dry run -- nothing written. Re-run with --apply.")
        return 0

    window_from = rows[0]["when"] - dt.timedelta(hours=12)
    window_to = rows[-1]["when"] + dt.timedelta(hours=12)
    with get_conn() as conn:
        with conn.transaction():
            asset_id = conn.execute(
                "SELECT id FROM assets WHERE slug = %s", (ASSET_SLUG,)
            ).fetchone()
            if asset_id is None:
                asset_id = conn.execute(
                    "SELECT id FROM assets WHERE lower(slug) = %s", (ASSET_SLUG,)
                ).fetchone()
            asset_id = int(asset_id[0])
            clash = conn.execute(
                "SELECT count(*) FROM content_items WHERE asset_id = %s "
                "AND kind = 'video' AND status IN ('planned','draft','generated','approved') "
                "AND planned_for BETWEEN %s AND %s",
                (asset_id, window_from, window_to),
            ).fetchone()[0]
            if clash:
                print(f"refusing: {clash} video item(s) already scheduled in this "
                      f"window for asset {asset_id}", file=sys.stderr)
                return 3
            ids = []
            for r in rows:
                item_id = conn.execute(
                    "INSERT INTO content_items "
                    "(asset_id, tactic_id, kind, planned_for, is_exploration, status) "
                    "VALUES (%s, NULL, 'video', %s, %s, 'planned') RETURNING id",
                    (asset_id, r["when"], r["exploration"]),
                ).fetchone()[0]
                conn.execute(
                    "INSERT INTO content_attributes (content_item_id, hook_type, "
                    "format, topic_cluster, cta_type, length_bucket, time_block, "
                    "uses_trend_audio, template_id) "
                    "VALUES (%s, %s, %s, %s, 'profile_link', %s, %s, false, %s)",
                    (item_id, r["hook_type"], r["format"], r["topic"],
                     r["length"], r["time_block"], r["template"]),
                )
                ids.append(item_id)
            log_event(
                conn,
                "generation.grs_videos_scheduled",
                asset_id=asset_id,
                content_item_ids=ids,
                start=args.start,
                days=args.days,
                source="operator video guide 2026-10-04",
            )
    print(f"wrote {len(ids)} items: {ids[0]}..{ids[-1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
