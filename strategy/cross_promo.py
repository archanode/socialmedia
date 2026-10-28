"""
Cross-promotion slots: one game's page promoting another game, on a fixed weekly rota.

OPERATOR, 2026-10-21: "In Gin rummy super to run posts for Word Match with the
Title, Have you tried our other games? ... and singular link to word match",
the reverse on Word Match, "twice a week" on both channels. The rota lives in
each HOST asset's record under `image_templates.cross_promotion`
(`{promote, days, local_time}`), the posts in its `cross_promos` bank; the
builder is `generation.grs_image_lane._cross_promo`.

WHY NOT THE CALENDAR. These are fixed operator slots, not attribute
combinations the allocator should balance or count toward REQ-012's
exploration quota, so they follow `ops/schedule_grs_videos.py`'s precedent:

* `tactic_id` IS NULL ON PURPOSE -- `_week_already_planned` counts its own items
  through tactic -> strategy -> channel, and an extra tactic-linked item makes
  that count disagree and the weekly calendar tick raise.
* Attributes are written in the SAME transaction as the item (REQ-021), with
  the template id `tpl:cross_promo:<bank key>` already chosen, so the rotation
  never re-picks it and `learning.scoring` excludes it from the first publish.

One `single_image` item reaches every active channel of the host whose platform
lists the format (`ops.publish_tick`), so one slot is one Instagram post and
one Facebook post. Idempotent per host and New York date: re-planning a week
adds nothing that is already there, and a slot already in the past is skipped.
"""

from __future__ import annotations

import datetime as dt
from typing import Any
from zoneinfo import ZoneInfo

from db.client import log_event
from generation import grs_image_lane as L

NY = ZoneInfo("America/New_York")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
TEMPLATE = L.CROSS_PROMO

#: The attributes every cross-promotion carries. `topic_cluster` and
#: `cta_type` are values no calendar vocabulary uses, so even a reader that
#: forgot the template-id exclusion could not mistake one for a normal post.
ATTRIBUTES = {
    "hook_type": "question",
    "format": "single_image",
    "topic_cluster": "cross_promo",
    "cta_type": "cross_promo_link",
    "length_bucket": "short",
}


def rota(asset_slug: str) -> dict[str, Any] | None:
    """The host's `cross_promotion` block, validated, or None if it runs none."""
    cfg = L.config(asset_slug) or {}
    block = cfg.get("cross_promotion")
    if not block:
        return None
    days = [str(d).lower()[:3] for d in block.get("days") or ()]
    if not days or any(d not in DAYS for d in days):
        raise ValueError(f"{asset_slug}: cross_promotion.days must name weekdays, got {block.get('days')!r}")
    hh, mm = (int(x) for x in str(block["local_time"]).split(":"))
    promote = str(block["promote"])
    bank = [e for e in L._bank(cfg, TEMPLATE) if e.get("promote") == promote]
    if not bank:
        raise ValueError(f"{asset_slug}: no cross_promos entry promotes {promote}")
    return {"promote": promote, "days": days, "time": dt.time(hh, mm), "bank": bank}


def slots(week_start: dt.date, block: dict[str, Any]) -> list[dt.datetime]:
    """The rota's UTC times in the week starting `week_start` (a Monday)."""
    out = []
    for d in block["days"]:
        date = week_start + dt.timedelta(days=DAYS.index(d))
        out.append(dt.datetime.combine(date, block["time"], tzinfo=NY).astimezone(dt.timezone.utc))
    return sorted(out)


def _time_block(when: dt.datetime) -> str:
    hour = when.astimezone(NY).hour
    return "morning" if hour < 12 else "afternoon" if hour < 17 else "evening"


def plan_week(
    conn: Any,
    week_start: dt.date,
    *,
    now: dt.datetime | None = None,
    apply: bool = True,
) -> list[dict[str, Any]]:
    """
    Plan every host's cross-promotions for one week. Returns what was (or
    would be, with `apply=False`) written; already-planned and past slots are
    left out.
    """
    now = now or dt.datetime.now(dt.timezone.utc)
    if isinstance(week_start, dt.datetime):
        week_start = week_start.date()   # the weekly tick passes midnight UTC
    hosts = conn.execute("SELECT id, slug FROM assets WHERE status = 'active' ORDER BY id").fetchall()
    planned: list[dict[str, Any]] = []
    for asset_id, slug in hosts:
        block = rota(str(slug))
        if block is None:
            continue
        history = L._history(conn, int(asset_id), 0, now - dt.timedelta(days=60))
        for when in slots(week_start, block):
            if when <= now:
                continue
            local = when.astimezone(NY).date()
            exists = conn.execute(
                "SELECT 1 FROM content_items ci "
                "JOIN content_attributes ca ON ca.content_item_id = ci.id "
                "WHERE ci.asset_id = %s AND ca.template_id LIKE %s "
                "AND ci.status NOT IN ('declined', 'cancelled', 'discarded') "
                "AND (ci.planned_for AT TIME ZONE 'America/New_York')::date = %s",
                (asset_id, f"{L.PREFIX}:{TEMPLATE}:%", local),
            ).fetchone()
            if exists:
                continue
            key = L.pick_key(block["bank"], TEMPLATE, history)
            history.append((TEMPLATE, key, when))
            row = {"asset_id": int(asset_id), "host": str(slug), "promote": block["promote"],
                   "planned_for": when, "template_id": L.template_id(TEMPLATE, key),
                   "time_block": _time_block(when)}
            if apply:
                with conn.transaction():
                    item_id = conn.execute(
                        "INSERT INTO content_items "
                        "(asset_id, tactic_id, kind, planned_for, is_exploration, status) "
                        "VALUES (%s, NULL, 'image', %s, false, 'planned') RETURNING id",
                        (asset_id, when),
                    ).fetchone()[0]
                    conn.execute(
                        "INSERT INTO content_attributes (content_item_id, hook_type, format, "
                        "topic_cluster, cta_type, length_bucket, time_block, story_type, "
                        "uses_trend_audio, template_id) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, 'none', false, %s)",
                        (item_id, ATTRIBUTES["hook_type"], ATTRIBUTES["format"],
                         ATTRIBUTES["topic_cluster"], ATTRIBUTES["cta_type"],
                         ATTRIBUTES["length_bucket"], row["time_block"], row["template_id"]),
                    )
                    row["content_item_id"] = int(item_id)
                    log_event(conn, "strategy.cross_promo_planned", asset_id=int(asset_id),
                              content_item_id=int(item_id), promote=block["promote"],
                              planned_for=when.isoformat(), template_id=row["template_id"])
            planned.append(row)
    return planned
