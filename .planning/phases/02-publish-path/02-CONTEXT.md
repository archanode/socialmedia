# Phase 2: Publish path - Context

**Gathered:** 2026-08-27
**Status:** Ready for planning

<domain>
## Phase Boundary

A hand-written post publishes to Instagram, Facebook and TikTok; it cannot double-publish under
retry; its metrics come back three days later.

Requirements in scope: **REQ-001, REQ-002, REQ-003, REQ-015, REQ-016, REQ-029, REQ-032.**

Everything upstream of this is worthless until it works. Nothing in this phase generates content,
schedules content, or reasons about content — a human writes the post, the system publishes it and
measures it.

**Out of scope, explicitly:** content generation (Phase 3), the calendar (Phase 5), agents of any
kind (Phase 5), the learning loop (Phase 6). Where a decision below reaches forward into a later
phase, that is noted inline; it does not widen this phase.

</domain>

<decisions>
## Implementation Decisions

### Bridge provider and channel coverage

- **D-30:** **Zernio is the bridge provider.** Decided on the invariant gate, not on price.
  Zernio exposes `video_made_with_ai` (boolean) *and* `GET /accounts/{accountId}/tiktok/creator-info`
  returning `privacyLevels`, `postingLimits`, `commercialContentTypes`, plus TikTok's own privacy
  enum (`PUBLIC_TO_EVERYONE` / `MUTUAL_FOLLOW_FRIENDS` / `FOLLOWER_OF_CREATOR` / `SELF_ONLY`).
  **Ayrshare was disqualified structurally, not on preference:** its docs state the API "only allows
  *setting* post-level options, not retrieving creator metadata" — it exposes no `creator_info`
  endpoint at all. `PublisherPort.creator_info()` exists precisely "so that no adapter can be
  written that structurally cannot make the call", and an Ayrshare adapter is exactly that adapter.
  Its privacy vocabulary (`public`/`private`/`followers`/`friends`) is also its own rather than
  TikTok's, so REQ-032's `SELF_ONLY` cap would rest on an inference where the requirement wants a
  contract. Zernio is also ~25x cheaper, which is a consequence of the decision and not its reason.
  — **Reversibility:** costly — swapping providers is a transport change under D-10, but the payload
  builder maps Zernio's field names (`privacy_level`, `allow_comment`, `allow_duet`, `allow_stitch`,
  `content_preview_confirmed`, `express_consent_given`, `video_made_with_ai`, `draft`,
  `commercialContentType`, `media_type`, `photo_cover_index`) and a different provider's vocabulary
  means rewriting that map and every test asserting against it.

- **D-31:** **One adapter carries all three channels through Zernio.** Zernio covers Instagram
  Reels, Stories, carousels and feed posts with `isAiGenerated` documented as applying to all four
  ("so Instagram can apply its AI-generated label"), plus Facebook. Phase 2 ships one
  `PublisherPort` implementation rather than three, which is a large reduction in surface for the
  phase whose whole job is proving the path works.
  **Recorded so it is not misremembered:** on Meta the bridge buys *no audit relief*. Zernio has
  users connect their own Meta account via OAuth (`loginMethod=instagram_login` /
  `facebook_login`) rather than using a shared Meta app, and the Kickoff decision (Development Mode,
  owned accounts as Testers, no App Review) already unblocked that path for free. What the bridge
  buys on Meta is a single API surface. **Consequence:** REQ-029's "never link posts" must be
  enforced in our own payload builder, because Meta's API shape is no longer there to enforce it.
  — **Reversibility:** costly — undoing means building a direct Meta Graph adapter (container to
  publish, Reels 3-phase upload, Stories) that does not exist, plus its fakes and tests.

- **D-32:** **Visibility is probe-then-trust.** The adapter is pinned to `SELF_ONLY` in code until
  one `PUBLIC_TO_EVERYONE` post is verified as *actually publicly visible from a logged-out view*.
  Passing flips a stored flag, not a code path.
  The failure mode this guards against is specific: a post that **accepts** `public` and silently
  lands private. TikTok's rule is that "all content posted by unaudited clients will be restricted
  to private viewing mode" `[V]`, and a 200 response cannot tell you it happened.
  Zernio's blog claims "Zernio handles the TikTok side... no separate approval required" and shows
  `"privacy_level": "PUBLIC_TO_EVERYONE"` — that is a vendor claiming how TikTok treats its client,
  which is `[M]`, and D-29's entire premise rests on it. Per the project's evidence discipline an
  `[M]` is a prior the system tests, and this probe is the test.
  **This is the resolution of the open question neither REQ-032 nor D-29 settled.** REQ-032's
  `SELF_ONLY` cap is not abandoned — it is the default state until evidence lifts it.
  — **Reversibility:** reversible — a stored flag and one guard clause.

- **D-33:** **A hand-written narrow HTTP client, never a vendor SDK.** We write only
  `creator_info`, `publish` and the metrics read. Like, follow, comment and DM endpoints are never
  written.
  REQ-003's verification is a permanent static tripwire asserting "no platform client module
  exposes a like, follow, or outbound-comment method". Zernio's per-account price bundles "inbox
  (comments + DMs)", so the same credential *can* engage — a vendor SDK would put that capability
  in the process one import away, and the tripwire would pass only because it had been told to
  ignore the module. That is the "governance model is decorative" failure REQ-008 exists to
  prevent. Here the tripwire passes because the methods do not exist.
  Keeping the payload builder ours is also what makes REQ-029 (reject link posts) and REQ-002
  (disclosure flag) enforceable structurally rather than by convention.
  — **Reversibility:** reversible — but re-examine REQ-003's tripwire scope before ever adding a
  vendor SDK; the reason for the rule is the reason against the change.

### Media delivery

- **D-34:** **Assets live in Supabase Storage.** This is constrained, not chosen freely: Zernio's
  Instagram docs require that "Media URLs must be publicly accessible (no authentication required)"
  and return real bytes with a correct `Content-Type`, and expose no direct file-upload endpoint for
  posts. Supabase keeps the asset on the same account and credential as the system of record and
  next to the `publications` row that references it. Local-disk-plus-tunnel was rejected outright:
  "publicly accessible, no authentication" is precisely what a tunnel is not.
  **Research must size free-tier storage and egress limits rather than assume them.**
  — **Reversibility:** reversible — the URL is produced by one upload function.

- **D-35:** **Public bucket, object key is the content UUID REQ-001 already assigns at creation.**
  Stable forever, so nothing can expire mid-fetch — Instagram pulls at container-creation time and
  TikTok's `PULL_FROM_URL` fetches asynchronously on its own schedule, so any URL with a lifetime is
  a race that must be reasoned about on every publish. Signed URLs were rejected for that reason:
  the failure mode is a publish that succeeded at call time and failed at fetch time, landing as a
  platform-side error long after our code returned — the kind of failure an unattended system is
  worst at explaining.
  **Side benefit worth an explicit test:** a retried publish re-uploads to the same key, so the
  upload is idempotent by construction.
  **Accepted cost, stated plainly:** the raw asset is world-readable to anyone holding the URL,
  permanently. Unguessable in practice, not private in principle.
  — **Reversibility:** costly — published URLs are held by the platforms; changing the scheme after
  posts exist means those assets keep the old scheme forever.

- **D-36:** **Upload is an explicit step inside the publish path, not a separate pipeline stage and
  not a human action.** The path takes a local file, uploads it, receives the public URL, and passes
  that URL to the adapter. Phase 3's generator later feeds the same path instead of a human, so a
  hand-written post and a generated one travel identically — which is what makes Phase 2 a rehearsal
  for the real thing rather than a demo of one case. Not its own stage: the upload is cheap to
  retry, and stage machinery is not what this phase needs to prove.
  — **Reversibility:** reversible.

- **D-37:** **Asset bytes are kept indefinitely for now.** Phase 6 correlates outcomes with what was
  actually posted and the artifact is ground truth for that — a platform URL can 404 or lose the
  original encoding. Phase 2 volume is a handful of hand-written posts, so cost is not yet a real
  quantity. **Deliberately no deletion path:** `delete` is one of REQ-010's three hook-gated verbs
  and this phase has no need for one; building it now would create a gated capability with no
  caller. Revisit with a *measured* retention policy in Phase 7.
  — **Reversibility:** reversible.

### Entry point and approval

- **D-38:** **A CLI submit command is the entry point.** It writes the `content_items` row, assigns
  the REQ-001 UUID, and hands off to the publish path. Scriptable, so the crash-injection tests
  behind success criterion 2 drive the *real* entry point rather than a test-only shim — the
  difference between testing the path and testing a rehearsal of it. Fits the existing `ops/`
  module pattern (`store_secret.py`, `health.py`, `verify_service_secret.py`).
  — **Reversibility:** reversible.

- **D-39:** **Telegram approval is the approval, and it opens the transaction.** Reuses
  `notify/telegram.py`'s working `request_approval(text, content_item_id)`, already proven in Phase 1
  to reach the operator's phone rather than merely return 200. The reply is what opens the
  transaction that writes the approval row and `begin_intent` together, satisfying REQ-001's
  *same-transaction* wording literally.
  Auto-approval was rejected because the approval row would exist while encoding no decision —
  REQ-001's guarantee structurally present and semantically empty, first genuinely tested in Phase 5
  with generated content, which is the worst possible time to discover it.
  **Known consequence:** an unattended publish now blocks on a human. Correct at Phase 2 volume;
  **must be revisited when the calendar drives volume in Phase 5.**
  — **Reversibility:** reversible.

- **D-40:** **Channels publish independently; a retry re-attempts only the failed channel.** One
  approval covers the item; each channel gets its own intent and its own `publications` row. The
  schema already implies this — `publications` is one row per `(content_item_id, channel_id)` with a
  `UNIQUE idempotency_key` — and the existing row for a succeeded channel is what makes a second
  post to it structurally impossible.
  All-or-nothing was rejected as a lie about the world: the TikTok post exists and cannot be
  unpublished, so the record would contradict reality. Under REQ-029 the three channels are
  genuinely independent acts, not one distributed transaction.
  **A crash mid-fan-out is the realistic case success criterion 2 must exercise**, not an
  all-or-nothing failure.
  — **Reversibility:** reversible.

- **D-41:** **One guard function; Phase 5's `PreToolUse` hook delegates to it rather than
  reimplementing it.**
  **This resolves a real tension in REQ-001 and it must not be papered over.** REQ-001 specifies the
  `(content_id, channel)` check "lives in a `PreToolUse` hook, not a prompt". `PreToolUse` hooks fire
  on agent tool calls; agents are Phase 5; a CLI command calling a Python function never passes
  through a hook. **As literally written, the invariant's enforcement point does not exist in the
  path Phase 2 builds.**
  Resolution: the REQ-001 idempotency check and the REQ-002 disclosure check live in **one** function
  the publish path calls unconditionally before any platform call, and Phase 5's hook calls that same
  function. REQ-001's *intent* — structurally impossible, not prompt-dependent — is satisfied, with
  exactly one place the rule is written and no window in which the CLI path and the agent path can
  disagree.
  Wiring an SDK tool now was rejected: it would build the entire SDK invocation apparatus in a phase
  with no agent, for the sole purpose of giving a hook something to intercept.
  **Phase 2 must also call `gates.register_gated_tool()` with its concrete publish tool name**, or
  REQ-010's deny-all silently stops covering it — the WR-07 failure shape, already flagged as a gate
  on later phases.
  — **Reversibility:** costly — Phase 5's hook is written against this function's signature.

### Metrics

- **D-42:** **Daily collection per live publication, from publish until the maturation window closes
  plus a margin, then tapering.** Gives a real time series, which is what `metrics_timeseries` is
  shaped for and what Phase 6 needs to distinguish "this post grew" from "this post spiked and
  died". Daily is coarse enough that no rate budget is ever near its edge, and a missed day is
  recoverable because the platform still holds the number.
  A single terminal reading at window close was rejected: if that one collection is missed and the
  post ages past Instagram's 90-day retention `[V]`, the number is gone permanently — the exact loss
  REQ-016 exists to prevent. Hourly-tapering was rejected as resolution REQ-004 forbids acting on
  anyway (an early reading may trigger a safety pull, never a strategy change).
  — **Reversibility:** reversible.

- **D-43:** **Gap detection is tiered by recoverability.** A missed day is a **warning** while the
  reading is still backfillable. It escalates to an **alert** when the loss becomes permanent or
  decision-relevant: a publication reaching maturation-window close with no readings at all, or any
  publication approaching Instagram's 90-day retention edge with holes.
  Alerting on every miss was rejected because an alert channel that cries wolf is one the operator
  stops reading — a worse failure than the gap itself.
  **Constraint carried from Phase 1's CR-01, and it must be honored in the implementation:** the gap
  detector must check whether **rows appeared**, never whether the **collector ran**. CR-01 was
  exactly this shape — a failed stage refreshed `heartbeat_at` on each no-op resume, so "the act of
  failing to make progress was what kept the run looking alive". A collector that runs, fails, and
  reports having run would reproduce that bug in a new place.
  — **Reversibility:** reversible.

- **D-44:** **`metrics_timeseries.metric_name` stores the provider's raw field name, source-prefixed
  (`tiktok.video_views`, `instagram.reach`) so names cannot collide. Any cross-platform notion is a
  mapping applied at read time, kept in one documented, versioned place.**
  Normalizing on write was rejected explicitly on evidence-discipline grounds: the raw observation
  would be gone, and if we later learn TikTok's "views" counted something different from Instagram's,
  every historical row would already assert they were the same. That is the `[M]`-laundered-into-fact
  failure `CLAUDE.md` names as the most likely way this project fails. The warehouse holds
  observations; interpretations are applied on the way out, so a mapping discovered to be wrong is a
  re-read rather than unrecoverable data loss.
  **Exact provider field names are unverified** — see Must Verify below.
  — **Reversibility:** one-way — rows already written under a naming scheme cannot be re-derived if
  the raw name was discarded, so the choice to keep raw is the one that preserves the exit. Changing
  the prefix convention later needs a data migration over every historical row.

- **D-45:** **Honor whatever rate-limit signalling the bridge exposes; record the gap in
  REQUIREMENTS.md rather than quietly passing a weaker test.**
  **Second requirement-versus-bridge tension, resolved rather than hidden.** REQ-016 requires reading
  Meta's `X-Business-Use-Case-Usage` header and backing off proactively, verified by "a test asserts
  the header is parsed and honored". Through Zernio, **Meta's headers go to Zernio, not to us.** As
  written that verification is not satisfiable on the path D-31 chose.
  Resolution: parse and honor Zernio's own rate-limit signalling, and if Zernio surfaces the upstream
  header, honor that too. **Amend REQ-016 with the reasoning**, stating that the named mechanism is
  not visible on the bridge path. The requirement's *intent* — never discover a limit by hitting a
  429 — is preserved; its named mechanism is not available, and the document must say so rather than
  assert a test that no longer means what it claims.
  — **Reversibility:** reversible.

- **D-46 (operator, 2026-08-31):** **Phase 2 proves the publish path on Instagram alone. TikTok is
  deferred out of Phase 2 entirely; Facebook stays refused-closed.**
  The operator connected Instagram and Facebook to Zernio for the first brand and has no TikTok
  account yet, and chose to proceed rather than wait. Testing stays on one brand deliberately.
  **What this changes:** ROADMAP success criterion 1 asked for "Instagram, Facebook and TikTok";
  02-07's must-haves asked for "Instagram and TikTok" and ordered a live SELF_ONLY TikTok post
  *before* any public attempt. None of that is satisfiable now, so each is amended in place with
  this decision cited, rather than left standing as a criterion nobody intends to meet.
  **What is NOT proven as a result, stated plainly so it cannot be mistaken for done later:**
  the D-32 public-visibility probe (TikTok-only) does not run; ROADMAP criterion 1 is met for one
  platform of three; criterion 4 (rotation ×2) was already blocked on the dev app and stays
  blocked. Phase 2 will be complete *for Instagram*, and calling it complete without that
  qualifier would be the exact laundering `CLAUDE.md` warns about.
  **What is NOT weakened, checked rather than assumed:** REQ-002 still binds — Instagram's
  disclosure flag is set by `build_instagram_post_info`, which needs no probe. D-32's TikTok
  SELF_ONLY pin stays ARMED, because deferring TikTok means no `capability_probes` row is written
  and the gate simply stays closed; nothing is loosened to make this work. REQ-032's audit track
  is unaffected — it always ran in parallel.
  — **Reversibility:** fully reversible. Connecting a TikTok account and running the deferred
  checks restores the original criteria; nothing here is a one-way door, unlike the live publish
  it unblocks.

- **D-47 (operator, 2026-08-31):** **Defer the Zernio support question on `provenance_info`
  pass-through; verify manually later.**
  02-07 Task 1 drafted a question to Zernio support about whether Meta's `provenance_info`
  (`is_gen_ai` / `provenance_type`) is forwarded on the Facebook photo path. The operator chose to
  skip the ticket and check by observation later. **Costs nothing that was load-bearing:** the
  answer would have been `[M]` (a vendor claim) and could never by itself have lifted Facebook's
  refusal, which requires an observed `ai_disclosure` probe row either way. Facebook therefore
  stays refused-closed exactly as it already was.
  — **Reversibility:** fully reversible; the drafted question is preserved in 02-07-PLAN.md Task 1.

- **D-48 (operator, 2026-08-31):** **Descope plan 02-06 and success criterion 4 out of Phase 2,
  into a new Phase 2.1 "TikTok publishing and live token rotation".**
  Criterion 4 (TikTok refresh-token rotation exercised twice, crash-recoverable) and its plan had
  been blocked since 2026-08-24 on a TikTok developer app only the operator can register. By
  2026-08-31 they were the *only* thing keeping Phase 2 from sealing: Instagram had been
  publishing live for a week, UAT was 61/61, the code review was done with all seven findings
  fixed, and security verified 20/20. Holding a finished phase open on an unobtainable external
  dependency buys nothing.

  **What this decision is NOT.** It does not declare criterion 4 satisfied, and it does not drop
  REQ-015 or REQ-032 — both now trace to Phase 2.1 in `REQUIREMENTS.md`, and `02-06-PLAN.md` was
  **moved** (`git mv` → `.planning/phases/02.1-tiktok-publishing/02.1-01-PLAN.md`), not deleted.
  Criterion 4's *number* is retained in the Phase 2 list, struck through and pointing at its new
  home, because `STATE.md`, `HANDOFF.md` and `02-SECURITY.md` all cite "criterion 4" by number and
  renumbering would silently repoint every one of them.

  **The alternative that was rejected**, explicitly: writing a passing `02-VERIFICATION.md` with
  the plan still unexecuted. That would have converted an unproven claim into a recorded fact —
  the precise failure `CLAUDE.md`'s evidence discipline exists to prevent, and worse here than
  elsewhere because a verification report is exactly the artifact a later session trusts instead
  of re-checking. Descoping states the same shortfall out loud instead of hiding it.

  This supersedes the note under criterion 4 that "D-46 does not defer this criterion". That was
  true when written — D-46 deferred the TikTok *account*; D-48 defers this, separately and
  deliberately.

  — **Reversibility:** fully reversible. Registering the developer app un-gates Phase 2.1 and the
  plan executes as written; nothing about it was rewritten to fit the move. If the operator would
  rather TikTok return to Phase 2, moving the file back and un-striking the criterion restores the
  prior state exactly — `02-SECURITY.md` DV-1 already records what live rotation would upgrade.

- **D-49 (operator, 2026-09-01):** **Facebook discloses AI in the CAPTION. WINDOWS #17
  closed; Facebook is publishable again.**
  The absence finding is unchanged and still correct: Zernio exposes no AI-disclosure field
  for Facebook in its docs, dashboard or full OpenAPI spec. What changed is the conclusion.
  Refusing every Facebook publish was right on 2026-08-27 and left the asset's LARGEST
  audience unreachable — 35K followers against Instagram's 1,885, on the platform the brand
  brief independently names as primary for this 45+ US cohort, and which competitor research
  independently found is where the direct rivals actually post. Three lines of evidence, one
  blocked channel, waiting on a provider capability that does not exist and was never coming.

  **Why this is not an amendment to REQ-002.** The invariant requires that every published
  item DISCLOSES and forbids logic that hides or minimizes AI use. It does not mandate a
  transport for the disclosure. A caption a human reads discloses at least as plainly as a
  boolean a human never sees, and it is the half we can prove arrives, because we write it
  into the bytes ourselves. Enforced at BOTH REQ-002 enforcement points — the guard refuses a
  publish whose caption lacks `made with ai`, and the builder refuses to construct one — so
  the file's own two-halves design is preserved rather than half-moved.

  **It is STRICTER than what it replaces.** A probe row is recorded once and trusted forever;
  the caption is checked on every publish against the payload about to go out.
  `provenance_info` is still sent, because Meta documents it `[V]` and it costs nothing to be
  right if Zernio ever forwards it — so Facebook now discloses twice, and the guaranteed half
  is the one a person can see.

  **The rejected alternative, recorded because it was the one proposed:** publish undisclosed
  and rely on Meta's automatic AI labelling. That labelling works substantially off embedded
  provenance signals — C2PA/IPTC travelling with the image — and REQ-002's C2PA half is Phase
  3 work we have not built. So it would have been an assumption about a third party's system
  standing in for a fact about our own, on the one invariant whose failure mode is a
  documented distribution penalty. Embedding C2PA is what would make that argument true, and
  it is now worth pulling forward.
  — **Reversibility:** fully reversible. Restoring the probe gate is a revert; the
  `capability_probes` machinery is untouched and still gates TikTok.

- **D-50 (operator, 2026-09-02):** **Every published post carries NEWLY GENERATED media.
  Never republish a Miro asset as-is.** Existing assets — logo, key art, an approved post —
  may be used as a BASIS for a new generation (style reference, image-to-image input, brand
  furniture), never as the published bytes.

  **This binds Phase 3 more than Phase 2**, and is recorded here only to keep the decision
  log continuous. Three consequences worth carrying forward:

  1. **The generator is on the critical path for every post, not most of them.** The earlier
     finding was that ~55% of the content mix had no existing creative behind it. This makes
     it 100%, including `whats_on` where a library asset already exists. Phase 3 is not an
     efficiency layer over a library; it is the only source of publishable media.
  2. **REQ-002's C2PA half becomes achievable and obligatory together.** Every image is ours
     at the moment of creation, so provenance can be embedded at generation exactly as the
     invariant requires. That also retires D-49's rejected alternative properly: Meta's
     automatic labelling reads embedded provenance, and after this rule there will always be
     some to read.
  3. **It closes the library's compliance exposure as a PUBLISHING risk and leaves it as a
     REFERENCE risk.** `SM_Post_Poker_Slot_mini-game_..._CTA.png` can no longer reach a feed
     by any sanctioned path. But a generator handed that asset as a style basis could
     reproduce the framing, so gambling-adjacent creative must not be passed to the generator
     as reference either.

  — **Reversibility:** fully reversible as policy, but note it is now also load-bearing for
  the C2PA plan above; reverting would reopen the "nothing to detect" gap D-49 recorded.

### Claude's Discretion

The operator chose the recommended option in all sixteen questions, so nothing was delegated
explicitly. Standing discretion under `CLAUDE.md`'s "just do it" clause: tests, refactors, logging,
error handling, and library-level choices inside the decided stack.

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Project invariants and requirements
- `CLAUDE.md` — the twelve invariants, the stack, the four operator-approved deviations, D-29, and
  the evidence-discipline contract. Read before anything else.
- `.planning/REQUIREMENTS.md` — REQ-001, REQ-002, REQ-003, REQ-015, REQ-016, REQ-029, REQ-032 with
  their verification contracts. **REQ-016 needs the D-45 amendment written into it.**
- `.planning/ROADMAP.md` "Phase 2: Publish path" — goal, six success criteria, scope detail.
  The phase boundary; do not widen it.
- `MEDIA_SYSTEM_BRIEF.md` §A1 (platform APIs, verified but describes APIs that change), §A2
  (identity isolation, the reason `browser` was rejected), §B7 (token lifecycle — note the
  correction recorded in REQ-015).

### Prior decisions
- `.planning/phases/01-foundations-and-ops-skeleton/01-CONTEXT.md` — D-01 through D-29. Especially
  D-05 (the DB chokepoint), D-10 (ports/fakes, fake to live is a transport change), D-11 (three
  TikTok adapters supported, none committed), D-12/13/14 (write-ahead intent; detection is the
  requirement, survival is not always possible), D-22 (machine-scoped secrets), D-29 (`bridge`).
- `.planning/phases/01-foundations-and-ops-skeleton/01-REVIEW.md` — **WR-02** (pooled-connection
  lifetime, a gate on Phase 5) and **WR-07** (REQ-008 guards keyed to today's tool names — directly
  relevant to D-41's `register_gated_tool` requirement).
- `.planning/HANDOFF.md` — the "one that got away" section on test-count claims, and the four
  corrections made to source documents.

### Spike evidence
- `.planning/spikes/002-tiktok-round-trip/README.md` — transcribed TikTok `post_info` and
  `source_info` shapes, `FILE_UPLOAD` vs `PULL_FROM_URL`, the creator-info mandate, redirect-URI
  constraints. **Half A validated (10/10 crash scenarios); half B never ran**, so these are
  transcriptions of documentation, not observations of live behaviour.
- `.planning/spikes/MANIFEST.md` — **unpackaged.** No findings skill exists, so the above is not
  automatically reachable by downstream agents. Run `/gsd:spike --wrap-up` or read the directory
  directly.

### Provider documentation (fetched 2026-08-27)
- https://docs.zernio.com/platforms/tiktok — TikTok field list, `video_made_with_ai`,
  `GET /accounts/{accountId}/tiktok/creator-info`, privacy enum.
- https://docs.zernio.com/platforms/instagram — Reels/Stories/carousel/feed, `isAiGenerated`,
  the publicly-accessible-media-URL requirement, `contentType`, `shareToFeed`, `firstComment`.
- https://zernio.com/pricing — $6/account/mo, first 2 free, $3 at 11+. `[M]`, vendor page.
- https://zernio.com/blog/tiktok-posting-api — the audited-client claim. `[M]`, vendor page.
- https://www.ayrshare.com/docs/apis/post/social-networks/tiktok — the disqualifying evidence for
  D-30; kept so the rejection can be re-checked rather than re-argued.

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `connectors/ports.py` — `PublisherPort` already carries `creator_info()` and a **required**
  `post_info` on `publish()`. `PlatformError` carries payload plus status. `FailMode` vocabulary:
  `timeout`, `4xx`, `partial_write`, `network_reset`. The Zernio adapter implements this Protocol;
  it does not extend or amend it.
- `db/outbox.py` — `begin_intent` / `clear_intent` / `pending_intents`, with `AlreadyInFlight`,
  `IntentNotFound`, `CrashInjected`. REQ-001 **reuses** this (D-12/13/14); it does not rebuild it.
  Publish becomes rows with `kind='publish'`. There is deliberately no `recover()` — probing whether
  a side effect happened is per-kind and owned by the adapter.
- `db/client.py` — the D-05 chokepoint, the only legal place a connection is constructed. Now also
  carries `new_pool()` and `check=ConnectionPool.check_connection` (fixed 2026-08-27; see below).
- `notify/telegram.py` — working `request_approval(text, content_item_id)` and `page()`. D-39 builds
  on it.
- `connectors/fakes/fake_tiktok.py` — `build_post_info()` refuses to let `is_aigc` be anything but
  `True`; `publish()` re-checks it. Untranscribed fields say `PLACEHOLDER` inline and in returned
  payloads. **The fakes match SPIKE-002's transcriptions, not live TikTok.** The Zernio fake must
  follow the same discipline: contract-grounded, failure modes configurable, unverified fields
  visibly marked.
- `tools/hooks/gates.py` — `register_gated_tool()` is waiting for Phase 2's concrete publish tool
  names. Currently deny-all for publish/spend/delete. `is_gated` matches at a token boundary.

### Established Patterns
- **Ports with contract-grounded fakes** (D-10). Request/response shapes copied from real API docs,
  failure modes configurable. Swapping in a live adapter is a transport change and nothing else.
- **Mutation-verified regression tests.** A regression test that has never failed is a guess. Every
  Phase 1 regression test was confirmed to FAIL with its bug reintroduced, then pass without it.
  `tests/test_pool_staleness.py` goes further and carries its negative control in the same file.
- **Parameterized queries only** — never f-strings or `.format()` into SQL. Enforced by an AST test.
- **`ops/` module pattern** for operator-facing commands, which D-38's CLI should follow.
- **Evidence tags survive every hop.** `[V]`/`[E]` become hard rules; `[M]` becomes a tested prior
  with a posterior, interval and n; `[F]` is excluded entirely.

### Integration Points
- `publications` — one row per `(content_item_id, channel_id)`, `idempotency_key TEXT NOT NULL
  UNIQUE`, `ai_disclosed BOOLEAN NOT NULL DEFAULT false`, `status IN ('pending','published','failed')`.
  Already migrated (002). D-40 depends on this shape.
- `metrics_timeseries(id, publication_id, metric_name, value, collected_at)` — already migrated.
  `metric_name` is bare `TEXT`, which is what makes D-44's convention load-bearing rather than
  enforced.
- `write_ahead_intents(kind, intent_key, attempt_id, payload_json, generation)` — publish joins
  `token_refresh` as a second `kind`.
- APScheduler jobs in the running service — the metrics collector (D-42) joins `trigger:tracer`,
  `reaper`, `backup`, `health`.
- `cost_ledger` — **not** written by Phase 2. REQ-009's fourth clause is Partial precisely because
  no paid call sites exist yet; Phase 2 adds no LLM or generation calls. Zernio's subscription is a
  fixed monthly fee, not a metered per-call spend, so it is not a `cost_ledger` event. **Phase 3 and
  Phase 5 each still carry their own obligation to test that their call sites write to the ledger.**

</code_context>

<specifics>
## Specific Ideas

- **The probe post is a real, checkable artifact, not a test fixture.** D-32's verification is "look
  at it from a logged-out browser and confirm it is visible", because that is the only thing that can
  distinguish a successful public post from a silently-restricted one.
- **Phase 2's success criterion 1 needs real accounts on a real brand, and the asset roster does not
  exist yet.** "One hand-written item publishes successfully to Instagram, Facebook and TikTok"
  cannot be verified against nothing. This is an operator dependency, not a design question, and it
  gates the phase's own verification rather than its planning. Planning may proceed; verification
  cannot complete without at least one real asset with real connected accounts.

</specifics>

<must_verify>
## Must Verify Before Planning Completes

Five claims below are unverified and load-bearing. Each is tagged with what it would invalidate.

1. **The audited-client premise `[M]` — invalidates D-29 and this whole phase's shape if false.**
   Zernio's blog says it "handles the TikTok side... no separate approval required" and shows
   `PUBLIC_TO_EVERYONE`. That is a vendor claim about how TikTok treats its own client, not a primary
   source. TikTok's published rule is that unaudited clients are restricted to private viewing `[V]`.
   D-32's probe is the only thing that settles it. **Do not record it as verified before the probe
   runs.**

2. **Photo-post AI disclosure `[M]` — invalidates REQ-002 compliance for image and carousel posts.**
   `video_made_with_ai` is named for video and documented as optional; `media_type` and
   `photo_cover_index` exist, so photo posts are supported. Whether a photo post can carry disclosure
   at all is unconfirmed. REQ-002 says **every** published item, and it is an invariant. If photos
   cannot be disclosed through the bridge, Phase 2 publishes video only until they can.

3. **TikTok `PULL_FROM_URL` domain verification — invalidates D-34/D-35 for TikTok specifically.**
   TikTok has historically required the source domain be verified in the developer portal before it
   will fetch. Through Zernio it is unclear whether their verification covers an arbitrary Supabase
   URL, or whether they fetch and re-upload themselves. **This decides whether a Supabase public URL
   is usable for TikTok at all**, and it must be settled before the adapter is planned.

4. **Zernio pricing `[M]`** — $6/account/mo, first 2 free, $3 at 11+. Vendor pricing page. Low
   stakes, but tagged so it is not repeated as fact.

5. **Exact provider metric field names — unverified.** `CLAUDE.md` already flags "exact platform
   metric names" as needing live verification. Zernio's analytics field names are not in the public
   docs. D-44's convention holds regardless of what the names turn out to be, so this blocks the
   collector's implementation, not the decision.

</must_verify>

<deferred>
## Deferred Ideas

- **Approval at volume.** D-39 blocks an unattended publish on a human. Correct at one post; wrong
  once the calendar drives volume. **Phase 5 must revisit it** — batch approval, pre-approved
  templates, or a confidence threshold. Do not solve it here.
- **Measured retention policy for asset bytes.** D-37 keeps everything pending real numbers.
  **Phase 7**, with volume data rather than a guess.
- **Our own `api` adapter for TikTok.** Remains the endgame once REQ-032's audit clears; D-10's port
  contract makes it a transport change. Runs in parallel from day 1 as an operator track, not as
  Phase 2 work.
- **Pointing `zarzilla.com` at the Vercel project** to close the domain mismatch on the policy pages.
  No longer urgent since D-29, but still gates filing our own audit (REQ-032).
- **Desktop vs VPS compute.** Supabase resolved the data half of Brief §B4. Where the orchestrator
  process runs is still the operator's call and is not a Phase 2 decision.
- **Packaging the spikes.** `/gsd:spike --wrap-up` would make SPIKE-002's transcriptions
  automatically reachable by downstream agents instead of requiring a directory read. Housekeeping,
  not phase work.

</deferred>

---

*Phase: 2-publish-path*
*Context gathered: 2026-08-27*
