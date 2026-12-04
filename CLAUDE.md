# Autonomous Multi-Brand Media System

A CMO-led team of AI agents that researches, plans, creates, publishes and optimizes social content
for multiple independent brand "assets" across Facebook, Instagram and TikTok, running unattended on
a schedule. Seven pipeline stages: research → strategy → tactics → generation → publish → measure →
optimize.

## Read this first

**`MEDIA_SYSTEM_BRIEF.md`** (repo root, ~92KB) is the source of truth: the research behind every
decision, the design, the data model, the risks. This file exists so a session inherits the
invariants **without** re-reading 92KB. Read the brief when you need the *why* behind a constraint
that looks arbitrary — it almost always has one. Part A is decisions and research, Part B is the
design, Part C is critical path / risks / cost. **Part D is superseded** by `GSD_KICKOFF.md`.

**`GSD_KICKOFF.md`** holds the workflow order, the seven-phase roadmap, seed requirements, the three
spikes, and the decisions already locked.

**GSD is the methodology for this project.** Per-phase sequence:
`/gsd:discuss-phase N` → `/gsd:plan-phase N` → `/gsd:execute-phase N` → `/gsd:verify-work N` →
`/gsd:code-review N` → `/gsd:ship N`. Code review runs on every phase — unattended systems fail in
ways that do not surface until 3am. `/gsd:ui-phase` and `/gsd:ui-review` apply only to Phase 7.

If Superpowers or another workflow framework contradicts GSD mid-task, GSD wins here.

## Evidence discipline — the thing most likely to go wrong

Every research claim in the brief carries a tag, and the tagging is load-bearing. It must survive
every hop from brief → requirements → plan → agent prompt → code comment.

- **`[V]` verified** against a primary source → hard-coded rule
- **`[E]` evidenced** by a disclosed-methodology study → hard-coded rule
- **`[M]` mixed** — secondary consensus, no primary confirmation → a **prior the system tests**,
  stored as a posterior with a credible interval and n. Never a fact.
- **`[F]` folklore** — no evidence, or contradicted → **excluded entirely.** Not a weak rule, not a
  low-weight prior, not a comment that hedges. Gone.

**Never launder an `[M]` into a fact.** The most likely way this project fails is a folklore or
unconfirmed claim getting promoted to certainty somewhere in that chain, after which the system
optimizes confidently toward something that was never true.

Specific traps, all checked directly in the brief:
- Banned-hashtag lists are `[F]`. No platform has ever published one. Build no blocklist from them.
- Hook percentages ("70% decide in 3 seconds") are `[F]`. Do not encode the numbers.
- "Account warming" is `[F]`. Every source describing it sells warming services.
- "0 to 10K in 30 days" case studies are `[F]`. Measure time-to-traction from our own cohort.
- "Sends is the #1 IG signal" is `[M]`. Encode as "top-tier signal to track", never the rank.
- Higgsfield tier pricing is `[M]` and needs live verification (SPIKE-001).

## The twelve invariants

These are not preferences. They are what keeps this system from being dangerous or self-deluding.
Full text with verification contracts: `.planning/REQUIREMENTS.md`.

1. **REQ-001 — Idempotent publishing.** Content gets a UUID at creation. The publish tool checks
   `publications` for `(content_id, channel)` before any platform API call, and that check lives in
   a `PreToolUse` hook, not a prompt. Outbox pattern: intent-to-publish is written in the same
   transaction as approval. Double-posting must be structurally impossible, proven by a test that
   simulates a crash between the platform call and the local record.

2. **REQ-002 — AI disclosure is always set.** Every published item sets the platform's AI-disclosure
   flag and carries C2PA metadata embedded at generation. Never build logic that hides or minimizes
   AI use. Non-disclosure is the only documented distribution penalty in this space — no platform
   penalizes content for *being* AI-generated, but TikTok penalizes hiding it.

3. **REQ-003 — No automated outbound engagement.** Replies to comments on our own posts are fine.
   Automated liking, following, or comment-spraying is an explicit, enforced platform violation.
   Do not build it, ever, even if asked in a later session.

4. **REQ-004 — Nothing is scored before its maturation window closes.** 10 days TikTok, 3 days
   Instagram. An earlier reading may trigger a safety pull, never a strategy change.

5. **REQ-005 — No strategy change below the evidence threshold.** ~20–30 observations of the
   relevant attribute, computed from that attribute's own observed variance, not a hardcoded
   constant. A single bad post never triggers a rewrite.

6. **REQ-006 — Learnings are posteriors, not claims.** Every playbook entry stores a posterior
   probability, credible interval and n. Below ~80% posterior it is a hypothesis under test, not a
   rule in force. No code path may read a playbook entry as a boolean.

7. **REQ-007 — Agents never grade themselves.** Growth & Analytics scores every post and every
   agent. Self-assessment never triggers a change; measured external KPIs do. Reflection explains
   *why*, after the data already said *what*.

8. **REQ-008 — `config/invariants.yaml` is read-only to the agents this system RUNS.** It holds
   brand voice, legal constraints, KPI formula structure, evidence thresholds, the exploration floor
   and the spend cap. **Amended 2026-09-23:** the *build harness* — a supervised Claude Code session
   like this one — may now edit it, because every edit it makes lands in a diff a human reads. The
   *runtime* agents still may not, enforced two layers deep in code, and that is the population the
   invariant was written about: an unattended agent that reads a `spend.refused` finding at 3am and
   reaches for the nearest fix. **The permission was the control, so the control moved:**
   `tests/test_governance_baseline.py` pins every breaker value, so changing one is a deliberate,
   committed act. Cadence flags are deliberately unpinned. If a *runtime* agent can write this file,
   the governance model is decorative.

9. **REQ-009 — Spend is capped in code.** Every LLM and generation call writes to `cost_ledger`
   tagged by asset and agent role. A guard function checks the rolling sum before launching any
   stage and refuses past the cap. Plus `max_budget_usd` per query and caps on
   `CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH` and `CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS`.

10. **REQ-010 — Unattended means `dontAsk`.** Explicit allowlists. Never `default` — a headless
    agent stalls forever waiting for a callback nobody answers. Never `bypassPermissions` for
    anything with external side effects. Publish, spend and delete are hook-gated, **not**
    allowlisted (allowlisted tools skip the permission callback entirely, which would bypass the
    gate).

11. **REQ-011 — Every strategy contains falsifiable hypotheses.** A strategy object with no
    disconfirmable, KPI-tied, time-bounded claim fails schema validation — rejected by the schema,
    not by review. This is the structural defense against generating plausible strategy prose
    forever.

12. **REQ-012 — The exploration floor is a calendar quota.** 15–25% of weekly posts use attribute
    combinations the model is not confident about, allocated as explicit slots — not left to
    sampling-algorithm discretion that can be quietly starved as confidence grows. Diversity entropy
    tracked with a floor that triggers novelty injection. Also a **compliance** control: template
    convergence is what Instagram's originality push actually targets.

REQ-013 … REQ-032 in `.planning/REQUIREMENTS.md` extend these — identity isolation, crash resume,
token rotation, selector self-heal, the five QA gates, the learning-loop guardrails, the TikTok
audit track.

## Stack — decided, do not revisit

Python. Claude Agent SDK. **Supabase Postgres** as the system of record (see the deviation note
below). APScheduler plus an explicit state machine in
`pipeline_runs`/`pipeline_stages` — durability lives in the database, not the scheduler. FastAPI +
HTMX + Jinja2. Telegram bot for approvals. Tailscale. NSSM for the Windows service. A machine-scoped DPAPI store for secrets (deviation 3 below). ~~Higgsfield official Python SDK (`higgsfield-client`) for video~~ → **Higgsfield Studio via MCP/CLI (deviation 5 below, operator 2026-09-01)**. Nano
Banana Pro for images — ~~Seedream 4.5~~, see deviation 5. nodriver for scraping, in a separate worker process — **⚠ it does not currently import on this project's Python; see the SPIKE-003 note below.** Pillow or Satori for
compositing, ffmpeg for video, Whisper locally for transcription. Pydantic for all structured output.

### Deviations from Brief §B4, operator-approved 2026-08-24

The brief is still the source of truth for *reasoning*. These three points override its
*conclusions*, and only these three. Everything else in §B4 stands.

1. **Supabase Postgres replaces SQLite WAL** as the system of record. The brief rejected Postgres;
   the operator overrode it. Rationale: it answers the desktop-vs-VPS question §B4 itself left
   open — the DB survives Windows Update reboots and is readable without Tailscale. Consequences to
   design around: network latency per query (batch reads, do not chatter per row), Postgres
   full-text instead of FTS5, and no single-writer simplification — concurrency is now explicit.
   **Supabase is storage, not a runtime.** The orchestrator, scheduler and scraper still run
   locally. Do not move pipeline execution into Edge Functions or use `pg_cron` as the scheduler.
2. **A Vercel-hosted public site** ships in Phase 1: landing, Privacy Policy, Terms of Service, and
   an OAuth `/callback` route. This is not audit paperwork — TikTok rejects non-HTTPS redirect URIs,
   so OAuth cannot complete even once without it (verified in SPIKE-002). Vercel hosts the site
   only; serverless timeouts make it wrong for pipeline work.
3. **Secrets are machine-scoped, and the service runs as LocalSystem.** The brief chose `keyring` →
   Windows Credential Manager, which is DPAPI in *user* scope, so only the storing account can read
   a secret — forcing the service to run as the operator and requiring that account to have a
   password. It does not have one: this machine is Windows Hello-only
   (`DevicePasswordLessBuildVersion = 2`), and the service logon failed twice with "user name or
   password is incorrect" before the cause was found. Secrets now live in
   `C:\ProgramData\media-system`, ACLed to SYSTEM, Administrators and the operator, so **no
   credential appears in the service configuration at all** — one fewer secret than the original
   design, not one more. Trade-off and its limits: `ops/secrets.py`. Read it before changing the
   store.
3b. **`claude.exe` is resolved, never left to PATH (2026-09-11).** Every `generate` stage under the
   NSSM service died with `CLINotFoundError` while the identical call from an interactive shell
   worked: the SDK finds the CLI on PATH, and it is installed under the operator's profile
   (`.local\bin`), which is on the operator's PATH and not on LocalSystem's. **This is deviation 5's
   kind of problem, not deviation 3's** — SYSTEM holds FullControl on the file and its directory
   (ACL-verified before building anything), so it is user-scoped by LOCATION, not by encryption, and
   handing the SDK a path is enough. The two look identical in the error message and only one is
   solved that way. `ops/cli_path.py` DISCOVERS it rather than requiring the service to be
   configured, for deviation 3's reason — a service that must be re-edited whenever an installer
   moves a file breaks silently at 3am — and it globs `C:\Users\*` rather than expanding
   `%USERPROFILE%`, which under LocalSystem resolves to the one profile the CLI is guaranteed not to
   be in. `agents/options.py` sets `cli_path` at the single construction site. An npm `.cmd` shim is
   refused explicitly, since the SDK will not run one. **Still unproven: the SYSTEM side** —
   `ops/canary_cli_as_system.py` carries the four commands and needs elevation.

4. **Connectors are deferred behind ports.** Every external system sits behind an interface with a
   contract-grounded fake — request/response shapes copied from real API docs, with failure modes
   configurable. Swapping in a live adapter is a transport change and nothing else. Precedent:
   SPIKE-002's `live_tiktok.py` reuses the same `TokenStore` proven against the mock.

5. **Generation goes through Higgsfield STUDIO via MCP/CLI, not the Cloud API SDK.** Operator,
   2026-09-01. The stack line above named `higgsfield-client`, the official Python SDK for the
   Cloud API at `cloud.higgsfield.ai`. The operator has a purchased **Studio** (consumer)
   package instead and drives it through the MCP connector (`https://mcp.higgsfield.ai/mcp`) or
   the CLI (`npm i -g @higgsfield/cli`); Claude Code is a supported client for both. SPIKE-001
   CONFIRMED the brief's Plus-tier floor on that product — €47/mo annual, 1,200 credits.

   Three consequences, and the third is not yet solved:
   - **Do not build against `higgsfield-client`.** It is the wrong product's SDK.
   - **"Unlimited" model perks do not apply.** Higgsfield states plainly that unlimited and free
     generations are unavailable on MCP/CLI, so automated generation always draws fixed credits.
     Cost models must use the per-model credit table, never the unlimited tiers.
   - **Credential ACCESS is solved; credential LIFECYCLE is not.** Measured 2026-09-02, not
     assumed. `higgsfield auth login` writes plaintext JSON to
     `C:\Users\<operator>\.config\higgsfield\credentials.json`, and a SYSTEM-run canary
     confirmed LocalSystem can read AND parse it — the ACL grants SYSTEM FullControl. It is
     user-scoped by LOCATION, not encryption, so this is NOT the DPAPI wall deviation 3 hit;
     pointing the CLI at that path is enough. **What remains open is REQ-015's actual failure
     mode:** the file holds a 24-HOUR access token plus a refresh token and the CLI rewrites it
     in place. If the refresh rotates single-use, a crash mid-rotation loses the account until
     a human re-authenticates in a browser, and an in-place file write gives no transactional
     guarantee. Answer that before Phase 3 designs generation around it; the write-ahead marker
     in `connectors/tiktok_oauth.py` is the built, crash-proven pattern if it does rotate.
     Model choice is also live: the stack named Seedream 4.5, but the vendor now lists
     Seedream 5.0 Lite while the SDK example uses `seedream/v4`. Resolve against the live model
     list; do not pin a version from memory.

**TikTok publishing adapter — DECIDED 2026-08-25 (D-29): `bridge`.** Phase 2 publishes through a
provider's pre-approved app (Zernio ~$6/account or Ayrshare $149/mo, both `[M]` — verify live).
This buys public posting with no audit wait and keeps the revenue account off an automatable
browser session, so **REQ-013 stands unamended**. `api` remains the endgame once REQ-032's audit
clears; D-10's port contract makes that swap a transport change. `browser` is rejected — it
collapses the Brief §A2 requirement that the publishing identity have no browser fingerprint
surface. **One gate before Phase 2 wires it:** confirm the provider exposes the platform
AI-disclosure flag through its API. REQ-002 is an invariant — a provider that cannot set it
disqualifies itself, regardless of price.

**SPIKE-003 note — `nodriver` does not import on Python 3.14 (measured 2026-09-02).** `nodriver`
0.50.3 fails at import with a `SyntaxError`: a raw `0xB1` byte in `nodriver/cdp/network.py` with no
encoding declaration. Upstream issue #2293, open since 2026-02 and still unfixed two releases later;
independently confirmed, not taken on trust. A one-line encoding declaration fixes it, so this is a
patch rather than a re-decision — **but do not plan Phase 4 assuming the decided scraper works out
of the box.** `camoufox` 0.5.5 and `zendriver` 0.16.0 both import clean on 3.14.3; `zendriver` is a
`nodriver` fork that exists because upstream restricts contributions, and it is **AGPL-3.0**, which
is a licensing decision this project has not made. Full detail and the live-measurement protocol:
`.planning/spikes/003-scraper-viability/README.md`.

**Rejected deliberately in Brief §B4** — do not add without arguing it explicitly first: Celery,
Temporal, Prefect, Dagster, Redis, any vector database, React or any frontend framework,
Docker, WSL2, LangGraph, Midjourney, message brokers.

**Model assignment — ONE MODEL RUNS THE WHOLE ROSTER, operator 2026-09-14.** **Opus 5 for every
roster agent** — CMO, SMM, Growth, Copywriter, Art Director, Designer, Video Producer, Community
Manager. Haiku 4.5 stays on all classification, tagging, moderation and the QA gates: those are not
roster agents and keep their own constants (`research/tagging.py`, `generation/qa_gates.py`,
`sandbox/gates.py`).

**Exception, operator 2026-10-06: the COPYWRITER runs on Sonnet 5.5** (`SONNET_MODEL`, verified by a real
call with a bad-id control). It is a per-post role and was ~$0.90 a caption on Opus 5, most of a post's
model spend. Every other roster agent stays on Opus 5.

Two ids survive in `agents/roster.py` with no call site, each asserted unused by a test: `FABLE_MODEL`
(the CMO's tier from 2026-09-11 until 2026-09-14) and `OPUS_46_MODEL` (a short-lived tier for the five
execution roles). Both are kept rather than deleted for the same reason — each was VERIFIED by a real
call with a deliberately bad id as the control, and re-establishing that costs a live call. The tests
are what stop an unused constant quietly acquiring a user.

**`CMO_MAX_BUDGET_USD` moved 2.00 → 3.00 with that change**, and the reasoning is worth keeping: 2.00
was a HEDGE, chosen because the CMO was alone on an unpriced model while every other ceiling had been
rescaled by a known Opus list-price ratio. With the CMO on Opus there is no unpriced model left, so it
aligns to `SMM_MAX_BUDGET_USD` and `CRITIQUE_MAX_BUDGET_USD` — same model, and the CMO's portfolio
prompt is the largest of the three. **Still not a measurement:** no CMO call has been measured on any
model. The asymmetry is why aligning up is the safe direction — a ceiling set too low kills the whole
cascade at its first call, while one set too high costs nothing, because REQ-009's rolling-sum breaker
is what actually caps spend.

The previous table (Sonnet for CMO/SMM/Copywriter/Growth, Haiku for Art Director/Video Producer,
Opus reserved for quarterly resets) is superseded in full. `agents/roster.py` now OWNS the agent
model strings rather than importing them from call sites, and `generation/copy.py` reads the
copywriter's tier off `spec_for` — before that inversion the roster could say Opus while every
caption in the system was still written by Sonnet.

Two things this change dragged with it, both recorded where they live: the per-call `max_budget_usd`
ceilings were all calibrated against Sonnet and Haiku measurements and would have refused every
Opus call, so they were rescaled by list-price ratio (`strategy/cascade.py`, `strategy/cmo.py`,
`generation/art_direction.py`, `community/replies.py`) — refusal thresholds, not forecasts, and no
Opus or Fable call has been measured yet. All three model ids were then **verified by a real call**
(with a deliberately bad id as a control, to prove the probe could tell the difference) — and that
probe found that a trivial one-turn call costs more than $0.05 through this SDK on every one of
them, so the ceilings are bounded from below by SDK overhead rather than by prompt size.

**The CMO on a non-Anthropic model is not reachable through this stack.** The operator asked for
"openai astra" on 2026-09-11. Every roster model string is handed to `ClaudeAgentOptions(model=...)`,
which routes through Claude Code and serves Anthropic models only — `astra`, `openai-astra` and
`gpt-5` each returned `unrecognized_model` from a real call, the same error a deliberately fake
Claude id gives. Reaching one would mean a second transport behind the agent port: a paid service
outside the brief, and an ask-first item. The CMO stays on an Anthropic model until that is decided
(Opus 5 since 2026-09-14; it was Fable 5 when this paragraph was written).

Structure every prompt static-content-first, variable-content-last so caching actually helps.

**Creative skills route through `docs/SKILL_ROUTING.md` (2026-10-06).** Third-party creative skills
(vyral, marketingskills `social`, humanizer, the brand-voice method) are DISTILLED into
`config/assets/guides/_shared/craft.md` and `config/assets/guides/<asset>/voice.md`, injected by
`guides.craft_block` below the operator playbook. They are never executed by the runtime and never
carry performance numbers. Pins and audit trail: `vendor/LOCKFILE.md`. What-works questions go to
the learning loop via `/creative-intel` (`learning/creative_intel.py`), never to a second scorer.
Organic only until a UA pipeline exists; the Meta ads token is stored for that and is read-only by
policy.

**UGC format family, gated on `content_attributes.template_id = 'ugc'` (operator 2026-10-26).**
People on camera, playing and reacting in social scenes. `generation/ugc.py` is the gate; read its
docstring before touching any of this. For a `ugc` item ONLY: it skips the drawn/cut/template/
motion/treated lanes and is built by the art-directed lane; the Art Director gets
`art_direction._UGC_DIRECTION_CHARTER` (derived from the standing charter at import with the
"NO FACES IN VIDEO" sections replaced -- it raises at import if the spans drift), plus the family
playbook `config/assets/guides/_shared/ugc-video.md` and a scope note on `topics_off_limits`; the
minor-word scan accepts in-laws and explicitly adult relatives; the copywriter gets `ugc.COPY_NOTE`;
and `generation/sfx.py` mixes beat effects (hook/transition/payoff/CTA, `config/assets/sfx.yaml`,
Mixkit) AFTER the soundtrack. Selection: each asset's `ugc_video` block (share of eligible video
items); forcing: `python -m ops.mark_ugc`. **Not lifted, deliberately:** the vision safety gate,
compliance filters, REQ-002 disclosure, the real-capture screen rule, REQ-026 audio rights, the spend
cap. A generated person plays a scene and never testifies. Evidence: `research/ugc-virality-brief-
2026-10.md`; wiring: `docs/UGC_INTEGRATION.md`; tests: `tests/test_ugc_family.py`, `tests/test_sfx.py`.

**`story_type`, the seventh categorical attribute (migration 038, 2026-10-28).** Reel story types
from Meta's Reels playbook (`config/story_types.py`; craft in `reels.md` G), scored per brand like
`hook_type`. It is NESTED in the video lane, which drives three non-obvious rules: the allocator
draws the six-column design unchanged (`ChannelVocabulary.design_columns`) and assigns story types
to video slots in its own balanced pass, `none` on stills; the correlation audit measures its pairs
on video rows only (`strategy.correlation.NESTED_COLUMNS`); and `none`/`unspecified` are
NON-LEVELS, so the fold and the bandit skip them. **Only the art-directed lane builds it.** The
cut, motion and treated lanes reset it to `unspecified` (`generation.story_type_not_built` event),
so today most brands' reels record no story type, and that is accurate.

**Facebook group share queue (migration 039, 2026-10-29).** The system picks groups, fetches the post
URL from Zernio and writes an intro; a HUMAN shares from a Telegram card or the dashboard's `/shares`.
**Never automate the share itself** (browser bot, extension, Playwright): Meta removed the Groups API in
v19, and automated access breaks Meta's Terms as well as REQ-003/REQ-013/D-29. The operator asked twice;
the answer stands. Share taps are new callback verbs (`share_done:`/`share_skip:`/`share_declined:`)
handled inside `publish/orchestrator`'s two getUpdates consumers, never a second poller. Caps, rotation and
the "mark and keep" scoring decision: `publish/share_queue.py` and `.planning/PLAN-facebook-group-share-queue.md`.

**Engagement audit (2026-10-30).** The provider's `comments` metric counts our OWN first comment (the
install link), so it is never engagement: scoring reads audience comments from `own_post_comments`
(`learning.scoring.AUDIENCE_COMMENTS_FIELD`), filled by the live Zernio comment transport
(`community/zernio_comments.py`, own comments dropped). The reward is 0.9 engagement COUNT + 0.1 reach
(`COMPOSITE_SIGNAL_WEIGHTS`; operator 2026-11-24, "any likes shares or comments" -- reach stays
only as the tie-breaker and cannot go to zero). Replies run in `dry_run`
until the operator flips `comment_replies.mode` in invariants. Follower counts are read daily from Zernio
`GET /v1/accounts`. Compound `time_block` labels are parsed to hours (`strategy.allocator`); they had all
posted at 13:00. `community/first_comment_check.py` verifies every FB/IG post's link comment landed and
re-posts it once; ClickBid's went missing for 4 days behind a Facebook identity checkpoint (error 368),
which only the operator can clear in the app. `attribution.comment_pointer` adds the "link is in the first
comment" caption line (ClickBid).

**Cross-brand family pooling of hooks and topics (migration 041, operator 2026-11-25).** Exact-label
pooling did almost nothing for `hook_type`/`topic_cluster` (39 hook labels across 6 brands, 6 shared; 46
topics, 1 shared), so each label now belongs to a FAMILY from the closed list in
`config/learning_families.yaml`, stored in `attribute_families`. The SMM declares families for labels it
invents (`ChannelVocabulary.hook_family`/`topic_family`, written by `strategy.insert_strategy`); the
operator's backfill is never overwritten by it. `read_pooled_posterior` borrows from family siblings at
`pooling_family_factor` (0.5, pinned; x the genre factor across genres), only into the part of the
`pooling_shrinkage_k` cap exact labels left, and never into `n_obs`, so REQ-005/006 see no borrowed data.
Factor 0 == the old reader, byte for byte. The family claim is `[M]`: the learning stage reports
`family_coherence` / `learning.family_incoherent` **report-only until ~2026-12-25**, then the operator
decides. Plan: `.planning/PLAN-cross-brand-family-pooling.md`; tests: `tests/test_family_pooling.py`;
preview: `python -m ops.family_pooling_preview`; seed: `python -m ops.seed_attribute_families --apply`.

## Build order is not negotiable

Phases 1–7 in `.planning/ROADMAP.md`, verbatim from `GSD_KICKOFF.md` §4.

**The publish path (Phase 2) is proven end to end before anything upstream of it is built.** A
system that generates beautiful content it cannot publish is worth nothing, and every phase after
it is easier to debug once posting is proven. **The learning loop (Phase 6) is last** because it
needs accumulated real data to be anything other than untested code.

Cost discipline while building: stages 3–5 run several times a week per channel and must be
deterministic workflows calling specialists as bounded functions — **not** open-ended agent
deliberation per post. Multi-agent deliberation is for stages 1–2, which run weekly and monthly.
Getting this wrong makes cost scale with post volume × 15.

## Ask first / just do it

**Ask before:** adding a paid service not in the brief; changing phase order; anything the brief
flagged as needing live verification (Higgsfield per-model credit costs, exact platform metric
names); or if a platform API behaves differently from Brief §A1 — that section is verified, but it
describes APIs that change.

**Just do it:** tests, refactors, logging, error handling, library-level choices inside the decided
stack, and anything `/gsd:plan-phase` surfaces as necessary that does not contradict the stack, the
invariants, or the locked decisions.

**If something in the brief looks wrong, say so and cite what changed your mind. Do not silently
deviate.**

## Open items

- ~~**Desktop-only vs a $6–12/month VPS control plane**~~ **DECIDED 2026-11-24: desktop-only**
  (operator). State-machine resume is therefore mandatory, not nice-to-have: Windows Update will
  reboot the machine without asking. Do not propose a VPS again unless the operator raises it.
- **Oliver's video lane: DECIDED 2026-11-24, not built** (operator). `oliver-vip-gin` stays
  without a video lane; do not build one unless the operator asks.
- ~~**Per-asset budget allocation** — blocked on the asset roster existing.~~ **RESOLVED for the
  first asset 2026-09-01:** `monthly_budget_cap: 500 EUR` in `config/assets/ginrummysuper.yaml`.
  Still open for every asset added later.
- ~~**The asset roster itself** (Brief §B8 schema) — blocks the first real cycle.~~ **BUILT
  2026-09-01 — this line was stale for a week and actively misled a session on 2026-09-08 into
  reporting that no roster existed. Corrected then.** The first asset is fully specified at
  `config/assets/ginrummysuper.yaml` (839 lines, §B8 schema) and seeded: `assets.id=6`,
  `channels.id=4` Instagram, `channels.id=5` Facebook. Competitors are researched and
  handle-verified against publishers' own pages, never guessed — §B8 rightly calls that the
  highest-leverage input in the system. **What is still missing is narrow and named in the file
  itself:** the brand SPEC (`visual_identity.still_needed` — logo lockups, full palette with usage
  rules, type stack with social licence scope), which blocks Phase 3 compositing; and the per-post
  Singular links (`north_star_metric.status: SOURCE_IDENTIFIED_NOT_YET_WIRED`), which sit on the
  critical path to TikTok via D-51. Adding a SECOND asset is still real work and still unstarted.
- **The TikTok audit** — 3–6 weeks, needs a public site with linked Privacy Policy and ToS on the
  exact registered domain. Since D-29 it **no longer gates first publish** — the bridge provider's
  audited app does — but it still gates owning our own publishing path, so it runs in parallel from
  day 1. Tracked as REQ-032.

## Standing rules

- Anything you say or write to Dan (the Chairman) addresses him as "Master", never "Dan" (his rule, 2026-12-03). Records, quotes and citations may keep his name.
