# Roadmap: Autonomous Multi-Brand Media System

## Overview

Seven phases, taken verbatim from `GSD_KICKOFF.md` §4. **Build order matters more than usual here
and is not negotiable.** The publish path is proven before anything upstream of it, because a
system that generates beautiful content it cannot publish is worth nothing, and every phase after
the publish path is easier to debug once posting is proven. The learning loop is last because it
needs accumulated real data to be anything other than untested code.

The journey: stand up an ops skeleton that survives reboots and pages the operator → prove one
hand-written post reaches all three platforms and cannot double-publish → make the machine generate
that post and pass five quality gates → give it genuine research to reason from → assemble the agent
team and the strategy cascade → close the learning loop under statistical discipline → put a
dashboard and graduating autonomy on top.

**Structure mode: standard (horizontal layers), not vertical MVP.** `/gsd:new-project --auto`
defaults to MVP mode, which tags each phase as an end-to-end user-capability slice. That is the
wrong shape here: Phase 1 is an ops skeleton with no user-facing capability, and the phase order is
deliberately layered so the publish path is proven before generation exists. Tagging these as MVP
slices would push `/gsd:plan-phase` toward vertical slicing that contradicts §4.

**Running in parallel from day 1, not a phase:** the TikTok audit track (REQ-032). It is the only
item in the project with a multi-week external dependency, it gates all public TikTok posting, and
it needs a public website with a linked Privacy Policy and Terms of Service before it can even be
submitted. Realistically 3–6 weeks end to end for a first-time applicant. Start it now.

**Spikes gate three phases.** SPIKE-002 gates Phase 2, SPIKE-001 gates Phase 3, SPIKE-003 gates
Phase 4. Run them before phase work. If SPIKE-001 or SPIKE-003 returns INVALIDATED, stop and report
before replanning. See §"Spikes" below.

## Phases

**Phase Numbering:**

- Integer phases (1, 2, 3): Planned milestone work
- Decimal phases (2.1, 2.2): Urgent insertions (marked with INSERTED)

Decimal phases appear between their surrounding integers in numeric order.

- [ ] **Phase 1: Foundations and ops skeleton** - Repo, schema, state machine, scheduler, cost ledger, Telegram, service wrapper
- [ ] **Phase 2: Publish path** - Meta and TikTok publishing, idempotency, disclosure, token lifecycle, metrics
- [ ] **Phase 3: Generation pipeline** - Higgsfield, images, compositing, shot assembly, five QA gates, C2PA
- [ ] **Phase 4: Research engine** - Creative Center, YouTube, Trends, nodriver scrapers, identity isolation, outlier scoring
- [ ] **Phase 5: Agent team and strategy cascade** - Seven standing agents, ephemeral scouts, binding constraints, decorrelated tactics
- [ ] **Phase 6: Learning loop** - Percentile scoring, Thompson sampling, hierarchical pooling, playbook, challenger promotion, rollback
- [ ] **Phase 7: Dashboard, graduation and hardening** - FastAPI/HTMX dashboard, autonomy graduation, health monitoring, backup verification

## Phase Details

### Phase 1: Foundations and ops skeleton

**Goal**: A scheduled pipeline that runs on time, survives a mid-run reboot by resuming from `pipeline_stages`, and pages the operator on failure. Repo structure per Brief §B6, the §B5 data model ported to Supabase Postgres, `config/invariants.yaml` with agent write access blocked, the shared write-ahead outbox primitive, connector ports with contract-grounded fakes, and the Vercel public site (REQ-032).
**Depends on**: Nothing (first phase)
**Requirements**: REQ-008, REQ-009, REQ-010, REQ-014, REQ-027, REQ-030, REQ-031
**Success Criteria** (what must be TRUE):

  1. A scheduled pipeline run starts on its own, progresses through stages, and records each stage
     transition in `pipeline_stages`.

  2. The process is killed mid-stage, restarted, and resumes — completing without repeating a
     finished stage or skipping the interrupted one. **Prove this by actually restarting the process
     mid-stage and showing the resume**, not by asserting it is designed to work.

  3. A deliberately failed stage pages the operator via Telegram and lands in `dead_letter` with the
     run still resumable.

  4. An agent-context write to `config/invariants.yaml` is denied at the hook layer, not by the
     agent declining.

  5. A seeded over-cap `cost_ledger` refuses the next stage launch.

**Plans**: 6/6 plans executed

Plans:

- [x] 01-01-PLAN.md — Tracer: repo tree, DB chokepoint (Session Pooler), ops-core schema, scheduled two-stage pipeline, real kill-mid-stage resume proof + reaper (REQ-014)
- [x] 01-02-PLAN.md — Vercel public site: landing, Privacy, ToS, /callback code display (D-15..D-18, REQ-032 track)
- [x] 01-03-PLAN.md — Full §B5 schema port, versioned-strategies proof, cost ledger + spend guard wired into stage launch (REQ-027, REQ-009)
- [x] 01-04-PLAN.md — Shared write-ahead outbox primitive generalized from SPIKE-002, connector ports + contract-grounded failure-injectable fakes (D-07..D-14)
- [x] 01-05-PLAN.md — Agent SDK governance: invariants PreToolUse hook, dontAsk permission discipline, structured output → dead_letter, session-per-stage (REQ-008, REQ-010, REQ-030, REQ-031)
- [x] 01-06-PLAN.md — Telegram paging on failure, backup + health jobs, NSSM service with DPAPI-safe operator account + secret canary (D-19, D-21, D-22)

**In parallel, outside the code:** TikTok developer app registered and the public website with
linked Privacy Policy and Terms of Service built and live on the registered domain (REQ-032). Meta
app created with each Instagram and Facebook account added as a Tester so Development Mode covers
everything (Brief §A1 `[V]`).

---

### Phase 2: Publish path

**Goal**: A hand-written post publishes to all three channels, cannot be double-published under retry, and its metrics come back three days later. Everything upstream of this is worthless until it works.
**Depends on**: Phase 1. **Gated by SPIKE-002.**
**Requirements**: REQ-001, REQ-002, REQ-003, REQ-015, REQ-016, REQ-029, REQ-032
**Success Criteria** (what must be TRUE):

  1. One hand-written item publishes successfully to Instagram, Facebook and TikTok.

     > **Amended D-46 (operator, 2026-08-31): Instagram only, for now.** No TikTok account is
     > connected, and Facebook is refused-closed by design until its AI-disclosure path is
     > observed working (Open Question 2). So this criterion is met for **one platform of
     > three**, and Phase 2 is complete *for Instagram* — a qualifier that must travel with any
     > later claim that Phase 2 is done. TikTok is deferred out of the phase, not skipped:
     > connecting an account and re-running restores the criterion as written. D-32's TikTok
     > SELF_ONLY pin stays ARMED throughout — deferring TikTok writes no `capability_probes`
     > row, so the gate stays closed rather than being loosened to accommodate this.

  2. Replaying the publish under simulated crash-between-call-and-record produces exactly one
     platform post per channel — proven by test, not by inspection.

  3. Every outbound payload carries the platform's AI-disclosure flag set true; a payload with the
     flag absent is rejected by the `PreToolUse` hook.

  4. TikTok refresh-token rotation is exercised twice and the persisted token matches the last
     issued one; a crash injected between refresh and persist leaves a recoverable state.

     > **Still open, and unchanged by D-46.** This was already blocked on a TikTok developer app
     > (plan 02-06), independently of whether a TikTok *brand* account is connected. The portable
     > half is done and mock-proven; only the live half waits. D-46 does not defer this criterion,
     > it was already deferred — noted so the two are not later confused for one.

  5. Metrics for the published items land in `metrics_timeseries` on schedule, and a collection gap
     raises an alert rather than passing silently.

  6. No platform client module exposes a like, follow, or outbound-comment method.

Scope detail: Instagram container→publish for image, carousel, Reel and Story. Facebook Pages feed,
photo, Reels (3-phase upload) and Stories, natively uploaded — never link posts. TikTok Content
Posting API. Idempotency via `publications.idempotency_key` and the outbox pattern (intent-to-publish
written in the same transaction as approval). Pre-flight auth check before every scheduled post.
Spec validation.

**Plans**: 6/8 plans executed

Plans:
**Wave 1**

- [x] 02-01-PLAN.md — Tracer: submit → approval → guard → outbox publish to one channel (fake transport), secret registry entries, crash-injection idempotency proofs (REQ-001, REQ-002)
- [x] 02-02-PLAN.md — TikTok direct-OAuth production port of SPIKE-002 (connectors/tiktok_oauth.py), mock rotation + crash-detection tests (REQ-015)

**Wave 2** *(blocked on Wave 1 completion)*

- [x] 02-03-PLAN.md — Payload builders + capability_probes migration + guard extension: disclosure structural on all three platforms, SELF_ONLY pin, link-post rejection (REQ-002, REQ-029, REQ-032)
- [x] 02-04-PLAN.md — Hand-written Zernio httpx client, full contract-grounded fake, REQ-003 AST tripwire with negative control (REQ-003, REQ-002)

**Wave 3** *(blocked on Wave 2 completion)*

- [x] 02-05-PLAN.md — Metrics collector + tiered gap detector + scheduler wiring + D-45 REQ-016 amendment (REQ-016)
- [ ] 02-06-PLAN.md — Live TikTok rotation ×2 (operator-gated: dev app + OAuth consent) closing SPIKE-002 Half B (REQ-015, REQ-032)
- [x] 02-08-PLAN.md — Production wiring: payload builders into ops/submit.py (spy-pinned REQ-029/REQ-002/REQ-032 enforcement on the real path) + Supabase upload step as production default (REQ-029, REQ-002, REQ-032)

**Wave 4** *(blocked on Wave 3 completion)*

- [ ] 02-07-PLAN.md — Live Zernio bring-up, first live publish to Instagram; Facebook refused-closed until disclosure observed; TikTok and the D-32 visibility probe DEFERRED per D-46 (REQ-032, REQ-002, REQ-029, REQ-001)

---

### Phase 3: Generation pipeline

**Goal**: One fully machine-generated post passes all five QA gates and publishes.
**Depends on**: Phase 2. **Gated by SPIKE-001.**
**Requirements**: REQ-018, REQ-025, REQ-026 (plus the C2PA half of REQ-002)
**Success Criteria** (what must be TRUE):

  1. A post is generated end to end with no human authoring — video shots, images, copy slots —
     and publishes through the Phase 2 path.

  2. Each of the five gates blocks a deliberately failing artifact when driven individually: vision
     QA, aesthetic score, safety filter, perceptual-hash dedup against the rolling per-asset window,
     `ffprobe` spec validation.

  3. Final artifacts carry C2PA/IPTC metadata that survives compositing and encoding.
  4. Every rendered text element originates from the programmatic compositing step; no generation
     brief instructs a model to render text.

  5. Shots assemble into a 15–30s cut with the hook placed in the first 1–3 seconds, captions burned
     in, and a selected cover frame.

Scope detail: Higgsfield official Python SDK (`higgsfield-client`), async submit + poll/webhook.
Seedream 4.5 as bulk workhorse (available through Higgsfield's own API — one integration, not two),
Nano Banana Pro for heroes and anything where text or logo must render correctly. Pillow or Satori
for overlays, ffmpeg for video overlays / audio mixing / caption burn-in, local Whisper for
transcription. Higgsfield's ~15s per-clip ceiling is why assembly exists: engagement rate peaks at
15–30s and reach at 120–180s `[E]`, so a single clip lands below both.

**Plans**: TBD

Plans:

- [ ] 03-01: TBD at `/gsd:plan-phase 3`

---

### Phase 4: Research engine

**Goal**: A weekly per-asset research digest the operator would actually read, and a deliberately broken selector that self-heals without human intervention.
**Depends on**: Phase 2 (own-performance analysis needs real published data). **Gated by SPIKE-003.**
**Requirements**: REQ-013, REQ-017
**Success Criteria** (what must be TRUE):

  1. A weekly digest per asset is produced from real collected data and is genuinely worth reading —
     specific competitor outliers, named trend signals with velocity, and own-performance movement,
     not generic prose.

  2. A deliberately broken selector triggers the LLM self-heal path, produces a working replacement,
     and records the event; a malformed-but-non-empty response also triggers heal rather than being
     ingested.

  3. The scraper worker's egress IP differs from the publisher's on a live check, its browser
     profile holds no business-account credential, and its process environment holds no publishing
     token.

  4. Outlier scores are computed as `video views ÷ that account's median views in the same window`,
     surfacing format breakthroughs rather than "big accounts get big numbers."

  5. Trend velocity is computed as trailing-48h delta against trailing-30d delta, and rising / peak /
     saturated staging is recorded in `trend_signals`.

Scope detail: TikTok Creative Center first (free, no scraping, highest-value source — trending
hashtags, sounds, creators, keyword insights, Top Ads with retention curves) `[V]`. YouTube Data API
v3 (10,000 units/day free; `search.list` costs 100). Google Trends via hand-rolled endpoints —
**pytrends is dead, archived April 2025** `[V]`. nodriver primary with Camoufox as diversity
fallback, in a separate worker process with the browser recycled every N jobs and concurrent
contexts capped at 1–2. Five-layer pattern tagging (topic cluster / viewer job / hook type /
structure / packaging) with the 5–10 examples across 2–3 creators floor before a pattern is trusted.

**Plans**: TBD

Plans:

- [ ] 04-01: TBD at `/gsd:plan-phase 4`

---

### Phase 5: Agent team and strategy cascade

**Goal**: A full cycle runs research → strategy → tactics → a populated calendar, and every strategy object contains falsifiable KPI-tied hypotheses that schema validation enforces.
**Depends on**: Phase 4
**Requirements**: REQ-007, REQ-011, REQ-012, REQ-021
**Success Criteria** (what must be TRUE):

  1. A cycle completes from research findings through CMO portfolio strategy, asset strategy,
     channel strategy and domain strategies, to a populated calendar with content items.

  2. A strategy object with only narrative and no disconfirmable, KPI-tied, time-bounded hypothesis
     fails schema validation — rejected by the schema, not by review.

  3. The generated week's calendar carries `is_exploration=true` slots within the 15–25% band, and
     the quota still holds after the bandit is driven to high confidence.

  4. Every content item has a `content_attributes` row written before publish; publishing is refused
     without one.

  5. Pairwise attribute correlation across a generated quarter stays below the defined ceiling —
     the calendar is genuinely decorrelated, not collapsed into convenience.

  6. No agent other than Growth & Analytics can write `agent_scorecards` or `post_scores`.

Scope detail: seven standing agents as programmatic `AgentDefinition` entries in versioned Python,
not loose markdown — CMO, Social Media Manager, Copywriter, Art Director, Video Producer, Growth &
Analytics, Community Manager. Ephemeral per-cycle research scouts: competitor, pattern,
trend/velocity, own-performance. Tools restricted per agent at the definition level (the Art
Director never gets the publish tool; the Community Manager gets reply tools and nothing outbound).
The CMO's output is binding constraints, not narrative. Critique is rubric-bound — each specialist
reviews the draft only against their own domain's constraints — which resists the documented
sycophancy failure mode without multi-round debate cost.

**Plans**: TBD

Plans:

- [ ] 05-01: TBD at `/gsd:plan-phase 5`

---

### Phase 6: Learning loop

**Goal**: A strategy change fires from evidence, validates on held-out data, and can be rolled back as a data operation. Then it is deliberately fed noise and shown **not** to fire.
**Depends on**: Phase 5, plus enough accumulated real post data for the windows to have closed.
**Requirements**: REQ-004, REQ-005, REQ-006, REQ-019, REQ-020, REQ-022, REQ-023, REQ-024
**Success Criteria** (what must be TRUE):

  1. A strategy change is triggered by measured KPI data, validated on a held-out set disjoint from
     the posts that motivated it, and promoted.

  2. The same system, fed pure noise at the same volume, does **not** fire a change. This negative
     result is as much the deliverable as the positive one.

  3. Rolling back the promoted change restores the prior active strategy version as a data operation
     — no re-derivation — and rollback frequency is recorded as a health metric.

  4. A day-2 TikTok post cannot reach `post_scores`; a safety pull on the same post succeeds.
  5. A thin channel's posterior sits between its own raw rate and the pooled rate, while a channel
     with strong consistent contrary evidence is not shrunk to the pool.

  6. A safety-gate failure removes a post from the reward pool entirely; a high-engagement post
     carrying a negative-signal flag does not reinforce its attributes.

  7. An injected platform step-change freezes strategy updates for that channel for the defined
     window.

Scope detail: percentile scoring with log transform and winsorization, composite objective,
Thompson sampling over content attributes as bandit arms, Bayesian hierarchical pooling across
channels and assets, playbook entries as posteriors with credible intervals and n, challenger
promotion with held-out validation, symmetric demotion, agent scorecards on input KPIs only,
rollback. Cadence pyramid per Brief §B2 Stage 7: 24–72h safety triage only; weekly tactic changes
via retrieval and structured rule files; monthly channel-level challenger promotion/demotion;
quarterly strategic changes with prompt rewriting and human sign-off. The mechanism differs by level
deliberately — only quarterly, well-validated changes touch an agent's actual instructions, because
prompt rewriting carries the highest drift risk.

**Plans**: TBD

Plans:

- [ ] 06-01: TBD at `/gsd:plan-phase 6`

---

### Phase 7: Dashboard, graduation and hardening

**Goal**: The operator can approve a post from their phone and see per-asset cost and performance without opening a terminal.
**Depends on**: Phase 6
**Requirements**: REQ-028
**Success Criteria** (what must be TRUE):

  1. A queued post is approved from a phone — Telegram inline buttons for the moment-to-moment
     decision, dashboard for bulk review — and the approval reaches the publish queue.

  2. Per-asset cost and performance are visible in the dashboard over Tailscale without a terminal.
  3. An asset driven through the graduation threshold advances its autonomy level; an injected
     safety-gate failure demotes it immediately. Criteria are read from code, unreachable by any
     agent.

  4. A backup is taken and **restored into a scratch location and verified**, not merely written.
  5. Health monitoring surfaces a stalled pipeline, a stale token, and a scraper block-rate spike.

This is the only phase where `/gsd:ui-phase` and `/gsd:ui-review` apply. Skip them everywhere else —
there is no UI before this point. Stack is FastAPI + HTMX + Jinja2: a small conventional surface an
AI agent maintains well. Streamlit's rerun model is wrong for transactional approvals; React adds an
API boundary an approve/reject queue does not need.

**Plans**: TBD

Plans:

- [ ] 07-01: TBD at `/gsd:plan-phase 7`

---

## Spikes

Run before the phase each gates. These are the three places where a wrong assumption costs weeks.
Each ends VALIDATED / INVALIDATED / PARTIAL with evidence.

| Spike | Gates | Question |
|-------|-------|----------|
| **SPIKE-001 — Higgsfield** | Phase 3 | Verified already: the official API at `platform.higgsfield.ai`, `Authorization: Key {ID}:{SECRET}` auth, the `higgsfield-client` Python SDK, async jobs with polling or webhooks `[V]`. **Not verified, needs measuring:** actual credit cost per model per second, real maximum duration per model, whether 9:16 output is clean at 1080×1920, and which subscription tier issues API keys. The brief assumes Plus (~$39–49/mo) is the floor for our volume `[M]` — validate or invalidate with real numbers. Higgsfield's per-model credit costs are the load-bearing assumption in the whole cost model. |
| **SPIKE-002 — TikTok round trip** | Phase 2 | Register the developer app, complete OAuth, publish one video via the Content Posting API in `SELF_ONLY` mode, and — most importantly — exercise refresh-token rotation **twice**. TikTok's access token expires daily and the refresh token is single-use rotating; losing it in a rotation bug is the highest-probability silent outage in the whole system. Prove the persistence is transactional. |
| **SPIKE-003 — Scraper viability** | Phase 4 | Fetch public TikTok and Instagram profile and post data via nodriver through a residential proxy. Run 100 requests with realistic pacing and measure the block rate. Compare against Camoufox on the same targets. The brief cites a benchmark putting nodriver at 28/31 (90%) against hardened targets `[E]` — confirm it holds for these two specifically, because if it does not, Phase 4's design changes. |

**If SPIKE-001 or SPIKE-003 returns INVALIDATED, stop and report before replanning.**

Note on overlap: SPIKE-002 covers roughly the front half of Phase 2's TikTok work — app registration,
OAuth, one `SELF_ONLY` publish, rotation. Phase 2 planning should treat that ground as already
broken rather than re-scoping it.

## Progress

**Execution Order:**
Phases execute in numeric order: 1 → 2 → 3 → 4 → 5 → 6 → 7

Per-phase GSD sequence: `/gsd:discuss-phase N` → `/gsd:plan-phase N` → `/gsd:execute-phase N` →
`/gsd:verify-work N` → `/gsd:code-review N` → `/gsd:ship N`. Code review runs on **every** phase,
not just when convenient — unattended systems fail in ways that do not surface until 3am.

At every phase boundary, stop and report: what works, what was verified, what could not be
verified, and what to change in the roadmap.

| Phase | Plans Complete | Status | Completed |
|-------|----------------|--------|-----------|
| 1. Foundations and ops skeleton | 6/6 | In Progress|  |
| 2. Publish path | 6/8 | In Progress|  |
| 3. Generation pipeline | 0/TBD | Not started | - |
| 4. Research engine | 0/TBD | Not started | - |
| 5. Agent team and strategy cascade | 0/TBD | Not started | - |
| 6. Learning loop | 0/TBD | Not started | - |
| 7. Dashboard, graduation and hardening | 0/TBD | Not started | - |

---
*Roadmap created: 2026-08-24. Phase structure taken verbatim from `GSD_KICKOFF.md` §4.*
