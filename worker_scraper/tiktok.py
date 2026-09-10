"""
The TikTok profile scrape job. Fetches bytes; decides nothing.

The boundary, restated where it is easiest to erode
-----------------------------------------------------
This handler returns RAW HTML. It runs no selector, applies no schema, and does
not know what a `CompetitorPostExtract` is -- a test asserts that it does not
even import `research.selectors`.

That is 04-04's superseding decision and the reason for it is the heal path:
a heal candidate has to be re-run against the page that triggered the failure
and validated against the schema that flagged it, and both the model call and
the database live orchestrator-side. Extracting here as well would put selector
execution in two processes, and the two copies would drift -- with the symptom
being "the heal validated but the worker still returns nothing", which is a
genuinely horrible thing to debug at 3am.

What the worker gains from this plan is scrape capability and NOTHING ELSE. It
still holds no database connection, no model key and no publishing token
(REQ-013, proven at the seam by 04-03).
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from worker_scraper.browser import Fetcher, fetch_page, pace
from worker_scraper.targets import OffTargetURL, normalise_target

__all__ = ["JOB_NAME", "OffTargetURL", "TEMPLATE_ID", "profile_url", "scrape_profile"]

log = logging.getLogger(__name__)

JOB_NAME = "scrape-tiktok-profile"
TEMPLATE_ID = "tiktok-profile"
PLATFORM = "tiktok"
HOST_SUFFIX = "tiktok.com"


def profile_url(handle: str) -> str:
    """The logged-out profile URL for a handle, with or without its `@`."""
    return f"https://www.tiktok.com/@{handle.lstrip('@')}"


def _targets(spec: Mapping[str, Any]) -> list[str]:
    raw: Sequence[Any] = spec.get("targets") or ()
    if not raw:
        raise ValueError(
            f"job {JOB_NAME!r} has no targets. An empty target list would return "
            f"an empty page list, which the ingest seam cannot tell apart from a "
            f"profile that has gone quiet."
        )
    return [
        normalise_target(item, expand=profile_url, host_suffix=HOST_SUFFIX)
        for item in raw
    ]


def scrape_profile(
    spec: Mapping[str, Any],
    *,
    profile: Path,
    fetch: Fetcher | None = None,
) -> dict[str, Any]:
    """
    Fetch each target profile page and return the raw HTML.

    EVERY target is validated before ANY is fetched. Checking each one just
    before its own fetch would mean a bad target at position three is caught
    only after two proxied requests have already gone out, and the proxy is
    billed by the gigabyte.
    """
    urls = _targets(spec)

    # D-59's block counter rides OUT in the envelope rather than being written
    # here. This package holds no database privilege (see the package
    # docstring, enforced by an AST scan in tests/test_worker_launch.py), so
    # `research/scrape_ingest.py` turns these into `scrape.blocked` events on
    # the orchestrator side where the connection lives.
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
