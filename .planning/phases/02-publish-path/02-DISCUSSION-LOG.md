# Phase 2: Publish path - Discussion Log

> **Audit trail only.** Do not use as input to planning, research, or execution agents.
> Decisions are captured in CONTEXT.md — this log preserves the alternatives considered.

**Date:** 2026-08-27
**Phase:** 2-publish-path
**Areas discussed:** Bridge provider & channel coverage, Media delivery, Entry point & approval,
Metrics cadence & gap detection

**Session note:** this discussion resumed a session that stopped at `present_gray_areas` on
2026-08-25 with nothing decided. The operator had asked for the question itself to be clarified
before selecting, so the four areas were re-presented with an explanation of what selecting one
commits to. All four were selected.

**Research note:** area 1's first question was a factual gate, not a preference, so provider
documentation was fetched live before asking rather than asking the operator to guess. That fetch
changed the outcome — see below.

---

## Bridge provider & channel coverage

### Q1 — Which bridge provider does Phase 2 build against?

| Option | Description | Selected |
|--------|-------------|----------|
| Zernio | Passes both invariant gates: `video_made_with_ai`, plus a real creator-info endpoint returning TikTok's own `privacyLevels` enum. $6/account, first 2 free. | ✓ |
| Ayrshare | Exposes `isAIGenerated` (video-only) but no `creator_info` endpoint, so an adapter structurally cannot make the mandatory pre-publish call. $149/mo. | |
| Neither — reopen D-29 | Fall back to waiting on our own TikTok audit and building the `api` adapter directly. | |

**User's choice:** Zernio
**Notes:** Decided on the invariant gate, not price. Ayrshare's own docs say the API "only allows
*setting* post-level options, not retrieving creator metadata" — a direct contradiction of
`PublisherPort.creator_info()`, which exists so that no adapter can be written that structurally
cannot make the call. Ayrshare's privacy vocabulary is also its own (`public`/`private`/
`followers`/`friends`) rather than TikTok's, so REQ-032's `SELF_ONLY` cap would have rested on an
inference. Zernio being ~25x cheaper was a consequence, not the reason.

### Q2 — One adapter through Zernio for all three channels, or route only TikTok through the bridge?

| Option | Description | Selected |
|--------|-------------|----------|
| All three via Zernio | One adapter, one auth model, one payload shape. Zernio covers IG Reels/Stories/carousel/feed with `isAiGenerated` on all four, plus Facebook. | ✓ |
| TikTok via Zernio, Meta direct | Bridge only where the audit blocks us; IG/FB via our own Development Mode Graph app. Two adapters. | |
| All three via Zernio, Meta direct as fallback | Ship the single adapter now, keep the port shaped for a direct Meta swap later. | |

**User's choice:** All three via Zernio
**Notes:** Surfaced during research and recorded so it is not misremembered — on Meta the bridge
buys *no audit relief*. Zernio has users connect their own Meta account via OAuth rather than using
a shared Meta app, and Development Mode with owned accounts as Testers already worked for free.
What it buys on Meta is a single API surface. The consequence is that REQ-029's "never link posts"
must now be enforced in our payload builder rather than by Meta's API shape.

### Q3 — How does REQ-032's SELF_ONLY cap apply when publishing through Zernio's audited app?

| Option | Description | Selected |
|--------|-------------|----------|
| Probe once, then trust | Pinned to `SELF_ONLY` in code until one `PUBLIC_TO_EVERYONE` post is verified as actually publicly visible from a logged-out view. Passing flips a stored flag. | ✓ |
| SELF_ONLY applies per-adapter | The cap is scoped to our own unaudited `api` adapter; the Zernio adapter posts public from the first post with no probe gate. | |
| SELF_ONLY until our own audit | The cap applies to every adapter regardless of whose app carries the call. | |

**User's choice:** Probe once, then trust
**Notes:** This resolves an open question neither REQ-032 nor D-29 settled. The failure mode is
specific: a post that *accepts* `public` and silently lands private, which a 200 response cannot
detect. Zernio's audited-client claim is vendor marketing about how TikTok treats its own client —
`[M]` under the project's tagging rules — and D-29's entire premise rests on it. Treating it as a
prior the system tests is the evidence-discipline-consistent answer.

### Q4 — How do we talk to Zernio's HTTP API, given REQ-003's static tripwire?

| Option | Description | Selected |
|--------|-------------|----------|
| Hand-written narrow client | Only `creator_info`, `publish` and the metrics read are written. Like/follow/comment/DM endpoints never exist. | ✓ |
| Vendor SDK, tripwire exempts it | Less mapping code, vendor-maintained field updates; tripwire allowlists the SDK module. | |
| Vendor SDK, wrapped and re-exported | SDK internally, narrow facade externally, tripwire points at the facade. | |

**User's choice:** Hand-written narrow client
**Notes:** Zernio's per-account price bundles "inbox (comments + DMs)", so the same credential can
engage. A vendor SDK would put that capability in the process one import away, and the REQ-003
tripwire would pass only because it had been told to ignore the module — the "governance model is
decorative" failure REQ-008 exists to prevent. Keeping the payload builder ours is also what makes
REQ-029 and REQ-002 enforceable structurally.

---

## Media delivery

### Q1 — Where does the finished asset physically live?

| Option | Description | Selected |
|--------|-------------|----------|
| Supabase Storage | Same account and credential as the system of record; asset sits next to the `publications` row referencing it. | ✓ |
| Vercel Blob | Public site already on Vercel; CDN egress. Second storage vendor and second credential. | |
| Local disk + tunnel | No storage cost, no upload step. Depends on the desktop being awake and reachable. | |

**User's choice:** Supabase Storage
**Notes:** Constrained rather than freely chosen — Zernio's Instagram docs require "Media URLs must
be publicly accessible (no authentication required)" and expose no direct file-upload endpoint for
posts. Local-plus-tunnel was rejected because "publicly accessible, no authentication" is precisely
what a tunnel is not, and because the morning's pool-staleness bursts had just demonstrated the
desktop is not always reachable.

### Q2 — What access model do the asset URLs use?

| Option | Description | Selected |
|--------|-------------|----------|
| Public bucket, UUID-keyed path | Object key is the content UUID REQ-001 already assigns. Stable forever; nothing can expire mid-fetch. | ✓ |
| Signed URL with generous expiry | Time-limited, sized beyond any plausible fetch delay. Limits exposure of the raw asset. | |
| Public during publish, then locked | Public while the publish window is open, private once every channel confirms it fetched. | |

**User's choice:** Public bucket, UUID-keyed path
**Notes:** Signed URLs were rejected because Instagram pulls at container-creation time and TikTok's
`PULL_FROM_URL` fetches asynchronously on its own schedule, so any lifetime is a race to reason
about on every publish — and the failure lands as a platform-side error long after our code
returned. Accepted cost stated plainly: the raw asset is world-readable to anyone holding the URL,
permanently. Noted side benefit: a retried publish re-uploads to the same key, so the upload is
idempotent by construction.

### Q3 — How does the asset get into Supabase Storage?

| Option | Description | Selected |
|--------|-------------|----------|
| Explicit upload step in the publish path | Path takes a local file, uploads, receives the public URL, passes it to the adapter. | ✓ |
| Operator uploads manually, supplies the URL | Nothing to build in Phase 2. | |
| Upload as its own pipeline stage | Distinct stage in `pipeline_stages` with its own resume semantics. | |

**User's choice:** Explicit upload step in the publish path
**Notes:** Phase 3's generator later feeds the same path instead of a human, so a hand-written post
and a generated one travel identically — which is what makes Phase 2 a rehearsal for the real thing
rather than a demo of one case. Rejected as its own stage because the upload is cheap to retry and
stage machinery is not what this phase needs to prove.

### Q4 — After a post publishes, what happens to the asset bytes?

| Option | Description | Selected |
|--------|-------------|----------|
| Keep indefinitely for now | Assets stay until there are real numbers to size a policy from. Revisit in Phase 7. | ✓ |
| Delete after the maturation window closes | Bounded storage growth from day one. | |
| Keep a downscaled proxy, drop the original | Retain a reference copy, discard full resolution. | |

**User's choice:** Keep indefinitely for now
**Notes:** Deliberately builds no deletion path — `delete` is one of REQ-010's three hook-gated
verbs, and creating a gated capability with no caller would be worse than keeping bytes. Phase 6
needs the artifact as ground truth; a platform URL can 404 or lose the original encoding.

---

## Entry point & approval

### Q1 — How does a hand-written item enter the system?

| Option | Description | Selected |
|--------|-------------|----------|
| CLI command | Writes the `content_items` row, assigns the REQ-001 UUID, hands off to the publish path. | ✓ |
| YAML file the system picks up | Reviewable, version-controllable; needs a watcher and a parse-error path. | |
| Hand-inserted DB row | Zero code; bypasses whatever validation the real entry point will have. | |

**User's choice:** CLI command
**Notes:** Scriptable, so success criterion 2's crash-injection tests drive the real entry point
rather than a test-only shim. Follows the existing `ops/` module pattern.

### Q2 — What counts as the approval REQ-001 requires be written in the same transaction as the outbox intent?

| Option | Description | Selected |
|--------|-------------|----------|
| Telegram approval | Reuses `notify/telegram.py`'s `request_approval`, already proven to reach the operator's phone. The reply opens the transaction. | ✓ |
| CLI confirm at submit time | Simplest thing satisfying the same-transaction requirement; keeps Phase 2 self-contained. | |
| Auto-approve the hand-written case | Nothing blocks; an auto-approval marker is written with `begin_intent`. | |

**User's choice:** Telegram approval
**Notes:** Auto-approval was rejected because the approval row would exist while encoding no
decision — REQ-001's guarantee structurally present and semantically empty, first genuinely tested
in Phase 5 with generated content. Known consequence accepted: an unattended publish now blocks on
a human, correct at Phase 2 volume, flagged for Phase 5 revisit.

### Q3 — One approved item, three channels. TikTok publishes, Instagram fails. What happens?

| Option | Description | Selected |
|--------|-------------|----------|
| Per-channel independent, retry only the failure | Each channel gets its own intent and `publications` row; retry re-attempts only the failed one. | ✓ |
| All-or-nothing across the three | Any failure marks the item failed and nothing is considered published. | |
| Per-channel, but pause the rest on first failure | Publish in order, stop at the first failure pending a human look. | |

**User's choice:** Per-channel independent, retry only the failure
**Notes:** Largely implied by the schema already — `publications` is one row per
`(content_item_id, channel_id)` with a `UNIQUE idempotency_key`. All-or-nothing was rejected as a
lie about the world: the TikTok post exists and cannot be unpublished, so the record would
contradict reality.

### Q4 — Where do the REQ-001 and REQ-002 checks actually get enforced, given PreToolUse hooks fire on agent tool calls and Phase 2 has no agents?

| Option | Description | Selected |
|--------|-------------|----------|
| One guard function, hook delegates to it | Checks live in one function the publish path calls unconditionally; Phase 5's hook calls the same function. | ✓ |
| Wire a real SDK tool now | Define publish as an actual SDK tool so the hook is genuinely in the loop. Literal compliance. | |
| Plain guard now, hook in Phase 5 | Straightforward check now, hook later. Two implementations of one invariant. | |

**User's choice:** One guard function, hook delegates to it
**Notes:** This was raised as a tension in REQ-001 as literally written — the invariant names an
enforcement point that does not exist in the path Phase 2 builds. Resolved rather than papered
over. Also captured: Phase 2 must call `gates.register_gated_tool()` with its concrete publish tool
name, or REQ-010's deny-all silently stops covering it (the WR-07 failure shape).

---

## Metrics cadence & gap detection

### Q1 — On what cadence does the metrics collector run?

| Option | Description | Selected |
|--------|-------------|----------|
| Daily per live publication, until window close + margin | Real time series; daily is coarse enough that no rate budget is near its edge. | ✓ |
| Once at window close | One reading per publication at day 10 TikTok / day 3 Instagram. Minimum calls and rows. | |
| Hourly early, tapering | Dense early sampling to capture the velocity curve. | |

**User's choice:** Daily per live publication, until window close + margin
**Notes:** Single-terminal-reading was rejected because a missed collection past Instagram's 90-day
retention loses the number permanently — the exact loss REQ-016 exists to prevent. Hourly was
rejected as resolution REQ-004 forbids acting on anyway.

### Q2 — What counts as a collection "gap" that raises an alert?

| Option | Description | Selected |
|--------|-------------|----------|
| Tiered by recoverability | Missed day = warning while still backfillable; escalates to alert when the loss becomes permanent or decision-relevant. | ✓ |
| Any missed collection alerts | Every missing row raises an alert immediately. | |
| Alert only at window close | One check when the maturation window shuts. | |

**User's choice:** Tiered by recoverability
**Notes:** Phase 1's CR-01 was raised as a direct precedent and carried into the decision — a gap
detector that checks whether the collector *ran* rather than whether *rows appeared* reproduces the
bug where "the act of failing to make progress was what kept the run looking alive". Alert-on-every-
miss was rejected because a channel that cries wolf is one the operator stops reading.

### Q3 — What goes in `metrics_timeseries.metric_name`?

| Option | Description | Selected |
|--------|-------------|----------|
| Store raw, map at read time | Persist the provider's own field name, source-prefixed; cross-platform notions are a versioned read-time mapping. | ✓ |
| Normalize on write | Translate to a canonical vocabulary as rows are written; uniform query surface. | |
| Store both | Raw row plus normalized row; fidelity and uniformity, at double the rows. | |

**User's choice:** Store raw, map at read time
**Notes:** Normalize-on-write was rejected explicitly on evidence-discipline grounds: if we later
learn TikTok's "views" counted something different from Instagram's, every historical row would
already assert they were the same — the `[M]`-laundered-into-fact failure `CLAUDE.md` names as most
likely to sink the project. Exact provider field names remain unverified and are logged as a
research item.

### Q4 — How does REQ-016's proactive-backoff requirement apply when the bridge sits between us and Meta's rate-limit headers?

| Option | Description | Selected |
|--------|-------------|----------|
| Honor whatever the bridge exposes, record the gap | Parse Zernio's own rate-limit signalling; amend REQ-016 stating the named mechanism is not visible on this path. | ✓ |
| Require the bridge to pass the header through | Treat upstream rate-limit visibility as a provider gate, verified before the adapter is planned. | |
| Defer backoff entirely to Phase 5 | Build nothing at Phase 2 volumes; ship REQ-016 Partial with written justification. | |

**User's choice:** Honor whatever the bridge exposes, record the gap
**Notes:** Second requirement-versus-bridge tension of the session. Through Zernio, Meta's
`X-Business-Use-Case-Usage` header goes to Zernio, not to us, so REQ-016's stated verification is
not satisfiable on the chosen path. Resolved by preserving the requirement's intent (never discover
a limit by hitting a 429) and amending the document rather than passing a test that no longer means
what it claims.

---

## Claude's Discretion

None delegated explicitly — the operator selected the recommended option in all sixteen questions.
Standing discretion under `CLAUDE.md`'s "just do it" clause applies: tests, refactors, logging,
error handling, and library-level choices inside the decided stack.

## Deferred Ideas

- **Approval at volume** — D-39 blocks an unattended publish on a human. Phase 5 must revisit.
- **Measured retention policy for asset bytes** — Phase 7, with volume data rather than a guess.
- **Our own `api` adapter for TikTok** — endgame once REQ-032's audit clears; operator track, not
  Phase 2 work.
- **Pointing `zarzilla.com` at the Vercel project** — closes the policy-page domain mismatch; gates
  filing our own audit.
- **Desktop vs VPS compute** — still the operator's call, not a Phase 2 decision.
- **Packaging the spikes** — `/gsd:spike --wrap-up` would make SPIKE-002's transcriptions reachable
  by downstream agents automatically.
