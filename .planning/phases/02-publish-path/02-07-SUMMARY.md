---
phase: 02-publish-path
plan: 07
subsystem: publish
tags: [zernio, instagram, live, openapi, req-001, req-002, transport]

# Dependency graph
requires:
  - phase: 02-08
    provides: the WIRED production path -- production_adapters + upload_asset as defaults, post_info_for as the single construction site
  - phase: 02-04
    provides: ZernioPublisher, the [ASSUMED] transport constants this plan was written to resolve
  - phase: 02-01
    provides: run_submit, the approval->intent->publish ordering, ChannelResult
provides:
  - One hand-written item published LIVE to Instagram through the real path (ROADMAP criterion 1, as amended by D-46)
  - The four [ASSUMED] transport values resolved against the live API (WINDOWS #6-#9)
  - ops/seed_channels.py -- re-runnable channel/accountId seeding
  - The D-34 asset bucket, created and verified publicly fetchable
  - Six defects found and fixed, three of them REQ-violating in production
affects: [phase-03 generation, phase-05 scoring, phase-06 learning loop]

actuals:
  tokens: 52000
  tasks: 3
  commits: 9

tech-stack:
  added: []
  patterns:
    - "A read-only pre-flight before a one-way door: one authenticated GET resolved four assumptions and found the disclosure bug BEFORE the irreversible act, not during it"
    - "Learning a response envelope without side effects: create a draft with no platforms, read the 201, delete it"
    - "Two extractors over one payload are asserted to AGREE, including agreeing there is nothing to find"

key-files:
  created:
    - ops/seed_channels.py
    - tests/test_channel_resolution.py
    - tests/test_post_id_extractors_agree.py
    - tests/test_health_asset_bucket.py
    - tests/test_facebook_submit_payload.py
  modified:
    - connectors/zernio_client.py
    - publish/orchestrator.py
    - publish/upload.py
    - ops/submit.py
    - ops/health.py
    - .planning/WINDOWS.md
    - .planning/ROADMAP.md
    - .planning/REQUIREMENTS.md

key-decisions:
  - "Ran a read-only pre-flight BEFORE the one-way door. It found the publish envelope wrong in almost every key and isAiGenerated landing where the API does not read it -- had we published first, the post would have gone out UNLABELLED while publications.ai_disclosed recorded True"
  - "Corrected the transport against zernio.com/openapi.json v1.0.4 rather than by trial and error against a live brand account"
  - "An ambiguous channel handle is REFUSED, not resolved by dict ordering. channels has no uniqueness constraint on (asset_id, handle) and should not gain one -- a brand legitimately uses one @name across platforms, so the ambiguity is real data and belongs to the caller"
  - "The two post-id extractors are guarded by an agreement test rather than collapsed, because collapsing means changing the port contract (WINDOWS #21). The divergence is now loud instead of silent"
  - "Media items are derived only in the Facebook branch. build_instagram_post_info appends mediaItems whenever given any, and deriving in run_submit would have changed the live payload of the one channel about to make a real post"

patterns-established:
  - "Pre-flight the irreversible: a read-only call against every assumption the one-way door depends on"
  - "Prove the record matches the world: after a partial write, ask the provider what exists rather than trusting either side"

requirements-completed: []
requirements-advanced: [REQ-001, REQ-002]

coverage:
  - id: D1
    description: "One hand-written item publishes live to Instagram through submit -> approval -> guard -> upload -> adapter -> publications"
    requirement: "ROADMAP criterion 1 (D-46 amended)"
    verification:
      - kind: live
        ref: "publications id=2, platform_post_id=6a958f886436ee94a86e110b, ai_disclosed=true, status=published"
        status: pass
      - kind: live
        ref: "GET /v1/posts?accountId=6a95338e77555aae0134988b -> platforms[0].status='published', platformSpecificData.isAiGenerated=true"
        status: pass
    human_judgment: true
  - id: D2
    description: "The Zernio auth-header assumption (A4) is confirmed or corrected on the first live call and recorded"
    requirement: "WINDOWS #8"
    verification:
      - kind: live
        ref: "Authorization: Bearer -> 200; X-API-Key -> 401; no-auth -> 401 (controls prove the 200 means authentication)"
        status: pass
    human_judgment: false
  - id: D3
    description: "D-32's TikTok SELF_ONLY pin is still ARMED at the end of this plan"
    requirement: "REQ-032"
    verification:
      - kind: command
        ref: "ops/record_probe.py --list -> no ('tiktok','public_visibility') row exists"
        status: pass
    human_judgment: false
---

## Performance

Nine commits across one working session. Most of the elapsed time went to the
pre-flight and to diagnosing four failures, not to writing code — which is the
correct ratio for a plan whose entire risk is an irreversible act.

## Accomplishments

**The phase goal, as amended by D-46: one hand-written item published live to
Instagram** through the real path — `ops.submit` → Telegram approval on the
operator's phone → guard → upload → Zernio → `publications` row. Confirmed on
the account by the operator and independently via `GET /v1/posts`, which returns
`platforms[0].status='published'` and `platformSpecificData.isAiGenerated=true`.
REQ-002's disclosure flag is now verified **on a real post**, not in a fake.

Along the way, the four `[ASSUMED]` transport values were resolved, `WINDOWS
#16`'s post-list question was answered, and the D-34 asset bucket was created and
verified publicly fetchable.

## Decisions Made

See `key-decisions` above. The load-bearing one was running a read-only
pre-flight before the one-way door rather than publishing and inspecting
afterwards.

## Deviations from Plan

**TikTok and Facebook are out of scope, per D-46/D-47.** The plan's must-haves
asked for Instagram *and* TikTok plus a live D-32 visibility probe; no TikTok
account exists. Those three truths are preserved verbatim under
`deferred_truths` in `02-07-PLAN.md`.

**Facebook is refused-closed and now known to be structurally so.** Open
Question 2 resolved NEGATIVE: Zernio exposes no AI-disclosure field for Facebook
in its docs, its dashboard, or its full OpenAPI spec, while a control check finds
Instagram's `isAiGenerated` documented with its own section. Under REQ-002 that
makes Facebook unpublishable through this bridge — not "awaiting a probe", but
awaiting a provider capability. `WINDOWS #17`.

## Issues Encountered

Six defects, **three of them REQ-violating in production**, and none catchable by
the 838 tests that were green when the session started.

1. **The publish envelope was wrong in almost every key** (`WINDOWS #18`), and
   `isAiGenerated` was nested under a `settings` key the API ignores. It would
   have been silently dropped: the post published **unlabelled** while
   `publications.ai_disclosed` recorded `True` — REQ-002 violated in a way the
   forensic log calls compliant. Found by the pre-flight, before publishing.
2. **A post intended for Instagram resolved to the Facebook channel.**
   `_resolve_channels` keyed a dict on handle alone and the brand uses one @name
   on both platforms. Caught only because Facebook was refused-closed; with a
   disclosure probe recorded it would have published to the wrong platform and
   reported success.
3. **The D-34 bucket did not exist** and health said "Healthy: no findings" that
   morning. The failure surfaced at upload — *after* the operator had approved on
   their phone (`WINDOWS #19`, now checked).
4. **A successful publish was recorded as failed.** Two post-id extractors with
   different vocabularies; one found the id, the other did not. The record and
   the world disagreed, which is the direction REQ-001 exists to prevent
   (`WINDOWS #21`).
5. **The test suite stopped the production service.** A test executes the real
   installer and relied on an elevation guard that does not exist in an admin
   shell; it left the service Stopped and on Manual start.
6. **`-VerifyOnly` silently broke reboot survival**, and always had — the canary
   sets demand-start and only the full-install path restored auto-start.

A seventh, found while fixing the sixth: `context_report` called an interactive
terminal a service context whenever `SESSIONNAME` was absent, which is the one
lie its own module docstring says would defeat the exercise.

## User Setup Required

Done during this plan: Zernio account and API key, Instagram and Facebook
accounts connected, `supabase_url` stored, the asset bucket created, and a
separate Supabase project for the test suite (`supabase_db_url_test`).

Still outstanding and unchanged: a TikTok developer app, for plan 02-06.

## Next Phase Readiness

The publish path is proven end to end on one platform against a real account.
Phase 3's generator feeds `run_submit` exactly as this hand-written item did
(D-36), so what was exercised here is the same path generated content will take.

Two things Phase 3 should read first: `WINDOWS #17` (Facebook cannot be disclosed
through Zernio, so the C2PA embed is its only route and is itself untested — the
generator in use emits bare PNGs) and `WINDOWS #21` (the extractor duplication,
best collapsed when the port contract is next touched).

## Self-Check: PASSED

Every must-have in scope after D-46 is verified live, and the two deferred ones
are recorded verbatim rather than rewritten.
