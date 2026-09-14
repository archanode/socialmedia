"""
Push an asset's researched competitor set from its YAML record into the
`competitors` table, which is the only place the research stage reads.

    python ops/seed_competitors.py --asset-slug word-match
    python ops/seed_competitors.py --asset-slug word-match --dry-run

WHY THIS EXISTS. `orchestrator/stages/research_stage.py` carries the note in
plain sight -- "TODO(operator/seeding -- not this module's file): the yaml
records the verified pages ... but the seeded `competitors` rows must carry
`{"platform": "facebook", "handle": "GinRummyPlus"}` entries before this lane
queues anything". Until now nothing did that, so every asset's `competitors:`
block was documentation the system could not act on, and only test fixtures ever
wrote to the table. Two records of the same fact, one of them inert, is the
exact shape `ginrummysuper.yaml`'s own header warns about.

THE YAML IS THE SOURCE OF TRUTH AND THIS IS A PROJECTION OF IT. Not the other
way round: the record is reviewable, diffable and carries the evidence for each
entry, while a table row carries none of that. So this is safe to re-run, and
the way to change a handle is to change the record and re-run.

WHAT IT REFUSES TO DO, and both refusals exist for CLAUDE.md's reason -- §B8
calls the competitor set the highest-leverage input in the system, and a wrong
handle does not degrade the research, it points the scraper at a stranger:

  * It will not invent a handle. An entry whose `platform_handles` is null or
    empty is REPORTED and skipped, never filled in from the app's name. Absence
    stays loud.
  * It will not accept a handle it cannot recognise as a bare page name or an
    on-platform URL. A full URL on the wrong domain is a paste error, and the
    scraper would expand it into a request for somebody else's page.

Handles are stored the way the scrapers expect them, which differs by platform
and is not cosmetic: Facebook wants a BARE page name (`page_url` expands it),
Instagram rows in production carry a leading `@`. Both are normalised here so
the record can be written in whichever form the researcher verified.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import yaml  # noqa: E402

from config.settings import ASSETS_DIR  # noqa: E402
from db.client import get_conn, log_event  # noqa: E402

#: Platforms the research lane can actually queue today. A handle for anything
#: else is stored faithfully but flagged, so the record can run ahead of the
#: scrapers without the operator believing a lane exists that does not.
QUEUEABLE = ("facebook", "instagram", "tiktok", "youtube")

#: Host a URL must sit on for a given platform. A `facebook` handle written as
#: an instagram.com URL is a paste error, not a handle.
_HOSTS = {
    "facebook": ("facebook.com", "fb.com", "m.facebook.com", "www.facebook.com"),
    "instagram": ("instagram.com", "www.instagram.com"),
    "tiktok": ("tiktok.com", "www.tiktok.com"),
    "youtube": ("youtube.com", "www.youtube.com"),
}

#: A profile URL, with the scheme OPTIONAL -- and that is not a nicety.
#: `ginrummysuper.yaml` records its verified pages scheme-less
#: ("facebook.com/GinRummyPlus"), and the first version of this regex required
#: `https://`, so it refused the two handles most likely to be seeded first.
#: The same mistake the attribution module documents on itself: a scheme-less
#: host reads as a PATH unless you say otherwise.
#:
#: The host must contain a dot, so a genuinely malformed "two/words" still
#: falls through to the single-handle check rather than being read as a URL.
_URL = re.compile(r"^(?:https?://)?([a-z0-9][a-z0-9.-]*\.[a-z]{2,})/(.+?)/?$", re.I)


class HandleUnusable(ValueError):
    """A handle this seeder will not write."""


def normalise_handle(platform: str, raw: str) -> str:
    """
    A bare page name for Facebook, an `@name` for the rest.

    Accepts what a researcher is likely to have copied -- a bare name, an
    `@name`, or the profile URL -- and refuses a URL whose host does not belong
    to the platform it is filed under.
    """
    value = str(raw or "").strip()
    if not value:
        raise HandleUnusable("empty handle")

    match = _URL.match(value)
    if match:
        host, path = match.group(1).lower(), match.group(2)
        allowed = _HOSTS.get(platform, ())
        if allowed and host not in allowed:
            raise HandleUnusable(
                f"{value!r} is filed under {platform!r} but sits on {host!r}. "
                f"A handle on the wrong host is a paste error, and expanding it "
                f"would point the scraper at somebody else's page."
            )
        value = path.split("?")[0].split("/")[0]
        if platform == "youtube" and value.lower() in {"channel", "c", "user"}:
            raise HandleUnusable(f"{raw!r} is a YouTube URL shape with no handle in it")

    value = value.lstrip("@").strip("/")
    if not value:
        raise HandleUnusable(f"{raw!r} normalises to nothing")
    if "/" in value or " " in value:
        raise HandleUnusable(f"{value!r} is not a single handle")

    # Facebook BARE, per `worker_scraper/facebook.py::page_url`; the others
    # carry the `@` that production rows already use.
    return value if platform == "facebook" else f"@{value}"


#: Keys in the LEGACY dict shape that hold a list of competitor entries. Any
#: other key in that dict (prose notes, a path to a research extension) is
#: ignored rather than parsed.
_LEGACY_LISTS = ("instagram_confirmed", "no_instagram_presence")

#: Per-entry keys in the legacy shape that name a handle, mapped to platform.
_LEGACY_HANDLE_KEYS = {
    "handle": "instagram",       # `instagram_confirmed` entries use a bare key
    "instagram": "instagram",
    "facebook": "facebook",
    "tiktok": "tiktok",
    "youtube": "youtube",
}


def _from_legacy(block: dict) -> tuple[list[dict], list[str]]:
    """
    The dict shape `ginrummysuper.yaml` uses: lists keyed by whether a
    competitor was found to have an Instagram presence, entries keyed `product`
    rather than `name`.

    SUPPORTED, NOT BLESSED. The list shape is canonical and the two should
    converge; this exists so the tool works on the record that is actually on
    disk rather than on the one it would prefer. Converting that block by hand
    would mean retyping researched, handle-verified findings, which is how a
    verified handle becomes a typo.

    `company_instagram` is deliberately NOT read. The record's own note on it --
    "Portfolio feed, not a single-title account. Context only -- never score
    against it like-for-like" -- is precisely the distinction that would be lost
    by seeding it as though it were the game's own account.
    """
    seedable: list[dict] = []
    gaps: list[str] = []
    for key in _LEGACY_LISTS:
        for entry in block.get(key) or []:
            if not isinstance(entry, dict):
                continue
            label = str(entry.get("product") or entry.get("name") or "").strip()
            if not label:
                continue
            handles: list[dict] = []
            for field, platform in _LEGACY_HANDLE_KEYS.items():
                raw = entry.get(field)
                if not raw:
                    continue
                try:
                    handles.append(
                        {"platform": platform,
                         "handle": normalise_handle(platform, raw)}
                    )
                except HandleUnusable as exc:
                    gaps.append(f"{label}: {exc}")
            if entry.get("company_instagram"):
                gaps.append(
                    f"{label}: has only a company_instagram "
                    f"({entry['company_instagram']}), a portfolio feed rather "
                    f"than the game's own account -- not seeded, per the "
                    f"record's own note"
                )
            if not handles:
                gaps.append(f"{label}: no usable handle in the record")
                continue
            seedable.append({"name": label, "platform_handles": handles})
    return seedable, gaps


def entries_for(record: dict) -> tuple[list[dict], list[str]]:
    """Split the record's competitors into seedable rows and named gaps."""
    block = record.get("competitors")
    if isinstance(block, dict):
        return _from_legacy(block)

    seedable: list[dict] = []
    gaps: list[str] = []
    for entry in block or []:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        if not name:
            continue
        publisher = str(entry.get("publisher") or "").strip()
        label = f"{name} ({publisher})" if publisher else name

        raw = entry.get("platform_handles")
        if not raw:
            gaps.append(f"{label}: no platform_handles in the record")
            continue

        handles: list[dict] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            platform = str(item.get("platform") or "").strip().lower()
            try:
                handle = normalise_handle(platform, item.get("handle"))
            except HandleUnusable as exc:
                gaps.append(f"{label}: {exc}")
                continue
            if platform not in QUEUEABLE:
                gaps.append(
                    f"{label}: platform {platform!r} has no research lane; "
                    f"stored anyway"
                )
            handles.append({"platform": platform, "handle": handle})

        if not handles:
            gaps.append(f"{label}: every handle was unusable")
            continue
        seedable.append({"name": label, "platform_handles": handles})
    return seedable, gaps


def seed(asset_slug: str, *, dry_run: bool = False) -> dict:
    path = ASSETS_DIR / f"{asset_slug}.yaml"
    if not path.exists():
        raise SystemExit(f"no asset record at {path}")
    record = yaml.safe_load(path.read_text(encoding="utf-8")) or {}

    seedable, gaps = entries_for(record)

    with get_conn() as conn:
        row = conn.execute(
            "SELECT id FROM assets WHERE slug = %s", (asset_slug,)
        ).fetchone()
        if row is None:
            raise SystemExit(f"no assets row with slug {asset_slug!r}")
        asset_id = int(row[0])

        existing = {
            r[0]: r[1]
            for r in conn.execute(
                "SELECT name, platform_handles FROM competitors WHERE asset_id = %s",
                (asset_id,),
            ).fetchall()
        }

        written, unchanged = [], []
        for entry in seedable:
            if existing.get(entry["name"]) == entry["platform_handles"]:
                unchanged.append(entry["name"])
                continue
            if dry_run:
                written.append(entry["name"])
                continue
            if entry["name"] in existing:
                # `last_scraped_at` and `median_views` are MEASUREMENTS and are
                # deliberately untouched -- re-seeding a handle must not erase
                # what the scraper learned about it.
                conn.execute(
                    "UPDATE competitors SET platform_handles = %s "
                    " WHERE asset_id = %s AND name = %s",
                    (json.dumps(entry["platform_handles"]), asset_id, entry["name"]),
                )
            else:
                conn.execute(
                    "INSERT INTO competitors (asset_id, name, platform_handles) "
                    "VALUES (%s, %s, %s)",
                    (asset_id, entry["name"], json.dumps(entry["platform_handles"])),
                )
            written.append(entry["name"])

        if not dry_run and written:
            log_event(
                conn,
                "competitors.seeded",
                asset_id=asset_id,
                asset_slug=asset_slug,
                written=written,
                gaps=gaps,
                source=str(path.name),
            )
            conn.commit()

    return {
        "asset_id": asset_id,
        "written": written,
        "unchanged": unchanged,
        "gaps": gaps,
    }


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Seed competitors from an asset record into the table "
        "the research stage reads."
    )
    ap.add_argument("--asset-slug", required=True)
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="report what would change and write nothing",
    )
    args = ap.parse_args()

    result = seed(args.asset_slug, dry_run=args.dry_run)
    verb = "would write" if args.dry_run else "wrote"
    print(f"asset {args.asset_slug} -> id {result['asset_id']}")
    for name in result["written"]:
        print(f"  {verb}: {name}")
    for name in result["unchanged"]:
        print(f"  unchanged: {name}")
    if result["gaps"]:
        print()
        print("NOT SEEDED -- absence kept loud rather than filled in:")
        for gap in result["gaps"]:
            print(f"  - {gap}")


if __name__ == "__main__":
    main()
