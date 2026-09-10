"""
The Instagram post scrape job. Same contract as `tiktok.py`: fetches bytes,
decides nothing.

Why POSTS and not profiles
---------------------------
SPIKE-003 reports the logged-out reachable surface as the post-level GraphQL
`doc_id` payload `[M]`, not a profile listing. So the job takes explicit post
URLs from the spec rather than discovering them by walking a profile -- which
also happens to be the only shape T-04-15 permits, since discovering posts by
parsing hrefs out of a fetched page is precisely the derived-target pattern this
phase refuses to build.

Where the post URLs come from is therefore an open input, and it is honest to
say so: today they are configuration. When a discovery path is needed it has to
arrive with its own same-domain enforcement, and `worker_scraper/targets.py`
already holds it.

The `doc_id` rotation this whole plan is about
-----------------------------------------------
Instagram rotates GraphQL `doc_id` values every 2-4 weeks as a deliberate
anti-scrape measure `[V]`. That is not a reason to avoid this surface -- it is
the reason REQ-017's self-heal exists. The container the payload arrives in
moves; the fields inside it move far more slowly.
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from worker_scraper.browser import Fetcher, fetch_page, pace
from worker_scraper.targets import OffTargetURL, normalise_target

__all__ = ["JOB_NAME", "OffTargetURL", "TEMPLATE_ID", "post_url", "scrape_posts"]

log = logging.getLogger(__name__)

JOB_NAME = "scrape-instagram-post"
TEMPLATE_ID = "instagram-post"
PLATFORM = "instagram"
HOST_SUFFIX = "instagram.com"


def post_url(shortcode: str) -> str:
    return f"https://www.instagram.com/p/{shortcode.strip('/')}/"


def _targets(spec: Mapping[str, Any]) -> list[str]:
    raw: Sequence[Any] = spec.get("targets") or ()
    if not raw:
        raise ValueError(
            f"job {JOB_NAME!r} has no targets. An empty target list would return "
            f"an empty page list, which the ingest seam cannot tell apart from a "
            f"post that has been deleted."
        )
    return [
        normalise_target(item, expand=post_url, host_suffix=HOST_SUFFIX)
        for item in raw
    ]


def scrape_posts(
    spec: Mapping[str, Any],
    *,
    profile: Path,
    fetch: Fetcher | None = None,
) -> dict[str, Any]:
    """Fetch each target post page and return the raw HTML. Validates every
    target before fetching any -- see `tiktok.scrape_profile` for why."""
    urls = _targets(spec)

    # D-59's block counter, carried out in the envelope. Same reason as
    # `tiktok.scrape_profile`: no database privilege lives in this package.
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
