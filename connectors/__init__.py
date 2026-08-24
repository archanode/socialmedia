"""
The connector boundary: every external system sits behind a port (D-07).

This package contains the ports and, for now, nothing but fake adapters. Phase 1
ships zero live credentials and zero live transports -- deliberately, so that the
invariant tests being written around the boundary are exercised against
adapters that can be made to fail on command (D-09) rather than against a
network that happens to be up.

What this file deliberately does NOT export
-------------------------------------------
Any fake. `connectors/__init__.py` re-exports the PORTS only. Every fake must be
imported from `connectors.fakes.*`, so the word "fakes" appears literally in the
import line of any module that uses one. That is the only mitigation available
for T-01-16 (a fake leaking into a production path) while no live adapter
exists: it makes the leak visible in a diff instead of invisible behind a
neutral factory name. Phase 2, which wires the first real adapter, adds the
startup assertion on the concrete class that makes it enforceable.

Why Protocols and not ABCs -- see connectors/ports.py.
"""

from connectors.ports import (
    FAIL_MODES,
    FailMode,
    GenerationPort,
    NotificationPort,
    PlatformError,
    PublisherPort,
    ResearchPort,
)

__all__ = [
    "FAIL_MODES",
    "FailMode",
    "GenerationPort",
    "NotificationPort",
    "PlatformError",
    "PublisherPort",
    "ResearchPort",
]
