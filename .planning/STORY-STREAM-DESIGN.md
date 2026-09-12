# Story-stream build — design & plan (2026-09-12)

Operator asked for a daily story/reel stream alongside the feed, auto-published
with a notification. This is the design to review BEFORE execution. It is
test-first: one real story is produced and its placement verified on a phone
before any daily cadence is turned on.

## 0. Two findings that frame the whole thing

1. **Stories are a RETENTION surface, not a growth one** — the brief's own `[M]`
   evidence (`REQUIREMENTS.md` line 763): "relationship- and recency-driven, a
   retention surface for existing audience, not a discovery surface." The
   operator's goals are installs + new followers (discovery). Stories reach the
   audience we already have. This is a deliberate presence/retention play, not
   an install driver — calibrate expectations accordingly.
2. **REQ-012's exploration band is a FEED control.** It governs weekly feed
   posts, where template convergence (IG's originality push) bites. Stories are
   a separate ephemeral surface. Treating the story stream as outside the feed
   `posts_per_week`/band is both defensible and what avoids the 7/week refusal.
   BUT: whether REQ-012 applies to a new surface is an operator governance call.

## 1. Scope — DECIDED 2026-09-12

- **Stories AND reels** (operator chose the full build). Reels are video, so this
  carries a hard PREREQUISITE — see Phase 0 below — and lifting the operator's
  video-generation pause is an operator safety decision, not mine to assume.
- **Cadence:** 1 story/day/channel + 1 reel/day/channel (IG + FB). Outside the
  feed band (finding 2). Operator-overridable.
- ★ **REQ-012 applicability (still needs ratification):** recommend stories AND
  reels are EXEMPT from the feed exploration band (separate surfaces). Operator
  ratifies — this is how an invariant applies to new surfaces.

## 1a. Phase 0 PREREQUISITE (reels only) — re-validate video generation

Video is operator-paused after three failed attempts (~$3 + credits): garbled
cards (`garbled_text` read lettering as captions, not text-on-objects) and a
casino setting (safety gate, `gambling_positioning_violation`). Both were "fixed
upstream, neither proven by a passing video" (STATE.md). Before ANY reel lane:
  1. Operator explicitly lifts the video pause.
  2. Generate ONE test video through the real agents; confirm it passes all five
     gates AND is visually correct (not garbled, not a casino setting) — the
     gates alone missed both prior failures, so a human looks at it.
  3. Only a passing, operator-approved video unblocks the reel lane.
Stories (image lane) do NOT depend on this and proceed in parallel.

## 2. Architecture — reuse, don't reinvent

Everything needed already exists; the build is wiring, not new subsystems.

- **Content lane:** `generate_variant(kind="image", ...)` with the `story_image`
  format (9:16). The copywriter + art-director agents write the caption + scene
  (gate-passing, on-brand) — NOT hand-written. The 5 QA gates + sandbox panel
  run unchanged. No video-gen dependency.
- **Placement → `contentType=story`:** already plumbed. A `story_image` item's
  placement is `story` (`agents.hypotheses.PLATFORM_FORMATS`), and
  `ops.submit._placement_kwargs` turns that into `content_type="story"` →
  `build_instagram_post_info` → Zernio. Verified by reading; NOT yet verified as
  rendering a real Story on-platform (the whole point of the test slice).
- **Publishing:** the unattended auto-publish path shipped today
  (`approve_and_publish_unattended` + the `submit_variant` autonomy branch +
  `_notify_auto_published`). A story publishes and notifies exactly like a feed
  post — REQ-001 idempotency, REQ-002 disclosure, demotion-on-gate-failure all
  shared.
- **Scheduling:** a NEW daily `trigger:story` job in
  `orchestrator/scheduler.py` (the existing `add_job` pattern), gated on a new
  `story_trigger_enabled` flag (default false, read at build like the other
  cadence flags → needs a restart to flip). It drives a small
  `run_story_tick(asset_id)` that: picks today's story brief, generates ONE
  `story_image` via the agents, and lets the publish tick post it (channels are
  already `unattended`).

## 3. Measurement — stories are NOT scored like feed posts

- Stories expire in 24h; the feed maturation window is 3 days (REQ-004). A story
  cannot mature the same way and its organic KPIs differ (views, exits, replies,
  sticker taps — not reach-percentile at 3d).
- **Decision:** stories are EXCLUDED from the feed learning signal
  (`learning.scoring`) — same posture as boosted posts (Stage 1.1). They are a
  retention surface with their own short-window metrics; mixing their numbers
  into the feed percentile model would be the [M]-into-fact trap. Story-native
  metrics (if the bridge exposes them) are a later, separate track — and the
  Zernio bridge already cannot complete analytics sync-back at all, so story
  analytics are doubly unproven.

## 4. Execution — phased, test-first

**Phase A — the verification slice (one story, no cadence).**
  1. Wire the `story_image` generation path end-to-end for gin rummy (brief →
     agents → gate → publish), NO scheduled cadence yet.
  2. Produce exactly ONE `story_image`, publish to IG (auto, unattended), capture
     the Zernio post id + timestamp.
  3. **Operator verifies on phone within 24h:** does it render as a Story (top
     of feed, ephemeral) or as a regular feed post?
  4. GATE: do not proceed to Phase B until the operator confirms it rendered as
     a Story. If it rendered as a feed post, the whole stream is reconsidered
     (Zernio's contentType is cosmetic) — this is exactly why the slice is first.

**Phase B — the daily cadence (only after Phase A passes).**
  1. `story_trigger_enabled` flag + `trigger:story` daily job + `run_story_tick`.
  2. Exclude stories from feed scoring (learning.scoring guard).
  3. Tests: the story tick produces one story/day/channel; stories never enter
     the feed exploration band; a story is excluded from the learning signal;
     the unattended publish + notification fire for a story.
  4. FB coverage: confirm Facebook story support through the bridge (IG-first).

**Phase C — reels (after Phase 0 passes).** Once a video passes gates + human
  eyes (Phase 0), add the reel lane: a `reel` format (9:16 video, placement reel,
  NO contentType), its own daily slot, published through the same unattended
  path. Same test-first discipline — one reel verified before the daily cadence.
  Story-native / reel metrics remain a separate deferred track (Zernio can't
  complete analytics sync-back at all today).

## 5. Cost

Phase A is one `story_image` generation (~a few image credits + one copywriter
call + the sandbox panel's Haiku/Opus calls) and one live post. Phase B adds one
story/day/channel ongoing — budgeted against the $300/7d REQ-009 cap; worth
re-checking the daily burn once the feed cadence + stories both run.
