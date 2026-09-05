"""
The two live measurements REQ-013 clause 1 needs, and nothing else.

Why this module exists
----------------------
`research/identity.py::check_egress_isolation` is a correct, fail-closed
comparison harness with an INJECTED probe -- deliberately, so that module never
grows a dependency on an HTTP client. Until now nothing injected a real one:
the function was called only from tests, and what actually enforced clause 1 in
production was `worker_scraper/proxy.py::browser_proxy_for`'s refusal.

Those are not the same control. `browser_proxy_for` enforces "A PROXY IS
CONFIGURED". Clause 1 says "the egress DIVERGES". The gap is silent and it opens
on the exact day the control is first needed: the operator buys a proxy,
`browser_proxy_for` starts returning a URL, sessions open, and nothing in the
run path ever compares two addresses. A misconfigured pool, a dead exit node
that fails open to the local route, or a subscription that silently expires into
a pass-through would each scrape TikTok from the address the publishing identity
posts from, with a green pipeline the whole way.

So the purchase must activate a MEASUREMENT, not merely a permission.

What is measured, precisely
----------------------------
Both legs hit the SAME echo endpoint, which matters: two different services can
disagree about representation (one answering IPv4, another IPv6) and turn a
formatting difference into a passing divergence.

  * scraper leg   -- a GET through the residential proxy URL. This measures the
    POOL'S EXIT NODE at the moment of the check.
  * publisher leg -- the same GET with NO proxy, from the orchestrator process.
    That is the path this system's own server-to-server API calls take.

`[V]` measured 2026-09-05 on this machine: `https://checkip.amazonaws.com`
answered 200 `text/plain` with a bare IPv4 and a TRAILING NEWLINE, and
`api.ipify.org` returned the same address without one. The trailing newline is
worth noticing rather than trimming quietly -- it is exactly the input defect
04 review WR-01 fixed `check_egress_isolation` for, and the production probe
would have delivered it on the first live run.

What is NOT measured, and is not claimed
-----------------------------------------
* **The bridge provider's address.** Under D-29 the TikTok publishing identity
  posts through Zernio/Ayrshare, so the address TikTok sees for publishing is
  THEIRS and is unmeasurable from here. The publisher leg is this machine's own
  egress, which is what the Meta Graph, YouTube and OAuth calls actually use.
  A match still proves a breach; a mismatch proves divergence from OUR egress,
  not from the bridge's.
* **This scrape session's exit node.** A residential pool rotates exit IPs, so a
  divergent reading now does not guarantee the browser session that follows
  leaves by the same node. What it does establish is that the pool is not
  routing through the publisher's address -- which is the failure mode with
  teeth, because the way a proxy silently stops working is by not being in the
  path at all, and then BOTH legs read the same address and the check fires.
* **Anything at all, until a proxy exists.** With no proxy configured the
  harness refuses and this module is never called.
"""

from __future__ import annotations

import logging

__all__ = [
    "EGRESS_PROBE_TIMEOUT_S",
    "IP_ECHO_URL",
    "probe_egress_ip",
    "publisher_egress_ip",
]

log = logging.getLogger(__name__)

#: One endpoint for both legs. See the module docstring: two endpoints can
#: disagree about representation and manufacture a divergence nobody measured.
#:
#: `[M]` as a long-term dependency -- it is a third-party service and this
#: project has no contract with it. `[V]` only for what was measured on
#: 2026-09-05: a 200 `text/plain` response carrying a bare IPv4 and a trailing
#: newline.
IP_ECHO_URL = "https://checkip.amazonaws.com"

#: Short. A hung probe must not eat the scrape stage's budget, and a probe that
#: has to be waited on for a minute has already told us the proxy is unhealthy.
EGRESS_PROBE_TIMEOUT_S = 15.0

#: The longest plausible textual IPv6 address, with room to spare. A guard
#: against an echo endpoint that starts answering with an HTML error page: a
#: 40 KB body is not an address, and letting one through would put a page of
#: third-party text into an event row and a comparison.
_MAX_ADDRESS_LEN = 64


def _read_echo(client_kwargs: dict[str, object]) -> str | None:
    import httpx

    with httpx.Client(timeout=EGRESS_PROBE_TIMEOUT_S, **client_kwargs) as client:
        response = client.get(IP_ECHO_URL)
        response.raise_for_status()
        # STRIPPED here as well as in `check_egress_isolation`. Not redundant
        # belt-and-braces: the harness strips because a string comparison is
        # its whole control, and this strips because an unstripped value would
        # also reach `log_event` and an `EgressProof` an operator reads.
        address = response.text.strip()

    if not address or len(address) > _MAX_ADDRESS_LEN:
        return None
    return address


def probe_egress_ip(proxy_url: str) -> str | None:
    """
    The scraper's egress address, read THROUGH the residential proxy.

    The signature is `check_egress_isolation`'s injected `probe` exactly:
    `Callable[[str], str | None]`. Exceptions are allowed to escape -- the
    harness catches any probe failure and turns it into
    `EgressIsolationUnverifiable`, which is the correct outcome and the one
    place that decision belongs.

    `proxy_url` carries the subscription credential. It is passed to httpx and
    never logged; every message in this module names the host only, through the
    caller's `_proxy_host`.
    """
    return _read_echo({"proxy": proxy_url})


def publisher_egress_ip() -> str | None:
    """
    This orchestrator's own public address: the path its server-to-server API
    calls take, and therefore the publishing identity's egress as far as this
    machine can observe it (see the module docstring on the bridge).

    Returns `None` rather than raising when the echo is unreachable. `None`
    means NOT MEASURED, and `check_egress_isolation` turns it into
    `publisher_ip_unknown` -- a refusal. It is never a zero, never an empty
    string standing in for an address, and never a cached last-known value: a
    stale address compared against a fresh one is a comparison of two different
    moments dressed as one measurement.
    """
    try:
        return _read_echo({})
    except Exception as exc:  # noqa: BLE001 - any failure is "not measured"
        log.warning(
            "research.publisher_ip_unreadable endpoint=%s error=%s",
            IP_ECHO_URL,
            type(exc).__name__,
        )
        return None
