# GSD Kickoff Prompt — Autonomous Media System

Paste everything between the markers into Claude Code, running in
`C:\Users\dangh\Projects\media`, with `MEDIA_SYSTEM_BRIEF.md` present in the repo root.

This supersedes Part D of the brief, which was written before I knew you had GSD installed.
Part D assumed you'd hand Claude Code a free-form instruction; this version drives the
GSD workflow instead, which is better — it produces tracked requirements, phase state,
decision-coverage gates, and validation contracts rather than one long conversation.

---

```
=========================== BEGIN PROMPT ===========================

## 0. Read before doing anything

Read `MEDIA_SYSTEM_BRIEF.md` in the repo root IN FULL before running any command
or writing any code. It is ~92KB and it is the source of truth for this project:
the research behind every decision, the design, the data model, the phase plan,
and the risks. Do not skim it. Do not summarize it back to me — just read it.

Two notes about it:
- **Part D of that brief is superseded by this prompt.** Ignore it.
- Claims in it are tagged `[V]` verified, `[E]` evidenced, `[M]` mixed, `[F]` folklore.
  That tagging is load-bearing: `[V]`/`[E]` become hard rules, `[M]` become priors the
  system tests, `[F]` is excluded. Preserve this distinction when it flows into
  REQUIREMENTS.md and into agent prompts. Do not launder a `[M]` into a fact.

If something in the brief looks wrong to you, say so and cite what changed your
mind. Do not silently deviate from it.

## 1. What we are building

An autonomous multi-brand social media system. A CMO-led team of AI agents that
researches, plans, creates, publishes and optimizes content for multiple
independent brand "assets" across Facebook, Instagram and TikTok, running
unattended on a schedule. Seven pipeline stages: research → strategy → tactics →
generation → publish → measure → optimize.

Python, Claude Agent SDK, SQLite, running as a Windows service on an always-on
desktop, with a Telegram approval loop and a web dashboard reachable over Tailscale.

The differentiator is the last two stages. Anyone can generate posts. This system
is supposed to genuinely learn from measured outcomes and iterate its own
strategy — under statistical discipline that Brief §A5 spells out and that most
"self-improving agent" implementations skip. Read §A5 twice.

## 2. GSD workflow — run it in this order

**Setup**

1. `/gsd-config --profile balanced`
   Then `/gsd-settings` — confirm `nyquist_validation` is ON. This project needs
   test-coverage contracts mapped to requirements at plan time, because most of
   its failure modes are silent (a scraper returning plausible garbage, a
   strategy update firing on noise, a token refresh that quietly stopped).

2. `/gsd-new-project --auto` ingesting `MEDIA_SYSTEM_BRIEF.md` as the PRD.
   Produce `.planning/PROJECT.md`, `.planning/REQUIREMENTS.md`, `.planning/ROADMAP.md`.
   Use the roadmap in §4 below verbatim as the phase structure — do not invent a
   different one. Use §5 below as the seed requirements; add more from the brief
   as you find them, but every REQ in §5 must appear with the ID given.

**Spikes before any phase work** — see §6. Three genuine unknowns gate three
different phases. Run them first; a wrong assumption on any of them invalidates
weeks of downstream work.

**Then per phase, in order:**

3. `/gsd-discuss-phase N` — but read §7 first. Many decisions are already locked
   and must not be re-litigated. Record them as `<decisions>` D-IDs in CONTEXT.md
   so the coverage gate carries them into plans. Interview me only on what §7
   leaves genuinely open.
4. `/gsd-plan-phase N`
5. `/gsd-execute-phase N`
6. `/gsd-verify-work N`
7. `/gsd-code-review N` — run this on every phase, not just when convenient.
   Unattended systems fail in ways that don't surface until 3am.
8. `/gsd-ship N`

`/gsd-ui-phase` and `/gsd-ui-review` apply only to Phase 07 (the dashboard). Skip
them everywhere else — there is no UI before then.

At every phase boundary, stop and report: what works, what you verified, what you
could not verify, what you'd change in the roadmap.

## 3. Stack — decided, do not revisit

Python. Claude Agent SDK. SQLite WAL, single writer. APScheduler plus an explicit
state machine in `pipeline_runs`/`pipeline_stages`. FastAPI + HTMX + Jinja2.
Telegram bot for approvals. Tailscale. NSSM for the Windows service. `keyring`
for secrets. Higgsfield official Python SDK (`pip install higgsfield-client`) for
video. Seedream 4.5 and Nano Banana Pro for images. nodriver for scraping, in a
separate worker process. Pillow or Satori for compositing, ffmpeg for video,
Whisper locally for transcription. Pydantic for all structured output.

Rejected deliberately in Brief §B4 — do not add without arguing it explicitly
first: Celery, Temporal, Prefect, Dagster, Redis, Postgres, any vector database,
React or any frontend framework, Docker, WSL2, LangGraph, Midjourney.

## 4. Roadmap — seven phases

Build order matters more than usual here. The publish path is proven before
anything upstream of it, because a system that generates beautiful content it
cannot publish is worth nothing. The learning loop is last because it needs
accumulated real data to be anything other than untested code.

**Phase 01 — Foundations and ops skeleton**
Repo structure per Brief §B6. SQLite schema per §B5. Pipeline state machine with
crash resume. APScheduler. Cost ledger and budget circuit breaker. Telegram bot.
Tailscale. NSSM service wrapper. Health checks. Backup job. `config/invariants.yaml`
with agent write access blocked.
*Done when:* a scheduled pipeline runs, survives a mid-run reboot by resuming from
`pipeline_stages`, and pages me on failure. Prove the reboot case — actually
restart the process mid-stage and show it resumes.

**Phase 02 — Publish path**
Meta app in Development Mode with accounts as Testers (no App Review needed —
Brief §A1). Instagram container→publish for image, carousel, Reel, Story.
Facebook Pages feed, photo, Reels, Stories. TikTok Content Posting API. Token
lifecycle with rotation and pre-flight auth checks. Idempotency via
`publications.idempotency_key` and the outbox pattern. AI disclosure flags. Spec
validation. Metrics collection into `metrics_timeseries`.
*Done when:* a hand-written post publishes to all three channels, cannot be
double-published under retry, and its metrics come back three days later.

**Phase 03 — Generation pipeline**
Higgsfield SDK integration. Image providers. Compositing layer (text, logo, CTA
burned in programmatically — never baked in by the model, Brief §A4). Caption
burn-in. Shot assembly to 15–30s. The five QA gates: vision QA, aesthetic score,
safety filter, perceptual-hash dedup, spec validation. C2PA metadata at generation.
*Done when:* one fully machine-generated post passes all five gates and publishes.

**Phase 04 — Research engine**
TikTok Creative Center. YouTube Data API. Google Trends. nodriver scrapers with
selector-first extraction and LLM self-heal fallback. Identity isolation from the
posting path (Brief §A2 — this is the load-bearing safety control). Outlier
scoring. Five-layer pattern tagging. Trend velocity detection. Own-performance
analysis.
*Done when:* a weekly per-asset research digest lands that I would actually read,
and a deliberately broken selector self-heals without human intervention.

**Phase 05 — Agent team and strategy cascade**
Seven standing agents as programmatic `AgentDefinition` entries (Brief §B1).
Ephemeral research scouts. Strategy cascade with binding constraints, not
narrative. Rubric-bound critique round. Tactics with decorrelation constraints and
the exploration quota.
*Done when:* a full cycle runs research → strategy → tactics → a populated
calendar, and every strategy object contains falsifiable KPI-tied hypotheses that
schema validation enforces.

**Phase 06 — Learning loop**
Percentile scoring, winsorization, composite objective. Thompson sampling over
content attributes. Bayesian hierarchical pooling across channels and assets.
Playbook with posteriors and credible intervals. Challenger promotion with
held-out validation. Symmetric demotion. Agent scorecards on input KPIs. Rollback.
*Done when:* a strategy change fires from evidence, validates on held-out data,
and can be rolled back as a data operation. Then deliberately feed it noise and
show it does *not* fire.

**Phase 07 — Dashboard, graduation and hardening**
FastAPI + HTMX dashboard. Autonomy graduation criteria in code. Full health
monitoring. Backup verification. This is the only phase where `/gsd-ui-phase` and
`/gsd-ui-review` apply.
*Done when:* I can approve a post from my phone and see per-asset cost and
performance without opening a terminal.

## 5. Seed requirements — these IDs must exist

Twelve invariants. They are not preferences; they are what keeps this system from
being dangerous or self-deluding. Each becomes a REQ with automated verification
under the nyquist gate, and each must be traceable into a plan's `must_haves`.

- **REQ-001 Idempotent publishing.** Content gets a UUID at creation. The publish
  tool checks `publications` for `(content_id, channel)` before any platform API
  call, and that check lives in a `PreToolUse` hook, not a prompt. Outbox pattern:
  intent-to-publish written in the same transaction as approval. Double-posting
  must be structurally impossible, and there must be a test that proves it under
  simulated crash-between-call-and-record.

- **REQ-002 AI disclosure always set.** Every published item sets the platform's
  AI-disclosure flag and carries C2PA metadata embedded at generation. Never build
  logic that hides or minimizes AI use — non-disclosure is the only documented
  distribution penalty in this space (Brief §A1).

- **REQ-003 No automated outbound engagement.** Replies to comments on our own
  posts are permitted. Automated liking, following, or comment-spraying is an
  explicit, enforced platform violation. Do not build it, ever, even if asked in a
  later session.

- **REQ-004 Maturation window enforced.** No post is scored, compared, or acted on
  before its window closes — 10 days TikTok, 3 days Instagram. Earlier readings may
  trigger a safety pull, never a strategy change.

- **REQ-005 Evidence threshold before strategy change.** ~20–30 observations of the
  relevant attribute, computed from that attribute's own observed variance rather
  than hardcoded. A single bad post never triggers a rewrite.

- **REQ-006 Learnings are posteriors, not claims.** Every playbook entry stores a
  posterior probability, credible interval and n. Below ~80% posterior it is a
  hypothesis under test, not a rule in force. No code path may read a playbook
  entry as a boolean.

- **REQ-007 Agents never grade themselves.** Growth & Analytics scores every post
  and every agent. Self-assessment never triggers a change; measured external KPIs
  do. Reflection explains why, after the data already said what.

- **REQ-008 Invariants file is read-only to agents.** `config/invariants.yaml`
  holds brand voice, legal constraints, KPI formula structure, evidence
  thresholds, exploration floor and spend cap. Enforced in tool permissions. If an
  agent can write to it, the governance model is decorative.

- **REQ-009 Spend capped in code.** Every LLM and generation call writes to
  `cost_ledger` tagged by asset and agent role. A guard function checks the rolling
  sum before launching any stage and refuses past the cap. Plus `max_budget_usd`
  per query and caps on `CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH` and
  `CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS`.

- **REQ-010 Unattended permission discipline.** `dontAsk` mode with explicit
  allowlists. Never `default` — a headless agent stalls forever waiting for a
  callback nobody answers. Never `bypassPermissions` for anything with external
  side effects. Publish, spend and delete are hook-gated, not allowlisted.

- **REQ-011 Falsifiable strategy.** A strategy object with no disconfirmable,
  KPI-tied, time-bounded hypothesis fails schema validation. This is the structural
  defense against generating plausible strategy prose forever (Brief §B2).

- **REQ-012 Exploration floor as calendar quota.** 15–25% of weekly posts use
  attribute combinations the model is not confident about, allocated as explicit
  calendar slots — not left to sampling-algorithm discretion that can be quietly
  starved as confidence grows. Diversity entropy tracked with a floor that
  triggers novelty injection. This is also a compliance control: template
  convergence is what Instagram's originality push actually targets.

## 6. Spikes — run these before Phase 02, 03 and 04 respectively

Use `/gsd-spike` for each. These are the three places where a wrong assumption
costs weeks.

**SPIKE-001 — Higgsfield** (gates Phase 03)
Verified: the official API exists at `platform.higgsfield.ai`, auth is
`Authorization: Key {ID}:{SECRET}`, the Python SDK is `higgsfield-client`, jobs
are async with polling or webhooks. Not verified and needs measuring: actual
credit cost per model per second, the real maximum duration per model, whether
9:16 output is clean at 1080×1920, and which subscription tier issues API keys.
The brief assumes Plus (~$39–49/mo) is the floor for our volume — validate or
invalidate that with real numbers.

**SPIKE-002 — TikTok round trip** (gates Phase 02)
Register the developer app, complete OAuth, publish one video via the Content
Posting API in `SELF_ONLY` mode, and — most importantly — exercise the refresh
token rotation twice. TikTok's access token expires daily and the refresh token is
single-use rotating; losing it in a rotation bug is the highest-probability silent
outage in the whole system. Prove the persistence is transactional.

**SPIKE-003 — Scraper viability** (gates Phase 04)
Fetch public TikTok and Instagram profile and post data via nodriver through a
residential proxy. Run 100 requests with realistic pacing and measure the block
rate. Compare against Camoufox on the same targets. The brief cites a benchmark
putting nodriver at 90% against hardened targets — confirm that holds for these
two specifically, because if it doesn't, Phase 04's design changes.

Each spike ends VALIDATED / INVALIDATED / PARTIAL with evidence. If SPIKE-001 or
SPIKE-003 comes back INVALIDATED, stop and tell me before replanning.

## 7. Decisions already locked — do not re-open in `/gsd-discuss-phase`

Record these as D-IDs in the relevant phase CONTEXT.md so the coverage gate
carries them into plans.

- Official platform APIs for publishing; self-hosted scraping for research. These
  are two separate identities that must never share a session or an egress IP.
- Meta via Development Mode with owned accounts as Testers. No App Review.
- Higgsfield for video. Seedream 4.5 for bulk images, Nano Banana Pro for heroes
  and anything with text.
- Text composited programmatically, never baked in by the image model.
- Platform-native music is unusable because we cross-post one creative to three
  channels; use generated or licensed audio we control.
- Facebook is a redistribution channel. Cross-post Reels natively. No bespoke
  Facebook content calendar, no link posts.
- Seven standing agents plus ephemeral research scouts. SEO, trends and
  stories/reels are skills and stages, not standing agents. Community Manager is
  in. Reasoning in Brief §B1.
- Sonnet 5 for CMO, SMM, Copywriter, Growth. Haiku 4.5 for Art Director, Video
  Producer, and all classification. Opus 5 only for quarterly strategy resets.
- Stages 3–5 are deterministic workflows calling specialists as bounded functions,
  not open-ended agent deliberation per post. Getting this wrong makes cost scale
  with post volume × 15.
- Approval gate is per-asset and graduating. Criteria live in code, not prompts.
- One SDK session per pipeline stage. Application state lives in the database,
  never in an ever-growing conversation.

**SUPERSEDED 2026-09-11** — the operator reassigned every agent tier: Fable 5 for the CMO and the quarterly reset, Opus 5 for SMM and Growth, Opus 4.6 for the other five agents. Haiku 4.5 still holds classification/tagging/moderation and the QA gates. Current table: CLAUDE.md §Stack; the assignment itself lives in `agents/roster.py`, which now owns the model strings.

**Genuinely open, and worth interviewing me about:**
- Whether we run desktop-only or split the control plane onto a $6–12/month VPS
  (Brief §B4 argues for the split; it is my call and I have not made it).
- Whether to use a third-party publishing bridge for TikTok while our own app is
  in audit.
- Per-asset budget allocation once the asset roster exists.

## 8. What to ask me about, and what to just do

**Ask first:** adding a paid service not in the brief; changing phase order;
anything the brief flagged as needing live verification; or if a platform API
behaves differently from Brief §A1, which is verified but describes APIs that
change.

**Just do it:** tests, refactors, logging, error handling, library-level choices
inside the decided stack, and anything `/gsd-plan-phase` surfaces as necessary
that doesn't contradict §3, §5 or §7.

## 9. Start

Run the setup in §2 steps 1–2. Then show me the generated `PROJECT.md`,
`REQUIREMENTS.md` and `ROADMAP.md` before running any spike or phase work, so I
can confirm the brief landed correctly.

Also write a root `CLAUDE.md` that summarizes the twelve invariants in §5 and
points at `MEDIA_SYSTEM_BRIEF.md`, so future sessions in this repo inherit them
without re-reading 92KB.

============================ END PROMPT ============================
```

---

## After it runs

Check three things in the generated artifacts before you let it proceed:

**ROADMAP.md has seven phases in the order above.** If GSD reordered them to put
generation before publishing — which is the intuitive order and the wrong one —
fix it with `/gsd-phase` before planning anything.

**REQUIREMENTS.md contains REQ-001 through REQ-012 with those exact IDs.** The
decision-coverage gate only works on requirements that exist. Anything missing here
silently stops being enforced downstream.

**PROJECT.md preserves the `[V]`/`[E]`/`[M]`/`[F]` distinction** where it matters.
The most likely way this project goes wrong is folklore getting promoted to fact
somewhere between the brief and an agent prompt, and then the system optimizing
confidently toward something that was never true.

## One conflict worth knowing about

Your project has three plugins enabled: `gsd-core`, `superpowers`, and `caveman`.

GSD and Superpowers are both full workflow frameworks with their own opinions
about planning, subagents, and how work gets decomposed. Running both can produce
competing instructions mid-task. Consider disabling Superpowers for this project,
or at least watch for the two disagreeing during `/gsd-plan-phase`.

Caveman rewrites output in caveman speak. Delightful, and actively harmful for a
project where the artifacts are specifications other agents will read literally.
Turn it off before you start.
