# Autonomous Multi-Brand Media System

## What This Is

A CMO-led team of AI agents that researches, plans, creates, publishes and optimizes social
content for multiple independent brand "assets" across Facebook, Instagram and TikTok, running
unattended on a schedule. Seven pipeline stages: research → strategy → tactics → generation →
publish → measure → optimize. It runs as a Windows service on an always-on desktop, gates
publishing through a Telegram approval loop, and exposes a dashboard over Tailscale.

The differentiator is the last two stages. Anyone can generate posts. This system is built to
learn from measured outcomes and iterate its own strategy under statistical discipline —
specifically the discipline that most "self-improving agent" implementations skip.

## Core Value

The system produces **honest, evidence-gated learning about what actually works** for each brand,
and acts on it. If the generation pipeline is beautiful but the learning loop fires on noise or
generates confident strategy prose that never gets disconfirmed, the project has failed at the
thing it exists to do.

## Business Context

- **Customer**: the operator (single person) running multiple owned brand assets
- **Revenue model**: indirect — the brand assets monetize; this system is the marketing department
- **Success metric**: per-asset north-star metric (defined per asset at onboarding, Brief §B8),
  rolled up as portfolio north-star trend measured quarterly
- **Strategy notes**: `MEDIA_SYSTEM_BRIEF.md` (repo root) — source of truth, ~92KB, Parts A–C.
  Part D is superseded by `GSD_KICKOFF.md`.

## Evidence Discipline — read this before writing any agent prompt

Every research claim in `MEDIA_SYSTEM_BRIEF.md` carries a tag. The tagging is load-bearing and
must survive every transformation from brief → requirements → plan → agent prompt → code comment.

| Tag | Meaning | How it is allowed to be encoded |
|-----|---------|--------------------------------|
| `[V]` | Verified against a primary source (platform developer docs, official SDK, vendor pricing page) | Hard-coded rule |
| `[E]` | Evidenced by a study with disclosed sample size and methodology | Hard-coded rule |
| `[M]` | Mixed — consistent secondary consensus, no primary confirmation | Weighted **prior the system tests**, never a fact |
| `[F]` | Folklore — widely repeated, no evidence found, or contradicted | **Excluded entirely.** Not encoded as a weak rule, not as a prior, not at all |

**Never launder an `[M]` into a fact.** The most likely way this project goes wrong is folklore or
unconfirmed consensus getting promoted to certainty somewhere between the brief and an agent
prompt, after which the system optimizes confidently toward something that was never true.

Concrete instances that must be preserved:

- "Sends is the #1 Instagram signal" is `[M]`. Encode as "sends-per-reach is a top-tier signal to
  track and optimize." Never encode the rank claim.
- Hook percentages ("70% decide in 3 seconds", "84.3% of viral videos use a hook trigger") are
  `[F]`. Do not encode the numbers. What is safe: the first 1–3 seconds carries the largest single
  drop-off in a short-video retention curve.
- "Banned hashtag lists" are `[F]`, checked directly. No platform has ever published one. Do not
  build blocklist logic from them.
- "Account warming" is `[F]`. Every source describing it sells warming services.
- "0 to 10K in 30 days" case studies are `[F]` — self-reported, survivorship-biased. The system
  measures time-to-traction from its own account cohort rather than importing a benchmark.
- Higgsfield tier pricing is `[M]` and explicitly flagged as needing live verification. SPIKE-001
  exists to resolve it.
- Stories as a growth channel is `[M]` and points the other way: Stories are a retention surface
  for existing audience, not a discovery surface.

## Requirements

### Validated

(None yet — ship to validate)

### Active

- [ ] REQ-001 Idempotent publishing
- [ ] REQ-002 AI disclosure always set
- [ ] REQ-003 No automated outbound engagement
- [ ] REQ-004 Maturation window enforced
- [ ] REQ-005 Evidence threshold before strategy change
- [ ] REQ-006 Learnings are posteriors, not claims
- [ ] REQ-007 Agents never grade themselves
- [ ] REQ-008 Invariants file is read-only to agents
- [ ] REQ-009 Spend capped in code
- [ ] REQ-010 Unattended permission discipline
- [ ] REQ-011 Falsifiable strategy
- [ ] REQ-012 Exploration floor as calendar quota

Full text and verification contracts in `.planning/REQUIREMENTS.md`.

### Out of Scope

- **Automated outbound engagement** (liking, following, comment-spraying) — explicit, enforced
  platform violation with a documented enforcement ladder on TikTok `[V]`. Never build it, even
  if asked in a later session.
- **Per-post significance testing** — at 3–5 posts/week with power-law engagement (tail exponent
  α ≈ 1.8–2.35), detecting even a large creative effect needs ~60–150+ observations per arm, which
  is 4–8 months per variant `[E]`. Such a test either never triggers or gets its threshold lowered
  until it fires on noise. Both are failure modes. Replaced by contextual bandits over attributes
  plus Bayesian hierarchical pooling.
- **Per-agent credit assignment as the primary scoring mechanism** — attribution is
  protocol-dependent, and introspective removal (the only affordable method here) showed *negative*
  R² against ground-truth ablation in hierarchical CMO-led topologies `[E]`. It is actively
  misleading, not merely noisy. Agents are scored on process and input KPIs they fully control.
  Coarse leave-one-out outcome checks quarterly at most, as calibration only.
- **Bespoke Facebook content calendar** — Facebook organic engagement averages 0.15% across 25M
  posts / 130,683 Pages, roughly 17× below TikTok `[E]`. Facebook is a redistribution channel:
  cross-post Reels natively, never as link posts (links score 0.05%).
- **A standing trends agent and a standing SEO agent** — no real social org staffs either with its
  own KPIs. Trends becomes a pipeline stage with ephemeral scouts (more capability, not less); SEO
  becomes a skill inside Copywriter plus a tracked metric on Growth. Reversible: the roster is a
  Python dict.
- **Meta App Review** — an app in Development Mode can call these APIs for any account added as
  Admin, Developer or Tester `[V]`. We own every account. Do not build the timeline around review.
- **TikTok Research API** — creators, advertisers and commercial users are explicitly not eligible
  `[V]`. Academic-institution gated.
- **Reddit as a research source** — Responsible Builder Policy (June 2026) 403s unauthenticated
  endpoints; free tier is non-commercial only; commercial pricing starts around $12,000/month `[V]`.
- **Meta Content Library** — academic and nonprofit only `[V]`.
- **Midjourney** — no official API, ToS prohibits automation `[V]`.
- **Platform-native music** (TikTok Commercial Music Library, Meta Sound Collection) — clearance is
  per-platform and this architecture cross-posts one creative to three channels, so clearance is
  structurally lost on cross-post. Use generated or licensed audio we control.
- **Rejected infrastructure** (Brief §B4, each considered and rejected): Celery, Temporal, Prefect,
  Dagster, Redis, any vector database, React or any frontend framework, Docker, WSL2,
  LangGraph, message brokers. Adding one requires an explicit argument first.

## Context

**Source of truth.** `MEDIA_SYSTEM_BRIEF.md` in the repo root. Part A is decisions and research,
Part B is the system design, Part C is critical path / risks / cost model. Part D is superseded
by `GSD_KICKOFF.md`. When something in the design looks arbitrary, the reason is in the brief.

**Platform reality that shapes the build:**

- Instagram publishing is a two-step container → publish flow. The newer Instagram API with
  Instagram Login does **not** require a linked Facebook Page, which removes one object per brand
  `[V]`. Quota is 100 API-published posts per rolling 24h per account — never a constraint at 3–5
  posts/week. Insights are retained only **90 days**, so metrics must be pulled and persisted
  continuously into our own warehouse, never queried retroactively `[V]`.
- Facebook rate limiting is Business-Use-Case based with an `X-Business-Use-Case-Usage` header —
  read it and back off proactively rather than reacting to 429s. Long-lived Page tokens do not
  expire absent an invalidation event; a Business Manager **System User** token is better still
  because it is not tied to a human's login session `[V]`.
- **TikTok is the critical path.** Unaudited API clients can only post `SELF_ONLY` and can allow at
  most 5 users to post per 24h `[V]`. The audit requires a public website with linked Privacy
  Policy and Terms of Service on the exact registered domain, a demo video per scope, written
  scope justification, and the app must not be for private or personal use — so it is framed as a
  media agency system operating brand accounts. Realistically 3–6 weeks end to end for a
  first-time applicant. Nothing else in the project has a multi-week external dependency.
- TikTok's access token expires **daily** with a single-use rotating refresh token. Losing it in a
  rotation bug is the highest-probability silent outage in the whole system.

**AI disclosure — the counterintuitive finding.** No platform algorithmically penalizes content for
being AI-generated `[E]`. TikTok penalizes **non-disclosure** — first violation adds the label plus
a reported 48-hour distribution reduction, escalating on repeat. The risk is hiding AI use, not
using it. Always set the disclosure flag; embed C2PA/IPTC metadata at generation so platform
auto-detection works with us. Separately, what Instagram's December 2025 originality push and
YouTube's July 2025 monetization policy actually target is *mass-produced, templated* content —
which makes the creative-diversity guardrail a **compliance control**, not a quality preference.

**Statistical constraints that define the learning loop** (Brief §A5, the section to read twice):

- Social engagement is power-law with tail exponent α ≈ 1.8–2.35; Instagram's worsened from ~2.1
  (2021) to ~1.84 (2024) `[E]`. One viral post dominates any rolling average — that is a
  measurement artifact, not evidence the other posts failed.
- Prompt self-rewriting works only under tight methodology. GEPA (2025, ICLR 2026 oral) beat
  RL-based prompt optimization by ~6% using up to 35× fewer rollouts, and does it by maintaining a
  **Pareto frontier of non-dominated candidates** rather than greedily overwriting the best prompt.
  Naive self-rewriting degrades: LLM self-correction is unreliable without external verification
  (TACL 2025), and evaluation-driven prompt iteration can regress on held-out data while looking
  like improvement on the iteration set.
- Unconstrained engagement optimization is empirically *worse*, even at engagement. Immorlica,
  Jagadeesan & Jin (WWW 2024), validated on real Twitter data: pure engagement optimization can
  perform worse than a random-recommendation baseline on user utility and can underperform
  quality-based optimization on realized engagement itself. Guardrails are load-bearing, not
  precautionary.
- Maturation windows: TikTok posts reach 96% of lifetime reach within **10 days**; Instagram sees
  most views within **3 days** `[E]`. Nothing is scored before its window closes.

**Evidence gaps, stated rather than papered over:** no large-sample study exists for optimal caption
length (don't hard-code a character count), or for time-to-traction on a new account. The system
measures the latter from its own cohort.

**Maturity of the surrounding stack:** Higgsfield has a real official API and Python SDK
(`higgsfield-client`), async submit/poll, plus an official MCP server — verified directly `[V]`.
Full ownership and unrestricted commercial use on all tiers; paid tiers watermark-free `[V]`.
Constraint: ~15s per-clip ceiling, which sits below both engagement-rate optimum (15–30s) and
reach optimum (120–180s) — hence the Video Producer role assembles multiple generated shots into a
cut rather than clipping source footage.

**Still outstanding, blocking the first real cycle but not the build:** the asset roster itself —
how many brands, verticals, audiences, goals, existing followings, and per-asset competitor lists.
The architecture is asset-agnostic. Onboarding schema is Brief §B8. The competitor list is the
highest-leverage input in the whole system: Stage 1 outlier scoring is only as good as the accounts
it scores against.

## Constraints

- **Tech stack**: Python; Claude Agent SDK; **Supabase Postgres** as the system of record
  (operator override of Brief §B4's SQLite choice, 2026-08-24 — see Key Decisions); APScheduler plus an
  explicit state machine in `pipeline_runs`/`pipeline_stages`; FastAPI + HTMX + Jinja2; Telegram bot
  for approvals; Tailscale; NSSM for the Windows service; `keyring` → Windows Credential Manager for
  secrets; `higgsfield-client` for video; Seedream 4.5 and Nano Banana Pro for images; nodriver for
  scraping in a separate worker process; Pillow or Satori for compositing; ffmpeg; local Whisper;
  Pydantic for all structured output. — Decided in Brief §B4 and locked in `GSD_KICKOFF.md` §3.
  Durability lives in the database, not the scheduler.
- **Budget**: $150–500/month all-in. Modelled at $146–336/month for 3 assets × 4 posts/week
  including a 25% retry buffer. Video is the dominant line in every configuration; LLM inference is
  not what threatens the ceiling. — Hard cap enforced in code via `cost_ledger`, not in a prompt.
- **Runtime**: always-on Windows desktop, native (not WSL2, not Docker). WSL2 does not reliably
  auto-start on boot without a Windows-side bootstrap; Docker Desktop has a documented history of
  hanging after Windows Update. A Windows Service is the OS's own start-on-boot primitive. —
  Consequence: Windows Update will reboot the machine without asking, so state-machine resume is
  mandatory rather than nice-to-have.
- **Language**: English only.
- **Cadence**: 3–5 posts per week per channel. Buffer's 2.1M-post dataset puts follower growth and
  per-post reach both rising with frequency and names 3–5/week the sustainable sweet spot `[E]` —
  the planned cadence is the evidenced one.
- **Identity isolation**: the scraping identity and the publishing identity must never share an
  egress IP or a session. Platforms build IP-clustering signals that assume same IP means same
  operator and can quarantine everything on a flagged IP. — This protects revenue-generating
  accounts from collateral damage from research activity; it is the load-bearing safety control in
  the data layer (Brief §A2).
- **Legal / regulatory**: GDPR applies (EU/Malta operator) regardless of US case law, and public
  accessibility does not exempt personal data. Posture: documented legitimate-interest basis,
  collection minimized to metrics and structural attributes, aggregate-and-discard rather than
  persistent dossiers on named creators, public privacy notice, never resell or publish raw scraped
  data. Scraping public logged-out pages is on reasonably solid ground under *hiQ v. LinkedIn* and
  *Meta v. Bright Data*, but remains a ToS violation on TikTok specifically, and the realistic
  enforcement mechanism against a small operator is technical (IP and profile blocking), not
  litigation.
- **Autonomy**: approval gate at launch, graduating to unattended per asset as quality holds.
  Graduation criteria live in code, not in a prompt.

## Key Decisions

| Decision | Rationale | Outcome |
|----------|-----------|---------|
| Official platform APIs for publishing; self-hosted scraping for research, as two isolated identities | Publishing via official APIs carries no policy risk and needs no browser fingerprint surface; research needs data the APIs do not expose. Isolation protects the revenue accounts. | — Pending |
| Meta in Development Mode with owned accounts as Testers | Development Mode calls these APIs without App Review for any account added as Admin/Developer/Tester `[V]`. We own every account. Avoids a ~20-day review with rejection risk. | — Pending |
| Publish path built before anything upstream (Phase 02 before Phase 03) | A system that generates content it cannot publish is worth nothing, and every later phase is easier to debug once posting is proven. | — Pending |
| Learning loop built last (Phase 06) | It needs accumulated real data to be anything other than untested code. | — Pending |
| Seven standing agents + ephemeral research scouts; SEO/trends/stories folded in as skills and stages | An agent is justified only when it needs a persistent domain strategy, its own distinct KPIs, and genuine judgment. Multi-agent systems consume ~15× the tokens of a chat interaction, so the roster should be as small as the work allows. Reversible — the roster is a Python dict. | — Pending |
| Community Manager added (absent from the original roster) | Every real social org has this as a first-class role, and it matters more in an autonomous system where unanswered comments accumulate. Hard constraint: replies only. | — Pending |
| Brand safety and compliance as a deterministic `PreToolUse` hook, not an agent | These are allow/deny checks and the one stage where autonomy without a gate is genuinely risky. A hook always runs; an agent can be talked out of things. | — Pending |
| Stages 3–5 are deterministic workflows calling specialists as bounded functions | These run several times per week per channel. Open-ended deliberation per post makes cost scale as post volume × 15×. Multi-agent deliberation is reserved for Stages 1–2 (weekly/monthly). | — Pending |
| Contextual bandits over attributes + Bayesian hierarchical pooling, instead of A/B significance testing | No single channel accumulates enough data alone; pooling lets a 12-post channel borrow strength from every other channel's evidence on the same attribute while genuinely channel-specific effects still surface. This is why running multiple assets is a statistical asset, not just a business one. | — Pending |
| Percentile scoring, log-transform, winsorization; track a robust central metric **and** a breakout rate | Optimizing the median alone systematically suppresses the risk-taking that produces breakouts. | — Pending |
| Attributes tagged **before** publish, calendar partially constructed as a fractional factorial | Naive regression on organically-produced posts is badly confounded. Costs creative freedom; it is the only way to get valid attribute-level reads. | — Pending |
| Weekly learnings reach agents via retrieval and rule files; only quarterly validated changes touch prompts | Prompt rewriting carries the highest drift risk. Rule files are auditable, cheap to roll back, and support multiple live hypotheses. | — Pending |
| Text composited programmatically, never baked in by the image model | Even the best text-rendering model is probabilistic; an unattended pipeline cannot tolerate a non-zero per-post chance of garbled text reaching a feed. Compositing gives 100% brand-font fidelity, is nearly free, and versions cleanly. | — Pending |
| Generated/licensed audio only, never platform-native music | Clearance is per-platform and this architecture cross-posts one creative to three channels, so clearance is structurally lost. Real copyright-strike exposure. | — Pending |
| nodriver primary for scraping, Camoufox as diversity fallback; not vanilla Playwright | Detection now happens at the automation-protocol layer, not just JS fingerprinting — nodriver skips Playwright's detectable CDP handshake entirely. A residential proxy alone fixes only the IP layer. `[E]` benchmark, 7 tools / 31 targets / 3 sweeps. | — Pending |
| Selector-first extraction with LLM used only as a self-heal trigger | Not a cost decision — at this volume full LLM extraction would run under $5/month. It is about **failure quality**: a broken selector fails loudly and monitorably; an LLM handed an unexpected page returns plausible-looking garbage silently. | — Pending |
| One SDK session per pipeline stage; application state in the database | Sessions are conversation history, not application state. Never resume a week-old session. | — Pending |
| ~~Model assignment: Sonnet 5 for CMO/SMM/Copywriter/Growth, Haiku 4.5 for Art Director/Video Producer/classification, Opus 5 only for quarterly strategy resets~~ **SUPERSEDED 2026-09-11: Fable 5 for CMO + quarterly reset, Opus 5 for SMM + Growth, Opus 4.6 for the other five, Haiku 4.5 unchanged for classification/tagging/moderation and the QA gates** | Art Director and Video Producer mostly orchestrate generation APIs. Prompt structure is static-first / variable-last so caching actually helps; with several cycles per day the 1-hour cache tier usually beats the 5-minute tier. | — Pending |
| **Supabase Postgres replaces SQLite WAL as the system of record** (2026-08-24) | Operator override of Brief §B4, which considered and rejected Postgres. Accepted because it answers the desktop-vs-VPS question §B4 itself left open: the DB survives Windows Update reboots and is readable without Tailscale. Costs accepted: network latency per query, Postgres full-text instead of FTS5, no single-writer simplification. Supabase is storage only — the orchestrator, scheduler and scraper still run locally. | — Pending |
| **Vercel public site ships in Phase 1** (2026-08-24) | Not audit paperwork. SPIKE-002 verified TikTok rejects non-HTTPS redirect URIs, so OAuth cannot complete even once without an HTTPS domain. Also starts the 3–6 week audit clock sooner. Vercel hosts the site only — serverless timeouts make it wrong for pipeline work. | — Pending |
| **Connectors deferred behind ports with contract-grounded fakes** (2026-08-24) | Operator wants the system core built before the connectors. Reconciled with Brief §B7's publish-first rule by making the fakes contract-grounded (shapes copied from real API docs) and failure-capable, so the invariant tests are real rather than decorative. Swapping in a live adapter is a transport change only. | — Pending |
| Desktop-only vs hybrid VPS control plane — **partially resolved** | Brief §B4 argued for a $6–12/month split because of Windows Update reboots, Chromium memory creep, no remote power-cycle, and ISP outages taking down the system and the paging path together. The Supabase decision resolves the *data* half. The *compute* half — where the orchestrator and Telegram bot run — is still open. | — Open |
| TikTok publishing adapter — **NOT YET DECIDED, blocks Phase 2** | Three options: `api` (needs the 3–6 week audit), `bridge` (Zernio ~$6/account or Ayrshare $149/mo — inherit a provider's pre-approved app, no audit wait), `browser` (operator's stated preference). Concern raised against `browser`: Brief §A2 requires the publishing identity to have **no browser fingerprint surface at all**, and automating a logged-in revenue account collapses the identity isolation REQ-013 protects; TikTok's guidelines also name automation scripts directly `[V]`. Recommendation is `bridge`. If `browser` is chosen, REQ-013 must be rewritten rather than left contradicted. | — Open |
| Per-asset budget allocation — **NOT YET DECIDED** | Blocked on the asset roster existing. | — Open |

## Evolution

This document evolves at phase transitions and milestone boundaries.

**After each phase transition** (via `/gsd-transition`):
1. Requirements invalidated? → Move to Out of Scope with reason
2. Requirements validated? → Move to Validated with phase reference
3. New requirements emerged? → Add to Active
4. Decisions to log? → Add to Key Decisions
5. "What This Is" still accurate? → Update if drifted

**After each milestone** (via `/gsd:complete-milestone`):
1. Full review of all sections
2. Core Value check — still the right priority?
3. Audit Out of Scope — reasons still valid?
4. Update Context with current state

Additionally, and specific to this project: **re-check the Evidence Discipline section whenever a
`[M]` prior accumulates enough of its own observations to be promoted.** Promotion is a data
operation with a recorded posterior and n, never an edit that quietly restates it as fact.

---
*Last updated: 2026-08-24 after initialization*
