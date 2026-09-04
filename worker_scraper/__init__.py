"""
The scraper worker: a SEPARATE PROCESS with a deliberately impoverished
environment.

REQ-013 requires that the research identity and the publishing identity never
share a session or an egress path. This package is the research identity's
process. It is launched by `research/worker_launch.py` as

    [<absolute venv python>, "-m", "worker_scraper"]

with `env=` an explicitly constructed allowlist dict -- never `env=None`, which
would inherit the orchestrator's whole environment including its publishing
tokens, its Supabase URL and its model key.

What this package must never grow
---------------------------------
No database connection, no secrets-store read, no Claude Agent SDK import, no
publishing credential. The worker fetches and returns; validation, persistence
and every model call happen orchestrator-side. That prohibition is enforced
structurally by an AST scan in `tests/test_worker_launch.py`, not by this
docstring.

Browser drivers (`nodriver`, `camoufox`) are imported INSIDE functions, never at
module scope: `nodriver` does not import on this project's Python 3.14 until
`nodriver_patch.ensure_nodriver_importable()` has run, and a module-scope import
would therefore crash before the repair could execute. See
`worker_scraper/nodriver_patch.py`.
"""

from __future__ import annotations
