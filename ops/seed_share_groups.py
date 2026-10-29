"""
Seed the Facebook group roster with the candidates researched on 2026-10-28.

    python -m ops.seed_share_groups            # dry run
    python -m ops.seed_share_groups --apply

Every row lands as `candidate` with its promotion rule UNCHECKED, so none of
them receives a share task until a human has opened the group, requested to
join as the Page, read its rules and marked it on the dashboard's Shares page
(spike 2 of `.planning/PLAN-facebook-group-share-queue.md`).

All `[M]`: names, URLs and member counts come from search snippets and The Hive
Index, not from the groups' own pages, which could not be loaded. No URL here
was constructed. Gin Rummy Super has none yet (web search found only publisher
Pages; Facebook's own group search is needed), and ClickBid and Oliver's VIP
page are out of scope.

Idempotent: `UNIQUE (asset_id, url)` with ON CONFLICT DO NOTHING, so a re-run
never resets a group a human has already moved on.
"""

from __future__ import annotations

import argparse

SEEN_ON = "2026-10-28"
SOURCE_NOTE = "[M] researched 2026-10-28 (search snippets / The Hive Index); unverified"

#: (asset slug, name, path under facebook.com/groups/, approx members or None, note)
CANDIDATES: tuple[tuple[str, str, str, int | None, str], ...] = (
    ("word-match", "NASPA Scrabble players discussion", "scrbblplyrs", None,
     "listed on scrabbleplayers.org"),
    ("word-match", "Internet Scrabble Club (ISC) unofficial fan group", "2207520084", None, ""),
    ("word-match", "Board Game Revolution Community", "boardgamerevolution", 70000, "weak fit"),
    ("blitzmate", "Focus Me Chess Club", "focusme.chess", None,
     "weekly bullet and blitz events; best fit"),
    ("blitzmate", "Chessmaster World League", "chessmaster.worldwide", None, "blitz tournaments"),
    ("blitzmate", "Chess Move of the Day", "geniuschessacademy", 205000, ""),
    ("blitzmate", "Universal Chess", "thechessfamily", 161000, ""),
    ("blitzmate", "Online Chess Master", "438543312946489", 99000, ""),
    ("e4-chess-trainer", "Online Chess Master", "438543312946489", 99000,
     "welcomes beginners; shared with Blitzmate, cooldown is per group across brands"),
    ("e4-chess-trainer", "Universal Chess", "thechessfamily", 161000,
     "shared with Blitzmate, cooldown is per group across brands"),
    # Researched 2026-10-29. Linked from rummy-club.org and its Meetup page.
    # Run by RummyWorks LLC (live rummy events, Gin Rummy / Canasta /
    # Rummikub / Phase 10); no real-money play mentioned. A commercial
    # organiser, so read its promotion rules before joining.
    ("ginrummysuper", "Rummy Club (RummyWorks community)", "rummyclub", None,
     "researched 2026-10-29; organiser is RummyWorks LLC; check promo rules"),
)


def group_url(path: str) -> str:
    return f"https://www.facebook.com/groups/{path.strip('/')}/"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ops.seed_share_groups", description=__doc__.split("\n\n")[0])
    parser.add_argument("--apply", action="store_true", help="write the rows (default: dry run)")
    args = parser.parse_args(argv)

    from db.client import get_conn, log_event

    with get_conn() as conn:
        slugs = dict(conn.execute("SELECT slug, id FROM assets").fetchall())
        inserted = 0
        for slug, name, path, members, note in CANDIDATES:
            asset_id = slugs.get(slug)
            if asset_id is None:
                print(f"skip {name}: no asset {slug!r}")
                continue
            url = group_url(path)
            if not args.apply:
                print(f"would add  {slug:18} {name}  {url}")
                continue
            row = conn.execute(
                "INSERT INTO share_groups (asset_id, name, url, member_count, "
                "member_count_seen_on, notes) VALUES (%s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (asset_id, url) DO NOTHING RETURNING id",
                (asset_id, name, url, members, SEEN_ON if members else None,
                 "; ".join(x for x in (SOURCE_NOTE, note) if x)),
            ).fetchone()
            if row is not None:
                inserted += 1
                print(f"added      {slug:18} {name}  {url}")
        if args.apply:
            log_event(conn, "share.roster_seeded", inserted=inserted)
            print(f"{inserted} group(s) added; existing rows left as they were.")
        else:
            print("dry run; pass --apply to write.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
