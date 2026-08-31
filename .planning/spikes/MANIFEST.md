# Spike Manifest

Spike numbers follow the IDs in `GSD_KICKOFF.md` §6 (SPIKE-001 … SPIKE-003), not GSD's own
sequential ordering, so the identifiers stay stable across the brief, the kickoff, the
roadmap and these directories.

## Ideas

### autonomous-multi-brand-media

A CMO-led team of AI agents that researches, plans, creates, publishes and optimizes social
content for multiple independent brand assets across Facebook, Instagram and TikTok, running
unattended on a schedule. Three spikes gate three phases because each is a place where a wrong
assumption costs weeks: Higgsfield economics (gates Phase 3), the TikTok round trip (gates
Phase 2), and scraper viability (gates Phase 4). Source of truth is `MEDIA_SYSTEM_BRIEF.md`.

**Requirements:**

- Refresh-token persistence must be transactional, and a crash in the window between TikTok
  issuing a token and us recording it must be **detected on restart**, never silent. Detection
  is the requirement; surviving the window is not always possible.
- The token store must be correct under both readings of TikTok's rotation semantics —
  predecessor invalidated or not — because the docs do not settle it and we should not block
  Phase 2 on resolving it.
- The live path must use the *same* token store as the tested path. Swap the transport, change
  nothing else. No second implementation.
- Spike code stays pure stdlib where possible — no `pip install`, which also avoids wheel
  availability problems on Python 3.14.3.
- Test fixtures must not bake in an unverified claim from the brief. A mock that only models
  the assumed behaviour makes the spike agree with the brief by construction.
- `is_aigc` is TikTok's AI-disclosure field and is always set true (REQ-002).
- `creator_info` must be queried before every direct post — TikTok mandates it.

## Spikes

| # | Idea | Name | Type | Validates | Verdict | Tags |
|---|------|------|------|-----------|---------|------|
| 001 | autonomous-multi-brand-media | higgsfield-economics | standard | Given the Higgsfield API, when credit cost per model per second and real max duration are measured, then the Plus-tier floor assumption is confirmed or refuted | PARTIAL — desk research done 2026-08-31; measurement half needs a `cloud.higgsfield.ai` account. Found that API keys come from a SEPARATE Cloud product, not the consumer tier the brief priced, so the tier question is reframed rather than answered. Zero credit-cost figures recorded: every one reachable is third-party or vendor marketing. | higgsfield, generation, phase-03, cost-model |
| 002 | autonomous-multi-brand-media | tiktok-round-trip | standard | Given a TikTok developer app and a stored token pair, when the refresh cycle is exercised repeatedly and the process is killed at each point in it, then the system either holds a working token or knows it does not — never silently holds a dead one | PARTIAL | tiktok, oauth, tokens, publishing, phase-02, req-015, req-002, req-032 |
| 003 | autonomous-multi-brand-media | scraper-viability | comparison | Given nodriver and Camoufox through a residential proxy, when 100 paced requests hit public TikTok and Instagram pages, then the block rate confirms or refutes the cited 90% benchmark for these two targets | NOT RUN | scraping, nodriver, camoufox, phase-04, req-013 |

### 002 status detail

- **Half A — transactional refresh persistence: VALIDATED.** 10/10 crash scenarios pass.
- **Half B — live OAuth, SELF_ONLY publish, live rotation ×2: BLOCKED.** Needs a TikTok
  developer app, client key/secret, and an HTTPS redirect URI. See
  `002-tiktok-round-trip/CHECKLIST-human-steps.md`.
