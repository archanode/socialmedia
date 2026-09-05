---
phase: 04-research-engine
plan: 06
subsystem: research
tags: [pipeline-stage, crash-resume, req-014, req-017, canary, dark-trigger, degrade-loudly, skip-inventory, live-run, mutation-testing]
status: complete

requires:
  - phase: 01-foundation
    provides: "orchestrator/state_machine.py PIPELINES/STAGE_REGISTRY/create_or_resume_run/resume_run and REQ-014's coarse resume; orchestrator/scheduler.py build_scheduler and its cron-not-interval rule; config/settings.py fail-closed readers; notify/ build_notifier + NullNotifier"
  - phase: 03-generation-pipeline
    provides: "orchestrator/stages/generation_stage.py -- the registration idiom, the injectable-seam-with-production-default style, resume-before-new-work ordering, and the T-03-22 dark-trigger precedent"
  - phase: 04-research-engine
    plan: 01
    provides: "research/creative_center.py snapshot_trends (live surface); research/digest.py build/render/persist/page; research_trigger_enabled shipped false"
  - phase: 04-research-engine
    plan: 02
    provides: "research/scoring.py compute_outlier_scores + ScoringConfigNotSet; research/tagging.py tag_posts and its _default_classifier; migration 006's (competitor_id, platform) median grain"
  - phase: 04-research-engine
    plan: 03
    provides: "research/identity.py PROXY_URL_ENTRY + NO_PROXY_SKIP_REASON; research/worker_launch.py launch_scrape_job"
  - phase: 04-research-engine
    plan: 04
    provides: "research/scrape_ingest.py ingest_competitor_posts; research/selectors.py TEMPLATES/extract/load_selector/seed_default_selectors; research/selector_heal.py heal_selector + HealAttempts; migrations 007/008"
  - phase: 04-research-engine
    plan: 05
    provides: "research/youtube.py ingest_youtube_competitors + YouTubeUnavailable + NO_KEY_SKIP_REASON; research/trends.py snapshot_interest and its EMPTY, NAMED importer allowlist"
provides:
  - "orchestrator/stages/research_stage.py: PIPELINES['research'] = four resumable sub-stages, registered under PREFIXED names, with loud degrades, the REQ-017 canary, and a skip ledger that survives a crash"
  - "orchestrator/main.py trigger_research_pipeline: create-or-resume per active asset"
  - "orchestrator/scheduler.py: trigger:research, cron Monday 07:00, registered only when research_trigger_enabled is true -- which it is not"
  - "research/digest.py SkippedSource: a degraded digest that LOOKS degraded, in the section whose empty state is most easily misread"
  - "tests/test_research_stage.py: 28 non-slow + 1 live, including the machine-checked operator-gated skip inventory"
affects: [05-strategy-cascade, 06-learning-loop]

actuals:
  tokens: 27500
  tasks: 3
  commits: 5

tech-stack:
  added: []
  patterns:
    - "stage names PREFIXED because STAGE_REGISTRY is one flat namespace and a collision overwrites rather than raises"
    - "a degraded source recorded in THREE places -- event, stage output_json, rendered digest -- because any one alone can be missed"
    - "the skip ledger read back from pipeline_stages.output_json, so a resumed run still knows what the crashed run skipped"
    - "a canary that runs BEFORE the production sweep and shares its heal bound, so one repair serves every competitor behind it"
    - "an honest `no_target` in preference to a hardcoded canary URL that rots into a weekly false alarm"
    - "skip-reason inventory bound to the SOURCE by AST, and failing loudly the day the secret appears"
    - "an in-process crash simulated with a BaseException, because resume_run catches Exception and a plain one would test the failure path while claiming to test the crash path"

key-files:
  created:
    - orchestrator/stages/research_stage.py
    - tests/test_research_stage.py
    - tests/fixtures/research/pages/tiktok_profile_small_account.html
  modified:
    - orchestrator/stages/__init__.py
    - orchestrator/main.py
    - orchestrator/scheduler.py
    - research/digest.py
    - research/scrape_ingest.py
    - tests/test_trends.py
    - tests/fixtures/research/pages/README.md

key-decisions:
  - "Stage names are research_ingest / research_scrape / research_score / research_digest, not ingest / scrape / score / digest. STAGE_REGISTRY is one flat namespace and a Phase 5 'score' would OVERWRITE this one at import time with no error anywhere"
  - "A dead API source DEGRADES; ScoringConfigNotSet PROPAGATES and fails the stage. The test is whether waiting helps: a rate-limited endpoint answers next week, an unset governance floor never does"
  - "run_scrape COMPLETES without a proxy rather than failing. A failed stage halts the run (resume_run breaks on 'failed'), so a missing purchase would cost the operator the three sections that need no purchase"
  - "The canary runs BEFORE the production sweep and shares its HealAttempts bound, so a drifted selector heals once and every competitor behind it uses the repair"
  - "The canary persists nothing. A canary that ingested would make 'is the selector good?' and 'did we scrape this week?' the same question"
  - "A template with no target reports `no_target` rather than getting a hardcoded public URL. A hardcoded target rots, the canary then cries wolf weekly, and a canary that cries wolf gets muted"
  - "Skipped sources render UNINDENTED in the digest, so the traceability checker treats them as what they are -- statements about the RUN, not claims about a row. Giving them a row id to satisfy a checker would be laundering"
  - "The live digest is delivered to a RECORDING port, not Telegram: notify/__init__.py's own argument is that a suite paging a real phone every run gets muted"
  - "The scrape stage builds TikTok jobs only. An Instagram post URL cannot be derived from a handle without parsing hrefs out of a page (T-04-15), so Instagram targets remain configuration this project does not have -- which is exactly why the canary exists"

metrics:
  duration: "~4h"
  completed: 2026-09-05
  suite_before: 1879
  suite_after: 1907
  # CORRECTED 2026-09-05. This read `0.005`, which was NOT a measurement -- it
  # was `TAGGING_LLM_COST_USD`, the hardcoded constant this run had just written
  # into `cost_ledger`, read back out of the row it wrote. The live cost of that
  # call was never measured and is not recoverable now. See the correction note
  # in the body.
  live_cost_usd: null
  live_cost_usd_note: "unmeasured -- the recorded 0.005 was a restated constant"
---

# Phase 4 Plan 06: The research engine becomes one weekly pipeline — Summary

Six plans of modules became one unattended weekly behaviour, the first live Haiku call this
project has ever made went through it, and the three things that still are not true were made
harder to forget than they were to state.

## What was built

| Artefact | What it does |
|---|---|
| `orchestrator/stages/research_stage.py` | `PIPELINES['research']` = ingest → scrape → score → digest, four resumable sub-stages on the production state machine, with loud degrades and REQ-017's canary in the scrape flow |
| `orchestrator/main.py::trigger_research_pipeline` | Create-**or-resume** one run per active asset, driven in sequence, one asset's failure not stopping the next |
| `orchestrator/scheduler.py` | `trigger:research`, cron Monday 07:00, registered **only** when `research_trigger_enabled` is true — which it is not |
| `research/digest.py` `SkippedSource` | A degraded digest that LOOKS degraded, in the section whose empty state is most easily misread as a finding |
| `tests/fixtures/research/pages/tiktok_profile_small_account.html` | The competitor scale that makes the pooled-median regression fire at the integration level |
| `tests/test_research_stage.py` | 28 non-slow tests + the live weekly run + the operator-gated skip inventory |

## The live run — what was LIVE, measured 2026-09-05

`test_live_the_weekly_research_run_end_to_end` passed once. The point of the test is the
inventory, so it is asserted rather than described:

| Leg | Posture | Evidence |
|---|---|---|
| **Creative Center** | **LIVE** | Real anonymous HTTPS fetch of the endpoint 04-01 discovered. No key, no proxy, no browser. **3 real `trend_signals` rows** staged this run |
| **YouTube** | **DEGRADED** — production path | No API key stored, so `get_api_key` refuses fail-closed. `research.source_unavailable`, named in the digest |
| **Scrape** | **SKIPPED** — production path | Production `read_proxy_url()` returns None. `research.scrape_skipped`, named in the digest's own competitor-section header |
| **Tagging** | **LIVE** | **The first live execution of `research/tagging.py::_default_classifier` anywhere in this project.** One bounded batch, 3 posts tagged into the closed vocabulary, `tagging_calls == 1` |
| **Digest** | **DELIVERED** | 1 outlier, persisted to `research_findings`, and it passes the SAME traceability assertion the unit suite applies |

**Cost: ~~$0.0050~~ UNMEASURED — corrected 2026-09-05.** Exactly one `cost_ledger` row,
`('researcher', 'anthropic', 'llm')`, asserted by count and by content, and that part stands.
The **amount** did not. `$0.0050` was `TAGGING_LLM_COST_USD`, a hardcoded constant this run
wrote to the row and then read back — so this line reported a constant as a measurement, which
is the `[M]`-laundered-into-fact failure CLAUDE.md names as this project's most likely cause of
death, and it is the second such correction in this phase (the first was the velocity figure).

`04-VERIFICATION.md` found it by measurement rather than by inspection: the SDK **refused a
call from this same code path at $0.10**, so the ledger was under-recording by at least 20x —
precisely the condition the constant's own comment said makes REQ-009's breaker trip LATE. What
this live run actually cost was never captured and cannot be recovered.

Fixed 2026-09-05: `TAGGING_LLM_COST_USD` is gone. The ledger now writes
`TAGGING_COST_RESERVATION_USD` — the call's own `max_budget_usd` ceiling, which is a BOUND
rather than an estimate — before the call, then reconciles it to `ResultMessage.total_cost_usd`
when the SDK reports one. A call that reports no cost leaves the ceiling standing and writes
`research.tagging_cost_unmeasured`; nothing substitutes a plausible small number for a
measurement that did not happen. REQ-009's ordering (row before call) is unchanged and still
proven by 04-02's mutation 5.

What this run does still demonstrate, unchanged: the row is real and the model on the other end
answered.

**04-02 said `_default_classifier` "has never been executed against the live SDK" and that its
first live execution belonged to this plan's pipeline run.** It did. The bounded Haiku call
returned a `PostTagBatch` that validated against the five closed `Literal` vocabularies — had it
not, `run_structured_call` would have raised and the stage would have failed rather than tagging
three posts.

**The digest went to a recording `NotificationPort`, not Telegram, and that is deliberate.**
`notify/__init__.py` makes the argument itself: a suite that pages a real phone on every run gets
muted, and a muted alert channel is a broken alert channel that passes all its tests.

**The competitor tier of the live run is FIXTURE-SEEDED**, through the production
`extract → validated_rows → persist_posts` path, because the only live route to competitor rows
is the scraper and the scraper needs the unpurchased proxy. Those three rows are `[M]`. The three
trend rows are `[V]`. The digest built over them is a real digest either way, which is what the
traceability assertion checks — but nobody should read "the live run produced an outlier" as
"we observed a real competitor outlier". We observed the machinery producing one.

## The three things that are NOT closed

Stated first, not last, because this plan closes the phase.

### 1. Criterion 3 is PARTIAL — 2 of 3 clauses, unchanged

| Clause | Status |
|---|---|
| 3 — no publishing token in the worker's process environment | **PROVEN** (04-03, at the seam) |
| 2 — no business credential in the browser profile | **PROVEN** (04-03, content scan + artefact-name scan) |
| 1 — egress IP differs from the publisher's, live | **NOT VERIFIED** |

Clause 1 needs a residential proxy nobody has bought. It fails closed with the unmeasured value
left `None` — not zero, not `""`. **The live test SKIPS; it does not pass.** Nothing in this plan
changed that, and this plan's own scrape sub-stage joins the same queue: it completes as a
`research.scrape_skipped` no-op keyed off the same secret entry.

### 2. REQ-017 is not met, and the canary does not by itself close it

04-04 recorded REQ-017 PARTIAL with three named gaps. This plan closes **one** of them and must
not be read as closing more:

| Gap 04-04 named | State after this plan |
|---|---|
| The weekly per-target canary the requirement names is not built | **BUILT.** `run_selector_canary` exercises every `selector_store` row once per scrape stage, before the production sweep, and routes a failure into the same `heal_selector` call |
| No selector has ever seen a live page | **STILL TRUE.** Every canary run in the suite drives fixture bytes through an injected launcher |
| **No frontier model has ever generated a selector** | **STILL TRUE** — and this is the requirement's own opening sentence |

**Be exact about what the canary proves on a dark trigger.** It proves: the sweep enumerates the
store rather than the roster; a template with no queued target is still checked; a failure reaches
production `heal_selector` with the shared attempt bound; the repair is in force before the
production sweep runs; and nothing is persisted by the check itself. All of that is proven against
constructed pages and an injected worker.

It proves **nothing** about whether a selector survives a real 2026 DOM, because no selector has
met one — and it cannot run at all until the trigger is enabled AND the proxy exists, since
`run_scrape` returns before the canary when no proxy is configured. **A real weekly run is what
would prove the requirement.** The canary is the mechanism that makes such a run informative; it
is not evidence that the run happened.

REQ-017's box stays unchecked. Six executors have now declined to check a Phase 3/4 box.

### 3. `competitor_median_min_n` still ships `null` and still refuses everything

Not defaulted, not worked around. `run_score` lets `ScoringConfigNotSet` **propagate**, which
fails the stage, writes a dead letter and pages — deliberately, because an unset governance floor
is an operator item with nothing to wait for, and swallowing it would render an empty outlier
section every week with a footnote nobody reads.

**The operational consequence, stated plainly: a real weekly research run today would fail at the
`research_score` stage.** That is the correct behaviour and it is under test
(`test_an_unset_scoring_floor_fails_the_stage_through_the_standard_handler`). Every scoring
assertion in this file injects `min_n` explicitly, and `test_the_config_floor_is_still_unset`
carries 04-02's anti-vacuity guard forward so those tests cannot quietly start testing a pass the
day somebody sets the invariant.

## The four sub-stages, and why the boundaries are where they are

`pipeline_stages.status` is the resume cursor, so a stage boundary is the only place a crash can
resume from. One `research` stage would mean a reboot during tagging re-ran every fetch, re-spent
the Haiku budget and re-paged. Four boundaries put the granularity where the expensive and the
externally-visible work is; the bodies are individually idempotent as well (day-idempotent
snapshots, `ON CONFLICT DO NOTHING`, tagging that selects only untagged rows), so re-entering an
interrupted stage is safe. The boundary bounds the waste; the bodies bound the damage.

### The crash test simulates a kill, not a failure

`_SimulatedKill` is a **BaseException**. `resume_run` catches `Exception` and turns it into a
failed stage with a dead letter — a different outcome. A BaseException propagates straight out,
leaving the stage committed as `running` with no completion and no error: exactly the wreckage a
hard kill leaves, and exactly what the reaper exists to adjudicate. Using a plain `Exception` here
would have tested the failure path while claiming to test the crash path.

The test then does what the reaper does (`running` → `interrupted`), relaunches, and asserts on
**execution counters**, not row counts: every ingest here is idempotent, so a resume that re-ran a
completed stage would leave the row counts identical and the counters are the only witness.
Result: ingest ×1, scrape ×1, score ×2 (once killed, once completed), digest ×1, and one digest
row.

### Degrading loudly, in three places

A source that cannot run writes `research.source_unavailable` / `research.scrape_skipped`, appears
in the stage's `output_json`, and is rendered into the digest. Any one alone can be missed. The
`output_json` copy is the resume story: `collected_skips` reads the committed stage output rather
than a variable, so a process killed after ingest and restarted still knows YouTube was
unavailable.

In the digest, skipped sources render **unindented**, and the competitor section names its own
skip in its header:

```
SOURCE SKIPPED: scrape (no_proxy_configured)
SOURCE SKIPPED DETAIL: Competitor scraping did NOT run: no residential proxy is stored under ...
...
COMPETITOR OUTLIERS — COMPETITOR SCRAPE SKIPPED THIS RUN (no_proxy_configured); anything below
comes from API-tier ingest only
```

Unindented is not a formatting preference. `tests/test_digest.py`'s traceability checker treats
every two-space-indented line as a claim about a row and demands a resolvable reference on it. A
skipped source is not a claim about a row, and giving it a fake row id to satisfy a checker would
be exactly the laundering this project is most at risk of. The obvious continuation style
(`  -> detail`) would have smuggled a non-claim into the claim set, which is why the detail line
is `SOURCE SKIPPED DETAIL:` at column zero instead.

The section that carries the skip in its header is the one whose empty state is most easily
misread: *"No competitor post above 1.0x its own median"* is true and useful when the scraper ran
and found nothing, and a lie by omission when the scraper never opened a browser. Same bytes,
opposite meanings.

## The weekly trigger, dark

`trigger:research` is registered **only** when `research_trigger_enabled` is true in
`config/invariants.yaml`, which ships false; an **absent** key reads as off. T-04-24, and the
T-03-22 precedent applied for three reasons of its own rather than copied:

1. It **spends** — Haiku tagging every tick, possibly a selector heal.
2. It **touches third parties on a schedule** — an undocumented Creative Center endpoint, a
   metered YouTube quota, eventually a residential browser session.
3. It **pages** — a Telegram message on a fixed weekday, for a calendar that is Phase 5's and does
   not exist.

Cron, not interval, for `job:backup`'s reason: an interval counts from process start, so a service
restarting every few hours during a bad patch would never reach 7 days and would silently never
run. Monday 07:00 local — Monday because the digest is an input to the week's decisions, 07:00
because a pager that fires at 03:00 gets muted. The constants live beside the stage and are
imported by the scheduler, never restated.

The wiring is proven by **driving the registered callable** against a test database and asserting
a `pipeline_runs` row of type `research` with its four stages — not by checking that a job with
the right id exists (03-05's built-but-unwired lesson).

## Mutation verification — six mutations, and one changed the tests

Every mutation applied to the real module, run, recorded and reverted.

| # | Mutation | Result |
|---|---|---|
| 1 | Canary moved **after** the production sweep | **SURVIVED the ordering test.** See below. 1 red (`assert 'ok' == 'healed'`) |
| 1b | Same mutation, after the ordering assertion was rewritten | **2 red**, including the ordering test on its own terms |
| 2 | Median pooled across platforms (04-02's mutation 3, at integration level) | **1 red** — and after reordering the assertions, it reads `assert 0.769 == 7.5` |
| 3 | `collected_skips` returns `[]` | **2 red** — the digest header, and the read-it-back-after-a-crash test |
| 4 | The canary logs a failure but never heals | **exactly 1 red**, the right one |
| 5 | `resume_run` stops skipping completed stages | red — but on `claim_stage`'s CAS predicate, not on my counter |
| 6 | `create_or_resume_run` → `create_run` in the trigger | **1 red**, `ActiveRunExists` |

### Mutation 1 is the finding

The canary-before-sweep ordering test asserted *"the Instagram launch precedes the last TikTok
launch"*. Under the swap it **passed** — because the canary's own TikTok fetch then sits after the
production one and the index comparison still holds. It looked like an ordering test and pinned
nothing.

The fix is to assert on something that actually distinguishes the two fetches at that seam: the
`canary: True` flag carried in the job spec. Both use the same job name against the same host, so
job names could never have separated them. Re-run under the same mutation: 2 red, including this
one on its own terms.

**Vacuous or weak until caught this plan: 1 test.** That makes ten across the project.

### Mutation 5 is a smaller finding worth recording

Removing `resume_run`'s "skip completed stages" branch turned the crash-resume test red — but on
`StageClaimFailed` from the CAS predicate in `claim_stage`, before the execution counter could
fire. "Never repeat a completed stage" therefore has **two independent controls**, and the counter
assertion only becomes load-bearing if the CAS predicate is widened too. Recorded rather than
smoothed over: my test is a second line, not the first.

## The skip-reason inventory: deferred, not forgotten — and machine-checked

Three operator-gated checks are enumerated in a table (not matched by pattern — a pattern would
silently shrink if a test were deleted):

| Check | Gate secret | Reason constant |
|---|---|---|
| `test_live_egress_divergence_through_the_configured_proxy` (04-03) | `research_proxy_url` | `research.identity.NO_PROXY_SKIP_REASON` |
| `test_a_live_scrape_through_the_real_worker_and_a_configured_proxy` (04-04) | `research_proxy_url` | `research.identity.NO_PROXY_SKIP_REASON` |
| `test_live_youtube_channels_round_trip` (04-05) | `youtube_api_key` | `research.youtube.NO_KEY_SKIP_REASON` |

Each is asserted to **still skip**, by AST: the named test function must still contain a
`pytest.skip()` whose argument is the named constant. A grep would be satisfied by the string
appearing in a docstring or a neighbouring function; the AST walk is scoped to the function that
is supposed to skip. Each reason must still name its secret entry, name the `store_secret`
command, and contain `UNVERIFIED` — so it cannot read as a pass.

**The failure mode this closes is not a skip that fails. It is a skip that quietly stops being a
skip** — somebody renames the constant or replaces the `pytest.skip` with a `return`, and a check
nobody can run starts reporting green among 1,900 dots. A guard-on-the-guard proves the detector
fires on both shapes (removed skip → `[]`; renamed constant → the other name).

The third assertion is the one that matters later: **if the secret IS stored, the test FAILS**,
with instructions to run the gated check, move the row out of the table, and revisit the PARTIAL
verdicts. The ledger notices the purchase.

Verified live: both secrets are still MISSING, so all three checks still skip, and
`ops/store_secret.py --list` still reports the machine incomplete.

## Deviations from Plan

### Auto-added

**1. [Rule 2 — Missing critical functionality] `research/digest.py` gained `SkippedSource`**

- **Not in `files_modified`.** But the plan's own prohibition says "skipped sources render as
  explicitly skipped, with the reason" (category: evidence), and its must-have says the digest
  "renders its competitor sections from whatever rows exist" with "the skipped scrape named in the
  digest's competitor section header". None of that was expressible without a model field.
- **Fix:** `SkippedSource(source, reason, detail)`, a `skipped_sources` list on `DigestModel`,
  pass-through on `build_digest`/`deliver_digest`, unindented rendering, the section-header suffix,
  and the list on the `research.digest_delivered` event so "was this week's empty section real or
  degraded?" is answerable by query months later.
- **Commit:** `ae28f7f`

**2. [Rule 2] Stage names PREFIXED, which the plan did not specify**

The plan names the stages `ingest`, `scrape`, `score`, `digest`. `STAGE_REGISTRY` is one flat
namespace shared by every pipeline, and those are exactly the words Phase 5's strategy cascade and
Phase 6's learning loop will reach for. A collision would not raise — the later module's
registration would simply overwrite this one at import time, and research runs would start
executing a strategy body with no error anywhere. Prefixing costs nothing and removes the class.
A test pins it.

**3. [Rule 3 — Blocking] `research/scrape_ingest._read_proxy_url` made public**

`run_scrape` needs the same read, and reaching into a private would have been the second copy of a
fact that must have one home. Renamed `read_proxy_url`, added to `__all__`.

### Deliberate departures from the plan text

- **The canary is a separate sweep, not a job in the ingest list.** The plan says
  "`ingest_competitor_posts` including the canary sweep over all selector_store templates".
  A canary job routed through `ingest_competitor_posts` would have had to carry a `competitor_id`
  and would have written rows — and a canary that ingests makes "is the selector good?" and "did
  we scrape this week?" the same question, whose answer would then depend on which competitor
  happened to be first in the roster. So the canary calls the same `extract` and the same
  `heal_selector` with the same shared `HealAttempts`, and `validated_rows`/`persist_posts` are
  not reachable from it.
- **No hardcoded canary targets.** The plan implies every template has one. Resolution order is:
  configured target → the first target a production job already queues → `no_target`, reported and
  logged. A hardcoded public URL rots (the account is deleted, the post archived), the canary then
  fails every week for a reason unrelated to our selectors, and a canary that cries wolf is a
  canary that gets muted. An honest `no_target` is a smaller lie than a green tick over a check
  that never ran.
- **The scrape stage builds TikTok jobs only.** An Instagram post URL cannot be derived from a
  handle without parsing hrefs out of a fetched page, which is the derived-target pattern T-04-15
  refuses to build. So `instagram-post` has no production target — which is precisely the case the
  canary exists for, and it makes the plan's "even when no new targets are queued" clause a real
  condition rather than a hypothetical.
- **`run_digest` resolves a notifier that degrades to `NullNotifier` with a warning**, rather than
  letting `build_notifier`'s fail-closed refusal kill the stage. The trade-off is narrower here
  than at startup: `deliver_digest` persists to `research_findings` **before** paging, so an
  undeliverable digest still exists and can be re-read, and failing the stage would throw away a
  completed research run over a Telegram misconfiguration. The warning is what keeps it from being
  silent.
- **A new page fixture was added** (`tiktok_profile_small_account.html`), with the pages README
  updated to state its provenance class and the reason it exists. Every existing fixture is a
  single scale, and a pooled-median bug has nowhere to show up in a single-scale fixture — 04-02's
  blocker, one layer up.
- **The Google Trends hook is wired but inert twice over.** `DEFAULT_TRENDS_TERMS` is empty, and
  `research/trends.py`'s own egress gate refuses without the same proxy. `ALLOWED_IMPORTERS` in
  `tests/test_trends.py` gained its one entry, which is the visible act 04-05 designed the empty
  list to force.

## Evidence discipline

- **`[V]` measured here:** the live Creative Center fetch answered and staged 3 rows; the live
  Haiku tagging call answered and produced 3 valid closed-vocabulary tag sets with exactly one
  ledger row; `youtube_api_key` and `research_proxy_url` are both still absent from the machine
  store.
- **Wrongly tagged `[V]` here, and withdrawn 2026-09-05:** "for $0.0050". That figure was a
  hardcoded constant restated, not a measured cost — see the correction above. The call's real
  price is unknown.
- **`[M]`, and not promoted:** every page fixture, including the new one; the two seeded selectors;
  the three competitor rows the live run's digest rests on.
- **NOT measured, and not claimed:** any live extraction, any live scrape, any egress divergence,
  any model-generated selector, any block rate. Camoufox and nodriver still have not rendered a
  page — nothing in this plan opened a browser.
- **NOT measured:** SPIKE-003's measurement half. Still deferred on the proxy, and recorded here
  so the PARTIAL verdict is not laundered into VALIDATED.

## Invariants touched

- **REQ-003** — nothing added likes, follows, comments or DMs. The scrape sub-stage launches the
  same worker 04-03 proved holds no such capability, and the canary is a read of a public page.
- **REQ-004** — untouched and inherited: the digest's own-performance section is still maturation
  filtered by `research/digest.py`, and this plan added no path around it.
- **REQ-008** — the stage reads `research_trigger_enabled` and `competitor_median_min_n` and writes
  neither. Nothing here can write `config/invariants.yaml`.
- **REQ-009** — the one model call in the live run wrote its ledger row before spending, asserted
  by count and content. The stage-launch cap is checked by `resume_run` before every stage claim,
  unchanged.
- **REQ-013** — the scrape sub-stage inherits 04-03's refusal in full: no proxy, no browser
  session, for any target. Clause 1 remains unverified.
- **REQ-014** — the pattern applied: four stages, coarse resume, a kill-and-resume test that
  asserts on execution counters.
- **REQ-017** — the canary is built; the requirement is not met. See above.

## Known Stubs

**None.** Two things are unexercised rather than stubbed, and the distinction is the same one
04-03 and 04-04 drew:

- The canary's browser path is complete code standing in front of a purchase. It cannot run
  because `run_scrape` returns before it when no proxy is configured.
- `_run_trends` is a complete hook with an empty term list. Its emptiness is the wiring decision,
  not an unfinished code path.

## Threat Flags

None beyond the plan's register.

| Threat | Disposition |
|---|---|
| **T-04-22** a stage stall orphaning the weekly run | **Mitigated.** Four resumable stages + the existing reaper; kill-and-resume tested with a BaseException so it is a crash rather than a failure |
| **T-04-23** a degraded run reading as a healthy one | **Mitigated, and it is this plan's spine.** Events + `output_json` + rendered digest, the competitor header carrying its own skip, and the skip-reason inventory asserted by AST. Mutation 3 proves the reader is load-bearing |
| **T-04-24** the trigger shipping enabled | **Mitigated.** `research_trigger_enabled` false, absent reads as off, both directions tested, and the registered callable driven against a real database |
| **T-04-25** duplicate weekly runs double-spending tagging | **Mitigated, mutation-verified.** `create_or_resume_run` (mutation 6 → `ActiveRunExists`), idempotent ingest, `check_stage_launch` before every stage claim |

## What the operator gets, and the two decisions still theirs

1. **Buy a small residential proxy allotment**, store it under `research_proxy_url`. That single
   act activates: REQ-013 clause 1's live assertion, the live scrape test, the scrape sub-stage,
   the canary's real execution, Google Trends, the first real page capture, and SPIKE-003's
   measurement half. The skip inventory will FAIL the moment the secret appears, with instructions
   — that failure is the ledger working.
2. **Set `competitor_median_min_n`.** Until then every research run fails at `research_score`.
   04-RESEARCH points at ~10 as Assumption A2 and says in the same breath that the number is
   borrowed. It is a choice, not a finding, and this system has no observations of its own with
   which to argue either way.

A third, smaller: **`research_trigger_enabled` stays false until both of the above are settled.**
Enabling it now would schedule a weekly run that fails at scoring and pages about it.

## Verification

- Full non-slow suite: **1,907 passed, 0 failed**, 51 deselected, in 16m25s. Baseline
  independently re-established before any work started at **1,879 / 50 / 0**, reconciling with
  04-04's figure exactly. **+28, zero regressions.**
- Live slow run: **1 passed**, legs recorded above.
- Six mutations applied, all reverted; five caught, **one survived and exposed a weak ordering
  assertion that is now rewritten**.
- Cost: **UNMEASURED** (corrected 2026-09-05; the `$0.0050` originally recorded here was a
  restated constant, not a measurement). One live Haiku tagging call. No generation call, no
  paid API beyond it — the COUNT of paid calls is measured; the AMOUNT was not.

## What the next phases get

- **05 (strategy cascade)** — a `research` pipeline type on the state machine to depend on, a
  `research_findings` digest row per run with qualified source rows, and stage names that will not
  collide with `ingest` / `score` / `digest` when Phase 5 registers its own.
- **06 (learning loop)** — `trusted_patterns` still returns evidence with every pattern, and the
  research stage now produces the accumulating `competitor_posts` / `trend_signals` history the
  loop needs. Note that history accumulates only once the proxy exists.
- **Both** — the degrade pattern is now three-place (event, `output_json`, artefact) and worth
  copying: a Phase 5 stage that quietly produced a strategy from half its inputs would be the same
  failure with higher stakes.

## Self-Check: PASSED

All three created files verified present on disk, plus this SUMMARY. All four code commits
verified in `git log`: `ae28f7f`, `610c706`, `b4604da`, `853301f`. Suite verified at
**1,907 non-slow passing, 51 deselected, zero failing**; the live slow run verified at 1 passed
with its leg inventory printed. Both operator-gated secrets verified still MISSING, so all three
inventoried checks still report their skip reasons.
