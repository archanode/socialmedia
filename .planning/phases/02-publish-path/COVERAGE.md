# API Coverage — Phase 2 (Publish path)

> Full coverage by default. Opt-outs are explicit, reasoned decisions. Format precedent:
> Phase 1's COVERAGE.md. Each surface below starts from its own full-coverage baseline —
> nothing is inherited from Phase 1's matrix or from a sibling surface (a first-class/fallback
> asymmetry cannot accumulate silently).

Phase 2's external surfaces: **Zernio** (the D-30 bridge — the live transport for all three
platform channels), **the three platform surfaces as reachable through Zernio** (decided per
platform, not once), **Supabase Storage** (D-34 media delivery), and **TikTok direct OAuth**
(the separate REQ-015 track). Telegram and Supabase Postgres were decided in Phase 1's matrix
and are unchanged.

## Zernio bridge API

| capability | decision | reason |
|---|---|---|
| `zernio.publish` (per-platform post creation) | INTEGRATE |  |
| `zernio.tiktok.creator-info` (`GET /accounts/{id}/tiktok/creator-info`) | INTEGRATE |  |
| `zernio.analytics.get-analytics` (per-post metrics) | INTEGRATE |  |
| `zernio.rate-limit headers` (`X-RateLimit-*`, `Retry-After`) | INTEGRATE |  |
| `zernio.inbox` (comments + DMs, bundled in the per-account price) | OPT-OUT | REQ-003 -- no automated outbound engagement, ever. The credential CAN engage; our hand-written client (D-33) structurally cannot, and the AST tripwire enforces the absence. See note [1]. |
| `zernio.account-management` (connect/list/disconnect accounts) | OPT-OUT | account connection is a one-time operator dashboard OAuth action (D-31); the runtime only needs the accountId, recorded once in accounts.credential_ref (RESEARCH Pattern 3). No runtime caller. |
| `zernio.instagram.account-status` (pre-flight equivalent) | OPT-OUT | RECORDED ABSENCE, not a choice -- Zernio documents no Instagram account-status endpoint. The absence is typed: `AccountStatusUnavailable` -> logged skip, never publish-blocking. See note [2]. |
| `zernio.facebook.account-status` | OPT-OUT | same recorded absence — and same typed `AccountStatusUnavailable` -> logged-skip code path — as Instagram's row. |
| `zernio-sdk` (vendor Python SDK) | OPT-OUT | D-33 + package-legitimacy verdict SUS (published same-day as research). Never installed, never imported; import ban asserted by the plan 02-04 tripwire. |
| `zernio.scheduling` (provider-side scheduled posting, `draft` mode) | OPT-OUT | scheduling is ours — APScheduler + the pipeline state machine own timing (Brief §B4); `draft: false` always. A provider-side schedule would be a second source of truth for publish state. |
| `zernio.lookup-post-by-external-reference` (the D-14 recovery probe) | OPT-OUT | RECORDED ABSENCE, not a choice -- Zernio documents no read surface keyed on a caller-supplied external reference, so `published_post_id()` is deliberately unimplemented. See note [3]. |

## TikTok (as reachable through Zernio)

| capability | decision | reason |
|---|---|---|
| `tiktok.video-post` (with full settings vocabulary incl. `video_made_with_ai`) | INTEGRATE |  |
| `tiktok.photo-post` (`media_type=photo`, `photo_cover_index`) | OPT-OUT | UNTIL PROBED -- REQ-002: whether `video_made_with_ai` applies to photo posts is unconfirmed (A2). Refused-closed until a ('tiktok','ai_disclosure','photo') probe row exists. See note [4]. |
| `tiktok.privacy_level=PUBLIC_TO_EVERYONE` | OPT-OUT | UNTIL PROBED -- D-32/REQ-032 — SELF_ONLY pin until the logged-out visibility probe passes (plan 02-07). A stored flag, not a code path. |
| `tiktok.commercialContentType` (brand_organic / brand_content) | INTEGRATE | field carried in the builder vocabulary, set 'none' for now — no branded-content deals exist; the field is wired so Phase 5 tactics can set it without a builder change. |
| `tiktok.like / follow / comment / DM` | OPT-OUT | REQ-003 — explicit, enforced platform violation with a documented ladder [V]. Permanent exclusion; visible refusal is the point of this row. |

## Instagram (as reachable through Zernio)

| capability | decision | reason |
|---|---|---|
| `instagram.feed-post` (image) | INTEGRATE |  |
| `instagram.reel` (`shareToFeed`) | INTEGRATE |  |
| `instagram.story` (`contentType=story`) | INTEGRATE |  |
| `instagram.carousel` (`mediaItems`, up to 10 mixed) | INTEGRATE |  |
| `instagram.isAiGenerated` | INTEGRATE | REQ-002 invariant — documented to cover all four content types [CITED docs.zernio.com]; may not be opted out at any price (Phase 1 COVERAGE.md's standing note). |
| `instagram.firstComment` | INTEGRATE | carried in the builder vocabulary; unused until Phase 5 tactics want it — wiring now avoids a builder change later. |
| `instagram.like / follow / comment-spray / DM` | OPT-OUT | REQ-003 — permanent exclusion, recorded visibly per surface. |

## Facebook (as reachable through Zernio)

| capability | decision | reason |
|---|---|---|
| `facebook.photo-post` (native upload, `mediaItems`) | INTEGRATE | PROBE-GATED -- payload wired with `provenance_info` as if forwarded; the guard refuses until an ai_disclosure probe row is observed. REQ-002 stands unamended. See note [5]. |
| `facebook.reel / video` (native upload) | INTEGRATE | PROBE-GATED -- Meta documents NO provenance parameter for video [V-negative]; refused-closed until a disclosure path is observed. See note [6]. |
| `facebook.story` | INTEGRATE | PROBE-GATED -- whether Stories follow the photo or video shape is the residual Open Question 2 item; resolves empirically. |
| `facebook.link-post` | OPT-OUT | REQ-029 — never link posts (0.05% engagement [E]); structurally unbuildable in build_facebook_post_info. Permanent. |
| `facebook.like / follow / comment-spray / DM` | OPT-OUT | REQ-003 — permanent exclusion, recorded visibly per surface. |

## Supabase Storage (D-34/35/36)

| capability | decision | reason |
|---|---|---|
| `storage.upload` (upsert, content-type) | INTEGRATE |  |
| `storage.get_public_url` | INTEGRATE |  |
| `storage.delete / remove` | OPT-OUT | D-37 — asset bytes kept indefinitely for Phase 6 ground truth; delete is a REQ-010 hook-gated verb with no caller this phase. Revisit in Phase 7 with a measured retention policy. |
| `storage.signed-urls` | OPT-OUT | D-35 — a URL with a lifetime is a race against Instagram's fetch-at-container-time and TikTok's async fetch; rejected in discuss-phase. |
| `storage.bucket-management` (create/policy) | OPT-OUT | one-time operator/console action creating the public `content-assets` bucket; no runtime caller. |

## TikTok direct OAuth (separate REQ-015 track — NOT the publish path)

| capability | decision | reason |
|---|---|---|
| `oauth.authorize` + `oauth.token` (refresh rotation) | INTEGRATE |  |
| `creator_info.query` | INTEGRATE |  |
| `post.publish.video.init` + `status.fetch` (SELF_ONLY) | INTEGRATE | ported from the spike; SELF_ONLY only — REQ-032's cap holds until audit. |
| `direct public posting` | OPT-OUT | REQ-032 — unaudited clients are restricted to private viewing [V]; the `api` adapter endgame waits on the audit track. Zernio carries public posting meanwhile (D-29). |
| `tiktok.research-api` | OPT-OUT | commercial users explicitly ineligible [V] (REQUIREMENTS.md Out of Scope). |

## Reason notes

The six reasons below were moved out of the table so every row fits the matrix
schema's 200-character reason field. Nothing was cut: each note is the full original
text, and the table row above it carries the operative claim plus a pointer here. The
decision column was likewise normalized to the schema's `INTEGRATE` / `OPT-OUT`
vocabulary -- `INTEGRATE (probe-gated)` and `OPT-OUT (until probed)` now lead their
reason with that qualifier instead, which is exactly what the Evidence note below
already said they meant: "Probe-gated rows are INTEGRATE-with-a-gate, not opt-outs."

**[1] `zernio.inbox`**

REQ-003 — no automated outbound engagement, ever. The credential CAN engage; our hand-written client (D-33) structurally cannot, and the AST tripwire (plan 02-04) enforces the absence. Reply handling arrives, restricted, with the Community Manager in Phase 5.

**[2] `zernio.instagram.account-status`**

**recorded absence, not a choice** — Zernio documents no account-status endpoint for Instagram (RESEARCH Open Question 3 resolution requires recording this rather than silently skipping pre-flight). In code the absence is typed: `creator_info()` raises `AccountStatusUnavailable` (connectors/ports.py, 02-01) and the orchestrator maps exactly that exception to a logged `publish.preflight_skipped` — a graceful skip, never a publish-blocking failure; any other creator_info error still fails the channel closed. Revisit if Zernio ships one.

**[3] `zernio.lookup-post-by-external-reference`**

**recorded absence, not a choice** — Zernio documents no read surface keyed on a caller-supplied external reference **on the six documented pages fetched 2026-08-27** (`/analytics/get-analytics`, `/guides/authentication`, `/guides/rate-limits`, `/platforms/tiktok`, `/platforms/instagram`, `/platforms/facebook`). No API index or endpoint reference was fetched, so this is what was CHECKED, not a survey of the API — narrowed 2026-08-28 at UAT test 5, where the original wording overclaimed. `GET /analytics/get-analytics?postId=` accepts Zernio's own post id or the *platform's* external post id `[CITED]`; both are values a successful publish RESPONSE carries, and after the crash the probe exists for we hold neither. So `connectors/zernio_client.py` deliberately does **not** implement the optional `published_post_id()` capability (plan 02-01's forward obligation, resolved 2026-08-27 in plan 02-04): the orchestrator's `getattr` misses, `_probe_published` raises `NeedsOperator`, the write-ahead marker is left in place and nothing is retried. A probe built on the analytics endpoint would answer "how did that post do", not "does a post exist for this content item" — turning a known-uncertain state into a confidently wrong one, which is the double-post REQ-001 forbids. Revisit only if Zernio ships a lookup by external reference; do not implement it against an endpoint that answers a different question.

**Forward obligation on plan 02-07 (WINDOWS #16).** The analytics endpoint is the only candidate this note rules out, and it is not the only one imaginable: a post-list or post-history endpoint would permit a real probe — enumerate the account's recent posts, match on the caption or an embedded idempotency token, and answer *does a post exist for this content item* rather than *how did it do*. That design is considered nowhere in this phase. When 02-07 brings an account and a live API reference, spend ten minutes looking for such an endpoint before this absence hardens into permanent design. The cost of being wrong is not abstract: every crash between the platform call and the local record halts that channel until a human runs `ops.publish_recover`, and Phase 3 publishes at volume.

**[4] `tiktok.photo-post`**

UNTIL PROBED -- REQ-002 — whether `video_made_with_ai` applies to photo posts is unconfirmed (Assumption A2). Refused-closed by the guard until an ('tiktok','ai_disclosure','photo') capability probe row is observed. Not a permanent exclusion — a probe-gated deferral.

**[5] `facebook.photo-post`**

PROBE-GATED -- payload wired with `provenance_info` as if forwarded (Open Question 2 resolution); guard refuses until an ai_disclosure probe row is observed — REQ-002 stands unamended. ~~Likeliest first-resolved Facebook channel.~~

> **Open Question 2 resolved NEGATIVE, 2026-08-31.** The "as if forwarded" wiring was an `[M]`
> assumption made 2026-08-27. It is now contradicted by three independent observations:
>
> 1. `docs.zernio.com/platforms/facebook` documents **no** AI-disclosure field. Its request schema
>    is `content`, `mediaItems`, `platforms`, `publishNow`, `facebookSettings`, and under
>    `platformSpecificData`: `contentType`, `title`, `firstComment`, `pageId`, `facebookSettings`
>    (`draft`, `carouselCards`, `carouselLink`, `textFormatPresetId`), `geoRestriction`. No
>    `provenance_info`, no equivalent, no AI section.
> 2. The Zernio **dashboard** offers no AI-disclosure toggle when posting a Facebook image —
>    observed by the operator, 2026-08-31, on a real post.
> 3. **Control run, so this is not a documentation-reading artifact:**
>    `docs.zernio.com/platforms/instagram` documents `isAiGenerated` *and* a dedicated
>    "AI-Generated Media Label" section. The same method finds Instagram's field and does not find
>    Facebook's, because Facebook's is not there.
>
> Meta's side is not the problem: `provenance_info` on the Page `/photos` edge is `[V]`. The bridge
> is the problem — it exposes no way to set it.
>
> **Consequence, stated plainly.** Facebook's status changes in KIND, not degree. It was "refused
> until observed". It is now **"refused because the provider cannot disclose"**, and under REQ-002
> that is not a gate awaiting evidence — the probe can never legitimately pass, because there is
> nothing to observe working. Facebook is unpublishable through the Zernio bridge.
>
> **What would change this,** in decreasing order of cheapness: (a) Zernio support confirming an
> UNDOCUMENTED passthrough — the D-47 question, which this finding makes decisive rather than
> optional, and which must still be verified on the wire before any probe row is written; (b) Zernio
> shipping the field; (c) publishing Facebook through a different path entirely. Note the standing
> caveat from WINDOWS #16: no Zernio API *index* has ever been fetched, so "not in these pages" is
> narrower than "not in the API" — but with the dashboard agreeing, two of the three plausible
> hiding places are now checked.
>
> **Not changed, deliberately:** the guard, the builder, and REQ-002. Facebook was already
> refused-closed and still is. This finding does not alter one line of behaviour — it corrects what
> the refusal MEANS, so nobody later reads it as a formality waiting on a probe someone forgot to
> record.
**[6] `facebook.reel / video`**

PROBE-GATED -- Meta documents NO provenance parameter for video [V-negative]; refused-closed until a disclosure path is observed for the media type. Cross-posted Reels are the REQ-029 use case once resolved.


## Evidence note

Every INTEGRATE row maps to a concrete plan: publish/creator-info/analytics to plans 02-01/02-03/
02-04/02-05, the direct-OAuth rows to 02-02/02-06, Storage to plan 02-08 Task 2 (split out of
02-01 for context budget; production builder wiring is 02-08 Task 1, and the production
per-account ZernioPublisher adapter factory — the default `adapters` for ops/submit and the
collector's `production_client_factory` — is 02-08 Task 3 and 02-05 Task 1 respectively). Probe-gated rows are
INTEGRATE-with-a-gate, not opt-outs: the code path exists and is tested; only the live permission
is withheld until observation (D-32 pattern). REQ-003 rows appear explicitly on all three platform
surfaces by design — the visible refusal is the coverage record working as intended.
