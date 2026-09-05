"""
The one place the worker opens a browser.

Why this module exists rather than the code living in each handler
-------------------------------------------------------------------
`tiktok.py` and `instagram.py` fetch two different pages the same way: through a
proxy that must exist, into a profile that dies with the run, with media
blocked and a jittered pause between pages. Duplicating that across two handlers
means the day somebody fixes the pacing in one of them, the other keeps the old
behaviour -- and the symptom is a platform block on one surface and not the
other, which reads as "that platform is stricter" rather than as a bug.

Browser choice is a SPEC FIELD, not an import
-----------------------------------------------
`nodriver` is the primary and `camoufox` is the diversity fallback, both approved
and pinned at 04-01's legitimacy checkpoint. They sit behind one signature so
switching is a spec change rather than a code change -- which matters because
the reason to switch is a live block, at 3am, with nobody watching.

MEASURED, 2026-09-05, and worth being precise about because the neighbouring
claim is not:

  * `[V]` camoufox's browser binary downloads and EXECUTES on this machine.
    `camoufox fetch` pulled Firefox 152.0.4-beta.29 (954 MB) to
    `%LOCALAPPDATA%\\camoufox\\camoufox\\Cache\\browsers\\official\\...`, and
    `camoufox.exe --version` returned "Camoufox 152.0.4-beta.29" and exit 0.
    That is more than `faster-whisper` managed in Phase 3 -- it installed clean
    on 3.14 and then SEGFAULTED (exit 139), and a segfault is not an exception,
    so a `try/except` around a native extension is false comfort.

  * NOT VERIFIED, and not claimed: that either browser RENDERS a page, drives a
    navigation, honours the proxy, or blocks a media request. None of that can
    be checked without the residential proxy REQ-013 requires and nobody has
    bought, because `browser_proxy_for` refuses to build a session without one.
    Everything below `_fetch_with_*` is therefore UNEXERCISED CODE. The `slow`
    live test in `tests/test_scrape_ingest.py` is what will exercise it, and it
    skips today with 04-03's exact reason.

    Treat its first live run as suspect, and read the failure rather than
    assuming the shape of it.

REQ-003
--------
This module navigates and reads. There is no like, no follow, no comment, no DM
-- absent, not disabled. 04-03's package-wide scan asserts that by name.
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Callable

from worker_scraper.proxy import ProxyEndpoint, browser_proxy_for, split_proxy_credential

log = logging.getLogger(__name__)

#: SPIKE-003's pacing protocol: tens of seconds, JITTERED.
#:
#: The jitter is the point, not politeness padding. A request every exactly 30.0
#: seconds is a stronger signal than no delay at all -- humans do not have a
#: clock that good, and an inter-arrival distribution with zero variance is
#: trivially separable from one that does. The range is wide for the same
#: reason.
#:
#: NOT calibrated against any measured block rate. SPIKE-003's "90%" is a
#: SUCCESS RATE across 31 heterogeneous targets, not a block-rate projection for
#: TikTok or Instagram, and nothing here carries it forward as an expectation.
PAGE_DELAY_MIN_S = 20.0
PAGE_DELAY_MAX_S = 55.0

#: Blocked at the browser so the bytes never cross the metered proxy.
#:
#: A residential proxy is billed by the gigabyte and a TikTok profile page will
#: happily pull tens of megabytes of video and images that the extraction path
#: reads NOTHING out of -- every field the schema names lives in a JSON script
#: tag. This is the single largest lever on the running cost of the scrape lane.
BLOCKED_MEDIA_PATTERNS = (
    "*.jpg",
    "*.jpeg",
    "*.png",
    "*.gif",
    "*.webp",
    "*.avif",
    "*.svg",
    "*.ico",
    "*.mp4",
    "*.m4s",
    "*.m4a",
    "*.webm",
    "*.ts",
    "*.woff",
    "*.woff2",
    "*.ttf",
    "*.otf",
)

SUPPORTED_BROWSERS = ("nodriver", "camoufox")
SPEC_BROWSER_KEY = "browser"
DEFAULT_BROWSER = "nodriver"

#: How long a single navigation may take before the fetch gives up. Well under
#: `research/worker_launch.DEFAULT_TIMEOUT_S`, so a hung page produces a named
#: error from here rather than the launcher killing the whole batch and
#: reporting only "timed out".
NAVIGATION_TIMEOUT_S = 60


class BrowserUnavailable(RuntimeError):
    """The requested browser could not be started. Never a silent fallback."""


Fetcher = Callable[..., str]


def page_delay_s(rng: random.Random | None = None) -> float:
    """One jittered inter-page pause, in seconds."""
    return (rng or random).uniform(PAGE_DELAY_MIN_S, PAGE_DELAY_MAX_S)


def select_browser(spec: Mapping[str, Any]) -> str:
    """
    Which browser this job asked for.

    An unknown value RAISES rather than falling back to the default. A typo in
    a spec field silently getting `nodriver` would make the diversity fallback
    unreachable in exactly the situation it exists for -- somebody switching to
    camoufox at 3am because nodriver is being blocked.
    """
    requested = spec.get(SPEC_BROWSER_KEY, DEFAULT_BROWSER)
    if requested not in SUPPORTED_BROWSERS:
        raise BrowserUnavailable(
            f"unknown browser {requested!r}; this worker drives "
            f"{SUPPORTED_BROWSERS}. Refusing rather than defaulting: a silent "
            f"fallback would make the fallback unreachable."
        )
    return requested


def fetch_page(
    url: str,
    *,
    spec: Mapping[str, Any],
    profile: Path,
    fetch: Fetcher | None = None,
) -> str:
    """
    Return the raw HTML at `url`. Nothing is parsed and nothing is decided here.

    The proxy is resolved FIRST and `browser_proxy_for` raises when none is
    configured -- so there is no ordering in which a browser session opens
    before the egress question is settled (REQ-013, 04-03).

    `fetch` is injectable for tests only. Production always takes the dispatch
    below, and there is deliberately no way to ask for an unproxied fetch.
    """
    proxy_url = browser_proxy_for(url, spec=spec)
    browser = select_browser(spec)

    if fetch is not None:
        return fetch(url, spec=spec, profile=profile)

    if browser == "nodriver":
        return _fetch_with_nodriver(url, proxy_url=proxy_url, profile=profile)
    return _fetch_with_camoufox(url, proxy_url=proxy_url, profile=profile)


def pace() -> None:
    """Sleep one jittered inter-page interval. Separate from `fetch_page` so a
    caller fetching one page pays nothing for pacing it does not need."""
    delay = page_delay_s()
    log.info("research.scrape_pacing seconds=%.1f", delay)
    time.sleep(delay)


# ---------------------------------------------------------------------------
# The two drivers. UNEXERCISED -- see the module docstring.
# ---------------------------------------------------------------------------


def _fetch_with_nodriver(url: str, *, proxy_url: str, profile: Path) -> str:
    """
    Drive nodriver. Function-level import, per 04-03's AST tripwire.

    A module-level `import nodriver` would execute before `__main__` could call
    `ensure_nodriver_importable()`, which is exactly the situation the repair
    exists to survive -- the worker would crash at import time on a machine
    where the encoding patch had been undone by a reinstall.
    """
    import asyncio

    import nodriver

    # The credential is split off HERE and never reaches `browser_args`. See
    # `split_proxy_credential` for why (04 review CR-03): an argv is readable by
    # every process on the machine, which is the exact leak the STDIN job spec
    # and `worker_launch._scrub` exist to prevent, and it is the one place
    # `_scrub` cannot reach because the leak is not in our stderr.
    endpoint = split_proxy_credential(proxy_url)

    async def _drive() -> str:
        browser = None
        try:
            browser = await nodriver.start(
                headless=True,
                user_data_dir=str(profile),
                browser_args=[
                    # SERVER ONLY. Chromium's documented `--proxy-server`
                    # grammar is `[<scheme>://]<host>[:<port>]` and has no
                    # userinfo production anyway, so the credential was never
                    # going to authenticate from here -- it was only going to
                    # leak.
                    f"--proxy-server={endpoint.server}",
                    "--blink-settings=imagesEnabled=false",
                    "--mute-audio",
                    "--no-first-run",
                    "--disable-background-networking",
                ],
            )
            # Open a BLANK tab first. Everything below has to be installed
            # before the only navigation in this function, and `browser.get(url)`
            # navigates. Installing the media block after the navigation (04
            # review WR-03) meant every image, font and video segment of the
            # page had already crossed the metered proxy -- the module calls
            # this block "the single largest lever on the running cost of the
            # scrape lane", and `imagesEnabled=false` does not cover `*.mp4`,
            # `*.m4s`, `*.ts` or `*.woff2`, which is most of a TikTok profile's
            # payload.
            tab = await browser.get("about:blank")
            await tab.send(nodriver.cdp.network.enable())
            await tab.send(
                # `urls=`, by keyword, NOT positionally. The first positional
                # parameter is `url_patterns: list[BlockPattern]` and the
                # binding calls `.to_json()` on every element, so passing a list
                # of plain strings there raises `AttributeError: 'str' object
                # has no attribute 'to_json'` -- the block would not have been
                # late on first live use, it would have crashed the driver.
                # `urls` is marked deprecated in the protocol and is the
                # long-standing string form every Chrome build accepts.
                nodriver.cdp.network.set_blocked_ur_ls(
                    urls=list(BLOCKED_MEDIA_PATTERNS)
                )
            )
            await _install_proxy_auth(tab, endpoint)
            await tab.get(url)
            await tab.sleep(2)
            return await tab.get_content()
        finally:
            # `browser` is bound to None BEFORE the try, so a cancellation that
            # lands while suspended inside `nodriver.start()` still reaches this
            # clause. Previously the assignment was outside the try: the outer
            # `asyncio.wait_for` timing out at that moment left the Chrome
            # process running with nobody holding a handle to it, and the
            # orphan kept the throwaway profile directory open so
            # `throwaway_profile`'s own cleanup then failed too. On a weekly
            # cadence against a flaky proxy that leaks both processes and disk.
            if browser is not None:
                browser.stop()

    try:
        return asyncio.run(asyncio.wait_for(_drive(), NAVIGATION_TIMEOUT_S))
    except Exception as exc:  # noqa: BLE001 - the driver's last line
        raise BrowserUnavailable(
            f"nodriver failed to fetch a page ({type(exc).__name__}: {exc}). "
            f"No HTML was returned; the stage must not proceed on a partial page."
        ) from exc


async def _install_proxy_auth(tab: Any, endpoint: ProxyEndpoint) -> None:
    """
    Answer the proxy's 407 over CDP, because the credential is not on argv.

    UNEXERCISED, like everything else below `_fetch_with_*`, and flagged rather
    than assumed: nobody has bought the residential subscription, so no 407 has
    ever been answered by this code. What IS checked is the shape -- the
    `Fetch` domain, `handle_auth_requests`, `AuthChallengeResponse` and
    `continue_request` signatures were read off the installed nodriver 0.50.3
    bindings, not recalled.

    A no-op when the proxy URL carries no credential, which keeps an
    unauthenticated pool (and every test that injects one) off this path
    entirely.

    `Fetch.enable` with a pattern pauses matching requests, so the
    `RequestPaused` handler that resumes them is not optional garnish -- without
    it the first request hangs until the navigation timeout.
    """
    if endpoint.username is None and endpoint.password is None:
        return

    from nodriver.cdp import fetch as cdp_fetch

    async def _on_auth(event: Any) -> None:
        await tab.send(
            cdp_fetch.continue_with_auth(
                event.request_id,
                cdp_fetch.AuthChallengeResponse(
                    response="ProvideCredentials",
                    username=endpoint.username,
                    password=endpoint.password,
                ),
            )
        )

    async def _on_paused(event: Any) -> None:
        await tab.send(cdp_fetch.continue_request(event.request_id))

    tab.add_handler(cdp_fetch.AuthRequired, _on_auth)
    tab.add_handler(cdp_fetch.RequestPaused, _on_paused)
    await tab.send(
        cdp_fetch.enable(
            patterns=[cdp_fetch.RequestPattern(url_pattern="*")],
            handle_auth_requests=True,
        )
    )


def _fetch_with_camoufox(url: str, *, proxy_url: str, profile: Path) -> str:
    """
    Drive camoufox. Function-level import, same reason.

    The binary is a patched Firefox that this project downloaded and confirmed
    EXECUTES (`--version`, exit 0) -- and that is the entirety of what has been
    checked. See the module docstring.
    """
    from camoufox.sync_api import Camoufox

    # Same split as the nodriver path, and for the same reason (04 review
    # CR-03). Playwright -- which camoufox wraps -- takes `username` and
    # `password` as SEPARATE keys precisely because `server` is not a place a
    # credential belongs; embedding userinfo in `server` was both a leak and,
    # by Playwright's own contract, not how authentication is supplied.
    endpoint = split_proxy_credential(proxy_url)
    proxy: dict[str, str] = {"server": endpoint.server}
    if endpoint.username is not None:
        proxy["username"] = endpoint.username
    if endpoint.password is not None:
        proxy["password"] = endpoint.password

    try:
        with Camoufox(
            headless=True,
            proxy=proxy,
            block_images=True,
            os=["windows"],
        ) as browser:
            page = browser.new_page()
            page.route(
                "**/*",
                lambda route: (
                    route.abort()
                    if route.request.resource_type in {"image", "media", "font"}
                    else route.continue_()
                ),
            )
            page.goto(url, timeout=NAVIGATION_TIMEOUT_S * 1000)
            return page.content()
    except Exception as exc:  # noqa: BLE001 - the driver's last line
        raise BrowserUnavailable(
            f"camoufox failed to fetch a page ({type(exc).__name__}: {exc}). "
            f"Note that a SEGFAULT in a patched-Firefox build would not arrive "
            f"here at all -- it kills the worker process, and the launcher's "
            f"nonzero-exit path is what reports it."
        ) from exc
