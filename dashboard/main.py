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

import os
import subprocess

__all__ = [
    "DEFAULT_PORT",
    "TailscaleUnavailable",
    "WildcardBindRefused",
    "resolve_host",
    "resolve_port",
    "main",
]

DEFAULT_PORT = 8420

#: Every spelling of "listen on every interface" this must never return.
#: IPv6's `::` and its fully-expanded form are here because refusing only the
#: IPv4 spelling would be a check that reads correctly and stops one of three
#: doors.
_WILDCARDS = frozenset(
    {
        "0.0.0.0",
        "::",
        "0:0:0:0:0:0:0:0",
        "0000:0000:0000:0000:0000:0000:0000:0000",
        "*",
        "",
    }
)


class TailscaleUnavailable(RuntimeError):
    """No Tailscale address could be resolved. The listener must not start."""


class WildcardBindRefused(RuntimeError):
    """A wildcard bind was requested explicitly. Refused anyway (D-57)."""


def _tailscale_ip() -> str:
    """
    This machine's tailnet IPv4, via the CLI CLAUDE.md already names as installed.

    Isolated as its own function so the tests can replace it without a
    subprocess, and so the failure modes below are all in one place: a missing
    binary, a non-zero exit, a timeout, and an empty stdout are the SAME
    outcome -- no address -- and each is a normal thing to happen on a box that
    just rebooted.
    """
    try:
        completed = subprocess.run(
            ["tailscale", "ip", "-4"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if completed.returncode != 0:
        return ""
    # `tailscale ip -4` prints one address per line; take the first.
    return completed.stdout.strip().splitlines()[0].strip() if completed.stdout.strip() else ""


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
        if candidate in _WILDCARDS:
            raise WildcardBindRefused(
                f"DASHBOARD_HOST={override!r} asks for a wildcard bind. Refused: "
                f"under D-57 the tailnet boundary is the ONLY authentication "
                f"this dashboard has, so binding every interface does not "
                f"expose a little more, it removes the authentication entirely."
            )
        if candidate:
            return candidate

    resolved = _tailscale_ip().strip()
    if not resolved or resolved.lower() in _WILDCARDS:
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
