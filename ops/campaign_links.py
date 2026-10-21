r"""
Campaign tracking links (Singular): the bio link, and the per-post ledger.

Blitzmate's tracking-link instructions (operator, 2026-10-21) ask for two
things a person uses rather than the publisher:

* ``bio`` -- the ONE Instagram bio link, pscn ``instagram_profile``. The
  operator chose "Set it once, no rotation": nothing in this system can edit a
  bio, so it prints the link to paste once, by hand.
* ``ledger`` -- the instructions' section 8, one row per published link:
  pcrid, live time (UTC), platform, format, pcn, pcrn, the full link and the
  platform post id. The links are rebuilt by the SAME deterministic function the
  publisher used (``generation.attribution.campaign_links_for_post``), from the
  same post id, go-live date and template family, so a row is the link that went
  out -- not a second record of it that could drift.

    .venv\Scripts\python.exe -m ops.campaign_links bio --asset blitzmate
    .venv\Scripts\python.exe -m ops.campaign_links ledger --asset blitzmate > ledger.csv
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import sys
from urllib.parse import parse_qs, urlsplit

from generation import attribution


def _bio(args: argparse.Namespace) -> int:
    print(attribution.campaign_bio_link(args.asset, platform=args.platform,
                                        set_on=dt.datetime.now(dt.timezone.utc)))
    return 0


def _ledger(args: argparse.Namespace) -> int:
    from db.client import get_conn

    cfg = attribution.load_campaign_links(args.asset)
    if cfg is None:
        print(f"{args.asset} uses no campaign links", file=sys.stderr)
        return 2
    out = csv.writer(sys.stdout)
    out.writerow(["pcrid", "live_utc", "platform", "placement", "pcn", "pcrn", "link",
                  "platform_post_id", "status"])
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT ci.id, COALESCE(p.published_at, ci.planned_for), ci.planned_for, ch.platform, "
            "ca.format, ca.template_id, ca.topic_cluster, p.platform_post_id, p.status "
            "FROM publications p JOIN content_items ci ON ci.id = p.content_item_id "
            "JOIN channels ch ON ch.id = p.channel_id JOIN assets a ON a.id = ci.asset_id "
            "LEFT JOIN content_attributes ca ON ca.content_item_id = ci.id "
            "WHERE a.slug = %s AND COALESCE(p.published_at, ci.planned_for) >= %s "
            "ORDER BY 2, ch.platform",
            (args.asset, dt.datetime.fromisoformat(args.since).replace(tzinfo=dt.timezone.utc)),
        ).fetchall()
    for item_id, live, planned, platform, fmt, tid, topic, post_id, status in rows:
        for where, link in attribution.campaign_links_for_post(
                cfg, platform=platform, content_format=fmt, item_id=item_id,
                live_at=(planned or live).astimezone(dt.timezone.utc), template_id=tid,
                topic_cluster=topic):
            q = parse_qs(urlsplit(link).query)
            out.writerow([q["pcrid"][0], f"{live:%Y-%m-%d %H:%M}", platform, where,
                          q["pcn"][0], q["pcrn"][0], link, post_id or "", status])
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ops.campaign_links")
    sub = parser.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bio", help="the one bio link to paste by hand")
    b.add_argument("--asset", required=True)
    b.add_argument("--platform", default="instagram")
    b.set_defaults(fn=_bio)
    l = sub.add_parser("ledger", help="one CSV row per published link")
    l.add_argument("--asset", required=True)
    l.add_argument("--since", default="2026-10-21", help="UTC date, YYYY-MM-DD")
    l.set_defaults(fn=_ledger)
    args = parser.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
