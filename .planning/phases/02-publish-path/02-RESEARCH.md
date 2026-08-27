# Phase 2: Publish path - Research

**Researched:** 2026-08-27
**Domain:** Third-party social publishing bridge (Zernio) for Instagram/Facebook/TikTok, idempotent outbox publishing, object storage delivery, continuous metrics collection
**Confidence:** MEDIUM-HIGH (stack and in-repo architecture: HIGH; two genuinely unresolved requirement-vs-bridge tensions surfaced this session keep overall confidence from being HIGH — see Open Questions 2 and 3)

<user_constraints>
## User Constraints (from CONTEXT.md)

### Locked Decisions

**Bridge provider and channel coverage**

- **D-30:** Zernio is the bridge provider. Decided on the invariant gate, not on price. Zernio
  exposes `video_made_with_ai` (boolean) *and* `GET /accounts/{accountId}/tiktok/creator-info`
  returning `privacyLevels`, `postingLimits`, `commercialContentTypes`, plus TikTok's own privacy
  enum (`PUBLIC_TO_EVERYONE` / `MUTUAL_FOLLOW_FRIENDS` / `FOLLOWER_OF_CREATOR` / `SELF_ONLY`).
  Ayrshare was disqualified structurally: no `creator_info` endpoint at all, and its privacy
  vocabulary is its own rather than TikTok's. Zernio is also ~25x cheaper, a consequence not the
  reason. Reversibility: costly — the payload builder maps Zernio's field names and a provider
  swap means rewriting that map and every test asserting against it.

- **D-31:** One adapter carries all three channels through Zernio. On Meta the bridge buys *no
  audit relief* — Zernio has users connect their own Meta account via OAuth
  (`loginMethod=instagram_login`/`facebook_login`); Development Mode with owned accounts as
  Testers already unblocked that path for free. What the bridge buys on Meta is a single API
  surface. Consequence: REQ-029's "never link posts" must be enforced in our own payload builder.
  Reversibility: costly — undoing means building a direct Meta Graph adapter that does not exist.

- **D-32:** Visibility is probe-then-trust. The adapter is pinned to `SELF_ONLY` in code until one
  `PUBLIC_TO_EVERYONE` post is verified as actually publicly visible from a logged-out view.
  Passing flips a stored flag, not a code path. Zernio's audited-client claim is `[M]` — a vendor
  claim, not a primary source — and this probe is the test. Reversibility: reversible.

- **D-33:** A hand-written narrow HTTP client, never a vendor SDK. Only `creator_info`, `publish`
  and the metrics read are written. Like, follow, comment and DM endpoints are never written.
  Zernio's per-account price bundles "inbox (comments + DMs)", so the same credential *can*
  engage — a vendor SDK would put that capability one import away. Reversibility: reversible, but
  re-examine REQ-003's tripwire scope before ever adding a vendor SDK.

**Media delivery**

- **D-34:** Assets live in Supabase Storage. Constrained, not chosen freely — Zernio's Instagram
  docs require publicly-accessible, no-auth media URLs and expose no direct upload endpoint.
  Local-disk-plus-tunnel rejected outright. Research must size free-tier storage/egress rather than
  assume them. Reversibility: reversible — the URL is produced by one upload function.

- **D-35:** Public bucket, object key is the content UUID REQ-001 already assigns at creation.
  Stable forever. Signed URLs rejected — a publish that succeeded at call time and failed at fetch
  time is the worst failure shape for an unattended system to explain. Side benefit: a retried
  publish re-uploads to the same key, so the upload is idempotent by construction. Accepted cost:
  the raw asset is world-readable to anyone holding the URL, permanently. Reversibility: costly —
  published URLs are held by the platforms forever.

- **D-36:** Upload is an explicit step inside the publish path, not a separate pipeline stage, not
  a human action. Phase 3's generator later feeds the same path instead of a human. Reversibility:
  reversible.

- **D-37:** Asset bytes are kept indefinitely for now. No deletion path is built — `delete` is
  hook-gated and this phase has no caller for it. Revisit with a measured retention policy in
  Phase 7. Reversibility: reversible.

**Entry point and approval**

- **D-38:** A CLI submit command is the entry point. Writes the `content_items` row, assigns the
  REQ-001 UUID, hands off to the publish path. Fits the existing `ops/` module pattern.
  Reversibility: reversible.

- **D-39:** Telegram approval is the approval, and it opens the transaction. Reuses
  `notify/telegram.py`'s `request_approval(text, content_item_id)`. Auto-approval was rejected —
  the approval row would exist while encoding no decision. Known consequence: an unattended
  publish now blocks on a human; must be revisited when the calendar drives volume in Phase 5.
  Reversibility: reversible.

- **D-40:** Channels publish independently; a retry re-attempts only the failed channel. One
  approval covers the item; each channel gets its own intent and its own `publications` row.
  All-or-nothing rejected as a lie about the world — a TikTok post cannot be unpublished.
  Reversibility: reversible.

- **D-41:** One guard function; Phase 5's `PreToolUse` hook delegates to it rather than
  reimplementing it. REQ-001 as literally written names an enforcement point (`PreToolUse` hook)
  that does not exist in the path Phase 2 builds (no agent yet). Resolution: the REQ-001
  idempotency check and REQ-002 disclosure check live in **one** function the publish path calls
  unconditionally before any platform call; Phase 5's hook calls that same function. **Phase 2
  must also call `gates.register_gated_tool()` with its concrete publish tool name**, or REQ-010's
  deny-all silently stops covering it (the WR-07 failure shape). Reversibility: costly — Phase 5's
  hook is written against this function's signature.

**Metrics**

- **D-42:** Daily collection per live publication, from publish until the maturation window closes
  plus a margin, then tapering. A single terminal reading was rejected — a missed collection past
  Instagram's 90-day retention loses the number permanently. Reversibility: reversible.

- **D-43:** Gap detection is tiered by recoverability. A missed day is a warning while still
  backfillable; escalates to an alert when the loss becomes permanent or decision-relevant.
  **Constraint carried from Phase 1's CR-01:** the gap detector must check whether rows appeared,
  never whether the collector ran. Reversibility: reversible.

- **D-44:** `metrics_timeseries.metric_name` stores the provider's raw field name,
  source-prefixed (`tiktok.video_views`, `instagram.reach`) so names cannot collide. Any
  cross-platform notion is a mapping applied at read time. Normalizing on write was rejected on
  evidence-discipline grounds. Exact provider field names were unverified at discuss-phase time —
  see this document's Architecture Patterns and Code Examples for what this session found.
  Reversibility: one-way — rows already written under a naming scheme cannot be re-derived if the
  raw name was discarded.

- **D-45:** Honor whatever rate-limit signalling the bridge exposes; record the gap in
  REQUIREMENTS.md rather than quietly passing a weaker test. Through Zernio, Meta's
  `X-Business-Use-Case-Usage` header goes to Zernio, not to us. Resolution: parse and honor
  Zernio's own rate-limit signalling, and if Zernio surfaces the upstream header, honor that too.
  **Amend REQ-016** with this reasoning. Reversibility: reversible.

### Claude's Discretion

The operator chose the recommended option in all sixteen questions, so nothing was delegated
explicitly. Standing discretion under `CLAUDE.md`'s "just do it" clause: tests, refactors,
logging, error handling, and library-level choices inside the decided stack.

### Deferred Ideas (OUT OF SCOPE)

- Approval at volume (D-39 blocks on a human; Phase 5 must revisit).
- Measured retention policy for asset bytes (D-37; Phase 7, with volume data).
- Our own `api` adapter for TikTok (endgame once REQ-032's audit clears; operator track, runs in
  parallel from day 1, **not Phase 2 work** — but see Open Question 1 below, which finds that a
  *different* piece of direct-TikTok work — the token-rotation proof — is not deferred).
- Pointing `zarzilla.com` at the Vercel project (gates filing our own audit, not urgent since D-29).
- Desktop vs VPS compute (operator's call, not a Phase 2 decision).
- Packaging the spikes (`/gsd:spike --wrap-up`; housekeeping).

</user_constraints>

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| REQ-001 | Idempotent publishing — UUID at creation, outbox pattern, structurally impossible double-post | `db/outbox.py`'s `begin_intent`/`clear_intent`/`pending_intents` already built and proven (D-12/13/14); `publications.idempotency_key UNIQUE` [VERIFIED: db/migrations/002_full_schema.sql:415-440]; D-40's per-channel independent retry; D-41's combined guard function — see Architecture Patterns |
| REQ-002 | AI disclosure always set on every published item | Zernio's `isAiGenerated` confirmed to cover Instagram feed/Reels/Stories/**carousels** [CITED: docs.zernio.com/platforms/instagram]; TikTok's `video_made_with_ai` confirmed to exist but **photo-post applicability unconfirmed** (Must Verify #2, carried); **Facebook has no confirmed disclosure field at all — new gap, see Open Question 2** |
| REQ-003 | No automated outbound engagement | D-33's hand-written client (creator_info/publish/metrics-read only); `zernio-sdk` PyPI package independently flagged SUS this session, reinforcing the decision — see Package Legitimacy Audit |
| REQ-015 | Token lifecycle with transactional rotation, pre-flight auth check | **Major finding this session: Zernio owns the TikTok OAuth relationship for the actual publish path — we never hold a TikTok token there.** REQ-015/Success-Criterion-4 is satisfied by a *separate* work item: completing SPIKE-002 Half B. See Open Question 1 and Architecture Patterns |
| REQ-016 | Metrics pulled and persisted continuously, gap surfaced not silent | Zernio's `GET /analytics/get-analytics?postId=...` confirmed to support per-post metrics [CITED: docs.zernio.com/analytics/get-analytics]; D-42/43/44 cadence and storage convention; D-45's rate-limit amendment |
| REQ-029 | Facebook redistribution only, never link posts | Zernio's Facebook payload shape uses `mediaItems`/native upload with no documented link-post type [CITED: docs.zernio.com/platforms/facebook]; enforcement is payload-builder-level per D-31 |
| REQ-032 | TikTok audit readiness — SELF_ONLY until audit/probe passes | D-32's probe-then-trust; Zernio's `creator-info` `privacyLevels` field; existing `fake_tiktok.py` SELF_ONLY-default precedent |

</phase_requirements>

## Project Constraints (from CLAUDE.md)

Directives the planner must verify every Phase 2 task against:

1. **Evidence tagging discipline is load-bearing.** `[V]`/`[E]` become hard rules, `[M]` becomes a
   tested prior (never a fact), `[F]` is excluded entirely. This document tags every claim
   `[VERIFIED: source]` / `[CITED: source]` / `[ASSUMED]` per the GSD contract, and preserves the
   project's own `[V]`/`[M]` tags inline where a claim originates in REQUIREMENTS.md or the brief.
   **Zernio's audited-client claim and its pricing remain `[M]`** — do not let planning language
   upgrade them to fact.
2. **REQ-001 idempotency**, **REQ-002 disclosure**, **REQ-003 no engagement** are non-negotiable
   invariants, not preferences — see Phase Requirements table above.
3. **REQ-010 permission discipline**: `dontAsk`, explicit allowlists, publish/spend/delete
   hook-gated and **absent from every allowlist**. D-41's guard function is Phase 2's enforcement
   point; `gates.register_gated_tool()` must be called with the concrete tool name.
4. **Stack is decided — do not revisit.** Python, Supabase Postgres via the D-05 chokepoint,
   APScheduler, Telegram, machine-scoped DPAPI secrets (`ops/secrets.py`), ports-with-fakes
   (D-10). Phase 2 introduces **no new dependency** — see Standard Stack.
5. **Connectors are deferred behind ports** (Brief §B4 deviation 4). The Zernio adapter must
   satisfy `PublisherPort` as a structural `Protocol`, not a subclass, matching the existing
   TikTok fake's pattern.
6. **Rejected deliberately, do not add without arguing it first:** any vendor SDK for
   publishing (Celery/Temporal/etc. are not relevant to this phase, but the vendor-SDK rejection
   is — `zernio-sdk` exists on PyPI and must not be installed, per D-33).
7. **Ask first** if a platform API behaves differently from Brief §A1, or before adding any paid
   service not already in the brief. Zernio's cost is already anticipated (D-29/D-30); no new
   "ask first" trigger there unless a paid tier beyond the free-2/$6-per-account structure is
   needed.
8. **`config/invariants.yaml` is read-only to agents** — not directly touched by Phase 2 (no
   agents exist yet), but no Phase 2 code may write to it.

## Summary

Phase 2 builds the first genuinely external-facing capability in the system: a hand-written post
travels from a CLI submit command, through Telegram approval (which opens the REQ-001
transaction), through a single Zernio-backed `PublisherPort` adapter, to Instagram, Facebook and
TikTok, and its metrics flow back daily into `metrics_timeseries`. Every architectural decision
was already locked in `02-CONTEXT.md` (D-30 through D-45); this research's job is to ground those
decisions in verified provider behavior so the planner writes concrete tasks instead of guessing
at request shapes.

**The single most important finding this session adds beyond CONTEXT.md: Phase 2 has two
independent TikTok work items, not one.** The Zernio-routed publish path (D-31) never touches a
TikTok access/refresh token — Zernio's own audited app owns that OAuth relationship entirely
(confirmed this session: "Your app authenticates with Zernio, while Zernio handles the TikTok
side" [CITED: zernio.com/blog/tiktok-posting-api], and Zernio's TikTok "Connect" button redirects
to TikTok's own OAuth consent page under Zernio's app registration [CITED: WebSearch synthesis of
Zernio product documentation, 2026-08-27]). Separately, `ROADMAP.md`'s Success Criterion 4 and
REQ-015's verification contract require exercising **real** TikTok refresh-token rotation twice —
this is satisfied by completing SPIKE-002 Half B (registering our own TikTok developer app, now
unblocked by Phase 1's live HTTPS `/callback` route), using the already-built
`live_tiktok.py`/`TokenStore` pattern [VERIFIED: `.planning/spikes/002-tiktok-round-trip/
CHECKLIST-human-steps.md`], **not** anything inside the Zernio adapter. These two tracks share the
generic `db/outbox.py` primitive but are otherwise unconnected code paths. See Open Question 1.

Second, this session's live documentation fetch resolved two of CONTEXT.md's five "Must Verify"
items with reasonable confidence (Instagram's photo-disclosure applicability, and Zernio pricing
tiers) and surfaced a **new** gap CONTEXT.md's discussion did not anticipate: Facebook (unlike
Instagram) has no confirmed AI-disclosure request field anywhere in Zernio's documentation, and
general research did not surface one in Meta's own organic-content API either — only an automatic
C2PA-manifest-detection mechanism that operates on the asset bytes, not a settable flag. This may
need the same "amend-and-record" resolution D-45 already applied to REQ-016's rate-limit header,
decided before code is written against a field that turns out not to exist. See Open Question 2.

**Primary recommendation:** build a single hand-written httpx-based Zernio client (per D-33),
route Instagram/Facebook/TikTok publish calls through it using the verified Zernio field names in
this document's Code Examples, use the already-pinned `supabase` Python package (not raw httpx)
for the D-34 Storage upload, and treat the TikTok token-rotation proof (REQ-015 / Success
Criterion 4) as a fully separate work item built on the existing `db/outbox.py` primitive and the
SPIKE-002 scripts, gated on the operator completing the TikTok developer-app registration
checklist.

## Architectural Responsibility Map

This system has no browser/SSR tier at all yet (Phase 7 is the first UI). The standard
Browser/Frontend-SSR/API/CDN/DB tiers are adapted below: "API/Backend" covers the orchestrator
process (our code), and "External Service" is added as a clearly-labeled extension for
third-party platforms this phase must call out to but does not own.

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| Idempotent publish orchestration (REQ-001) | API/Backend | Database/Storage | The outbox primitive and the UNIQUE constraint are the actual enforcement mechanism; the orchestrator process calls them |
| AI-disclosure enforcement (REQ-002) | API/Backend | — | The payload builder + D-41 guard function own this; no platform UI is involved |
| Instagram/Facebook/TikTok publishing | API/Backend | External Service (Zernio → platform) | Our code constructs the payload; Zernio is the transport; the platform is the ultimate destination — three hops, one of which (Zernio) we do not control |
| TikTok token-rotation proof (REQ-015, separate track) | API/Backend | External Service (TikTok direct OAuth) | This is the *only* place in Phase 2 where our own code talks to TikTok's OAuth servers directly, bypassing Zernio entirely |
| Asset storage/delivery (D-34/35/36) | Database/Storage | API/Backend | Supabase Storage is the tier that owns durability and public URL serving; our code only uploads and reads back the URL |
| Metrics collection (REQ-016/D-42-44) | API/Backend | External Service (Zernio analytics) | A scheduled APScheduler job in our process reads Zernio's analytics endpoint and writes rows — Zernio itself has no stake in our schema |
| Approval workflow (D-39) | API/Backend | External Service (Telegram) | The transaction boundary lives in our code; Telegram is purely the human-interface channel |
| Rate-limit backoff (D-45) | API/Backend | — | Reading Zernio's own headers and pausing is entirely our process's responsibility |
| Permission gating (D-41, REQ-010) | API/Backend | — | No agent exists yet in Phase 2, so this is a process-level guard function today, becoming a `PreToolUse` hook delegate in Phase 5 |
| No-automated-engagement (REQ-003) | API/Backend | — | Enforced by omission — the client module simply never implements like/follow/comment methods |
| Facebook link-post rejection (REQ-029) | API/Backend | — | Zernio's API shape does not structurally prevent a link post; our payload builder must |

## Standard Stack

### Core

| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| `httpx` | 0.28.1 (already pinned) | Hand-written Zernio HTTP client (D-33) and, if ported to production, the direct-TikTok OAuth client | Already the project's standard for external HTTP — `notify/telegram.py` established the "raw httpx, no vendor SDK" pattern this phase now repeats for Zernio |
| `supabase` | 2.31.0 (already pinned; **confirmed latest on PyPI this session** via `pip index versions supabase`) | D-34 Storage upload via `.storage.from_(bucket).upload(...)` | **Already pinned in `requirements.txt` specifically for this** — the comment reads: "Storage/Realtime only, for later phases. NOT the DB access path" [VERIFIED: requirements.txt] |
| `psycopg[binary]` | 3.3.4 (already pinned) | `db/outbox.py` writes, `publications`/`metrics_timeseries` rows | D-05 chokepoint, already established in Phase 1 |
| `pydantic` | 2.13.4 (already pinned) | Structured `post_info`/payload validation (REQ-030) | Already the project's structured-output standard |

**No new pip package needs to be added for Phase 2.** Every library the phase needs is already
pinned and installed from Phase 1's `requirements.txt` [VERIFIED: `.venv/Lib/site-packages`
confirmed via `pip show supabase`]. The SPIKE-002 scripts this phase must productionize
(`live_tiktok.py`, `token_store.py`) are "Pure stdlib throughout — `sqlite3`, `http.server`,
`urllib`" [VERIFIED: `.planning/spikes/002-tiktok-round-trip/README.md`]; porting them to
production should switch them onto `psycopg`/`httpx` for consistency with the rest of the
codebase, which still introduces no new dependency.

### Supporting

None. This phase deliberately has no "supporting" tier — see Don't Hand-Roll below for why the
temptation to add one (a Zernio SDK, a Supabase REST wrapper) should be resisted.

### Alternatives Considered

| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| Hand-written Zernio httpx client | `zernio-sdk` (official Python SDK, found on PyPI this session) | D-33 already rejected this deliberately for the REQ-003 tripwire reason. **Independently, this session's package-legitimacy check flags it SUS** — published 2026-08-27 (same day as this research), unknown download count [VERIFIED: `gsd-tools query package-legitimacy check`] — corroborating, not changing, the decision |
| `supabase` Storage client | Raw httpx against the Storage REST API (`POST {url}/storage/v1/object/{bucket}/{path}`) | Would match the "hand-written narrow client" philosophy, but `supabase` is *already* a pinned dependency Phase 1 earmarked specifically for Storage use — adding a second HTTP path to the same service is unwarranted duplication, not a REQ-003-style safety concern |
| Zernio (D-30, already decided) | Ayrshare | Already disqualified structurally in D-30; not reopened here |

**Installation:**
```bash
# Nothing new to install. Verify the existing pins are present:
.venv\Scripts\python.exe -m pip show supabase httpx psycopg pydantic
```

**Version verification performed this session:**
```
$ pip index versions supabase
supabase (2.31.0)
Available versions: 2.31.0, 2.30.1, 2.30.0, ... (100+ releases back to 0.0.3)
  INSTALLED: 2.31.0
  LATEST:    2.31.0
```
`supabase==2.31.0` is the current latest release — the Phase 1 pin has not gone stale.

## Package Legitimacy Audit

| Package | Registry | Age | Downloads | Source Repo | Verdict | Disposition |
|---------|----------|-----|-----------|--------------|---------|-------------|
| `zernio-sdk` | PyPI | Published 2026-08-27 (same day as this research) | unknown | `zernio.com` (marketing site, not a code host) | **SUS** (too-new, unknown-downloads) | **Never used** — D-33 already rejected any Zernio SDK; this independently corroborates the decision. Not installed, not referenced in any plan |
| `supabase` | PyPI | Release `2.31.0` published 2026-06-04; package itself has 100+ historical releases back to `0.0.3` | unknown (gate signal gap) | `github.com/supabase/supabase-py` [VERIFIED: `pip show supabase` → `Home-page`] | SUS per automated gate (`unknown-downloads`, `no-repository` — a PyPI-metadata gap, not a real signal) | **Approved, override** — already pinned by Phase 1 specifically for Storage, confirmed latest release, long version history, well-known GitHub org. Not a new install this phase introduces |
| `httpx` | PyPI | Current release `0.28.1` (2024-12-06) | unknown (gate signal gap) | `github.com/encode/httpx` (correctly detected) | SUS per automated gate (`unknown-downloads` only) | **Approved, override** — already pinned since Phase 1, in active use in `notify/telegram.py`. Not a new install this phase introduces |

**Packages removed due to `[SLOP]` verdict:** none.

**Packages flagged as suspicious `[SUS]`:** `zernio-sdk` (informational only — never installed,
D-33 already forbids it categorically). `supabase` and `httpx` are automated-gate false positives
caused by a PyPI-metadata gap (the checker could not see download counts or, for `supabase`, the
repo URL that `pip show` resolves fine) — both are pre-existing, already-vetted Phase 1
dependencies, not new installs, so **no new `checkpoint:human-verify` task is needed** for either.

## Architecture Patterns

### System Architecture Diagram

```
                          ┌─────────────────────────┐
                          │   ops/submit.py (CLI)    │  D-38
                          │  writes content_items    │
                          │  row + UUID (REQ-001)    │
                          └────────────┬─────────────┘
                                       │
                                       ▼
                          ┌─────────────────────────┐
                          │ notify.telegram          │  D-39
                          │ request_approval(...)    │──── operator's phone
                          └────────────┬─────────────┘
                                       │ reply: Approve
                                       ▼
                    ┌──────────────────────────────────────┐
                    │  ONE transaction (REQ-001):           │
                    │  write approvals row + begin_intent   │  D-39 / db/outbox.py
                    │  (kind='publish', per channel, D-40)  │
                    └──────────────────┬─────────────────────┘
                                       │
                                       ▼
                    ┌──────────────────────────────────────┐
                    │  D-41 GUARD FUNCTION (called          │
                    │  unconditionally, before ANY          │
                    │  platform call):                      │
                    │   - REQ-001 idempotency check         │
                    │   - REQ-002 disclosure check           │
                    │  (Phase 5's PreToolUse hook will       │
                    │   delegate here — not reimplement)     │
                    └──────────────────┬─────────────────────┘
                                       │
                    ┌──────────────────▼─────────────────────┐
                    │  D-36 UPLOAD STEP (explicit, in-path)   │
                    │  supabase.storage.from_(bucket)         │
                    │    .upload(uuid_key, file,               │
                    │            {"upsert": "true", ...})      │──▶ Supabase Storage (D-34/35)
                    │  → public URL                            │    (public bucket, UUID key)
                    └──────────────────┬─────────────────────┘
                                       │  public URL
                    ┌──────────────────▼─────────────────────┐
                    │  Zernio publish call (ONE adapter,       │
                    │  D-31), per channel independently        │──▶ Zernio API ──▶ Instagram
                    │  (D-40):                                 │                 ──▶ Facebook
                    │   - creator_info() first for TikTok       │                 ──▶ TikTok
                    │   - build post_info per platform          │
                    │   - disclosure flag ALWAYS true            │
                    │   - SELF_ONLY until D-32 probe passes      │
                    └──────────────────┬─────────────────────┘
                                       │  platform_post_id (or PlatformError)
                                       ▼
                    ┌──────────────────────────────────────┐
                    │  clear_intent: persist publications    │  db/outbox.py
                    │  row + delete write_ahead_intents      │
                    │  marker, ONE transaction                │
                    └──────────────────────────────────────┘

  ── separate, independent daily job ──────────────────────────────────────
                    ┌──────────────────────────────────────┐
                    │  APScheduler daily metrics job (D-42)  │
                    │  GET Zernio /analytics/get-analytics    │──▶ Zernio (per-post analytics)
                    │    ?postId=<platform_post_id>            │
                    │  → write metrics_timeseries rows         │
                    │  → D-43 tiered gap detection              │
                    │    (checks ROWS APPEARED, not            │
                    │     "collector ran" — CR-01 precedent)    │
                    └──────────────────────────────────────┘

  ── separate, independent, operator-gated track (NOT the publish path) ───
                    ┌──────────────────────────────────────┐
                    │  Our own TikTok developer app           │  REQ-015 / Success Criterion 4
                    │  (client key/secret registered by       │  Satisfies SPIKE-002 Half B
                    │   the operator, redirect URI = Phase 1's │
                    │   live Vercel /callback route)           │
                    │  live_tiktok.py (spike) → production      │──▶ TikTok OAuth directly
                    │  module using db/outbox.py                │    (NOT through Zernio)
                    │  kind='token_refresh'                     │
                    └──────────────────────────────────────┘
```

### Recommended Project Structure

```
connectors/
├── ports.py                  # unchanged Protocol; see Pitfall re: creator_info() zero-arg
├── zernio_client.py          # NEW — hand-written httpx client (D-33): creator_info, publish, get-analytics only
├── payload_builders.py       # NEW — per-platform post_info construction; REQ-029/REQ-002 enforcement lives here
└── fakes/
    └── fake_zernio.py        # NEW — contract-grounded fake, extends FakeAdapterBase (D-08/D-09)

publish/
├── guard.py                  # NEW — D-41's combined REQ-001+REQ-002 guard function
├── upload.py                 # NEW — D-36's explicit Supabase Storage upload step
└── orchestrator.py           # NEW — the actual "publish one content item to N channels" driver (D-40)

metrics/
└── collector.py              # NEW — D-42/43/44 daily collector + gap detector

connectors/tiktok_oauth.py    # NEW (separate track) — production port of live_tiktok.py/token_store.py

ops/
└── submit.py                 # NEW — D-38's CLI entry point
```

### Pattern 1: The combined REQ-001 + REQ-002 guard function (D-41)

**What:** One function, called unconditionally before any platform API call, from both the Phase
2 CLI path and (later) Phase 5's `PreToolUse` hook.
**When to use:** Every publish attempt, with no exception path.
**Example (sketch — no live code exists yet for this function):**
```python
# publish/guard.py
def enforce_publish_invariants(
    conn: psycopg.Connection,
    content_item_id: int,
    channel_id: int,
    post_info: dict,
) -> str:
    """
    REQ-001 + REQ-002 combined gate. Returns the deterministic idempotency_key.
    Must be called unconditionally before any platform API call, from the CLI
    path (Phase 2) and from Phase 5's PreToolUse hook (which delegates here
    rather than reimplementing the check — D-41).
    """
    if not _disclosure_flag_is_true(post_info):        # platform-specific field name
        raise DisclosureNotSet(post_info)
    # Deterministic derivation per the schema's own comment:
    idempotency_key = f"{content_item_id}:{channel_id}"
    return idempotency_key
```
Register the concrete tool/function name with the existing gate module so Phase 5's hook already
covers it:
```python
# at process/module import time
from tools.hooks.gates import register_gated_tool
register_gated_tool("publish_content_item")   # whatever name is actually chosen
```
**Source:** the guard function's necessity and split responsibility is [VERIFIED: CONTEXT.md D-41];
the registration requirement is [VERIFIED: `tools/hooks/gates.py:77-81`,
`def register_gated_tool(*tool_names: str) -> None:`].

**Important pitfall inside this pattern:** `is_gated()`'s regex (`GATED_TOOL_NAMES =
frozenset({"publish", "spend", "delete"})` [VERIFIED: `tools/hooks/gates.py:41`]) matches
"publish" as a whole word bounded by non-lowercase characters. A tool name like
`publish_content_item` would *already* match the regex without registration. **Do not rely on
this coincidence** — pick whatever name is clearest for the domain and always call
`register_gated_tool()` explicitly regardless of whether the name happens to contain "publish",
because a future rename that drops the substring would silently stop being covered if the code
was written to depend on the implicit match.

### Pattern 2: One Zernio adapter instance per (channel, account) — not a zero-arg singleton

**What:** D-31 requires one adapter *class* to serve every asset's Instagram/Facebook/TikTok
channel, but the existing `PublisherPort` Protocol's `creator_info()` takes **zero parameters**:
```python
def creator_info(self) -> dict:
    """Query the creator's current posting capabilities. Mandatory before a direct post."""
    ...
```
[VERIFIED: `connectors/ports.py:109-111`]. This signature — and the existing
`get_tiktok_publisher(adapter: str = "api", fail_mode: FailMode = "none")` factory
[VERIFIED: `connectors/fakes/fake_tiktok.py:272-273`], which also takes no account identifier —
was designed against SPIKE-002's single-account mental model, before D-31's "one adapter, many
accounts" decision existed.

**When to use:** Any time the Zernio adapter is constructed for a specific asset's channel.
**Recommendation:** construct one adapter *instance* per (channel_id, account), closing over that
account's Zernio `accountId` at construction time, rather than widening the Protocol's method
signatures. This requires no port change and matches the existing single-context-per-instance
pattern already used for `fail_mode`:
```python
# connectors/zernio_client.py
class ZernioPublisher:
    def __init__(self, api_key: str, account_id: str) -> None:
        self._api_key = api_key
        self._account_id = account_id   # closes over which Zernio account this instance speaks for

    def creator_info(self) -> dict:
        return self._get(f"/accounts/{self._account_id}/tiktok/creator-info")
```
**Do not** build a single global adapter instance and pass `account_id` as a call-time argument to
`publish()` — that would require widening the `PublisherPort` Protocol itself, which Phase 5's
future direct-Meta or direct-TikTok adapters would also then need to match.

### Pattern 3: `accounts.credential_ref` repurposed for the bridge model

**What:** The schema's own comment says `credential_ref` "holds the keyring entry name that
locates" a credential [VERIFIED: `db/migrations/002_full_schema.sql:109-113`, quoted verbatim:
`"-- A REFERENCE to a credential, never the credential. Tokens live in\n-- Windows Credential
Manager (D-22); this column holds the keyring entry\n-- name that locates them."`]. Under the
Zernio bridge, there is **one shared Zernio API key** covering every connected account; each
account is instead identified by a Zernio-assigned `accountId`, which is not a secret at all.
**Recommendation:** for Zernio-routed accounts, store the Zernio `accountId` string directly in
`credential_ref` (still "a reference", just not to a per-account secret), and keep the one shared
API key in the machine-scoped secret store under its own entry name (e.g. `zernio_api_key`,
following the existing `KNOWN` dict convention in `ops/store_secret.py`
[VERIFIED: `ops/store_secret.py:58-68`]). This needs no schema migration — `credential_ref` is
already plain `TEXT NOT NULL`.

### Pattern 4: Metric names are platform-prefixed using Zernio's own returned field names

**What:** D-44's own examples (`tiktok.video_views`, `instagram.reach`) establish a
**platform-prefix**, not a bridge-provider prefix. This session confirmed Zernio's per-post
analytics endpoint returns (across platforms): `impressions, reach, likes, comments, shares,
saves, clicks, views, engagementRate, lastUpdated`, plus Instagram-exclusive `follows, reposts,
reels_skip_rate, ig_reels_avg_watch_time, ig_reels_video_view_total_time`
[CITED: docs.zernio.com/analytics/get-analytics, fetched 2026-08-27].
**Recommendation:** store these verbatim, platform-prefixed (e.g. `instagram.reach`,
`instagram.reels_skip_rate`, `tiktok.views`, `facebook.likes`) — **not** `zernio.reach` — so a
future direct-adapter swap (a D-10 transport change) has the best chance of landing on
comparable names without a data migration, even though D-44 already accepts that a genuinely
different name from a different transport would need one regardless.

### Anti-Patterns to Avoid

- **Widening `PublisherPort` to add an `account_id` parameter just to unblock `creator_info()`:**
  resist this. It ripples into every fake, every test, and Phase 5's eventual tool wrapper.
  Construct per-account instances instead (Pattern 2).
- **Treating Zernio's SDK existence as a green light because it would save mapping code:** D-33's
  reasoning is a governance invariant (REQ-003), not a convenience tradeoff — it does not get
  revisited because the SDK turned out to exist and to look convenient.
- **Assuming the Zernio-routed publish path needs a TikTok access token anywhere in its
  code path:** it does not (see Open Question 1). Do not thread a TikTok token through the
  Zernio adapter "just in case."

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|--------------|-----|
| Write-ahead intent/idempotency tracking | A bespoke "in-flight" table for publish | `db/outbox.py`'s `begin_intent`/`clear_intent`/`pending_intents` (D-12) | Already built, already proven against 10/10 crash scenarios in SPIKE-002; REQ-001 **reuses** this, does not rebuild it |
| Supabase file upload | A raw multipart HTTP client against the Storage REST API | `supabase` Python package's `.storage.from_(bucket).upload(...)` | Already pinned specifically for this (`requirements.txt` comment); handles multipart/content-type internally; confirmed `upsert` option exists for D-35's idempotent-reupload claim |
| TikTok token-rotation crash detection | New crash-detection logic for refresh tokens | `db/outbox.py` `kind='token_refresh'` + the SPIKE-002 `live_tiktok.py`/`TokenStore` pattern, already mock-tested in `tests/test_outbox.py`'s `MockTikTokOAuth`/`TokenRefreshFlow` | Already proven; production work is *porting* live logic, not designing new logic |
| Platform API request/response contract fakes | Ad hoc mocks per test | `connectors/fakes/base.py`'s `FakeAdapterBase` + the four-mode `FailMode` vocabulary | Established discipline (D-08/D-09); a new Zernio fake should extend it, not reinvent failure injection |
| Zernio HTTP client | Vendor SDK (`zernio-sdk`) | Hand-written httpx client, per D-33 | **Deliberate exception to "don't hand-roll"** — the SDK bundles engagement-capable endpoints REQ-003's tripwire must never see imported |

**Key insight:** this is a domain where the normal "don't hand-roll" advice inverts for exactly
one thing — the Zernio client. The reason is a security/governance invariant (REQ-003), not a
technical one, and it must not be read as license to hand-roll anything else in this list.

## Common Pitfalls

### Pitfall 1: Supabase Storage upload without `upsert=true` breaks D-35's idempotency claim
**What goes wrong:** A retried publish attempts to re-upload to the same UUID-keyed object path.
Supabase Storage's **default** behavior on a duplicate key is HTTP 400 "Asset already exists"
[CITED: WebSearch of Supabase's own docs/GitHub discussions, fetched 2026-08-27], not a silent
overwrite.
**Why it happens:** D-35 explicitly relies on "a retried publish re-uploads to the same key, so
the upload is idempotent by construction" — true only if the upload call passes `upsert: true`.
**How to avoid:** always call
`.storage.from_(bucket).upload(path, file, file_options={"upsert": "true", "content-type": ...})`.
**Warning signs:** a retry-after-crash test for the upload step returns 400 instead of succeeding
a second time.

### Pitfall 2: `creator_info()` has no account-scoping parameter (see Architecture Pattern 2)
**What goes wrong:** publishing to a second asset's TikTok channel through a naively-shared
adapter instance returns `creator_info` for the wrong account, or has nowhere to hold a second
`accountId`.
**How to avoid:** construct one adapter instance per (channel, account) — see Pattern 2.
**Warning signs:** a two-asset integration test where both assets' TikTok posts get identical
`creator_info` responses.

### Pitfall 3: `accounts.credential_ref`'s documented meaning doesn't fit the bridge model
See Architecture Pattern 3. **Warning sign:** code that tries to look up a keyring entry named
after `credential_ref`'s value for a Zernio-routed account and finds nothing, because the value
is actually a Zernio `accountId`, not a secret-store key.

### Pitfall 4: TikTok's `invalid_param` vs. the existing fake's `invalid_params`
**What goes wrong:** `connectors/fakes/fake_tiktok.py`'s `error_payload` uses the code
`"invalid_params"` (plural) [VERIFIED: `connectors/fakes/fake_tiktok.py:109`, quoted verbatim:
`error_payload = {"error": {"code": "invalid_params"}}`], explicitly flagged in its own docstring
as a **PLACEHOLDER** sourced from an unspecified "RESEARCH §8." TikTok's own official docs return
the code as **`invalid_param`** (singular) [CITED: developers.tiktok.com/doc/
content-posting-api-reference-direct-post, fetched 2026-08-27].
**Why it happens:** pre-existing placeholder, never cross-checked against live docs.
**How to avoid:** when building real error handling, do not assume Zernio surfaces this exact
TikTok string — Zernio's own error envelope shape was not found in the docs fetched this session
(a genuine gap, see Open Question 7). If updating the *existing TikTok fake's* placeholder for the
eventual direct `api` adapter, correct it to the singular form and cite the source.
**Also useful — the fuller TikTok error vocabulary found this session** (relevant to the
direct-OAuth track and to recognizing errors if Zernio passes them through verbatim):
`invalid_param`, `spam_risk_too_many_posts`, `spam_risk_user_banned_from_posting`,
`reached_active_user_cap`, `unaudited_client_can_only_post_to_private_accounts`,
`url_ownership_unverified`, `privacy_level_option_mismatch`, `access_token_invalid`,
`scope_not_authorized`, `rate_limit_exceeded`
[CITED: developers.tiktok.com/doc/content-posting-api-reference-direct-post].

### Pitfall 5: TikTok domain verification and `PULL_FROM_URL` — untested assumption
**What goes wrong:** TikTok's Content Posting API requires the **caller's** source-URL domain to
be verified in the TikTok developer portal before `PULL_FROM_URL` will fetch from it, rejecting
otherwise with `url_ownership_unverified` [CITED: developers.tiktok.com/doc/
content-posting-api-media-transfer-guide, fetched 2026-08-27, quoted: "Ensure that the media URL
you provided belongs to a path that you own" and "Pre-signed URLs from an unverified bucket get
rejected with `url_ownership_unverified`"]. D-34/D-35 put the asset on a Supabase-controlled
domain we cannot register as "ours" in TikTok's portal pre-audit.
**Circumstantial evidence this is not our problem (not a confirmed fact — [ASSUMED]):** Zernio's
own TikTok docs describe "Large videos are auto-chunked during upload (5-64 MB per chunk)"
[CITED: docs.zernio.com/platforms/tiktok] — a chunk-size range **identical** to TikTok's own
official `FILE_UPLOAD` spec ("Each chunk must be at least 5 MB but no greater than 64 MB"
[CITED: developers.tiktok.com/doc/content-posting-api-media-transfer-guide]). This suggests
Zernio's servers fetch our public URL and relay it to TikTok via chunked `FILE_UPLOAD` using
Zernio's own already-verified domain, rather than handing TikTok our Supabase URL via
`PULL_FROM_URL` passthrough. **This is an inference from a chunk-size coincidence, not a
statement Zernio's docs make explicitly** — treat it as unconfirmed.
**How to avoid:** build the adapter's 4xx handling to recognize `url_ownership_unverified`
explicitly, and confirm actual behavior during the very first live Zernio TikTok publish call
(which is also when D-32's visibility probe runs — a natural place to combine both checks).
**Warning signs:** a live publish attempt against a video asset fails with a 4xx whose payload
contains `url_ownership_unverified`.

### Pitfall 6: REQ-015's "pre-flight auth check before every scheduled post" no longer has an
obvious target under the bridge model
See Open Question 3 for the full reasoning. **Warning sign:** a pre-flight check implemented
against a TikTok access token that the Zernio-routed publish path never actually uses.

### Pitfall 7: Facebook AI-disclosure field may not exist
See Open Question 2. **This is an absence-based finding — do not treat it as a confirmed platform
limitation.** It means "not found in the sources checked this session," not "does not exist."
**Warning sign:** a payload builder that silently omits any disclosure attempt for Facebook
without the omission being a deliberate, recorded decision.

### Pitfall 8: Instagram Insights metric names from older tutorials/training data may be stale
**What goes wrong:** `video_views` (for non-Reels content), `profile_views`, `website_clicks`,
`phone_call_clicks`, `text_message_clicks`, and `email_contacts` (time series) were deprecated
from the Instagram Insights API starting Graph API v21, effective **January 8, 2025**
[CITED: WebSearch synthesis referencing Meta's own developer changelog, fetched 2026-08-27 — not
independently re-confirmed by directly fetching developers.facebook.com's changelog page].
**Why it matters here:** Phase 2 does not call Meta's Insights API directly (Zernio's analytics
endpoint is the actual interface — see Pattern 4), so this mostly matters as a caution against
using stale metric names when reasoning about what Zernio's pass-through *should* contain.
**How to avoid:** trust the field names Zernio's own docs and a live response actually return
(Pattern 4's list), not older written-content about "the Instagram Insights API."

### Pitfall 9: Zernio's exact authentication header is unconfirmed
**What goes wrong:** this session could not confirm whether the hand-written client should send
`Authorization: Bearer <api_key>` or a custom header (e.g. `X-API-Key`). Both
`docs.zernio.com/guides/authentication` and the community n8n node's source were opaque to the
fetch tools available this session — only "API key from the Zernio dashboard" was confirmed
generically [CITED: github.com/zernio-dev/n8n-nodes-zernio].
**How to avoid:** check the OpenAPI spec download mentioned on `docs.zernio.com`, or confirm via
the first live authenticated call, before finalizing the client. Do not guess and ship untested.

## Code Examples

### Zernio TikTok publish payload (verified field list, D-30's exact list corroborated)
```python
# Source: docs.zernio.com/platforms/tiktok, fetched 2026-08-27 [CITED]
# Field names match CONTEXT.md D-30's list exactly — cross-verified this session.
tiktok_settings = {
    "privacy_level": "SELF_ONLY",   # PUBLIC_TO_EVERYONE | MUTUAL_FOLLOW_FRIENDS | FOLLOWER_OF_CREATOR | SELF_ONLY
    "allow_comment": True,           # required boolean
    "allow_duet": True,              # required for videos only
    "allow_stitch": True,            # required for videos only
    "video_made_with_ai": True,      # REQ-002 disclosure flag — optional per docs, but REQ-002 makes it mandatory here
    "media_type": "photo",           # set for photo carousels; omit/different for video
    "photo_cover_index": 0,          # optional, which image is the cover (0-indexed)
    "draft": False,                  # True sends to Creator Inbox instead of publishing
    "commercialContentType": "none", # "none" | "brand_organic" | "brand_content"
    "content_preview_confirmed": True,  # REQUIRED — TikTok legal requirement
    "express_consent_given": True,      # REQUIRED — TikTok legal requirement
}
```
**Open item:** whether `video_made_with_ai` actually applies when `media_type="photo"` is
unconfirmed by the docs fetched this session — see Open Question 5 / Must Verify #2.

### Zernio Instagram publish payload
```python
# Source: docs.zernio.com/platforms/instagram, fetched 2026-08-27 [CITED]
instagram_platform_specific_data = {
    "contentType": "story",       # "story" for Stories; omit for feed/reels
    "shareToFeed": True,          # Reel-specific
    "isAiGenerated": True,        # REQ-002 disclosure — confirmed to cover
                                    # "feed posts, Reels, Stories, and carousels" [CITED]
    "firstComment": "...",        # feed posts/carousels only
    "mediaItems": [                # carousels: flat array, NOT a nested "children" wrapper,
        {"type": "image", "url": "https://..."},   # up to 10 mixed image/video items
    ],
}
```

### Zernio per-post analytics call (resolves D-44's storage question)
```python
# Source: docs.zernio.com/analytics/get-analytics, fetched 2026-08-27 [CITED]
# GET /analytics/get-analytics?postId=<zernio_or_external_post_id>
# postId accepts BOTH Zernio's own post id and the platform's external post id (auto-resolved).
# Cached 60 minutes server-side; a stale cache triggers a background refresh.
# HTTP 202 = "sync pending"; HTTP 424 = "all platforms failed".
#
# Response fields (all platforms): impressions, reach, likes, comments, shares, saves,
#   clicks, views, engagementRate, lastUpdated
# Instagram-exclusive: follows, reposts, reels_skip_rate, ig_reels_avg_watch_time,
#   ig_reels_video_view_total_time
```

### Supabase Storage upload (D-34/35/36, with the Pitfall-1 fix applied)
```python
# Source: supabase.com/docs (storage-py), cross-referenced via WebSearch 2026-08-27 [CITED]
response = supabase_client.storage.from_("content-assets").upload(
    path=str(content_item_uuid),          # D-35: the content UUID IS the object key
    file=asset_bytes,
    file_options={
        "content-type": mime_type,        # required — default is text/plain otherwise
        "upsert": "true",                 # REQUIRED for D-35's idempotent-retry claim to hold
    },
)
public_url = supabase_client.storage.from_("content-assets").get_public_url(str(content_item_uuid))
```

### Idempotency key convention (already decided, quoted for the planner's convenience)
```sql
-- Source: db/migrations/002_full_schema.sql:418-422 [VERIFIED]
-- idempotency_key is a DETERMINISTIC derivation of (content_item_id, channel_id)
-- -- e.g. f"{content_item_id}:{channel_id}" -- never a random value.
```

### Existing test-fixture idiom to follow for Phase 2's new tests
```python
# Source: tests/test_outbox.py:373-391 [VERIFIED] — the established pattern for seeding
# asset -> channel -> account chains directly with raw SQL, no shared factory helper.
asset_id = conn.execute(
    "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) RETURNING id",
    ("test-asset", "Test Asset", "active"),
).fetchone()[0]
channel_id = conn.execute(
    "INSERT INTO channels (asset_id, platform, handle, status) "
    "VALUES (%s, %s, %s, %s) RETURNING id",
    (asset_id, "tiktok", "@test_account", "active"),   # lowercase platform string, established convention
).fetchone()[0]
```

## State of the Art

| Old Approach | Current Approach | When Changed | Impact |
|--------------|------------------|---------------|--------|
| TikTok "single-use rotating refresh token" (Brief §B7's original claim, tagged `[V]` there) | Refresh token valid 365 days; rotation documented only as "may be different"; predecessor invalidation undocumented | SPIKE-002 correction, 2026-08-24 [VERIFIED: REQUIREMENTS.md REQ-015 correction block; `.planning/spikes/002-tiktok-round-trip/README.md`] | Design (write-ahead intent) unaffected; severity of a rotation bug is lower than originally documented — recoverable for up to a year, not overnight |
| Assuming Meta's "AI info" *ads* disclosure control governs organic posts | Organic AI-content labeling is primarily automatic **C2PA-manifest detection** on the asset bytes; an explicit self-disclosure toggle is confirmed for Instagram (via Zernio's `isAiGenerated`) but **not confirmed for Facebook** | Meta's AI-labeling policy matured through 2024–2025; the *ads*-specific "About this ad" disclosure control is a **2026 enforced advertising requirement**, separate from organic content [CITED: WebSearch synthesis of about.fb.com / transparency.meta.com, 2026-08-27] | **Real confusion risk:** most 2026 search results about "Meta AI disclosure" describe the ADS policy. This project runs no paid ads (out of scope). Do not let a future researcher conflate the two — see Open Question 2 |
| Instagram Insights: `video_views` (non-Reels), `profile_views`, `website_clicks` as available metrics | Deprecated starting Graph API v21, January 8 2025 | 2025-01-08 [CITED: WebSearch synthesis, fetched 2026-08-27 — not independently re-verified against the primary changelog page] | Irrelevant to Phase 2's actual code path (Zernio's analytics endpoint is what we call), but relevant if anyone reasons from older Meta-Insights tutorials |

**Deprecated/outdated:** treating Zernio's blog claim ("Zernio handles the TikTok side... no
separate approval required") as settled fact — it remains `[M]` per CLAUDE.md's evidence
discipline regardless of how many times it is repeated across Zernio's own marketing pages; D-32's
live probe is still the only thing that settles it.

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|-----------------|
| A1 | Zernio performs server-side fetch-and-relay (chunked `FILE_UPLOAD`) to TikTok rather than passing our Supabase URL through `PULL_FROM_URL` directly, based on a chunk-size-range coincidence | Common Pitfalls #5 | Our Supabase URL's domain would need TikTok developer-portal verification we cannot obtain pre-audit, blocking all TikTok publishing via the bridge until confirmed otherwise |
| A2 | TikTok's `video_made_with_ai` field applies to photo-carousel posts (`media_type="photo"`), not just video | Code Examples, Must Verify (carried from CONTEXT.md #2) | REQ-002 is unsatisfiable for TikTok photo posts via this field until Zernio confirms; may force video-only publishing until resolved |
| A3 | Facebook has no AI-disclosure request field via Zernio or via Meta's own organic Graph API — this is an **absence-based finding**, not a confirmed platform exclusion | Common Pitfalls #7, Open Question 2 | If a field does exist and is simply undocumented in the sources checked, a real opportunity to comply more directly with REQ-002 would be missed; if it genuinely doesn't exist, building against an assumed field would fail at the executor's first live call |
| A4 | Zernio's hand-written client should authenticate with `Authorization: Bearer <api_key>` | Common Pitfalls #9 | Every Zernio call fails with 401 until corrected; low-cost to discover empirically on the first live call |
| A5 | `metrics_timeseries.metric_name` should be platform-prefixed using Zernio's own returned field names verbatim (`instagram.reach`), not bridge-prefixed (`zernio.reach`) | Architecture Pattern 4 | A future direct-adapter swap would need a larger data migration if the wrong convention is chosen now; not independently re-confirmed with the operator beyond D-44's own examples |
| A6 | `accounts.credential_ref` should be repurposed to hold Zernio's `accountId` string for bridge-routed channels, with the one shared Zernio API key in its own machine-scoped secret entry | Architecture Pattern 3 | If wrong, a future contributor reading the schema comment literally would try to look up a per-account secret that does not exist |
| A7 | REQ-015's "pre-flight auth check before every scheduled post" maps onto a Zernio `creator_info`/account-status check for the actual publish path, while the literal TikTok-token pre-flight check applies only to the separate direct-OAuth track | Common Pitfalls #6, Open Question 3 | If wrong, a check gets built against a token the publish path never uses, or REQ-015's actual intent (never discover an auth problem mid-publish) goes unimplemented for the path that matters |
| A8 | `PublisherPort`'s zero-arg `creator_info()` should be resolved by constructing one adapter instance per account rather than widening the Protocol | Common Pitfalls #2 | Reasonable engineering judgment, not verified against any external source; a planner might reasonably choose differently |

**None of these are decisions.** Each needs either a positive empirical check (the first live
Zernio call, the D-32 probe) or an explicit operator/planner decision before being treated as
locked.

## Open Questions (PARTIALLY RESOLVED)

> **Status as of 2026-08-27 (plan-phase).** Questions 1-3 were resolved during the plan-phase run and
> carry inline RESOLVED markers below; their verdicts are authoritative and are reflected in the
> Phase 2 plans. Questions 4-7 remain genuinely open, and are resolved *structurally* rather than
> documentarily: each is converted into a probe-gated or `[ASSUMED]`-tagged code path that fails
> closed until first live observation, rather than being answered from secondary sources. That is the
> deliberate treatment under this project's evidence discipline - an unconfirmed claim becomes a
> hypothesis the system tests, never a fact it encodes. Per-question carry-forward notes are inline.

1. **Does Phase 2 need a separate, parallel "our own TikTok dev app" work item to satisfy
   REQ-015 / Success Criterion 4, distinct from the Zernio-routed publish path?**
   - What we know: D-29/30/31 route TikTok publishing through Zernio's own audited app; Zernio's
     own OAuth flow means we never see a TikTok token for that path [CITED this session — see
     Summary]. `ROADMAP.md`'s Success Criterion 4 and REQ-015's verification contract both
     describe live TikTok refresh-token rotation as a Phase 2 deliverable; SPIKE-002 built exactly
     this (Half A validated, Half B blocked only on developer-app registration + an HTTPS
     callback — the latter delivered by Phase 1's Vercel site).
   - What's unclear: whether CONTEXT.md's authors intended this as a still-required parallel work
     item, or believed the bridge decision superseded it. **`02-CONTEXT.md`'s `canonical_refs`
     section states "SPIKE-002... proved live TikTok OAuth against `live_tiktok.py`" (past tense),
     while `STATE.md`'s spike-status table still says Half B is "BLOCKED" as of the same date
     range.** These two documents disagree on current status.
   - Recommendation: treat this as two work items in the plan — (a) the Zernio publish path,
     (b) porting `live_tiktok.py`/`token_store.py` to production and completing
     `.planning/spikes/002-tiktok-round-trip/CHECKLIST-human-steps.md`, gated on the operator
     registering a TikTok developer app (an operator dependency, like the asset roster already
     flagged in CONTEXT.md's Specifics section). **Confirm with the operator whether this already
     happened between 2026-08-24 and 2026-08-27 before finalizing the plan's task list.**
   - **RESOLVED 2026-08-27 (operator, during plan-phase): the TikTok developer app is NOT yet
     registered.** `STATE.md` is authoritative and `02-CONTEXT.md`'s past-tense `canonical_refs`
     phrasing was loose — verified this session against
     `.planning/spikes/002-tiktok-round-trip/CHECKLIST-human-steps.md`, which is still entirely
     unchecked. Planning consequence: treat the direct-OAuth track as a **real Phase 2 work item**
     (the researcher's recommendation (b) — port `live_tiktok.py` + `token_store.py` to
     `connectors/tiktok_oauth.py` with its own tests), but mark the **live two-rotation proof**
     as blocked on an operator dependency and place a `checkpoint` before it rather than letting
     an unattended executor stall on a browser consent screen. Everything portable — the module,
     its mock-based crash-between-refresh-and-persist tests, the persisted-token assertion — is
     executable now and must not be gated behind the operator step. The Zernio publish path is
     independent of this track and must not depend on it.

2. **RESOLVED 2026-08-27 (plan-phase, primary-source check) — Facebook DOES have a settable
   AI-disclosure field for photos; Reels/video does not; and the real constraint is Zernio, not Meta.**
   - **Superseding the earlier absence-based finding.** The original reading ("no Facebook
     equivalent found") was checked against Zernio's docs and Meta's *policy* pages. A direct read
     of Meta's own Graph API reference this session found the field, so the earlier finding is
     withdrawn, not merely hedged.
   - **Facebook photos — field EXISTS `[V]`** (primary: `developers.facebook.com` Graph API
     Reference, Page `/photos`, fetched 2026-08-27, read twice with consistent results):
     - `provenance_info` (optional JSON object) — when present, two sub-fields are **required**:
       - `is_gen_ai`: boolean
       - `provenance_type`: enum, including `C2PA`, `IPTC`, `EXPLICIT`, `INVISIBLE_WATERMARK`,
         `C2PA_METADATA_EDITED`, `IPTC_METADATA_EDITED`, `PAIGM_CLASSIFIER`, `NONE`, and a long
         list of `EXPLICIT_*` edit-provenance values
       - `source`: string (optional)
     - `provenance_metadata` (optional JSON object) — `c2pa_metadata` and `iptc_metadata` lists,
       each carrying `created_with_ai` / `edited_with_ai` booleans (c2pa additionally carries
       `trained_algorithmic_media`, `composite_synthetic`, `digital_capture`, `software_agent`, …).
       This is the API-side counterpart to the C2PA manifest REQ-002 already requires be embedded
       at generation — the two should agree, and Phase 3 embeds what this field declares.
   - **Facebook Reels / video — NO field documented `[V-negative]`** (primary: Graph API Reference
     Page `/videos` full writable-parameter list, and the Video API Reels publishing guide's
     finish-phase parameters — `video_id`, `upload_phase`, `video_state`, `description`, `title`,
     `scheduled_publish_time`, `place`. Neither list contains any provenance/AI parameter). For
     video, Meta's organic labeling runs on automatic C2PA/IPTC manifest detection plus the
     in-app "Made with AI" toggle — neither of which is reachable from a server-side publish call.
   - **The actual blocker is the bridge, not the platform.** D-29 routes publishing through Zernio,
     and Zernio's Facebook docs expose no provenance field. So Meta having the field does not, by
     itself, satisfy REQ-002 on our path — the question becomes whether Zernio forwards it.
   - **Operator decision (2026-08-27): do NOT amend REQ-002.** The invariant stands. Consequences
     the planner must build to:
     - Ask Zernio directly whether `provenance_info` (or any pass-through) is supported on the
       Facebook photo path; treat the answer as `[M]` until observed on the wire.
     - Build the Facebook payload builder with the disclosure field wired **as if** supported, so
       the day Zernio forwards it, nothing changes but a flag.
     - Until a real disclosure path is *observed working* for a given Facebook media type, the
       REQ-002 guard **refuses that Facebook publish** rather than publishing undisclosed. This is
       a D-32-style probe-then-trust, matching the precedent already set for TikTok visibility.
     - Phase 2's end-to-end proof therefore does not depend on Facebook video disclosure being
       resolvable — IG and TikTok carry the phase goal, and Facebook photo is the likeliest
       first-resolved channel.
   - **Residual open item (narrow, no longer blocking planning):** whether Zernio forwards
     `provenance_info`, and whether Facebook *Stories* follow the photo shape or the video shape.
     Both resolve empirically on the first live call.
3. **What does REQ-015's "pre-flight auth check before every scheduled post" mean for the
   Zernio-routed path, given the publish path never holds a TikTok token?**
   - What we know: `creator_info()` is already a *mandatory* pre-publish call for TikTok
     regardless (SPIKE-002, `[V]`), and it is naturally a health/auth check for the Zernio
     connection.
   - What's unclear: whether "pre-flight auth check" should be read narrowly (our own TikTok
     token's freshness — which the Zernio path doesn't need) or broadly (confirm Zernio's
     connection to the target account is alive before publishing, extending the same idea to
     Instagram/Facebook if Zernio exposes an equivalent account-status signal).
   - Recommendation: implement the broad reading for the Zernio path (call `creator_info` /
     an account-status equivalent immediately before every scheduled post, on every platform where
     Zernio exposes one) and keep the narrow reading (actual token freshness) scoped to the
     separate direct-OAuth track from Open Question 1.
   - **RESOLVED 2026-08-27 (plan-phase): adopt the broad reading.** It is strictly the more
     conservative of the two and costs one extra call per scheduled post. Concretely: call
     `creator_info` (TikTok) or the account-status equivalent immediately before every scheduled
     post on **every** platform where Zernio exposes one, and fail the publish closed if the
     account is not confirmed live. The narrow reading (our own token's freshness) stays scoped to
     the separate direct-OAuth track in Open Question 1. Where Zernio exposes no account-status
     signal for a platform, record that absence explicitly in the plan rather than silently
     skipping the pre-flight for that channel.

4. **TikTok `PULL_FROM_URL` domain verification (carried from CONTEXT.md Must Verify #3, refined
   this session).** Now has circumstantial evidence pointing toward "likely not our problem"
   (Zernio's chunk-size language matches TikTok's own `FILE_UPLOAD` spec exactly — see Common
   Pitfalls #5) but remains unconfirmed. The diagnostic signature (`url_ownership_unverified`) is
   now known; build error handling to recognize it either way.
   - **Carried forward 2026-08-27, mitigated structurally.** Not answerable from docs; the
     `url_ownership_unverified` diagnostic signature is handled explicitly in the Phase 2 error
     paths so the failure is recognised and reported rather than mystifying. Resolves on the first
     live call.

5. **Photo-post AI disclosure via `video_made_with_ai` (carried from CONTEXT.md Must Verify #2,
   partially resolved this session).** Instagram side is now resolved — `isAiGenerated` is
   documented to cover carousels and feed posts (i.e., photos), not just video. **TikTok side
   remains open** — the field's video-scoped name and TikTok's own docs' silence on photo-mode
   applicability keep this unconfirmed.

6. **The audited-client premise itself (carried from CONTEXT.md Must Verify #1, unchanged).**
   This session found the fuller quote — "Zernio handles the TikTok side... no separate approval
   required" [CITED: zernio.com/blog/tiktok-posting-api] — but this remains vendor marketing,
   still `[M]`, still not a substitute for D-32's probe.
   - **Carried forward 2026-08-27, mitigated structurally.** Deliberately NOT promoted: vendor
     marketing stays `[M]`. D-32's probe-then-trust is the resolution mechanism - TikTok publishing
     stays pinned to `SELF_ONLY` until an evidence-bearing probe row exists. This is the
     never-launder-an-[M] rule working as intended.

7. **Exact Zernio authentication header (new this session, low-stakes).** Unconfirmed whether it
   is `Authorization: Bearer` or a custom header — see Common Pitfalls #9. Low-cost to resolve
   empirically on the first live call; does not block planning, only the first line of the client.
   - **Carried forward 2026-08-27, mitigated structurally.** Tagged `[ASSUMED]` in the Zernio
     client and corrected on the first live call. Low-stakes and self-announcing: a wrong auth header
     fails loudly on call one, it cannot fail silently.

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|--------------|-----------|---------|----------|
| Supabase Postgres (Session Pooler) | `db/outbox.py`, `publications`, `metrics_timeseries` | ✓ (Phase 1 proved reboot survival and live writes) | Postgres 17.6 [VERIFIED: `db/client.py` header comment] | — |
| Supabase Storage | D-34 asset delivery | Same Supabase project as the DB; not yet exercised by any Phase 2 code | `supabase==2.31.0` client installed [VERIFIED] | — |
| Zernio API account + API key | All three channels' publishing, analytics | ✗ — no evidence a Zernio account or API key has been created yet | API version unversioned in the docs fetched this session | none — this is the chosen bridge; a fallback means reopening D-29 |
| Real Instagram/Facebook/TikTok accounts connected via Zernio | Success Criterion 1 | ✗ — CONTEXT.md's Specifics section already flags this: "the asset roster does not exist yet" | — | none; operator dependency, gates verification not planning |
| Registered TikTok developer app (direct, separate track) | REQ-015 / Success Criterion 4 | ✗ — per `STATE.md`'s spike-status table, SPIKE-002 Half B is BLOCKED pending this | — | none; operator-gated, see Open Question 1 |
| HTTPS `/callback` redirect URI | TikTok direct OAuth (separate track) | ✓ — Phase 1 shipped the live Vercel public site with this route (D-15..D-18) | — | — |
| Telegram Bot API | D-39 approval | ✓ — proven in Phase 1, page delivery confirmed on the operator's phone | — | — |
| `httpx`, `supabase`, `psycopg`, `pydantic` | client libraries | ✓ all already installed in `.venv` [VERIFIED via `pip show`/`pip index`] | 0.28.1 / 2.31.0 / 3.3.4 / 2.13.4 | — |

**Missing dependencies with no fallback:**
- A live Zernio account + API key (operator must sign up and connect at least one Instagram/
  Facebook/TikTok account per D-30/D-31).
- A registered TikTok developer app + completed OAuth for the separate token-rotation track
  (Open Question 1).
- Real brand accounts for Success Criterion 1 (already flagged in CONTEXT.md's Specifics section
  — "Planning may proceed; verification cannot complete without at least one real asset with real
  connected accounts").

**Missing dependencies with fallback:** none identified. Every other piece needed is either
already proven in Phase 1 or has no plausible fallback given the locked decisions in
`02-CONTEXT.md`.

## Validation Architecture

### Test Framework

| Property | Value |
|----------|-------|
| Framework | pytest, with `pytest-asyncio` (`asyncio_mode = "auto"`) |
| Config file | `pyproject.toml` `[tool.pytest.ini_options]` [VERIFIED: `pyproject.toml`] |
| Quick run command | `.venv\Scripts\python.exe -m pytest tests/test_<new_file>.py -x -q` |
| Full suite command | `.venv\Scripts\python.exe -m pytest -q` (512 tests currently collected [VERIFIED this session via `pytest --collect-only -q`]) |

### Phase Requirements → Test Map

| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|---------------------|--------------|
| REQ-001 | Crash-between-platform-call-and-record produces exactly one platform post per channel on replay | integration | `pytest tests/test_publish_idempotency.py -x -q` | ❌ Wave 0 |
| REQ-001 | `publications.idempotency_key` UNIQUE constraint rejects a second insert for the same (content_item_id, channel_id) | unit | `pytest tests/test_publish_idempotency.py::test_duplicate_idempotency_key_raises -x` | ❌ Wave 0 |
| REQ-002 | Every outbound Zernio payload carries the platform's disclosure flag true (`isAiGenerated`, `video_made_with_ai`) | unit | `pytest tests/test_disclosure_guard.py -x -q` | ❌ Wave 0 |
| REQ-002 | Publish is rejected when the disclosure flag is absent or false | unit | `pytest tests/test_disclosure_guard.py::test_rejects_missing_disclosure -x` | ❌ Wave 0 |
| REQ-002 (Facebook gap) | Facebook's disclosure handling is explicitly tested against whatever Open Question 2 resolves to | unit | `pytest tests/test_disclosure_guard.py::test_facebook_disclosure_path -x` | ❌ Wave 0 — blocked on Open Question 2 |
| REQ-003 | No platform client module exposes a like/follow/outbound-comment method | static | extend `pytest tests/test_permission_discipline.py -x -q` to cover `connectors/zernio_client.py` | ⚠️ extend existing file |
| REQ-015 | Live TikTok refresh-token rotation exercised twice; persisted token matches last issued | manual/live | `python live_tiktok.py rotate` ×2 per `CHECKLIST-human-steps.md`, then an automated assertion reading the persisted token | ❌ Wave 0 — needs production port |
| REQ-015 | Crash injected between refresh and persist leaves a detected, escalating state | integration | port the existing `MockTikTokOAuth`/`TokenRefreshFlow` pattern from `tests/test_outbox.py` into a production-module test | ⚠️ mock exists (`tests/test_outbox.py`); production-module test is Wave 0 |
| REQ-016 | Scheduled collector writes `metrics_timeseries` rows for every live publication on its cadence | integration | `pytest tests/test_metrics_collector.py -x -q` | ❌ Wave 0 |
| REQ-016 | A collection gap surfaces as a tiered alert (D-43), never silently | unit | `pytest tests/test_metrics_collector.py::test_gap_detection_tiers -x` | ❌ Wave 0 |
| REQ-029 | Facebook publisher rejects a link-post payload | unit | `pytest tests/test_facebook_payload.py::test_rejects_link_post -x` | ❌ Wave 0 |
| REQ-032 | TikTok publisher refuses non-`SELF_ONLY` visibility while the D-32 probe-passed flag is unset | unit | `pytest tests/test_visibility_probe.py -x -q` | ❌ Wave 0 |

### Sampling Rate

- **Per task commit:** the targeted quick-run command for the file(s) touched.
- **Per wave merge:** full suite (`pytest -q`).
- **Phase gate:** full suite green before `/gsd:verify-work`.

### Wave 0 Gaps

- [ ] `tests/test_publish_idempotency.py` — covers REQ-001
- [ ] `tests/test_disclosure_guard.py` — covers REQ-002 (all three platforms, including the
      Facebook gap once Open Question 2 resolves)
- [ ] `tests/test_fake_zernio.py` — the new contract-grounded fake, matching `FakeAdapterBase`
      discipline (D-08/D-09)
- [ ] `tests/test_metrics_collector.py` — covers REQ-016, D-42/43/44
- [ ] `tests/test_facebook_payload.py` — covers REQ-029
- [ ] `tests/test_visibility_probe.py` — covers D-32/REQ-032
- [ ] Production port of `.planning/spikes/002-tiktok-round-trip/live_tiktok.py` +
      `token_store.py` into a real module (e.g. `connectors/tiktok_oauth.py`), with its own test
      file extending the existing mock-based pattern in `tests/test_outbox.py`
- [ ] Extend `tests/test_permission_discipline.py`'s static tripwire to cover the new Zernio
      client module (REQ-003)
- Framework install: none — pytest is already present and configured.

## Security Domain

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|-----------------|---------|---------------------|
| V2 Authentication | Yes | Zernio API key + (separate track) TikTok direct-OAuth tokens, both machine-scoped DPAPI secrets via `ops/secrets.py` (D-22) — never env vars, never in the repo |
| V3 Session Management | Partial | No user sessions exist yet (no UI before Phase 7); Telegram callback authenticity is checked via `from_operator()` [VERIFIED: `notify/telegram.py:371-387`] |
| V4 Access Control | Yes | REQ-010 hook-gated publish/spend/delete, never allowlisted [VERIFIED: `tools/hooks/gates.py`]; D-41's guard function is Phase 2's concrete enforcement point |
| V5 Input Validation | Yes | Pydantic models for `post_info`/payload construction (REQ-030); Facebook link-post rejection (REQ-029); TikTok `privacy_level` enum validation (already precedented in `fake_tiktok.py`, needs the same in the live payload builder) |
| V6 Cryptography | N/A this phase | No new cryptography introduced; DPAPI handling is inherited unchanged from Phase 1's `ops/secrets.py` |
| V9 Communications | Yes | All external calls (Zernio, Supabase Storage, TikTok direct-OAuth, Telegram) are HTTPS-only; TikTok explicitly rejects non-HTTPS redirect URIs |
| V10 Malicious Code | Yes | Package Legitimacy Gate applied this session; `zernio-sdk` explicitly excluded from any install |
| V13 API and Web Service | Yes | Rate-limit backoff (D-45, Zernio's `X-RateLimit-*`/`Retry-After` headers [CITED: docs.zernio.com/guides/rate-limits]); `FailMode`-vocabulary error handling |

### Known Threat Patterns for this stack

| Pattern | STRIDE | Standard Mitigation |
|---------|--------|------------------------|
| Double-publish under retry/crash | Repudiation / Tampering | Outbox pattern + `UNIQUE idempotency_key` (REQ-001), already built in `db/outbox.py` |
| Partial-write (200 response, missing platform id) | Tampering | `FailMode="partial_write"` contract-grounded fakes; the caller must check for a *present* id before writing `platform_post_id`, not just absence-of-exception (precedent: threat T-01-13) |
| Silent-private post accepted as public | Spoofing (of platform behavior) | D-32 probe-then-trust; never trust a 200 response's `privacy_level` echo alone |
| Secret leakage via URL-embedded tokens or verbose logging | Information Disclosure | `notify/telegram.py`'s precedent (T-01-22 — httpx logs the bot token in the URL at INFO by default); the new Zernio client must apply the same redacting-filter pattern *if* Zernio's auth also rides in a URL path segment (unconfirmed — see Open Question 7); if it is a header instead, confirm httpx does not log headers verbosely either |
| Vendor SDK smuggling in engagement-capable methods | Elevation of Privilege | D-33's hand-written client; REQ-003's static tripwire in `tests/test_permission_discipline.py` must be **extended** to cover the new Zernio module |
| Public, permanent, UUID-keyed asset URLs | Information Disclosure (accepted risk) | D-35 explicitly accepts this — "world-readable to anyone holding the URL, permanently, unguessable in practice" — documented and accepted, not a defect to fix in Phase 2 |
| Facebook link-post slipping through despite REQ-029 | Tampering (violates the requirement) | Payload-builder-level validation, since Zernio's API shape does not structurally prevent it (D-31's note) |

## Sources

### Primary (HIGH confidence)

- In-repo source read directly this session: `connectors/ports.py`, `db/outbox.py`,
  `db/client.py`, `notify/telegram.py`, `tools/hooks/gates.py`,
  `connectors/fakes/fake_tiktok.py`, `connectors/fakes/base.py`,
  `db/migrations/002_full_schema.sql`, `db/migrations/003_write_ahead_intents.sql`,
  `config/invariants.yaml`, `config/settings.py`, `requirements.txt`, `tests/test_outbox.py`,
  `tests/conftest.py`, `ops/store_secret.py`, `.planning/spikes/002-tiktok-round-trip/README.md`,
  `.planning/spikes/002-tiktok-round-trip/CHECKLIST-human-steps.md`, `.planning/config.json`
- `developers.tiktok.com/doc/content-posting-api-media-transfer-guide` — domain verification,
  chunk-size limits (fetched directly)
- `developers.tiktok.com/doc/content-posting-api-reference-direct-post` — error code vocabulary
  (fetched directly)
- `supabase.com/pricing` — free-tier storage/egress limits (fetched directly)
- `pip index versions supabase`, `gsd-tools query package-legitimacy check` — registry/legitimacy
  checks run this session
- `MEDIA_SYSTEM_BRIEF.md` §A1 (grepped this session) — Instagram container→publish, Facebook
  endpoints, quotas, rate-limit header, all pre-tagged `[V]` by the project's own research

### Secondary (MEDIUM confidence)

- `docs.zernio.com/platforms/tiktok`, `/platforms/instagram`, `/platforms/facebook`,
  `/guides/rate-limits`, `/analytics/get-analytics` — fetched via WebFetch this session (a
  summarizing tool over vendor documentation, not raw HTML inspection)
- `zernio.com/pricing`, `zernio.com/blog/tiktok-posting-api` — vendor marketing pages, `[M]` per
  CLAUDE.md's evidence discipline regardless of fetch method
- WebSearch results referencing `developers.facebook.com` (Reels 3-phase upload, Page Stories API,
  Insights metric names) — not independently WebFetched from the primary URL directly this
  session
- WebSearch results on Meta's AI-content-labeling/C2PA mechanism (`about.fb.com`,
  `transparency.meta.com`)
- WebSearch results on `supabase-py` upload/upsert behavior (official Supabase docs pages and
  GitHub discussions, referenced via search snippets)
- `github.com/zernio-dev/n8n-nodes-zernio` — community node, corroborating "API key" auth
  generically but not the exact header name

### Tertiary (LOW confidence, flagged for validation)

- The "server-side fetch-and-relay" inference for TikTok media delivery via Zernio (circumstantial
  chunk-size match, not a direct statement) — Common Pitfalls #5, Assumption A1
- Facebook AI-disclosure field absence (absence-based, not a confirmed exclusion) — Open
  Question 2, Assumption A3
- Zernio's exact authentication header name (unconfirmed) — Common Pitfalls #9, Assumption A4

## Metadata

**Confidence breakdown:**
- Standard stack: **HIGH** — every package is already pinned/proven in Phase 1; no new installs;
  the one new-to-this-session package (`zernio-sdk`) was found and deliberately excluded, not
  adopted.
- Architecture: **MEDIUM** — CONTEXT.md's decisions are locked and well-reasoned, but this session
  surfaced two unresolved requirement-vs-bridge tensions (REQ-015's pre-flight semantics and the
  two-track TikTok work; REQ-002's Facebook disclosure gap) that need explicit resolution before
  tasks can be written with full confidence — see Open Questions 1–3.
- Pitfalls: **HIGH** — most are grounded in either verified in-repo code or officially-documented
  platform behavior fetched directly this session; the few genuinely unconfirmed items (TikTok
  media-delivery mechanism, Zernio's auth header) are explicitly flagged rather than papered over.

**Research date:** 2026-08-27
**Valid until:** Provider-specific findings (Zernio's documented fields, pricing, rate limits) —
treat as needing re-confirmation at execution time regardless of elapsed days, since D-32's own
philosophy is "the live call is the real test," and Zernio is a small, fast-moving vendor (its own
Python SDK was published the same day as this research). Platform-mechanics findings sourced
directly from `developers.tiktok.com` and `supabase.com` — 30 days is reasonable. Treat anything
tagged `[M]` in this document (Zernio's audited-client claim, its pricing) as never expiring into
`[V]` on the strength of elapsed time alone — only D-32's probe or an equivalent primary-source
confirmation does that.
