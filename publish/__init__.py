"""
The publish path: the guard (REQ-001 + REQ-002) and the per-channel driver.

Deliberately a package of its own rather than a module inside `connectors/`:
`connectors/` is the transport boundary (ports, adapters, fakes), and nothing in
it is allowed to know about `publications`, `approvals` or the outbox. What
lives here is the opposite -- the rules that hold regardless of which transport
is behind them, which is exactly what D-41 means when it says Phase 5's
`PreToolUse` hook delegates to this guard rather than reimplementing it.

Import direction is one-way and enforced by reading: `publish/` imports from
`connectors/` and `db/`; neither imports from here.
"""
