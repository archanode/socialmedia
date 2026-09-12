"""
The dashboard's entrypoint, and the bind address it refuses to compromise on.

`python -m dashboard.main`. This is the module NSSM will eventually run as the
`MediaSystemDashboard` service (D-56). **It is written and tested here but NOT
installed** -- 07-03 authors the install script and the OPERATOR runs it, because
installing a Windows service changes this machine's configuration and is
explicitly outside the autonomous run's scope.

Why the host resolution fails closed
------------------------------------
D-57 makes the tailnet boundary the ONLY authentication: no password, no
session, no login. Everything downstream of that decision assumes the listener
is reachable only from the tailnet.

The tempting implementation returns `0.0.0.0` when Tailscale is not up, so the
service "starts anyway". Under D-57 that does not degrade gracefully -- it
silently removes the only authentication the dashboard has, and it does so on
exactly the occasion nobody is watching: an unattended reboot that brings the
service up before Tailscale is ready. The dashboard would then serve
approve-and-publish to the whole LAN, look perfectly healthy, and nothing would
report it.

So there is no fallback. If the Tailscale address cannot be resolved, this
raises and the service does not start -- the same null-is-fail-closed idiom
`config/settings.py` uses for governance values. A service that refused to start
is a visible, diagnosable failure; a service listening on `0.0.0.0` is not.
T-07-03.
"""

from __future__ import annotations

import ipaddress
import os
import subprocess

__all__ = [
    "DEFAULT_PORT",
    "TailscaleUnavailable",
    "WildcardBindRefused",
    "is_wildcard",
    "resolve_host",
    "resolve_port",
    "main",
]

DEFAULT_PORT = 8420

#: The two non-address spellings of "every interface". Everything else is
#: decided by `ipaddress`, not by this tuple -- see `is_wildcard`.
#:
#: `""` is here because an empty host is uvicorn's own "bind everything", and
#: `"*"` because it is the spelling an operator reaches for by analogy with a
#: firewall rule. Neither parses as an address, so neither can be settled by the
#: property check; they are the whole of what is left to enumerate.
_NON_ADDRESS_WILDCARDS = ("", "*")


def is_wildcard(candidate: str) -> bool:
    """
    Does this bind address mean "every interface"? Decided, not enumerated.

    CR-04 (2026-09-08 review). This used to be `candidate in _WILDCARDS`, a
    frozenset of five spellings, and the docstring claimed the IPv6 doors were
    covered because `::` and its fully-expanded form were both listed. Measured
    on this machine's interpreter, they were not:

        DASHBOARD_HOST='::0'            -> binds ('::', 8420)   -- the IPv6 wildcard
        DASHBOARD_HOST='::ffff:0.0.0.0' -> binds the mapped IPv4 wildcard
        '0::0', '0::', '::0000'         -- the same hole, three more times

    A denylist of SPELLINGS is the wrong shape for this and those five strings
    are the proof: IPv6 has an unbounded number of ways to write zero, so the
    set can never be complete and its incompleteness is invisible. Under D-57
    the tailnet boundary is the dashboard's ONLY authentication, so a missed
    spelling does not expose a little more -- it removes the authentication.

    So the question asked here is the PROPERTY, not the spelling: parse the
    candidate and ask whether the resulting address is unspecified. `ipaddress`
    normalises every one of those spellings to the same object, which leaves
    nothing to enumerate and makes a sixth spelling nobody thought of refuse
    itself.

    The IPv4-mapped case is checked EXPLICITLY rather than left to
    `is_unspecified`. On this interpreter (3.14) `ip_address('::ffff:0.0.0.0')
    .is_unspecified` already answers True because the mapped properties are
    delegated to the IPv4 address, but that delegation is a relatively recent
    CPython behaviour and this is not a property to hold on a version detail.

    A candidate that is not an address at all is NOT a wildcard: it is a
    hostname, and what it resolves to is the resolver's business rather than a
    literal request to bind everything. That is the one deliberately permissive
    branch here, and it is bounded -- `resolve_host` hands back a name, the
    stack resolves it, and a name that resolves to a wildcard is a different
    (and much narrower) hole than a wildcard typed directly. Measured on this
    machine: the short forms that might have snuck through as names -- `0`,
    `0.0`, `0.0.0`, `00.0.0.0` -- do not resolve at all here.
    """
    if candidate in _NON_ADDRESS_WILDCARDS:
        return True
    try:
        address = ipaddress.ip_address(candidate)
    except ValueError:
        return False
    if address.is_unspecified:
        return True
    mapped = getattr(address, "ipv4_mapped", None)
    return mapped is not None and mapped.is_unspecified


class TailscaleUnavailable(RuntimeError):
    """No Tailscale address could be resolved. The listener must not start."""


class WildcardBindRefused(RuntimeError):
    """A wildcard bind was requested explicitly. Refused anyway (D-57)."""


#: Where to look for the Tailscale CLI, in order.
#:
#: THE BARE NAME IS NOT ENOUGH ON WINDOWS, and assuming it was made this
#: dashboard unstartable on the machine it was written for. The original
#: lookup ran `["tailscale", "ip", "-4"]` and its docstring justified that with
#: "the CLI CLAUDE.md already names as installed" -- true, and beside the
#: point. The Windows installer puts `tailscale.exe` in
#: `C:\Program Files\Tailscale\` and does NOT add it to PATH, so the bare name
#: raises FileNotFoundError, which this function correctly maps to "no
#: address", which `resolve_host` correctly maps to a refusal to start.
#: Every layer behaved exactly as designed and the dashboard could never run.
#:
#: Measured 2026-09-10: Tailscale up and healthy (`100.81.27.81`, three devices
#: on the tailnet), GUI signed in, and `tailscale ip -4` a CommandNotFound in
#: PowerShell -- while `"C:\Program Files\Tailscale\tailscale.exe" ip -4`
#: printed the address immediately.
#:
#: The order matters and is deliberate: PATH first, so a Linux box, a dev
#: machine, or an operator who put it on PATH keeps working unchanged, and the
#: Windows locations are a FALLBACK rather than a special case.
TAILSCALE_CANDIDATES: tuple[str, ...] = (
    "tailscale",
    r"C:\Program Files\Tailscale\tailscale.exe",
    r"C:\Program Files (x86)\Tailscale\tailscale.exe",
)


def _tailscale_ip() -> str:
    """
    This machine's tailnet IPv4, from the first Tailscale CLI that answers.

    Isolated as its own function so the tests can replace it without a
    subprocess, and so the failure modes are all in one place: a missing
    binary, a non-zero exit, a timeout, and an empty stdout are the SAME
    outcome -- no address -- and each is a normal thing to happen on a box that
    just rebooted.

    `TAILSCALE_BIN` overrides the search entirely, for a non-standard install.
    It is not a security control and does not need to be: the value it produces
    still goes through `resolve_host`'s wildcard refusal, so the worst a wrong
    path can do is fail to find an address, which fails closed.

    Returns "" when nothing answers. That is what makes `resolve_host` refuse,
    and refusing is correct -- this function must never guess an address.
    """
    override = os.environ.get("TAILSCALE_BIN", "").strip()
    candidates = (override,) if override else TAILSCALE_CANDIDATES

    for binary in candidates:
        try:
            # Constructed env, not inherited (REQ-013): the tailscale binary is
            # handed a fixed argv and reads no credential; `os_utility_env`
            # gives it the minimal PATH and nothing else, credential-scanned.
            from ops.child_env import os_utility_env

            completed = subprocess.run(
                [binary, "ip", "-4"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
                env=os_utility_env(),
            )
        except (OSError, subprocess.SubprocessError):
            # Missing binary at THIS path. Try the next one -- a Windows box
            # without it on PATH is the normal case, not an error worth
            # abandoning the search over.
            continue
        if completed.returncode != 0:
            continue
        text = completed.stdout.strip()
        if text:
            # `tailscale ip -4` prints one address per line; take the first.
            return text.splitlines()[0].strip()
    return ""


def resolve_host() -> str:
    """
    The address to bind. Never a wildcard, never a silent fallback.

    `DASHBOARD_HOST` overrides the lookup for local development against
    localhost without Tailscale running. It is NOT an escape hatch from D-57: a
    wildcard passed through it is refused just as hard, because otherwise the
    "never binds 0.0.0.0" guarantee would hold only until somebody set an
    environment variable -- which is precisely how an unattended box ends up
    serving publish controls to its whole LAN.

    Raises:
        WildcardBindRefused: the override named a wildcard address.
        TailscaleUnavailable: no override, and no tailnet address resolved.
    """
    override = os.environ.get("DASHBOARD_HOST")
    if override is not None:
        candidate = override.strip().strip("[]").lower()
        if is_wildcard(candidate):
            raise WildcardBindRefused(
                f"DASHBOARD_HOST={override!r} asks for a wildcard bind. Refused: "
                f"under D-57 the tailnet boundary is the ONLY authentication "
                f"this dashboard has, so binding every interface does not "
                f"expose a little more, it removes the authentication entirely."
            )
        if candidate:
            return candidate

    resolved = _tailscale_ip().strip()
    if not resolved or is_wildcard(resolved.strip("[]").lower()):
        raise TailscaleUnavailable(
            "could not resolve a Tailscale IPv4 address (`tailscale ip -4`). "
            "Refusing to start rather than falling back to a wildcard or "
            "loopback bind -- a dashboard listening on every interface has no "
            "authentication at all (D-57). Bring Tailscale up, or set "
            "DASHBOARD_HOST to a specific address for local development."
        )
    return resolved


def resolve_port() -> int:
    """`DASHBOARD_PORT`, or `DEFAULT_PORT`. Refuses a value that is not a port."""
    raw = os.environ.get("DASHBOARD_PORT")
    if raw is None or not raw.strip():
        return DEFAULT_PORT
    try:
        port = int(raw)
    except ValueError as exc:
        raise ValueError(f"DASHBOARD_PORT={raw!r} is not an integer") from exc
    if not (1 <= port <= 65535):
        raise ValueError(f"DASHBOARD_PORT={port} is outside 1-65535")
    return port


def main() -> int:
    """Start the listener. Returns non-zero rather than starting unsafely."""
    # Imported here, not at module scope, so `resolve_host` stays unit-testable
    # on a machine where uvicorn is importable but nothing should be served.
    import uvicorn

    from dashboard.app import app

    try:
        host = resolve_host()
    except (TailscaleUnavailable, WildcardBindRefused) as exc:
        print(f"dashboard: refusing to start: {exc}", flush=True)
        return 1

    uvicorn.run(app, host=host, port=resolve_port(), log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
