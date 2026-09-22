# HANDOFF — read this first when you come back

**Written:** 2026-08-25 16:05 · **Updated:** 2026-09-22 (evening) · **Commits:** 734

**⚡ 2026-09-22 (afternoon): A POST WITH NO PRODUCT IN IT WENT LIVE, AND SIX GATES
HAD PASSED IT.** Nine commits. Every one a defect that was already in
production, not a cleanup. The headline finding is below; the reason nobody had
caught it is the one worth internalising.

### 0. THE DEFECT: THE PHONE SCREEN SHIPPED BLANK

`ginrummysuper` item 88 published to Instagram and Facebook at 11:44 UTC
(publications 58/59) showing **a flat magenta rectangle** where the game should
be — the raw chroma key, never filled. Six more were queued behind it. Item 91
was a six-shot video in which **every single shot** was one.

**Cause.** The art-direction charter asks for two things in one sentence: "Set
`shows_gameplay: true` AND describe the phone's screen as A FLAT, EVENLY LIT
MAGENTA FIELD WITH NOTHING ON IT". Nothing but that sentence held them
together. The Art Director wrote the key into seven consecutive items and left
the boolean false; `place_gameplay` runs on the FLAG.

**EVERY GATE PASSED IT, SEVEN TIMES.** `vision_qa` reports `garbled_text`,
`visible_artifacts` and `warped_logo` — a flat magenta screen is none of those.
Item 91 scored **7 for aesthetics**. There is no gate for "the creative does not
contain the product it is advertising", and that is still true for everything
except the key colour.

**HOW IT WAS FOUND, and this is the part to remember:** by opening the artifact
and looking at it. That was only possible because `5612865`, committed hours
earlier for an unrelated reason, moved accepted artifacts out of the LocalSystem
temp dir into `ProgramData\media-system\variants` where the operator account can
read them. Before that these files were unreadable by anyone but SYSTEM. **The
durability fix did not find this defect; it made finding it possible.**

**THE ROOT CAUSE, found at 19:30 AFTER the rest of this entry was written, and
after a SECOND blank post had reached both channels (item 94, publications
66/67, 19:07).** `ee2ffcf`.

Generation is ASYNCHRONOUS. `generate_variant` submits with `wait=False` and a
LATER tick polls and finishes the render. That tick rebuilds the whole call from
`_variant_context`, the replay record persisted on the first job row.
**`shows_gameplay` was not in that record**, and was not in `UNPERSISTED_PARAMS`
either -- so on resume it defaulted to False, `place_gameplay` was skipped, and
the key shipped unfilled NO MATTER what the Art Director set, what the prompt
said, or what any earlier fix decided. All of them run on the first pass. Every
still goes through the second.

That is the replay record's own documented failure mode, in its own words: "the
tick that submitted would composite with it and the tick that finished would
composite without it, and both would produce a valid image."

**THE TEST THAT EXISTED TO CATCH IT COULD NOT FAIL.** It compared the signature's
content parameters against `set(_variant_context(**{n: None for n in
content_params}))` -- and `_variant_context` echoes whatever keys it is handed,
as its own module comment says. The two sides were the same set described twice.
Green for its entire existence. Its "test of the test" was vacuous the same way.
Both now read the PRODUCTION call site with `ast`; verified by stashing the
one-line fix and watching them go red.

**WHAT ACTUALLY SHIPPED THE FIRST GOOD POST, and it is not the root-cause fix.**
Item 96 (22:02) rendered correctly on the build WITHOUT `ee2ffcf`, because
`1e14627`'s pixel check fires during the RESUME pass -- it looks at the
downloaded image, which is exactly when resume happens. `generation
.key_screen_detected` fired and the screen was filled. Item 94 escaped it
because its screen rendered as pale washed-out lavender, below the magenta
threshold. So: the pixel check handles the common case TODAY, and `ee2ffcf`
removes the dependency on the model choosing a saturated enough colour.

**A correction worth keeping:** this session reported the defect "fixed" three
times before finding the resume path, and told the operator nothing would work
until a restart -- which was wrong, since the pixel check was already live. The
evidence for the real cause (`"resumed": [99]` in the generate stage output) was
in the logs the whole time and was not read until the fourth attempt.

**Fixed at four layers, because three were demonstrably not enough:**
* `f78441c` / `29b18e0` — BRIEF TIME. `shows_gameplay` is reconciled against the
  scene prompt and every clip prompt. (`29b18e0` is there because `f78441c` read
  only `scene_prompt`, and a video keeps its scene in `clip_prompts` — found an
  hour later by checking the next item instead of assuming.)
* `1e14627` — RENDER TIME. `has_key_screen` looks at the PIXELS, same
  `MIN_SCREEN_FRACTION` floor the placement uses. **Operator's call: it REPAIRS
  rather than blocks** — "instead of just blocking wrong posts, I want it to
  send it for fixing accordingly." The fix for an unfilled screen is to fill it,
  and the capture and placement are local: no model call, no credits.
* Video placement is now PER CLIP. A cut legitimately mixes phone shots with
  shots that have no phone — item 89 was four keyed clips and two of a card
  table — and `place_gameplay_clip` raises on an unkeyed shot, so blanket
  placement turned a repairable cut into an aborted variant. Latent bug,
  independent of the rest.

Eight items declined in total. TWO reached the feed: item 88 (publications 58/59) and item 94 (66/67). Replacements 95-100 run on the 30-minute cadence; item 96 is the first fully correct post -- horizontal phone, real gameplay on screen, an approved creative, lockup clear of the type, and copy that matches what the screen shows.

### 1. A PRIZE WHEEL AND A BETTING TABLE WERE ONE POST FROM THE FEED

`d029aa1`. `creative_for` returned None for both game assets, so selection fell
through to `screenshot_for`, which reads the FOLDER. Over 400 items, **all eight**
of ginrummysuper's stills were selectable — including a paid prize wheel (~13%)
and a video poker table whose stepper reads **"500 TOTAL BET"** (~12%). About a
quarter of that asset's image posts could have carried a casino surface, on the
one asset whose whole regulatory position is that it is not a casino.

`ac65b4c` refused those exact two surfaces in the VIDEO lane on 09-20 and wrote
down the rule — "the folder is the operator's drop box and the config is the
gate". **The still lane never got that review.** All sixteen files were opened
and described from the pictures; ginrummysuper keeps 3 of 8, word-match 6 of 8.
Refusals are LISTED with their arguments, which required teaching the loader to
skip `rejected:` entries — until then, writing a hazard down would have added it
to the pool.

### 2. THE OTHER SIX

* `dadb786` — **the lockup was printed on top of the headline.** Item 34 died
  four times on `text_fidelity` over one missing `?`; the frames showed the mark
  sitting on the last word, and on variant 90 the transcriber read the lockup's
  own heart glyph as a word mid-sentence. Deterministic, so no retry could ever
  have cleared it. VALIDATED on item 93.
* `bc0d102` — **the copywriter was never told which layout its words were for.**
  Measured: the rotation assigned a model-rendered archetype 21 times in 45, the
  prompt actually asked for one 3 times, hook lengths ran median 72 against a
  ceiling of 32. The lane ran at ~7%, not the ~50% D-68 describes. VALIDATED —
  items 89, 91, 93 all took the lane with 18–23 character hooks.
* `5612865` — **the artifact we mean to publish lived only in a directory
  Windows deletes.** Section 7 of `pipeline.py` had stated the obligation since
  it was written and nothing implemented it. 6 of 23 queued items had lost their
  art; item 30's publish failed with `no such asset file` AFTER approval.
* `369d1a7` — five ffmpeg children inheriting the orchestrator's environment,
  which holds `CLAUDE_CODE_OAUTH_TOKEN`. The control had been RED since
  `2c61ec5` on 09-20 and nobody ran it.
* `09e802b` — **the test suite was writing into the machine's real artifact
  stores.** `item1-variant1-asset.jpg` in the production durable store, and
  production holds `content_items` 1 and 2. Both rows are `discarded` today,
  which is luck, not protection.
* The Instagram blackout recovered in full — operator reconnected both accounts,
  Zernio backfilled, `unstalled: 4`, 63 rows, nothing lost.

### 3. THE THROUGH-LINE, STATED ONCE

Four of the nine were **a rule written down somewhere and enforced nowhere**:
the durability obligation was a comment; the prize-wheel refusal existed for the
video and not the still; the env allowlist had a test nobody ran; the
flag-and-prompt coupling lived in a sentence of a prompt. Each looked fine from
every panel that was checked.

The other recurring shape: **a check whose silence and whose success are
indistinguishable.** My own first watcher reported "PASSED ALL GATES" for a
variant whose `qa_json` was `{}`, and a `-ErrorAction SilentlyContinue` returned
"0 directories" for a directory that was merely unreadable. Both were corrected
in-session; both would have been believed.

### 4. OPEN, AND NONE OF IT URGENT

* **No gate asks whether the creative contains the product.** The key-colour
  check now covers the one case that bit us. Nothing covers the general form.
* **15 ginrummysuper items sit `approved` with slots in the past** (48, 36, 49,
  15, 37, 38, 13, 39, 50, 23, 51, 52, 53, 25, 29), plus five with no slot at all.
  Ten days without publishing, so the tick is evidently skipping rather than
  stuck — but that was NOT verified, and "approved, slot passed, never
  published" is the shape this codebase keeps teaching us to distrust.
* **The archetype is still recorded nowhere**, so the four-layout A/B has no
  readout and never had one. Adding it touches the posteriors' keyed vocabulary
  (REQ-006 / T-06).
* **Only one strategy in the whole table is `active`** — ginrummysuper portfolio
  v10, 09-12. Everything else is `draft`. Documented bootstrap path, now ten days
  old across three assets.
* **word-match Instagram reach is near zero** — 0 impressions on two of its three
  posts. Real, not a fault, but that channel will contribute almost no signal.

---

**⚡ 2026-09-22: THE INSTAGRAM BLACKOUT RECOVERED EVERY LOST READING, AND THE
LAYOUT ROTATION TURNED OUT NEVER TO HAVE RUN.** Operator reconnected both
Instagram accounts; three days of "terminal loss" came back in full.

### 0. THE RECONNECTION WORKED, AND SO DID THE DESIGN THAT SURVIVED IT

The operator reconnected @wordmatch1v1 (via the Facebook connection, under the
Word Match profile) and @clickbidio (via the Instagram connector, under the
ClickBid profile -- it does not appear under the Zarzilla Games business for
reasons nobody has explained yet).

**The existing `accountId`s stayed valid**, so nothing in `accounts` was stale
and publishing was never at risk. Checked before anything else, because a
reconnect that mints a new id would have broken the publish path silently.

Zernio BACKFILLED the history. A manual `python -m metrics.collector` recovered
all four publications the 02:15 run had marked `sync_stalled`::

    unstalled: 4   pending: 0   rows_written: 63
    metrics.sync_recovered  pub 31, 33, 36 (+29)   9 rows each

**Two design choices are why three-day-old data was recoverable rather than
lost, and both were deliberate:** `sync_stalled` does NOT stop polling (only
`unreadable` does), and its finding said `cause: UNVERIFIED` rather than
asserting the posts were dead. The 09-21 entry predicted the stall would fire
at 02:15 and it did, on schedule, for exactly the four publications named.

### 1. THE LAYOUT ROTATION HAS BEEN RUNNING AT 7%, NOT 50%

Fixed in `bc0d102`. Measured across the last 45 still variants::

    archetype ASKED for model-rendered text : 21
    prompt ACTUALLY asked for it            :  3
    headline lengths: min 19, median 72, max 109   (the ceiling is 32)

D-68's premise -- "A and C are composited, only B and D ask the model for
lettering, so a bad streak costs half the posts, not all of them" -- described
a design nobody was running.

**The guard was right; the ORDER was wrong.** The copywriter wrote a hook blind
to its own layout, and only afterwards did `may_model_render` measure it and
silently pick the other lane, after the call was paid for.
`text_overlays.hook_ceiling_for` now tells it, threaded from the stage exactly
as `hook_type`/`cta_type`/`length_bucket` already are.

**On the number, because this file will be read by someone who knows the rule:**
`copy.HOOK_TYPE_GUIDANCE` forbids numbers, since character-count prescriptions
are `[F]`. That rule is about PERFORMANCE and is untouched. This is a mechanical
limit on what a diffusion model can spell, its provenance is the D-68 reversal,
and it must equal the guard's value exactly or the fallback simply returns.

**The fallback is no longer silent.** `generation.render_lane` records which
lane an item that wanted model-rendered text actually took, and the hook's
length. Nothing recorded this before, which is why a 7% lane read as a 50% lane
for nine days.

### 2. THE FOUR-LAYOUT A/B CANNOT BE MEASURED. IT NEVER COULD.

Found while fixing §1 and NOT fixed, because the fix is a decision rather than
code. **The archetype is never recorded anywhere** -- not in
`content_attributes`, not in an event, not in any learning key.
`TextOverlayArchetype`'s own docstring says "an id to record", and nothing
records it.

So every archetype `rationale` in `text_overlays.py` -- "the control the other
three are measured against", "the strongest scroll-stopper", "the most premium
-looking and the highest risk" -- describes an experiment that has no readout.
Four layouts have been rotating since they were built and no comparison between
them exists or can be reconstructed.

Recording it means a new attribute in the posteriors' KEYED VOCABULARY, which
is a REQ-006 / T-06 decision (every posterior is keyed on these value strings;
adding one is not free and renaming one strands beliefs at their current n).
**Operator call. Not taken.**

### 3. STATE AT 2026-09-22 10:00 UTC

    dead letters      0 open   (78 resolved; root cause fixed in dadb786)
    ops.health        Healthy: no findings
    metrics           every Instagram publication healthy, metrics_state NULL
    item 34 / 87      gate_failed (evidence) / generated, holds the 09-28 slot

**The keep-out from 09-21 is still UNVALIDATED in production.** Item 87 fell
back to the composited lane -- its hook is 69 characters -- so the new prompt
sentence was never sent. §1's fix is what makes validation likely to happen on
its own: once hooks are written to the ceiling, the model-rendered lane
actually runs, and the keep-out finally gets exercised.

**Both fixes need a service restart to take effect.** The orchestrator imports
the repo directly and is running `3887b3f`.

---

**⚡ 2026-09-21: THE SYSTEM IS HEALTHY AND ONE GATE WAS DOING ITS JOB TOO QUIETLY
TO BE HEARD.** Three assets publishing, 49 publications, 13 post_scores. The one
open dead letter turned out to be a real compositing defect that four
regenerations could never have fixed, and the two newest Instagram channels have
never produced a single metric.

### 0. THREE THINGS THE 09-16/09-17 ENTRIES LEFT OPEN ARE NOW SETTLED

* **`git_sha` WORKS.** `orchestrator.started` at 2026-09-20 13:01 UTC carries
  `0f34217643a86006917ddd2e37bd88cc8dd5069d`, which is HEAD. 3c's ownership
  theory (`-c safe.directory=`) was right, and the stale-build detector can now
  actually fire. The three restarts before it carry real shas too.
* **The `[bio]` refusal is gone.** Word-match generates, publishes (6
  publications), and runs its own calendar. §1's "unproven until a word-match
  copy call runs on the current build" is discharged by 6 live posts.
* **The contaminated word-match strategies never reached a post.** The one item
  that cloned from a `rolled_back` strategy (id 76, 09-18) is the regeneration
  hole `0fabb94` closed on 09-19. Nothing since.

### 1. THE OPEN DEAD LETTER: THE LOCKUP WAS PRINTED ON TOP OF THE HEADLINE

Item 34 (ginrummysuper, slot 09-28) gate-failed FOUR times -- variants 19, 89,
90, 91, all on 09-20, all `text_fidelity`, ~2 credits each. Every other gate
passed every time: spec, phash, safety, sandbox `accept`, aesthetic 7/10,
vision_qa clean, compliance clean. The only complaint was one missing `?`.

**It is not an OCR false negative. The frames are on disk and were looked at**
(`C:\ProgramData\media-system\rejected-variants\item34-variant9*.jpg`):

* **variant 91** -- the lockup sits over the last word, hiding the `?`.
* **variant 90** -- worse. It eats the end of BOTH lines, and the transcriber
  read the lockup's own pink heart as a word in the sentence: *"Remember the 7
  of hearts that (heart) threw away three turns back"*, then *"...the discard
  pile tells"* with "you." gone.

**Root cause, and it is two authors aiming at one corner without meeting.**
`_paste_logo` stamps the mark bottom-right at 18% of frame width with no
knowledge of where the type is, and the Designer's standing direction for
channel 4 puts the copy panel *"in the lower part of the frame"*. Neither the
archetype directions nor `FIDELITY_RULES` reserved that corner. **Deterministic,
which is why regeneration could never fix it** -- the layout does not vary
between attempts, so the mark lands on the words every time. Four paid attempts
at a defect no retry could clear.

**Fixed** in `generation/briefs.py::_render_text_instruction`, the one place a
text-render instruction is phrased: the prompt now names the bottom-right corner
as occupied and gives its size. "Do not draw a logo" and "leave room for the
logo" are different instructions and only the second prevents an occlusion.

**The constant was wrong on the first attempt and a test caught it before a
model ever saw it.** `LOGO_KEEPOUT_HEIGHT_RATIO` started at 0.17, derived from
ginrummysuper's square mark on a 4:5 frame, ignoring the SQUARE layout where the
same mark needs 0.183. The tripwire in `tests/test_generation_brief.py` asserts
the declared box bounds the real one for every shipped kit at every shipped
aspect -- and failed on `frame2-ginrummysuper`. It is 0.20/0.20 now. Logo aspects
vary a lot (ginrummysuper 1.01, word-match 0.83, clickbid 0.26), so this is the
eighth instance of "a constant that is right with one asset and wrong with two",
and the second one caught before production.

**ALSO FOUND, not fixed, and it is the deeper half:** item 34's brief tells the
model the headline is *"at most 2 lines and ~26 characters"*. The headline is
**57**. Nothing enforces the Designer's own stated ceiling, so the panel must
run full width, which is what put it under the mark in the first place. The
keep-out helps a headline that is 2.2x the direction's limit; it does not make
it fit.

### 2. WORD-MATCH AND CLICKBID INSTAGRAM HAVE NEVER PRODUCED ONE METRIC

Not a lag -- **measured live against Zernio on 09-21**, read-only:

    ch4 ginrummysuper IG  2026-09-19  pending=False  impressions 119, reach 114
    ch7 word-match    IG  2026-09-18  pending=True   {}
    ch9 clickbid      IG  2026-09-18  pending=True   {}
    ch6 word-match    FB  2026-09-18  pending=False  impressions 6, reach 1
    ch8 clickbid      FB  2026-09-18  pending=False  impressions 9, reach 4

Raw `daily-metrics` over 09-17..09-21 returns `dailyData` **completely empty**
for channels 7 and 9 -- no rows at all, not a missing platform block -- while
channel 4 returns an `instagram` block for three separate days. Every
ginrummysuper IG post since 09-13 gets its first reading in 2-5 hours; channels
7 and 9 have produced **zero readings across 7 publications**.

Publishing to those accounts works, so the `accountId` is valid and this is not
an unconfigured channel. It is analytics-side: almost certainly the Instagram
connection type on Zernio (insights need Business/Creator with the right scope).
**OPERATOR ACTION: reconnect @wordmatch1v1 and @clickbidio on Zernio the way
@ginrummysuper is connected.** Nothing in this repo can fix it.

**No code change is needed for the detection, and that was checked rather than
assumed.** `_stall_pending` fires at `metrics_state is None and readings == 0
and age_days >= maturation_days` (Instagram 3), so pubs 29/31/33/36 cross it at
the 09-22 02:15 collection and page once each as `sync_stalled`. The machinery
built on 09-07 works; it simply has not come round yet.

**Why it matters more than 7 posts:** those posts can never be scored (REQ-004
cannot score a publication with no in-window series, and it is not
backfillable), so the learning loop is about to start learning from a set that
is silently Facebook-heavy for two of three assets.

### 3. A CREDENTIAL CONTROL HAD BEEN RED SINCE 09-20, FIXED

`tests/test_no_text_render_bypass.py::test_no_subprocess_call_inherits_the_parent_environment`
has been FAILING since `2c61ec5` -- the commit the running service started on.
`generation/gameplay_video.py` launched five ffmpeg/ffprobe children with no
`env=`, so each inherited `os.environ` from the orchestrator, which holds the
Agent SDK's credentials. That is WR-06's exact finding, reintroduced in new code
by a file the control was written to cover. All five now take
`ops.child_env.ffmpeg_env()`; the suite is green.

Worth noting for whoever ships next: **the structural control worked and nobody
ran it.** It went red on 09-20 and was found on 09-21 by running the suite, not
by CI.

### 4. STATE, MEASURED 2026-09-21 17:20 UTC

    assets       word-match(1) ginrummysuper(6) clickbid(8) active; voicecenter(9) draft, still zero repo references
    publications 49   GRS 31 / clickbid 8 / word-match 6
    cadences     generation 30min, research weekly, strategy monthly, learning WEEKLY (3 runs)
    learning     13 post_scores (1 breakout), 25 playbook entries
    spend 30d    GRS $212.47 / word-match $77.34 / clickbid $28.13   (cap 300/30d PER ASSET)
    queue        16 items generated out to 09-29; generate ticks `no_work`; 4165 Higgsfield credits
    dead letter  1 open (item 34, above)

**Still true and still nobody's:** only ONE strategy in the whole table is
`active` -- id 31, ginrummysuper portfolio v10, from 09-12. Every asset-level
and channel-level row for all three assets is `draft`. That is the documented
bootstrap path in `_newest_channel_strategy`, not a bug, but the
"pre-activation era" has now run nine days across three assets and 13 scored
posts. Whether to activate is an operator call nobody has been asked to make.

`config/invariants.yaml` is uncommitted (operator's file, REQ-008, untouched).
Its `higgsfield_credit_reserve_floor` comment still says `LOWERED 300 -> 200`
while the value is `100` -- flagged on 09-17, still there.

---

**⚡ 2026-09-17: THREE THINGS THIS FILE TOLD YOU WERE TRUE WERE NOT.** The service
was restarted (08:40 UTC, confirmed). What that buys is smaller than the 09-16 entry
below claims, and two sensors that existed to catch exactly this had never worked.

### 0. CORRECTION — learning is MONTHLY. `post_scores` stays 0 until 2026-10-08.

The 09-16 entry said a zero tonight is not a failure and `post_scores` would reach
~20-30 in "roughly two weeks". Both halves were wrong, and they came from
`ops/cadence_status.py` printing `daily` for the learning cadence. It is
`LEARNING_DAY_OF_MONTH = "8"` at **05:15 UTC**, a week clear of the cascade's day 1
so two governance writers never race for the same incumbent — deliberate, traced to
Brief §B2's Stage 7 pyramid, and **not to be changed**.

Scoring happens ONLY inside that monthly pipeline (`learning_stage` →
`score_newly_matured`). Daily metrics collection is a different thing and is
already running. So: **nothing scores before 2026-10-08 05:15 UTC.**

Fixed in `594c9d1` — the cadence strings are now IMPORTED from the four stages
instead of retyped, and the report prints the service's last start time instead of
inferring "you have not restarted" from `runs: 0`, which for a monthly cadence is
wrong 30 days out of 30.

**The open design question this surfaces, NOT yet decided:** a post published 09-09
matures 09-19 and is not scored until 10-08 — a 19-day lag. Brief §B2's pyramid has
three tiers (24-72h safety triage, weekly tactic changes, monthly promotion) and this
system has built only the monthly one. Whether the other two tiers are wanted is an
operator call, not a bug.

### 1. THE `[bio]` REFUSAL WAS ALMOST CERTAINLY FIXED ON 09-15 AND NEVER RE-TESTED.

The 09-16 entry left word-match's copy failures undiagnosed. They are explained, and
the explanation is a build-identity problem rather than a prompt problem.

    fix 1de4d48 committed   2026-09-15 10:45 UTC   (voice.notes iterated by character)
    service last started    2026-09-14 23:31 UTC
    six copy failures       2026-09-15 15:02 - 18:32 UTC

**Every one of those failures ran on a process started eleven hours before the fix.**
The service imports the repo directly; the fix was on disk and not running. The 09-14
hypothesis (contaminated card-game tactic text) is separately disproven — those runs
used the CLEAN re-run tactics.

Unproven until a word-match copy call runs on the current build. `config/assets/word-match.yaml`
still writes `voice.notes` as one 807-character STRING and `ginrummysuper.yaml` writes
a LIST of three, so the shape difference that caused it is still in the records — the
fix is in the reader, which is the right place.

**Word-match is producing nothing and nothing pages about it.** Its "first real
calendar" (the 14 items of 09-21 → 09-26, ids 54-67) is **13 `gate_failed`, 1
`undirected`, 0 publishable** — all of them. Nothing has been attempted since
09-15 18:32 because nothing is claimable any more.

To test the fix, clone ONE item with `ops.regenerate.regenerate_item` (it creates a
new item with a new uuid and keeps the failed row as evidence — `gate_failed` is
terminal on purpose and must stay that way). One item, not thirteen: it costs an Opus
call plus generation credits, and if it fails there is no point paying twelve more times.

### 2. THE STALE-BUILD DETECTOR HAS NEVER BEEN ABLE TO FIRE.

`ops/health.check_build_identity` exists to say "the orchestrator is running older
code than the checkout" — precisely the failure in §1. It returns `[]` on a null sha,
and **every `orchestrator.started` event ever written carries `git_sha: null`.**

Cause: `_current_git_sha` invoked `["git", "rev-parse", "HEAD"]` by BARE NAME with
`os_utility_env()`, whose PATH is System32/Windows/Wbem and has no git. Windows
resolves a bare name against the CALLING process's PATH, not the child's, so it
answered for every human who tested it by hand and returned None under LocalSystem.
Deviation 3b's shape exactly — unreachable by NAME, not by permission.

All five existing tests monkeypatch `_current_git_sha`. They proved the comparison and
stubbed the only broken part, so the suite was green throughout. Fixed in `005647e`
with an absolute-path resolver, a test that the real function returns a real sha, and
a tripwire on the call's spelling.

**Verify after the next restart:** `orchestrator.started` should carry a 40-char
`git_sha`. Until a restart happens it will still be null.

### 3. ClickBid would have drawn the GAMES hashtag feed. Fixed before it could.

`research/creative_center.py` carried a comment reading "PER-ASSET FROM THE RECORD
when an asset declares `research_industry_id` ... ClickBid is not a game." **No reader
for that key existed anywhere**, and `research_stage` called `snapshot_trends(conn)`
with no argument, so `GAMES_INDUSTRY_ID` applied to every asset unconditionally. A
comment describing a fix that was never built, which is worse than no comment because
it stops the next reader looking.

`e4b3f44` builds the reader, refuses by name when an asset declares none (never falls
back to Games), and declares `research_industry_id: 25000000000` in both shipped
records so nothing goes dark. Seventh instance of "a constant that is right with one
asset and wrong with two", and the first one caught BEFORE the second asset hit it.

### 3b. ClickBid IS BUILT. Third asset, first non-game. Still `draft`.

`assets.id=8`, record at `config/assets/clickbid.yaml`, brand kit installed,
both channels seeded (`channels.id=8` facebook, `id=9` instagram, both
`@clickbidio`), two competitors seeded. 27 tests in
`tests/test_clickbid_record.py` -- the "nothing validates an asset before it
spends money" check the launch checklist said did not exist.

**Three defects the operator's source document would have shipped**, all found
by running the loaders rather than reading them:

* **The record nearly denied its own best sentence.** Its `never_say` listed
  bare `income`/`salary` while its approved framings are "Pocket money, not an
  income" and "Anyone promising a salary from playing games is lying to you."
  Banned in PHRASES only now. Proven: 18 approved lines, zero term hits.
* **Every tracking link would have been a 404.** A trailing slash in
  `attribution.base_url` is a MODE SWITCH -- it means "append the uuid as a
  path segment", which is how ginrummysuper's redirector routes (`/g/<uuid>`).
  clickbid.io has no such route. Nothing checks that a tracking URL resolves.
* **The top risk is held by a model, not a regex.** `check_caption("Earn $50 a
  day playing games")` returns ZERO hits -- an earnings figure tied to a time
  unit is a pattern, not a phrase. It is caught by the safety gate, which reads
  the prose rules. Defence in depth, and a weaker guarantee; the record says so.

**Two measured negatives, both worth more than the values they replace:**

* **The Creative Center has no rewards/coupons/loyalty industry.** All 19 live
  industries enumerated and identified by content; the map is recorded beside
  `GAMES_INDUSTRY_ID`. The two that look closest are the two positioning red
  lines -- 13e9 Financial Services (`memecoins`, `moneygoals`) and 24e9
  Business & Careers (`working9to5`, `businessowner`). Pointing either at this
  asset would put the framings most likely to cost it its ad accounts in front
  of the CMO weekly, labelled as evidence. `research_industry_id` stays absent.
* **GravyPass -- the only true like-for-like -- has no social presence at all.**
  Checked its site and its terms page directly. The wallet-pass rewards
  category is uncontested on organic social. Swagbucks is NOT seeded: findable
  and almost certainly genuine, but unreachable from a publisher-controlled
  surface, and it runs regional pages plus fan groups.

**One cross-asset hazard with no code behind it:** ClickBid may advertise Gin
Rummy Super. If GRS offers run through ClickBid, `ginrummysuper.yaml`'s own
`never_say` rules -- including `fair_play_and_opponents`, its self-declared
highest-exposure item -- constrain what ClickBid may say about GRS. Two
compliance records, no reconciliation anywhere.

### 3c. THE STALE-BUILD CHECK TOOK TWO ATTEMPTS AND IS STILL UNPROVEN

The 14:25 restart recorded `git_sha: null` AGAIN, after `005647e` had
supposedly fixed it. Read that as the headline: two consecutive restarts
produced a null and no explanation.

`005647e` was right that LocalSystem could not find git by name, and
insufficient. The repo is owned by `MOBILEDESK\dangh`; the service runs as
LocalSystem; git refuses a repo owned by another user (`detected dubious
ownership`, exit 128). `3d7107a` passes `-c safe.directory=<REPO_ROOT>` on the
command line -- scoped, never `*`, never written to a gitconfig.

**The deeper defect, and the transferable lesson:** `_current_git_sha` returned
None on a non-zero exit with NO LOG LINE. So the first fix could not be
evaluated at all -- the restart taught us only "still null". Every test the
first round added mocked the function or checked a path that resolves on the
operator's account, so not one ran the failure branch. Now the exit code and
stderr are logged and the startup marker carries `git_sha_unavailable`.

**STILL UNPROVEN and stated rather than implied:** no SYSTEM-context run has
confirmed the ownership refusal was the cause. Evidence is circumstantial and
consistent. **The next restart settles it** -- `orchestrator.started` will carry
either a 40-char sha or a reason string. Check it.

### 4. Also found, not yet acted on

* **`assets.id=9` is `voicecenter`, `draft`, with ZERO references anywhere in the
  repo** — no YAML, no docs, no commits. Inserted directly into production. Harmless
  while draft; nobody would have been told it exists.
* **`config/invariants.yaml` comment disagrees with its own value:** the note says
  `LOWERED 300 -> 200` and the value is `100`. Operator's file by REQ-008 — flagged,
  not touched.
* **25 unresolved dead letters**, oldest 2026-09-13 20:13.
* **The operator's own `claude.exe` OAuth is expired** ("OAuth session expired and
  could not be refreshed"). The SERVICE has its own credentials and is unaffected —
  generation stages complete — but hand-run CLI reproduction needs a re-login.
* **`.claude/settings.json` has three dead deny rules.** Only `Edit(path)` rules cover
  file-editing tools, so the `Write`/`MultiEdit`/`NotebookEdit` entries match nothing
  and the CLI warns on every start. REQ-008 is still enforced — `Edit(config/invariants.yaml)`
  is present and is the one that works.

---

**⚡ 2026-09-16: COMPETITOR RESEARCH PRODUCES SCORED INSIGHT FOR THE FIRST TIME — AND
THE "ONE ASSET" BUG WAS FOUND IN SIX MORE PLACES.** 22 commits across 09-15/09-16.
One thing is owed by the operator and nothing else is blocked on it.

### 0. THE ONE ACTION OWED: restart the service

`learning_trigger_enabled: true` is in `config/invariants.yaml` and the RUNNING service
has not read it — the scheduler reads every `*_trigger_enabled` once, at startup.

    Restart-Service MediaSystemOrchestrator      (Administrator PowerShell)

`nssm` is not on PATH; it lives at `C:\nssm\nssm-2.24\win64\nssm.exe`, and
`Restart-Service` does the same job. Confirm with **`python -m ops.cadence_status`**
(NEW, 02f5cef), which is now the answer to "is this cadence actually on":

    learning   ON   runs 0   never          <- file yes, service no

`runs` stays 0 until the DAILY slot fires, so a zero tonight is not a failure. Then
`post_scores` climbs from 0 toward the ~20–30 the playbook needs. 10 of 19 published
posts have matured; roughly two weeks at the current rate.

**`ops/validate_invariants.py` CANNOT confirm a trigger flag** and prints identical
green output either way — it checks governance GETTERS, and the flags are not in that
set. The operator read its green as confirmation today; that gap is what
`cadence_status` closes.

### 1. Competitor research is LIVE. 175 posts, 160 scored, 20 outliers at ≥2x.

`competitor_posts` had held ZERO rows since the system was built, because
`research_scrape` refuses without a residential proxy (REQ-013, correctly). The
proxy was never bought and the operator proposed a browser extension instead —
rejected with reasoning: an extension runs on the same network as the publishing
identity and the ad account, tying a terms violation to an IDENTIFIED ACCOUNT rather
than an address.

**`research/instagram_graph.py` (779a8c8)** uses `business_discovery`, Meta's own
authenticated read of a business account's public media. No browser, no proxy, no
terms violated. Credentials stored and VERIFIED LIVE; `tests/test_instagram_graph.py`
is 25 passed / 0 skipped, so the fake's grounding is wire-verified, not doc-only.

What it can and cannot see, because it bounds what the loop may conclude: business
and creator accounts only; caption, media type, permalink, timestamp, likes,
comments. **No reach, no impressions.** The stored key is `engagement` and the
`competitor_medians.metric` column records it, so nothing downstream can read it as
reach.

**Sample of what came back** (2x+ of each account's OWN median):

    4.3x  Gin Rummy Stars    "Can you solve this one? ... Drop your answer below!"
    3.9x  Wordscapes         "You know him. You love him. He's finally here."
    3.1x  Words With Friends "petition to make this shimmering perfection a tile style"
    2.0x  Skip-Bo            "CAN YOU GUESS WHAT THIS IS? We've zoomed in..."

Consistent across both verticals, and it matches what the tagger found independently:
**a visual puzzle plus a direct "answer below" prompt.** Now evidence in the CMO
prompt rather than a hunch.

**TWO CAVEATS, both real.** Gin Rummy Stars' median is **3 engagements**, so 4.3x is
13 likes-plus-comments; Match Masters' median is **6,010**. `competitor_median_min_n`
guards SAMPLE SIZE, not MEDIAN MAGNITUDE, so low-traffic accounts produce big-looking
multipliers off noise. The ratios are right; their weight is not equal. A magnitude
floor is unbuilt and worth building. Second: **Scrabble GO is unreachable** — code
110, "cannot be found", i.e. the handle is wrong or the account is personal. Recorded
BY NAME in `unreachable`, never as "empty", because a median over a silently thinned
competitor set is wrong invisibly. Seven competitors are Facebook-only and this source
cannot reach them at all.

### 2. THE CLASS OF BUG: a constant that is right with one asset and wrong with two

2026-09-14 found it in the strategy cascade. It was in SIX more places, every one
found by RUNNING something and reading the output rather than by reading code:

* **`6a9cf95`** the cascade read almost nothing from the asset record — `identity_for`
  now injects name/vertical/goal/audience/voice/pillars/off-limits into all four
  prompt levels. Absence emits a LOUD region, never an empty one.
* **`2af2a21`** a specialist opened a DIFFERENT asset's `brand.yaml` and cited its
  palette. Every roster agent has Read/Grep/Glob. The region now bounds which
  directory may be read. **Prompt text, not a control** — a `PreToolUse` path filter
  is the version that cannot be ignored and is UNBUILT.
* **`e70fa2f`** the art director was handed a hardcoded card-table paragraph for every
  asset, word game included.
* **`b21360f`** `DEFAULT_TRENDS_TERMS` was a module constant — word-match was
  corroborating against "gin rummy". Inert only because Trends is proxy-gated.
* **`0665ec2`** my own instance: one global Instagram credential pair. Now
  `<entry>__<asset-slug>` per asset, with the portfolio-wide pair as a DELIBERATE
  fallback (it substitutes a querying identity, not data — business_discovery returns
  the same numbers whoever asks).
* **`b2f1606`** Creative Center returned `#dollyparton` and `#haydenpanettiere` for a
  card game because `GAMES_INDUSTRY_ID` was None. It is **25000000000**, verified by
  CONTENT across four windows, and the field is an **int** — it was typed `str`, and
  setting it as the old TODO described would have taken the one working research
  source DARK with an HTTP 400.

### 3. Retirement now means something (found by watching the fix fail)

Word-match's contaminated strategies were rolled back and the cascade re-run clean at
the top — then the CHANNEL levels put `hand_puzzle` straight back. Not past the guard,
THROUGH it: `_incumbent_channel_vocabulary` read "the newest row of ANY status" and
the continuity rule bindingly requires carrying values forward.

`rolled_back` is now excluded from three readers — vocabulary continuity (**d52a10d**),
`_newest_channel_strategy` and `_week_already_planned` (**531e43d**). The last one
broke a deadlock: the calendar reported `weeks_reused: 2, weeks_written: 0` because
retired strategies' items still filled the week, so the corrected strategies got no
calendar at all. **Nothing was deleted to fix it** — the operator ruled that out and
the event log only ever grew.

**word-match now has 14 clean items for the week of 09-21** — its first real calendar.
Topics are `single_round_duel`, `letter_set_word_choice`,
`sticker_album_or_leaderboard_progress`. Zero card terms across strategies and all ten
tactics. The designer's tactic reads "Read only this asset's own files:
config/assets/brand/**word-match**/brand.yaml" — the exact role that cited the wrong
kit before.

### 4. Other fixes worth knowing

* **`1de4d48`** every word-match copy call was refused by a safety classifier because
  `voice.notes` is a STRING in that record and a LIST in the other, and the loop
  iterated it BY CHARACTER — 807 bullets reading "- S", "- k", "- i".
* **`9dd6594`** a whole cascade died over 119 characters: `narrative` is capped at
  4000, the cap was stated in no prompt, and five retries rewrote at the same length.
  Now `NARRATIVE_MAX_CHARS`, stated in every prompt. The number is unchanged.
* **`ff42135`** agents now declare what hour each `time_block` they invent MEANS.
  `weekday_evening` and `weekend_midday` both silently became 13:00, so two attributes
  the loop measures separately posted at the identical hour. Gin Rummy's Facebook
  channel declaring `time_block: ["evening"]` — a ONE-VALUE vocabulary — is why every
  post there is 23:00 UTC. That is the agent's own choice, now locked by continuity,
  and changing it is a strategy decision.
* **`ce2359f` + migration 034** outlier scoring is metric-aware. The FIRST version
  mapped metric from PLATFORM and five tests caught it: the scraper CAN see views on
  Instagram reels, so the SOURCE decides, not the platform. Resolved per partition,
  views preferred, and **unanimity required** — a partition whose posts share no
  metric refuses entirely rather than scoring the agreeing subset.

### 5. Open, not started

* **ClickBid** — not begun. `assets.id=8`, draft. It is **not a game**: it must declare
  its own `research_terms` AND its own Creative Center industry id, or it inherits the
  Games feed. That is the seventh instance of §2 waiting to happen.
* **A magnitude floor on outliers** (see §1's caveat).
* **A `PreToolUse` path filter** for per-asset file reads (§2).
* **Scrabble GO's handle** is wrong or the account is personal.
* **Stage 3 test reconciliation** still owed: ~91 failures, all governance-inventory
  drift since the operator ratified those keys. Two show up in every scoring run
  (`test_an_unset_floor_refuses_before_touching_any_row`,
  `test_the_config_getter_is_still_unset`) and are NOT new breakage — verified against
  a stash every time.
* **`agent_runs` still has zero rows**, so REQ-007 per-agent scoring has no source.

### 6. Numbers

Spend, rolling 30d, per asset (cap $300): **ginrummysuper $209.03**, **word-match
$50.05**. Word-match's day cost ~$36 of that across three cascade attempts — the
second was spent discovering the continuity bug, and two runs died to machine memory
(the box has ~1.1GB free of 7.9GB; long test runs get killed).

19 publications. 175 competitor posts. 160 scored. 671 commits.


**⚡ 2026-09-14: THE FIRST VIDEO PUBLISHED, A SECOND ASSET WENT LIVE — AND THE SECOND
ASSET IS WRITING GIN RUMMY CONTENT.** Read the last item first; it is the one that
matters and it is not fixed.

### 1. READ THIS FIRST — word-match strategies are contaminated with ginrummysuper's domain

Word Match is a WORD GAME. Its channel tactics, written by this system today, say:

> "Every hand_puzzle caption ... names the exact cards shown in the image, using rank
> plus a bare suit symbol (7♥ 8♥ 9♣) ... 'Discarding the K♠ here is the wrong call.'"

Topic clusters the SMM chose for it: `hand_puzzle`, `strategy_tip`, `game_moment`. The
asset-level strategy contains the example "Which card would you discard?". There are no
cards, melds or deadwood in Word Match.

**ROOT CAUSE, and it is a design gap rather than a bad model call.** The strategy cascade
reads almost NOTHING from the asset record. Its inputs are model-produced `strategies`
rows plus exactly two YAML reads (`facebook_growth_directives`, `lane_mix`). `vertical`,
`audience`, `content_pillars`, `voice`, `goal` and `never_say` are read by
`generation/` at COPY time and by nothing in `strategy/`. So the CMO and SMM were never
told what Word Match IS, and produced strategy for the only product this system has ever
had.

I told the operator earlier today that those keys are "real documentation with zero
runtime effect" — true, and I framed it as harmless. It is not harmless: it is why a
second asset inherits the first asset's domain. That correction is the most useful thing
on this page.

**DO NOT ACTIVATE THE WORD-MATCH STRATEGIES.** They are all `draft` (ids 35-38), which is
where this is cheap. Activating them plans a week of card-game posts for a word game.

The fix is upstream of a rewrite: the cascade needs the asset's identity in its prompt.
`strategy/directives.py` is the established reader (`growth_directives_for`,
`lane_mix_for`) and the obvious place to add a third — `identity_for(asset_id)` carrying
vertical, audience, pillars and voice, injected beside `_lane_mix_block` in
`cascade_channel_level` and into the CMO/asset prompts. Then re-run the cascade.

### 2. Word Match copy calls are ALL blocked by an Opus 5 safety classifier

Five items `gate_failed`, five dead letters, every one the same:

> `API Error: Opus 5's safeguards flagged this message ... Details: [bio]`

Not caused by today's model change — the copywriter has been on Opus 5 since 2026-09-11
and ginrummysuper's copy calls work (it published today). So it is word-match-specific
prompt content. NOT DIAGNOSED. The prompt is not stored, so diagnosis means bisecting the
sections `generation/copy.py::build_copy_prompt` assembles. Worth doing AFTER item 1,
since the contaminated tactic text is part of that prompt and may itself be the trigger.

### 3. What went right, and is verified

* **THE FIRST VIDEO PUBLISHED** — item 37, Instagram `6aa7f07b01fc16248e83d303` and
  Facebook `6aa7f07e15494070cd79ce25`, 13:02 UTC. Three prior attempts never reached a
  post. It was generated under the OLD art-direction charter, so it may carry the
  card-flip defect; the operator has not confirmed either way.
* **The queue freeze is fixed** (e7c4d44). An undecided brief was eating the single
  per-tick slot; ~70 ticks started nothing while `ops.health` printed "Healthy".
* **Ten items requeued** that were parked terminal by the since-fixed `/login` outage —
  two weeks of calendar that would have published nothing, silently.
* **word-match is live**: record built from the operator's compliance PDF, brand kit from
  their WM folder (palette sampled from the logo, provisional — the icon disagrees), both
  channels gated, 10 competitors seeded with publisher-verified handles.
* **`lane_mix` works.** Both word-match channels independently chose two image formats to
  one video — 67%, the nearest reachable value to the operator's 70/30.
* **The critique caught a real defect**: Growth rejected a hypothesis whose median
  `percentile_rank` sits near 0.5 by construction and therefore cannot fail. Advisory
  since 2026-09-12, so it recorded the objection and did not block. Still unfixed.

### 4. Spend, and a fix to how it is counted

`spend_cap_usd: 300` / `spend_cap_window_days: 30`, **per asset** (`rolling_spend` scopes
by `asset_id`; it was mis-stated as portfolio-wide earlier in the session). Today:
ginrummysuper **$194.46** (65% of month, five days in — reaches the cap ~2026-09-22 at
this rate), word-match **$8.72**.

**A call that never happened no longer charges the asset** (1bd1f0d). A Fable call refused
with "out of usage credits" left its full $2.00 ceiling against word-match — 21% of that
asset's ledger for zero tokens. `settle_reservation` now has three outcomes: measured,
unmeasured (ResultMessage arrived, no cost — ceiling STANDS, unchanged), released (no
ResultMessage, nothing billed — row zeroed). The hazard was compounding: an outage
reserves the ceiling per attempt, exhausts the cap on calls that never ran, and the
breaker then refuses everything after the outage clears.

**First real CMO measurement: $0.4586 on Opus 5** — seven times under the $3.00 ceiling
set the same day. Both that and the $2.00 it replaced were guesses labelled as guesses.

### 5. Model roster

**One model runs the whole roster: Opus 5.** The CMO moved off Fable 5 (operator,
2026-09-14) after Fable — and only Fable — hit "out of usage credits". `FABLE_MODEL`
survives as a verified id with no call site, asserted unused, like `OPUS_46_MODEL`.

I called that a system-wide outage. It was not: the CMO was the only agent on Fable, so it
was the only thing that could fail that way. The operator's own account data corrected me.

### 6. Open, not started

* **`agent_runs` has never been written to — zero rows, all assets, ever.** Per-agent
  scoring (REQ-007) has no data source. Deliberately not half-built today: doing it needs
  tokens and duration off the `ResultMessage` in `agent_stage`, and `session_id` must not
  be stored raw (REQ-031 is why `_failure_payload` builds its dict field by field).
* **11 open dead letters**, most from item 2 above.
* **Stage 3 test reconciliation**: 91 failed / 4394 passed on the full suite. Concentrated
  in `test_playbook_writer` (23), `test_correlation_audit` (15), `test_learning_cycle`
  (11), `test_spend_guard` (5). All governance-inventory drift owed since the operator
  ratified those keys on 09-12. Verified today that the five spend-guard failures and
  `test_live_one_strategy_cycle_end_to_end` are byte-identical to the morning baseline and
  NOT caused by any of today's changes.
* **ClickBid** — still a stub (`assets.id=8`, draft). Checklist artifact exists. Needs
  Instagram connected in Zernio (Facebook is: `6aa508e1726ebfe037de5cee`), a brand kit and
  the product facts.
* `learning_trigger_enabled: false`, so `post_scores` stays 0 and nothing scores.



**⚡ 2026-09-14: THE LOOP PUBLISHED THREE MORE POSTS — AND THEN FROZE SOLID FOR NINE
HOURS WHILE `ops.health` PRINTED "Healthy: no findings".** Both halves matter. The
autonomous path works: items 48, 36 and 49 went out to Instagram AND Facebook on
2026-09-13 (publications 14-19), each through generation, five gates, sandbox, Telegram
and Zernio, with `write_ahead_intents` back to 0. Metrics are flowing — 108
`metrics_timeseries` rows, last collected 02:15 today — so the "Zernio never syncs"
belief is dead for good. `/g/<uuid>` logged 45 clicks on 9/13.

**THE FREEZE, and it is the most useful thing on this page.** From 2026-09-13 23:03,
every single generation tick started nothing. `MAX_ITEMS_PER_TICK` is 1, and item 37's
shot list — stored 2026-09-12 21:17, never decided — was claimed first every tick,
`continue`d past, and the tick ended having spent its only slot. Six items queued behind
it, today's first video included, were never going to render. The only trace anywhere was
an `awaiting_brief: [37]` key inside a stage's `output_json`.

**Root cause: the video unpause was half-applied.** 364da73 emptied `GATED_LANES` on
09-12 so video would stop needing script approval. Item 37's brief was written MINUTES
BEFORE that, and went on blocking a gate that no longer existed. Emptying the set did not
reach the briefs already stored.

**FIXED (e7c4d44), in two halves:**
- `_claimable_items` excludes an undecided brief only when its lane is STILL in
  `GATED_LANES`. Selection, not the loop body, is where an un-startable item has to be
  dropped — the same reason `STATUS_UNDIRECTED` is kept out of
  `GENERATION_INPUT_STATUSES`, which a pending brief never got.
- An undecided brief on an UNGATED lane now proceeds on the STORED script. Not a fresh
  art-direction call: that would render something nobody wrote and cost another Opus call.
- Plus `ops/health._undecided_briefs`, the sensor that was missing. Verified against the
  live DB, where it names item 37 and pages.

**SECOND HOLE, larger and quieter: TWO WEEKS OF CALENDAR WERE DEAD.** Ten items covering
9/21–9/29 sat in the terminal `undirected` status, ALL TEN parked on 2026-09-12 by the
same recorded cause — `CascadeFailed -> "Not logged in · Please run /login"`, the
LocalSystem CLI auth outage the operator fixed the same day. Nothing retries `undirected`
by design, and `strategy/allocator._week_already_planned` will not re-plan a week that
already has rows, so those two weeks would have published nothing and no alarm would have
fired. Verified one by one against their recorded reasons and requeued to `planned`, with
a `generation.undirected_requeued` event carrying the reasoning. Revert = set those ids
back to `undirected`. The queue now holds **17 items in date order through 9/29**.

**THE ONE THING THE OPERATOR MUST DO: restart `MediaSystemOrchestrator`.** The service
imports the repo directly, so e7c4d44 is inert until it restarts and the queue is STILL
FROZEN until then. After the restart item 37 is first, and it is a VIDEO — video has never
produced a passing post in three attempts and its retry budget is 2. Watch that one.

**The runbook's status board was lying by omission** and is fixed in 354ee5c: it shipped
with every box unchecked and eight of them were already true on disk (1.1–1.5, Stage 2,
4.1, 4.2 — all verified against code and the live DB, not against commit messages).
Genuinely open: 4.3, Stage 0, Stage 3, 5.x, 6.x, 7.x.

**`post_scores` is 0 and will STAY 0 until 4.3 is enabled** — scoring lives INSIDE the
learning stage (`learning_stage.run_scoring`), which is dark. That is the whole
measurement gap; it is not Zernio, which works.

**⚡ 2026-09-14 (later): POSTING RATE RAISED TO 8/WEEK PER CHANNEL — and the number
is not the one the operator asked for, on purpose.** Directive: "2 posts per day per
channel ... later we can reduce it".

**Every generated item publishes to EVERY compatible channel.** Verified on live rows:
items 36, 48 and 49 each produced publications on channel 4 AND channel 5. So
`posts_per_week` counts ITEMS PLANNED, and what a channel RECEIVES is the sum across
channels. At the old 6/wk each that was 12 items/week, i.e. ~1.7 posts/day on EACH
channel — not 6/week. Anyone reading that knob as "posts this channel makes" is off by
the channel count.

2/day/channel therefore needs 14 items/week TOTAL = **7 per channel, the one volume
REQ-012's band refuses** (2/7 = 28.6% > 25%; 1/7 = 14.3% < 15%; arithmetic, not a bug —
the previous operator hit the same wall on 09-12). **8 per channel is the closest
band-valid setting at or above target:** 16 items/week, ~2.3 posts/day/channel, 25.0%
exploration, exactly ON the band's upper bound, which `share > high` admits. Set through
`strategy.frequency.set_frequency_override` (D-64, INSERT-only, supersession kept),
override rows 3 and 4.

**IT DOES NOT TAKE EFFECT UNTIL THE WEEK OF 2026-10-05.** `_week_already_planned` reuses
a week that is already designed, and 9/14, 9/21 and 9/28 all are. The cadence plans one
week each Thursday, so 10/01 is the first run that builds fresh at 8.

**AND A DATED TIME BOMB, found while checking that: TWO WEEKS ARE TORN.**
`_week_already_planned` RAISES `StrategyStageInputMissing` on `count != planned` — it
refuses to top up on purpose ("a half-designed week is worse than no week"). Replayed
against its own query:

| week | ch4 | ch5 | verdict |
|---|---|---|---|
| 09-14 | 6 items vs 3 designed | 5 vs 1 | torn — but already past planning, never revisited |
| 09-21 | 4 vs 4 | 5 vs 5 | intact, reused |
| **09-28** | **2 vs 6** | **1 vs 6** | **torn — and Thursday 2026-09-24 plans exactly this week** |
| 10-05 | 0, unplanned | 0 | builds fresh at 8/wk |

So **the strategy cadence is scheduled to dead-letter on 2026-09-24**. 09-14 tore upward
because `ops/regenerate.py` clones (46, 47, 48, 49) added items with no new
`calendar_built` event; 09-28 tore DOWNWARD — 12 slots recorded, 3 items written — which
the module says a crash cannot cause, so something removed them or the build was not
atomic. **Left alone deliberately:** the code refuses to top up so a human decides, and
rewriting the record would paper over whatever produced it. Ten days of warning; decide
before 09-24.

**Spend:** $159.57 on a rolling 7-day cap of $300, with 09-12 alone at $115.36 and art
direction the biggest line ($64.90/week). Ten of the seventeen queued items are video. If
the cap trips mid-queue the tick ends by design — correct, and another stall.


**⚡ 2026-09-12 (evening): THE AUTONOMOUS LOOP IS UNBLOCKED END TO END — one render
away from the first self-published post.** Four root blockers cleared today, in order:

1. **LocalSystem could not authenticate the Claude CLI** — every generation call under
   the NSSM service died `Not logged in · Please run /login` (deviation 3b/5's unproven
   SYSTEM side, confirmed by `ops/canary_cli_as_system.py`). FIX (operator ran it):
   `claude setup-token` → `setx /m CLAUDE_CODE_OAUTH_TOKEN "<token>"` (MACHINE scope, so
   the service AND the SYSTEM-task canary both see it; per-service `AppEnvironmentExtra`
   would NOT have reached the canary) → restart. Canary now `CALL OK`. It's a
   credential-in-config; clean end-state is token-in-secret-store injected at startup
   (no such plumbing yet — `ops/child_env.py` only allowlists the var, doesn't source it).
2. **Posts were all future-dated AND timed at 4am/midnight** — the calendar spread slots
   across all 168h and IGNORED the agents' own `time_block`. Fixed: `strategy/allocator.py
   ::slot_planned_for` derives the clock time FROM the assigned block (morning 09:00 /
   midday 13:00 / evening 19:00 ET via `AUDIENCE_TZ`), one post/day (commit e2e6474).
   Existing pending items re-dated by hand to **9/13→9/20**; future weeks get it from code.
3. **Video was paused** (the script-approval gate). Operator directive "unpause video too":
   `GATED_LANES` emptied (commit 364da73) — video now auto-publishes like images, NO human
   script read and NO budget pre-approval (operator accepted both costs; REQ-009 still caps).
4. **Images kept gate-failing on D-68 text** — the image model garbles/omits the hook
   sentence and `text_fidelity` correctly catches it; one retry wasn't enough. Operator
   kept D-68 and RAISED the image retry budget: `MAX_STOCHASTIC_ATTEMPTS_BY_KIND =
   {image: 4, video: 2}` (commit 722214f). ~94% success at a 50% per-try miss; video stays
   at one retry (expensive).

**WHERE IT STOPPED:** service restarted 21:39 UTC with all three commits live. Items **46**
(clone of tonight's failed image, `planned_for = now`, the tonight-proof) and **47** (clone
of 9/13's) were regenerated via `ops/regenerate.py` (fresh uuid, 0 variants, full 4-attempt
budget). As of 22:10 UTC item 46 was still `planned` — the post-restart generation tick had
not yet fired (last run 21:34, pre-restart). **No new post published tonight yet.**

**FIRST THING TOMORROW:** check item 46 — did the cadence generate it, how many of its 4
attempts ran, did one pass QA and auto-publish to IG+FB with a Telegram ping? Then confirm
the daily feed (items 47, 37, 38, 39, 42-45 across 9/13→9/20) is flowing, video included.
If item 46 exhausted all 4 tries (~6% case), read WHY before re-queuing. Full detail:
memory `optimization-run-2026-09-11-status.md` (sections "final" through "final+3").

**⚡ 2026-09-11: FIVE POSTS ARE LIVE AND THE NORTH-STAR SENSOR WORKS.** Five fully
generated posts across Facebook and Instagram, including the first Story; `/g/<uuid>`
records per-post clicks on a sensor that is ours rather than a dead Singular link. The
image model now draws the copy block (D-68) and the logo is still composited. **Video does
NOT work and is paused on purpose** — three attempts, no post. Read the blind-panel mistake
in that section before trusting any sandbox verdict recorded for a video.

**⚡ 2026-09-10, LATER: THE THREE BLOCKERS ARE CLEARED.** The two critic objections are fixed
in the CMO/SMM charter and the fix is proven on a live model; the cascade re-ran (17 calls,
$2.8600) and `format_lanes` produced correctly MIXED image/video items; and the brief source
is BUILT and wired. The critics blocked again on three DIFFERENT and equally good objections,
which is the governance layer working, not a stuck cascade. **A first generated post is now
gated on ONE operator decision: which video model.** Read
`## 2026-09-10, LATER THE SAME DAY` below — it corrects the morning section, which claimed a
plain re-run would fix `kind` and it would not have.

**⚡ 2026-09-10: THE SYSTEM RAN FOR THE FIRST TIME.** One strategy cascade against live
models — 4 strategies, 8 tactics, 7 planned posts, **$2.3748** of real spend, the first
this system has ever made. The critics **blocked** the strategy and were right to. Four
defects surfaced that no amount of reading the code had found, three fixed the same day.
**Read the 2026-09-10 section below before anything else** — the table further down this
header describes the state on 2026-09-08 and is no longer the whole picture.

**WHERE THE BUILD ACTUALLY IS.** Two phases are sealed. Four more are built and
audited but **not one of them passed verification**, and none is ticked in
ROADMAP.md. That gap is the single most important thing on this page: the code
exists, the artifacts exist, and the phases are still open on purpose.

| phase | built | REVIEW | SECURITY | VERIFICATION | ROADMAP box |
|---|---|---|---|---|---|
| 1 Foundations | 6/6 plans | ✓ | ✓ | `passed` | `[x]` shipped 2026-08-25 |
| 2 Publish path | 7/7 plans | ✓ 7/7 fixed | ✓ 20/20, `threats_open: 0` | `passed` 5/5 | `[x]` shipped 2026-08-31 |
| 2.1 TikTok | 1 plan, 0 summaries | — | — | — | `[ ]` **operator-gated**, never executed |
| 3 Generation | 6 plans, **5** summaries | ✓ | ✓ | `gaps_found` 3/5 | `[ ]` |
| 4 Research | 6/6 plans | ✓ | ✓ | `gaps_found` 1/5 | `[ ]` |
| 5 Agent team | 5/5 plans | ✓ | ✓ SECURED 18/21, `threats_open: 0` | `gaps_found` 3/6 | `[ ]` |
| 6 Learning loop | 5/5 plans | ✓ 5 Criticals fixed | ✓ SECURED 23/24 | `gaps_found` 2/7, dispositioned | `[ ]` |
| 6.1 Attribute-scoped | — | — | — | — | `[ ]` **next**, inserted 2026-09-08 |

**Do not tick 3–6 to tidy the board.** Every one of them is `gaps_found` on
purpose, and each VERIFICATION.md names exactly which criteria are unmet and
why. Ticking a box is a completion claim these verdicts do not support — the
same laundering CLAUDE.md's evidence discipline exists to prevent. `/gsd:ship`
is what ticks a box, and none of these has shipped.

**The recurring cause, in one line:** the unmet criteria are overwhelmingly
*operator governance numbers left null* (`exploration_floor`,
`pairwise_correlation_ceiling`, the Phase-6 governance keys) and *no accumulated
real post data*, not defective code. Phase 6's own contract records
`depends_on_satisfied: false`.

**THE FIRST LIVE POST HAPPENED (2026-08-31)** and still stands: one hand-written
item published to Instagram through the real path — `ops.submit` → Telegram
approval → guard → upload → Zernio → `publications`. `publications` id=2,
`platform_post_id=6a958f886436ee94a86e110b`, `ai_disclosed=true`. REQ-002's
disclosure flag is verified **on a real post**. ROADMAP criterion 1 as amended by
D-46. **This is still the only live post.**

**PHASE 2 IS SHIPPED — 2026-08-31.** All four sealing artifacts exist, matching
Phase 1's standard: UAT 61/61, VALIDATION, REVIEW (7/7 findings fixed), SECURITY
(20/20, `threats_open: 0`), VERIFICATION (`passed`, 5/5 applicable criteria).
`phase uat-passed 2 --require-verification` → `passed: true`, `blockers: []`.

**D-48 unblocked it by scope, not by force.** Plan 02-06 and criterion 4 were
descoped into a new **Phase 2.1**, operator-gated on a TikTok developer app. The
plan was MOVED, not dropped — REQ-015 traces to Phase 2.1 now. The rejected
alternative is recorded in D-48: writing a passing VERIFICATION.md with the plan
unexecuted.

**Read `02-SECURITY.md`'s Deferred Verifications before trusting `threats_open: 0`**
— especially DV-1: T-02-09 is closed on MOCK evidence only, because the live
rotation proof *is* the descoped plan.

**Suite size:** the last counted figure is **2041 unique tests passing, 0
failing**, recorded in `03-VERIFICATION.md` on 2026-09-05 and run in three
chunks. Phases 4, 5 and 6 have all landed since; the total has not been
re-counted end to end. The header previously claimed 887 — that was the
2026-08-31 figure and it was four phases stale.

**⚠ AND THE SUITE IS NOT GREEN.** `WINDOWS.md` entry **42**, recorded
2026-09-08 08:03, is an open `skipped-test`:
`tests/test_strategy_promotion.py::test_rollback_rate_reads_rollbacks_over_promotions`
**fails on `main`, deterministically**, reproduced from the unmodified shared
checkout at merged HEAD. It is **not** caused by the T-06-15/NF-1 work.
`rollback_rate` returns `promotions=2, rollbacks=0` — the two `EVENT_PROMOTED`
rows land inside the window and the `EVENT_ROLLED_BACK` row does not, though all
three go through the same `log_event` on the same connection microseconds apart.
Clock skew, category-constant mismatch and migrations 014–016 are all ruled out
in the entry. **It passed in the 2026-09-07 verification** (chunk r-z, 1057
passed), so it appeared between then and now. **REQ-023's rollback health metric
is what is under test — and REQ-023 is one of Phase 6.1's three requirements.**
Ledger totals: 42 entries, **26 open**, 16 fixed, 0 waived.

**⚠ THE RUNNING ORCHESTRATOR IS ONE COMMIT BEHIND — measured 2026-09-08, not
assumed.** `MediaSystemOrchestrator` is **Running**, PID 42240, process created
**2026-09-08 09:02:35**, and `logs/service.log` records `Scheduler started` at
**09:02:40**. HEAD (`cb3ff4d`, T-06-15's fix) was committed at **10:23:50** — an
hour and twenty minutes *after* that start. Same method the 2026-08-31 note used:
start-time against commit-time.

So the working tree is current and **the running process is not**: it does not
carry `_attribute_predicate`'s by-name refusal, the NF-1 minority-guard fix, or
anything else in `cb3ff4d`. The code on disk in the service's checkout
(`C:\Users\dangh\Projects\media`) IS current — Python loaded its modules before
the merge. **One restart picks it up.** Per the 2026-09-01 warning further down
this file: do not assume a restart happened because a document said it was due —
this one was checked.

---

## 2026-09-10 — THE SYSTEM RAN FOR THE FIRST TIME. READ THE FOUR DEFECTS IT FOUND.

**This is the day the build stopped being a build.** The strategy cascade executed against live
models, the CMO wrote a strategy, five critics reviewed it, the calendar planned seven posts, and
the system spent its first money: **$2.3748 across 17 model calls**, exactly the seventeen
`strategy.cascade.expected_model_calls` predicted for a two-channel asset.

Everything below was found by *running* it. None of it was visible from reading the code, and that
is the point of this section.

### Where the numbers actually stand

| | before today | now |
|---|---|---|
| `pipeline_runs` | 1123, all `tracer` | 1133 tracer + **1 strategy (completed)** + 6 generation |
| `strategies` | 0 | **4** (portfolio, asset, 2× channel) |
| `tactics` | 0 | **8** |
| `content_items` | 4 | **11** (7 planned) |
| `cost_ledger` | 0 rows, $0.00 | **17 rows, $2.3748** |
| `post_scores` | 0 | 0 |
| `generation_jobs` | 0 | 0 |
| migrations | 18 applied, 019 pending | **19 applied, 0 pending** |

Commits: **528**. Phases 7, 8 and 9-waves-1-2 merged to `main` in `64d2e60` (112 commits) —
before that merge the running service had none of them.

### The critics blocked the strategy, and they were right

`approved: false`. All four strategies sit in `draft`;
`activation_refusals: {"*": "critique blocked; every level stays draft and reviewable"}`.

Three critics approved. Two blocked, and **both objections are good**:

- **Growth & Analytics** caught the CMO setting `min_observations_for_strategy_change: 25` as a
  flat literal and cited REQ-005's requirement that the count be *"computed from that attribute's
  own observed variance, not a hardcoded constant"*. Its words: *"this slice encodes the exact
  thing the invariant forbids."* **The governance layer caught its own chief strategist laundering
  a constant into a rule, unprompted, on the first run.** That is the single most encouraging
  result of the day and it is worth more than the strategy it blocked.
- **Community Manager** blocked on `reply_scope: "human-reviewed"` having no operational
  definition, and flagged that a blocking human SLA may be incompatible with unattended operation.

**Do not "fix" this by relaxing the critique.** Fix the two objections in the CMO's constraint
writing and re-run.

### Four defects, all found by running, in the order they bite

**1. `kind` was a constant, and it was the expensive one. FIXED — `22d14cb`.**
All seven planned items came out `kind='video'` from `DEFAULT_KIND`, a tracer placeholder whose own
comment promised plan 05-02 would replace it "from the channel's platform". 05-02 never landed and
nothing ever passed `kind=`. Five of the seven carried non-video formats — two `carousel`, a
`single_image`, a `static_image`, a `text_graphic` — and would have gone to **Kling at ~8 credits
per 5s instead of Nano Banana at ~2 credits an image**: four times the price, to render a video for
a post specified as a still. 05-02's own plan could not have worked either — Instagram takes both.

Fixed by making the agent that invents a format declare its lane: `ChannelVocabulary.format_lanes`
maps every `format` value to `"image"` or `"video"`, validated to cover the list **exactly**.
Reading the lane off the format string was the tempting alternative and is worse than it looks —
`"image" in value` works for the six values that exist today and breaks silently on `story_poll`.
`DEFAULT_KIND` is retired to `None` and the `kind=` parameter is gone from the signature.
**⚠ The 7 planned items still carry the old `kind='video'`. Re-run the cascade.**

**2. A workless asset dead-lettered every tick. FIXED — `979bee2`.**
`uat-brand` — zero rows in any generation-input status, and no prospect of ever having any — failed
with `BrandKitIncomplete` and paged the operator over Telegram, while `ginrummysuper` completed in
the same tick. 96 identical pages a day, with the one real alert arriving in the middle of them.
The kit was loaded at step 2 and work not looked for until step 4. The check is not weakened, only
moved behind "is there work" — an asset with a missing kit AND queued work still fails as loudly,
and a test pins that.

**3. The Tailscale lookup could never find the CLI on Windows. FIXED — `3229b08`.**
`_tailscale_ip` ran the bare name `tailscale`, justified by "the CLI CLAUDE.md already names as
installed". Installed it is; on PATH it is not — the Windows installer puts it in
`C:\Program Files\Tailscale\`. FileNotFoundError → "no address" → `TailscaleUnavailable` → refuse to
bind. **Four correct behaviours composing into a dashboard that could not start.** The operator hit
it as "I installed Tailscale perfectly but the command is not recognised", which was the correct
diagnosis of a defect that was ours. Search is now PATH-first with Program Files fallback and a
`TAILSCALE_BIN` override. Every pre-existing test stubbed `_tailscale_ip` wholesale, which is
exactly how it survived.

**4. THE ONE STILL OPEN: six tests have been red on `main` since 2026-09-08.**
WINDOWS entry filed. `test_the_inventory_lists_exactly_the_keys_that_are_null_on_disk`,
`test_each_null_keys_getter_refuses_and_names_the_key[competitor_median_min_n | exploration_floor |
higgsfield_credit_reserve_floor]`, `test_a_criterion_gated_on_a_null_key_names_it_and_the_key_is_
still_null[1|3]`, and `test_the_calendar_stage_refuses_while_the_exploration_floor_is_null`.

**Confirmed to predate today's work by stashing all of it and re-running from the unmodified
checkout.** Every one asserts a *deployment state* — that a governance key is still null — and the
operator has since set `exploration_floor` (0.15), `higgsfield_credit_reserve_floor` (300) and
`competitor_median_min_n` (10). **They fail because the operator did the right thing.**

This was the **third instance of one pattern** found today; the other two were fixed the same day
(`test_the_generation_trigger_is_off_by_default`, and the same exploration-floor claim in
`test_strategy_cascade.py`). Both now **force** the state under test instead of inheriting it from
live config, which keeps the property under test forever and keeps testing it on the occasion that
matters — a fresh install where nobody has decided yet.

**The fix is not deleting the assertions.** Two of them encode a genuinely valuable inventory of
which production symbol each null key disables. That inventory should survive, re-expressed against
a forced null.

### Why it stayed hidden for two days, which matters more than the six tests

The full suite takes **75+ minutes** — it is network-bound against Supabase, not CPU-bound — and
`pyproject.toml` declares a `slow` marker with **no `addopts` excluding it**, so
`test_live_one_strategy_cycle_end_to_end` and the generation live tracer **run by default and spend
real money on every full-suite run**. So nobody runs it. This project's habit of running the suite
in chunks is a consequence of that, not a preference. Decide whether `slow` should be opt-in.

**Related, now reproduced:** the captured Higgsfield fixtures
(`tests/fixtures/generation/poll_text2image_soul_v2_{queued,in_progress}.json`) are overwritten with
fresh UUIDs, timestamps and seeds **by the live paid test run**. That closes the open question in
the window filed this morning. `tests/fixtures/generation/README.md` states those files are verbatim
captures and cites WINDOWS #4 — the last time this project shipped a fake whose shape was invented,
which cost a live incident. Reverted each time; nothing fabricated has been committed. Still open:
nothing *stops* it, and a `git add -A` on the wrong day makes the README's central claim false.

### What is live right now

- **Service** `MediaSystemOrchestrator` running, restarted by the operator after the alert fix.
  Registered jobs: `trigger:tracer`, `trigger:generation`, `job:reaper`, `job:backup`, `job:health`,
  `job:metrics`. `research`, `strategy` and `learning` correctly absent — those flags are still
  false.
- **Dashboard** on the tailnet at **`http://100.81.27.81:8420`**, reachable from the operator's
  iPhone. ⚠ **Started by hand, not a service** — it dies with the session. Install it:
  `.\ops\install_service.ps1 -ServiceName MediaSystemDashboard -EntryModule dashboard.main -LogFile logs\dashboard.log`
  in an elevated PowerShell.
- **Brand kit complete.** `config/assets/brand/ginrummysuper/` loads with 11 colours. Palette signed
  off by the operator; the CTA is `#2EA313` (the email spec's dark stop) because white on the bright
  stop `#7AE830` is **1.57:1**, failing even the large-text bar. Verdana dropped — the stack is 100%
  OFL and runs on any host, which keeps the desktop-vs-VPS decision unconstrained.
- **Governance:** `generation_trigger_enabled: true`, `exploration_floor: 0.15`,
  `higgsfield_credit_reserve_floor: 300`, `competitor_median_min_n: 10`. Ten keys still null.
- **Channels:** all three `gated`. Nothing publishes without Telegram approval.

### The north-star metric has no sensor — measured, not inferred

The Singular MCP connector was authenticated and the live account queried. **`creative_id` and
`tracker_creative_id` ARE supported groupable dimensions**, so the mechanism `attribution.
per_post_param` was built against is real — that half of the standing `[M]` upgrades to `[V]`.

The load-bearing half is refuted. Over **180 days every attributed row is paid Facebook**, carrying
Meta ad IDs; 2,363 tracker installs, 1,424 tracker clicks, and **not one row for
`gin.sng.link/D2ghj/1517/2ixb`**. Over 90 days `Organic` holds 7,565 installs with `Creative ID =
N/A` and the whole window shows **3** tracker clicks. `creative_id` is populated by ad **networks**
pushing creative metadata, not by a `pcrid` on a link, and Singular's `Organic` bucket is the
**unattributed** bucket — not our social traffic.

**Appending a per-post `pcrid` would decorate a link that attributes nothing**, and Stage 6 would
read an honest zero for every post forever. A metric that always returns zero is indistinguishable
from content that never works, and REQ-005/REQ-006 would faithfully accumulate evidence that nothing
helps — the learning loop optimising against a dead sensor.

**Two tests are outstanding, both operator actions:** the operator clicked the bio link on an
**iPhone** and installed on 2026-09-10; zero tracker clicks had registered at the time of checking,
and installs lag, so **re-check the next day**. An **Android** test was requested and is the
decisive one, because it separates two live hypotheses the iOS test cannot: *iOS attribution gap*
(the link works, iOS cannot be matched without IDFA — SKAN covers ad-network installs only, and this
account's SKAN data confirms it: 563 postbacks, every one from paid Facebook or AdWords, against
2,857 iOS organic installs in the same window) versus *the link is simply broken or unused*. Android
is 62% of organic installs (4,701 vs 2,857), and Play's install referrer is deterministic and
consent-free, so if it attributes there the design survives for the majority of the audience.

If neither attributes, the fallback is a **first-party redirector** on the existing Vercel site —
`/g/<post-uuid>` logs the click to Supabase and 302s to the store with `referrer=` (Play) or `ct=`
(App Store). That gives per-post clicks for 100% of traffic with no MMP, and keeps install
attribution wherever the platform allows it. **Clicks are not installs** — the relationship must be
an explicit REQ-011 hypothesis the system tests, never an assumption it inherits.

### What is NOT built, and what to do next

**The brief source is the one thing standing between this system and its first generated post.**
Generation ran, completed, and started nothing:

```json
{ "pending": [], "started": [], "started_none_because": "no_brief_source" }
```

`brief_for` has no production default **by design** — the stage's docstring is right that a default
would be it inventing creative direction. Phase 3's VERIFICATION deferred it explicitly:
`deferred: "A production brief source (what a post is ABOUT)" → addressed_in: Phase 5`. Phase 5
delivered constraints, tactics and a calendar — but **not per-post subjects**, and that gap is only
visible once both phases exist and you try to run them together.

**The design is agreed with the operator (2026-09-10) and not yet built:** a **bounded per-post Art
Director call** — tactic + the item's already-assigned `topic_cluster` + constraints + exploration
flag in, `occasion_brief` and `scene_prompt` out. Haiku, one call, ~$0.01–0.03 per post, ~$1/month
at 7 posts/week. That is CLAUDE.md's "specialists as bounded functions", not deliberation.
`orchestrator.agent_stage.run_structured_call` is the right tool — bounded, schema-constrained,
raises rather than returning a plausible nothing, and reports true cost via `on_cost` so REQ-009's
ledger gets the real number.

**What is already there and does NOT need building:** `content_attributes` already carries
`topic_cluster` per item (7 rows, written by `strategy/allocator.py`), and `topic_cluster` is
already in `strategy.correlation.CATEGORICAL_COLUMNS`, so the learning loop already expects it. An
early assumption that topic selection was missing was **wrong** — checked and corrected.

**Also not built:** the **strategy view** (there is no page showing what the CMO wrote, the
hypotheses in it, or the critics' verdicts — `/team` shows agents, not strategy), and Phase 9
**09-06** (frequency override wired into the calendar + its dashboard surface) and **09-07** (the
`dashboard/` containment scan). Both plans exist and 09-06's dependencies are landed.

### Do this first, in this order

~~1. Re-run the cascade. 2. Fix the two critic objections. 3. Build the brief source.~~
**All three are DONE — 2026-09-10, later the same day. See the section directly below.**

4. **Strategy view, then 09-06, then 09-07** — still outstanding, and now the top of the list.
5. **Decide the video model.** `LANE_JOB_TYPES` has no video entry, so a `reel` item refuses rather
   than rendering. Measured options below.
6. **Three more red tests on `main`,** found today and NOT caused by today's work. Detail below.

**A second `topic_priorities` defect, noticed and not chased:** channel 5 (Facebook) came back with
three entries whose `topic_cluster` and `target_mix` are both `None`, while channel 4 (Instagram)
got properly structured entries. The SMM agent emitted a different shape for the second channel, and
the allocator assigned clusters to Facebook's posts anyway — from somewhere other than that
strategy. Worth finding out from where. **UPDATE: it did NOT recur on the 17:02 re-run** — both
channels returned proper list-shaped `topic_priorities`. So it is shape variance in one SMM answer,
not a systematic defect, and it is still unexplained. Do not treat one clean run as a fix.

---

## 2026-09-11 — FIVE POSTS ARE LIVE, THE SENSOR WORKS, AND VIDEO IS PAUSED ON PURPOSE

**The system published on its own for the first time and then published four more.**
Five live posts across both Meta channels, every one generated end to end — strategy →
tactic → calendar → brief → copy → image → five gates → sandbox → Telegram approval →
Zernio. The north-star metric has a working sensor for the first time. And **video does
not work yet, deliberately left that way.**

### What is live

| publication | item | channel | platform_post_id |
|---|---|---|---|
| 5 | 15 | Facebook (35K) | `6aa2d2d67df07f38cfa171b5` |
| 6 | 13 | Instagram (1,885) | `6aa2daa704206db221d2ecd1` |
| 7 | 16 | Instagram — D-68 hybrid | `6aa2ecdcc98e2505e9b963c9` |
| 8 | 17 | Facebook — D-68 hybrid | `6aa2ed13e03cf451a179b1d5` |
| 9 | 18 | Instagram — **first Story** | `6aa3a91bfceadabf544cb48b` |

`write_ahead_intents` returned to 0 after every one, so REQ-001's outbox closed cleanly
five times. Spend across both days: **$16.19** of model calls and ~82 Higgsfield credits.

⚠ **The Story is unverified.** Zernio returned 201, which proves it accepted the payload
and NOT that Instagram rendered it as a Story rather than a feed post. `contentType` had
never been sent before. Confirm on the account; if it landed in the feed, the placement
mapping is wrong and the catalogue needs correcting.

### The decisions taken today

- **D-68 — the image model draws the copy block; the logo stays composited.** Taken on a
  measured A/B the operator judged at full resolution: the model-rendered frame spelled
  the headline and CTA correctly and lit the scene FOR the type; the composited one
  painted white on a near-white plate and overflowed its band. REQ-025 is AMENDED, not
  bypassed — free-form text is still refused, the only door is the typed `RenderText`, and
  `qa_gates.text_fidelity` compares the rendered pixels against the exact strings.
- **D-69 — a unanimous panel reject blocks a VIDEO.** Unanimity rather than the majority
  verdict, because a majority is taste and blocking on it hands a simulated panel an
  editorial veto. **Built on a conclusion that turned out to be wrong — see below.**
- **D-70 — a first-party redirector replaces the Singular link, on every channel.**
  Singular's Dynamic Short Links were rejected against their own docs: *"once created,
  short links remain active for 30 days"*, and a social post is evergreen. `/g/<uuid>`
  logs to `link_clicks` and 302s to the store.
- **The Designer** is the eighth agent, owning a new `layout` domain. It writes one
  standing tactic per channel per cascade, not a call per post, so a two-channel cascade
  goes 17 → 20 calls MONTHLY and nothing per item.
- **kling3_0_turbo** for video, chosen on measured price (7.5 credits against four
  alternatives at 8–12.5), at 9:16/1080p because assembly targets exactly 1080x1920.

### THE MISTAKE WORTH READING: a blind panel reported as a critical one

The first video was rejected by all fifteen personas at mean rank 0.11. That was reported
to the operator — **in writing, by me** — as the panel catching a defect the five gates
had missed, and **D-65 was built on that reading**.

The Advisory page, built hours later on the operator's own request, rendered what the
personas had actually written:

> *"I cannot view MP4 video files, so I have no idea what this post is about."*

The panel had been handed the assembled mp4 and could not open it. Every rejection was
blindness. Two consequences: **every sandbox verdict recorded for a video before
2026-09-11 is an artifact**, and D-69 as written would have blocked EVERY video forever,
because the panel would have failed identically every time.

Fixed — the panel now judges `qa_gates.video_still(rendered)`, the reduction four of the
five gates already used. The sandbox was its fifth consumer and should have been from the
start.

**The lesson is not "the sandbox was broken".** It is that an aggregate score is a number
you can believe anything about, and a rejection with no reason attached is indistinguishable
from a rejection that means something. The page that surfaced the reasons found in one
render what a day of reading the score did not.

### Video: three attempts, no post, PAUSED by the operator

1. **Garbled cards.** A hand of `K 2 4 1 6 R` plus a mirrored queen passed all five gates.
   `garbled_text` read "lettering" as captions and logos; card ranks are text too. Fixed —
   the prompt now names cards, dice, signage, labels and screens, and says a rank
   disagreeing with its pips is garbled.
2. **Casino setting.** Correct cards, refused by the SAFETY gate for
   `gambling_positioning_violation`: hands dealing on green baize. The gate was right — the
   asset record forbids implying GRS is a casino — but it cost ~30 credits to discover a
   constraint written down all along. Fixed — the Art Director now receives the asset's own
   `must_never_imply` AND `may_lean_on`, plus an explicit note that the SETTING counts.
3. (Not attempted.) **Operator's call: leave video until the stills run smoothly.** Both
   fixes are unproven by a passing video. WINDOWS #62.

### What NOW stands between this and a routine week

- **The Story placement is unconfirmed** (above).
- **`SUPABASE_URL` / `SUPABASE_SERVICE_ROLE_KEY` are set in Vercel and the redirector
  works** — verified with a real 302 and one row in `link_clicks`. But the site is still on
  `media-agency-ops.vercel.app`, so the link is 74 characters against the old 78 and shows
  the AGENCY's ops domain in a gin rummy caption. A custom domain is an operator purchase.
- **"Play Now" is a lead-in, not anchor text.** Neither Meta caption surface renders a
  hyperlink with custom text. The one that does is an Instagram Story link sticker — now
  reachable since stories are in the catalogue, and not wired.
- **Clicks are not installs.** `link_clicks` counts clicks. The relationship to installs is
  an REQ-011 hypothesis the system must TEST. Do not report one as the other.
- **Duplicate `sandbox_verdicts` rows** on a resumed stage (WINDOWS #63). The Advisory page
  dedupes and says so; any other reader, including Phase 6's calibration, will double-count.
- **Three tripwire tests still red on main** from 2026-09-10 (`dashboard`/`sandbox` missing
  from the scanned-package lists), plus the six governance-key tests. Nine known-red in
  three unrelated groups.

### A pattern that cost four separate fixes today

Four times, a structural scan matched a file's own PROSE rather than its code: the
`@router.post` scan hit a docstring listing the verbs it does not use; the "qa_gates never
names the sandbox" scan hit a comment explaining a transport bound; the no-identifying-data
scan hit a migration comment explaining that IDFA is not collected; and the read-only verb
scan hit the same shape again.

Every one was fixed the same way — **scan the AST or strip the comments, never the raw
text** — and `learning/scorecards.py`'s REQ-007 scan had already solved it and said so.
A module has to be able to NAME the thing it refuses to do, or the only way to keep the
test green is to stop explaining.

---

## 2026-09-10, LATER THE SAME DAY — THE THREE BLOCKERS ARE CLEARED, AND THE FIRST POST IS NOW GATED ON ONE OPERATOR DECISION

Everything in this section was done after the section above was written. Read it in this order,
because the second item corrects the first.

### 1. The two critic objections are fixed in the CHARTER, and it worked on a live model

`agents/roster.py` gains two clauses, quoted into **both** `AUTHORING_ROLES` (`cmo` and `smm`) —
the SMM narrows the CMO's constraints at two more levels and inherits nothing from the CMO's system
prompt, so a clause carried by the CMO alone would leave the same defect reachable at the asset and
channel levels, which is where three of the four blocked strategies were written.

- **`_GOVERNED_NUMBERS_CHARTER`** — the observation count, the exploration floor and the maturation
  window are the system's and the operator's, not the strategy's. It names where each lives and
  **states no number itself**; `test_the_governed_numbers_clause_states_no_governed_number` asserts
  the clause contains no digit, because a fix for laundering a constant that quotes one is the same
  defect one layer down.
- **`_EXECUTABLE_CONSTRAINT_CHARTER`** — a constraint must name a mechanism and a moment (a gate
  before publish, or an audit of a trail after), and must not assert a human control it was not told
  exists.

**A schema refusal was the tempting alternative and is worse.** `StrategyOutput` failing raises
`AgentStageFailed`, which dead-letters the MONTHLY cascade — so a name-matching blocklist would
trade a reviewable draft for an outage, and could only ever match the spellings we thought of. The
critic is the real control; the clause is what keeps it from having to fire.

**Measured, not assumed.** The new portfolio strategy (`strategies.id=5`) carries no
`min_observations_for_strategy_change`, no `exploration_floor_pct`, and no maturation-window
literal. `reply_scope` now reads *"through the existing reply workflow"* and the channel level
narrows it to a query condition. **The Community Manager APPROVED.**

**A third laundering nobody had caught:** the first run also wrote `exploration_floor_pct: 0.2` into
every level while `config/invariants.yaml` holds **0.15**. No critic blocked it, because the
exploration floor is no critic's domain — which makes it the more instructive of the two: a shadow
copy of a governed number that no code reads and no reviewer owns stays invisible until a human
believes it. The clause covers it.

### 2. A PLAIN RE-RUN WOULD NOT HAVE FIXED `kind`. The handoff above was wrong about this

`run_calendar` **reuses a week that already exists** — its own docstring says so — and `kind` is
written inside `build_week_calendar`, which the reuse branch skips. `_next_week_start()` returns
Monday 2026-09-14 for every day of this week, so a re-run today planned the same week, found 4 + 3
intact items with matching `strategy.calendar_built` events, and would have reported `reused: true`
with all seven still `kind='video'`.

Cleared the week first, and **whole rather than partially** — `_week_already_planned` refuses a
torn week (`count != planned`) and returns 0 only on an empty one. 7 `content_items` and 7
`content_attributes` deleted, all `status='planned'`, backed up to JSON first, with a
`strategy.calendar_week_cleared` event recording why.

### 3. The re-run: `format_lanes` is proven against a live model

Run **1149**, `completed`. **17 model calls, $2.8600** — the same seventeen
`strategy.cascade.expected_model_calls` predicts. 4 strategies, 8 tactics, **4** planned items
(`posts_per_week` came back 3 Instagram + 1 Facebook, down from 4 + 3, because this run had **zero
research findings** and the CMO said so and set conservative constraints — which is the correct
behaviour, not a regression).

**The lane fix works end to end.** The SMM emitted `format_lanes` covering its `format` vocabulary
exactly on both channels, and the four items came out **mixed**:

| item | format | lane | topic cluster |
|---|---|---|---|
| 12 | `single_image` | image | feature_highlight |
| 13 | `carousel` | **image** | community_moment |
| 14 | `reel` | **video** | game_trivia |
| 15 | `single_image` | image | feature_highlight |

Before 22d14cb every one of those would have been `video`. Item 13 alone is a carousel that would
have gone to a video model.

### 4. The critics blocked again — on three DIFFERENT objections, and all three are good

`approved: false`, all four strategies stay `draft`. **Neither original objection recurred.**
Dissenting: `growth_analytics`, `art_director`, `video_producer`. Approving: `copywriter`,
`community_manager`.

- **Growth & Analytics** — REQ-011, not REQ-005 this time. The hypothesis sets `threshold=0.5` (a
  fixed absolute) while its `baseline_ref` defines success relative to the asset's own trailing
  distribution, and nothing says which governs pass/fail; and `predicted_direction: increase`
  contradicts a claim whose actual bar is "at or above… rather than letting it regress", where flat
  is a pass. *"As written the hypothesis cannot be scored unambiguously."*
- **Art Director** — REQ-010. The CMO wrote *"hold the generation task and flag it"*, and "hold" does
  not say whether it means graceful abort with state persistence or pause-and-wait, which in an
  unattended system is the difference between a refusal and a stall. And the flag has no routing:
  no destination, no channel, no handler action. *"In an unattended pipeline, an unrouted flag is
  lost."*
- **Video Producer** — an internal contradiction in one constraints object: `format_scope` forbids
  introducing any new format this cycle while `novelty_logging` presupposes format variations
  produced under exploration, and forbidding new formats starves REQ-012's exploration floor of its
  primary test vector for video.

**This is the governance layer working three times in a row, not a stuck cascade.** The pattern is
now clear enough to name: a CMO with no research findings writes cautious prose, and cautious prose
is where unexecutable constraints come from. **The next fix is upstream of the critics — the CMO
needs findings.** Do not relax the critiques.

### 5. The brief source is BUILT. `generation/art_direction.py`

The thing the section above called *"the one thing standing between this system and its first
generated post"*. Built to the design agreed with the operator: one bounded per-post Art Director
call, Haiku off the roster, `occasion_brief` + `scene_prompt` + `aspect_ratio` out.

- It goes through **`strategy.cascade.bounded_specialist_call`**, not a second call to
  `run_structured_call` — the reserve-then-reconcile ORDER is the control, and 04-VERIFICATION
  measured what a call site that re-derives it does (ledgered $0.0050 for a call refused at $0.10).
  One copy of that order, and this uses it.
- Same `schema` + `system_prompt` override seam `strategy/critique.py` uses, for the same reason:
  the roster charter tells the art_director to return a `TacticOutput`, and handing it that charter
  while caging it with `PostBrief` would instruct the model to produce an object the schema refuses.
- **It decides nothing the allocator already decided.** `format`, `topic_cluster`, `hook_type`,
  `cta_type`, `length_bucket` and `is_exploration` are INPUT. A brief source that re-picked them
  would be a second allocator with no floor, quietly outvoting the first.
- The tactic text is folded and delimiter-checked through the same `research.digest` functions the
  CMO prompt uses — it is one more hop down the same untrusted chain — and re-checked at the sink,
  because `ItemDirection` is a plain dataclass any caller can build by hand.
- No second copy of REQ-025's text-render deny-list. That choke point is
  `generation/briefs.py::build_generation_brief`, which refuses before any credit is spent, and an
  AST test proves nothing else builds that prompt.
- **It loads TWO tactics, and the second one is the point.** The calendar hangs every content item
  off the channel's COPYWRITER tactic — deliberately, with a refusal rather than a fallback, because
  `_calendar_tactic_id` exists to stop a post being filed against a specialist who never wrote a
  line of it. So `content_items.tactic_id` is *always* the copywriter's, and a brief source that
  followed only that foreign key would show the Art Director everybody's tactic except its own.
  Caught by dry-running the module against live item 12 before trusting it. The `art_director`
  tactic for the same channel strategy is pulled in the same round trip and emitted first.

**Wired at the COMPOSITION ROOT, not defaulted.** `STAGE_REGISTRY[STAGE_NAME]` is now a
`functools.partial(run_generation_stage, brief_for=art_directed_brief)`, and `brief_for` keeps its
`None` default on the stage itself — so the documented "no brief source, start nothing" path stays
reachable for every other caller, and the decision about where creative direction comes from lives
where such decisions belong. Both halves are asserted.

**A per-item refusal no longer takes the tick down.** `brief_for` was called outside any `try`, so
one undirectable item would have aborted the whole tick — and with `MAX_ITEMS_PER_TICK = 1` that is
worse than losing a batch: the item stays `planned`, the next tick claims the same item, and the
queue never advances by one row. `DirectionInputMissing`, `GenerationLaneUndecided` and
`CascadeFailed` are now caught per item and reported in a new `undirected` bucket.
`SpendCapExceeded` is deliberately NOT in that tuple — a cap is a fact about the asset, every
remaining item would trip it too, and it must end the tick.

**New status `STATUS_UNDIRECTED = "undirected"`,** a fourth spelling held to the same test as the
other three: the operator instruction is different. No gate ran, the vendor was never asked, and
generation did not fail because it never started. It is out of `GENERATION_INPUT_STATUSES`, which is
load-bearing rather than incidental at a per-tick limit of one.

### 6. THE ONE THING NOW GATING A FIRST GENERATED POST: no video model is decided

`LANE_JOB_TYPES` maps `image → nano_banana_pro` and **has no video entry**, so `job_type_for` refuses
a `reel` by name instead of rendering it as a still. Falling back to the image model would be the
tempting shape and is the worse one: a video item rendered as a still SUCCEEDS, spends credits, and
produces an artifact the calendar did not ask for — while looking like a working system.

`nano_banana_pro` is CLAUDE.md's stack decision, and the **job-type string is verified against the
live model list** (`hf model list --image`, 2026-09-10) rather than recalled — the same listing
shows `seedream_v4_5`, `seedream_v5_lite` and `seedream_v5_pro` all present at once, which is exactly
the drift deviation 5 warns not to pin from memory.

**Measured live the same day with `hf generate cost`, which is a dry run and spends nothing.** At
`higgsfield_credit_usd_rate: 0.033`:

| model | credits | ≈ USD | lane |
|---|---|---|---|
| `nano_banana_pro` | **2** | $0.066 | image — decided |
| `nano_banana` | 1 | $0.033 | image |
| `seedream_v5_lite` | 1 | $0.033 | image |
| `text2image_soul_v2` | 0.12 | $0.004 | image |
| `kling3_0_turbo` | **7.5** | $0.248 | video |
| `veo3_1_lite` | 8 | $0.264 | video |
| `kling3_0` | 8.75 | $0.289 | video |
| `kling2_6` | 10 | $0.330 | video |
| `seedance_2_0_mini` | 12.5 | $0.413 | video |

CLAUDE.md puts per-model Higgsfield credit cost on the **ask-first** list, so this is an operator
decision. Adding the chosen entry to `LANE_JOB_TYPES` is a one-line change; the refusal message
quotes this table so whoever hits it does not have to find this page.

**3 of the 4 planned items are on the image lane and can generate today. Item 14 (`reel`) cannot.**

### 7. Three more red tests on `main`, and they are NOT from today's brief-source work

Found while running the structural tripwires. Confirmed by reading what they name, not by guessing:

- `test_no_subprocess_call_inherits_the_parent_environment` — `dashboard/main.py:169` and
  `ops/health.py:846` launch children that inherit `os.environ`, which holds the Agent SDK's
  credentials (WR-06). **The dashboard one is from today's Tailscale fix (`3229b08`)**: it added a
  `subprocess.run([binary, "ip", "-4"])` and nothing updated the tripwire. Both are the same class
  — a signed OS utility with a fixed argv that reads no credential — so `ops.child_env.os_utility_env`
  is the env both should be built from.
- `test_every_package_that_launches_a_child_is_written_down` — `dashboard` is not in
  `ENV_SCANNED_PACKAGES`.
- `test_the_scanned_package_list_has_not_drifted` — `dashboard` and `sandbox` exist on disk and are
  neither scanned nor declared irrelevant. `sandbox/` arrived with the Phase 8 merge (`64d2e60`), so
  that half has been red since before 2026-09-08.

Left unfixed deliberately: the third one needs a decision about what `sandbox/` and `dashboard/` are
to that tripwire, and a decision recorded in a list is the whole point of that test. **No WINDOWS
ledger entry has been filed for these three — that is outstanding.** The six governance-key tests
from this morning are still red for their own separate reason, so `main` currently carries **nine**
known-red tests in three unrelated groups.

### ⚠ THE RUNNING SERVICE DOES NOT CARRY ANY OF THIS

Measured, not assumed, the same way the 2026-09-08 note did it. `MediaSystemOrchestrator` is
**Running, PID 2736, process created 2026-09-10 15:09:00** — before the charter fix, before the
brief source, before the per-item refusal. `generation_trigger_enabled` is **true**, so it is
ticking generation every 15 minutes against a `run_generation_stage` whose `brief_for` is still
`None`: it will keep completing with `started_none_because: "no_brief_source"` and starting nothing,
however many items the calendar has.

**One restart picks it up.** Per the 2026-09-01 warning further down this file: do not assume a
restart happened because a document said it was due — this one was checked, and it has not.

### What the numbers look like now

| | this morning | now |
|---|---|---|
| `pipeline_runs` | 1133 tracer + 1 strategy | + strategy run **1149** `completed` |
| `strategies` | 4 (all draft) | **8** (all draft) |
| `tactics` | 8 | **16** |
| `content_items` planned | 7, every one `kind='video'` | **4**, mixed: 3 image + 1 video |
| `cost_ledger` | 17 rows, $2.3748 | **34 rows, $5.2348** |
| brief source | none — `started_none_because: no_brief_source` | **built and wired** |

---

## 2026-09-08 — PHASE 6 IS BUILT, REVIEWED, AUDITED, VERIFIED, AND ITS FINDINGS ARE DISPOSITIONED

**Read this section and the four Phase-6 artifacts before touching the learning loop.** Everything
below is closed or explicitly named as open. Nothing is left implied.

### The one thing you must not do

**Do not flip `learning_trigger_enabled` before `db.migrate` has run 014 → 016, and do not
separate the two.** Production is at **013**. Six mitigations exist only in the suite's database —
the posteriors provenance columns, the playbook NOT NULLs and `evidence_source`,
`negative_signal_unmeasurable`, the `strategy_freezes` table (no table, no freeze), the posteriors
unique index, and the `posterior_folds` ledger. This is **fail-closed by crash**: every one of
those statements names a missing column, so against 013 the stage raises and dead-letters. But if
those bodies ever run against 013 with errors suppressed, four threats open at once and — per
migration 016's own comment — **the double-fold becomes undetectable afterwards**, because
`own_evidence`'s audit doubles on both sides.

### Where the phase actually stands

| artifact | verdict |
|---|---|
| `06-REVIEW.md` | 5 Criticals, all fixed; CR-01 fixed *better* than asked |
| `06-SECURITY.md` | **SECURED** — 23/24 closed, 1 below threshold. Was OPEN_THREATS until T-06-15's disposition on 2026-09-08 |
| `06-VERIFICATION.md` | **gaps_found**, dispositioned 2026-09-08. 2/7 criteria MET, 2 PARTIAL, 1 BLOCKED, 2 NOT MET |

**The verification's verdict has not been revised upward and should not be.** Five of its seven
shortfalls trace to one line in the phase contract — *"Depends on: enough accumulated real post
data for the windows to have closed"* — and that is still false. `pipeline_runs` holds **890 rows,
every one `pipeline_type='tracer'`**. No learning or strategy run has ever existed. Production holds
zero `post_scores` rows. This phase is evidence about **mechanism** and about nothing else, and
every artifact in it says so.

### T-06-15 — the disposition, and why neither offered option was taken

The security audit put a choice: *accepted risk with a named follow-on*, or *leave blocking*.
**Neither, as written.** A documentary accepted risk would have armed itself on the operator's next
obvious action — DV-8 already says the day someone writes the governance numbers is the day the
register goes live, and promotion refuses today only because every key is null. Nothing would have
stood between writing a threshold and a promotion decided on channel-wide evidence carrying a clean
audit trail.

The threat was never that the gate is bypassed. It is that the gate was **fed the wrong
population**: `_temporal_split` selected every scored post under the asset, and `evidence_for`
stamped `attribute="strategy", value="id:N"` — **a label, not a filter**. Evidence about a channel,
presented as evidence about a strategy. That is CLAUDE.md's laundering shape arriving through a
promotion gate.

**So the gate side was closed in code:**

- `_attribute_predicate` reads a `content_attributes` predicate off the challenger's own
  `constraints_json`, validates its keys against `strategy.correlation.CATEGORICAL_COLUMNS`, and
  **refuses by name when there is none.** No permissive default — "no predicate" and "every post on
  the channel" select the same rows, and those rows were the defect. A malformed predicate is
  refused too, naming the offending column, because being silently ignored is the dangerous
  direction.
- `_temporal_split` filters **the holdout** by it. The `attribute="strategy"` label now describes
  rows a filter actually chose.
- **The motivating side stays unfiltered on purpose.** It exists to be excluded — it is what
  REQ-023's "disjoint from the posts that motivated it" is disjoint *from* — and what motivated a
  challenger is the *incumbent's* performance. A broader exclusion set is the safer one.

**Consequence you need to expect: every challenger in production is refused today.** The Phase-5
cascade does not emit the key. That is the intended state — promotion is unreachable *by design*
rather than by accident — and it is in WINDOWS so nobody later mistakes it for a working promotion
path. The upstream half is now **Phase 6.1** in the roadmap.

**What no split can close, and the artifacts must not claim:** the held-out posts were made under
the **incumbent**. What the predicate selects is REQ-012 exploration-slot posts carrying the
challenger's attribute combination, published while the incumbent ran. The evidence is about the
**attributes**, not the strategy's execution. The honest reading of any promotion is *"these
attributes performed"*.

### The finding worth carrying forward, which is still open

**Criterion 2's negative result does not survive a change of noise model.** Same builder, same
volume, same governance values, `effect=0.0`, three noise regimes:

| regime | promoted |
|---|---|
| i.i.d. lognormal (what the fixture draws) | 0/6 |
| AR(1) φ=0.85 | 0/6 |
| zero-drift **random walk** | **2/6** |

Real platform metrics are autocorrelated. The standing regression proves the system does not learn
from nothing **only for the one noise shape it happens to draw**. Filed in WINDOWS, not fixed —
widening the battery turns a green regression red the day it lands, and that is a decision, not a
cleanup.

**And the composition it exposed is the thing to remember.** In both promoting seeds the
step-change detector *did* see the drift and classified it a `rise`. CR-03's fix — correct — means
a rise is reported rather than frozen. Under T-06-15 — also correctly described — an exogenous
platform lift and a challenger's success were the same observation. **The one control that noticed
was the one told not to act.** Two individually-right decisions composing into a hole neither the
review nor the audit could see, because each was looking at one of them. T-06-15's closure
**narrows** this materially: the holdout is attribute-filtered now, so a platform-wide lift no
longer arrives as a challenger's evidence. **Narrowed is not closed** — it wants a re-run against
the new gate before anyone calls it gone.

### What else was closed on 2026-09-08

**NF-1 (verification blocker).** `_require_holdout_is_a_minority` counted **all-time, all-kind**
scored posts while the ranks it guards come from a **trailing-90-day, same-kind** window. It
therefore reduced to `post_challenger <= pre_challenger` and was **silent on any channel with more
history behind the challenger than ahead of it** — which is every channel this system will have —
while the degenerate state it exists to catch arrives after ~90 days. It was quietest in exactly
the steady state its own docstring names. Now counted with the ranks' own predicates, per `kind`,
and the refusal names which kind.

**NF-3 (integrity).** Six requirements carried `[x]` against status rows saying *Partial*. Its own
header said six and its body listed **seven** — REQ-004 was over-listed; that row reads **Met**.
The six are REQ-005, 006, 019, 022, 023, 024 and all are now `[~]`. **The root cause was that
`[x]`/`[~]`/`[ ]` had no legend anywhere** — `[~]` had been used exactly once, explained inline
under REQ-020. A private convention is how six requirements came to read as complete to a milestone
audit. `.planning/REQUIREMENTS.md` now defines all three and states which side wins on
disagreement: **the table is right and the checkbox is the bug.**

**REQ-008's scope.** Its text now names **two** agent populations — the agents this system runs
(hook + options validator, two layers, in code) and **the build harness**, which had no rule at all
until a Phase-6 fix pass edited `config/invariants.yaml` and flagged it rather than doing it
silently. `.claude/settings.json` carries the deny rules, and `tests/test_invariants_guard.py` now
witnesses them, so the rule cannot be silently dropped and a rename cannot leave it protecting
nothing. Never a broken control — a headline sentence broader than the enforcement beneath it.

**WARN-2, and the correction mattered more than the fix.** `LEARNING_PIPELINE_MODULES` is derived
from disk now. But the docstring had claimed the scan checked *"the IMPORT GRAPH of every module
the pipeline reaches"*, and the true closure from `learning_stage.py` is **38 first-party modules**
— it reaches `orchestrator/agent_stage.py`, `agents/roster.py` and `research/tagging.py` through
the state-machine registry and the roster. **A transitive scan would go red for a true fact stated
wrongly: reachability through an import is not a call.** What is enforceable is that no module the
loop is *made of* reaches a model, directly or through another owned module. That the loop spends
nothing is a different claim with a different witness — `cost_ledger`.

### One red test on main, and it is not from this work

`tests/test_strategy_promotion.py::test_rollback_rate_reads_rollbacks_over_promotions` **fails
deterministically on merged `main`.** Reproduced from the unmodified shared checkout, so it is not
caused by the 2026-09-08 changes — and it **passed** in the 2026-09-07 verification (chunk `[r-z]`,
1057 passed), so it appeared between then and now.

`rollback_rate` returns `promotions=2, rollbacks=0`. The two `strategy.promoted` rows land inside
the window and the `strategy.rolled_back` row does not, although all three go through the same
`log_event`, on the same connection, microseconds apart. That asymmetry rules out the obvious
explanations, and each was checked rather than assumed:

- **not clock skew** — the promotions counted, and they are stamped by the same DB `now()`;
- **not a category-constant mismatch** — all three literals verified against `rollback_rate`'s
  `ANY` list;
- **not migrations 014–016** — they mention `events` only in comments.

`rollback_strategy`'s `log_event` sits inside `with conn.transaction():` after two `_swap` calls,
and T-06-19 makes a `rowcount != 1` raise **before** the log — so a silently-failed swap should
have surfaced as an exception, not an assertion failure. **It was left uninvestigated on purpose:**
it is REQ-023's rollback health metric, it is outside the two items this pass was asked for, and it
deserves its own debugging session rather than a guess appended to this one. Filed in WINDOWS.

### Still open, deliberately

1. **Every governance key is null and every one refuses.** `evidence_thresholds` `{}`,
   `playbook_rule_threshold`, `pooling_shrinkage_k`, `step_change_sensitivity`,
   `step_change_freeze_cycles`, plus `competitor_median_min_n` and `pairwise_correlation_ceiling`
   from earlier phases. The refusal inventory is executable and names the production symbol each
   one disables. **The day an operator writes those numbers is the day the whole register goes
   live.**
2. **`negative_signal_flag` has no source.** REQ-019 ships the **typed absence** with no proxy.
   The Meta Graph API route was proposed by Claude, approved by the operator on that advice, and
   **withdrawn on verification** — those four metric names survive only as an orphaned
   documentation subsection with no table entry. Instagram has no equivalent. Recorded in full on
   REQ-019's row; do not re-propose it without re-checking primary docs.
3. **NF-2.** At n=10 the only promoting outcome is 10/10; P(promote | coin-flip) = 0.098%. The
   negative leg exercises REQ-005's sufficiency half and never reaches REQ-006's support bar. Named
   rather than quietly widened.
4. **WARN-6** — the playbook is append-only *and* write-only. Nothing writes `validated`, so
   `is_a_rule_in_force` can never return `True`, and twelve monthly runs give twelve contradictory
   live rows per attribute-value. Combined with **DV-4**: the day this is wired, twelve
   contradictory hypotheses render into one prompt.
5. **WARN-7** — `SUCCESS_PERCENTILE = 0.5` is justified as the median of a percentile rank and is
   compared against the **winsorized composite**, whose median is not 0.5. The justification was
   transferred to a different quantity. This is the evidence discipline's own failure mode, inside
   the phase that enforces it.

### Next

`/gsd:plan-phase 7` — or **6.1**, if you want promotion reachable before the dashboard. 6.1 is the
smaller of the two and it is what stands between this system and a challenger that can actually be
adopted.

---

## 2026-09-06 — PHASE 5 IS BUILT, REVIEWED, AUDITED AND VERIFIED

**This section was written on 2026-09-08, backfilled.** Phase 5 was built and verified on
2026-09-06 and went two days with no HANDOFF entry at all — the file jumped straight from Phase 4
to Phase 6. Nothing below is new work; it is the record that was missing.

Five plans, all five with SUMMARYs. `05-RESEARCH.md`, `05-REVIEW.md` (deep, 26 files),
`05-SECURITY.md`, `05-VALIDATION.md`, `05-VERIFICATION.md` all present, plus `deferred-items.md`.

| artifact | verdict |
|---|---|
| `05-REVIEW.md` | deep review, 26 files |
| `05-SECURITY.md` | **SECURED** — 21 threats, 18 closed, `threats_open: 0`, ASVS L1 at depth 2 |
| `05-VERIFICATION.md` | **gaps_found** — 3/6 criteria MET, 1 PARTIAL, 1 BLOCKED, 1 NOT MET |

**All three shortfalls share one cause: an operator governance number left null.** This is not
defective code.

- **Criterion 1 (cycle → populated calendar) — PARTIAL.** The mechanism is proven end to end
  through the production state machine, but the calendar leg has **never executed on the
  production path**. Every cycle proof in the repo — the seeded cycle, 05-01's live tracer,
  05-05's degraded-live cycle — monkeypatches `resolve_exploration_floor` out, because
  `exploration_floor` is null and the real resolver raises `InvariantNotSet`.
  `orchestrator/stages/strategy_stage.py:934` is the first statement of `run_calendar`, so the
  stage cannot complete unattended. The production database holds **zero `strategies` rows, zero
  `strategy.*` events, zero `cost_ledger` rows** — the cascade has never run there.
- **Criterion 3 (exploration slots in the 15–25% band) — BLOCKED**, same null. And a second,
  separately measured problem: `EXPLORATION_FLOOR_BAND` validates the **floor**, not the resulting
  **share**. `math.ceil` pushes the share above the 25% ceiling at 6 of 21 legal weekly volumes at
  floor 0.20 (6 posts/week → 33.3%), and at 26 of 63 legal combinations overall. The phase
  discloses this rather than hiding it, but criterion 3's literal band is not what the code holds.
  **Needs an operator decision:** does the 25% ceiling bind the SHARE (which forces a minimum
  weekly volume) or only the floor?
- **Criterion 5 (pairwise attribute correlation below ceiling) — NOT MET**, three independent
  reasons: `pairwise_correlation_ceiling` is null so the "defined ceiling" is defined nowhere;
  `audit_calendar_correlation` has **zero production callers**, so nothing it measures reaches
  `pipeline_stages.output_json`; and `05-REVIEW` **WR-06 is unfixed** — `_load_window` still
  filters on `ci.asset_id` alone, pooling channels whose vocabularies are chosen independently.

**To unblock Phase 5:** write `exploration_floor` (0.15–0.25) and `pairwise_correlation_ceiling`
into `config/invariants.yaml`, then run one cycle with **no monkeypatch** against the production
database. Until then criteria 1, 3 and 5 cannot be re-verified.

**`deferred-items.md` logged a broken-ledger bug** — `WINDOWS.md` entry 32 carried an invalid
`kind` (`structural-gap`), which made *every* `windows append` fail, silently, since it was added.
**Fixed later, in Phase 6** (commit `4337699`, "I invented a kind value and broke the ledger
tooling"). The ledger reads clean today: 42 entries, 26 open, 16 fixed, 0 waived.

---

## 2026-09-05 — PHASE 4 IS BUILT. SIX PLANS, ALL SEALED. THREE THINGS ARE NOT CLOSED, ON PURPOSE.

All six plans carry SUMMARYs. **Suite 1,907 passing non-slow, 0 failing** (Phase 4 started at
1,432). Whole-phase cost: **$0.005**. The Creative Center path is LIVE and anonymous — no key, no
proxy, no browser.

### → OPERATOR ITEMS, and what each one actually unblocks

**Phase 4:**

1. **`competitor_median_min_n`** — ships `null`, refuses all outlier scoring. **A real weekly run
   today fails at `research_score`, by design.** This is the one item that blocks the weekly cycle
   rather than merely deferring a proof. RESEARCH suggested ~10; it was deliberately not defaulted,
   and `test_the_config_getter_is_still_unset` exists to stop the refusal tests going vacuous the
   day it is set.
2. **A residential proxy**, stored as `research_proxy_url`. Unblocks criterion 3's third clause,
   live scraping, the REQ-017 canary (which today cannot execute at all — `run_scrape` returns
   before it), and Google Trends. `ops/store_secret --list` already reports the machine incomplete,
   which is the true state.
3. **A YouTube Data API key**, stored as `youtube_api_key`. Activates the live path with zero code
   change.

**Still outstanding from Phase 3:** the brand kit
(`config/assets/brand/ginrummysuper/`: `fonts/headline.*`, `fonts/body.*`, `logo.png`,
`brand.yaml`), `higgsfield_credit_reserve_floor`, ratification of
`higgsfield_credit_usd_rate: 0.033`, and the per-asset-vs-portfolio cap framing. Those four gate the
two live posts that close ROADMAP criteria 1 and 5.

### The three Phase 4 items recorded as NOT met

- **Criterion 3 — PARTIAL, 2 of 3.** Browser-profile credential absence and process-env token
  absence are proven. Egress-IP divergence fails closed with the unmeasured value left `None`, not
  zero. **The live test skips; it does not pass.**
- **REQ-017 — not met.** The canary is built, closing one of 04-04's three gaps. Two stand: no
  selector has seen a live page, and **no frontier model has ever generated one** — the
  requirement's own opening sentence.
- **`competitor_median_min_n`** — see above.

### D-52 — a correction with teeth

`nodriver` is **AGPL-3.0**, verified two ways (PyPI metadata for 0.50.3 carries the full AGPL text;
GitHub's licence API returns `spdx_id: AGPL-3.0`). SPIKE-003 had asserted a contrast with "nodriver's
more permissive licensing" **without checking it**, and Phase 4's plan inherited that error — it
excluded zendriver *because* AGPL while presenting nodriver for approval in the same checkpoint. The
licence question was never a property of the alternative; it was already inside the decided stack.

**Operator accepted AGPL 2026-09-04; nodriver stays primary.** Consequence recorded: excluding
zendriver on licence grounds is no longer principled — if it stays out, that is redundancy or
maintenance, argued on its own terms.

### Findings that only running it could produce

- **The documented Creative Center endpoint is DEAD, and fails as HTTP 200** with
  `{"code":40101,"msg":"no permission"}` in the body. A client branching on `status_code` would have
  ingested an empty week forever without raising. The live surface was found by walking the trends
  page's own route manifest into its JS bundle. **The `[V]` no-login premise held** — the path
  changed, not the claim. 04-04 now classifies that shape as `in_band_refusal` and routes it to
  heal, expecting the heal to FAIL: no selector fixes "no permission", and a failing heal turns an
  unquestioned empty week into a dead letter plus a page.
- **The YouTube API key would have leaked on the HAPPY path.** `googleapiclient` logs the full URI
  at DEBUG on *every successful call*, so raising log level to debug an unrelated 3am failure would
  write the key into the log. Fixed structurally — header transport, `raise ... from None` — not by
  scrubbing a third party's logger names.
- **A credential leak was caught by mutation.** With only the worker launcher mutated to `env=None`,
  the child inherited live tokens from the pytest environment (`CLAUDE_CODE_MESSAGING_TOKEN`,
  `MEDIA_DB_SECRET_ENTRY`, eleven more). Defence in depth caught a real leak, not a hypothetical.
- **A URL-normalisation bug defeated the same-domain check.** "Doesn't start with `https://`" was
  read as "must be a handle", so `http://www.tiktok.com/@x` became a nested URL that *passed* the
  domain check, because the host genuinely was TikTok's. A convenience running before a refusal.
- **`uses_48h` ships NULL by design** (WINDOWS #31). `publishCnt` is a trailing-window total, so
  differencing gives arrivals−expiries; `popularityCurve` is a normalised index. There is no honest
  48h count on that surface. `velocity_ratio` is still correct because the ratio is scale-invariant.
  **Do not "fix" this** — filling the column satisfies wording and falsifies the row.
- **The anonymous Creative Center surface caps at 3 items** regardless of `limit`, measured both
  directions. `pagination.totalCount` is not a population count.
- **Camoufox's binary downloads and executes** (`--version`, exit 0 — more than `faster-whisper`
  managed). **Not verified:** that it renders a page, honours a proxy, or blocks a request. All
  gated on the unpurchased proxy.

### Mutation testing is now this project's highest-yield practice

**Ten weak or vacuous tests caught**, four of them in Phase 4, and the two most valuable were not
ordinary failures:

- **A mutation that SURVIVED** (04-05): making the XSSI-guard strip tolerant of a missing guard
  changed nothing — 22/22 green — because every guardless case died downstream for unrelated
  reasons. "The guard is required" was untested while looking thoroughly tested.
- **A self-initiated fourth mutation** (04-04) asked whether the grammar cage was load-bearing or
  merely redundant with `soupsieve`/`lxml`. It is load-bearing, now measured: six injection
  candidates compiled cleanly, and `extract()` actually RAN the injected candidate.
- And in 04-06, an ordering assertion that looked like an ordering test pinned nothing — the
  canary's fetch simply landed after the production one and the index comparison still held.

---

## 2026-09-03 (later) — PHASE 3 IS BUILT. FOUR OPERATOR ITEMS STAND BETWEEN IT AND DONE.

Five plans sealed with SUMMARYs; `03-06` is **PARTIAL** and carries a
`03-06-PROGRESS.md`, deliberately not a SUMMARY. **Suite 1,432 passing non-slow,
0 failing** (Phase 3 started at 892). Total spend across the whole phase: **0.75
credits (~$0.025)** — 0.36 tracer, 0.24 live hazard renders, 0.15 one TTS line.
Zero video credits: every clip was synthesized locally.

### → THE FOUR THINGS ONLY THE OPERATOR CAN DO

**1. Deliver the brand kit.** This is the only *build* blocker. The list is
generated by the code, not guessed — `load_brand_kit('ginrummysuper')` raises
`BrandKitIncomplete` naming exactly:

```
config/assets/brand/ginrummysuper/
  fonts/headline.otf   (or .ttf)
  fonts/body.otf       (or .ttf)
  logo.png
  brand.yaml           (the palette)
```

Nothing was faked, downloaded or substituted past it. That refusal is the
control 03-04 built on purpose: a loader that SUCCEEDS with a default typeface
publishes off-brand output that only a human with a style guide would catch, by
which point it is live.

**2. Set `higgsfield_credit_reserve_floor`** (currently `null` in
`config/invariants.yaml`, fail-closed). This is the balance below which no
generation stage launches — the headroom reserved for hand use in Studio. It is
not an engineering number, so none was invented. Until it is set, every
generation stage launch refuses; that blocks nothing today because the trigger
ships disabled, and it forces the decision at the moment it first matters.

**3. Ratify or amend `higgsfield_credit_usd_rate: 0.033`** — recorded UNRATIFIED
as a conservative bound, with raw credits preserved in
`generation_jobs.request_json` so all history can be recomputed at a corrected
rate.

**4. Per-asset €500/mo cap vs a portfolio guard.** Probably one decision with
(2): the €500 framing is per-asset, but Higgsfield meters ONE pool that is not
divided by asset. Both framings are written into `invariants.yaml`.

Then Task 3 publishes two real posts — one image, one assembled video — through
Telegram approval, and ROADMAP criteria 1 and 5 close live.

### The REQ-009 gap that got closed, and why it existed

The operator confirmed the ~219 credits missing on 2026-09-03 were his own manual
Studio generation. **The pool is shared, and `cost_ledger` only ever sees calls
this system makes.** A guard summing its own ledger against a cap therefore
authorises a stage against an already-drained pool: REQ-009's graceful refusal
never fires, and the run dies mid-cycle on a hard vendor error instead — the
ungraceful version of exactly what the cap exists to prevent. One ordinary day of
hand use moved ~19% of the monthly allowance.

`db/spend_guard.py::check_credit_floor()` now reconciles against the LIVE vendor
balance before a stage launches, refusing three distinguishable ways (floor
unset / balance unreadable / balance at-or-below floor), each a subclass of
`SpendCapExceeded` so the existing resume handler pages without being touched.
**An unreadable balance REFUSES**, and `refusal.balance` stays `None` rather than
zero — a zero reads as a measurement, and this is the absence of one.

### What is deliberately still Partial

**REQ-018.** Three executors in a row declined to mark it complete, each for a
narrower reason than the last. The current one: the four non-spec gates run on
video but judge **ONE FRAME**. A cut clean at 0:01 with luck iconography at 0:12
passes the safety gate. Multi-frame sampling multiplies model calls by the sample
count, which is an operator cost decision. REQ-026 is Complete.

### Findings worth carrying out of this phase

- **`faster-whisper` installs clean on Python 3.14 and then SEGFAULTS** (exit
  139, ctranslate2 4.8.2, reproduced outside pytest). Removed rather than
  guarded, because **a segfault is not an exception** — the advertised
  `try/except` fallback would have been false for the only failure this machine
  produces. Same shape as SPIKE-003's `nodriver`. Seam kept behind
  `transcriber=`; pin commented with the measurement.
- **The submit envelope is a bare JSON array `["<uuid>"]`, not a dict.** RESEARCH
  modelled it as a dict, so `payload["id"]` would have raised `TypeError` on the
  first live call. Caught only because the plan forced real envelopes to disk.
- **`\bstake\b` does not match "stakes"** — the plan's literal word-boundary spec
  passed all seven bet/better and stake/mistake tests while silently weakening
  the control the trap existed to close. Only a mutation caught it.
- **Two ffmpeg escaping schemes, both wrong.** A filtergraph is unescaped at two
  levels and the layer count is invisible from the call site. The fix removed the
  escaping surface rather than guessing a third scheme.
- **Six vacuous tests caught by mutation this phase**, three of them by executors
  catching themselves — including a zip-slip test that stayed green because a
  good archive member overwrote the malicious one.

---

## 2026-09-03 — PHASE 3 IS PLANNED AND VERIFIED. ONE 2-MINUTE OPERATOR ACTION BLOCKS EXECUTION.

**Six plans, four waves, verdict PASS** after one revision cycle. Artifacts:
`03-RESEARCH.md`, `03-01`…`03-06-PLAN.md`, `03-VALIDATION.md`, `03-TOOLING-PROBE.md`.

### → WHAT IS NEEDED FROM THE OPERATOR

**1. Package-legitimacy sign-off — this is the only thing blocking execution.**
`03-01` Task 1 is a `blocking-human` checkpoint and is **deliberately not
auto-approvable**. RESEARCH's audit flagged four PyPI packages `[SUS]`; for three
the flag is a tooling artifact (the downloads source was unreachable), but
`c2pa-python` performs REQ-002's compliance-critical write, so a human eyes the
registry page before it is installed. Two minutes, one line each:

- Pillow 12.3.0 — pypi.org/project/Pillow — python-pillow
- imagehash 4.3.2 — pypi.org/project/ImageHash — JohannesBuchner/imagehash
- c2pa-python 0.37.8 — pypi.org/project/c2pa-python — **contentauth/c2pa-python** (official CAI)
- faster-whisper 1.2.1 — pypi.org/project/faster-whisper — SYSTRAN/faster-whisper

Reply "approved", or name the one that looks wrong.

Corroborating evidence exists but **does not substitute for the sign-off**: this
session pulled c2pa-python 0.37.8 from PyPI into a throwaway directory, and it is
a prebuilt `py3-none-win_amd64` wheel carrying Rust SDK 0.90.15, imports on
3.14.3, and signs and verifies correctly. That is a check that the artifact works,
not a check that the artifact is the one the CAI publishes. Self-approving a
supply-chain control on the strength of having tested the binary is precisely the
move the control exists to prevent.

**2. Brand asset files — blocks only `03-06` Task 2, at the very end.** Logo
lockups, palette definition, licensed font files, into
`config/assets/brand/ginrummysuper/`. Everything through Wave 3 runs without them.

**3. ffmpeg is NOT an operator blocker — correcting an earlier note.** `03-05`
acquires the static build automatically into
`C:\ProgramData\media-system\ffmpeg\bin`. It was listed as needing the operator in
an earlier draft; that was wrong.

### What the plan check caught, because it matters more than the plans

The first draft came back **4 blockers, 3 warnings**, and two blockers were the
same shape — *prose standing in for enforcement*:

- **The credential crash battery tolerated the failure it exists to catch.**
  `call_with_credential_watch` had no `try/finally`, so a nonzero `hf.exe` exit
  skipped the after-snapshot entirely and rotation detection silently did not run.
  The two failure modes are **correlated**: a crash in the rotation window is the
  case most likely to *also* exit nonzero. And the test said "pin whichever 03-01
  built", so it passed either way. A test that passes whichever way the code went
  is not a test.
- **The fake-grounding guarantee was WINDOWS #4 wearing a new hat** — hand-copy
  discipline plus a substring check a bare comment satisfies. Now a structural
  test loads the tracer's captured fixture and fails on any fake-emitted key
  absent from the observed payload, PLACEHOLDER exceptions enumerated in the test.
- **Criterion 5 was never wired into the pipeline** and its live proof rode "the
  first production video post" — outside this phase. **Wired, not descoped:**
  descoping a roadmap criterion is an operator decision (that is what D-48 was)
  and nobody here holds it. This also closed criterion 3's *encoding* half, which
  had only ever been tested through Pillow.

### C2PA is measured, not assumed — `03-TOOLING-PROBE.md`

Run against the real library before execution, because signing is the classic
step that reads fine in a plan and then burns a day:

- **A lone self-signed cert is REJECTED** ("the certificate is invalid", which
  reads like a bad key and is not). It needs a root-CA-plus-leaf chain,
  concatenated **leaf first**. And `ta_url` must be `None` — `b""` is an *invalid*
  timestamp authority, not an absent one, and the error does not name the field.
- **The correct source type is `compositeWithTrainedAlgorithmicMedia`**, not the
  plain AI value: our images are generated and *then* composited, which REQ-025
  requires.
- **C2PA-last-write is now demonstrated.** A Pillow re-encode does not degrade the
  manifest or warn — it is gone (`ManifestNotFound`). The ordering is load-bearing,
  and the regression test cannot pass vacuously.
- **Keep `[M]`:** a self-signed manifest reading "Valid" means the signature
  verifies against its own chain, **not** that a platform will show an AI label.
  D-49's caption route remains the actual disclosure control.

### Two known gaps, recorded rather than carried silently

- **The video lane's judgment gates are never exercised against a live model.**
  `03-05` passes the five gates with a stub classifier; `03-03`'s live hazard
  proofs are image-only. Not a criterion-2 violation, so not a blocker — logged in
  `03-VALIDATION.md`'s manual-only table for `/gsd:verify-work 3`.
- **An evidence-discipline lesson that recurred.** "Single-use rotating" was
  written up as `[V]` when only *rotation* was measured. SPIKE-002 caught the
  identical over-claim on TikTok in August and this file records it. It happened
  again on a second provider. The conclusion is not "be more careful" — it is that
  the `[V]`/`[M]` boundary needs checking **at the moment a measurement is written
  up**, while the gap between observed and concluded is still visible. A day later
  it reads as settled fact.

### Also this session

The suite could not run from a worktree at all — two tests spawned subprocesses
via a hardcoded `<repo>/.venv`, which a worktree does not have. Fixed once in
`conftest.py` rather than at the call site (two of four sites already had the
fallback). **892 passing.**

---

## 2026-09-02 — READ THIS BEFORE `/gsd:plan-phase 3`

**SPIKE-001 is CONFIRMED, so Phase 3 is ungated on cost.** The brief's Plus-tier
floor holds (€47/mo annual, 1,200 credits; the operator is on **Ultra**). Credit
costs turned out to be PUBLISHED rather than needing measurement — the pricing
page serves `WebFetch` a JS shell but renders in a browser, which is why desk
research stalled and a browser settled it in one pass.

**~~ONE QUESTION STANDS BETWEEN HERE AND PLANNING PHASE 3~~ — ANSWERED 2026-09-02
23:44.** It was REQ-015 in new clothes: Higgsfield's credential is a 24-hour
access token plus a refresh token in a plaintext file the CLI rewrites in place.
Access was already solved (a SYSTEM-run canary read AND parsed it; the ACL grants
SYSTEM FullControl, so it is user-scoped by LOCATION not encryption — a path
problem, not architecture). The open half was whether the refresh rotates.

**It rotates.** `[V]` A read-only command triggered a real refresh and both
fingerprints changed against the baseline (`369c30627435 → c63a8b3d20a3`,
`cfef2fadfb82 → 9d60fe070a7a`). No browser bounce — the worst case for unattended
operation did not happen. **Phase 3 must put that file behind the write-ahead
marker pattern in `connectors/tiktok_oauth.py`**, and the plans now do.

Two corrections worth carrying, both of which cost a cycle:

- **`higgsfield account` is a command GROUP, not a leaf.** It prints help and
  never authenticates, which is why the first probe left the file untouched and
  briefly looked like a finding about refresh behaviour. **`workspace list` is the
  verb that actually exercises auth** — use it for any future credential probe.
- **"Single-use" was over-claimed, and this project had already made that exact
  mistake once.** What was measured is that both fingerprints changed: rotation.
  Whether the predecessor is INVALIDATED (true single-use) was not measured and
  stays `[M]`. SPIKE-002 caught the identical over-claim on TikTok — see item 1
  near the end of this file — and it recurred here on a second provider, which is
  a decent argument that the `[V]`/`[M]` boundary needs checking at the moment a
  measurement is written up, not later. Nothing downstream changes: single-use or
  merely-rotating, a crash still leaves a file we cannot trust, and both demand
  the same control.

**Two decisions reshaped the phase before it starts:**

- **D-49 — Facebook publishes again.** Disclosure lives in the CAPTION, enforced
  at both REQ-002 points. WINDOWS #17 closed. This unblocked the LARGEST channel:
  35K followers against Instagram's 1,885.
- **D-50 — every post carries NEWLY GENERATED media.** Miro assets are a style
  basis only, never republished. So the generator is the ONLY source of
  publishable media for every pillar — Phase 3 is on the critical path for the
  whole content plan, not an efficiency layer over a library.

**Carry into planning, because all three are cheap now and expensive later:**

1. **The QA gate must read IMAGES, not just captions.** St Patrick's iconography
   IS the banned luck framing while its copy passes every text filter;
   Grandparents Day's natural image is a grandchild, which the 18+ rule forbids
   and a naive prompt WILL produce. After D-50, every image comes from a prompt
   somebody writes.
2. **The blocked-term filter is substring-based**, so `bet` trips "better" and
   `stake` trips "mistake". It needs word-boundary matching before it gates
   anything at volume, or somebody in a hurry will weaken the list instead.
3. **Per-post Singular attribution.** The north-star metric is
   installs-attributed-to-social and the link already exists in production — but
   as ONE link in a page bio, which attributes to the channel, not the post.
   Stage 6 cannot tell which content works without per-post links, and adding
   them at publish time is far easier than retrofitting.

**Phase 4 note:** `nodriver` — the decided scraper — **does not import on Python
3.14** (raw 0xB1 byte, upstream issue #2293, open since February). Patchable in
one line, but do not plan around it working out of the box. SPIKE-003's desk half
is done and found its own premise wrong: the "90% benchmark" is a SUCCESS rate,
and our two targets were its easy cases.

**Still operator-blocked:** TikTok brand account (Phase 2.1), logo/palette/type
files, and the live measurement halves of both spikes.

---

## ~~⚠ READ FIRST — the fixes are not in the running build~~ — RESOLVED 2026-08-31 22:19

**Merged and restarted. The running orchestrator IS on the reviewed build.**

`main` fast-forwarded `56d916e..8b09ef2` (5 commits, 17 files, no merge commit
and no conflict — `main` was a strict ancestor). The operator then restarted the
service, and it was checked the way this file insists on rather than by trusting
that the restart was ordered:

```
merge commit 8b09ef2   2026-08-31 22:04:57 +0200
Scheduler started      2026-08-31 22:19:22      <- LATER, so it is the new build
jobs registered        trigger:tracer, job:reaper, job:backup, job:health, job:metrics
```

Start-time against commit-time is the only pair that settles it. `Status:
Running` does not: the service was `Running` for 43 hours on the pre-fix build in
the 2026-08-27 incident, which is why the check is written this way.

`ops/install_service.ps1` also changed in this merge, but a plain
`Restart-Service` does not re-read it — it relaunches the existing NSSM service
definition. The script's changes (the `try`/`finally` restore, the deleted dead
function) apply the next time `-VerifyOnly` or a full install is run. No
reinstall was needed and none was done.

**Still true, and still worth knowing:** there is **no git remote**. Nothing is
backed up anywhere but this machine, so `main` on this disk is the only copy of
the whole project. A worktree is also disposable — anything committed only inside
`.claude/worktrees/` dies with it. Merge before you finish, every time.

One loose end noticed during the merge and deliberately not fixed: in the main
checkout `.claude/worktrees/` is **untracked rather than ignored**, so a
`git add -A` there would try to stage entire worktree copies (including a `.venv`
if one is ever junctioned in). Adding it to `.gitignore` closes that off.

**Running the suite from the worktree needs a venv first** — it has none, so two
subprocess tests fail with `FileNotFoundError` on `.venv\Scripts\python.exe`:

```
cmd /c mklink /J .venv C:\Users\dangh\Projects\media\.venv
```

Remove it again with `cmd /c rmdir .venv` when done. Do **not** leave it: a
recursive delete of the worktree that follows the junction would take the real
venv with it.

## 2026-08-31 session (later) — the second code review, and its two wrong remedies

`/gsd:code-review 2` at **deep** depth over **49 files**: 0 Critical, 5 Warning,
2 Info. All seven are now fixed. The reviewer also re-checked all 19 findings
from the 2026-08-28 review by tracing each to its regression test rather than
trusting the SUMMARY — all genuinely fixed. Suite **887 passing**, up from 871.

**Two scoping notes worth keeping**, because both nearly cost coverage:

1. **The SUMMARY frontmatter was missing 11 changed files** the git diff
   surfaced — `install_service.ps1`, `verify_service_secret.py`,
   `publish_recover.py`, `db/client.py` and four test files among them. That is
   *exactly* the 2026-08-31 safety-critical set the review existed to cover.
   Without the diff cross-check they would have been silently skipped. Do not
   trust SUMMARY `key_files` as the review scope on its own.
2. **The prior review ran at `deep`; config says `standard`.** Following config
   would have quietly reduced rigour on a scope that had *grown*. 49 files is
   under the resolver's 50-file downgrade threshold, so `deep` held. The old
   report is preserved at `02-REVIEW-2026-08-28.md` because this file cites its
   findings by ID and the reviewer overwrites `02-REVIEW.md`.

### The thing to take from this session: a review's remedy is a claim, not an instruction

**Two of the seven findings recommended a fix that would have made things
worse.** Both were caught by checking the surrounding code before applying them.

- **WR-09** said the orchestrator's extra post-id candidates were unreachable
  dead code and proposed aligning the two lists — i.e. deleting them. They are
  unreachable **only on the Zernio path**, because the client raises
  `PublishResponseUnrecognised` first. `fakes/fake_tiktok` returns
  `data.publish_id`, a shape **only** the orchestrator's list ever handled.
  Narrowing would have broken TikTok publishing. The collapse uses the **union**.
- **IN-10** said to import `publish.upload.BUCKET` into `ops/health` instead of
  restating the literal. That would have **broken the check it was tidying**:
  `_asset_bucket` imports `publish.upload` inside a `try` precisely because it
  may be unimportable, and the first finding it can emit — "Asset storage is
  unimportable" — reports itself under `BUCKET_SUBJECT`. Binding the two makes
  `ops.health` itself unimportable in exactly that case, turning a reported
  finding into an ImportError that takes down the whole sweep and loses the other
  four checks. The duplication is load-bearing; the drift test shipped instead.

Both corrections are recorded in `02-REVIEW.md` next to the findings. The
reviewer was right about *what was wrong* in both cases and wrong about *what to
do*, which is the useful distinction: findings are evidence, remedies are
hypotheses.

### WINDOWS #21 is closed — and the deferral reasoning was wrong

The two post-id extractors are now one derivation:
`connectors.ports.extract_post_id` + `POST_ID_PATHS`. Both call sites delegate,
and `zernio_client.PUBLISH_POST_ID_PATHS` **aliases** the shared tuple rather
than copying it (asserted with `is`).

The entry said this was deferred because it needed a port contract change —
`PublisherPort.publish`'s return shape is load-bearing for the fakes and every
crash test, and the orchestrator must stay adapter-agnostic (D-10). **No contract
change was needed.** `connectors/ports` is the module `publish/orchestrator`
already imports; putting the derivation there satisfies both constraints at once.
The deferral was wrong about the cost, not the goal — worth remembering the next
time something is deferred as "needs a bigger change".

The agreement test had also missed two real gaps, which is the argument against
parity tests over hand-kept lists: the lists were not symmetric, and they
disagreed on **absence** — one accepted a value on `is not None and != ""`, the
other on plain truthiness, so an id of integer `0` was accepted by one and
rejected by the other. That is the same success-recorded-as-failed outcome the
whole fix exists to close, on a value no test named. Zernio's ids are ObjectId
strings so it could not fire today; D-29 keeps the adapter swappable, so it is
pinned rather than left to luck.

### The other four fixes

- **WR-10** — the `-VerifyOnly` canary now runs in `try`/`finally`. `Invoke-Nssm`
  calls `Fail` (which exits) and demand-start is applied *before* the restore, so
  any nssm hiccup in between left the orchestrator demand-start **and** pointed
  at the one-shot canary: startable by hand, dead after a reboot, behind a red
  error an operator reasonably reads as "nothing happened". The `finally`
  restores the whole production definition, not just the start type, and uses
  bare `& $script:Nssm` so one failed step cannot abort the rest. That PowerShell
  runs `finally` on `exit` was **verified directly**, not assumed.
- **WR-11** — `_migrated_database` now refuses to run if `db.client`'s pool was
  already constructed. The G-02-1 isolation guard compares secret entries, not
  the live pool, so an import-time `get_pool()` during collection would pin
  production and every later TRUNCATE would hit it silently. The precondition was
  held by convention across the whole tree and by no code anywhere.
- **WR-12 / IN-09** — `Test-ServiceLogonRight` deleted. Dead since `ObjectName`
  became LocalSystem, which has no logon right to verify.
- **WR-13** — the OAuth `state` nonce is no longer written to the secret store.
  It had no reader anywhere, accumulated one stale entry per `authorize` run, and
  read like a persisted CSRF control while the real check compared an in-process
  variable. The two-process flow it appeared to protect never worked anyway:
  passing `--code` regenerates `state` before comparing.

**Every new guarantee was mutation-verified**, per this file's own standing
lesson — and the mutations earned their keep three times. One "obvious" test was
green against broken code because `tuple()` of a tuple returns the *same object*,
so the mutation was a no-op. A second test failed against *correct* code because
it matched the word `Start SERVICE_DEMAND_START` in the comment explaining the
fix, hundreds of characters before the statement it described — the same
"substring search over a region you did not delimit" trap the neighbouring test
already warns about, walked into anyway. Strip comments before asserting on
script structure.

## 2026-08-31 session — the live publish, and the six defects it exposed

**Read this section before touching the publish path.** Six defects, three of
them REQ-violating in production, and **not one was catchable by the 838 tests
that were green when the session started.**

1. **The publish envelope was wrong in almost every key** (`WINDOWS #18`), and
   `isAiGenerated` sat under a `settings` key the API ignores. It would have been
   silently dropped — the post published **unlabelled** while
   `publications.ai_disclosed` recorded `True`. A REQ-002 violation the forensic
   log calls compliant. **Found by a read-only pre-flight, before publishing.**
   If you take one habit from this session: pre-flight the irreversible.
2. **A post meant for Instagram resolved to the FACEBOOK channel.**
   `_resolve_channels` keyed a dict on handle alone and the brand uses one @name
   on both. Caught only because Facebook was refused-closed; with a disclosure
   probe recorded it would have published to the wrong platform and reported
   success. Ambiguous handles are now refused, with `platform:handle` to qualify.
3. **The D-34 asset bucket did not exist** and `ops.health` said "Healthy: no
   findings" that morning. It failed at upload *after* the operator had approved
   on their phone (`WINDOWS #19`, now checked — exists AND public).
4. **A successful publish was recorded as FAILED.** Two post-id extractors with
   different vocabularies over one payload; the client found the id, the
   orchestrator did not. The record and the world disagreed — the direction
   REQ-001 exists to prevent. Reconciled via `ops/publish_recover` with evidence.
   `WINDOWS #21`: they are guarded by an agreement test, not yet collapsed.
5. **The test suite STOPPED the production service.** A test executes the real
   installer, relying on an elevation guard that does not exist in an admin
   shell. It left the service Stopped and on Manual start. Now skipped when
   elevated.
6. **`-VerifyOnly` silently broke reboot survival, and always had.** The canary
   sets demand-start; only the full-install path restored auto-start, which
   `-VerifyOnly` exits before reaching. The service still existed and still
   started by hand — it just would not come back from a Windows Update reboot,
   with no error anywhere.

Plus a seventh, found while fixing the sixth: **`context_report` called an
interactive terminal a service context** whenever `SESSIONNAME` was absent (it is,
in some elevated shells). That is the one lie its own docstring says would
"defeat the whole exercise" — an operator reads a canary claiming the SERVICE
reached the secret, on a run that never left their shell. Service context is now
established positively (session 0, the installer flag, LocalSystem), and
`is_local_system` no longer compares against the literal `"%COMPUTERNAME%$"`,
which could never match anything.

**G-02-1 is closed, and it had become dangerous.** The suite now runs against its
own Supabase project. `clean_b5_tables` TRUNCATEs `publications` — REQ-001's
anti-double-post ledger — and once a real post existed, a `pytest` run would have
erased the only record saying it had already gone out. Proven by capturing
production row counts, running the full suite, and re-reading them: identical,
published post id intact.

**Facebook is structurally unpublishable through Zernio** (`WINDOWS #17`). Open
Question 2 resolved NEGATIVE: no AI-disclosure field in the docs, the dashboard,
or the full OpenAPI spec, while a control check finds Instagram's `isAiGenerated`
documented with its own section. Under REQ-002 that is not "awaiting a probe" —
it is awaiting a provider capability. Do not record a probe to unblock it.

**Operator setup completed this session:** Zernio account + API key, Instagram
and Facebook connected, `supabase_url`, the asset bucket, and a separate Supabase
project for the suite (`supabase_db_url_test`).

## 2026-08-28 session — the UAT

Tests 1-8 driven interactively with the operator. Detail in `02-UAT.md`; the
four things worth carrying:

1. **Test 1 confirmed the service restart** that the 2026-08-27 note was still
   waiting on — new `Scheduler started` at 16:38:34, all five jobs registered.
   That outstanding item is closed.
2. **G-02-1 (MAJOR, open).** The suite and the RUNNING orchestrator share one
   Supabase project. `conftest.py` TRUNCATEs `pipeline_stages` while the live
   tracer is mid-stage — it produced a real `LookupError` and a reaper
   `PoolTimeout` during test 1. **Do not run pytest while
   MediaSystemOrchestrator is Running** until the orchestrator takes the same
   advisory lock, or the suite refuses to run against a live service, or the
   suite gets its own project. This also revises an earlier call: a one-off
   crash-test failure recorded as a "transient Supabase connection drop" is
   better explained by this contention. It was not a network blip.
3. **Two judgments changed the documents instead of rubber-stamping them.**
   Test 5: COVERAGE note [3]'s recorded absence claimed Zernio documents *no*
   read surface keyed on a caller-supplied reference — an API-wide claim resting
   on six doc pages, with no API index ever fetched. Narrowed to what was
   actually checked, and WINDOWS #16 now carries a ten-minute post-list-endpoint
   lookup to 02-07: such an endpoint would permit a REAL recovery probe
   (enumerate recent posts, match on caption or idempotency token), an
   alternative the note never considered. Test 7: REQ-016's D-45 amendment was
   judged honest — the proactive backoff really is implemented — and had its
   delegation named: Meta rate-limit compliance is now Zernio's, and
   unverifiable from our side.
4. **G-02-2 (minor, open).** `connectors/tiktok_oauth.py --help` promises "no
   verb ever prints a token value". True at HEAD — every print/log site touching
   a token routes through `_fingerprint()` — but **no test guards it**, so an
   added `print(access_token)` would leave the suite green while the CLI kept
   promising the opposite. Closable with capsys per verb.

## 2026-08-28 session — the code review and its fixes

`02-REVIEW.md` holds all 19 findings and records which are resolved. The three
Criticals were each a live defect, not a style note:

- **CR-01** — the approval loop broke on the first empty Telegram long-poll, so
  `max_polls=10` gave the operator ~30 seconds, not ten polls. Past that their
  Approve tap hit a process that had already raised `NotApproved`, leaving a
  permanently pending `approvals` row and an orphaned draft item. No test caught
  it because the fake queued the button-press *inside* `request_approval` — a
  fake faster than any human.
- **CR-02** — passing both `media_items=` and `mediaItems=` to
  `build_facebook_post_info` validated the first and published the second. A
  Facebook link post came out of REQ-029's sole enforcement point. Latent (no
  caller passes both today), but `**overrides` is the seam Phase 3's generator
  will use.
- **CR-03** — `clean_capability_probes` held the operator's only copy of every
  probe row in process memory between its DELETE and its `finally`.

**The most useful thing in this session was a near-miss, not a fix.** CR-03's
first regression test PASSED against the unguarded code — it raised on the
DELETE and never reached the guard it claimed to protect. Only the mutation run
caught it. If you take one habit from this session: run the mutation, always,
even when the test looks obviously correct.

**One flake seen once, then not reproduced.** A full-suite run had
`test_crash_after_marker_before_platform_call_retries_cleanly` fail and a
teardown ERROR with `discarding closed connection`; the immediate re-run was 822
green and the test passes in isolation. Reads like a transient Supabase
connection drop, i.e. the same neighbourhood as the pool-staleness defect
already fixed once. Not chased. If it recurs, it is real.

> **Revised 2026-08-28 by G-02-1.** It recurred, and it is real — but it was not
> a network blip. The suite competes with the RUNNING orchestrator for one
> Supabase project and one connection budget; test 1's run produced the same
> `PoolTimeout` shape from the reaper. Contention with the live service is the
> better explanation. Do not read the paragraph above as a resolved question.

**Two Warning fixes were narrowed from what the review proposed**, with the
reasoning at each site: WR-08's guard treats an absent `draft` as False (TikTok's
silence means publish; its silence on `privacy_level` means the platform
chooses), and WR-07 records the operator's observation rather than calling
`publish_item(..., attempts=None)`, because with no production probe there is
nothing for that path to ask.

**New operator command:** `python -m ops.publish_recover --list` shows stuck
publish markers and prints the exact command to resolve each one. It is now
named in the `NeedsOperator` message, the `publish.needs_operator` event and the
health page — previously all three said "an operator must resolve it" and named
no verb.

**D-ITEM-01 is already fixed** and can come off STATE.md's blocker list: the
`pg_advisory_lock` is at `tests/conftest.py:157-186`.

---

## ONE THING TO DO — operator-only, and it is no longer urgent

~~2. A Zernio account~~ **DONE 2026-08-31.** Account created, API key stored,
Instagram and Facebook connected, and 02-07's live publish completed. The phase
goal is met.

1. **A TikTok developer app** (client key + secret, redirect URI
   `https://media-agency-ops.vercel.app/callback`) → unblocks **02-06**, the live
   refresh-token rotation proof (REQ-015 / ROADMAP criterion 4). Walkthrough:
   `.planning/spikes/002-tiktok-round-trip/CHECKLIST-human-steps.md`.

**D-46 took this off the critical path.** Phase 2 is complete *for Instagram*,
and that qualifier must travel with any claim that Phase 2 is done — criterion 1
is met for one platform of three. A TikTok BRAND account is also needed before
the deferred truths in `02-07-PLAN.md` can be restored; the developer app alone
only unblocks 02-06's token rotation.

---

## ~~ONE THING TO DO, and it needs elevation~~ — RESOLVED 2026-08-27 23:32

**The service restart happened.** `logs/service.log` records `Scheduler started`
at `2026-08-27 23:31:11` and `23:32:10`; the newest commit on the running build is
`0c6c2f6` at `22:24:50` the same day. Start-time is later than commit-time, so the
process is on the current build — checked the way the note below insists on, by
comparing those two timestamps rather than by trusting a document. Original text
kept below because the lesson in it is the point.

**Restart the service so it runs the fixed code.** I cannot; the SCM refuses
without elevation.

```
# in an ELEVATED PowerShell
Restart-Service MediaSystemOrchestrator -Force
Get-Service MediaSystemOrchestrator
Get-Content logs\service.log -Tail 20
```

**2026-08-27 — this did NOT happen on its own, and the note that said it would
was wrong.** The 2026-08-25 state file recorded "machine shutdown; service will
restart onto the fixed build at next boot". No boot occurred: `LastBootUpTime` is
still 2026-08-25 16:40, and `logs/service.log` shows its last `Scheduler started`
at `16:40:21` that day. The CR fixes landed at `22:06:58`. **The process has been
up ~43 hours on the pre-fix build.**

Do not assume a restart happened because a document said it was scheduled to.
Check `Scheduler started` in the log against the commit time of the fix — that is
the only pair of timestamps that settles it.

One restart now picks up all five CR fixes *and* the pool fix below.

---

## TL;DR — the three things that WERE outstanding, all now closed

1. ~~Restart the computer and check the service comes back.~~ **DONE — PASSED
   2026-08-25.** Boot at 16:40:01, scheduler started at 16:40:21, nobody touched it.
   Phase 1 has no unproven ops claims left. Detail under "Reboot survival" below.
2. ~~Check your phone for the Telegram message.~~ **CONFIRMED delivered 2026-08-25**
   by the operator. The failure-alert path works end to end, phone included.
3. ~~Decide the TikTok adapter.~~ **DONE — `bridge`, 2026-08-25 (D-29).** Phase 2
   planning is unblocked. One gate carried into it: confirm the provider exposes the
   AI-disclosure flag REQ-002 requires. Reasoning below.

---

## 2026-08-27 session — what changed

**Phase 2 discussion complete.** `02-CONTEXT.md` (D-30…D-45) and
`02-DISCUSSION-LOG.md` are committed. Next: `/gsd:plan-phase 2`.

**The provider gate carried in from D-29 was answered, and it changed the
provider.** Ayrshare is **disqualified**: its docs state the API "only allows
*setting* post-level options, not retrieving creator metadata" — no
`creator_info` endpoint at all. `PublisherPort.creator_info()` exists precisely
so no adapter can be written that structurally cannot make that call. **Zernio**
passes both gates (`video_made_with_ai`, plus
`GET /accounts/{id}/tiktok/creator-info` returning TikTok's own privacy enum) and
is ~25× cheaper, which was a consequence and not the reason. See D-30.

**Two places where a requirement, as literally written, does not fit the bridge
path — both resolved in the open rather than papered over:**
- **REQ-001's `PreToolUse` hook** names an enforcement point that does not exist
  in Phase 2 (hooks fire on agent tool calls; agents are Phase 5). D-41: one guard
  function, Phase 5's hook delegates to it.
- **REQ-016's `X-Business-Use-Case-Usage` backoff** — through Zernio, Meta's
  headers go to Zernio, not to us. D-45: honor what the bridge exposes and
  **amend REQ-016 with the reasoning**. That amendment is not yet written.

**Five `[M]` claims are load-bearing and unverified** — full detail in
`02-CONTEXT.md` under Must Verify. The big one: Zernio's audited-client premise
is a *vendor claim about how TikTok treats its own client*, and D-29's entire
premise rests on it. D-32 pins the adapter to `SELF_ONLY` until one real public
post is verified visible from a logged-out view.

### A live defect, found and fixed: the pool handed out dead connections

Between 08-25 and 08-27 the running service logged **43 job failures** in three
bursts after long idle gaps — reaper sweeps, health checks and tracer triggers,
all `OperationalError: server closed the connection unexpectedly`, each followed
**afterwards** by `discarding closed connection: <Connection [BAD]>`.

**The ordering was the bug.** Supabase's Session Pooler closes idle server-side
connections, but a pooled connection does not learn it is dead until something
writes to it. With no `check`, the pool handed the corpse to the caller, the
caller's query raised, and only then did the pool discard it.

Fixed in `db/client.py`: `check=ConnectionPool.check_connection`,
`max_idle=300`, `max_lifetime=1800`. Pool construction extracted into
`new_pool()` so the regression test runs against the real production kwargs
rather than a hand-copied fixture that could drift.

`tests/test_pool_staleness.py` carries **its own negative control** — the same
`pg_terminate_backend` kill with `check=None`, asserting the caller *does* die.
Note `conn.close()` does **not** reproduce this: the client must still believe
the connection is alive, which is why the kill is issued from a second
connection.

**This is distinct from WR-02.** WR-02 is about holding a connection too long;
this was about handing out a stale one. WR-02 remains an open gate on Phase 5.

Then: `/gsd:verify-work 1` and `/gsd:code-review 1`, or go straight to
`/gsd:discuss-phase 2`.

---

## What exists right now

A working, scheduled, unattended pipeline skeleton. Not a demo — it is installed as
a Windows service and running as you read this.

| Thing | State |
|---|---|
| Service `MediaSystemOrchestrator` | **Running**, `AUTO_START`, as `LocalSystem` |
| Scheduler jobs | `trigger:tracer` (15 min), `reaper` (2 min), `backup` (daily), `health` |
| Database | Supabase Postgres 17.6, **28 tables**, migrations 001/002/003 applied |
| Secrets | 4 stored, machine-scoped DPAPI, `C:\ProgramData\media-system` |
| Public site | https://media-agency-ops.vercel.app — live, all placeholders filled |
| Telegram | Live adapter wired to the failure path; `Mediasocialfriendbot` |

**Proven by running it, not by assertion.** Since install, with nobody touching it:

- **16:10 local** — resumed run 1, stalled since yesterday, and completed it
- **16:25 local** — created run 2, collected, reported, completed in ~1s
- **health checks every 10 min**, reaper every 2 min, all under LocalSystem reading
  machine-scoped secrets against Supabase
- **16:40 local** — the machine rebooted; the service came back on its own twenty
  seconds later and has run clean since (runs 3 and 4 completed unattended)

That is the whole Phase 1 milestone working end to end, unattended, reboot included.

---

## Where Phase 1 actually stands

Six plans, three waves, all executed. Requirements in scope:

| REQ | Status | Proof |
|---|---|---|
| REQ-008 Invariants read-only | Complete | Neutering the guard fails **34 tests** |
| REQ-009 Spend capped | **Partial — see below** | Fail-open inversion fails 4 tests |
| REQ-010 Permission discipline | Complete | `dontAsk`, hook-gated not allowlisted |
| REQ-014 Crash-resume | Complete | Real `TerminateProcess` kill + resume |
| REQ-027 Versioned strategies | Complete | Constraint mutation-tested |
| REQ-030 Structured output | Complete | Failures route to `dead_letter` |
| REQ-031 One session per stage | Complete | No session id crosses a run boundary |

### REQ-009 is Partial on purpose — do not mark it Complete

Three of four clauses are done. The fourth — *"every LLM and generation call writes
to `cost_ledger`"* — **cannot** be satisfied in Phase 1, because there are no such
call sites yet. Agents are Phase 5, generation is Phase 3.

**The guard currently protects an empty table.** Installed, wired, refusal logic
proven — but nothing writes to the ledger, so today it can never fire in production.

**Phase 3 and Phase 5 must each carry a test asserting their own call sites write to
`cost_ledger`.** A phase that adds a paid call without one silently defeats REQ-009,
and it fails open. Full detail in `REQUIREMENTS.md` under "REQ-009 status detail".

---

## Not verified — be honest about these

1. ~~**Reboot survival.**~~ **VERIFIED 2026-08-25.** The machine rebooted at
   `16:40:01`; `logs/service.log` shows `Scheduler started` at `16:40:21` with the
   full job set, and `tracer run 3` completed unattended at `16:55`. `Get-Service`
   reports `Running` / `Automatic`. Started by the SCM at boot, not by a human —
   twenty seconds is not a hand on a keyboard.
2. ~~**Telegram arrival on the phone.**~~ **CONFIRMED by the operator 2026-08-25.**
   Delivered, not just a 200.
3. **Backups are built but NOT verified.** `ops/backup.py` runs and exports 29 tables.
   Restore-and-verify is Phase 7. **An unverified backup you believe in is worse than
   none** — do not rely on it yet.
4. **The fakes match SPIKE-002's transcriptions, not live TikTok.** Half B never ran.
   Untranscribed fields say `PLACEHOLDER` in source and in returned payloads.
   *(The transcription itself was ratified 2026-08-25: fake_tiktok's eight `[V]`
   claims were compared line by line against the SPIKE-002 README and match
   exactly. What is untested is TikTok, not the copying.)*
5. **True simultaneous `AlreadyInFlight`** — the outbox concurrency test's second
   insert starts after the first commits. Index semantics are Postgres's, so risk is
   low, but "we tested concurrency" would overstate what ran.

---

## Phase 1 is sealed — all four gates, plus review

| Artifact | Result |
|---|---|
| `01-UAT.md` | 34/34 passed |
| `01-VERIFICATION.md` | **passed**, 8/8 must-haves |
| `01-VALIDATION.md` | **validated**, nyquist-compliant 7/7 |
| `01-SECURITY.md` | **secured**, 24/26 closed in code, `threats_open: 0` |
| `01-REVIEW.md` | **resolved** — 5/5 Criticals fixed |
| `COVERAGE.md` | 16 capabilities, 4 INTEGRATE, 12 reasoned opt-outs |

`gsd phase uat-passed 1 --require-verification` → `passed: True`, no blockers.
**508 tests passing.** Six new regression tests, every one mutation-verified:
confirmed to FAIL with its bug reintroduced, then pass without it. A regression
test that has never failed is a guess.

### The five Criticals, all fixed

1. **A failed stage wedged its pipeline forever *and* suppressed the alarm.**
   `sync_run_status` tested `pending` before `failed`; `resume_run` breaks at a
   failure, so stages behind one stay pending, so a dead-lettered run reported
   itself `running`. That blocked every future run for the asset, *and*
   refreshed `heartbeat_at` on each no-op resume — so the stall detector could
   never fire. **The act of failing to make progress was what kept the run
   looking alive.** Both existing tests put the failing stage last, so the
   ordering was never exercised.
2. **The secret store's loud failure went quiet on retry.** `_harden` refuses
   rather than leave an unhardened store — but `mkdir` already ran, so the retry
   found the directory, skipped hardening, and wrote the secret anyway.
3. **The live Privacy Policy claimed tokens are stored "not in files."** They
   are a DPAPI-encrypted file. A false, checkable security claim in a legal
   document written for TikTok's reviewers. Fixed and redeployed.
4. **The live Terms contradicted themselves** — the banner named governing
   jurisdiction as its example of what must stay blank; §14 named Malta outright.
5. **REQ-002's `is_aigc` could be switched off**, and `PublisherPort.publish`
   carried no `post_info` at all — so the mandatory disclosure field was absent
   from the contract Phase 2 types its adapter against.

### One finding was rejected, not quietly dropped

A reviewer filed a Critical claiming `requirements.txt` pins a non-existent SDK
version. `pip index versions` says 0.2.144 is the latest and it is what runs.
The reviewer believed the in-file comment over the index — the same comment that
had already caused an executor to downgrade the pin. **The pin was right and the
comment was false.** Refiled inverted, comment replaced with the command to check.

### Two deferred warnings are gates on later phases, not backlog

- **WR-02** — `resume_run` holds one of five pooled connections across a whole
  stage body. Harmless only because no Phase 1 stage does I/O. **Phase 5 must not
  add agent stages without fixing it**, or the pool starves, heartbeats silently
  fail to renew, and the reaper reaps a stage that is still running.
- **WR-07** — the REQ-008 guards are keyed to today's tool *names* and path
  *keys*. **The first MCP write-capable tool added must extend `_PATH_KEYS` and
  `FORBIDDEN_ALLOWLIST_TOOLS`**, or REQ-008 silently stops covering it.

Full detail and the other four deferrals: `01-REVIEW.md`.

---

## The one that got away — read this before trusting any test count

**2026-08-25: the suite had not run at all for a day, and every document said it
had.** `/gsd:verify-work 1` ran it and got **502 collection errors**, not 502
passes.

Commit `86a5fdb` says, in its own message: *"All four call sites repointed; keyring
removed from the venv and requirements so it cannot silently come back"* and
*"502 passed."* It repointed the four **source** call sites. Two **test** call
sites — `tests/conftest.py` and `tests/test_service_setup.py` — still did
`import keyring`, and the same commit uninstalled the package. So the suite could
not even collect, and the "502 passed" line was carried from a run made before the
uninstall.

Nothing caught it, because nothing re-ran the suite. Every Phase 1 verification
claim resting on "502 passing" was unreproducible from that commit until `066baf6`
fixed it today. It now genuinely passes — **502 in 137s, verified after the change
rather than before it.**

**The lesson is not "be careful with imports."** It is that a commit message
asserting a test result is not a test result, and that the gap between them can
survive a full handoff document written the next day. When a document tells you a
number, run the thing.

---

## A concern I raised and then disproved — recorded so it is not re-raised

I flagged that "a run whose process dies before claiming any stage is unreapable"
and listed it as a Phase 2 fix. **That was wrong and the system disproved it while
the handoff was being written.**

The reaper genuinely does not touch such a run — it looks for `running` stages with
stale heartbeats, and these stages are `pending` with `heartbeat_at = NULL`. That
half was correct. But `create_or_resume_run` picked run 1 up on the very next
trigger and completed it:

```
14:10:16 UTC  stage.completed        <- run 1, stalled since 2026-08-24 21:29
14:10:17 UTC  tracer.reported        <- resumed and finished, not orphaned
14:25:16 UTC  run.created / run.resumed
14:25:17 UTC  tracer.reported        <- run 2, fresh, completed in ~1s
```

**No fix needed.** The residual risk is narrow: a `pipeline_type` that never triggers
again would leave its run active indefinitely. For anything on a schedule, the next
trigger resolves it. Do not "fix" the reaper to chase this — reaping a `pending`
stage with no heartbeat would mean reaping work that has not started, which is a
worse bug than the one it would solve.

## The decision blocking Phase 2

**Which TikTok publishing adapter to build.** `connectors/` supports all three and
commits to none (D-11).

| Adapter | Cost | Risk |
|---|---|---|
| `api` | 3–6 week audit wait; needs the public site | Rejection risk on the "not for private or personal use" criterion |
| `bridge` | ~$6/account (Zernio) or $149/mo (Ayrshare) | Publishes through a provider's pre-approved app — **public posting immediately, no audit wait** |
| `browser` | No fee, no audit | **Collapses REQ-013 identity isolation.** Brief §A2 requires the publishing identity to have *no browser fingerprint surface*; automating a logged-in revenue account is exactly that surface. TikTok's guidelines name automation scripts directly `[V]`, and its frontend changes every 2–4 weeks `[V]` so the publish path breaks on that cadence. |

**DECIDED 2026-08-25: `bridge`** (was the recommendation; operator agreed). It gets
public posting without the audit wait *and* without putting the revenue account behind
an automatable browser session, so **REQ-013 needs no rewrite**. Recorded as D-29 in
`01-CONTEXT.md` and in `CLAUDE.md`.

**Carry this gate into `/gsd:discuss-phase 2`:** REQ-002 requires the platform
AI-disclosure flag on every published item. If the provider does not expose that flag
through its API, `bridge` is disqualified on the spot — REQ-002 is an invariant, and
non-disclosure is the only documented distribution penalty in this space `[V]`. Verify
it against provider docs *before* the adapter is planned, not after. Provider pricing
(~$6/account Zernio, $149/mo Ayrshare) is `[M]` and needs live verification too.

**Verified, do not re-assume:** a TikTok **Business account does not grant API
publishing access**. The restriction is on the unaudited *client*, not the account
tier — *"All content posted by unaudited clients will be restricted to private
viewing mode"* `[V]`. No account type bypasses the app audit.

`api` stays the endgame once REQ-032's audit clears — D-10's port contract makes that
swap a transport change. `browser` is rejected outright.

---

## Other open items

- **Domain.** Site is on `media-agency-ops.vercel.app` but contact is
  `support@zarzilla.com`. For the TikTok audit the policy pages must sit on the
  *exact registered domain*. Pointing `zarzilla.com` at the Vercel project would
  close that mismatch. **Now that D-29 chose `bridge`, this is no longer urgent** —
  the provider's audited app carries first publish. It still matters the day we file
  our own audit (REQ-032).
- ~~**Address spelling.**~~ **FIXED 2026-08-25.** Was the ASCII transliteration
  `Triq l-Ghabex` on all three public pages; the operator confirmed the diacritic
  form. Corrected, redeployed, and re-fetched live to confirm. This is the address
  the TikTok audit reads.
- **Desktop vs VPS compute.** Supabase resolved the *data* half of Brief §B4's
  argument. Where the orchestrator process runs is still open.
- **Asset roster.** Blocks the first real cycle, not the build. Brief §B8 schema.
  The per-asset competitor list is the highest-leverage input in the whole system.

---

## Operational notes that will save you time

**In PowerShell, use `Start-Service` / `Get-Service`, or `sc.exe` WITH the extension.**
Bare `sc` is an alias for `Set-Content`. `sc start MediaSystemOrchestrator` creates a
*file* named `start`, prints nothing, and leaves the service untouched. It already
happened once.

**Do not run two test suites at once.** `conftest.py` takes an advisory lock so
concurrent runs queue rather than corrupt each other, but each waiting run still
holds a Supabase connection and the free tier's limit is low. Three concurrent runs
produced 491 spurious errors that vanished on a clean run.

**The Supabase URI must be the Session Pooler (port 5432).** Direct Connection is
IPv6-only and this machine has no outbound IPv6 (verified twice). The Transaction
Pooler (6543) breaks prepared statements and advisory locks, which the outbox and
reaper depend on.

**Useful commands:**

```
.venv\Scripts\python.exe -m pytest tests/ -q -m "slow or not slow"   # 502 expected
.venv\Scripts\python.exe ops/store_secret.py --list
.venv\Scripts\python.exe -m ops.verify_service_secret --report
.venv\Scripts\python.exe -m ops.health
Get-Service MediaSystemOrchestrator
Get-Content logs\service.log -Tail 30
```

---

## Corrections made to the source documents — these matter

The brief and the research are authoritative but were wrong in four places. All
corrected **in place with the reasoning kept**, because a wrong justification left
standing is worse than the mistake it caused: the next reader trusts it.

1. **Brief §B7's "single-use rotating refresh token" is `[M]`, not `[V]`.** TikTok's
   docs say only that the token "may be different"; the refresh token lives **365
   days**, and only the *access* token is daily. Predecessor invalidation is
   undocumented.
2. **RESEARCH §6's draft-07 claim is wrong.** Pydantic 2.13.4 emits **2020-12**.
   Phase 5 reads that section for agent schemas and would inherit the error.
3. **`claude-agent-sdk==0.2.144` does exist** — an executor claimed otherwise and
   downgraded the pin. Restored.
4. **D-22 amended.** `keyring`/Credential Manager is user-scoped DPAPI, which forced
   the service to run as you, which needs a password your account does not have
   (Windows Hello-only, `DevicePasswordLessBuildVersion = 2`). Secrets are now
   machine-scoped and the service runs as LocalSystem with **no credential in its
   configuration**. Trade-off documented in `ops/secrets.py`.

---

## Evidence discipline — the thing most likely to go wrong

`[V]` verified / `[E]` evidenced become hard rules. `[M]` mixed becomes a **prior the
system tests**, stored as a posterior with an interval and n — never a fact. `[F]`
folklore is **excluded entirely**.

**Never launder an `[M]` into a fact.** Full contract in `CLAUDE.md`.

---

## Where to start reading

1. `CLAUDE.md` — invariants, stack, deviations. Written so a session inherits
   everything without re-reading 92KB.
2. `.planning/STATE.md` — current position and blockers.
3. `.planning/phases/01-foundations-and-ops-skeleton/01-CONTEXT.md` — D-01…D-28,
   every locked decision with its reasoning.
4. `MEDIA_SYSTEM_BRIEF.md` — only when you need the *why* behind a constraint.
