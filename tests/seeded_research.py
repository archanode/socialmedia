"""
Loader for `tests/fixtures/research/seeded/competitors.json`.

Shared by the scoring, tagging and digest tests so all three run against ONE
competitor set. That is deliberate: 04-02's blocker existed because every
fixture in sight was single-platform by construction, so a cross-platform bug
had nowhere to show up. A shared multi-platform seed means a regression in the
median grain surfaces in three test files at once instead of none.

The JSON stores `days_ago` rather than timestamps so the seed is stable in a
diff and relative to whatever `now` a test pins.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import pathlib
from typing import Any

SEED_PATH = (
    pathlib.Path(__file__).resolve().parent
    / "fixtures"
    / "research"
    / "seeded"
    / "competitors.json"
)

#: The `now` the seed's `days_ago` offsets are measured back from. Pinned rather
#: than `utcnow()` so a test asserting a window boundary asserts the same thing
#: on every machine and at every hour of the day.
SEED_NOW = dt.datetime(2026, 9, 4, 12, 0, 0, tzinfo=dt.timezone.utc)


@dataclasses.dataclass(frozen=True)
class SeededResearch:
    """Row ids the seed created, keyed the way the tests want to read them."""

    asset_id: int
    competitors: dict[str, int]
    posts_by_url: dict[str, int]
    now: dt.datetime

    def post_id(self, url: str) -> int:
        return self.posts_by_url[url]


def load_seed() -> dict[str, Any]:
    """The raw fixture, for tests that want to compute expectations from it."""
    return json.loads(SEED_PATH.read_text(encoding="utf-8"))


def views_for(seed: dict[str, Any], key: str, platform: str) -> list[float]:
    """
    The USABLE view counts of one (competitor, platform) partition, in seed order.

    "Usable" mirrors what `research/scoring.py` accepts: an `int`/`float` that is
    not a `bool`. A post whose `captured_json` has no `views`, or a string one,
    is absent here for the same reason it is absent from the denominator there.
    """
    out: list[float] = []
    for competitor in seed["competitors"]:
        if competitor["key"] != key:
            continue
        for post in competitor["posts"]:
            if post["platform"] != platform:
                continue
            value = post["captured_json"].get("views")
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            out.append(float(value))
    return out


def seed_research(conn: Any, *, now: dt.datetime | None = None) -> SeededResearch:
    """
    Insert the fixture's asset, competitors and posts. Returns their row ids.

    Assumes the caller has already truncated (`clean_b5_tables`); it does not
    clean up after itself, matching the suite's before-not-after rule.
    """
    now = now or SEED_NOW
    seed = load_seed()

    asset = seed["asset"]
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (asset["slug"], asset["name"], asset["vertical"], asset["status"]),
    ).fetchone()[0]

    competitors: dict[str, int] = {}
    posts_by_url: dict[str, int] = {}

    for competitor in seed["competitors"]:
        competitor_id = conn.execute(
            "INSERT INTO competitors (asset_id, name, platform_handles) "
            "VALUES (%s, %s, %s) RETURNING id",
            (asset_id, competitor["name"], json.dumps(competitor["platform_handles"])),
        ).fetchone()[0]
        competitors[competitor["key"]] = competitor_id

        for post in competitor["posts"]:
            posted_at = now - dt.timedelta(days=post["days_ago"])
            post_id = conn.execute(
                "INSERT INTO competitor_posts "
                "(competitor_id, platform, url, captured_json, posted_at) "
                "VALUES (%s, %s, %s, %s, %s) RETURNING id",
                (
                    competitor_id,
                    post["platform"],
                    post["url"],
                    json.dumps(post["captured_json"]),
                    posted_at,
                ),
            ).fetchone()[0]
            posts_by_url[post["url"]] = post_id

    return SeededResearch(
        asset_id=asset_id,
        competitors=competitors,
        posts_by_url=posts_by_url,
        now=now,
    )
