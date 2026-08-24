"""
PreToolUse hooks -- the enforcement point for the governance layer.

Why hooks and not allowlists
----------------------------
The Claude Agent SDK evaluates permissions in this order:

    hooks -> deny rules -> ask rules -> permission mode -> allow rules -> canUseTool

Two consequences drive every design choice in this package:

1. Hooks run FIRST, before allow rules are consulted. A `PreToolUse` denial
   therefore fires no matter what the allowlist says -- which is what makes it
   the right place for REQ-008 and REQ-010.

2. An auto-approved (allowlisted) tool never reaches the `canUseTool` callback
   at all. So a gate implemented as a `canUseTool` check would be silently
   skipped for exactly the tools someone had been careless enough to allowlist.
   That is the failure REQ-010's "hook-gated, not allowlisted" wording exists to
   prevent, and it is why `agents/options.py` refuses to allowlist a gated name
   in addition to registering the hook.

Hooks must never raise. An exception in a `PreToolUse` hook breaks every tool
call in the session, so both hooks here fall through to "no opinion" ({}) on
malformed input rather than exploding.
"""
