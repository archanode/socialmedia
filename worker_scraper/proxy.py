"""
Proxy resolution for the worker -- and the refusal that makes REQ-013's egress
clause structural rather than aspirational.

REQ-013 says the research identity is "routed exclusively through a residential
proxy pool". The only way to keep that true under an unattended scheduler is for
"no proxy" to mean the worker CANNOT build a browser session at all. A soft
warning, a "degraded mode", or an unverifiable that reads as fine would each end
the same way: a 3am run scraping TikTok from the home IP -- the exact address the
publishing identity posts from -- and nothing in the logs saying so until the
revenue account is quarantined.

So `browser_proxy_for` raises `EgressIsolationUnverifiable` and there is no
override parameter to find later.

Where the credential comes from
-------------------------------
The worker cannot read the machine secret store (`ops/secrets.py`) -- it holds no
orchestrator privilege by design. The orchestrator reads the proxy URL and passes
it in the JOB SPEC, and the spec arrives on STDIN, never on argv: an argv is
visible to every process on the machine through the process list, and the proxy
URL contains the subscription credential.

STRICTER THAN THE PLAN, deliberately (deviation Rule 2)
--------------------------------------------------------
The plan says the worker refuses to build a session "for platform targets".
This module refuses for EVERY target when no proxy is configured. REQ-013's
wording has no carve-out, and a carve-out for "not a platform host" is precisely
where a platform CDN, a link shortener, or a redirect chain slips through. The
host list below buys a more precise refusal REASON; it never buys permission to
skip the proxy.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import NamedTuple
from urllib.parse import unquote, urlsplit

from research.identity import EgressIsolationUnverifiable

#: Hosts whose IP-clustering is the specific hazard REQ-013 names (Brief §A2).
#: Suffix-matched against the URL's authority, so `www.tiktok.com` and
#: `m.facebook.com` both match while `nottiktok.com.evil.test` does not.
PLATFORM_HOST_SUFFIXES = (
    "tiktok.com",
    "instagram.com",
    "facebook.com",
    "fb.com",
    "youtube.com",
    "youtu.be",
)

#: The job-spec key carrying the proxy URL. One name, so the launcher and the
#: worker cannot drift apart on it.
SPEC_PROXY_KEY = "proxy_url"


def _authority(url: str) -> str:
    remainder = url.split("://", 1)[-1]
    authority = remainder.split("/", 1)[0]
    authority = authority.rsplit("@", 1)[-1]
    return authority.rsplit(":", 1)[0].lower() if ":" in authority else authority.lower()


def is_platform_target(url: str) -> bool:
    """True when the URL's host is one of the platforms REQ-013 is about."""
    host = _authority(url)
    return any(
        host == suffix or host.endswith("." + suffix)
        for suffix in PLATFORM_HOST_SUFFIXES
    )


def resolve_proxy(spec: Mapping[str, object]) -> str | None:
    """The proxy URL the orchestrator put in the job spec, or `None`."""
    value = spec.get(SPEC_PROXY_KEY)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


class ProxyEndpoint(NamedTuple):
    """
    A proxy URL split into the part a browser may see and the part it may not.

    `server` is `scheme://host[:port]` with the userinfo REMOVED, so it is safe
    to put on a command line, in a log, or in a crash dump. `username` and
    `password` are the subscription credential and are `None` when the URL
    carries none.
    """

    server: str
    username: str | None
    password: str | None


def split_proxy_credential(proxy_url: str) -> ProxyEndpoint:
    """
    Separate the credential from the endpoint. 04 review CR-03.

    The whole phase goes out of its way to keep the residential-proxy
    subscription credential off any process's command line -- the job spec
    travels on STDIN for exactly this reason (see this module's header),
    `research/worker_launch.py::_scrub` exists for it, and `EgressProof`
    deliberately strips userinfo before being logged. The nodriver driver then
    handed the whole URL, credential included, to Chrome as
    `--proxy-server={proxy_url}`, which is an argv: readable by every process on
    the machine through the process list, and captured by any crash dump or
    process monitor. It is also the one leak `_scrub` cannot reach, because it
    is not in our stderr.

    Splitting here rather than at each driver means the two drivers cannot drift
    apart on it, and it gives the property a test can assert directly: no
    element of `browser_args` contains `password`.

    Independently of the leak, embedding userinfo did not work: Chromium's
    documented `--proxy-server` grammar is `[<scheme>://]<host>[:<port>]` with
    no userinfo production, and Playwright's proxy option takes `username` and
    `password` as separate keys rather than inside `server`. So the split is
    what the two drivers actually want anyway.

    Percent-decoded, because a residential-pool password routinely contains
    characters that have to be escaped to survive being written inside a URL,
    and the proxy expects the decoded bytes.
    """
    parts = urlsplit(proxy_url)
    host = parts.hostname or ""
    authority = f"{host}:{parts.port}" if parts.port is not None else host
    scheme = parts.scheme or "http"
    username = unquote(parts.username) if parts.username else None
    password = unquote(parts.password) if parts.password else None
    return ProxyEndpoint(f"{scheme}://{authority}", username, password)


def browser_proxy_for(target_url: str, *, spec: Mapping[str, object]) -> str:
    """
    The proxy URL to launch a browser with, or refuse.

    Returns the configured proxy. Raises `EgressIsolationUnverifiable` -- which
    is an `IdentityIsolationViolation`, so an existing refusal handler catches
    it -- when no proxy is configured, because an unproxied browser session is
    an unmeasurable egress path and this module will not open one.
    """
    proxy_url = resolve_proxy(spec)
    if proxy_url:
        return proxy_url

    if is_platform_target(target_url):
        raise EgressIsolationUnverifiable(
            f"refusing to open a browser session against {_authority(target_url)} "
            "with no residential proxy configured. REQ-013 routes the research "
            "identity exclusively through a residential pool; an unproxied "
            "session would scrape a platform from the same address the "
            "publishing identity posts from.",
            reason="no_proxy_for_platform_target",
        )

    raise EgressIsolationUnverifiable(
        "refusing to open a browser session with no residential proxy "
        f"configured (target {_authority(target_url)}). The refusal covers "
        "non-platform hosts too: a redirect, a CDN or a shortlink reaches a "
        "platform from the same unproxied address, and REQ-013's 'exclusively' "
        "has no carve-out.",
        reason="no_proxy_configured",
    )
