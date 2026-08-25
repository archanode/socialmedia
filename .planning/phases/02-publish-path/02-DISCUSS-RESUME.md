# Phase 2 discuss — resume point

**Written:** 2026-08-25 (session paused for machine shutdown)
**Status:** `/gsd:discuss-phase 2` was in progress, stopped at `present_gray_areas`.
**Nothing was decided yet.** No CONTEXT.md, no checkpoint JSON — there was nothing
to checkpoint, because the workflow only writes one after an area completes.

## Resume with

```
/gsd:discuss-phase 2
```

It will re-run cleanly from `initialize`. This file is a shortcut past the ~20
minutes of context loading, not a substitute for the workflow.

---

## Where exactly we stopped

The four gray areas below were presented as a multi-select. The operator asked to
clarify the question before selecting, and then the session ended. **Re-present
these four**, but ask first what they wanted clarified.

## What was already loaded (so you can skip re-deriving it)

- `.planning/PROJECT.md`, `REQUIREMENTS.md`, `STATE.md`
- `01-CONTEXT.md` — D-01…D-29
- `.planning/spikes/002-tiktok-round-trip/README.md`
- Codebase scout: no `.planning/codebase/*.md` maps exist, so this was a grep
  fallback over `connectors/`, `db/`, `tools/hooks/`, `notify/`, `db/migrations/`

`gsd query init.phase-op 2` returns: `phase_name: "Publish path"`,
`phase_slug: "publish-path"`, `padded_phase: "02"`, `has_context: false`,
`has_plans: false`, `plan_count: 0`. Todo matches: **0**. ADVISOR_MODE: **false**
(no USER-PROFILE.md). Discuss mode: **discuss** (default, interactive).

---

## Domain boundary (fixed by ROADMAP.md — do not widen)

A hand-written post publishes to Instagram, Facebook and TikTok; it cannot
double-publish under retry; its metrics come back three days later.

Requirements in scope: **REQ-001, REQ-002, REQ-003, REQ-015, REQ-016, REQ-029,
REQ-032.**

## Carried forward — do NOT re-ask these

| Ref | Decision |
|---|---|
| **D-29** | TikTok publishes through a **`bridge`** (provider's pre-approved app). `api` is the endgame post-audit; `browser` is rejected outright. |
| **D-10** | Fake→live swap is a transport change and nothing else. |
| **D-12/13/14** | The write-ahead intent primitive **already exists** — `db/outbox.py`. REQ-001 reuses it, does not rebuild it. Detection is the requirement; survival is not always possible. |
| Kickoff | Meta via **Development Mode**, owned accounts as Testers, **no App Review**. |
| REQ-029 | Facebook is redistribution only. Native uploads, **never** link posts. |

## Phase 1 assets Phase 2 builds on

- `connectors/ports.py` — `PublisherPort` already carries `creator_info()` and a
  **required** `post_info` on `publish()`. `PlatformError` carries payload+status.
  `FailMode` vocabulary: `timeout`, `4xx`, `partial_write`, `network_reset`.
- `db/outbox.py` — `begin_intent` / `clear_intent` / `pending_intents`,
  `AlreadyInFlight`, `IntentNotFound`, `CrashInjected`. No `recover()` by design
  (D-14: probing whether a side effect happened is per-kind, owned by the adapter).
- `db/migrations/002_full_schema.sql` — `publications.idempotency_key TEXT NOT NULL
  UNIQUE`, `publications.ai_disclosed BOOLEAN NOT NULL DEFAULT false`,
  `metrics_timeseries` already exist.
- `tools/hooks/gates.py` — `register_gated_tool()` is waiting for Phase 2's
  concrete publish tool names. Gate is currently deny-all for publish/spend/delete.
- `notify/telegram.py` — working `request_approval(text, content_item_id)`.
- `connectors/fakes/fake_tiktok.py` — `build_post_info()` refuses to let `is_aigc`
  be anything but `True`; `publish()` re-checks it. Untranscribed fields say
  `PLACEHOLDER` inline.

---

## The four gray areas, verbatim — re-present these

### 1. Bridge provider & channel coverage
Zernio (~$6/account) vs Ayrshare ($149/mo) vs something else — both prices are
`[M]` and need live verification. **The hard gate goes first:** does the provider
expose the `is_aigc` AI-disclosure flag and `creator_info` through its API? If not
it is disqualified regardless of price — REQ-002 is an invariant and
non-disclosure is the only documented distribution penalty in this space `[V]`.
Second question: does the bridge carry Instagram and Facebook too, or only TikTok?
That decides whether Phase 2 builds one adapter or three.

### 2. Media delivery to the platforms
Where the finished asset physically lives and how each platform fetches it.
Instagram's container API needs a publicly-reachable URL; TikTok offers
`FILE_UPLOAD` vs `PULL_FROM_URL` (`source_info` shapes transcribed in SPIKE-002).
Supabase Storage, Vercel blob, or local? This choice reaches into Phase 3.

### 3. Entry point & approval for the hand-written post
How a hand-written item enters the system in Phase 2 — CLI command, YAML file,
hand-inserted DB row? And what counts as the "approval" that REQ-001 requires be
written **in the same transaction** as the outbox intent: Telegram
`request_approval` (already built), a CLI confirm, or auto-approve for the
hand-written case?

### 4. Metrics collection cadence & gap detection
REQ-016: what schedule the collector runs on, which metric names per platform, and
what specifically counts as a "gap" that raises an alert rather than passing
silently. Instagram Insights retain only **90 days** `[V]`, so our warehouse is the
record, not the platform. Facebook backoff must read
`X-Business-Use-Case-Usage` proactively rather than reacting to 429s.

---

## Two things flagged before the questions — still open

1. **Unpackaged spikes.** `.planning/spikes/MANIFEST.md` exists but there is no
   packaged findings skill, so SPIKE-002's transcriptions are only reachable by
   reading the spike directory. `/gsd:spike --wrap-up` would make them available
   to downstream agents automatically.
2. **Success criterion 1 needs real accounts on a real brand, and the asset roster
   does not exist yet.** "One hand-written item publishes successfully to
   Instagram, Facebook and TikTok" cannot be verified against nothing. This is an
   operator dependency, not a design question, but it gates the phase's own
   verification and should be settled during the discussion.

## Also still open, from Phase 1

- **TikTok visibility while unaudited.** REQ-032 caps us at `SELF_ONLY` until the
  audit clears — but D-29's bridge publishes through the provider's *audited* app,
  which is the whole point of choosing it. Whether the `SELF_ONLY` guard applies
  per-adapter is a real Phase 2 decision that neither document settles.
- **Desktop vs VPS compute.** Supabase resolved the data half; where the
  orchestrator process runs is still the operator's call.
