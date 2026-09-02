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
| 001 | autonomous-multi-brand-media | higgsfield-economics | standard | Given the Higgsfield API, when credit cost per model per second and real max duration are measured, then the Plus-tier floor assumption is confirmed or refuted | CONFIRMED — the brief's Plus-tier floor HOLDS. Plus is EUR47/mo annual for 1,200 credits/mo, inside the assumed ~$39-49 range. Per-model credit costs are PUBLISHED, not measured: read in-browser 2026-09-01 from higgsfield.ai/pricing, which defeats WebFetch as a JS shell. Kling 3.0 1080p = 8 credits/5s, Nano Banana Pro = 2 credits/image, Soul 2.0 = 0.12/image; a daily video+image cadence costs ~300 credits/mo = 25% of Plus. CORRECTION to the earlier desk finding: we do NOT use the Cloud API — the operator drives Higgsfield Studio via MCP/CLI on a consumer package, so the brief aimed at the right product after all. CATCH: 'unlimited' models are explicitly NOT available on MCP/CLI, so automation always draws fixed credits. CREDENTIAL ACCESS SOLVED 2026-09-02 by a SYSTEM-run canary: the token is plaintext JSON at ~/.config/higgsfield/credentials.json, its ACL grants SYSTEM FullControl, and LocalSystem read AND parsed it. User-scoped by LOCATION not encryption, so NOT the DPAPI wall of deviation 3 — my prediction was wrong and the fix is a path, not architecture. STILL OPEN, and it is REQ-015's real failure mode: a 24-HOUR access token plus refresh token, rewritten in place by the CLI. If the refresh rotates single-use, a crash mid-rotation loses the account until a human re-authenticates in a browser. Free experiment: token expired 2026-09-02T21:27:32Z — run a read-only verb after that and check whether refresh_token changed. | higgsfield, generation, phase-03, cost-model, mcp |
| 002 | autonomous-multi-brand-media | tiktok-round-trip | standard | Given a TikTok developer app and a stored token pair, when the refresh cycle is exercised repeatedly and the process is killed at each point in it, then the system either holds a working token or knows it does not — never silently holds a dead one | PARTIAL | tiktok, oauth, tokens, publishing, phase-02, req-015, req-002, req-032 |
| 003 | autonomous-multi-brand-media | scraper-viability | comparison | Given nodriver and Camoufox through a residential proxy, when 100 paced requests hit public TikTok and Instagram pages, then the block rate confirms or refutes the cited 90% benchmark for these two targets | PARTIAL — desk research done 2026-09-02, live measurement NOT RUN (needs a residential proxy). The cited "90%" is the ianlpaterson 2026 benchmark's SUCCESS rate (28/31, three sweeps, disclosed methodology `[E]`), not a block rate — and tiktok-user + instagram-post were targets ALL SEVEN tools passed, so it does not predict our failure mode; no source publishes block rates for 100 paced requests on these targets, which is exactly what the live half must establish. MEASURED HERE `[V]`: nodriver 0.50.3 FAILS to import on this project's Python 3.14.3 (raw 0xB1 byte, cdp/network.py:1345; upstream issue open since 2026-02) — a one-line encoding patch fixes it; camoufox 0.5.5 and zendriver 0.16.0 (maintained nodriver fork, AGPL-3.0) both import clean. Camoufox resumed development 2026-08 after a year-long stall, per its own README. Logged-out pages still expose embedded JSON on both platforms `[M]` (Scrapfly, 2026-08) but both platforms are progressively closing logged-out access. Vendor "success rate" numbers deliberately recorded nowhere. | scraping, nodriver, camoufox, zendriver, phase-04, req-013, req-017 |

### 002 status detail

- **Half A — transactional refresh persistence: VALIDATED.** 10/10 crash scenarios pass.
- **Half B — live OAuth, SELF_ONLY publish, live rotation ×2: BLOCKED.** Needs a TikTok
  developer app, client key/secret, and an HTTPS redirect URI. See
  `002-tiktok-round-trip/CHECKLIST-human-steps.md`.
