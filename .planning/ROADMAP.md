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

- [x] **Phase 1: Foundations and ops skeleton** - Repo, schema, state machine, scheduler, cost ledger, Telegram, service wrapper (completed 2026-08-25; checkbox ticked 2026-08-31 — it had been left unticked while the phase was sealed, which is what made `phase.complete 2` "advance" backwards into Phase 1)
- [x] **Phase 2: Publish path** - Instagram publishing, idempotency, disclosure, metrics (TikTok descoped to 2.1 by D-48; **Facebook UNBLOCKED 2026-09-01 by D-49** — disclosure moved into the caption and enforced at both REQ-002 points, WINDOWS #17 `fixed`. This line previously read "Facebook structurally unpublishable through the provider" and was stale for a week; corrected 2026-09-08) (completed 2026-08-31)
- [ ] **Phase 2.1: TikTok publishing and live token rotation** - OPERATOR-GATED on a TikTok developer app and a brand account. Carries what D-48 descoped from Phase 2
- [ ] **Phase 3: Generation pipeline** - Higgsfield, images, compositing, shot assembly, five QA gates, C2PA
- [ ] **Phase 4: Research engine** - Creative Center, YouTube, Trends, nodriver scrapers, identity isolation, outlier scoring
- [ ] **Phase 5: Agent team and strategy cascade** - Seven standing agents, ephemeral scouts, binding constraints, decorrelated tactics
- [ ] **Phase 6: Learning loop** - Percentile scoring, Thompson sampling, hierarchical pooling, playbook, challenger promotion, rollback
- [ ] **Phase 6.1: Attribute-scoped promotion evidence** - INSERTED 2026-09-08 to hold T-06-15's upstream half. Phase 6 closed the gate side: a challenger without a `content_attributes` predicate is refused and the holdout is filtered by the predicate when there is one. What is left is upstream — the Phase-5 cascade does not EMIT the key, so every challenger is refused today
- [ ] **Phase 7: Dashboard, graduation and hardening** - FastAPI/HTMX dashboard, autonomy graduation, health monitoring, backup verification
- [ ] **Phase 8: Sandbox — synthetic audience pre-testing** - INSERTED 2026-09-06 at operator request. Aggregate audience personas modelled from public competitor-channel data; posts pre-tested against them before publish. **Pre-filter and prior only, never a KPI (D-53)**
- [ ] **Phase 9: Multi-project selector, the Team view, and frequency override** - INSERTED 2026-09-08 at operator request. A project selector for a system about to hold more than one asset; a READ-ONLY view of the seven agents' decisions and the feedback acting on them; and per-channel posting frequency the cascade still decides but the operator can override, with the override recorded as a deviation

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

**Goal**: A hand-written post publishes to a live channel, cannot be double-published under retry, and its metrics come back three days later. Everything upstream of this is worthless until it works.

> **Goal amended by D-46 and D-48.** It read "to all three channels". Facebook turned out to be
> structurally unpublishable through the provider — no AI-disclosure field exists in its docs,
> dashboard or OpenAPI spec, so REQ-002 cannot be satisfied there at all (WINDOWS #17). TikTok
> moved to Phase 2.1. What Phase 2 actually proves is the PATH — submit → approval → guard →
> upload → provider → `publications` — end to end against a real platform, which it does for
> Instagram. The "three channels" claim is not quietly dropped: it is now Phase 2.1's for
> TikTok, and blocked on the provider for Facebook.

**Depends on**: Phase 1. **Gated by SPIKE-002.**
**Requirements**: REQ-001, REQ-002, REQ-003, REQ-016, REQ-029, REQ-032
*(REQ-015 moved to Phase 2.1 by D-48. REQ-032 stays — 02-03/02-07/02-08 carry its
non-TikTok-live parts; its live-audit half is also Phase 2.1's.)*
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

  4. ~~TikTok refresh-token rotation is exercised twice and the persisted token matches the last
     issued one; a crash injected between refresh and persist leaves a recoverable state.~~
     **DESCOPED OUT OF PHASE 2 → moved verbatim to Phase 2.1, criterion 1 (D-48, operator,
     2026-08-31).**

     > The number is retained rather than closed up, because `STATE.md`, `HANDOFF.md` and
     > `02-SECURITY.md` all refer to "criterion 4" by number; renumbering would silently
     > repoint every one of them.
     >
     > **What D-48 did and did not decide.** It moved this criterion to its own phase; it did
     > NOT declare it satisfied, and it did NOT drop REQ-015 or REQ-032. Both requirements now
     > trace to Phase 2.1 in `REQUIREMENTS.md`. The portable half is done and mock-proven
     > (`connectors/tiktok_oauth.py`, crash battery in `tests/test_outbox.py`); only the live
     > half waits, and `02-SECURITY.md` DV-1 records that T-02-09 is therefore closed on mock
     > evidence only.
     >
     > **Why it moved.** It had been blocked since 2026-08-24 on a TikTok developer app that
     > only the operator can register, and it was the sole thing keeping Phase 2 from sealing
     > while Instagram publishing had been live and reviewed for a week. Blocking a finished
     > phase on an unobtainable external dependency buys nothing; the honest move is to name
     > the remainder as its own gated phase rather than to leave Phase 2 permanently ajar or to
     > write a verification report that claims more than is true.
     >
     > This supersedes the earlier note here that D-46 "does not defer this criterion". That
     > was accurate when written — D-46 deferred the TikTok *account*, not this. D-48 defers
     > this, deliberately and separately.

  5. Metrics for the published items land in `metrics_timeseries` on schedule, and a collection gap
     raises an alert rather than passing silently.

  6. No platform client module exposes a like, follow, or outbound-comment method.

Scope detail: Instagram container→publish for image, carousel, Reel and Story. Facebook Pages feed,
photo, Reels (3-phase upload) and Stories, natively uploaded — never link posts. TikTok Content
Posting API. Idempotency via `publications.idempotency_key` and the outbox pattern (intent-to-publish
written in the same transaction as approval). Pre-flight auth check before every scheduled post.
Spec validation.

**Plans**: 7/7 plans executed (was 6/8 — 02-06 descoped to Phase 2.1 by D-48)

Plans:
**Wave 1**

- [x] 02-01-PLAN.md — Tracer: submit → approval → guard → outbox publish to one channel (fake transport), secret registry entries, crash-injection idempotency proofs (REQ-001, REQ-002)
- [x] 02-02-PLAN.md — TikTok direct-OAuth production port of SPIKE-002 (connectors/tiktok_oauth.py), mock rotation + crash-detection tests (REQ-015)

**Wave 2** *(blocked on Wave 1 completion)*

- [x] 02-03-PLAN.md — Payload builders + capability_probes migration + guard extension: disclosure structural on all three platforms, SELF_ONLY pin, link-post rejection (REQ-002, REQ-029, REQ-032)
- [x] 02-04-PLAN.md — Hand-written Zernio httpx client, full contract-grounded fake, REQ-003 AST tripwire with negative control (REQ-003, REQ-002)

**Wave 3** *(blocked on Wave 2 completion)*

- [x] 02-05-PLAN.md — Metrics collector + tiered gap detector + scheduler wiring + D-45 REQ-016 amendment (REQ-016)
- [→] ~~02-06-PLAN.md~~ — **DESCOPED to Phase 2.1 by D-48** (2026-08-31), where it is `02.1-01-PLAN.md`. Live TikTok rotation ×2, operator-gated on a developer app + OAuth consent, closing SPIKE-002 Half B (REQ-015, REQ-032). The file was MOVED, not deleted — `.planning/phases/02.1-tiktok-publishing/`.
- [x] 02-08-PLAN.md — Production wiring: payload builders into ops/submit.py (spy-pinned REQ-029/REQ-002/REQ-032 enforcement on the real path) + Supabase upload step as production default (REQ-029, REQ-002, REQ-032)

**Wave 4** *(blocked on Wave 3 completion)*

- [x] 02-07-PLAN.md — Live Zernio bring-up, first live publish to Instagram; Facebook refused-closed until disclosure observed; TikTok and the D-32 visibility probe DEFERRED per D-46 (REQ-032, REQ-002, REQ-029, REQ-001)

---

### Phase 2.1: TikTok publishing and live token rotation

**Created by D-48 (operator, 2026-08-31)** to hold what was descoped out of Phase 2. Nothing here
is new work invented at descope time — it is Phase 2's criterion 4 and plan 02-06, moved intact so
that a finished phase is not held open by an external dependency nobody on this side can supply.

**Goal**: Prove the TikTok half of the publish path against the real platform: one `SELF_ONLY`
publish, and refresh-token rotation exercised twice with a crash injected between refresh and
persist. Closes SPIKE-002 Half B.
**Depends on**: Phase 2.

> **ROUTE CHANGED 2026-09-01 (operator): TikTok publishes through ZERNIO, not through the
> direct-OAuth track.** This is D-29's `bridge` decision applied to TikTok rather than an
> exception to it, and it makes this phase substantially cheaper than written below.
>
> Publishing via the bridge means **this system never holds a TikTok refresh token**. So:
>
>   - a **TikTok developer app is NO LONGER a prerequisite for publishing.** The gate below is
>     superseded for the publishing goal. Do not chase it.
>   - **REQ-015's live two-rotation proof leaves the publishing path entirely.** It belongs to
>     the direct `api` track, which D-29 keeps as the endgame and REQ-032's audit gates. It
>     stays a real requirement — it is simply no longer what stands between us and a TikTok
>     post. `02-SECURITY.md` DV-1 (T-02-09 closed on mock evidence only) is unchanged by this
>     and stays open against the `api` track.
>   - the phase's plan `02.1-01-PLAN.md` is written for the DIRECT track and is therefore no
>     longer the plan for the publishing goal. Re-plan before executing it.
>
> **What is still needed:** a **TikTok brand account, connected to Zernio** — and confirmation
> that Zernio exposes TikTok's AI-disclosure field, which under REQ-002 is a disqualifier if
> absent. That check is not optional: Facebook already failed exactly this test (WINDOWS #17,
> no disclosure field → structurally unpublishable), and TikTok is the platform where
> non-disclosure carries a documented distribution penalty `[E]`.

**Gated by** ~~a **TikTok developer app** (client key + secret, redirect URI
`https://media-agency-ops.vercel.app/callback`), walkthrough
`.planning/spikes/002-tiktok-round-trip/CHECKLIST-human-steps.md`~~ — **superseded for
publishing by the route change above; still required if the direct `api` track is ever
pursued** — and:

  - a **TikTok brand account** to publish to (D-46 — needed before the deferred truths in
    `02-07-PLAN.md` can be restored), now additionally **connected to Zernio**

Operator-only. Do not plan around it; the phase simply waits.

**Requirements**: REQ-015, REQ-032 (live-audit half)
**Success Criteria** (what must be TRUE):

  1. TikTok refresh-token rotation is exercised twice and the persisted token matches the last
     issued one; a crash injected between refresh and persist leaves a recoverable state.

     > Moved verbatim from Phase 2 criterion 4 by D-48. This is the criterion that upgrades
     > `02-SECURITY.md`'s DV-1: T-02-09 is presently closed on MOCK evidence only, because the
     > write-ahead design has never met a real timeout, a real TikTok error shape, or clock
     > skew. Mock transports cannot exhibit those.

  2. One hand-written item publishes to TikTok, completing Phase 2 criterion 1's "all three
     channels" for the TikTok third. (Facebook's third is blocked on the provider, not here —
     WINDOWS #17.)

  3. The D-32 logged-out visibility probe records a real observation, replacing the SELF_ONLY
     pin that `publish/guard.py` currently holds closed. Until then the guard refuses, which is
     the correct fail-closed state (`02-SECURITY.md` DV-2).

Scope detail: TikTok Content Posting API via the direct-OAuth track already ported and
mock-proven in 02-02 (`connectors/tiktok_oauth.py`). The portable half is DONE; only the live
half is outstanding. Restore the deferred truths listed in `02-07-PLAN.md` as part of this phase.

**Plans**: 0/1 executed

Plans:

- [ ] 02.1-01-PLAN.md — Live TikTok rotation ×2 (operator-gated: dev app + OAuth consent) closing SPIKE-002 Half B (REQ-015, REQ-032). *Moved from `02-06-PLAN.md` by D-48; frontmatter re-homed, body unchanged.*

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

Scope detail: ~~Higgsfield official Python SDK (`higgsfield-client`)~~ — **corrected at planning
2026-09-03 per CLAUDE.md deviation 5 / SPIKE-001:** integration is the Higgsfield CLI's vendored
binary (`vendor/hf.exe`, absolute path, subprocess `--json`), never the Cloud API SDK, which
targets a billing surface the operator's subscription does not include. Async submit + poll stands.
Seedream 4.5 as bulk workhorse (available through Higgsfield's own API — one integration, not two),
Nano Banana Pro for heroes and anything where text or logo must render correctly. Pillow or Satori
for overlays, ffmpeg for video overlays / audio mixing / caption burn-in, local Whisper for
transcription. Higgsfield's ~15s per-clip ceiling is why assembly exists: engagement rate peaks at
15–30s and reach at 120–180s `[E]`, so a single clip lands below both.

**Plans**: 5/6 plans executed (03-06 partial — Tasks 1 and 2a committed; 2b and 3 operator-gated)

Plans:
**Wave 1**

- [x] 03-01-PLAN.md — Tracer: one live image through brief gate → hf.exe adapter (credential watch, cost ledger) → composite → five gates → C2PA-last → upload → variant row; package-legitimacy checkpoint; REQ-025 AST tripwire (REQ-025, REQ-009, REQ-002, REQ-018)

**Wave 2** *(blocked on Wave 1)*

- [x] 03-02-PLAN.md — Contract-grounded FakeHiggsfieldCLI from live-observed envelopes + rotating-credential crash battery (REQ-009, REQ-018)
- [x] 03-03-PLAN.md — QA gates deep: Haiku vision/aesthetic/safety with the two HANDOFF hazard artifacts, word-boundary compliance filter with DENY/REVIEW tiers, phash rolling window (REQ-018)

**Wave 3** *(blocked on Wave 2)*

- [x] 03-04-PLAN.md — Machine copy (compliance-gated, D-49 disclosure-injected), brand-kit loader + full compositing layouts, per-post Singular attribution links (REQ-025, REQ-002, D-51)
- [x] 03-05-PLAN.md — ffmpeg/ffprobe acquisition to ProgramData, shot assembly (15–30s, hook-first, burned captions, cover frame) WIRED into generate_variant's video branch with C2PA-last proven on encoded mp4, controlled-rights audio, spec gate video branch (REQ-018, REQ-026)

**Wave 4** *(blocked on Wave 3)*

- [ ] 03-06-PLAN.md — **IN PROGRESS, partial** (see `03-06-PROGRESS.md`). Generation as a resumable spend-guarded pipeline stage, submit_variant publish entry, real brand kit; criteria 1 AND 5 live — one machine-generated image post and one assembled video post publish, C2PA verified on re-downloaded bytes; surfaces the credit-rate and per-asset-cap governance questions (REQ-018, REQ-002, REQ-009)
  - [x] Task 1 — the resumable, live-balance-guarded generation stage (`fd3118f`, `5945bf3`)
  - [x] Task 2a — `submit_variant` and its four structural refusals (`e827615`)
  - [ ] Task 2b — the real brand kit. **BLOCKED on operator delivery:** `config/assets/brand/ginrummysuper/` does not exist; `load_brand_kit` raises `BrandKitIncomplete` naming `['body_font','headline_font','logo','palette']`
  - [ ] Task 3 — criteria 1 and 5 live. **NOT STARTED**, gated on Task 2b and on explicit operator approval (two irreversible posts to a live account)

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

**Plans**: 6/6 plans executed

Plans:

- [x] 04-01-PLAN.md — Package-legitimacy checkpoint + tracer: live TikTok Creative Center -> staged trend_signals -> minimal paged digest (criterion 5) — **DONE 2026-09-04.** Criterion 5 is live against real data. NOTE for every later plan: the documented `creative_radar_api` endpoint is RETIRED for anonymous callers and answers HTTP 200 with `{"code":40101,"msg":"no permission"}`; the live surface is `POST /CreativeOne/KnowledgeAPI/GetHashtagList`. The `[V]` no-login claim HOLDS — no login, browser or proxy was needed
- [x] 04-02-PLAN.md — Outlier scoring with min-n refusal, five-layer tagging, full traceable digest (criteria 1, 4) — **DONE 2026-09-04.** Criterion 4 is exact and hand-verified; criterion 1 has its structural proxy (every claim line resolves to a row AND renders that row's own entities). **NOTE for 04-03/04-04/04-05:** the outlier denominator now lives at the `(competitor_id, platform)` grain in `competitor_medians` (migration 006), and `competitors.median_views` is a display-only rollup nothing scores against — a pooled median turned a real 3x TikTok breakout into 0.25 and an ordinary YouTube post into 8.33. Ingest seams must write `captured_json.views` as a NUMBER under exactly that key and set `posted_at`, or a post is invisible to both scoring and tagging. `competitor_median_min_n` still ships null and refuses all scoring
- [x] 04-03-PLAN.md — worker_scraper process boundary, durable nodriver 3.14 patch, REQ-013 identity harness (criterion 3, non-proxy clauses; egress fail-closed)
- [x] 04-04-PLAN.md — Selector store + REQ-017 self-heal (validate-before-persist) + scrape ingest seam (criterion 2) — **DONE 2026-09-05.** Criterion 2 holds end to end in both halves: a rotated container id heals to a replacement proven WORKING by re-running it, and "malformed" is defined by a `strict=True` Pydantic model rather than a heuristic, so a display-string view count AND an HTTP-200-carrying-`{"code":40101}` refusal both heal instead of being ingested. Three controls, each mutation-verified — ledger-before-call, a grammar cage checked before execution, re-run + same-schema validation before persist. **NOTE for 04-06 and anything later:** `extract()` runs ORCHESTRATOR-side and the worker returns raw HTML — deliberate, superseding RESEARCH's Architectural Responsibility Map, so ONE extraction path is shared by first extraction and heal re-validation; do not move it into the worker. Selectors live in `selector_store` (migration 007), seeded `ON CONFLICT DO NOTHING` from `research/selectors.py::DEFAULT_SELECTORS`, so a re-seed never reverts a heal. `competitor_posts` is idempotent on `(competitor_id, url)` by UNIQUE INDEX (migration 008) — write through `research/scrape_ingest.persist_posts`. REQ-017 is recorded **PARTIAL**: the verification contract is met, but no selector has ever seen a live page (fixtures are `[M]`, gated on the same unpurchased proxy as REQ-013 clause 1), no frontier model has generated a selector, and the weekly per-target canary the requirement names is 04-06's
- [x] 04-05-PLAN.md — YouTube Data API ingestion (key-gated live) + isolated optional Google Trends (egress-gated) — **DONE 2026-09-05.** Both operator-blocked items softened to asserted skip reasons, neither to a blocker. **NOTE for 04-06 and anything later that touches the YouTube SDK:** `google-api-python-client`'s own `developerKey=` route puts the API key in the query string, from where `googleapiclient.discovery` logs it at DEBUG **on every successful call** and `HttpError` embeds it in its repr — measured, not inferred. `research/youtube.py` therefore injects `X-goog-api-key` as a request header and breaks the exception chain; do not "simplify" either back. Trends is deliberately consumer-less and its AST isolation scan has an EMPTY, NAMED allowlist — 04-06's optional hook site is added there on purpose or not at all
- [x] 04-06-PLAN.md — Research pipeline stage, weekly trigger behind flag, canary, live run with asserted skip-reason inventory — **DONE 2026-09-05.** `PIPELINES['research']` is four resumable sub-stages (`research_ingest` → `research_scrape` → `research_score` → `research_digest`; PREFIXED because `STAGE_REGISTRY` is one flat namespace and a Phase 5 `score` would silently OVERWRITE rather than raise). The live run happened: Creative Center LIVE (3 real `trend_signals` rows), YouTube and scrape DEGRADED through their production paths, and **the first live Haiku call this project has ever made** — `research/tagging.py::_default_classifier`, one bounded batch, exactly one `cost_ledger` row. **The $0.0050 this line used to quote is WITHDRAWN** — it was `TAGGING_LLM_COST_USD`, a hardcoded constant echoed back as a measurement, and a real call was later refused at $0.10, so the ledger under-recorded by at least 20x. Withdrawn from 04-06-SUMMARY.md by `7eaa594` and from here on 2026-09-05; the true cost of that run is not recoverable. The call now reports its own cost via `on_cost`. **NOTE for Phase 5/6:** a degraded source is recorded in THREE places (event, `pipeline_stages.output_json`, the rendered digest) and the digest's competitor-section header names its own skip, because a degraded run that reads like a quiet week is this phase's central failure mode; copy the pattern. **THREE THINGS REMAIN OPEN and are not closed by this plan:** criterion 3 is PARTIAL (clause 1, live egress divergence, needs an unpurchased residential proxy — the test SKIPS, it does not pass); **REQ-017 is NOT met** — the weekly canary is now built, but no selector has seen a live page and **no frontier model has ever generated one**, which is the requirement's own opening sentence; and `competitor_median_min_n` still ships `null`, so **a real weekly run today fails at the `research_score` stage** by design. The weekly trigger `trigger:research` ships DARK (cron Mon 07:00, registered only when `research_trigger_enabled` is true; absent reads as off) and should stay dark until both operator items are settled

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

  3. The generated week's calendar reserves `is_exploration=true` slots at or above the operator's
     `exploration_floor`, which must itself sit in the 15–25% band, and the quota still holds after
     the bandit is driven to high confidence. **Amended 2026-09-06** — this previously read "carries
     slots within the 15–25% band", which is arithmetically unsatisfiable: at 1, 2, 3 and 7 slots no
     integer count lands inside [0.15, 0.25] at all, and at 6 slots the only in-band count is 16.7%,
     *below* a 0.20 floor — so meeting the old wording literally would have starved the very quota
     REQ-012 exists to protect. The band therefore bounds the operator's floor INPUT; the resulting
     share is recorded per week on `strategy.calendar_built` and flagged when it exceeds the top.
     Because the agent team chooses `posts_per_week`, the volumes at which the share does land in
     band are actionable guidance rather than a veto on cadence — `minimum_slots_for_in_band_share()`
     computes them (8 at floor 0.15, 12 at 0.20; at 0.25 only multiples of 4).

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

**Plans**: 5/5 plans executed

Plans:

- [x] 05-01-PLAN.md — REQ-011 schema gate + seven-agent roster + live cascade tracer (seeded findings → CMO → SMM → tactic → calendar with attributes)
- [x] 05-02-PLAN.md — construction-time exploration quota that survives a confident bandit + Cramér's V audit with fail-closed null ceiling — **DONE 2026-09-06.** Criterion 3 is now a construction-ORDER property, not a sampling policy: `allocate_exploration_slots` is bound before the bandit callable is ever evaluated, proven by a call-order-recording stub and by a **pure-reorder mutation** — the same count, computed after the bandit — which went red on the order assertion while every numeric assertion stayed green. The bandit seam is deliberately narrow: it decides which of the week's ALREADY-DESIGNED combinations occupies an exploration slot, so its influence is a permutation and no amount of Phase 6 learning can move a contingency table. 05-01's correlated round-robin is gone, replaced by a pairwise-balanced greedy design on a 13-week cycle; measured worst pair over an aligned quarter **0.027–0.072** Cramér's V (0.775 over ONE week, asserted in both directions so the quarter-scope caveat cannot go stale). **`pairwise_correlation_ceiling` ships NULL** — criterion 5's "defined ceiling" is defined nowhere in this project, re-verified against REQ-021, this roadmap and `invariants.yaml`, so the audit refuses with `CorrelationCeilingNotConfigured(InvariantNotSet)` and 0.3 lives only in the invariants comment as `[ASSUMED]` A1 and as an explicit test argument, policed by an AST scan. **FINDING:** a 13-week window that STRADDLES a cycle boundary measures 0.244 at four posts/week against 0.072 aligned — under 0.3, but mostly by luck; `design_cycle_window` was added so a caller can align, and a rolling-window fix was built, measured at 0.66, and rejected. **MUTATION SURVIVOR:** the plan's mis-keyed-tally mutation left both tests it was predicted to kill green — Cramér's V is invariant under EVERY injective re-indexing, so a mis-key that resolves is a permutation and only the ones that crash are visible to the statistic; closed by three new tests asserting on the counts matrix. Suite 2,397 non-slow from a 2,267 baseline, $0.00 spent. **NOT IN FORCE:** both `exploration_floor` and `pairwise_correlation_ceiling` are null and both refuse their paths until an operator writes a number
- [x] 05-03-PLAN.md — REQ-007 scorecard single-writer (AST-scanned, self-grading refused) + attributes-before-publish refusal at the D-41 seam — **DONE 2026-09-06.** Criterion 6's two clauses are enforced by two DIFFERENT mechanisms and were mutated against each other **in both directions**: disabling the row-keyed `SelfAssessmentRefused` turned 3 tests red and left the single-writer scan green; planting a second writer in `learning/__init__.py` turned exactly 1 test red and left all 36 refusal tests green. The refusal keys on the ROW's `agent_role`, never the caller, because **when Growth grades Growth the caller IS the legitimate one** — a caller-identity check answers YES on exactly the call that must be refused; the test drives `scored_by=growth_analytics` so only the row check can refuse. Database grants were ruled out by a fact, not a preference: `db/client.py`'s pooled connection is the Supabase service role carrying `BYPASSRLS`, so RLS is never evaluated at all. The scan needs **two** rules — Rule W over non-prose literals, and Rule D refusing composed SQL near either table, because `"INSERT INTO " + table` puts the verb and the table in different AST nodes; both proven with teeth over synthetic modules, and Phase 6's readers stay legal. Criterion 4's refusal is a sibling in the D-41 `PublishRefused` family, called from ONE place both `ops/submit.py` paths reach, and **the wiring itself is mutation-proven**: deleting the call left all 21 unit tests green and turned 5 red (seam, order, `submit_variant`, one-call-site scan). **BREAKING for the operator:** `python -m ops.submit` now requires `--attr NAME=VALUE` for all six categorical columns — `run_submit` creates the item it publishes, and the guard may not infer the row, because an inferred attribute is indistinguishable in the table from one chosen before the outcome was known. Suite 2,462 non-slow from a 2,397 baseline, **$0.00** spent
- [x] 05-04-PLAN.md — five-critic rubric-bound critique, Community Manager (reply tools only), full resumable cascade, dark monthly trigger
- [x] 05-05-PLAN.md — phase gate: seeded mechanism cycle + degraded-live cycle with measured cost and null-key inventory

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

**Plans**: 5/5 plans executed (4 waves; every proof against constructed rows — production has zero KPI observations, and all new governance numbers ship as null fail-closed keys)

Plans:

- [x] 06-01-PLAN.md — Tracer: migration 014 (REQ-006 NOT NULL + provenance + strategy_freezes), eight fail-closed governance keys, maturation gate + percentile/log/winsorize scoring spine, typed PlaybookEntry, learning pipeline registered dark — **DONE 2026-09-07.** Criterion 4 is closed at the mechanism level: a day-2 TikTok post provably cannot reach `post_scores` (the refusal fires before any read or write) and its safety pull succeeds on the same row. **EVERY PROOF RAN AGAINST CONSTRUCTED ROWS — production has zero KPI observations** (`metrics_timeseries` 0, `post_scores` 0, `posteriors` 0, `playbook` 0), and every fixture, helper and stage output says so in its own words. **The REQ-006 decision that goes beyond the precedent:** `learning/playbook.py` and `learning/posteriors.py` are single ACCESSORS, not single writers — an AST Rule R forbids a STATISTICAL READ of either table outside them, because REQ-007's "reading is legal everywhere" restricts only WHO WRITES while REQ-006 restricts HOW A BELIEF MAY BE READ, and a later `SELECT posterior_prob` + `if row.posterior_prob:` would misread a legitimate `0.0` — a real, strongly-held belief that an attribute does NOT work — as "no belief at all". Rule R's LIMIT is pinned by its own test (`SELECT count(*)` and `SELECT id` do not fire), and the whole argument lives in the scan's docstring so the next reader meets it before "simplifying". **Three plan-check findings are now mechanical:** `sync_stalled` appears in NO exclusion set — the scorer imports `COLLECTION_ENDING_STATES` and a test asserts IDENTITY, not equality; an `unreadable` row that already holds a matured series IS scored, because `_mark_unreadable` fires on a 404 regardless of prior readings; and `metrics_state IS NOT NULL` is banned as a predicate (that is `terminal_reported`, true for every state). **Migration 014 proves its own FILE** by three-way agreement between the file's declared vocabulary, the live CHECK and the module constants — `apply_pending` never re-runs an applied file — and is proven to apply after pending 012/013 in ONE call against a scratch schema built to 011. **Seven mutations, seven caught, zero survivors**, including `sync_stalled` added to the exclusion set (deferral tests red, both `unreadable` tests green — the two states are provably distinguishable) and a planted `SELECT posterior_prob` named by file and line. Suite 2,939 non-slow from a 2,799 baseline, **$0.00** spent. **NOT IN FORCE:** six new null keys refuse today, `competitor_prior_weight` most sharply — no competitor-seeded prior can be written at all. **FOR THE OPERATOR:** `SUCCESS_PERCENTILE = 0.5` (above the channel's own trailing median) is Claude's discretion, flagged for review
- [x] 06-02-PLAN.md — REQ-005 variance-derived evidence threshold (CI-half-width, no constant to launder) + REQ-019 total-exclusion guardrails + REQ-020 breakout/tiers/reach-based ER
- [x] 06-03-PLAN.md — REQ-022 hierarchical shrinkage at the requirement's own n=12 + provenance-honest competitor-prior seeding + the deterministic confidence bandit wired into run_calendar — **DONE 2026-09-07.** Criterion 5's MECHANISM half is closed against **CONSTRUCTED rows** (`posteriors` is empty in production, re-verified) at REQUIREMENTS.md's own n=12 example. **Clause two is the whole test:** a shrinkage that always pulled toward the pool would satisfy clause one and destroy the requirement, so the strong channel is asserted on the EXACT displacement `(1-w)*|raw-pool|` rather than on a chosen tolerance, and a third test runs both channels at the SAME raw rate against the SAME pool so `n` is the only thing that can differ. The formula is pinned at three points — `w=0` at n=0, `w=0.5` at n=k, monotone in n — and the midpoint alone would not have sufficed: mutation (a), the inverted weight `k/(n+k)`, left that one test GREEN while killing nine others. **The bandit is NOT Thompson sampling**, per 06-RESEARCH A5: the seam's contract is a stable confidence RANKING, and a draw from a thin posterior can read as more confident than a mature arm's draw that week. It returns the MINIMUM own-`n_obs` across a combination's constituents — Claude's discretion, **flagged for operator review** — reads `n_obs` and never `alpha`/`beta`, so a combination whose every attribute is competitor-seeded scores 0.0, and never raises on a missing belief because the empty table is the normal case. **MUTATION SURVIVOR, and it is the finding of this plan:** the count-identity proof of REQ-012 against the real bandit (exploration slots, item count and slot INDICES byte-identical at five slot counts) SURVIVED a mutation that consulted the bandit before fixing the quota — the numeric result of a reordering is the same numbers. Closed with a new direct test that wraps the PRODUCTION `ConfidenceBandit` in Phase 5's call-order recorder; re-running the mutation turns it red at 4, 10 and 21 slots. **`strategy/allocator.py` was not modified.** Second finding: an all-zero bandit does not leave the week alone — the identity ranking still moves design positions 0..N-1 into the exploration slots, so today's empty table permutes every week, and only the new ranked-vs-declined record in `output_json` plus `strategy.calendar_bandit_declined` can say the permutation meant nothing (T-06-13). The single-ACCESSOR scan's rule D fired on the full run when `strategy_stage.py` imported the bandit, arming it against a long-standing f-string; **fixed at the SQL, not at the scan** — no exclusion, no rule narrowed. Suite **3,052** non-slow from a 3,011 baseline, **$0.00** spent. **NOT IN FORCE:** `pooling_shrinkage_k` is null and every pooled rate in the repo was computed from an explicitly-supplied k, with a test that goes red the day an operator sets it. **DEFERRED as refusals, not omissions:** criterion 5's LIVE half (needs two channels of matured volume AND a channel key `posteriors` does not have), and the competitor-pattern adapter (blocked on the unpurchased proxy, null `competitor_median_min_n`, null `competitor_prior_weight`)
- [x] 06-04-PLAN.md — REQ-023 promote/demote/rollback (one threshold symbol, held-out decides, rollback as pure data op) + REQ-024 step-change detection and freeze
- [x] 06-05-PLAN.md — Phase gate: seeded signal promotes-and-rolls-back, pure noise stays silent across seeds, agent scorecards on input KPIs, dark scheduler trigger, executable refusal inventory — **DONE 2026-09-07.** **Criterion 2 is the criterion this phase closes most completely, and it is closed the only way a negative result can be:** the positive and negative legs share ONE builder and differ in ONE ARGUMENT, asserted field by field over a PURE plan function, and mutation (i) — removing both halves of the evidence gate — made **pure noise promote on all three named seeds**, so the refusals are the gate refusing rather than a fixture that could never have promoted. Noise fired 0 changes at 4-5 successes of 10; the signal leg fired at 10 of 10, posterior 0.9167, half-width 0.1169 against a 0.15 target. Criteria 1 and 3 close at MECHANISM level in one auditable run: a constructed effect drives `create_run`/`resume_run` through all four stages, clears both halves of the gate on a set disjoint BY TIME (`_temporal_split` cuts at the challenger's own `created_at` against each score's `matured_at`, because a random 70/30 partition satisfies the WORD 'disjoint' while letting the same month sit on both sides), supersedes its incumbent, and is rolled back. **MUTATION SURVIVOR, predicted before it was run and it is the finding of the plan:** `run_stepcheck` makes ONE `detect_step_changes` call per PLATFORM across EVERY asset, and that batching is the entire reason REQ-024's cross-asset clause can fire — `_classify` compares whatever one run was handed. Replacing it with a per-channel loop left **13 of 14 tests GREEN**, including the freeze test (which asserts `classification == 'channel'` on a single-asset break and is satisfied by exactly what the mutation produces) and 06-04's unit tests of `_classify` (which hand it a list and never ask who built it). Closed with a new two-asset test. **A CONTROL CAUGHT THE PLAN:** 06-02's single-caller scan on `get_evidence_precision` went red on the full-suite run — the first draft read it in the stage inside a `try/except`, the exact shape that scan's docstring names. Fixed at the CODE: `resolve_promotion_governance` now reads NOTHING and returns `(None, None)`, so the stage has zero readers where it had two. **A SECOND FINDING, about the system rather than the test:** the holdout must be a MINORITY of its own comparator pool or the channel's own median moves inside it — measured across 4 layouts x 3 seeds x 2 lifts, and **doubling the effect did not fix it**, because the failure is ordinal and a monotone transform cannot move a rank. Generalised: a channel that changes its whole strategy at once cannot detect the change from its own percentiles. Nine mutations run, eight caught. Suite **3,187** non-slow from a 3,113 baseline, **$0.00** spent — no model call exists anywhere in the learning pipeline and an import-graph scan over all nine modules asserts it. **SHIPS DARK behind TEN operator decisions**, executable at `tests/test_learning_cycle.py::PHASE_6_REFUSALS`: eight null governance keys (`evidence_thresholds` ships `{}` rather than null, so a null-value scan cannot see it) plus `learning_trigger_enabled` and `strategy_trigger_enabled`, both false. **DEFERRED, not claimed:** criterion 1's full sentence needs `post_scores` rows that do not exist; criterion 5's live half needs a SCHEMA CHANGE as well as data (`posteriors` has no channel key); criterion 6's negative signal has no source in any connector this system has, and a proposed second source — Meta's Graph API negative feedback — was verified FALSE against primary docs and withdrawn; REQ-024's cross-asset clause needs a second real asset, which is a business decision. **OPEN CONSEQUENCES:** nothing releases a freeze, a second break inside a live window does not extend it, and `_comparator_values` is O(n^2) in round trips — a 78-post channel measured at 517 seconds to score

---

### Phase 6.1: Attribute-scoped promotion evidence

**INSERTED 2026-09-08**, from 06-SECURITY's blocking threat T-06-15. Not new scope invented at
disposition time — it is the half of that threat which cannot be closed inside Phase 6, moved out
intact so a finished phase is not held open by another phase's contract.

**THE DISPOSITION, AND WHY IT IS NOT "ACCEPTED RISK".** The audit offered two options: convert
T-06-15 to a documented accepted risk with a named follow-on, or leave it blocking. Neither was
taken as written, because a documentary accepted risk here would have armed itself on the
operator's next obvious action. Every Phase 6 governance key is null, so promotion refuses today
for reasons that have nothing to do with this threat — and `06-SECURITY` DV-8 already states that
*the day an operator writes those numbers is the day the register goes live*. There would have been
nothing between writing a threshold and a promotion decided on channel-wide evidence with a clean
audit trail.

So the gate side was closed in code instead, on 2026-09-08:

  - `learning_stage._attribute_predicate` reads a `content_attributes` predicate off the
    challenger's own `constraints_json`, validated against `strategy.correlation.
    CATEGORICAL_COLUMNS`, and **refuses by name when there is none.** There is no permissive
    default: "no predicate" and "every post on the channel" select the same rows, and those rows
    were the defect.

  - `_temporal_split` puts the predicate in the `WHERE` clause for the **holdout** — so the verdict
    `attribute="strategy"` now describes rows a filter selected. The **motivating** side stays
    unfiltered on purpose: it exists to be excluded, and a broader exclusion set is the safer one.

**SCOPE WIDENED 2026-09-08, BY OPERATOR DECISION, ON A FALSE PREMISE FOUND IN RESEARCH.** The
`Depends on` line below originally read *"Phase 5 (the cascade that populates it)"*, which implied
Phase 5 already produces challengers that merely need a new field. **It does not produce
challengers at all.** `06.1-RESEARCH.md` established by full-repo grep that **no code outside test
fixtures ever writes `strategies.status = 'challenger'`** — `strategy/cascade.py::activate_strategy`
explicitly *refuses* to, with a comment calling it *"Phase 6's policy… nobody has written."* A draft
that finds an incumbent already active stays `draft` forever.

So criteria 1 and 2 were never one gap; they are two. Adding the predicate alone would leave
promotion exactly as unreachable as it is today — the reason merely changing from *"no predicate"*
to *"no challenger exists"*. The operator was given the three-way choice (predicate only with
criterion 2 descoped / predicate now and the transition as a 6.2 / both here) and **chose both
here**, because that is the only scoping under which this phase's own Goal is actually achieved.

**Goal**: The cascade emits what the gate requires **and can produce a challenger to emit it for**,
so promotion can run on evidence about the attributes a challenger actually claims.
**Depends on**: Phase 6 (the gate that consumes it). **NOT** Phase 5 in the sense originally
written — Phase 5 supplies the cascade this phase extends, but the draft→challenger transition it
was assumed to provide does not exist and is built HERE.
**Requirements**: REQ-011 (Pydantic validation, **not** DDL — `constraints_json` is unconstrained
JSONB and no migration is needed), REQ-005, REQ-023.

**Success Criteria** (what must be TRUE):

  1. A strategy produced by the real CMO/SMM cascade carries a `content_attributes` predicate in
     `constraints_json`, validated by schema rather than by review, and a strategy without one
     fails validation at the cascade rather than at the promotion gate.

  2. **The draft→challenger transition exists and has a stated policy.** A draft that finds an
     incumbent active becomes a `challenger` by a rule written down here, rather than staying
     `draft` forever. `activate_strategy`'s current refusal is replaced by that rule, not bypassed.

  3. A challenger promoted end to end was judged on a holdout selected BY its own predicate, and a
     test proves the predicate can exclude — an incumbent-attribute predicate selects none of it.

  4. Every challenger that predates the schema change has a recorded disposition. A strategy with
     no predicate is refused, not defaulted, and the refusal is visible in `output_json`.
     **Note:** production holds zero `strategies` rows, so this may already be satisfied by Phase
     6's shipped refusal — confirm against production rather than assuming, and record which.

**WHAT THIS PHASE CANNOT CLOSE, AND SHOULD NOT CLAIM TO.** The held-out posts were made under the
INCUMBENT. A challenger is by definition not active, so nothing was ever published under it; what
the predicate selects is the REQ-012 exploration-slot posts carrying the challenger's attribute
combination, published while the incumbent ran. The evidence is therefore about the ATTRIBUTES, not
about the strategy's execution, and no split can change that — it needs the challenger to have run.
The honest reading of a promotion is "these attributes performed", and the artefacts should say so.

**Plans**: TBD

Plans:

- [ ] 06.1-01: TBD at `/gsd:plan-phase 6.1`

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

**Plans**: 6/6 plans executed

Plans:

- [x] 07-01-PLAN.md — Tracer: dashboard boots as its own FastAPI/uvicorn process, renders one real
  queue row, bulk-approve reaches the unmodified publish/orchestrator.py chokepoint; CSRF gate and
  Tailscale-only bind proven from the start (Wave 1)

- [x] 07-02-PLAN.md — REQ-028 graduation state machine (migration, rolling-window promotion,
  immediate channel-scoped demotion, REQ-008-reused unreachable-by-any-agent thresholds) + dashboard
  Autonomy view (Wave 2)

- [x] 07-03-PLAN.md — Parameterize ops/install_service.ps1 for a second NSSM service (authoring
  only, per D-56; installation is an operator action) (Wave 2)

- [x] 07-04-PLAN.md — Backup restore-and-verify into an isolated scratch schema, content-verified
  per D-60 (Wave 2)

- [x] 07-05-PLAN.md — Health checks: stale token, real scraper block-rate signal (D-59),
  orchestrator build-identity (D-56) (Wave 2)

- [x] 07-06-PLAN.md — Cost & Performance, Health, and Backups dashboard views; composed home page;
  full UI-SPEC token sheet, vendored htmx + icon sprite, accessibility pass (Wave 3)

---

### Phase 8: Sandbox — synthetic audience pre-testing

**INSERTED 2026-09-06**, operator request. Not in Brief §B — this is new scope, recorded as such.

**Goal**: Posts are pre-tested against a synthetic audience before publish, and the sandbox's own
predictive validity is *measured* rather than assumed.
**Depends on**: Phase 3 (generation produces the artifacts under test). Buildable before Phase 6,
because unlike the learning loop it needs no accumulated real KPI data to be useful.
**Requirements**: REQ-033 (new — written 2026-09-08, see REQUIREMENTS.md), plus REQ-005, REQ-006,
REQ-007 (all three constraining), REQ-009, REQ-013, REQ-018.

**D-53 — the two decisions that define this phase, operator 2026-09-06:**

1. **Pre-filter and prior, NEVER a KPI.** The sandbox may reject content, rank it for diversity, and
   propose attribute combinations worth exploring. It may **not** promote content, score it, or fire
   a strategy change. REQ-007 is the reason and it is not negotiable here: a score the system
   generates, about content the system generated, judged by an audience the system invented, is
   self-assessment however it is dressed. The specific failure it prevents is a system that learns to
   please its own simulation — a target that is measurable, improvable, and entirely fictional.

2. **Public aggregate personas only.** Demographics, stated interests and engagement patterns
   observable in aggregate on public competitor channels. **No identifiable individuals** are scraped,
   stored or modelled. This is a GDPR decision for Medialogix Ltd (Malta), taken deliberately: profile
   scraping would be personal-data processing and sits far beyond the public-post-metrics scraping
   REQ-013 was scoped around.

3. **The audience is tunable; the verdict is not.** Persona count and attributes are deliberately
   dynamic — the operator's intent is a *better instrument*, not a better grade. So the constraint is
   this: **persona parameters may only be adjusted against CALIBRATION ERROR versus real published-post
   KPIs, never against sandbox scores themselves.**

   The failure this forecloses is specific and would otherwise be invisible. Tune personas → posts
   score better → conclude the personas got "more realistic" → repeat, and the system has quietly
   optimised itself an audience that likes whatever it already makes. Every step looks like
   improvement. It is Goodhart's law with the instrument inside the loop, and it is REQ-007's
   self-grading failure one level up — which is why intent cannot be the control.

   Three consequences follow, and they are what make it structural rather than aspirational:

   - **A persona change is legitimate only if it reduces prediction error against real outcomes.** A
     change that raises sandbox scores while leaving calibration flat or worse must be REJECTED, and
     the rejection recorded — a tuning run that improved nothing is itself a finding about the sandbox.

   - **Until real KPIs exist, personas cannot be tuned at all.** Fail-closed, like every other
     governance value here. There is no calibration signal, so there is no legitimate basis for a
     change, so the system refuses to make one.

   - **Every persona version records the calibration set it was fit against**, so a later reader can
     ask what evidence moved it. A persona generation with no calibration provenance is not a tuned
     persona; it is an untested guess wearing a version number.

   This ordering falls out of the constraint rather than being imposed on it: the **static-persona
   pre-filter is buildable now**, and the **tuning half is gated behind the same real-KPI threshold as
   Phase 6**. The sandbox can be useful long before it is allowed to change itself.

**Success Criteria** (what must be TRUE):

  1. Personas are built from public aggregate data only, and a test proves no identifiable individual
     attribute can enter a persona record — enforced structurally, not by convention.

  2. The sandbox can return a REJECTING VERDICT and can RANK a set, and there is no code path by
     which its output reaches `post_scores`, `posteriors`, `playbook` or a strategy activation.
     Asserted the way REQ-007's writer chokepoint is: an AST scan with a derived scope, plus a
     planted violation.

     > **AMENDED 2026-09-08 by D-61 (operator).** This clause originally read *"The sandbox can
     > REJECT a post"*. Under D-61 the sandbox is **advisory and never blocks a publish** — it
     > produces a `reject` verdict that is persisted and surfaced on the approval queue, but the
     > operator decides. So "can reject" now means "can return a rejecting verdict", NOT "can
     > prevent a publish". That is a genuine narrowing and it is recorded here rather than absorbed
     > silently, so verification judges the amended reading rather than scoring the original text.
     >
     > **Rationale:** the phase's own caveat says LLM-simulated audience response is `[M]` at best,
     > and criterion 5 requires reporting predictive validity as UNKNOWN until real KPIs exist.
     > Giving an unvalidated signal veto power over a live brand page would make its errors
     > invisible — you never see the posts it killed.
     >
     > **The second half of this criterion is UNCHANGED and is the harder half:** no code path from
     > sandbox output to `post_scores` / `posteriors` / `playbook` / strategy activation. D-61
     > weakens the sandbox's authority; it does not weaken REQ-007's containment. Calibration is
     > also unaffected — criterion 3's verdicts are written before publish whether or not they
     > block, so correlation data accumulates from day one either way.

  3. Every sandbox verdict is persisted with the post it judged, so that when real KPIs exist the two
     can be correlated. **The sandbox writes its prediction before the post is published**, or the
     correlation is worthless.

  4. Sandbox-derived signal is structurally distinguishable from measured evidence everywhere it
     appears — provenance is a column, not a comment. A playbook entry can never conflate a synthetic
     prior with an observed posterior, and REQ-005's threshold gates on own-observation count only.

  5. With no real KPI data, the sandbox's predictive validity is reported as UNKNOWN rather than
     assumed — and the report is what a later phase updates, not replaces.

  6. A persona-parameter change driven by sandbox scores is REFUSED; one driven by measured
     calibration error against real published-post KPIs is permitted and records the calibration set
     it was fit against. With no real KPIs present, every tuning attempt refuses. Proven the way the
     other anti-gaming controls in this project are proven: mutate the guard and watch a named test
     go red, not by asserting the intent.

Scope detail: personas as typed records in versioned Python, generated by bounded calls per
CLAUDE.md's cost rule — this runs per post, so it is stages 3–5 territory and must never be
open-ended deliberation. Model assignment follows the existing rule: classification and simulated
response are Haiku. The sandbox is a **stage that can refuse**, following the fail-closed idiom used
by the spend guard, the egress harness and the brand-kit loader.

**The honest caveat, recorded at the top of the phase rather than discovered in it**: LLM-simulated
audience response is `[M]` at best as a predictor of real engagement. Simulated respondents are known
to exhibit low variance, reproduce training-data stereotypes, and shift with prompt framing. This
phase is built so that claim can be *tested* — criterion 3 exists for exactly that — and so that the
system loses nothing if the answer turns out to be no.

**Plans**: 5/5 plans executed, 3 waves

Plans:

- [x] 08-01-PLAN.md — Tracer: one persona/one variant wired end-to-end into generate_variant, plus
  criterion 2's containment AST scan (both directions, both non-vacuity floors) (Wave 1)

- [x] 08-02-PLAN.md — Prerequisite: a typed, maturation-aware single-ACCESSOR reader for
  `post_scores`, so the calibration job has something legal to read (Wave 1)

- [x] 08-03-PLAN.md — Full 15-20-persona construction from fixture aggregate data (D-62), the
  criterion-1 GDPR type-shape proof, and migration 018's provenance three-way-agreement test
  (Wave 2)

- [x] 08-04-PLAN.md — The calibration gate: construction-token `CalibrationEvidence`, two new
  fail-closed governance keys, mutation-tested anti-gaming proof (criterion 6), and the
  predictive-validity-UNKNOWN report (criterion 5) (Wave 2)

- [x] 08-05-PLAN.md — Full N-persona loop with REJECT/RANK aggregation and the `SANDBOX_KEY`
  companion verdict, read-only approval-queue surfacing (D-61), and the real per-post cost
  measurement (D-62) (Wave 3)

---

## Spikes

Run before the phase each gates. These are the three places where a wrong assumption costs weeks.
Each ends VALIDATED / INVALIDATED / PARTIAL with evidence.

| Spike | Gates | Question |
|-------|-------|----------|
| **SPIKE-001 — Higgsfield** | Phase 3 | **CONFIRMED 2026-09-01 — the brief's Plus-tier floor HOLDS.** Plus is €47/mo annual for 1,200 credits/mo, inside the assumed ~$39–49. Per-model credit costs turned out to be PUBLISHED rather than needing measurement — read in-browser from `higgsfield.ai/pricing`, which serves `WebFetch` only a JS shell. Kling 3.0 1080p = 8 credits/5s; Nano Banana Pro = 2 credits/image; a daily video+image cadence ≈ 300 credits/mo, 25% of Plus. **We do NOT use the Cloud API** — the operator drives Higgsfield Studio via MCP/CLI on a consumer package, so the brief aimed at the right product and my earlier "wrong product" finding is withdrawn. **CATCH:** "unlimited" models are explicitly unavailable on MCP/CLI, so automation always draws fixed credits. **OPEN BLOCKER before Phase 3 plans around this:** `higgsfield auth login` is an interactive browser sign-in, and this runs unattended as LocalSystem under REQ-010 — credential durability is unknown and is REQ-015's problem in a new costume. Detail: `.planning/spikes/001-higgsfield-economics/README.md`. *Superseded desk-research note follows:* **PARTIAL — desk research done 2026-08-31.** Confirmed `[V]` against docs.higgsfield.ai: `Authorization: Key {ID}:{SECRET}` auth, the `higgsfield-client` Python SDK, async jobs. ~~the official API at `platform.higgsfield.ai`~~ — **CORRECTED: the base URL is `api.higgsfield.ai` and credentials are issued from `cloud.higgsfield.ai`, a SEPARATE Cloud product, not the consumer subscription this row assumed.** That was a `[V]`-tagged claim that no longer matched its primary source, which is the most dangerous kind of stale fact — flagged rather than quietly patched. **Still needs measuring:** credit cost per model per second, real max duration per model, whether 9:16 is clean at 1080×1920, and — reframed — whether Cloud API access is a subscription at all or is billed separately from the consumer plan. The brief's Plus (~$39–49/mo) floor `[M]` is now aimed at what looks like the wrong product; do not carry it into a plan. Every per-model credit figure reachable without an account is third-party or vendor marketing `[F]` and is deliberately recorded nowhere. Higgsfield's per-model credit costs remain the load-bearing assumption in the whole cost model. |
| **SPIKE-002 — TikTok round trip** | Phase 2 | Register the developer app, complete OAuth, publish one video via the Content Posting API in `SELF_ONLY` mode, and — most importantly — exercise refresh-token rotation **twice**. TikTok's access token expires daily and the refresh token is single-use rotating; losing it in a rotation bug is the highest-probability silent outage in the whole system. Prove the persistence is transactional. |
| **SPIKE-003 — Scraper viability** | Phase 4 | Fetch public TikTok and Instagram profile and post data via nodriver through a residential proxy. Run 100 requests with realistic pacing and measure the block rate. Compare against Camoufox on the same targets. The brief cites a benchmark putting nodriver at 28/31 (90%) against hardened targets `[E]` — confirm it holds for these two specifically, because if it does not, Phase 4's design changes. |

**If SPIKE-001 or SPIKE-003 returns INVALIDATED, stop and report before replanning.**

Note on overlap: SPIKE-002 covers roughly the front half of Phase 2's TikTok work — app registration,
OAuth, one `SELF_ONLY` publish, rotation. Phase 2 planning should treat that ground as already
broken rather than re-scoping it.

## Progress

**Execution Order:**
Phases execute in numeric order: 1 → 2 → 3 → 4 → 5 → 6 → 6.1 → 7

Per-phase GSD sequence: `/gsd:discuss-phase N` → `/gsd:plan-phase N` → `/gsd:execute-phase N` →
`/gsd:verify-work N` → `/gsd:code-review N` → `/gsd:ship N`. Code review runs on **every** phase,
not just when convenient — unattended systems fail in ways that do not surface until 3am.

At every phase boundary, stop and report: what works, what was verified, what could not be
verified, and what to change in the roadmap.

| Phase | Plans Complete | Status | Completed |
|-------|----------------|--------|-----------|
| 1. Foundations and ops skeleton | 6/6 | Complete    | 2026-08-25 |
| 2. Publish path | 7/7 | Complete    | 2026-08-31 |
| 3. Generation pipeline | 5/6 | In Progress|  |
| 4. Research engine | 5/6 | In Progress | Criterion 2 is **MET** (04-04) — a deliberately broken selector heals to a replacement proven working by re-running it, and a malformed-but-non-empty extraction (including the HTTP-200-with-refusal-body shape) heals rather than being ingested; three controls each mutation-verified. REQ-017 itself stays **PARTIAL**: no selector has seen a live page, no frontier model has generated one, and the weekly canary is 04-06's. Criterion 3 is **PARTIAL, 2 of 3 clauses** (04-03) — the egress clause needs a residential proxy purchase and refuses fail-closed until then; it is not counted as met. 04-05 adds a SECOND fail-closed egress refusal (Google Trends) rather than a second proof, and its YouTube live path is **UNVERIFIED** pending an operator-created `youtube_api_key`; both skip with asserted reasons |
| 5. Agent team and strategy cascade | 5/5 | In Progress|  |
| 6. Learning loop | 5/5 | In Progress|  |
| 7. Dashboard, graduation and hardening | 6/6 | In Progress|  |

---

### Phase 9: Multi-project selector, the Team view, and frequency override

**INSERTED 2026-09-08**, operator request. Not in Brief §B and not in `GSD_KICKOFF.md` §4 — new
scope, recorded as such.

**Goal**: The operator can work in a system that holds more than one project, see what the seven
agents actually decided and what feedback moved them, and override a channel's posting frequency
without silently taking that decision away from the cascade.

**Depends on**: Phase 7 (the dashboard this extends), Phase 5 (the cascade and the critique
machinery the Team view reads), Phase 6 (`agent_scorecards`, which Growth & Analytics alone writes).
**Requirements**: REQ-007 (constraining), REQ-008, REQ-028, plus a provenance requirement for
operator overrides — see the open question below.

**D-63 — the three decisions that define this phase, operator 2026-09-08:**

1. **The Team view is READ-ONLY.** It shows each agent's decisions, its scorecard, and the critique
   it received. **It writes nothing.** REQ-007 makes Growth & Analytics the single writer of agent
   assessments through `learning/scorecards.py`; a dashboard that could write there would put a
   second writer behind the very chokepoint whose scan was just found to have a Python-shaped blind
   spot (`WINDOWS`, REQ-007 entry). The view must also show Growth's own exclusion from its rollup
   (`AgentKPIRollup.unassessable`) rather than quietly omitting the row — an oversight mechanism
   that cannot assess itself is a fact the operator should see, not a gap in a table.

2. **Frequency stays a CASCADE decision; the operator may override per channel, and the override is
   recorded as an explicit DEVIATION.** `posts_per_week` is produced by the CMO/SMM cascade and read
   by `run_calendar` as `slots` (`strategy_stage.py:882-902`). The operator was offered three
   models — bounds-only, operator-sets-exactly, and override-with-deviation — and chose the third,
   which keeps the agent decision intact and visible while allowing intervention.

   **The named cost, which this phase must design AGAINST rather than accept:** two sources of truth
   for one number, and **a stale override outliving the reason it was set**. So an override is not
   just a value. It carries a reason, an author, a timestamp, and its age is visible wherever the
   number is shown. A frequency the operator set three months ago for a reason nobody remembers is
   the failure mode; a number that displays its own provenance is the defence.

3. **A project selector, for a system that currently holds one project.** The schema is already
   multi-asset (`assets`, per-asset cost, per-asset KPI reads scoped by REQ-013), so this is
   scoping and UI rather than new modelling. **The risk is the opposite of the obvious one:** not
   that a view fails for a second asset, but that a view silently AGGREGATES across assets and looks
   correct while one project's numbers contaminate another's.

**Success Criteria** (what must be TRUE):

  1. Every dashboard view is scoped to the selected project, and a test proves a second asset's rows
     cannot appear in the first's numbers — asserted with two seeded assets, not one.

  2. The Team view renders all seven agents (`cmo`, `smm`, `copywriter`, `art_director`,
     `video_producer`, `growth_analytics`, `community_manager`), each showing decisions taken,
     the scorecard Growth wrote, and critique received from peers — and **Growth's unassessable
     status is displayed, not omitted**.

  3. **No code path exists by which the dashboard writes `agent_scorecards`, `post_scores`,
     `posteriors` or `playbook`.** Asserted the way REQ-007's chokepoint is — an AST scan with a
     derived scope and a planted violation — and, learning from the REQ-007 blind spot found on
     2026-09-08, **the scan must also refuse a NAMED CALL to a guarded writer, not only raw SQL.**

  4. A per-channel frequency override is recorded with value, reason, author and timestamp; the
     cascade's own `posts_per_week` remains visible alongside it; and the override's AGE is surfaced
     wherever the effective number is used. An override with no reason is refused.

  5. The calendar honours an active override, and a test proves the cascade's value is used when no
     override exists — so the override path cannot silently become the only path.

  6. Frequency values the exploration band cannot satisfy are REFUSED AT ENTRY with the reason
     named, not accepted and silently mis-allocated.

     > **CORRECTED 2026-09-08 — this is NOT a rounding defect, and "fix the allocator" is not an
     > available option.** An earlier draft of this criterion offered the planner a choice between
     > fixing `math.ceil` and refusing the bad values. Computed against the live formula at
     > `exploration_floor = 0.15`: at **7 slots the only reachable shares are 1/7 = 14.3% and
     > 2/7 = 28.6%**, and neither is inside REQ-012's [15%, 25%] band — the band contains no
     > multiple of 1/7. Same shape at 1, 2 and 3 slots (100%, 50%, 33%). Volumes 4–6 and 8–21 are
     > satisfiable. Better rounding would only trade "above the ceiling" for "below the floor".
     >
     > **So the unsatisfiable set is {1, 2, 3, 7} and it is arithmetic, not a bug.** The planner has
     > no choice to make here: refuse those volumes at the override entry point, naming the
     > arithmetic in the refusal.
     >
     > **⚠ 7 posts/week is DAILY POSTING**, and this is the operator-facing consequence: at daily
     > cadence REQ-012's exploration band cannot be honoured as written. Choosing between 28.6%
     > (over-explore) and 14.3% (below the floor) is a REQ-012 amendment for the operator to make
     > deliberately. **Surface that as an operator decision in this phase's artifacts — do not
     > resolve it in code, and do not let a refusal read as "daily posting is unsupported" when the
     > truth is "daily posting needs a band decision nobody has made."**

**THE COLD-START CAVEAT, stated here rather than discovered in the UI.** Production holds zero
`strategies`, zero `post_scores` and 970 `pipeline_runs` all of type `tracer`. **The Team view will
be empty for weeks**, and the Frequency tab will have no cascade value to override until a strategy
exists. Empty states are the default condition of this phase exactly as they were for Phase 7 —
build them first, and make "no agent has run yet" read differently from "this agent did nothing".

**Open question for the planner:** does an operator override need its own provenance requirement, or
does REQ-033 cover it? REQ-033 separates *synthetic* from *measured*. An operator override is
neither — it is **human-directed**, a third class. Decide explicitly and record it; do not let a
human decision get stored in a column whose vocabulary was designed for a different distinction.

**Plans**: 2/7 plans executed

Plans:

- [x] 09-01-PLAN.md — TRACER: project-selector seam (`dashboard/asset_scope.py`), `list_assets`, `/performance` scoped end to end, two-asset containment test
- [x] 09-02-PLAN.md — Migration 019 (`frequency_overrides` table, D-64), `strategy/frequency.py` provenance constants + three-way agreement test, REQ-033 amended to three provenance classes (D-65)
- [ ] 09-03-PLAN.md — Remaining leakage-audit reads scoped: `channel_autonomy_rows` (SQL fix + `/graduation`), `pending_approval_rows` (`/approvals`); Health/Backups labelled portfolio-wide (D-66)
- [ ] 09-04-PLAN.md — Team view: `learning/team_view.py` (seven-role reader), `dashboard/routes/team.py` (read-only), F-1 asymmetry framing, Growth's `unassessable` shown
- [ ] 09-05-PLAN.md — Frequency override business logic: `strategy/frequency.py` (`set_frequency_override`, `resolve_effective_frequency`), Criterion 6 refusal at `{1,2,3,7}` posts/week
- [ ] 09-06-PLAN.md — Frequency dashboard route (CSRF-protected) + `run_calendar` override seam (Criterion 5) + age surfaced
- [ ] 09-07-PLAN.md — Containment scan (Criterion 3): name-based AST scan over `dashboard/` copying `tests/test_sandbox_writer.py`'s fixed pattern (D-67), both non-vacuity floors

---
*Roadmap created: 2026-08-24. Phase structure taken verbatim from `GSD_KICKOFF.md` §4, with Phases
2.1, 6.1, 8 and 9 inserted later at operator request and marked INSERTED where they appear.*
