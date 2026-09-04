"""
Phase 4's research engine: ingest external signal, score it, digest it.

What lives here and what does not
---------------------------------
This package is API-TIER (04-RESEARCH's "Architectural Responsibility Map").
Everything in it talks to a public HTTPS surface over `httpx`, or computes over
rows already in the database. It runs inside the orchestrator process, on the
orchestrator's own network identity, and it holds no browser.

The scraper is a different thing living in a different process: REQ-013 requires
a dedicated browser profile, its own proxy egress and a recycled context, which
structurally cannot share this process or its network identity. Do not import
`nodriver`, `camoufox`, or anything that launches a browser from this package --
the isolation is the requirement, and an import is how it stops being true.

Ordering, which is deliberate
------------------------------
`creative_center` is first because it needs none of the operator-blocked
machinery: no proxy purchase, no login, no browser, no identity isolation. That
is why the phase's tracer runs through it -- the whole spine (ingest -> stage ->
digest -> page) is proven end to end before anything that has to be bought is
approached.
"""

from __future__ import annotations

__all__: list[str] = []
