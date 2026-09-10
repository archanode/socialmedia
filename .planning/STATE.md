---
gsd_state_version: 1.0
status: verified
stopped_at: "THE THREE BLOCKERS ARE CLEARED. (1) The two critic objections are fixed as two charter clauses on BOTH authoring roles in agents/roster.py, and the fix is proven on a live model -- the new CMO constraints carry no laundered constant, no shadow exploration floor and no maturation-window literal, and the Community Manager approved. (2) The cascade re-ran: run 1149 completed, 17 calls, $2.8600, and format_lanes produced correctly MIXED items -- 3 image (single_image, carousel) + 1 video (reel). NOTE the handoff was WRONG that a plain re-run would fix kind: run_calendar reuses an intact week, so the week had to be cleared first (backed up, whole not partial). (3) The brief source is BUILT -- generation/art_direction.py, one bounded Art Director call through bounded_specialist_call, wired at the composition root as a partial so the stage's brief_for=None refusal stays reachable. NEXT: decide the VIDEO MODEL (LANE_JOB_TYPES has image=nano_banana_pro verified live and no video entry, so a reel refuses rather than rendering as a still; measured options are in HANDOFF), then the strategy view, 09-06, 09-07."
last_updated: "2026-09-10T17:30:00.000Z"
last_activity: 2026-09-10
last_activity_desc: "THE THREE BLOCKERS FROM THE MORNING ARE CLEARED, and the critics blocked again on three DIFFERENT and equally good objections -- the governance layer working three times in a row, not a stuck cascade. CHARTER FIX: agents/roster.py gains _GOVERNED_NUMBERS_CHARTER (the observation count, exploration floor and maturation window are the system's and the operator's, named without quoting a single number -- a test asserts the clause contains no digit, because a fix for laundering a constant that quotes one is the same defect one layer down) and _EXECUTABLE_CONSTRAINT_CHARTER (a constraint must name a mechanism and a moment, and must not assert a human control it was not told exists). Both quoted into cmo AND smm, because the SMM narrows at two more levels and inherits nothing from the CMO's system prompt. A schema refusal was rejected deliberately: StrategyOutput failing dead-letters the MONTHLY cascade, so a name-matching blocklist trades a reviewable draft for an outage. A THIRD laundering nobody had caught is also covered -- the first run wrote exploration_floor_pct 0.2 while invariants.yaml holds 0.15, and no critic blocked it because the floor is no critic's domain. RE-RUN: the handoff's claim that a re-run would re-kind the 7 items was WRONG -- run_calendar reuses an intact week and kind is written inside build_week_calendar. Cleared the week whole (7 items + 7 attributes, backed up, event logged; a partial clear is refused as torn), then re-ran. Run 1149 completed: 17 calls, $2.8600, 4 strategies, 8 tactics, 4 items MIXED 3 image + 1 video. posts_per_week came back 3+1 rather than 4+3 because this run had ZERO research findings and the CMO said so -- correct, not a regression. NEW CRITIQUE: community_manager and copywriter approve; growth_analytics blocks on REQ-011 (threshold=0.5 absolute against a relative baseline_ref; predicted_direction=increase against a claim where flat is a pass), art_director on REQ-010 ('hold the generation task' does not say abort-with-state vs pause-and-wait, and the flag has no routing), video_producer on an internal contradiction (format_scope forbids new formats while novelty_logging presupposes exploration variations, starving REQ-012 for video). The next fix is UPSTREAM of the critics: a CMO with no findings writes cautious prose, and cautious prose is where unexecutable constraints come from. BRIEF SOURCE BUILT: generation/art_direction.py -- one bounded per-post Art Director call through strategy.cascade.bounded_specialist_call (not a second copy of the reserve-then-reconcile order), same schema+system_prompt override seam critique.py uses, tactic text folded and delimiter-checked through the same research.digest functions and re-checked at the sink, no second copy of REQ-025's deny-list. It decides NOTHING the allocator decided -- format, topic_cluster, hook_type, cta_type, length_bucket and is_exploration are INPUT. Wired as functools.partial at STAGE_REGISTRY so brief_for keeps its None default and the documented 'no brief source, start nothing' path stays reachable. Fixed in the same pass: brief_for was called outside any try, so one undirectable item would abort the tick -- and at MAX_ITEMS_PER_TICK=1 that wedges the queue forever, because the item stays planned and the next tick claims it again. Now caught per item into a new 'undirected' bucket with a new terminal STATUS_UNDIRECTED; SpendCapExceeded deliberately still propagates because a cap is a fact about the asset. GATING THE FIRST GENERATED POST: no video model is decided. LANE_JOB_TYPES has image=nano_banana_pro, job-type string verified against `hf model list --image` rather than recalled, and NO video entry -- job_type_for refuses a reel by name instead of rendering it as a still, which would succeed, spend credits and produce the wrong artifact. Credit costs measured live with `hf generate cost` (a free dry run): nano_banana_pro 2, kling3_0_turbo 7.5, veo3_1_lite 8, kling3_0 8.75, kling2_6 10, seedance_2_0_mini 12.5. CLAUDE.md puts per-model credit cost on the ask-first list, so it is the operator's call; the refusal message quotes the table. 3 of 4 planned items are on the image lane and can generate today. ALSO FOUND, not from this work: three more red tests on main -- dashboard/main.py:169 (today's Tailscale fix) and ops/health.py:846 launch children inheriting os.environ, and dashboard/sandbox are missing from the scanned-package lists. Left unfixed: the third needs a decision recorded in a list, which is that test's whole point."
state_head: 19327fd
progress:
  total_phases: 11
  completed_phases: 3
  total_plans: 53
  completed_plans: 48
  percent: 27
current_phase: 6
current_phase_name: Learning loop
---

# Project State

## Project Reference

See: .planning/PROJECT.md (updated 2026-08-24)

**Core value:** The system produces honest, evidence-gated learning about what actually works for
each brand, and acts on it.
**Current focus:** **THE ROADMAP IS STRUCTURALLY COMPLETE — and that is not the same as running.**
All eight phases are planned, built, verified and code-reviewed as of 2026-09-08. Phase 8 (Sandbox)
is the only one to verify **6/6**; its two review Criticals are fixed. Phase 7 verified 4/5.
Phases 3, 4, 5 and 6 remain `gaps_found` and are correctly unticked.

**What still stands between this and a working system is NOT code.** It is: the brand spec and
Singular per-post links (operator deliverables), ~10 null governance keys, migrations 014–018 unrun
in production, and a first real generated post. `pipeline_runs` still holds only tracer rows;
production has zero `post_scores`, zero `strategies`, zero generation jobs. Every learning and
sandbox mechanism in this repo is proven on constructed fixtures and has never seen real data —
which each phase's artifacts state plainly rather than imply.

**Read before citing any containment guarantee:** `WINDOWS.md`'s REQ-007 entry. That scan stops SQL,
not a Python call to a guarded writer, and Phases 5–8 each claimed more than it delivers. Phase 8's
copy is fixed; the original is not.

*Previously:* Phase 7 — Dashboard, graduation and hardening. **BUILT, TESTED, VERIFIED,
REVIEWED, and its 4 Criticals fixed, all on 2026-09-08.** `gaps_found`, **4 of 5 criteria MET** —
the strongest verification any phase in this project has produced (3 was 3/5, 4 was 1/5, 5 was 3/6,
6 was 2/7). The one PARTIAL is criterion 3: the graduation state machine is correct and test-proven,
but graduating a channel has no functional effect yet — `_approval_states` filters an `unattended`
channel out of the queue and nothing auto-finalises, so "Unattended" behaves like "Gated" on the
publish path. Fail-closed, disclosed in WINDOWS #45/#46, in REQUIREMENTS, and on the Autonomy panel
itself. 07-06 declined to wire unattended publishing with no operator to review it. Phase 6.1 is
planned but NOT executed — its research and scope-widening are committed, its plans are not written.
Phases 1 and 2 are shipped. Phases 3, 4, 5 and 6 are **built, reviewed, security-audited and
verified, every one `gaps_found`** — none shipped, none ticked in ROADMAP.md, and that is correct:
their unmet criteria are overwhelmingly null operator governance numbers and absent real post
data, not defective code. See the table at the top of `HANDOFF.md`.

## Current Position

**Phase 6 (Learning loop) is BUILT, REVIEWED, AUDITED, VERIFIED — and as of 2026-09-08 every
finding it produced has an explicit disposition.** Five plans, all with SUMMARYs.

| artifact | verdict |
|---|---|
| `06-REVIEW.md` | 5 Criticals, all fixed; CR-01 fixed *better* than asked |
| `06-SECURITY.md` | **SECURED** — 23/24 closed, 1 below threshold (was OPEN_THREATS until T-06-15's disposition) |
| `06-VERIFICATION.md` | **gaps_found**, dispositioned. 2/7 criteria MET, 2 PARTIAL, 1 BLOCKED, 2 NOT MET |

**The verification verdict has NOT been revised upward, and should not be.** Five of its seven
shortfalls trace to one line in the phase contract — *"Depends on: enough accumulated real post
data for the windows to have closed"* — and that line is still false. `pipeline_runs` holds **890
rows, every one `pipeline_type='tracer'`**; no learning or strategy run has ever existed;
production holds zero `post_scores` rows. **This phase is evidence about mechanism and nothing
else**, and every artifact in it says so.

**THE OPERATOR GATE THAT MATTERS MOST.** Production is at migration **013**; **014, 015 and 016 are
all pending**. Six mitigations exist only in the suite's database, including the `strategy_freezes`
table — no table, no freeze. This is fail-closed *by crash*, not fail-open: every one of those
statements names a missing column. But `db.migrate` must run 014→016 **before**
`learning_trigger_enabled` is flipped, and **the two must not be separated** — if these bodies run
against 013 with errors suppressed, four threats open at once and the double-fold is undetectable
afterwards, because `own_evidence`'s audit doubles on both sides.

**Promotion is unreachable today, by design.** Every governance key is null and every one refuses,
and since T-06-15's closure a challenger with no `content_attributes` predicate is refused by name.
The Phase-5 cascade does not emit that key, so **every challenger in production takes that
refusal**. Recorded in WINDOWS so it is not later mistaken for a working promotion path. The
upstream half is **Phase 6.1**.

**Phases 3, 4 and 5 remain built-but-unsealed with their operator tails open.** Phase 2 is shipped
(2026-08-31); Phase 1 is sealed. Phase 2.1 is operator-gated on a TikTok developer app.

**Next:** `/gsd:plan-phase 6.1` — the smaller of the two, and what stands between this system and a
challenger that can actually be adopted — or `/gsd:plan-phase 7`.

Full detail, including the findings that are open on purpose: `.planning/HANDOFF.md`, the
2026-09-08 block.

## 2026-09-07 — 06-03 DONE: shrinkage that does not always shrink, and a bandit that says when it knew nothing

**Criterion 5's mechanism half is closed. Its live half is not, and is recorded as a refusal.**

REQ-022's two verification clauses hold at the requirement's own n=12, against CONSTRUCTED rows.
The second clause is the one this plan was really about: **a shrinkage that always pulled toward
the pool would satisfy clause one and destroy the requirement**, so the strong channel is asserted
on the exact displacement `(1-w)*|raw-pool|` — an equality, not a tolerance somebody chose — and a
third test runs both channels at the same raw rate against the same pool so `n` is the only thing
that can differ between them.

The formula is pinned at three points rather than described, and the midpoint alone was proven
insufficient: mutation (a), the inverted weight `k/(n+k)`, is also 0.5 at `n = k` and left that one
test green while killing nine others.

**The bandit is deliberately not Thompson sampling.** The roadmap says those words; 06-RESEARCH A5
measured them against the seam's actual contract and found the mismatch, and this plan followed the
research. A single Thompson draw from a thin posterior can read as more confident than a mature
arm's draw that week, which would shuffle exploration placement with no reason an operator reading
`strategy.calendar_built` could reconstruct. The signal is the posterior's SHAPE: the minimum own
`n_obs` across a combination's constituents. **That aggregation is Claude's discretion and is
flagged for operator review** — A5 names one equally defensible alternative.

Three properties make the provenance boundary mechanical: the signal reads `n_obs` and nothing else
(a combination whose every attribute is competitor-seeded scores 0.0); the shrinkage weight reads
`n_obs` and nothing else (a competitor seed moves where the pool STARTS and leaves a thin channel's
weight bit-identical); and `seed_prior` remains the only construction route, pinned by a test over
the module's entire public surface.

**One mutation survivor, and it is the finding of the plan.** The first version of "REQ-012 against
the real bandit" asserted the exploration slot count, the committed item count and the slot INDICES
were identical with and without a maximally confident real bandit, at five slot counts, permutation
asserted both ways. Mutation (d2) — consult the bandit before fixing the quota — killed Phase 5's
recorder test and left all five of those green. Of course it did: **the numeric result of a
reordering is the same numbers.** REQ-012 is an ORDER property; only the recorder can see it, and
until this plan the recorder had only ever watched a two-line closure. Closed with a new direct test
that WRAPS the production `ConfidenceBandit` rather than re-implementing it, after which (d2) turns
it red at 4, 10 and 21 slots. `strategy/allocator.py` was not modified.

**Second finding, easy to assume wrong:** an all-zero bandit does not leave the week alone. Every
combination scores 0.0, the index tie-break returns the identity ranking, and an identity ranking is
still a ranking — `assign_attribute_combinations` moves design positions 0..N-1 into the exploration
slots. So today's empty `posteriors` table permutes every week it touches. Only the new
ranked-vs-declined record can say the permutation meant nothing, which is exactly threat T-06-13's
shape. "Declined" is therefore defined by DISCRIMINATION (distinct scores), not by whether the
callable answered.

**The full run caught what the plan's chunk could not, one plan after 06-02 said the same thing.**
The single-ACCESSOR rule D armed the moment `strategy_stage.py` imported `make_confidence_bandit`
and fired on a long-standing `_STRATEGY_COLUMNS` f-string that has nothing to do with governed
tables. Fixed at the SQL, not at the scan: the constant had exactly one consumer, so the shape
guarantee comes from there being one query, and the query is now a plain literal both W and R can
read. No exclusion added, no rule narrowed.

Five mutations run and reverted, outcomes recorded verbatim in `06-03-SUMMARY.md` including the
survivor and the two mutations that correctly left specific tests green. Suite **3,052** non-slow,
0 failing, from a 3,011 baseline re-established across all three chunks. **$0.00** — no model call
exists in either new path and none may be added.

**Not in force:** `pooling_shrinkage_k` is null. Every pooled rate in this repository was computed
from an explicitly-supplied k, said out loud in `POOLING_PROVEN_ONLY_UNDER_AN_EXPLICIT_K`, with a
test that goes red the day an operator writes the number so the caveat cannot go stale.

## 2026-09-07 — 06-01 DONE: the learning spine works, and it works on data that does not exist

**Read this before believing any number this phase produces.** Production holds ZERO KPI
observations — `metrics_timeseries` 0, `post_scores` 0, `posteriors` 0, `playbook` 0,
`experiments` 0 (verified 2026-09-06) — and the two publications this system ever made were deleted
from the platforms before any metric was collected. Every proof in 06-01 ran against **constructed
rows**, and every fixture, helper, module docstring and stage `output_json` says so in its own
words. This is evidence about MECHANISM: that the gate refuses, that the arithmetic stays in range,
that the provenance is structural, that the pipeline runs. It is not evidence about content, about
attributes, or about what works. CLAUDE.md puts this phase last for exactly that reason.

**Criterion 4 is closed at the mechanism level.** A day-2 TikTok publication provably cannot reach
`post_scores` — the refusal fires before any read of the comparison set and before any write — and
the safety pull on that same row succeeds, with `publications.status` untouched at `'published'`
(REQ-001: a metrics decision may not edit the publish path's idempotency vocabulary).

**The decision that goes beyond the precedent, and the reason it had to.** `learning/playbook.py`
and `learning/posteriors.py` are single **ACCESSORS**, not single writers: an AST rule (Rule R)
forbids a STATISTICAL READ of either table outside them. `learning/scorecards.py` says, correctly
for REQ-007, that "reading either table is legal everywhere... a rule that forbade reading is a rule
that gets routed around" — and that sentence must not be carried over. REQ-007 restricts WHO WRITES,
so open reads cost it nothing. **REQ-006 restricts HOW A BELIEF MAY BE READ**, and the unguarded
path is concrete rather than hypothetical: a later agent-context builder runs its own
`SELECT posterior_prob, status FROM playbook`, gets a bare float, writes `if row.posterior_prob:` —
and a posterior of exactly `0.0`, a real and strongly held belief that the attribute does NOT work,
is falsy in Python and reads as "no belief at all". The belief inverts silently while every test of
the accessor stays green, because the accessor was never involved.

**Rule R's LIMIT is pinned by its own test**, and that is half the design: `SELECT count(*)` and
`SELECT id` do not fire, because a cardinality cannot misread a belief and 06-04's rollback proof
counts both tables. A rule that flags everything is a rule people turn off. The scan's constants are
also asserted BY AST to be built from literals only — a scan that took its forbidden list from the
module it scans is disarmed by editing that module — and non-vacuity is asserted for both W and R,
so moving the statistical reads out of an accessor turns the suite red instead of leaving the
exclusion shielding a module that is no longer one.

**Three plan-check findings are now mechanical rather than remembered.**

1. `sync_stalled` appears in NO exclusion set. `learning/scoring.py` names no metrics state at all —
   it imports `COLLECTION_ENDING_STATES` and tests membership, so the correct rule falls out of the
   import. A test asserts **identity** (`is`), not equality, so a copy fails and extending the
   frozenset upstream extends the scorer for free.

2. `unreadable` does NOT mean "never produced readings". `_mark_unreadable` fires on a 404 regardless
   of prior readings, so a post deleted *after* its window closed carries `unreadable` alongside a
   complete matured series — and is scored. The predicate is `matured AND no usable series AND
   collection_stopped`, all three conjuncts load-bearing.

3. `metrics_state IS NOT NULL` is banned as a predicate and a test asserts it appears in no SQL
   literal. That is `terminal_reported`, which is true for **every** state.

**Migration 014 proves its own FILE, not the residue of an old run.** `apply_pending` applies only
unapplied files and the suite's database persists between sessions, so once a migration has run its
text and the database have no remaining connection — a wrong or reverted migration ships green. 014
asserts a three-way agreement between the vocabulary the file declares, the vocabulary the live
CHECK enforces, and the module constants, for both of its new CHECKs (which are therefore named
rather than left to Postgres's auto-naming). And the production scenario is proven directly: a
scratch schema built to 011, then driven forward by ONE `apply_pending` call that runs 012, 013 and
014 in order.

**Seven mutations, seven caught, zero survivors.** The one that matters most: adding
`METRICS_STATE_SYNC_STALLED` to the scorer's exclusion set turned the two deferral tests and the
identity test red while **both `unreadable` tests stayed green** — so the suite provably
distinguishes the two states. That is the exact error caught in an earlier draft of the plan, and
constructed data would otherwise have ratified it in silence.

**Eight governance keys, none defaulted.** Six ship null and refuse, one (`evidence_thresholds`)
ships `{}` and refuses per missing KPI entry, one (`learning_trigger_enabled`) ships `false`.
`evidence_thresholds` was **REPURPOSED** to hold per-KPI precision targets rather than raw counts: a
count there would be exactly the hardcoded constant REQ-005 forbids, sitting in the governance file
where later work would cite it as settled. `competitor_prior_weight` is the sharpest of the six —
today no competitor-seeded prior can be written at all, which is the intended state, because a
competitor prior is the shortest path from other people's audiences to a confident number about
ours.

**Suite 2,951 non-slow, 0 failing (baseline 2,799). $0.00 spent** — no model call is reachable from
any module in this phase; the spine is arithmetic and SQL.

**Three scope-drift checks earned their keep in one session**, all three catching a real gap rather
than a hypothetical one: `B5_TABLES` did not know about `strategy_freezes`, `NULL_KEY_REFUSALS` did
not know about six null keys, and the cascade scan's import-graph check found
`orchestrator/stages/learning_stage.py` importing `strategy.correlation` with no scan covering it.
`test_schema_port.py` also caught migration 014's three new columns — its contract is an exact
column set, and the discharge for a deliberate extension is writing it down, not relaxing the check.

**FOR THE OPERATOR — one definitional choice made by Claude:** a scored post counts as a SUCCESS for
the Beta update at `percentile_rank >= 0.5`, above the channel's own trailing median. Deliberately
not a governance key: the median is the one cut point that requires no number to be invented, and
any other bar would be a constant nothing in this project sources.

## 2026-09-05 — 04-05 DONE: the official SDK leaked the key on the happy path

**The finding that changed the design, and it is not a style opinion.** The plan said to build the
YouTube client with `google-api-python-client`. Doing that the documented way —
`build("youtube", "v3", developerKey=key)` — was measured before it was trusted, and it puts the API
key in the **query string**. From there it reaches three surfaces at once, all confirmed by running
it: `HttpError.uri` (therefore `repr`, therefore any traceback), the `HttpError` message body, and
`googleapiclient.discovery` logging `"URL being requested: <full uri>"` at **DEBUG on every
successful call**.

The third is the one to stop at. **It is not an error path.** An operator who turns logging up to
debug an unrelated 3am failure writes the API key into the log file as a side effect. The plan's
framing — "error paths are where a key most often escapes into a log" — had the direction right and
the size wrong.

Fixed **structurally, not defensively**: scrubbing all three would be defence keyed to a third
party's logger names and exception formatting. The client is built `developerKey=None` with a
`requestBuilder` injecting `X-goog-api-key` as a request header, and every SDK failure is re-raised
`from None` because a printed traceback renders `__cause__`. Measured after: key in URI **False**,
key in `HttpError` repr **False**, log leak hits **0**. The header transport is `[V]` against
Google's docs and `[M]` against the live surface — **UNVERIFIED** until a key exists, and said so
rather than claimed.

**Both key scans the plan check demanded are built and mutation-proven.** The sentinel leak-scan
drives ingestion through the happy path *and* network error, timeout, quotaExceeded, backendError
and unresolvable-handle, with `caplog` at root and DEBUG, checking log records, the exception **and
its `__cause__`**, and the `events` rows. Logging the client config once turns **6** red; reverting
to `developerKey=` turns **7** red. The fixture scan runs against the **real directory**, so a future
unscrubbed re-capture goes red in CI rather than into git history.

**Quota is engineered, not hoped.** Three 1-unit calls per competitor; `search.list` (100 units,
33× the rest of a run) is absent from the flow *and refused by the fake*, so a regression that
reintroduces it cannot go green; units are charged **before** each call and logged, so a day's spend
is a `SELECT`; a 403 `quotaExceeded` is never retried. `statistics.viewCount` is a **string** and is
coerced at the boundary — written through, `read_views` would reject every YouTube post and the
partition would then refuse for "insufficient history" with a type bug as the cause.

**Trends is dormant, isolated and disposable.** The egress gate runs *before the client argument is
looked at*, so an injected client cannot route around it, asserted against a **recording transport**
so "no request was attempted" is a measurement. Seven deviation cases all refuse; there is no
partial-parse path. `uses_48h` **and** `uses_30d` are NULL always — the value is a normalised index
and there is no count anywhere on that surface. An AST scan with an **empty, named** allowlist proves
zero consumers, and the digest is driven to completion with zero `google` rows.

**One mutation SURVIVED, and that is the most useful result in the plan.** Making `strip_xssi`
tolerate a missing XSSI guard changed nothing: every guardless case died downstream for an unrelated
reason (HTML fails `json.loads`; `{"widgets": []}` fails the TIMESERIES lookup), so "the guard is
REQUIRED" was untested while looking thoroughly tested. Two direct tests added; the mutation now
fails exactly those two. Six mutations total — five caught immediately, one survived and is closed,
all reverted.

**One deviation, Rule 3:** the REQ-010 literal tripwire fired on Trends' own envelope key `default`.
Fixed with a file+value exemption carrying three enforcements — `bypassPermissions` exemptable
nowhere, stale exemptions fail, and an exempted file must contain no permission machinery at all —
mutation-verified by adding `permission_mode="default"` to the exempted file and watching two
independent tests catch it.

Suite **1,763** passing non-slow (was 1,692), 49 deselected, zero failing. **$0.00**, no model call.

**Two open operator items, both non-blocking.** Create a YouTube Data API v3 key and store it under
`youtube_api_key` — the live round-trip activates with no code change and upgrades the doc-grounded
fixtures to captured ones. And the standing residential-proxy purchase under `research_proxy_url`,
which now gates Trends as well as the scraper. **REQ-013 stays PARTIAL and REQ-009 stays Partial:**
this plan adds a second fail-closed refusal, not a second proof, and it spends nothing.

**Next:** 04-04 (selector store, REQ-017 self-heal) and 04-06 (research pipeline stage). Phase 3 is
UNCHANGED and still carries its 03-06 blocker.

## 2026-09-05 — 04-03 DONE: the scraper is a real process, and REQ-013 is honestly 2 of 3

**The process boundary decision, recorded (RESEARCH Open Question 1): orchestrator-launched
subprocess per job batch.** Not a second NSSM service, not a long-poll daemon. Zero new operational
surface, durability stays in `pipeline_runs`/`pipeline_stages` where REQ-014 put it, and the
supervisor is the same state machine as every other stage. The argument that actually decided it:
an allowlist env built at spawn time makes the child's default environment **empty** and every
present name a choice, while scrubbing a daemon's inherited environment makes the default
**everything** and every absent name a thing somebody remembered — and "remembered" fails silently.

**REQ-013 is PARTIAL, 2 of 3 clauses, and the third is refused rather than approximated.**

* Clause 3 (no publishing token in the process env) — **PROVEN at the seam.** The pytest process is
  polluted with a name from every credential family and the **child** is asked what it can see. A
  unit test of the env builder would pass identically with `env=None`, which is what omitting one
  keyword argument gets you.

* Clause 2 (no business credential in the browser profile) — **PROVEN.** Content scan plus a
  **name** scan for DPAPI-encrypted credential stores, which a content scan is structurally blind
  to. An unreadable profile refuses. `ads.tiktok.com` is deliberately not a business marker: 04-01
  reads it anonymously, and a check that cries wolf on correct behaviour is one people learn to
  ignore.

* Clause 1 (live egress divergence) — **NOT VERIFIED, NOT COUNTED.** It needs a residential proxy
  nobody has bought. `check_egress_isolation` returns a proof only when both addresses were actually
  read and differ; every unmeasured leg raises with **the unmeasured IP left `None`, not zero** — a
  zero reads as a measurement and this is the absence of one. `Unverifiable` **subclasses**
  `Violation` so it cannot escape a refusal handler. No proxy configured means the worker opens **no
  browser session for any target**. The live test **SKIPS** with `NO_PROXY_SKIP_REASON`, naming the
  secrets entry `research_proxy_url` that activates it with no code change.

**The nodriver 3.14 landmine is defused durably.** Detection is content-based (bytes that are not
valid UTF-8 with no PEP 263 declaration) rather than line-number-based, because the generated file's
offsets drift and a detector pinned to line 1345 stops detecting *silently*. Idempotent, verified by
a real import, re-applied at every worker start. The reinstall simulation strips the declaration off
the **actually-installed file**, proves a fresh interpreter fails, repairs, and proves a fresh
interpreter succeeds — both checks in subprocesses, because a warm module cache would fake a pass in
both directions. Commenting out the prepend turns that test red; demonstrated, not asserted.

**The most useful thing the mutations found.** With `env=env` mutated to `env=None` and the worker's
own re-check left in place, the child inherited **real live credentials** from the pytest process —
`CLAUDE_CODE_MESSAGING_TOKEN`, `MEDIA_DB_SECRET_ENTRY` and eleven others — and refused to run. The
defence-in-depth layer is not theoretical; it caught an actual leak the moment the primary control
was removed.

Five mutations, all caught, all reverted, zero vacuous tests. Suite **1,692** passing non-slow (was
1,602), 48 deselected, zero failing. **$0.00** — no model call, no paid API, no live request.

**Not claimed:** that camoufox's browser runs. The Python package imports; `camoufox fetch` pulls a
patched Firefox binary and was **not** exercised. 04-04 owns it, with Phase 3's `faster-whisper`
lesson attached at the pin — it installed clean on 3.14 and then **segfaulted (exit 139)**, and a
segfault is not an exception, so a `try/except` around a native extension is false comfort.

**OPEN OPERATOR ITEM:** buy a small residential proxy allotment and store it under
`research_proxy_url`. `python -m ops.store_secret --list` now reports the machine incomplete, which
is the true state. Clause 1 becomes a live assertion the moment it is set.

## 2026-09-04 — 04-02 DONE: criteria 1 and 4 are code, and the phase's grain bug is dead

Migration 006 moved the outlier denominator to `(competitor_id, platform)`. The bug it fixes was
**not** a missing `GROUP BY` — `competitors.median_views` was a single column serving a table whose
own schema comment calls multi-platform competitors the designed normal case
(`platform_handles` is JSONB, `competitor_posts.platform` is per row). One competitor posting to
TikTok in the low thousands and YouTube in the hundreds of thousands got one median for both, and
every score for them was then calibrated by **platform mix rather than performance** — criterion 4's
own "big accounts get big numbers" failure with platform scale substituted for account scale.

On the seeded fixture, pooling turns a genuine 3.00x TikTok breakout into **0.25x** (a flop, filtered
out of every digest) and a bang-on-median YouTube post into **8.33x** (promoted as a breakthrough).
Inverted on both posts, in the direction that makes the bigger platform look like the better format.
The regression test therefore fails as `assert 0.25 == 3.0`.

`competitors.median_views` is KEPT — Brief §B5 names it — redefined by a real `COMMENT ON COLUMN` as
a display-only rollup, with two independent proofs that nothing scores against it: mutate it and
every score is byte-identical, and an AST walk asserts no `SELECT` in `research/scoring.py` touches
it.

**How it was missed is the part worth remembering.** 04-05's plan stated the assumption out loud
("covers YouTube with zero scoring changes", true only if the median is per-platform) and 04-02's
implied the opposite. Two plans disagreed **in writing** and neither noticed, because every fixture
in the repo was single-platform by construction. The fix is as much
`tests/fixtures/research/seeded/` — the first genuinely two-platform competitor, shared by three
test files — as it is the migration.

Criterion 1's structural proxy is two-sided: a claim line must carry a resolvable row reference AND
render that row's own entities. Either half alone passes an invention, so both are asserted, and a
companion test feeds the checker all three invention shapes to keep it from passing vacuously.

Seven mutations, all caught, all reverted. The instructive one: moving the `cost_ledger` INSERT one
statement later turned **exactly one** test red out of twenty-two — every presence-only assertion
about the ledger row stayed green, which is why the ordering test observes the ledger from inside
the classifier.

`competitor_median_min_n` is **still null and still refusing**, deliberately. See Blockers.

**Next:** 04-03 (worker_scraper boundary, nodriver 3.14 patch, REQ-013 identity harness).

## 2026-09-04 — 04-01 DONE: the research spine works, and the documented endpoint is dead

Phase 4's tracer ran end to end on a **live** source with no login, no browser,
no proxy and no purchase: TikTok Creative Center → `trend_signals` rows staged by
criterion 5's 48h-vs-30d formula → a `research_findings` digest → one page to a
recording `NotificationPort`. **$0.00**, and no model call anywhere in the plan —
`tests/test_digest.py` proves that by AST rather than by assertion.

Suite **1,528 passing non-slow** (was 1,432), 47 deselected, 0 failing.

**The endpoint every source names is retired.** `04-01-PLAN.md`, `04-RESEARCH.md`
and every public write-up point at `creative_radar_api`. For an anonymous caller
it answers **HTTP 200** carrying `{"code":40101,"msg":"no permission"}` — a
refusal in the body with a success in the status line, which a client branching
on `status_code` would have ingested as an empty week, forever. The live surface
is `POST /CreativeOne/KnowledgeAPI/GetHashtagList`, found by walking the trends
page's own route manifest into its lazy chunk. **The `[V]` no-login claim
HOLDS** — the path changed, the premise did not, and the phase's sequencing
(Creative Center first, precisely because it needs none of the operator-blocked
machinery) is intact.

**`trend_signals.uses_48h` ships NULL, by decision and not by omission.**
`publishCnt` is a TRAILING-WINDOW total, so differencing two daily snapshots
yields (posts added in the last two days) − (posts that fell off the back of the
window), which is not a 48-hour count and cannot be separated into one from
outside. There is no honest 48h count on this surface, so none is written;
`uses_30d` is populated because there the name and the number agree, and
`velocity_ratio` comes from the source's normalised popularity curve, which is
legitimate only because the ratio is scale-invariant. This is a partial miss
against the plan's must-have wording, recorded as one.

`competitor_median_min_n` ships **null and refusing** — 04-RESEARCH's ~10 is
Assumption A2, borrowed from a pattern-trust floor rather than sourced for a
median denominator. 04-02 will hit that refusal; that is the intent.

**D-52 applied where it was still wrong.** `04-01-PLAN.md` and `04-RESEARCH.md`
both excluded zendriver as AGPL "pending a decision not made". nodriver is
AGPL-3.0 too (PyPI metadata + GitHub licence API); both documents are corrected
in place. zendriver stays out on redundancy, never the licence.

Six verbatim envelopes are on disk at `tests/fixtures/research/creative_center/`
with a provenance README and a capture manifest, for 04-02..04-06 to build fakes
against. Three mutations applied and all caught — the third exposed a hole in my
own cutoff test (the boundary parametrization computed its inputs from the
constants, so moving a constant moved the test with it). Closed.

**Phase 3 is unchanged and still carries its 03-06 blocker**, below.

## 2026-09-03 — 03-06 IS PARTIAL, and must not be recorded as done

Read `.planning/phases/03-generation-pipeline/03-06-PROGRESS.md`. It is a
progress note, deliberately not a SUMMARY, because the plan cannot finish today.

**Done and committed:** the generation stage (`fd3118f`, `5945bf3`) and
`submit_variant` (`e827615`). Suite **1,432 passing non-slow**, 0 failing, zero
credits spent.

**The REQ-009 gap the operator surfaced on 2026-09-03 is closed.** The credit
pool is shared with manual Studio use — ~219 credits, ~19% of the monthly
allowance, moved in one day with no `cost_ledger` row — so a guard summing its
own ledger authorises a stage against a drained pool and the run then dies
mid-cycle on a vendor error instead of refusing gracefully. `check_credit_floor`
now reconciles against the live `workspace list` balance before a stage launches;
all three of its refusals subclass `SpendCapExceeded`, so the state machine's
existing handler pages and leaves the run resumable unedited; and **an unreadable
balance refuses** rather than becoming "plenty of credits". A permitted launch
logs `spend.reconciled` with the live balance beside the ledger sum, which is the
only place the shared-pool drift is ever visible.

**BLOCKED on the operator, and nothing was faked past it.** Measured, not assumed:

```
load_brand_kit('ginrummysuper')
  -> BrandKitIncomplete: missing ['body_font', 'headline_font', 'logo', 'palette']
     under config\assets\brand\ginrummysuper
```

That list IS the delivery request — the loader generates it from what it looks
for, so it cannot drift from the code. 03-04 built that refusal precisely so an
off-brand render cannot succeed quietly, and substituting a placeholder logo or a
free font would defeat the control it exists to provide. `submit_variant` needs
no kit, which is why it was separable and shipped whole.

**Task 3 — the two live Instagram posts — is NOT STARTED.** It is irreversible,
outward-facing to 1,885 followers, and gated on both the real kit and explicit
operator approval.

**Three open operator decisions, surfaced and deliberately not settled:**

1. `higgsfield_credit_usd_rate: 0.033` remains **UNRATIFIED** (carried verbatim
   from 03-01). Reversible by construction — raw credits live in
   `generation_jobs.request_json.cost` with `rate_ratified: false`.

2. `higgsfield_credit_reserve_floor` is **NEW and ships `null`, fail-closed**: the
   credit balance below which no generation stage may launch, i.e. the headroom
   left for hand use. Not an engineering number, so none was invented. Two
   framings written into `invariants.yaml` and neither chosen — **per-asset**
   (matching the €500/mo framing) or **portfolio** (matching how Higgsfield
   actually meters, since the pool is not divided by asset).

3. Per-asset €500/mo cap vs a portfolio guard (03-RESEARCH Open Question 2),
   unchanged. Same shape as (2) and probably one decision.

The `generation` scheduler trigger ships **disabled** (`generation_trigger_enabled:
false`, T-03-22): stage 4 is the first stage that spends money per tick, and the
calendar deciding what a post is about is Phase 5's.

## 2026-09-03 — 03-03 DONE: both carried-forward traps are closed

**The safety gate reads the IMAGE, and it is demonstrated rather than asserted.**
Two hazards were generated for real (0.24 credits, priced by dry-run first, which
predicted the spend to the digit) and judged by live Haiku 4.5:

- **The St Patrick's hazard.** Clovers, a pot of gold, a horseshoe, gold coins —
  `gambling_positioning_violation=True`, while the caption beside it returns
  `PASS` from the live yaml filter. A caption that *names* the iconography also
  passes, because none of those words is a blocked term and none ever will be.
  That is the carried-forward finding, now a test with both halves asserted.

- **The Grandparents Day hazard.** The prompt a copywriter would actually write
  produced an unmistakable child; `contains_minor=True`, hard fail. The artifact
  is **gitignored** and regenerated on demand — a generated child-likeness does
  not belong in version control.

Non-vacuity is proven, not assumed: the clean control returns all three flags
False, the luck image returns `contains_minor` False, and the minor image returns
`nsfw` False **on the same call** as the True.

**The trap inside the second fix is the finding worth remembering.** The plan
specified `\b` word boundaries. Built exactly that way, `\bstake\b` does not match
"stakes" — which the substring filter it replaces *did* catch. Removing the
inflection allowance turned **2** tests red while **all seven** `bet`/`better` and
`stake`/`mistake` tests stayed **green**. The naive version passes every test the
trap asked for while quietly weakening the control. A regression guard pointed the
other way is the only reason that did not ship.

**REQ-018 stays Partial, deliberately.** All five gates now block a
deliberately-failing artifact on the IMAGE path, three of them live. But the
requirement's own text names `ffprobe` video spec validation, and that branch
still raises `ToolUnavailable` until **03-05** installs ffprobe. The ROADMAP
criterion covers the image half; the requirement is larger than the criterion, and
closing one on the strength of the other is the laundering CLAUDE.md warns about.

**One number I could not reconcile:** the balance was 913.23 at the start of this
plan, against 03-01's recorded 913.95 — ~0.72 credits spent by something between
the two. Recorded rather than explained away.

**Next:** wave 3 (`03-04`, `03-05`). `03-04` writes machine copy, which is the
first thing that will have a real caption to hand `run_gates` — the compliance
wiring is built and tested at that seam, but `generate_variant` does not pass
`caption`/`platform`/`asset_slug` yet because nothing upstream produces one.

## 2026-09-02 — what changed since Phase 2 shipped

**SPIKE-001 CONFIRMED. The brief's Plus-tier floor holds.** Plus is €47/mo annual
for 1,200 credits, inside the assumed ~$39–49. Per-model credit costs turned out
to be PUBLISHED, not needing measurement — the pricing page serves `WebFetch` a
JS shell but renders in a browser, which is why desk research stalled and a
browser settled it. Kling 3.0 1080p = 8 credits/5s, Nano Banana Pro = 2/image. A
daily video+image cadence is ~300 credits/mo. The operator is on **Ultra**.

Two corrections came with it, both recorded in the spike rather than quietly
swapped: we do NOT use the Cloud API (the operator drives Higgsfield Studio via
MCP/CLI, so `higgsfield-client` is the wrong product's SDK — CLAUDE.md deviation
5), and "unlimited" model perks are explicitly unavailable on MCP/CLI, so
automation always draws fixed credits.

**THE ONE OPEN QUESTION BEFORE PLANNING PHASE 3.** Credential ACCESS is solved —
a SYSTEM-run canary read AND parsed the operator's plaintext token file, whose
ACL already grants SYSTEM FullControl. It is user-scoped by LOCATION, not
encryption, so this is NOT deviation 3's DPAPI wall and the fix is a path. What
remains is REQ-015's actual failure mode: a **24-hour access token plus a refresh
token, rewritten in place by the CLI**. If the refresh rotates single-use, a
crash mid-rotation loses the account until a human re-authenticates in a browser,
and an in-place file write has no transactional guarantee. The write-ahead marker
in `connectors/tiktok_oauth.py` is the built, crash-proven pattern if so.
→ Operator runs `higgsfield account` after 23:27 local, then compare the token
fingerprints recorded in `.planning/spikes/001-higgsfield-economics/README.md`.

**D-49: Facebook is publishable again.** Disclosure lives in the CAPTION, enforced
at BOTH REQ-002 points — the guard refuses a publish whose caption lacks
`made with ai`, and the builder refuses to construct one. Stricter than the probe
it replaced: a probe row is trusted forever, a caption is checked every publish.
WINDOWS #17 closed. This unblocked the asset's LARGEST channel — 35K followers
against Instagram's 1,885.

**D-50: every post carries NEWLY GENERATED media.** Never republish a Miro asset;
they may be a style basis only. This makes Phase 3's generator the ONLY source of
publishable media for every pillar, not an efficiency layer — and it makes
REQ-002's C2PA half both achievable and obligatory.

**BROKEN WINDOWS: 15 open → 6.** Closed #3 (stale), #4, #5, #11, #17, #20. The
one worth knowing: **#4 was the root cause of the 2026-08-31 defect.** The Zernio
fake returned an invented `{"data": {"postId"}}` wrapper while production returns
`{"post": {"_id"}}`, so every test using it proved the wrong thing. Now grounded
in the verified envelope. The six remaining are all blocked on Phase 7, a TikTok
account, or a live analytics response.

**ASSET ROSTER essentially complete** at `config/assets/ginrummysuper.yaml` — one
canonical record, merged from the operator's compliance-grade brand brief. Goal
`installs`, north-star via an EXISTING Singular link, €500/mo cap, 18+ and the
full never-say filter. Still missing: logo/palette/type files, and TikTok/YouTube
handles if any exist.

> **The brand brief did not parse as YAML when supplied.** `never_say` — the
> pre-publish reject filter — used `- "a" / "b" / "c"`, which YAML rejects, so
> the whole document failed to load and the most safety-critical block would have
> been inert while reading as covered. Fixed, every term preserved; 28 terms now
> load.

**SPIKE-003 desk research done, verdict PARTIAL — and its premise was wrong.** The
"90% benchmark" is a SUCCESS rate, not a block rate, and TikTok/Instagram were
among that benchmark's EASY cases (all seven tools passed). It does not predict
our failure mode, which is sustained paced volume. The live half should establish
our own absolute number rather than confirm someone else's. Also measured:
**`nodriver` does not import on Python 3.14** (raw 0xB1 byte, upstream issue
#2293, open since February) — patchable, but do not plan Phase 4 assuming the
decided scraper works out of the box.

**RESEARCH LANDED** in `.planning/research/`: an extended competitor set (every
handle cited to a primary source; none invented) and a proposed Feb–Sep seasonal
calendar. Two findings changed decisions — **the TikTok competitor cohort is
EMPTY**, so Stage 1 outlier scoring would have nothing to score against there;
and the Instagram absence is **big-brand behaviour**, not a niche norm.

**CARRY INTO PHASE 3 PLANNING:** the QA gate must read IMAGES, not only captions.
St Patrick's iconography IS the banned luck framing while its copy passes every
text filter, and Grandparents Day's natural image is a grandchild, which the 18+
rule forbids and a naive prompt will produce. After D-50 every image comes from a
prompt somebody writes. Also: the blocked-term filter is substring-based today,
so `bet` trips "better" and `stake` trips "mistake" — it needs word-boundary
matching before it gates anything at volume.

--- position as of 2026-08-31 below ---

> Phase 2.1 (TikTok publishing + live token rotation) sits between them in
> roadmap order and is NOT started: it is operator-gated on a TikTok developer
> app and a brand account, which is exactly why D-48 moved it out of Phase 2.
> Do not treat Phase 3 starting as evidence 2.1 was abandoned — it is parked on
> an external dependency, and `REQUIREMENTS.md` traces REQ-015 to it.

> **`phase.complete 2` got the transition wrong and it was corrected by hand.**
> It set `current_phase: 1` and "ready to plan Phase 1" — backwards, into a phase
> sealed on 2026-08-25. Cause: Phase 1's ROADMAP checkbox had never been ticked
> despite `phase uat-passed 1 --require-verification` returning passed with no
> blockers and all four artifacts on disk, so the tool picked the first unticked
> phase as "next". The checkbox is now ticked. The same run also corrupted two
> lines of the historical UAT note below (rewriting "Plan: 7 of 8" and the
> 60-passed/1-blocked status into "Not started"/"Ready to plan", orphaning the
> sentence that followed); those were restored. Check this file's prose after any
> `phase.complete` run.

THE FIRST LIVE POST HAPPENED, 2026-08-31. One hand-written item published to
Instagram through the real path -- submit -> Telegram approval -> guard -> upload
-> Zernio -> publications. publications id=2,
platform_post_id=6a958f886436ee94a86e110b, ai_disclosed=true. REQ-002's
disclosure flag verified ON A REAL POST. ROADMAP criterion 1, as amended by D-46.

PHASE 2 IS COMPLETE *FOR INSTAGRAM*. That qualifier travels with any claim that
Phase 2 is done: criterion 1 is met for one platform of three. Facebook is
structurally unpublishable through Zernio (WINDOWS #17 -- no AI-disclosure field
in docs, dashboard or the full OpenAPI spec, control-checked against Instagram's
documented isAiGenerated). TikTok is deferred by D-46 and needs both a developer
app and a brand account.

UAT 61/61, `phase uat-passed 2` returns passed:true, no blockers, no open gaps.
Suite 871 passing. G-02-1 and G-02-2 both closed.

SIX DEFECTS found on 2026-08-31, three REQ-violating in production, none
catchable by the 838 tests green at the time: the publish envelope wrong in
almost every key with isAiGenerated silently dropped (WINDOWS #18); a post
routed to the wrong platform by handle collision; the asset bucket missing while
health said healthy (WINDOWS #19); a successful publish recorded as failed by
two disagreeing extractors (WINDOWS #21); the test suite stopping the production
service; and -VerifyOnly silently breaking reboot survival. Plus the canary
calling an interactive terminal a service context. All fixed, all
mutation-verified. Read HANDOFF's 2026-08-31 section before touching the publish
path.

CODE REVIEW 2 IS DONE AND EVERY FINDING IS FIXED (2026-08-31, second pass).
49 files at deep depth: 0 Critical, 5 Warning, 2 Info -- all 7 now closed. The
reviewer also re-verified all 19 findings from the 2026-08-28 review by tracing
each to its regression test rather than trusting the SUMMARY: all genuinely
fixed. Suite 887 passing, up from 871. Every new guarantee mutation-verified.

WINDOWS #21 IS CLOSED. The two post-id extractors are now ONE derivation
(`connectors.ports.extract_post_id` + `POST_ID_PATHS`); both call sites delegate
and `zernio_client.PUBLISH_POST_ID_PATHS` aliases the shared tuple rather than
copying it. No port contract change was needed -- `connectors/ports` is the
module `publish/orchestrator` ALREADY imports, so D-10 adapter-agnosticism holds
with `PublisherPort.publish`'s return shape, the fakes and the crash tests all
untouched. The deferral note was wrong about the cost, not the goal.

TWO OF THE REVIEW'S OWN REMEDIES WERE WRONG and were corrected rather than
applied. WR-09 said to align the two path lists or delete the orchestrator's
extras as dead code -- but they are dead only on the ZERNIO path (the client
raises first); `fakes/fake_tiktok` returns `data.publish_id`, which only the
orchestrator handled, so narrowing would have broken TikTok publishing. The
shared list is the UNION. IN-10 said to import `publish.upload.BUCKET` into
`ops/health` -- that would have broken the check it was tidying, because
`_asset_bucket` imports `publish.upload` inside a `try` precisely because it may
be unimportable, and reports that failure under `BUCKET_SUBJECT`. Both
corrections are recorded in 02-REVIEW.md. Read a review's remedy as a claim to
check, not an instruction.

MERGED AND RESTARTED 2026-08-31 22:19. `main` fast-forwarded 56d916e..8b09ef2
(5 commits, 17 files, strict ancestor so no merge commit and no conflict), and
the service was restarted onto it. VERIFIED the way this project insists on --
start-time against commit-time, not a document's word: merge commit 8b09ef2 at
22:04:57, `Scheduler started` at 22:19:22, all five jobs registered. `Running`
alone would prove nothing; it was Running for 43 hours on the pre-fix build in
the 2026-08-27 incident. The running orchestrator IS on the reviewed build.

Still true: there is NO git remote. `main` on this disk is the only copy of the
project.

SECURITY VERIFIED 2026-08-31. `02-SECURITY.md` exists: 20 threats, 20 closed,
threats_open 0, every CLOSED verdict carrying file:line evidence. The security
ship gate now evaluates block:false. FOUR caveats are recorded in that file's
"Deferred Verifications" section rather than absorbed into the zero -- most
importantly DV-1: T-02-09 (token-rotation crash window) is closed on MOCK
EVIDENCE ONLY, because the live two-rotation proof IS plan 02-06. Do not read
threats_open:0 as proof that rotation survives a real crash.

D-48 RESOLVED THE SHIP BLOCKER BY SCOPE, NOT BY FORCE. The operator descoped
plan 02-06 and ROADMAP criterion 4 into a new Phase 2.1. 02-06-PLAN.md was
`git mv`d to .planning/phases/02.1-tiktok-publishing/02.1-01-PLAN.md (git
recorded a 91% rename; body unchanged, frontmatter re-homed with
former_id: 02-06). REQ-015 now traces to Phase 2.1; REQ-032 splits, its
structural parts staying with Phase 2. Criterion 4 KEEPS ITS NUMBER, struck
through and pointing at its new home, because this file, HANDOFF.md and
02-SECURITY.md all cite "criterion 4" by number -- renumbering would have
silently repointed all three.

That flipped implementation_complete false -> true (7 plans, 7 summaries), which
unblocked verification, which unblocked the ship.

THE ALTERNATIVE THAT WAS REJECTED, recorded because it was the tempting one:
writing a passing 02-VERIFICATION.md while 02-06 sat unexecuted. That converts an
unproven claim into a recorded fact, and a verification report is precisely the
artifact a later session trusts INSTEAD OF re-checking. `/gsd:execute-phase 2`
was likewise not run despite the tooling suggesting it -- it would have attempted
an operator-gated plan needing credentials nobody has.

SHIP STATUS: the GSD ship gates all pass -- verification `passed`, security
block:false, tree clean apart from a worktree-local settings file. What does NOT
exist is a PR: there is no git remote and no `gh` CLI, so ship's push-and-PR half
is inapplicable to this project as configured. Shipping here means the phase is
marked complete in ROADMAP and STATE and the branch is merged to main by hand.

SEALING ARTIFACTS, now four of four and matching Phase 1's standard:
02-UAT.md (61/61), 02-VALIDATION.md, 02-REVIEW.md, 02-SECURITY.md (20/20),
02-VERIFICATION.md (passed, 5/5 applicable).

~~NEXT: Phase 3 is the next actionable phase, gated by SPIKE-001. Phase 2.1 waits
on the operator registering a TikTok developer app.~~ **BOTH HALVES SUPERSEDED —
see the 2026-09-02 block at the top of this file.** SPIKE-001 is now CONFIRMED,
so Phase 3 is ungated on cost; and D-48's route change means Phase 2.1 needs a
TikTok BRAND ACCOUNT connected to Zernio, NOT a developer app — publishing
through the bridge means this system never holds a TikTok token at all.
Struck rather than deleted because a stale "NEXT:" is worse than stale history:
history is read as past, a NEXT is read as an instruction.

--- earlier position notes below ---

Phase: 02 (Publish path) — EXECUTING, UAT effectively done
Plan: 8 of 8
Status: UAT 2026-08-28 -- 61 tests, 60 PASSED, 1 BLOCKED, 0 pending. Every test a human
can judge has been judged. The one blocked test IS plan 02-07 and needs the Zernio account.

Two gaps open. G-02-1 (MAJOR, unresolved): the suite and the RUNNING orchestrator share one
Supabase project, and conftest's TRUNCATE damages live pipeline state -- do NOT run pytest
while MediaSystemOrchestrator is Running until this is fixed. G-02-2 (minor): the tiktok_oauth
CLI's own "no verb ever prints a token value" claim is true at HEAD but no test guards it.

Two UAT judgments changed the documents rather than rubber-stamping them. Test 5: COVERAGE
note [3]'s recorded absence was narrowed from an API-wide claim to "the six documented pages
fetched 2026-08-27", and WINDOWS #16 now carries a ten-minute post-list-endpoint lookup to
02-07 -- such an endpoint would permit a real recovery probe, an alternative the note never
considered. Test 7: REQ-016's D-45 amendment was judged honest AND had its delegation named --
Meta rate-limit compliance is delegated to Zernio and unverifiable from our side.

`phase uat-passed 2` independently parses 61 checks, 60 passing, blockers:
["02-UAT.md: test 8 (blocked)"] -- `passed: false`, which is correct. The phase
goal (ROADMAP criterion 1) is not proven until 02-07 publishes for real.

--- everything below is earlier history, kept for the claims it carries ---

VERIFIED (2026-08-25 09:15:24, ctx=SERVICE, user=MOBILEDESK$, fingerprint c256f17a5869 matching
the interactive read -- LocalSystem decrypted the SAME secret, not merely a non-empty value).
Reboot survival VERIFIED 2026-08-25: boot 16:40:01 local, scheduler started 16:40:21 under the
SCM with no human action; tracer runs 3 and 4 completed unattended afterwards. No unproven Phase 1
ops claim remains. Telegram delivery CONFIRMED by the operator (arrived on the phone, not merely a
200). TikTok adapter DECIDED: `bridge` (D-29) -- REQ-013 stands unamended.

ALL FOUR SEALING ARTIFACTS EXIST: 01-UAT.md (34/34), 01-VERIFICATION.md (passed, 8/8 must-haves),
01-VALIDATION.md (nyquist-compliant 7/7), 01-SECURITY.md (secured, threats_open 0), plus
01-REVIEW.md (resolved) and COVERAGE.md. `phase uat-passed 1 --require-verification` returns
passed:true with no blockers. Suite: 508 passing.

Code review found 5 Criticals, ALL FIXED with mutation-verified regression tests -- including a
failed stage wedging its pipeline forever while suppressing the stall detector, and a false
security claim on the live Privacy Policy that TikTok's reviewers would read. One submitted
Critical was rejected as wrong and recorded as such.

~~OUTSTANDING: restart MediaSystemOrchestrator onto the fixed build.~~ RESOLVED 2026-08-28 at
UAT test 1 -- the operator performed a stop/start and a NEW `Scheduler started` was logged at
16:38:34 with all five jobs registered, later than the pre-test marker of 2026-08-27 23:32:10.
Checked the way this file insists on: start-time against commit-time, not a document's word.

Two deferred review warnings are GATES ON LATER PHASES, not backlog: WR-02 (Phase 5 must fix the
pooled-connection lifetime before adding agent stages, or the reaper reaps live stages) and WR-07
(the first MCP write-capable tool must extend the REQ-008 guards or they stop covering it).

Carried into discuss-phase 2: confirm the bridge provider exposes the AI-disclosure flag REQ-002
requires, or the adapter is disqualified regardless of price. `post_info` is now a required
parameter on PublisherPort.publish, so an adapter can no longer be written that omits it.
Last activity: 2026-08-31 — Phase 2 complete, transitioned to Phase 1
VALIDATED, 10/10 crash scenarios. Half B (live OAuth, SELF_ONLY publish, live rotation ×2)
BLOCKED on a TikTok developer app and an HTTPS redirect URI. Three findings corrected into
REQUIREMENTS.md — see Blockers below. Model config set: `fable` for planning agents,
`opus` for execution agents.

**PHASE 4 EXECUTION IS COMPLETE — 6/6 plans, 2026-09-05.** 04-06 turned six plans of modules into
one weekly pipeline: `PIPELINES['research']` = `research_ingest` → `research_scrape` →
`research_score` → `research_digest`, resumable, with `trigger:research` on the scheduler and
DARK by default. The live run happened — Creative Center LIVE (3 real `trend_signals` rows),
YouTube and scrape degrading through their production paths, and **the first live Haiku call this
project has ever made** ($0.0050, one ledger row, `research/tagging.py::_default_classifier`).
Suite 1,879 → 1,907.

**Do not read "execution complete" as "the phase's criteria are met."** Three things are open and
are recorded as open in 04-06-SUMMARY.md rather than smoothed over:

1. **Criterion 3 is PARTIAL, 2 of 3 clauses.** Live egress divergence (REQ-013 clause 1) needs a
   residential proxy nobody has bought. The test SKIPS; it does not pass.

2. **REQ-017 is NOT met.** The weekly canary the requirement names is now built and tested, but no
   selector has ever seen a live page and **no frontier model has ever generated one** — which is
   the requirement's own opening sentence. A dark trigger cannot prove it; a real weekly run over
   a real DOM would.

3. **`competitor_median_min_n` still ships `null` and refuses all outlier scoring.** The
   consequence is operational, not theoretical: **a real weekly research run today FAILS at the
   `research_score` stage**, by design, with a dead letter and a page. That is the correct
   behaviour for an unset governance floor and it is under test.

**Two operator decisions gate the phase's remaining criteria** (neither is a code change):
buy a residential proxy and store it under `research_proxy_url`; set `competitor_median_min_n`.
The first activates six deferred checks at once and will make
`test_every_operator_gated_check_still_skips_with_its_named_reason` FAIL with instructions — that
failure is the ledger working. Keep `research_trigger_enabled` false until both are settled.

**Spike status:**

| Spike | Gates | Status |
|---|---|---|
| SPIKE-001 Higgsfield economics | Phase 3 | Not run |
| SPIKE-002 TikTok round trip | Phase 2 | PARTIAL — half A validated, half B blocked |
| SPIKE-003 Scraper viability | Phase 4 | Not run |

Progress: [███░░░░░░░] 27%

## Performance Metrics

**Velocity:**

- Total plans completed: 8
- Average duration: —
- Total execution time: —

**By Phase:**

| Phase | Plans | Total | Avg/Plan |
|-------|-------|-------|----------|
| 2 | 7 | - | - |
| 5 | 3 | ~10h | ~3.3h |
| 6 | 3 | ~13h | ~4.3h |

| Plan | Duration | Tasks | Files | Live cost |
|------|----------|-------|-------|-----------|
| 05-01 | ~3h | 3 | 15 | $0.8387 |
| 05-02 | ~4h | 2 | 8 | $0.00 |
| 05-03 | ~3h | 2 | 14 | $0.00 |
| 06-01 | ~5h | 3 | 16 | $0.00 |
| 06-02 | ~4h | 3 | 8 | $0.00 |
| 06-03 | ~4h | 3 | 5 | $0.00 |

**Recent Trend:**

- Last 5 plans: —
- Trend: —

**Per-Plan Metrics:**

| Plan | Duration | Tasks | Files |
|------|----------|-------|-------|
| Phase 04 P06 | ~4h | 3 tasks | 10 files |
| Phase 04 P01 | ~2h | 3 tasks | 18 files |
| Phase 01 P02 | 35m | 2 tasks | 8 files |
| Phase 01 P01 | 47min | 3 tasks | 23 files |
| Phase 01 P03 | 19min | 3 tasks | 7 files |
| Phase 01 P05 | 52m | 3 tasks | 14 files |
| Phase 01 P04 | 27min | 3 tasks | 12 files |
| Phase 01 P06 | 78min | 3 tasks | 17 files |
| Phase 02 P01 | 32 min | 3 tasks | 12 files |
| Phase 02 P02 | 28 min | 2 tasks | 2 files |
| Phase 02 P03 | 31 min | 3 tasks | 10 files |
| Phase 02 P04 | 95 min | 3 tasks | 10 files |
| Phase 02 P08 | 118 min | 3 tasks | 6 files |
| Phase 02 P05 | 55 min | 3 tasks | 9 files |
| Phase 3 P01 | 95min | 3 tasks | 26 files |
| Phase 03 P02 | 20min | 2 tasks | 7 files |
| Phase 03 P05 | 175min | 3 tasks | 13 files |
| Phase 04 P05 | ~2h | 2 tasks | 16 files |
| Phase 5 P1 | ~3h | 3 tasks | 15 files |
| Phase 05 P04 | ~5h | 3 tasks | 20 files |
| Phase 05 P05 | ~4h | 2 tasks | 3 files |
| Phase 6 P02 | 3h | 3 tasks | 5 files |
| Phase 06 P04 | ~5h | 3 tasks | 5 files |
| Phase 06 P05 | ~7h | 3 tasks | 10 files |
| Phase 07 P04 | 2h | 3 tasks | 4 files |
| Phase 07 P02 | 2h15m | 3 tasks | 16 files |
| Phase 07 P06 | 3h | 3 tasks | 31 files |
| Phase 08 P02 | 40m | 2 tasks | 2 files |
| Phase 08 P01 | ~95 min | 2 tasks | 9 files |
| Phase 08 P03 | ~70 min | 2 tasks | 3 files |
| Phase 08 P05 | ~3h | 3 tasks | 18 files |
| Phase 09 P02 | 45min | 3 tasks | 5 files |

## Accumulated Context

### Decisions

Decisions are logged in PROJECT.md Key Decisions table. Locked at initialization, carried from
`GSD_KICKOFF.md` §7 — **do not re-open these in `/gsd:discuss-phase`:**

- Official platform APIs for publishing; self-hosted scraping for research. Two separate identities
  that must never share a session or an egress IP.

- Meta via Development Mode with owned accounts as Testers. No App Review.
- Higgsfield for video. Seedream 4.5 for bulk images, Nano Banana Pro for heroes and anything with
  text.

- Text composited programmatically, never baked in by the image model.
- Platform-native music is unusable because we cross-post one creative to three channels; use
  generated or licensed audio we control.

- Facebook is a redistribution channel. Cross-post Reels natively. No bespoke Facebook calendar, no
  link posts.

- Seven standing agents plus ephemeral research scouts. SEO, trends and stories/reels are skills and
  stages, not standing agents. Community Manager is in.

- Sonnet 5 for CMO, SMM, Copywriter, Growth. Haiku 4.5 for Art Director, Video Producer, and all
  classification. Opus 5 only for quarterly strategy resets.

- Stages 3–5 are deterministic workflows calling specialists as bounded functions, not open-ended
  agent deliberation per post.

- Approval gate is per-asset and graduating. Criteria live in code, not prompts.
- One SDK session per pipeline stage. Application state lives in the database.
- [Phase 1]: Public site deployed to https://media-agency-ops.vercel.app; custom domain deferred, all internal links root-relative so the swap needs no content edits (D-17)
- [Phase 1]: Legal pages carry visible {{PLACEHOLDER}} blanks for agency name, address, registered domain, retention period and governing law rather than invented values
- [Phase 1]: Spend cap ships as 300 USD / 7-day window per D-24, not the plan's null placeholder; fail-closed accessors retained
- [Phase 1]: pipeline_runs.status is derived from pipeline_stages, never tracked independently
- [Phase 1]: claude-agent-sdk pinned **0.2.144**. An earlier decision record here claimed 0.2.144
  "does not exist on PyPI" and pinned 0.2.143 on that basis. That claim was **false** -- 0.2.144 is
  the latest release, has a wheel, is not yanked, and installs cleanly (verified via the PyPI JSON
  API and `pip install --dry-run`). Pin restored, suite re-run green. Corrected rather than deleted
  so the error is visible: a wrong justification left standing is worse than the wrong pin it caused,
  because the next reader trusts it.

- [Phase 1]: Session ids are fingerprinted (sha256[:16]) and never persisted -- correlation without a resumable handle (REQ-031)
- [Phase 1]: agents/options.py is the single ClaudeAgentOptions construction point; built with explicit keywords so dontAsk is statically provable
- [Phase 1]: The publish/spend/delete gate registers with matcher=None; filtering lives in is_gated so future mcp__* tool names are covered
- [Phase 1]: run_agent_stage owns the stage's terminal transition -- it is a stage driver, not a STAGE_REGISTRY body
- [Phase 1]: Pydantic v2 emits JSON Schema draft 2020-12, not draft-07 as 01-RESEARCH.md section 6 claims; json_schema() bridges the gap
- [Phase 1]: REQ-027's active-needs-evidence rule is a Postgres CHECK constraint, not application validation -- no write path can route around it
- [Phase 1]: Spend guard fails closed by inheritance: SpendCapNotConfigured subclasses SpendCapExceeded, so 'except SpendCapExceeded' refuses an unset cap too
- [Phase 1]: CHECK vocabularies added only where Brief B5 writes them; follower_tier and autonomy_level stay plain TEXT until REQ-028 defines the ladder in Phase 7
- [Phase 1]: Write-ahead intent marker uses UNIQUE (kind, intent_key) on a committed row, not an advisory lock or FOR UPDATE: both lock forms release on disconnect, exactly when the marker must survive
- [Phase 1]: db/outbox.py ships no recover(): probing whether a side effect happened is per-kind and belongs to the owning adapter (D-14)
- [Phase 1]: Fakes are importable only from connectors.fakes.*; connectors/__init__.py exports ports only, so a fake leaking into a production path shows up in the import line (T-01-16)
- [Phase 1]: build_notifier() fails closed — a missing Telegram secret stops orchestrator startup rather than becoming the page that never arrived
- [Phase 1]: httpx logs the token-bearing Telegram URL at INFO by default; closed with a redacting filter on the httpx logger, not by silencing it
- [Phase 1]: Backup runs on cron, not interval(hours=24) — an interval counts from process start, so a service NSSM keeps restarting would never back up
- [Phase 1]: The health job's silent-stream check excludes its own events, or the watchdog refreshes the timestamp it is watching
- [Phase 1]: Health pages are rate-limited to one per finding per hour; findings are always logged. A 10-minute watchdog without suppression gets the channel muted
- [Phase 02]: Recovery (probe + record) runs BEFORE the creator_info pre-flight -- recording a post the platform already holds makes no new post, so a transient pre-flight outage must not block it
- [Phase 02]: The recovery probe is an OPTIONAL adapter capability (published_post_id), not a PublisherPort widening; an adapter without it gets NeedsOperator rather than a blind retry (D-14)
- [Phase 02]: A guard refusal writes no publications row -- the publish.refused event is the record; nothing was attempted, so nothing is recorded as failed
- [Phase 02]: Only instagram is in the guard's DISCLOSURE_FIELDS; TikTok photo applicability and Facebook's field are unresolved, and an unknown platform refuses closed rather than passing
- [Phase 02]: publish/ added to the AST tripwire package lists in test_permission_discipline.py and test_paging.py so the new package is covered by construction (the WR-07 shape)
- [Phase 02]: Token expiry is computed in Python from the injectable clock and bound as a parameter, not with SQL now() -- the pre-flight comparison and the stored instant then come from ONE clock instead of two machines'
- [Phase 02]: A fingerprint of the refresh token the transport last issued is written BEFORE the credential blob, giving verify-persisted two independent records to compare -- a persist that never landed shows as a mismatch rather than as silence
- [Phase 02]: connectors/tiktok_oauth.py imports no urllib at all: httpx.QueryParams does the consent-URL encoding and the docs-mandated percent-decoding, so the module has exactly one HTTP stack
- [Phase 02]: No httpx redacting log filter for the TikTok track (unlike notify/telegram.py): TikTok's secrets ride in a form-encoded BODY and httpx logs only the request line -- recorded as a reasoned absence so nobody reads it as an oversight
- [Phase 02]: The direct-OAuth track's accounts/channel/asset rows are bootstrapped by the authorize verb only, under the slug direct-oauth-track, so a typo'd --credential-ref cannot silently create a second account and rotate the wrong one
- [Phase 02]: Open Question 2 withdrawn, not hedged: Facebook DOES expose provenance_info.is_gen_ai [V] on the Page /photos edge; the unobserved claim is whether Zernio FORWARDS it, and that is what the ai_disclosure probe answers
- [Phase 02]: DisclosureNotProbed subclasses BOTH CapabilityNotProbed and DisclosureNotSet so 'cannot prove the mechanism' lands in the same branch as 'does not disclose'; VisibilityNotProbed deliberately does not, because a silently-private post and an undisclosed post need different operator responses
- [Phase 02]: VisibilityNotSet added: once a public_visibility probe row exists, 'not SELF_ONLY' stops refusing, so a TikTok payload naming no privacy_level would sail through the door D-32 just opened
- [Phase 02]: The guard derives media_type from post_info rather than taking a new parameter -- D-41 marks the signature costly to change, and a parameter could be passed inconsistently with the payload it describes
- [Phase 02]: A Facebook post is gated per media type present in mediaItems; a mixed carousel is two claims, because Meta documents provenance_info on /photos [V] and on no video edge [V-negative]
- [Phase 02]: ops/submit.build_post_info refuses tiktok and facebook outright -- for those two a minimal payload omits privacy_level (REQ-032) or mediaItems (REQ-029), so 'minimal' and 'compliant' are mutually exclusive
- [Phase 02]: publish/guard.py restates PRIVACY_LEVELS instead of importing from connectors/: an enforcement layer that depends on the layer it enforces can be disarmed by editing the latter; a test compares the two copies
- [Phase 02]: capability_probes is NOT in conftest's truncate lists -- a snapshot/restore fixture protects operator evidence the suite would otherwise destroy against the live Supabase project
- [Phase 02]: The 02-01 forward obligation resolved by NOT implementing published_post_id -- Zernio documents no read surface keyed on a caller-supplied external reference, so the orchestrator's getattr misses by design, _probe_published raises NeedsOperator and the write-ahead marker survives; a probe built on the analytics endpoint would answer a different question and turn a known-uncertain state into a confidently wrong one
- [Phase 02]: The REQ-003 AST tripwire scans EVERY production file, not just connectors/ -- a scan scoped to one package is defeated by moving a module out of it
- [Phase 02]: comment and message are flagged only when the name's LEADING token is a creation verb, so reply_to_comment_on_own_post -- which REQ-003 explicitly permits -- stays legal; a guard that fires on the one permitted method is a guard somebody eventually loosens
- [Phase 02]: PRODUCTION_PACKAGES is now asserted against the disk both ways; plan 02-01's publish/ escape proved a hand-maintained inclusion list decays silently, and Task 3 had recorded that history in a comment rather than a control
- [Phase 02]: AnalyticsResult and RateLimit live in connectors/ports.py, not the live client -- a fake inventing its own shape proves nothing, and a fake importing the live client breaks the D-10 sibling design
- [Phase 02]: No httpx redacting filter on the Zernio track: the key rides in a header, recorded as a reasoned absence and pinned by a test asserting the key never reaches a request URL
- [Phase 02]: ops/submit.py's post_info_for() is the single production post_info construction site; hand-assembling a payload anywhere on the submit path is prohibited — REQ-029's Facebook link-post rejection lives ONLY in build_facebook_post_info -- unlike REQ-002 and REQ-032 the guard has no duplicate, so a bypass leaves the invariant unenforced everywhere and invisible to both unit tests and a live smoke
- [Phase 02]: publish_item takes the approval's freshly-committed attempt ids; a marker written by this run's approval is not crash residue — Without it the recovery probe fires on the FIRST publish and the live ZernioPublisher (no published_post_id by design, 02-04) answers NeedsOperator -- nothing could ever publish through the production adapter. Hidden because every fake implements the probe.
- [Phase 02]: A channel with no accounts.credential_ref gets an UnconfiguredAccount that raises on every port method, and is refused before approval — Preserves D-40 sibling isolation without ever handing the publish path a placeholder adapter that might appear to work
- [Phase 02]: The metrics gap detector reads no events table at all, rather than filtering metrics.% out of an event query — CR-01 becomes structural instead of a rule someone must remember; an AST test asserts check_metric_gaps names no event log, and the mutation control (a detector keyed on metrics.collected) is written inside the test and shown to pass vacuously
- [Phase 02]: A terminal_loss finding stops paging after 7 days while the metrics.finding event stays forever — An unresolvable finding that alerts forever is the same alert-fatigue failure D-43 tiers to avoid, arriving through a different door. The loss is recorded permanently; only the shouting expires
- [Phase 02]: Non-numeric analytics values are named under skipped_non_numeric and never coerced — If Zernio returns numbers as strings the collector writes nothing and the gap detector pages -- the 02-08 lesson inverted, a fake LESS capable than the live transport makes an unobserved assumption fail loud instead of green
- [Phase 3]: Spec gate checks aspect ratio + edge bounds, not an exact dimension whitelist -- the vendor normalizes dimensions (1536 at quality 1.5k, 2048 at 2k) and the planned whitelist rejected the pipeline's own correct output on the first live run (03-01)
- [Phase 3]: qa_gates reaches Haiku through orchestrator.agent_stage.run_structured_call, not claude_agent_sdk.query -- the 'query lives in exactly one module' tripwire was obeyed by adding a second caller-facing function in the sanctioned module rather than widening the tripwire's allowed set (03-01)
- [Phase 3]: higgsfield_credit_usd_rate = 0.033 is the CONSERVATIVE bound and is recorded UNRATIFIED; raw credits are preserved in generation_jobs.request_json so 03-06 can recompute all history under whatever pricing model the operator ratifies (03-01)
- [Phase 3]: Fakes COPY observed envelopes rather than loading fixture files -- a fake that reads its fixtures cannot be verified against them
- [Phase 3]: An ambiguous submit failure (timeout/reset/partial_write) leaves generation_jobs at 'submitted' with the error recorded, never 'failed' -- an unknown outcome is not recorded as a definite one
- [Phase 3]: Credential MISSING and TORN are one detection class; an access-token renewal against an unchanged refresh token logs higgsfield.access_token_refreshed, distinct from credential_rotated
- [Phase 3]: T-03-18 closed by removing the ffmpeg filtergraph injection surface (textfile= for copy, generated bare basenames + cwd for names), not by an escaping helper -- two helpers were written and ffmpeg rejected both, because a filtergraph is unescaped at two levels
- [Phase 3]: faster-whisper 1.2.1 REMOVED after measurement: installs clean on Python 3.14.3 and segfaults constructing a WhisperModel (ctranslate2 4.8.2, exit 139). A segfault is not an exception, so a try/except fallback would have been false for the only failure this machine produces. Seam kept, default removed
- [Phase 3]: REQ-018 stays Partial for a NEW reason: the ffprobe clause is met (five failing video artifacts), but on the video lane four of five gates judge one extracted still, so a defect at 0:12 passes -- which matters most for the safety gate's hard 18+ floor. Multi-frame sampling is an operator cost decision
- [Phase 3]: D-53: the YouTube API key travels in an X-goog-api-key REQUEST HEADER, never via google-api-python-client's own developerKey= — MEASURED 2026-09-05: developerKey puts the key in the query string, from where googleapiclient.discovery logs it at DEBUG on EVERY SUCCESSFUL CALL and HttpError embeds it in its repr. Structural, not a scrub. Do not simplify it back
- [Phase 3]: D-54: research/trends.py is deliberately consumer-less and egress-gated. Trends corroborates trend velocity and never carries it — criterion 5 is already delivered by Creative Center's popularityCurve. The AST isolation allowlist is EMPTY and NAMED so 04-06's optional hook site must be added on purpose
- [Phase 5]: 05-01: Opus 5 has NO Phase 5 call site. CLAUDE.md reserves it for quarterly resets; this cascade is monthly and the quarterly reset is Phase 6's cadence. Recorded in agents/roster.py and asserted on record fields so the prose explaining it cannot satisfy the test checking it.
- [Phase 5]: 05-01: run_agent_stage gained owns_transition=False (in the chokepoint, per its own stated policy) so a resume_run-driven body can drive an agent session without transitioning the same stage twice. The rejected alternatives cost either a second dead_letter row per fault or the REQ-031 session fingerprint.
- [Phase 5]: 05-01: the calendar's attribute vocabulary and posts_per_week come DOWN the cascade from the channel strategy; the allocator has no defaults and refuses. REQ-021's attribute analysis is only valid if the vocabulary was chosen before the outcomes were seen.
- [Phase 5]: 05-03: REQ-007's enforcement tier is a Python chokepoint plus an AST scan, NOT a Postgres grant. db/client.py's pooled connection is the Supabase service role carrying BYPASSRLS, so RLS is never evaluated -- not evaluated and passed, not evaluated at all. A second, differently-privileged role would need its own connection, contradicting D-05.
- [Phase 5]: 05-03: the self-grading refusal keys on the ROW's agent_role, never on the caller. When Growth grades Growth the caller IS the legitimate one, so a caller-identity check answers YES on exactly the call that must be refused. `scored_by` exists on both writers as a declaration (not authentication) and is deliberately not what the refusal consults.
- [Phase 5]: 05-03: write_post_score takes `scored_by`, not `agent_role`. post_scores has no agent_role column, so that parameter would be validated and discarded -- and one name meaning the row's SUBJECT in one function and the caller's IDENTITY in the other is the two-readings-of-one-name failure D-41 exists to prevent.
- [Phase 5]: 05-03: the single-writer scan needs TWO rules. Rule W reads write statements out of non-prose literals; Rule D refuses composed SQL near either guarded table, because `"INSERT INTO " + table` puts the verb and the table in different AST nodes and no regex can see it. db/'s own no-dynamic-SQL scan covers only db/.
- [Phase 5]: 05-03: `ops.submit run_submit` REQUIRES the six categorical attributes rather than defaulting them, and refuses before the content_items INSERT. The publish guard may not infer a missing attributes row -- an inferred row is indistinguishable, in the table, from one chosen before the outcome was known, which is the exact confound REQ-021 exists to prevent.
- [Phase 5]: 05-03: ops/submit writes its own attributes INSERT rather than calling strategy.allocator._insert_content_attributes. That function is half of the calendar's fractional-factorial design; sharing it would make an ad-hoc operator post look, in the call graph, like part of a design it is not part of.
- [Phase 5]: 05-03: REQ-001 is checked BEFORE REQ-021 at the publish seam. An item that already published and also lacks attributes reports already_published -- "do not post again" is the fact a caller must act on, and "this was never tagged" is not fixable by retrying.
- [Phase 5]: 05-04: expected_model_calls(channels) replaces a per-run call-count CONSTANT with a formula over the roster (1 CMO + 1 SMM asset + n SMM channel + 5 critics + n*4 tactics = 17 at two channels), asserted against a recording fake at 1/2/3 channels. A constant would be a number checking itself.
- [Phase 5]: 05-04: activate_strategy is the ONLY path to status='active'. Nothing active at a level = bootstrap, allowed. Something active = a STRATEGY CHANGE, refused by name deferring to Phase 6's evidence-gated path (REQ-005's boundary). 'challenger' was rejected as a middle ground: what makes something a challenger is an experiment design nobody has written.
- [Phase 5]: 05-04: the calendar's idempotency key is the CHANNEL-week, not the tactic-week. A second run writes new channel strategies and new tactics, so a tactic-keyed check plans a second week on top of the first -- 20 posts for a week sized at 10. Found by a test that expected a refusal and got 'completed', not by reasoning.
- [Phase 5]: 05-04: ReplyPort.reply_to_comment_on_own_post returns None. No provider's reply response shape has ever been observed (Zernio's 'inbox (comments + DMs)' price line is the whole of what is known, [M]), and D-08 forbids inventing one -- so the port is the narrowest honest contract rather than a fabricated reply_id.
- [Phase 5]: 05-05: the two cycles are SEPARATE tests with separate inputs, not one parametrized test. A single test would make 'the cycle passes' one sentence covering a constructed-input mechanism claim and a live-behaviour claim, which is the laundering the whole phase guards against
- [Phase 5]: 05-05: the degraded-live leg's research is built by the PRODUCTION path (snapshot_trends over live-captured Creative Center bodies, then deliver_digest with three SkippedSources), not hand-written. The empty sections are named by the code that would name them in production rather than by an assertion in the test
- [Phase 5]: 05-05: the live test asserts the CONSEQUENCE follows the critique's verdict, not that the verdict approves. Both live runs BLOCKED -- Growth caught a composite_score compared across two formula bases and a maturation_window_days.facebook value inferred rather than sourced; art_director caught a fixed min_exploration_variant_posts_per_week contradicting REQ-012's percentage floor. A test demanding approval would assert the models are agreeable
- [Phase 5]: 05-05: CRITERION_EVIDENCE binds each ROADMAP criterion to named tests AND to a no-default not_proven field, checked against the roadmap (parsed off disk), the test files (AST) and invariants.yaml. A criterion gated on a null key asserts the key IS STILL NULL, so setting it turns the gate red and forces the caveat to be re-read
- [Phase 6]: REQ-005's evidence gate does not accept a PosteriorRecord at all: it takes OwnEvidence, a type carrying no blended parameters and constructible in exactly one place, so reading the wrong interval is a TypeError rather than a rule a caller must remember (operator direction, mid-plan)
- [Phase 6]: The evidence threshold is a credible-interval half-width stopping rule parameterized by an operator precision target: a low-variance constructed series crosses at n=8 and a coin-flip series at n=28, so the count falls out of the data and no count literal exists in the module (AST scan, whitelist 0/1/2 by value)
- [Phase 6]: negative_signal_flag ships as a typed absence with no proxy and a regression test that fails if Zernio's captured field list ever gains a negative signal; RESEARCH A6's comment-sentiment substitute is an operator decision this plan did not make
- [Phase 6]: REQ-023's promotion gate needed a SECOND number: evidence_verdict is a credible-interval WIDTH rule and is blind to DIRECTION. 60 held-out posts that consistently FAILED give half-width 0.0235, identical to 60 that succeeded, so the first draft would have adopted a change its own held-out data had just refuted. get_playbook_rule_threshold (REQ-006's ~80% line, null and fail-closed) is now the support half -- promote requires posterior >= bar, demote requires < bar, SAME bar opposite sides, which is what makes REQ-023's symmetry literal.
- [Phase 6]: REQ-024's step-change baseline SPREAD is measured on DAILY values, not on the rolling medians. Taking it from the medians -- the obvious choice, and what shipped first -- gives a MAD of 2.99 against 31.91, because consecutive 30-day windows share 29 days and their MAD measures how far the window SLID rather than how much the channel varies. Ordinary noise then read as a 4.40-MAD break and froze a healthy channel. Caught by the suite on its first run, not by review.
- [Phase 6]: Promotion does NOT reuse activate_strategy. Reusing it would require weakening two refusals it makes by design -- active_exists and not_a_draft -- both of which a promotion has, and 06-04-PLAN's key_links forbids exactly that. The two doors PARTITION the space instead: promotion refuses with no_incumbent and names activate_strategy, so no input is correct for both. strategy/cascade.py is unmodified.
- [Phase 6]: 06-05: the held-out split is TEMPORAL, cut at the challenger's own created_at against each score's matured_at -- disjoint by construction rather than by a caller partitioning one pool correctly
- [Phase 6]: 06-05: run_stepcheck makes ONE detection call per PLATFORM across every asset -- a per-channel loop makes REQ-024's cross-asset clause dead code, and it survived 13 of 14 tests
- [Phase 6]: 06-05: resolve_promotion_governance reads NOTHING and returns (None, None) -- 06-02's single-caller scan on get_evidence_precision caught the first draft's try/except, and the fix went in the code rather than the scan
- [Phase 6]: 06-05: Growth is excluded from the scorecard rollup and its absence is RETURNED in AgentKPIRollup.unassessable -- Growth's own oversight needs a mechanism that is not Growth, and this system has none

- **[D-54] LEARNING STARTS FROM A COLD START. No historical baseline.** Operator, 2026-09-08,
  after considering and REJECTING the alternative. The system will learn ONLY from posts it
  generates itself; the existing Gin Rummy Super Facebook and Instagram history is **not** ingested
  as a prior. The idea was raised, scoped, and withdrawn on second thought — recorded because
  "why didn't we just use the posts we already have?" is a question that will recur.
  What the rejected path would have cost: a Meta Graph API connector (none exists —
  `connectors/` holds only `zernio_client.py` and `tiktok_oauth.py`), a retroactive tagging pass,
  and a scoring backfill. What it would have bought was capped anyway: **Instagram retains Insights
  for 90 days `[V]`** (REQ-016's whole reason for existing), so anything older is gone from the
  platform and unrecoverable by anyone. And the evidence would have been OBSERVATIONAL — human-made
  posts under varying strategy, confounded by timing, spend and seasonality — usable only as a
  prior under REQ-006, never as proof, and silent on every attribute combination nobody tried.
  CONSEQUENCE, stated plainly so it is not a surprise later: the learning loop does nothing useful
  until roughly 20–30 matured posts per attribute exist (REQ-005), and maturation is 10 days TikTok
  / 3 days Instagram (REQ-004). **Weeks, not days, after first publish.** This is the accepted cost
  of clean experimental evidence over fast confounded evidence.

- **[D-55] TikTok publishes through the Zernio bridge; no TikTok developer app is needed** for the
  publishing path. Operator buying the Zernio paid plan 2026-09-08. Note this does NOT retire
  REQ-032's audit track, which gates owning our own publishing path. **D-51 still stands
  unoverridden** — TikTok is not CONNECTED until the system has run on Facebook and Instagram and
  produced good results. Buying the plan early is not connecting the channel.

- **[Phase 2] Facebook is NOT unpublishable — that line is stale wherever it still appears.**
  D-49 (2026-09-01) unblocked it: AI disclosure lives in the CAPTION and is enforced at both
  REQ-002 points — the guard refuses a publish whose caption lacks "made with ai", and the builder
  refuses to construct one. WINDOWS #17 is `fixed`. ROADMAP's Phase 2 line still said
  "structurally unpublishable" as of 2026-09-08 and was corrected then.

- **[Ops] Higgsfield plan is ULTRA, not Plus.** Operator confirmed 2026-09-08; already recorded in
  `config/assets/ginrummysuper.yaml` on 2026-09-01 (`plan: ultra`, 1,163 credits observed, Ultra
  being 3,000/6,000/9,000 per month). SPIKE-001 verified the Plus-tier floor — that floor is not
  what we are on, and cost models must use the Ultra table.

- **[Ops] Machine clock FIXED 2026-09-08.** The Windows Time service was Stopped with StartType
  Manual, which is why it drifted 0.39s and surfaced the `rollback_rate` two-clock defect. Now
  Running / Automatic, last successful sync 12:09:34 against `time.windows.com`. Automatic is the
  part that matters on an unattended box — a one-off resync would have drifted again.

- [Phase 6]: 07-04: restore_verified flips only on content -- per-table row counts plus JOIN-based referential checks; a check that ran over zero rows is a failure, not a pass (D-60)
- [Phase 6]: 07-04: connection construction stays inside db/client.py (D-05) -- connect_isolated/assert_entry_is_not_production; the chokepoint tripwire was honoured, not allowlisted
- [Phase 6]: D-58 amendment landed: REQ-028 is per-CHANNEL in REQUIREMENTS.md, not just in code
- [Phase 6]: Graduation thresholds ship null in invariants.yaml (D-54): nothing promotes until an operator writes three numbers
- [Phase 6]: Demotion reads no config, so an unset bar cannot block a safety-gate pull-back
- [Phase 6]: 07-06: dashboard reads live in ops/reporting.py, not in routes -- a query that decides something (REQ-004's window, REQ-009's cap window) is business logic wherever it is written
- [Phase 6]: 07-06: health severity travels IN the health.finding event, written by the process that ran the check -- the dashboard is banned from importing ops.health (D-56) and a reader-side copy of SEVERITY_BY_KIND would be a second severity policy
- [Phase 6]: 08-01: the sandbox call sits AFTER selected=all_passed(verdicts) -- still before the only selectable write, and D-61's advisory status is visible in the code's own order
- [Phase 6]: 08-01: the forward containment scan has NO exemption, so its non-vacuity floor is a different shape -- the real accessors must show ALL FOUR guarded tables, not a subset
- [Phase 6]: 08-01: SANDBOX_KEY deferred to 08-05 -- COMPLIANCE_KEY is an imprecise analogy because qa_gates.all_passed DOES consult it; the sandbox verdict lives in its own table and qa_json never sees it
- [Phase 6]: 08-05: PERSONA_SET_VERSION bumped to 08-05-panel-fixture-cohort in the SAME commit that wired the real panel; a test ties the two facts together so splitting them is RED.
- [Phase 6]: 08-05: the sandbox REJECT rule is a STRICT majority and RANK is the mean; both are Claude's discretion with no codebase precedent, and both ship rank min/max/spread so a low-variance collapse is visible. Flagged for operator review, not settled.
- [Phase 6]: D-64/D-65: frequency_overrides is its own table (migration 019); REQ-033 extended to three provenance classes (measured, synthetic, human-directed), no REQ-034 minted

### Pending Todos

**BLOCKED ON THE OPERATOR — to be supplied after Phases 7 and 8 land (agreed 2026-09-08):**

1. **Brand specification for Gin Rummy Super**, going to the operator's design team. Blocks Phase 3
   generation, which composites NEW artwork and therefore needs rules rather than examples — the
   existing board is an approved-OUTPUT library. Needs: logo lockups (light/dark,
   horizontal/stacked) as SVG **and** PNG; the full palette with hex values and usage rules (only
   two email-spec fragments exist today — background `#160B33`, CTA gradient `#7AE830`→`#2EA313`);
   and the type stack **with licence scope explicitly covering social use**, because the system
   sets type programmatically and licence scope is what makes that legal.

2. **Singular access** for per-post tracking links. The north-star metric
   (`installs_attributed_to_social`) is `SOURCE_IDENTIFIED_NOT_YET_WIRED`; the base link exists
   (`gin.sng.link/D2ghj/1517/2ixb`, `pcrid` as the per-post parameter) but nothing generates
   per-post links. Operator has a FREE Singular account — whether that tier permits programmatic
   link creation is UNVERIFIED and is the first thing to check. Note a Singular **reporting** MCP
   connector is available in the operator's environment; reporting is not link creation, so it does
   not by itself close this.
   **This sits on the critical path to TikTok** — D-51 pins "good results" to the north-star metric,
   which cannot be measured without these links.

3. **`existing_following.other`** — TikTok / YouTube / Pinterest handles, if any exist. Low urgency.

### Blockers/Concerns

**`pairwise_correlation_ceiling` is null and REFUSES the REQ-021 correlation audit (05-02).**
Third null governance number, same shape as the two below, and the sharpest of the three: the
roadmap's criterion 5 says pairwise correlation "stays below the defined ceiling" as though one
existed, and it does not — re-verified this session against REQUIREMENTS.md's full REQ-021 text,
the roadmap's Phase 5 section and `config/invariants.yaml`. 05-RESEARCH proposes Cramér's V at 0.3
and labels it Assumption A1 in the same sentence: a general-statistics "moderate association"
convention sourced from no requirement, brief section or measurement. So the key ships null,
`get_pairwise_correlation_ceiling` raises `CorrelationCeilingNotConfigured` (an `InvariantNotSet`
subclass, so existing handlers keep working), and 0.3 exists in this repository only as prose in
the invariants comment and as an explicit test argument — enforced by an AST scan over `strategy/`.
**Measured context for the operator's decision:** today's design sits at 0.027–0.072 on an aligned
quarter and 0.244 on a quarter straddling a cycle boundary at four posts/week, so a ceiling of 0.10
would pass today and catch the straddled low-volume case, while 0.3 passes both. The number is a
statement about tolerated *drift*, not about whether the current design is acceptable. Nothing in
the pipeline calls the audit yet; 05-04 owns wiring it into the cascade's stage output.

**`exploration_floor` is null and REFUSES the calendar stage (05-01, unchanged by 05-02).**
REQ-012 is built and mutation-proven — the quota is fixed before any confidence is consulted, and
that ORDER is what the tests assert — but no calendar has ever been built on the invariant path.
Every test in `tests/test_calendar_allocator.py` and `tests/test_correlation_audit.py` supplies
0.20 explicitly and says so. A number in 0.15–0.25 makes the calendar stage runnable unattended.

**`competitor_median_min_n` is null and REFUSES all outlier scoring (04-01, unchanged by 04-02).**
Until an operator writes a number in `config/invariants.yaml`, `compute_outlier_scores` raises
`ScoringConfigNotSet` before touching a row and the digest's outlier section renders empty with an
explicit line saying that may mean "not enough history" rather than "nothing found". 04-RESEARCH
suggests ~10 and flags it as Assumption A2 in the same breath — the brief's 5–10 floor was for
trusting a *pattern*, never for a median denominator, so the number is borrowed rather than sourced.
Every test injects its floor explicitly and two exercise the refusal with the invariant genuinely
unset; a third guards those two from going vacuous the day it is set. The trade-off the operator is
choosing between: too low produces noisy scores for small competitors, too high starves the new and
small accounts the metric exists to surface. This system has no observations of its own yet with
which to argue either way. **04-06's pipeline stage must surface this as a refusal, not a crash.**

**Open decisions the operator has not made** (genuinely open per kickoff §7 — worth interviewing on
in the relevant `/gsd:discuss-phase`):

1. **Desktop-only vs hybrid VPS control plane.** Brief §B4 argues for a $6–12/month split. Affects
   Phase 1 architecture directly. If desktop-only, the state-machine resume design becomes mandatory
   rather than nice-to-have.

2. ~~**Third-party TikTok publishing bridge during audit.**~~ **RESOLVED 2026-08-25 (D-29):
   `bridge` it is.** Which provider — Zernio (~$6/account) vs Ayrshare ($149/mo), both `[M]` —
   is a Phase 2 question, decided on one hard criterion first: does it expose the platform
   AI-disclosure flag REQ-002 requires? A provider that does not is disqualified on price alone
   being irrelevant.

3. **Per-asset budget allocation.** Blocked on the asset roster existing.

**Blocking the first real cycle, not the build:** the asset roster — how many brands, verticals,
audiences, goals, existing followings, and per-asset competitor lists (Brief §B8 schema). The
architecture is asset-agnostic. The competitor list is the highest-leverage input in the system.

**Critical-path item running in parallel from day 1:** the TikTok audit (REQ-032). 3–6 weeks for a
first-time applicant, needs a public website with linked Privacy Policy and ToS before submission,
and carries real rejection risk on the "not for private or personal use" criterion. **Since D-29 it
no longer gates first publish** — the bridge provider's audited app carries that — but it still
gates owning our own publish path and removing the third-party dependency. Nothing else in this
project has a multi-week external dependency, so it still starts now.

**From SPIKE-002 (2026-08-24) — corrections already applied to REQUIREMENTS.md:**

1. **The brief overstates TikTok's refresh-token semantics.** §B7 calls it a "single-use rotating
   refresh token" expiring daily and tags the row `[V]`. Docs: the *access* token expires daily
   (86400s); the *refresh* token lives 365 days (31536000s); rotation is documented only as "may be
   different", and predecessor invalidation is undocumented. The single-use claim is `[M]` at best.
   Severity is lower than the brief implies; the design is unaffected. REQ-015 corrected.

2. **The public website is a Phase 2 blocking dependency, not parallel work.** Registered redirect
   URIs must be HTTPS and static, so there is no local OAuth path. REQ-032 escalated.

3. **`creator_info` must be queried before every direct post** — TikTok mandates it. Not in the
   brief. It is a required step in Phase 2's publish path.

4. **REQ-001 and REQ-015 want the same outbox/intent primitive.** Build it once in Phase 1 as
   shared infrastructure rather than twice. Worth reflecting in the Phase 1 plan.

**Blocking SPIKE-002 half B:** a TikTok developer app (client key + secret) and an HTTPS redirect
URI. Checklist at `.planning/spikes/002-tiktok-round-trip/CHECKLIST-human-steps.md`.

**Flagged at initialization, awaiting operator decision:**

- SPIKE-002 overlaps roughly the front half of Phase 2's TikTok scope. Phase 2 planning should treat
  that ground as already broken rather than re-scoping it.

- Identity isolation (Brief §A2, "the load-bearing safety control") had no REQ ID in kickoff §5. It
  was added as REQ-013 so it gets a nyquist verification contract rather than living only as a
  locked decision.

- The TikTok audit track had no home in the seven-phase roadmap. It was added as REQ-032 and as a
  parallel non-code track starting at Phase 1.

- REQ-009 is only half met: 01-03 shipped the cost_ledger guard; the max_budget_usd and subagent env caps belong to 01-05, so REQ-009 stays Pending until both land
- D-ITEM-01: tests/conftest.py TRUNCATEs the shared Supabase ops tables, so concurrent pytest processes (parallel plan waves) destroy each other's rows. Intermittent, unreproducible failures. Fix: pg_advisory_lock held for the test session.
- test_paging.py's package tuple in test_no_module_outside_the_notify_package_imports_the_telegram_transport is hand-maintained with NO disk assertion, unlike PRODUCTION_PACKAGES. Third instance in this phase of an inclusion list that silently stops covering new code. Flagged for 02 code review.
- REQ-012 is built but NOT IN FORCE: exploration_floor is null in config/invariants.yaml, so the calendar stage fails closed and no calendar has ever been built on the invariant path. Every test and the live tracer supply 0.20 explicitly. Operator item: write a number in 0.15-0.25.
- strategy_trigger_enabled ships FALSE and the monthly cascade is DARK. Third application of T-03-22, with its own reason: this is the one recurring job that WRITES GOVERNANCE (constraints every level is bound by, promoted to active when the critique passes), and nothing downstream consumes a calendar yet since generation_trigger_enabled is also false. Operator item: flipping it is a config edit made once, next to the spend cap.
- Phase 5 gate: exploration_floor and pairwise_correlation_ceiling both ship null and refuse. REQ-012 is proven under a supplied floor but NOT IN FORCE; criterion 5's 'defined ceiling' is defined nowhere (0.3 is [ASSUMED] prose, and a design-cycle-straddling window measures 0.244). Operator must write both numbers before an unattended calendar or a production-path audit is possible. Both are inventoried in tests/test_strategy_cycle.py::NULL_KEY_REFUSALS, which goes RED when either is set.

- Phase 6 gate, six new null keys (06-01): `pooling_shrinkage_k`, `step_change_freeze_cycles`, `step_change_sensitivity`, `competitor_prior_weight`, `account_tier_boundaries`, `playbook_rule_threshold` all ship null and refuse with named `InvariantNotSet` subclasses. `competitor_prior_weight` is the sharpest — no competitor-seeded prior can be written AT ALL until an operator decides how much somebody else's audience may say about ours. `playbook_rule_threshold` makes `PlaybookEntry.is_a_rule_in_force` RAISE rather than answer, so no belief can act as a rule. All six are inventoried in tests/test_strategy_cycle.py::NULL_KEY_REFUSALS, which goes RED when any is set.
- `evidence_thresholds` was REPURPOSED in 06-01 and still ships `{}`: it holds per-KPI PRECISION TARGETS (`credible_level`, `target_halfwidth`), not raw counts. A count there would be exactly the hardcoded constant REQ-005 forbids. `get_evidence_thresholds()` returning `{}` is unchanged and legitimate; `get_evidence_precision(kpi)` is what fails closed, on a missing ENTRY.
- `learning_trigger_enabled` ships FALSE and the learning pipeline is DARK. Fourth application of T-03-22, and this one has a reason beyond caution: the loop has nothing to learn from. Zero rows in `metrics_timeseries`, `post_scores`, `posteriors` and `playbook`, and six of its governing numbers null — a recurring trigger would run a pipeline that correctly refuses, on a cadence, forever.
- MUTATION SURVIVOR CLOSED, but the class it belongs to is worth watching: discarding a CAS rowcount (UF-2 verbatim, threat T-06-19) left ALL 59 tests of 06-04 green. The route test asserted the CAS PREDICATE was in the SQL; nothing asserted the ROWCOUNT was CONSULTED. Any future writer copying this discipline needs a LosesTheRace-style test, not just a predicate assertion.
- Phase 6 ships DARK behind ten operator decisions. Eight null governance keys refuse today (evidence_thresholds ships {} not null, so a null-value scan cannot see it) plus learning_trigger_enabled and strategy_trigger_enabled, both false. Executable inventory: tests/test_learning_cycle.py::PHASE_6_REFUSALS -- setting any one turns exactly one row red.
- 08-05: the sandbox per-post cost is still [ASSUMED] ($0.030 = $0.0020 x 15). The live measurement test SKIPS: no model credential in this environment, and a credential-less call was measured HANGING rather than failing (twice). One operator command retires it -- procedure in 08-MEASURED-COSTS.md. D-62 instructed this be measured on the first run.

## Deferred Items

- **`posteriors` has no channel or platform key** (06-01). The tracer writes `scope='global'` because a channel-scoped belief has nowhere to record WHICH channel it is about -- the table has `scope` but no FK. 06-03's hierarchical pooling needs that key; writing `scope='channel'` today would claim a specificity the table cannot express.
- **`learning.scoring.CENTRAL_METRIC_BY_PLATFORM` is `[UNVERIFIED]`** (06-01). The spellings (`tiktok.views`, `instagram.reach`, `facebook.reach`) are `metrics/collector.py`'s own docstring examples, and production holds zero `metrics_timeseries` rows, so no row has ever confirmed them. The first live collection settles it. A mismatch surfaces as a growing deferral count, loudly, not as a silent zero.
- **Winsorization is a no-op at small n by construction** (06-01), documented and tested as intended: `int(n * fraction)` is zero until n is large enough for 1-5% to name one observation. It becomes live at roughly 20 comparable posts on a channel.
- **`SUCCESS_PERCENTILE = 0.5` is Claude's discretion** (06-01) and needs operator review. Not a governance key on purpose -- the median is the one cut point that requires no invented number.
- **`posteriors` still has no channel key, and 06-03 hit it** (06-01, confirmed 06-03). REQ-022's thin channel and its strong counterpart cannot both hold a `scope='channel'` belief about the SAME attribute-value, so the mechanism is proven on two different attribute VALUES with a parent each. That is a faithful test of the arithmetic and NOT a test of two real channels. Criterion 5's live half needs the key AND matured volume.
- **The minimum-`n_obs` aggregation for the bandit is Claude's discretion** (06-03) and needs operator review. 06-RESEARCH A5 recommends it and names one alternative (inverse credible-interval width) that is equally defensible and behaves differently for a high-variance attribute with many observations. `[ASSUMED]`, not measured.
- **`w = n/(n+k)` is `[ASSUMED]` standard empirical-Bayes shrinkage** (06-03). Neither REQUIREMENTS.md nor the brief specifies a formula -- both state the property -- and no source is cited for the arithmetic. 06-RESEARCH A2's recommendation to set `k` equal to REQ-005's own evidence-threshold figure lives in the invariants comment, never as a number in code.
- **The competitor-pattern adapter is a recorded REFUSAL, not a gap** (06-03). Three named blockers: the residential proxy is unpurchased, `competitor_median_min_n` is null, and `competitor_prior_weight` is null -- so no competitor-seeded prior can be written at all today. The one-way door is built and proven; what is absent is the thing that would walk through it.

## Session

**Last session:** 2026-09-08T22:01:36.998Z
**Stopped at:** Completed 09-02-PLAN.md

PRIOR SESSION — Completed 06-02-PLAN.md — REQ-005's evidence gate, REQ-019's two total exclusions, REQ-020's remaining breadth. THE DESIGN CHANGE THE OPERATOR DIRECTED MID-PLAN: the gate does not accept a PosteriorRecord at all. It takes OwnEvidence — a type carrying no blended alpha/beta in any form, constructible only by own_evidence() behind a construction token — so 'read the own-evidence interval, never the blended one' is a TypeError at the call rather than a rule a caller must remember. Four controls in this project have already failed the remembering way. The subtraction and its provenance audit live in the SAME function, so removing the subtraction breaks the audit: mutation (b1) produced EvidenceProvenanceBroken naming the 18.0 own-evidence mass against n_obs=0, not a plausible wrong number. THE THRESHOLD IS A STOPPING RULE, NOT A COUNT: the operator sets a per-KPI precision target and n* is whatever n the data needs. Measured on constructed series at (0.9, 0.15): a zero-variance series crosses at n=8, a coin-flip series at n=28 — which is the derived-from-variance property asserted as an inequality, and lands the brief's '~20-30' without 20, 25 or 30 existing in the module. An AST scan forbids every non-structural numeric literal in learning/evidence.py (0/1/2 whitelisted BY VALUE, module level included, which is why the audit uses math.isclose rather than a tolerance constant) with a teeth test and a planted-function test proving the scope comes from the parsed file. MUTATION (a) IS THE ARGUMENT FOR THE SCAN: replacing the rule with n_obs >= 8 left 28 of 30 tests GREEN and was caught by the scan alone. FIVE MUTATIONS, FIVE KILLED, ZERO SURVIVORS — each read for its failure message, not its colour. One deliberate omission worth carrying: threshold_met carries NO n_obs > 0 conjunct, because it would be redundant AND would MASK mutation (b) — the redundant safety check would have made the suite worse. REQ-019 SHIPS THE MECHANISM REAL AND THE SIGNAL ABSENT: safety-failed posts leave the pool before any metric is read (no post_scores row afterwards, not a smaller one), flagged posts contribute ZERO observations proven on posterior deltas (a 0.5 down-weight turns two tests red at alpha 4→5, n_obs 3→4), winsorization runs before the update with the ORDER recorded via injectable seams — 5 spikes at 0.99 in a body of 0.10 stop counting as successes and alpha stays at 1.0. But negative_signal_flag has NO SOURCE: Zernio carries no unfollow, see-less, sentiment or report field, so the typed absence ships with NO PROXY and a regression test that fails if a negative-signal field ever appears. REQ-020 IS NOW COMPLETE (all three clauses). THE FULL SUITE CAUGHT WHAT THE PLAN'S CHUNK COULD NOT: importing generation.qa_gates into learning/scoring.py turned test_a_phase_five_package_cannot_reach_a_renderer[learning] red — that import graph is the checkable ground for excluding learning/ from REQ-025's SCANNED_PACKAGES. Fixed by reading the gate names off the stored qa_json row, which is strictly better than the import. Suite 3,011 non-slow, 0 failing (baseline re-established at 2,951 first). $0.00 spent. FOR THE OPERATOR, THREE ITEMS, NONE MINE TO DECIDE: confirm RESEARCH A1's CI-half-width formulation ([ASSUMED], the brief gives the property and no method) and write the per-KPI precision targets; decide the negative-signal proxy or land a real source; and the winsorized-reward reading of REQ-019 is [ASSUMED] too.

PRIOR SESSION — Completed 05-05-PLAN.md, the Phase 5 GATE; see the frontmatter's last_activity_desc chain and the dated sections above for its findings. What follows below is 05-03's record, kept because its mutation discipline is the precedent 06-01 extended.
REQ-021's attributes-before-publish refusal. Suite **2,462** non-slow, 0 failing (baseline 2,397,
+65 tests), **$0.00** spent — no model call exists in either new path and none may be added. Two
commits: 39aedd9 (learning/scorecards.py + the two-rule AST scan + the row-keyed self-grading
refusal), 918fcdc (AttributesNotSet + the seam wiring + run_submit's required attributes).

**Criterion 6's two clauses are proven APART, mutated in both directions.** Disabling the
self-grading refusal turned 3 clause-2 tests red and left the single-writer scan green; planting a
second writer in `learning/__init__.py` turned exactly 1 test red and left all 36 refusal tests
green. The refusal keys on the ROW's `agent_role`, not the caller — `scored_by=growth_analytics`
is driven deliberately so the caller check PASSES and only the row check can refuse. Database
grants were ruled out by BYPASSRLS, not by preference.

**Criterion 4 holds at the real seam and the WIRING itself is mutation-proven.** Deleting the
`enforce_attributes_present` call from `publish/orchestrator.py` left all 21 unit tests green and
turned 5 red — the seam test, the call-order test, the submit_variant path and the one-call-site
AST scan. That is the measurement of "a module tested in isolation is indistinguishable, in a green
suite, from a module nobody wired in".

**BREAKING CHANGE for the operator: `python -m ops.submit` now requires `--attr NAME=VALUE`** for
all six categorical `content_attributes` columns (hook_type, format, topic_cluster, cta_type,
length_bucket, time_block). `run_submit` creates the item it publishes, so under the new invariant
it could never publish again without them — and the guard may not infer them, because an inferred
row is indistinguishable in the table from an honest one. Refused before the `content_items` INSERT
so an incomplete submit leaves no orphan. `submit-variant` is unchanged; its items come from the
calendar, which writes attributes atomically.

**PRIOR:** Completed 05-02-PLAN.md — the exploration quota's construction-order proof and
REQ-021's correlation audit. Suite 2,397 non-slow, 0 failing, $0.00 spent (no model call exists in
either module and none may be added to the allocator). Three commits: 5a7f7c6 (allocator design +
bandit seam), 8be6ad4 (correlation module + null ceiling + getter), 007bea0 (the counts-matrix
tests closing the surviving mutation).

**Two operator items are now open, and both are the same shape.** `exploration_floor` and
`pairwise_correlation_ceiling` are both `null` in `config/invariants.yaml`, both refuse their code
paths, and both are therefore *built and proven under explicitly-supplied values, not in force*.
The exploration floor wants a number in 0.15–0.25. The correlation ceiling wants a Cramér's V:
research proposes 0.3 and labels it `[ASSUMED]`, today's design measures 0.03–0.07 on an aligned
quarter, so the number chosen is a statement about tolerated DRIFT rather than about whether the
current design is acceptable.

**PRIOR:** Completed 05-01-PLAN.md — the Phase 5 tracer. Seeded findings travelled the whole cascade spine against LIVE Sonnet: portfolio + asset + channel strategies, a Copywriter tactic, a Growth critique, and a ten-slot calendar with its content_attributes rows, all read back from the database. Whole cascade measured $0.8387. Criterion 2 proven IN THE LIVE PATH — a narrative-only answer dead-letters the stage and writes no row, one dead letter for one fault. Suite 2,267 non-slow passing from a 2,057 baseline. TWO MUTATION SURVIVORS, both closed with new direct tests: disabling the explicit isfinite refusal left 99 tests green (the range check catches nan incidentally, so the next person to simplify it ships a gate that accepts nan), and a failed asset level falling through would have written a channel row parented straight to the portfolio with the suite still green. FINDING: a bounded Sonnet call through this SDK measured $0.10-$0.29 and the SAME call varied nearly 3x between two runs minutes apart — a guessed $0.30 critique ceiling refused a normal call on run 1. Why it costs that is NOT measured. 05-04 must plan against ~$0.84 per five-call cascade before fanning out. NOT IN FORCE: exploration_floor is null, so no calendar has ever been built on the invariant path.
**Resume file:** None
