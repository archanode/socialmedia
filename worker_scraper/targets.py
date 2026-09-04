"""
Which URLs this worker is allowed to open. T-04-15.

The threat, stated plainly
---------------------------
A scraped page is attacker-influenced content. The moment a fetch target can be
DERIVED from one -- a "next page" href, a redirect the page suggests, a canonical
link -- the page decides where our proxied, residential-IP browser goes next.
That is the SSRF-adjacent shape RESEARCH names, and on this system it is worse
than the usual version: the egress is a paid residential address whose whole
purpose is to look like a person.

This module is the structural answer. Targets come from the JOB SPEC and are
checked against the platform's own host before anything opens. Nothing in
`worker_scraper/` parses an href out of a page -- asserted by an AST test, not
by intention -- so there is currently no way for a derived target to exist at
all. This check is what keeps that true if pagination is ever added: a
same-domain requirement that is already enforced cannot be forgotten later.

Why `https` is required and not merely preferred
--------------------------------------------------
A plaintext fetch through a third-party residential proxy hands the page, the
headers and the fact of the request to whoever runs the exit node. The proxy is
rented infrastructure and it is not trusted with the content of what it carries.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from urllib.parse import urlsplit

#: What may be treated as a bare handle/shortcode and expanded into a URL.
#:
#: Deliberately narrow, and the narrowness is the control. The obvious
#: normalisation -- "if it does not start with https://, it must be a handle" --
#: is a HOLE, measured here rather than reasoned about: it turns
#: `http://www.tiktok.com/@x` into `https://www.tiktok.com/@http://www.tiktok.com/@x`
#: and `//evil.test/x` into `https://www.tiktok.com/@//evil.test/x`. Both then
#: pass a host check, because the host really is TikTok's -- the refusal was
#: swallowed by the normalisation that ran before it.
#:
#: So anything carrying a `/`, a `:`, or a `?` is a URL and is validated AS a
#: URL. Only a plain name expands.
_HANDLE_RE = re.compile(r"^@?[A-Za-z0-9._-]{1,64}$")


class OffTargetURL(ValueError):
    """
    A scrape target is not on the platform this handler serves.

    A hard refusal with no allowlist parameter to widen at a call site. The
    per-handler host suffix below is the only thing that decides, and it is a
    constant in source rather than a spec field -- a spec field would let the
    job that supplies the target also supply permission to fetch it, which is
    not a check.
    """


def assert_on_target(url: str, *, host_suffix: str) -> str:
    """
    Return `url` if it is an https URL on `host_suffix`, else raise.

    The suffix match is boundary-safe: `www.tiktok.com` matches `tiktok.com` and
    `tiktok.com.evil.test` does NOT. A naive `host.endswith(suffix)` accepts the
    second, and registering `<target>.evil.test` is the cheapest attack there is.

    The host is read with `urlsplit(...).hostname`, which resolves userinfo
    correctly -- `https://www.tiktok.com@evil.test/` has hostname `evil.test`,
    and a string search for "tiktok.com" in the URL would have called it fine.
    """
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise OffTargetURL(
            f"refusing {url!r}: scrape targets must be https. A plaintext fetch "
            f"through a rented residential exit node hands the page and its "
            f"headers to whoever runs that node."
        )
    host = (parts.hostname or "").lower()
    if not host:
        raise OffTargetURL(f"refusing {url!r}: no host")
    if host != host_suffix and not host.endswith("." + host_suffix):
        raise OffTargetURL(
            f"refusing {url!r}: host {host!r} is not {host_suffix!r} or a "
            f"subdomain of it. Targets come from the job spec, never from page "
            f"content (T-04-15)."
        )
    return url


def normalise_target(
    item: object, *, expand: Callable[[str], str], host_suffix: str
) -> str:
    """
    Turn one configured target into a validated https URL on `host_suffix`.

    A bare handle or shortcode is expanded by `expand`. ANYTHING ELSE is treated
    as a URL and must survive `assert_on_target` unchanged -- it is never
    "repaired" into a handle. See `_HANDLE_RE` for the hole that closes.
    """
    text = str(item).strip()
    if not text:
        raise OffTargetURL("refusing an empty scrape target")
    url = expand(text) if _HANDLE_RE.match(text) else text
    return assert_on_target(url, host_suffix=host_suffix)
