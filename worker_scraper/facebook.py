"""
The Facebook Page scrape job. Same contract as `tiktok.py`: fetches bytes,
decides nothing.

Why this lane exists at all
-----------------------------
The first asset's own research (`config/assets/ginrummysuper.yaml`) concludes,
from two independent directions, that FACEBOOK IS WHERE THIS NICHE LIVES: the
45+ US female cohort is native to it, and the direct competitors that run any
game-specific social presence at all run it there (facebook.com/GinRummyPlus,
facebook.com/rummyplus -- handle-verified against the publishers' own pages,
never guessed). Until this module, the competitor lane could observe TikTok
profiles (where the same research found ZERO competitors) and Instagram posts
(none configured) and had no Facebook surface whatsoever -- the research engine
was structurally blind on exactly the platform the asset publishes to.

Why PAGES and not posts
-------------------------
A public Facebook Page's timeline is reachable logged-out at a URL derivable
from the page handle alone -- the same shape as `tiktok.py`'s profile URL, and
the opposite of Instagram's post-URL-only surface. So the job takes page
handles from the spec, exactly as the TikTok job takes profile handles, and
T-04-15 holds unchanged: no target is ever derived from a fetched page.

`m.facebook.com` rather than `www`: the mobile web surface embeds its payload
in the same kind of JSON script blocks the other two lanes read, with far less
chrome around it, and it is a subdomain of `facebook.com` so the host check
covers it. `[M]` -- the page STRUCTURE is community-documented, never captured
live from this machine (live fetching is gated on the proxy nobody has bought).
The selector seeded for it in `research/selectors.py` carries the same `[M]`
and the same answer: REQ-017's self-heal owns the drift.

The boundary, unchanged
-------------------------
This handler returns RAW HTML. It runs no selector, applies no schema, and
does not import `research.selectors` -- 04-04's split, for the heal path's
reason (see `tiktok.py`). REQ-003: it navigates and reads a public page.
There is no like, no follow, no comment, no DM -- absent, not disabled; the
package-wide engagement scan covers this file the moment it exists.
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from worker_scraper.browser import Fetcher, fetch_page, pace
from worker_scraper.targets import OffTargetURL, normalise_target

__all__ = ["JOB_NAME", "OffTargetURL", "TEMPLATE_ID", "page_url", "scrape_pages"]

log = logging.getLogger(__name__)

JOB_NAME = "scrape-facebook-page"
TEMPLATE_ID = "facebook-page"
PLATFORM = "facebook"
HOST_SUFFIX = "facebook.com"


def page_url(handle: str) -> str:
    """
    The logged-out mobile page URL for a bare page handle.

    A BARE handle ("GinRummyPlus"), not a "facebook.com/..." fragment: anything
    carrying a slash is treated as a full URL by `normalise_target` and must
    then be https on `facebook.com` -- see `worker_scraper/targets.py` for the
    hole that rule closes.
    """
    return f"https://m.facebook.com/{handle.strip('/').lstrip('@')}"


def _targets(spec: Mapping[str, Any]) -> list[str]:
    raw: Sequence[Any] = spec.get("targets") or ()
    if not raw:
        raise ValueError(
            f"job {JOB_NAME!r} has no targets. An empty target list would return "
            f"an empty page list, which the ingest seam cannot tell apart from a "
            f"page that has gone quiet."
        )
    return [
        normalise_target(item, expand=page_url, host_suffix=HOST_SUFFIX)
        for item in raw
    ]


def scrape_pages(
    spec: Mapping[str, Any],
    *,
    profile: Path,
    fetch: Fetcher | None = None,
) -> dict[str, Any]:
    """
    Fetch each target Page and return the raw HTML.

    EVERY target is validated before ANY is fetched -- `tiktok.scrape_profile`'s
    rule, for its billed-by-the-gigabyte reason. The block counter (D-59) rides
    out in the envelope exactly as it does for the other two lanes; this
    package holds no database privilege.
    """
    urls = _targets(spec)

    blocked: list[dict] = []

    pages: list[dict[str, str]] = []
    for index, url in enumerate(urls):
        if index:
            pace()
        log.info("research.scrape_started platform=%s target=%s", PLATFORM, url)
        html = fetch_page(
            url, spec=spec, profile=profile, fetch=fetch, on_blocked=blocked.append
        )
        pages.append(
            {
                "url": url,
                "html": html,
                "fetched_at": dt.datetime.now(dt.UTC).isoformat(),
            }
        )
        log.info(
            "research.scrape_completed platform=%s target=%s bytes=%d",
            PLATFORM,
            url,
            len(html),
        )

    return {
        "template_id": TEMPLATE_ID,
        "platform": PLATFORM,
        "pages": pages,
        "blocked": blocked,
    }
