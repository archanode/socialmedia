# Phase 6: Learning Loop - Research

**Researched:** 2026-09-06
**Domain:** Bayesian statistics for a small-N production system (percentile scoring, hierarchical
shrinkage, posterior-based bandits), schema-enforced evidence discipline, unattended-safe strategy
mutation.
**Confidence:** MEDIUM overall. HIGH on everything that is a direct read of this repository's own
code and schema (the partition, the metrics-collector finding, the schema gaps, the precedent
patterns). LOW-to-MEDIUM on the statistical formulas this phase must introduce, because none of them
exist in this codebase yet and the brief states the *properties* they must have (shrinkage, percentile
scoring, a variance-derived threshold) without stating the *formula* — every concrete formula below is
therefore `[ASSUMED]`, standard-textbook mathematics rather than a project decision already made, and
is flagged in the Assumptions Log for operator confirmation before it becomes load-bearing.

No `CONTEXT.md` exists for this phase (`/gsd:discuss-phase 6` has not run) — this research was
requested standalone ahead of it, per the task brief. There is therefore no `<user_constraints>`
block. The constraints in force are CLAUDE.md (Project Constraints below) and the ROADMAP's seven
success criteria plus its `Depends on` line, which the planner should treat as locked pending
discuss-phase.

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| REQ-004 | Maturation window enforced (10d TikTok / 3d Instagram); early reads may safety-pull, never strategy-change | Fully provable now with constructed `publications` rows — see Partition, Criterion 4. `MATURATION_DAYS` already exists at `metrics/collector.py:133-137` and is the single source of truth to import, not restate. |
| REQ-005 | Evidence threshold before strategy change, ~20-30 obs, derived from the attribute's own observed variance, never hardcoded | No formula exists anywhere in this project (checked the brief, REQUIREMENTS.md, `config/invariants.yaml`, `strategy/`). See "REQ-005's threshold: what 'derived from variance' can mean" below and Assumption A1. |
| REQ-006 | Playbook entries are posteriors (prob, CI, n), never booleans; below ~80% posterior = hypothesis, not rule | Schema does NOT yet enforce this (`playbook.posterior_prob/ci_low/ci_high` are nullable — verified by reading migration 002). See "REQ-006: representation and enforcement" and the required migration. Extended by the operator's competitor-prior clarification: provenance must be equally unerasable. |
| REQ-019 | Composite objective with hard guardrails; negative-signal veto; safety floor excludes from reward pool entirely | The schema slot exists (`post_scores.negative_signal_flag`) but **no upstream signal populates it** — Zernio's documented analytics fields contain no unfollow/see-less/report metric (verified against `connectors/fakes/fake_zernio.py:257-277`). See "REQ-019's negative-signal gap." |
| REQ-020 | Percentile-relative, log-transformed, winsorized scoring + breakout rate; `[0,1]` composite | Phase 5 already fixed the contract: `agents.hypotheses.THRESHOLD_RANGE = (0.0, 1.0)` binds `composite_score` by name (`agents/hypotheses.py:210,245-289`). Achievable — percentile rank is naturally `[0,1]`; a log-transform-then-percentile composite stays in range by construction. See "REQ-020 feasibility." |
| REQ-022 | Bayesian hierarchical pooling/shrinkage across channels/assets | No pooling code exists. REQUIREMENTS.md's own verification text names a concrete test case ("a 12-observation channel") that grounds the minimum-data question. See "Hierarchical pooling: model and minimum data." |
| REQ-023 | Symmetric promotion/demotion; rollback as a pure data operation; held-out validation | `strategy/cascade.py::activate_strategy` (read this session, lines 705-800+) is bootstrap-only: it explicitly refuses to replace an active strategy and its own docstring says "a superseded or rolled-back row returning to active is REQ-023's reinstatement path, which does not exist" (`cascade.py:764-765`). Schema is ready (`status` CHECK already includes `'rolled_back'`). See Partition, Criterion 3. |
| REQ-024 | Platform step-change detection freezes strategy updates for a defined window | The window is defined **nowhere** — confirmed by grep across `config/invariants.yaml`, `strategy/`, `learning/`, `orchestrator/stages/`. See "Criterion 7's undefined window" and the proposed null key. |

</phase_requirements>

## Summary

Phase 6's own dependency line ("Phase 5, plus enough accumulated real post data for the windows to
have closed") is unmet, and the task brief's own production measurement (2 `publications`, 0
everywhere else) is real. **But the premise that this reflects a defect was withdrawn mid-session by
the operator**: the two published posts were deliberately deleted test posts, and an empty
`metrics_timeseries` is exactly what that produces. I verified the collector itself directly against
the production database — it has run on cron every day since publish, correctly recognized the
platform's "still syncing" response, and is now correctly escalating a `metrics.terminal_loss` page
because the post's numbers never arrived (see "Why `metrics_timeseries` is actually empty" below).
**The collector is wired, triggered, and behaving as designed.** The real, confirmed defect one layer
deeper is that it has no way to tell "this post was deleted, stop asking forever" from "this is a
transient failure, retry" — both currently collapse into the same retry-forever code path, which is a
pre-existing gap this phase inherits and should close, not something Phase 6 itself introduces.

The operator's reframing changes what this phase is *for*: it is not being asked to prove itself
against data that exists today. It is being asked to be **correct and ready** for data that will
accumulate in cycles once the system goes live, and to **fail closed** everywhere that data does not
yet exist — the exact discipline Phase 4 and Phase 5 already established for `competitor_median_min_n`
and `exploration_floor`. Every one of this phase's seven criteria decomposes cleanly into "provable
today against constructed inputs" and "provable only against real accumulated data, and by how much" —
and, per the operator's second clarification, "real accumulated data" is now **two data sources with
different arrival rates**: our own published-and-matured posts (slow — gated by REQ-004's maturation
windows and by production throughput) and **competitor posts** (fast — Phase 4 already built the
scraper, the outlier score, and a five-layer tagging trust floor; a single scrape can retrieve months
of a competitor's history at once, once the residential proxy and `competitor_median_min_n` are
supplied). The Quantitative Data Thresholds section gives both timelines separately, because
conflating them would understate how soon a competitor-informed prior could exist and overstate how
soon our own posterior evidence could.

The architecturally live idea — competitor observations seeding a **prior**, our own posts supplying
the **posterior update** — fits REQ-006's own shape (a posterior needs a prior to start from) and is
worth building, but it is also this project's single highest-risk trap wearing new clothes: competitor
success is observational, confounded by audience/following/timing, and CLAUDE.md names exactly this
failure mode ("`[M]` laundered into fact") as the project's most likely way to die. The schema as it
stands (`playbook`, `posteriors`) has **no provenance field at all** — a competitor-seeded prior and an
own-evidence posterior are, today, indistinguishable in the table. This phase must add that
distinction structurally, not as a convention, matching REQ-021's WR-05 lesson from Phase 5 (a
nullable column is not a control).

**Primary recommendation:** build every mechanism in this phase against constructed data first — the
same discipline Phase 4's outlier scoring and Phase 5's correlation audit used — with every governance
number that does not yet exist (the evidence-threshold precision target, the step-change freeze
window, the shrinkage strength, the competitor-prior weight) shipped as an explicit `null` key in
`config/invariants.yaml` that fails closed via a named `InvariantNotSet` subclass, following
`get_competitor_median_min_n`/`get_pairwise_correlation_ceiling`'s exact pattern
(`config/settings.py:220-296`). Do not build a numeric estimate of "how confident is this" without a
provenance tag riding alongside it. No new external package is needed anywhere in this phase —
Python's `random.betavariate` covers Beta-posterior sampling and the rest is arithmetic in the style of
`strategy/correlation.py`'s hand-rolled Cramér's V.

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| Percentile/log/winsorized scoring (REQ-020) | Orchestrator (`learning/scoring.py`, new) | Database (`post_scores`) | Pure computation over a trailing-90d same-channel-same-format window read from `metrics_timeseries`; the row is the record, not the engine. |
| Composite objective + guardrails (REQ-019) | Orchestrator (scoring module) | Database (`post_scores.negative_signal_flag`, safety verdict from `content_variants.qa_json`) | The safety floor already exists as Phase 3's QA verdicts; Phase 6 reads it, never re-derives it. |
| Maturation gating (REQ-004) | Orchestrator (a guard beside `learning/scorecards.py::write_post_score`) | `metrics/collector.py::MATURATION_DAYS` (imported, not restated) | The constant already exists and is platform-keyed; a second copy is how the two windows drift apart. |
| Evidence threshold (REQ-005) | Orchestrator (a new `learning/evidence.py`) | Config (`config/invariants.yaml`, new key) | The threshold is a function of observed variance, so it must live beside the code that reads the variance, not in the schema. |
| Posteriors + hierarchical pooling (REQ-022) | Orchestrator (`learning/posteriors.py`, new) | Database (`posteriors` table, extended) | The shrinkage math is stateless computation; only the alpha/beta/n it reads and writes belong to the DB. |
| Playbook posteriors + provenance (REQ-006 + competitor-prior) | Database (schema-enforced NOT NULL + provenance CHECK) | Orchestrator (typed retrieval object, no `__bool__`) | REQ-006's own words — "no code path may read a playbook entry as a boolean" — is a schema-plus-API guarantee, the same tier `content_attributes`' NOT NULL migration (011) used for the analogous REQ-021 defect. |
| Thompson-sampling confidence signal (bandit seam) | Orchestrator (`strategy/allocator.py`'s existing `bandit: Callable` seam) | Database (`posteriors`) | The seam is already built and deliberately narrow (Phase 5); Phase 6 supplies the callable, never widens what it can affect. |
| Promotion/demotion/rollback (REQ-023) | Orchestrator (`strategy/cascade.py`, extending `activate_strategy`) | Database (`strategies.status`, `parent_version_id`) | `rolled_back` already exists in the CHECK constraint (migration 002) with no writer — this phase is the writer, not a schema change. |
| Step-change detection (REQ-024) | Orchestrator (`learning/step_change.py`, new) | Config (new null key, `metrics_timeseries` read) | Same shape as the correlation ceiling: a statistic computed in code, judged against an operator-owned number. |
| Competitor-derived priors | Orchestrator (a new, narrow adapter reading `research/tagging.py`'s pattern output) | Database (`posteriors.prior_source`, new) | Must be a ONE-WAY door from Phase 4's already-trust-floored patterns into a prior's *initialization* only — never a per-cycle blend, so the causal-confound risk cannot silently re-enter after the prior is set. |

## Project Constraints (from CLAUDE.md)

- **Evidence-tag discipline is the whole point of this phase.** `[M]` claims must be stored as
  posteriors with intervals and n, never as facts; `[F]` is excluded entirely. This phase is the part
  of the system whose entire job is to keep that discipline alive at runtime, not just at design time
  — REQ-006's "no boolean reads" is CLAUDE.md's evidence discipline compiled into a schema constraint.
- **REQ-009 spend cap**: every LLM/generation call this phase adds (there should be very few — mostly
  arithmetic, not model calls) must write to `cost_ledger` before the call, per the reserve-then-
  reconcile pattern Phase 5 built in `strategy/__init__.py`.
- **Stack is decided**: no Celery/Temporal/Prefect/Redis/vector DB. Nothing in this phase needs any of
  them — hierarchical pooling and Thompson sampling at this data scale are dozens of lines of
  arithmetic, matching `strategy/correlation.py`'s explicit "No scipy, and why that is not laziness"
  argument (`strategy/correlation.py:52-58`), which this phase should extend rather than break.
- **`config/invariants.yaml` is operator-only and read-only to agents (REQ-008).** Every new governance
  number this phase needs (see Assumptions Log) must be added as a `null`-defaulting key with a named
  `InvariantNotSet` subclass, per the established pattern — never a code default.
- **Cadence pyramid (Brief §B2 Stage 7) is locked**, `[CITED: MEDIA_SYSTEM_BRIEF.md:526-535]`:

  | Cadence | Level | What changes | Mechanism |
  |---|---|---|---|
  | 24-72h | Post | Safety pull only, never strategy | Triage |
  | Weekly | Tactic | Hooks/formats/CTAs/time blocks | Retrieval + structured rule files |
  | Monthly | Channel | Promote/demote challenger, diversity check, step-change check | Held-out validation |
  | Quarterly | Strategic | Positioning, agent charters, LOO calibration | Prompt rewriting, human sign-off |

  This is the backbone the Partition and the Quantitative Thresholds sections are built against: REQ-
  005/REQ-023 fire at the **monthly** cadence, REQ-024's freeze operates at the **monthly** check, and
  only quarterly changes may touch an agent's actual prompt.
- **Governance layers (Brief §B3, `[CITED]`):** minimum-evidence thresholds and the exploration floor
  are named explicitly as **Immutable / human-only** — this phase computes the threshold, but the
  operator sets the precision target that parameterizes it, matching the existing null-key pattern.

## The Data Partition

This is the phase's central deliverable, answering the task brief's three questions directly.

### 1. Provable now, with zero accumulated data

| Criterion | Why it is provable now | What "provable" means here |
|---|---|---|
| **2 — fed pure noise, does not fire** | Noise is synthetic by definition; the test constructs a KPI series with the correct volume and no real signal and asserts the pipeline stays silent. This is a **negative result** and the strongest kind of proof this phase can produce before any real data exists — Phase 5's own correlation and exploration mechanisms were proven the same way (mutation-verified against constructed calendars). | Feed ≥ REQ-005's threshold-many synthetic observations drawn from pure noise (e.g., i.i.d. draws with no attribute effect) through the real scoring → evidence-threshold → promotion path and assert `activate_strategy`/its Phase-6 extension never fires a promotion. Repeat with several noise seeds so "did not fire" is not a fluke of one draw. |
| **3 — rollback as a data operation** | `strategies.status` already has `'rolled_back'` in its CHECK constraint (migration 002, unused today) and `parent_version_id` already chains versions. Rollback is "find the prior active version, flip two status columns, log an event" — no KPI computation is in the critical path at all. | Seed two `strategies` rows (a `superseded` incumbent with a real `parent_version_id` chain and a currently-`active` challenger), call the rollback function, and assert the prior row is `active` again, the challenger is `rolled_back`, and no hypothesis/posterior was recomputed — a pure UPDATE, proven by asserting no `posteriors`/`playbook` write occurred during the call. |
| **4 — maturation window (day-2 TikTok cannot score; safety pull succeeds)** | `MATURATION_DAYS` is a pure function of `platform` and `age_days`, already implemented and platform-keyed (`metrics/collector.py:133-137`). Scoring a publication is a pure function of a `publications` row + a `now()`; no live post or accumulated history is needed to exercise the boundary. | Construct a `publications` row with `published_at` = 2 days ago and `platform='tiktok'`; assert the Phase-6 scoring entry point raises/returns a provisional sentinel and writes no `post_scores` row; assert a safety-pull path (already partially provable via Phase 3's QA verdicts) succeeds on the same row. Confirmed directly against `learning/scorecards.py::write_post_score`'s existing signature — it already accepts `matured_at` as a caller-supplied value rather than defaulting it (`learning/scorecards.py:275-278`), specifically so this gate has something to check. |
| **6 — safety-gate failure excludes from reward pool; negative-signal flag vetoes reinforcement** | Both are pure functions over already-existing schema columns (`post_scores.negative_signal_flag`, Phase 3's `content_variants.qa_json` safety verdict). No live engagement data is needed to prove the veto logic itself. | Construct a `post_scores` row with a high raw engagement number AND `negative_signal_flag=true`; assert the reward/posterior-update function excludes it entirely (not down-weights it). Construct a QA-failed variant's publication and assert it never reaches scoring at all. **Caveat, not a blocker**: proving the mechanism does not prove the SIGNAL exists — see REQ-019's negative-signal gap below; the flag itself must currently be set by test construction, because nothing populates it from real platform data yet. |
| **7 — step-change freeze mechanism** (not the window's *value*, which is ungoverned — see below) | The roadmap's own words: "an injected platform step-change" — this is explicitly meant to be synthetic. A 30-day rolling median is a pure time-series computation. | Inject a synthetic metrics series with a clean structural break (e.g., a sustained 3x drop starting at day N) into the rolling-median tracker and assert the freeze fires for that channel and does not fire for an unrelated channel's unbroken series; assert a correlated drop across ≥2 unrelated assets on the same platform classifies platform-side. This last clause needs ≥2 constructed asset time series, not real ones. |

### 2. Needs real accumulated data — and how much, by source

| Criterion | What must be real, and why constructed data cannot substitute | Minimum data (see Quantitative Thresholds for the full derivation) |
|---|---|---|
| **1 — evidence-triggered promotion, held-out validated** | The *mechanism* (schema gate, held-out split, `activate_strategy`'s incumbent-replacement path) is buildable and unit-provable against constructed `post_scores`/`posteriors` rows today. But the ROADMAP criterion is a claim about a **real** strategy change firing from **measured** KPI data — that specific sentence cannot be satisfied by a fixture, because the whole point of REQ-005 is that a threshold computed from real observed variance is a different number each time, and a fixture's variance is authored, not observed. | Own-post path: ≥1 attribute-level clearing REQ-005's motivating threshold (~20-30 own matured observations) **plus** a disjoint held-out set (recommend ≥15-20 more) on one channel — see worked examples below. Competitor-prior path: a `competitor_median_min_n`-cleared, trust-floor-cleared pattern (Phase 4's `PATTERN_MIN_EXAMPLES=5` / `PATTERN_MIN_CREATORS=2`) can exist after a **single** scrape, but per the operator's clarification a competitor prior alone can never satisfy this criterion — REQ-005's own-observation floor must still be met independently (see "Competitor priors" section). |
| **5 — hierarchical pooling: thin channel shrinks toward pool; strong contrary evidence does not** | The shrinkage FORMULA is fully testable against constructed `posteriors` rows (this is exactly what Phase 5's Cramér's V module did for correlation). What cannot be constructed honestly is the *scenario* itself — REQ-022's own verification text names "a 12-observation channel," which is a specific, real-feeling n the requirement was written against `[CITED: REQUIREMENTS.md REQ-022]`. | ≥2 channels with real matured, scored posts: one "thin" (~12 observations of the attribute under test, matching the requirement's own example) and one with materially more (recommend ≥3-5x the shrinkage strength constant — see worked math) whose own signal is internally consistent (low variance) so its posterior visibly resists being pulled to the pool. Today the project has exactly one real asset (`ginrummysuper`) with two channels (Instagram, Facebook) — enough channels to test the MECHANISM across, but neither has accumulated the volume yet (measured 2 total publications, 0 matured). |
| **7 (the freeze window's *value*, not the mechanism)** | Undefined anywhere — see below. This blocks even a constructed proof of "the freeze holds for the RIGHT number of cycles," though the freeze-fires-at-all proof is unaffected. | Zero real data needed for THIS gap — it needs an operator decision, not accumulated evidence. |

### 3. Build order given the split

1. **Build now, prove against constructed data, ship active:** REQ-004 gating, the noise-negative-
   result test (criterion 2), rollback (criterion 3), the safety/negative-signal veto mechanism
   (criterion 6's mechanism), the step-change detection mechanism (criterion 7's mechanism), REQ-020's
   scoring math, REQ-022's shrinkage formula, REQ-006's schema+API enforcement. All of these can be
   fully proven the way Phase 4 proved outlier-score arithmetic and Phase 5 proved Cramér's V — unit
   tests against hand-constructed rows, mutation-verified, with the production call sites wired in
   from day one (the Phase 4/5 lesson: build the caller alongside the mechanism, not after — 05-
   VERIFICATION's #1 finding was an audit with zero production callers).
2. **Build now, ship behind a fail-closed operator key, dormant until real data exists:** the specific
   *value* of REQ-005's precision target, REQ-024's freeze window, REQ-022's shrinkage strength
   constant, and the competitor-prior weighting. Each becomes a `null` key in `config/invariants.yaml`
   with a named `InvariantNotSet` subclass exception, following `get_competitor_median_min_n`'s exact
   shape. The mechanism runs the day the operator sets a number; it refuses loudly until then. This is
   NOT the same as "not built" — Phase 5 proved this pattern converts an ungoverned number into a
   single, auditable, human-verification checklist item rather than a silent gap.
3. **Do not build yet, because building it would mean guessing at a distribution:** anything that
   requires a REAL cross-channel or cross-asset comparison at the volumes the criteria imply —
   concretely, do not hand-tune the shrinkage strength constant, the evidence-threshold precision
   target, or the competitor-prior weight to "look right" against fixtures, because a value chosen to
   make today's zero-data test pass is indistinguishable in the code from a value chosen from evidence,
   and this project's own worst-failure-mode language is exactly that laundering. Ship these three as
   `[ASSUMED]` starting points in the Assumptions Log with the reasoning shown, not as defaults buried
   in code.
4. **Live proof, deferred to real cycles:** criterion 1's full sentence ("a strategy change is
   triggered by measured KPI data... and promoted") and criterion 5's full sentence (a REAL thin
   channel and a REAL strong channel) cannot be closed by this phase's own artifacts, exactly as
   Phase 5's criterion 1 could not be closed by its own artifacts (05-VERIFICATION: "no calendar has
   ever been built by code that read the invariant"). The honest phase-gate artifact is the same shape
   Phase 5 used: a **seeded mechanism cycle** (constructed data, proves the code) plus an explicit,
   named list of what still needs real cycles, not a claim that the mechanism proof IS the live proof.

## Why `metrics_timeseries` is actually empty

**Findings, verified by direct read-only query against the production database this session** (not
inferred from any SUMMARY):

```
publications: id=1 status='failed' (no post ever went out)
              id=2 status='published', platform_post_id set, published_at=2026-08-31

accounts: credential_ref set and status='active' for both real channels
          (so MetricsAccountNotConfigured is not the cause)

events (category='metrics.%'), chronological:
  2026-08-29, 08-31  metrics.collected  considered=0  (nothing due yet)
  2026-09-01 .. 09-04 metrics.collected  considered=1 due=1 pending=1 collected=0 rows_written=0
                       metrics.pending   platform=instagram publication_id=2
  2026-09-02, 09-03   metrics.finding kind=metrics.gap        (still backfillable)
  2026-09-05, 09-06   metrics.finding kind=metrics.terminal_loss  (age >= 3-day IG window, 0 readings)
                       metrics.paged
```

The collector has run **on cron, every single day since publish**, exactly as `orchestrator/scheduler.
py:301-308` registers it (`job:metrics`, daily at 04:15, unconditional — unlike `research`/`strategy`
it carries no dark-ship flag). Each run correctly read Zernio's `HTTP 202` ("still syncing") as
`AnalyticsResult.pending=True` (`connectors/zernio_client.py:824-833`) and correctly declined to write
a fabricated zero. Once the post's age passed Instagram's 3-day window with zero readings, `check_
metric_gaps` correctly escalated from `metrics.gap` (WARNING, still backfillable) to `metrics.
terminal_loss` (ALERT) and paged — twice, on 09-05 and 09-06, both confirmed in `events`. **This is the
collector working exactly as REQ-016/REQ-004 designed it to.** The operator has since clarified the
posts were deliberately deleted test posts, which is the actual reason the reads never
arrived: Zernio has nothing to sync because the underlying post no longer exists.

**The defect this surfaces, confirmed by reading the code rather than inferring it:** there is no path
anywhere in `connectors/zernio_client.py` or `metrics/collector.py` that distinguishes "the platform
says this post is gone" from "this is a transient failure." `_raise_for_status` (`zernio_client.py:
639-695`) special-cases exactly two status codes — `429` (`RateLimited`) and `424` (`AllPlatformsFailed`,
"all platforms failed" `[CITED: zernio.com/openapi.json]`) — and folds every other `>=400` status,
**including a 404 for a deleted post**, into the generic `PlatformError` (`zernio_client.py:680-684`).
`collect_metrics` catches that generically and records `metrics.fetch_failed` with `reason=
"PlatformError"` (`metrics/collector.py:516-540`), which is the **retryable** path — the same post is
tried again on the very next cycle, and will keep being tried, per `_is_due`'s only stop condition
(`age_days > RETENTION_DAYS`, i.e. up to 90 days after publish; `metrics/collector.py:382-394`). Nothing
in `connectors/fakes/fake_zernio.py` simulates this scenario either — `get_analytics` on the fake only
knows `analytics_all_failed` (424) and `analytics_pending` (202); a deleted-post response cannot even
be exercised by a test today. **This is a real, load-bearing gap and not merely a hypothetical**: at
this project's current single-test-post scale it costs one wasted API call a day; at the volume Phase 6
is built for (dozens of posts/week, with the operator or a platform able to remove any of them at any
time — a takedown, a policy strike, a manual cleanup) it is the shape of a genuine 3am failure the
operator explicitly named: a collector that never converges on "this one is done," burning API budget
and re-triggering `metrics.terminal_loss` paging noise for up to 90 days per deleted post, while
providing no distinguishable signal that the post is gone versus merely struggling to sync.

**Recommendation, scoped narrowly**: this is not itself one of Phase 6's seven ROADMAP criteria and
should not be treated as blocking phase entry, but it directly touches REQ-019 (a permanently-gone post
must be excluded from the reward pool the same way a safety failure is — "gone" is a valid TERMINAL
state for scoring purposes, distinct from "not yet matured") and REQ-016 (whose gap detector this is).
Recommend a small, separately-scoped fix (Wave 0 or an adjacent housekeeping task): add a typed
`PostNotFound`/`PostGone` exception distinguished from generic `PlatformError` — this needs a live-
observed 404/deleted-post response shape from Zernio to do correctly (today `[UNVERIFIED]`, no live
test has deleted a post and queried analytics against the real API) — and have `_is_due`/`collect_
metrics` treat it as terminal (stop scheduling collection, write a `metrics.post_gone` event, and let
REQ-019's reward-pool exclusion read that state) rather than retryable. Until the live response shape
is observed, the safe interim behavior is to keep today's retry-forever posture (never silently invent
a "gone" classification from an unconfirmed error code) and rely on the existing `metrics.terminal_loss`
alert as the human-visible signal — which is what is already happening correctly today.

## REQ-019's negative-signal gap

Checked directly against what the metrics transport actually exposes: `ANALYTICS_FIELDS` and
`INSTAGRAM_ANALYTICS_FIELDS` (`connectors/fakes/fake_zernio.py:257-277`, mirrored by the same field
names the live client passes through verbatim per D-44) are `impressions, reach, likes, comments,
shares, saves, clicks, views, engagementRate, lastUpdated, follows, reposts, reels_skip_rate, ig_reels_
avg_watch_time, ig_reels_video_view_total_time`. **None of these is an unfollow count, a "see less
often" signal, a negative-sentiment ratio, or a report count** — the four signals REQ-019 names by name.
This is the same shape of gap D-45 already documented for REQ-016 (a named mechanism not visible
through the bridge) and should be recorded the same honest way rather than silently substituted.

`post_scores.negative_signal_flag` (schema, migration 002) is ready to receive a verdict; nothing
upstream can currently produce one from real platform data. Two paths forward, both `[ASSUMED]` and
both needing an operator decision, not a code default:

1. **A substitute proxy signal** computed from what IS available — e.g., an unusually low `saves` or
   `engagementRate` relative to `reach` at a given percentile, or (per `connectors/zernio_client.py:11`'s
   own comment naming a bundled "inbox (comments...)" capability) a Haiku-classified negative-sentiment
   ratio over the post's own comment thread, following the exact model-assignment precedent
   (`research/tagging.py`'s classifier) rather than inventing a new call pattern.
2. **An explicit typed absence**, matching REQ-015's `AccountStatusUnavailable`
   (`REQUIREMENTS.md:225-229`) precedent exactly: `negative_signal_flag` stays `false` by schema
   default and the scoring function records `negative_signal_unmeasurable=true` in its output rather
   than silently treating absence-of-data as absence-of-signal.

Recommend (2) as the safe default for this phase and (1) as an explicit, separately-scoped follow-up —
inventing a proxy signal without evidence that it correlates with real negative sentiment is exactly
the kind of `[M]`-into-fact risk CLAUDE.md warns against, applied to the reward function that decides
what the whole system optimizes toward.

## Competitor-derived priors: architecture, and the trap

Phase 4 already built the raw material this idea needs, verified by reading the actual schema and code
this session:

- `competitor_posts.captured_json / outlier_score / tags_json` (migration 002, lines 143-152) — one row
  per scraped post, `outlier_score = views ÷ that account's own median in the same window`
  (`research/scoring.py`, confirmed by 04-VERIFICATION), and a five-layer tag vocabulary already applied
  by `research/tagging.py`.
- A trust floor already exists and is already the conservative end of the brief's own range:
  `PATTERN_MIN_EXAMPLES = 5`, `PATTERN_MIN_CREATORS = 2` (`research/tagging.py:210,216`), with its own
  docstring stating that RAISING these is "a governance change... [that] would then belong in `config/
  invariants.yaml`" — i.e., the project has already anticipated this exact kind of number needing
  operator sign-off.

**The fit is real but partial, and here is where it breaks.** A Beta-Binomial posterior is naturally
`(prior alpha0, beta0) + accumulated evidence → (alpha, beta)`. Seeding `alpha0/beta0` for a
`posteriors` row (or a new top-of-hierarchy scope) from a trust-floor-cleared competitor pattern is
architecturally clean — it is a Bayesian PRIOR by definition, and REQ-006's own posterior/CI/n shape
already has a place to put it. Bayesian hierarchical pooling (criterion 5) can express this too, as an
**initialization** of the top of the hierarchy (global/platform scope) rather than as a fifth pooled
data source blended at every update — the pooling MECHANISM (shrink thin evidence toward the parent
level) is unchanged; only where the parent level's own belief STARTS FROM changes.

**Where it does not fit, and must not be allowed to, without an explicit fix**: today's schema has **no
provenance field anywhere**. `posteriors.scope` is `CHECK IN ('global','platform','channel')` — no
`'competitor'` scope, no `prior_source` column (verified by reading migration 002, lines 487-503).
`playbook` likewise has no field distinguishing "this posterior started from a competitor prior with
zero own observations" from "this posterior is entirely our own evidence." Given REQ-006's own words —
"no code path may read a playbook entry as a boolean" — and the operator's explicit instruction that
"the same discipline needs to apply to provenance," **shipping this idea without a schema-level
provenance field would recreate REQ-021's WR-05 defect one phase later**: a column that exists but is
not populated, satisfying the letter of "there is a posterior" while losing the fact that matters.

**Recommended design** (`[ASSUMED]`, needs operator confirmation — this is new synthesis from today's
clarification, not sourced from the brief):

1. A migration (next number, 012) adding `posteriors.prior_source TEXT NOT NULL DEFAULT 'uninformative'
   CHECK (IN ('uninformative','competitor'))` and, for auditability, `prior_alpha`/`prior_beta` columns
   holding the SEED values separately from the live, updated `alpha`/`beta` — so "how much of this
   belief is us vs. them" is answerable by reading the row, not by re-deriving history from `events`.
2. `playbook` gets an analogous `evidence_source` column, and — this is the load-bearing rule — **`n_obs`
   is redefined, structurally, to count ONLY our own matured, scored observations, never competitor
   posts.** A competitor-seeded prior therefore always starts at `n_obs=0` regardless of how much
   competitor evidence informed `alpha0/beta0`.
3. **REQ-005's evidence threshold gates on `n_obs` specifically, never on the blended `posterior_prob`
   alone or on `alpha+beta`.** This is the concrete mechanism that makes "never sufficient on its own to
   fire a strategy change" true in code rather than in a docstring: a promotion/activation path that
   only checked `posterior_prob >= 0.80` would happily fire on a competitor-seeded prior with zero own
   evidence the moment that prior happened to imply an 80%+ mean. The gate must be `n_obs >= threshold
   AND posterior_prob >= 0.80`, and both halves must be visible on the same typed retrieval object (see
   REQ-006 section below) so no caller can read one without the other.
4. The competitor-prior weight itself (how strongly a trust-floor-cleared pattern should shift
   `alpha0/beta0` relative to an uninformative `Beta(1,1)`) is exactly the kind of number this project
   should not guess — ship it as a new `null` invariant key, same pattern as everything else in this
   section.

This design keeps the causal-confound risk contained at exactly one point (prior initialization) rather
than letting it re-enter every update cycle, and keeps it structurally visible rather than convention-
based.

## REQ-020 feasibility

Achievable, and Phase 5 already locked the hard part of the contract. `Hypothesis.threshold` is
range-checked to `THRESHOLD_RANGE = (0.0, 1.0)` for all three `TargetKPI` values including
`composite_score`, with the model's own validator stating why: "composite_score is bounded by the same
contract because REQ-020 defines it as percentile-relative" (`agents/hypotheses.py:210,238-289`,
verified by reading the source this session — this is the "Phase 5's hypothesis validator records
`[0,1]`" claim the task brief asked me to verify, and it is real and it is load-bearing: a Phase-6
scorer producing a value outside `[0,1]` would dead-letter every cascade that tries to evaluate a
hypothesis against it).

A percentile rank is `[0,1]` by construction (it is a rank statistic over a finite comparison window).
Log-transforming raw counts before averaging does not change this, because the transform happens
*before* the percentile step, not after — the percentile of a log-transformed value is still a
percentile. Winsorizing the top 1-5% for trend metrics is a separate, parallel calculation (per the
brief, `[E]`, MEDIA_SYSTEM_BRIEF.md:419) that also stays in `[0,1]` for the same reason. The composite
objective (REQ-019) combines the central percentile metric with the breakout-rate metric and the safety
gate; as long as the combination is itself a weighted average or a min/product of `[0,1]`-bounded
inputs (never an unbounded sum), the composite stays in range — this is an implementation constraint
the planner should hold the scoring module to explicitly, since it is what makes the schema contract
hold rather than merely being likely to hold.

**What breaks if this is not achievable**: nothing needs to break, because the constraint is a design
decision Phase 6 controls, not an external one — the only genuine risk is an implementer choosing an
unbounded composite formula (e.g., summing three `[0,1]` inputs to get `[0,3]`) without noticing the
Phase 5 contract, which would surface as every hypothesis referencing `composite_score` failing schema
validation the moment Phase 6's scorer starts writing real numbers. Recommend the scoring module assert
its own output is in `[0,1]` at construction time (mirroring `Hypothesis`'s own `isfinite`-then-range
pattern), so this fails loudly at the scorer rather than obscurely at the next cascade that reads it.

## REQ-006: representation and enforcement

**Representation.** `playbook` (migration 002, lines 516-535) already has the right shape in principle
— `posterior_prob`, `ci_low`, `ci_high`, `n_obs`, `status CHECK IN ('hypothesis','validated',
'deprecated')` — but **the columns REQUIREMENTS.md's own verification text says must be NOT NULL are
not**: `posterior_prob DOUBLE PRECISION` (nullable), `ci_low DOUBLE PRECISION` (nullable), `ci_high
DOUBLE PRECISION` (nullable). Only `n_obs INT NOT NULL DEFAULT 0` and `status` are actually enforced.
Verified by reading the live `CREATE TABLE` statement this session — this is not a restatement of the
requirement, it is confirmation that the schema as shipped does not yet satisfy it. `posteriors`
(lines 487-503) has the analogous gap: `alpha`/`beta` have sane `DEFAULT 1` values but nothing prevents
a row being inserted with `n_obs` inconsistent with `alpha+beta-2` (the count implied by the Beta
parameters if `Beta(1,1)` is always the starting prior) — worth a CHECK constraint once the prior-source
column above exists, since a competitor-seeded prior legitimately breaks that identity and the CHECK
needs to account for it.

**Required migration** (this phase's, next number 012, following straight after 011): `ALTER TABLE
playbook ALTER COLUMN posterior_prob SET NOT NULL, ALTER COLUMN ci_low SET NOT NULL, ALTER COLUMN
ci_high SET NOT NULL` (each needs a default or a backfill rule since the table is currently empty in
production — zero rows, verified — so this is a zero-risk change today), plus the provenance columns
from the prior section.

**Enforcement — "no code path may read a playbook entry as a boolean."** The schema change makes the
DATA always present; it does not stop a Python caller from writing `if playbook_row.posterior_prob:` (a
non-zero float is truthy, `None` after the migration can no longer occur, but `0.0` — a real, valid
posterior mean — is falsy in Python and would be silently treated as "no belief" by a naive boolean
check). The enforcement tier that actually prevents this, matching every other guarantee in this
codebase (`strategy/correlation.py`'s `ContingencyTable`/`PairCorrelation` dataclasses, `learning/
scorecards.py`'s typed refusals), is a **typed, frozen retrieval object with no `__bool__` override**
returned by the ONE playbook-read function this phase should build:

```python
# learning/playbook.py (new) — pattern matches strategy/correlation.py's
# PairCorrelation: a value plus the metadata a caller cannot honestly discard.
@dataclasses.dataclass(frozen=True)
class PlaybookEntry:
    hypothesis: str
    posterior_prob: float          # always present after the NOT NULL migration
    ci_low: float
    ci_high: float
    n_obs: int                     # OWN observations only — see competitor-prior section
    evidence_source: str           # 'own' | 'competitor_prior' | 'blended'
    status: str                    # 'hypothesis' | 'validated' | 'deprecated'

    @property
    def is_a_rule_in_force(self) -> bool:
        """
        REQ-006's ~80% line, structural rather than advisory. A caller that
        wants to ACT on this entry calls this, never reads posterior_prob
        directly against a hand-typed 0.8 -- the threshold lives in exactly
        one place, and it is not this property's job to also check n_obs
        against REQ-005 (a caller doing STRATEGY PROMOTION must additionally
        check n_obs itself; this property answers "is the belief strong",
        not "is there enough of our own evidence to act on it").
        """
        return self.status == "validated" and self.posterior_prob >= get_playbook_promotion_threshold()
```

No `__bool__`/`__len__` is defined, so `if entry:` raises nothing informative and `bool(entry)` uses
Python's default (always `True` for a populated dataclass) — the point is that nothing in this object
LOOKS like a yes/no answer by accident; a caller must name the specific property or field it wants. Any
retrieval path that returns a bare `float`, a bare `dict`, or an ORM row instead of this type
re-introduces the boolean-read hazard and should fail review the way a second `agent_scorecards`
writer would fail Phase 5's AST scan (`tests/test_scorecard_writer.py` is the exact precedent to copy:
one enforced writer, one enforced reader, both scanned).

## Thompson sampling over content attributes: fitting the existing seam

`strategy/allocator.py` already has the seam Phase 5 deliberately left narrow, read directly this
session (`strategy/allocator.py:458-535`): `assign_attribute_combinations` accepts an optional `bandit:
Callable[[Mapping[str, str]], Any]` that is called once per already-designed attribute combination in
the week, and must return a finite, non-bool number. `_rank_by_confidence` sorts the week's combinations
**least-confident first** and places exactly that many into the ALREADY-COUNTED exploration slots
(`exploration_indices`, computed and frozen before the bandit is ever invoked — this is Phase 5's
mutation-proven order guarantee, `strategy/allocator.py:481-483`, and it is the reason a maximally
"confident" bandit cannot starve the quota: it can only reorder WHICH combinations explore, never how
MANY slots exist).

**This narrows what "Thompson sampling" can mean here, and the gap is worth naming explicitly rather
than assuming the textbook algorithm drops straight in.** Classical Thompson sampling draws one sample
per arm from its posterior and plays the arm with the highest sample — a stochastic mechanism that
naturally balances exploration and exploitation *because* a thin arm's samples have high variance. That
is a mechanism for CHOOSING which arm to play; it is not, by itself, a stable "confidence" scalar
suitable for `_rank_by_confidence`'s contract, because a single Thompson draw from a thin posterior can
land anywhere in its (wide) credible interval — including, by chance, a value that reads as MORE
confident than a mature arm's sample that week. Feeding a raw Thompson draw into this seam would
therefore occasionally place a thin, uncertain combination into an EXPLOIT slot and a mature one into
EXPLORATION, which is not wrong per REQ-012 (the slot count still holds) but is a different behavior
than "confidence" implies and than an operator reading `strategy.calendar_built` events would expect.

**Recommended interpretation** (`[ASSUMED]`, a design choice this research surfaces rather than
resolves): use the posterior's own **shape**, not a stochastic draw, as the confidence signal —
concretely, either `n_obs` (own-observation count) directly, or the inverse credible-interval width
`1 / (ci_high - ci_low)`, for the combination's relevant attribute-level posterior(s). Since a
combination spans multiple `CATEGORICAL_COLUMNS` (hook_type, format, topic_cluster, ...) while
`posteriors` is keyed per single `(attribute, value)` pair, "the combination's confidence" needs an
explicit aggregation rule — recommend the **minimum** n_obs (or maximum CI width) across the
combination's constituent attribute-value posteriors, i.e. the combination is only as confident as its
LEAST-evidenced single attribute, which is the conservative and honest reading given REQ-005's
per-attribute framing. True Thompson-style stochastic sampling can still have a role — e.g., as a
tie-breaker among combinations of near-equal confidence, or, if the operator wants probability
matching for a DIFFERENT purpose (recommending which tactics to favor going forward, outside this
specific calendar-placement seam) — but should not be the thing this particular `bandit` callable
returns, because the seam's contract is a confidence RANKING, not a reward ESTIMATE.

## Hierarchical pooling: model and minimum data

No pooling code exists yet (`posteriors.scope CHECK IN ('global','platform','channel')` is schema-only,
confirmed unused by any current writer). REQ-022's own text gives the property (thin data pulled toward
the pooled estimate; consistent data trusted on its own) but no formula, and neither does the brief
(`MEDIA_SYSTEM_BRIEF.md:415`, description only). This is genuinely `[ASSUMED]` territory — the
following is standard empirical-Bayes shrinkage, not a project-specific citation:

```
shrunk_rate(channel) = w * raw_rate(channel) + (1 - w) * pooled_rate(parent_scope)
where  w = n_channel / (n_channel + k)
```

`k` is a shrinkage-strength hyperparameter with the same governance shape as everything else in this
research: it should NOT be a hand-picked constant. The natural, symmetry-preserving choice —
`[ASSUMED]`, needs operator confirmation — is to set `k` equal to REQ-005's own evidence-threshold
figure (~20-30): a channel below the evidence threshold is, not coincidentally, exactly the regime where
this project has already decided "not enough evidence to act alone," so using the same number as the
shrinkage midpoint keeps the two rules telling the same story rather than two different ones about the
same data. At `n_channel = k`, the shrunk rate is exactly halfway between the channel's own rate and the
pool; at `n_channel >> k` it approaches the raw rate; at `n_channel = 0` it IS the pooled rate — which is
also, not coincidentally, the correct behavior for a competitor-seeded prior with `n_obs=0` (it starts
at the pool, or at the competitor prior if `posteriors.prior_source='competitor'` is set as the parent).

**Minimum data to test this at all**, separated by what proves what:

- **Mechanism, provable now**: construct two `posteriors` rows under one parent scope — one at
  `n_obs=12` with a raw rate far from the pool, one at `n_obs=200` with a raw rate also far from the
  pool but internally consistent — and assert the first shrinks materially toward the pool while the
  second's shrunk rate stays within a small tolerance of its own raw rate. `n_obs=12` is not an
  arbitrary test choice — it is REQUIREMENTS.md's own verification example
  (`[CITED: REQUIREMENTS.md REQ-022]`: "a 12-observation channel's posterior sits between its own raw
  rate and the pooled rate"), so using it keeps the test traceable to the requirement's own words.
- **Live proof**: needs ≥2 real channels with matured, scored posts for the SAME attribute. Today there
  is exactly one real asset (`ginrummysuper`) with two channels (Instagram, Facebook — verified against
  production `channels`), so the channel COUNT for a live test already exists; the volume does not (0
  matured posts today). Own-post arrival rate for this is the same formula as criterion 1's — see
  Quantitative Thresholds. Competitor-post arrival is faster (a single scrape can supply many posts per
  competitor at once) but a competitor's aggregate is not a "channel" in REQ-022's sense — it would only
  ever seed the PRIOR the pool starts from, per the competitor-prior section above, never substitute for
  a second real channel's own posterior.
- **Degenerate-input discipline, matching Phase 5's precedent**: `strategy/correlation.py`'s
  `cramers_v` refuses (`AssociationUnmeasurable`) rather than returning a confident `0.0` for a
  degenerate table. The pooling function should refuse the same way for `n_channel=0, n_pool=0`
  (nothing to shrink toward) rather than defaulting to `0.5` or any other plausible-looking number.

## Criterion 7's undefined window

Confirmed by direct search: `step_change`, `freeze`, and `rollback` appear nowhere in `config/
invariants.yaml`, and grepping `strategy/`, `learning/`, and `orchestrator/stages/*.py` for any of
`step_change|step change|freeze` returns nothing. The roadmap's own criterion 7 ("freezes strategy
updates for that channel for **the defined window**") describes a window that, like REQ-021's
correlation ceiling before Phase 5 fixed it, **is defined nowhere in this project** — not in the brief,
not in REQUIREMENTS.md, not in the roadmap's own scope-detail paragraph, not in config.

**Recommended fail-closed key**, matching `pairwise_correlation_ceiling`'s exact precedent
(`config/settings.py:258-295`):

```yaml
# --- Platform step-change freeze window (Phase 6, REQ-024) ------------------
# How many MONTHLY cycles a channel's strategy stays frozen after a detected
# step-change, before normal promotion/demotion resumes. null is FAIL-CLOSED,
# matching pairwise_correlation_ceiling and competitor_median_min_n: an unset
# window is not a window of zero, and the roadmap's own criterion 7 names "the
# defined window" as though one existed. It does not, checked against the
# brief, REQUIREMENTS.md and this file.
step_change_freeze_cycles: null
```

```python
def get_step_change_freeze_cycles() -> int:
    value = load_invariants().get("step_change_freeze_cycles")
    if value is None:
        raise InvariantNotSet(
            "step_change_freeze_cycles is null in config/invariants.yaml. "
            "Step-change freezing is refused until an operator sets a number "
            "of monthly cycles. REQ-024's 'defined window' has never been "
            "defined anywhere in this project."
        )
    cycles = int(value)
    if cycles < 1:
        raise InvariantNotSet(f"step_change_freeze_cycles is {value!r}; a "
            f"freeze shorter than one cycle freezes nothing.")
    return cycles
```

Given the cadence pyramid runs the step-change check monthly (Brief §B2 Stage 7), "cycles" here should
mean monthly cycles, not calendar days — this keeps the unit consistent with where the check actually
fires and avoids a silent day/cycle mismatch the way REQ-016's Meta-header substitution was silently
almost-but-not-quite equivalent (D-45).

## Criterion 4 confirmation

Confirmed directly: `learning/scorecards.py::write_post_score` (read this session, lines 253-318)
already accepts `matured_at: Any = None` as a caller-supplied parameter with a docstring stating exactly
why — "REQ-004 forbids scoring before the maturation window closes, and a score row whose maturity
timestamp was filled in by the writer is a row that cannot be audited against that rule. Phase 6
supplies the observed value" (`learning/scorecards.py:275-278`). This is Phase 5 explicitly building the
seam for Phase 6's gate and stating so. It is provable today with a constructed `publications` row and
`now()`, with no dependency on any accumulated data — the boundary is a pure comparison between
`published_at` and `MATURATION_DAYS[platform]`.

## Quantitative Data Thresholds

**This is the section the operator is planning against — every number below is a formula plus a worked
example, not a bare adjective, per the reframing.** Two sources, two arrival rates.

### Own-post data (slow: gated by production throughput + REQ-004 maturation)

For an attribute with `L` levels on a channel posting `P` posts/week, the pairwise-balanced calendar
design (`DESIGN_CYCLE_WEEKS=13`, `strategy/allocator.py:209`, verified) spreads posts across levels
roughly evenly over a 13-week cycle, so one level accumulates roughly `P/L` posts/week
**before accounting for maturation lag on the most recent ones**.

- **Weeks of publishing to reach REQ-005's motivating threshold** (using 25 as the midpoint of "~20-30"):
  `weeks ≈ ceil(25 * L / P)`
- **Weeks to ALSO have a disjoint held-out set** (recommend the same size, since REQ-023 requires
  validation "on held-out data, never on the posts that motivated it," and a held-out set materially
  smaller than the motivating set would itself be evidence-starved): **double the above.**
- **Add REQ-004's maturation lag** for the last few posts in each set to close their window: +3 days
  (Instagram) or +10 days (TikTok) — small relative to the multi-week totals below, but not zero.

| Posts/week (P) | Levels (L) | Weeks to motivating threshold (25) | Weeks to motivating + held-out | ≈ Design cycles (13wk) | ≈ Monthly promotion cycles |
|---|---|---|---|---|---|
| 4 | 4 | 25 | 50 | 3.8 | ~12 |
| 10 | 4 | 10 | 20 | 1.5 | ~5 |
| 10 | 8 | 20 | 40 | 3.1 | ~9 |
| 21 | 4 | 5 | 10 | 0.8 | ~2 |
| 21 | 8 | 10 | 20 | 1.5 | ~5 |

(`P` values 4/10/21 and `L` up to 8 are taken from Phase 5's own measured examples —
`MAX_POSTS_PER_WEEK=21` `[VERIFIED: strategy/cascade.py:124]`, "closed vocabularies of 2-8 levels"
`[CITED: strategy/correlation.py:54]`.) **Reading the table**: at a realistic 10 posts/week and a
4-level attribute (e.g., a coarse hook-type taxonomy), the FASTEST attribute clears a genuine,
held-out-validated evidence threshold in roughly **5 monthly promotion cycles** — call it 4-5 months of
continuous real posting on an active strategy. A finer 8-level vocabulary roughly doubles that. This is
before accounting for weeks lost to research/strategy pipeline overhead, degraded runs, or an
operator-decided lower `posts_per_week`.

**Criterion 5's live proof** needs this same arithmetic run TWICE on the same asset — once for the
"thin" channel (stopping at the REQUIREMENTS.md-cited n=12, i.e. roughly half the motivating-threshold
table above) and once for a "strong" channel needing several multiples of the shrinkage constant `k`
(recommend ≥3-5x, i.e. roughly the "motivating + held-out" column above or beyond) — so criterion 5's
live proof is realistically **slower** than criterion 1's, not faster, because it requires two channels
each independently reaching a meaningful volume rather than one.

### Competitor-post data (fast: gated by the residential proxy purchase + `competitor_median_min_n`,
### not by production throughput)

Once the residential proxy exists (REQ-013 clause 1, unpurchased today) and `competitor_median_min_n`
is set (`null` today), a single scrape can retrieve a competitor's recent posting HISTORY at once,
rather than one post per week. Phase 4's own trust floor is the binding constraint here, not time:

- `PATTERN_MIN_EXAMPLES=5` posts sharing a tag combination, `PATTERN_MIN_CREATORS=2` distinct competitor
  accounts (`research/tagging.py:210,216`, verified) — **one scrape cycle** (Phase 4's dark weekly
  trigger, or a manual one-off run once unblocked) can plausibly clear this for an active content
  category, since it only needs 5 total posts across 2+ accounts, not 5 posts from a single account's
  future output.
- This produces a **prior**, not a posterior update — per the competitor-priors section above, it can
  seed `alpha0/beta0` for a `posteriors` row at `n_obs=0` **immediately**, materially faster than any
  own-data path, but it can never by itself clear REQ-005's `n_obs`-gated threshold. **The two clocks
  are genuinely different**: a competitor-informed prior could exist within roughly a week of the proxy
  purchase; the earliest an own-evidence-gated strategy change could fire is still the multi-month table
  above, because `n_obs` counts only our own matured posts.

### Cross-asset clause (REQ-024's "correlated drop across unrelated assets")

Needs ≥2 real, independent assets on the same platform, each with an established 30-day rolling metric
series. Today there is exactly **one** real asset (`ginrummysuper`) in production (`uat-brand` is a test
fixture, not a second brand — verified against production `assets`). This clause cannot be live-proven
until a second real asset exists, independent of every other threshold in this document; the roadmap's
own "Won't Build" list notes the cost model has room for a fourth asset, so this is a business decision,
not a technical one, and should be logged as an operator dependency rather than a Phase 6 build item.

### Sensitivity to arrival rate at low n (the operator's explicit ask)

Every mechanism above degrades in a specific, checkable way at low `n`, and the design should make the
degradation VISIBLE rather than silently producing a confident number:

| Mechanism | Behavior at n=0-2 | Behavior at n≈12 (REQ-022's own example) | Behavior at n≈threshold (20-30) |
|---|---|---|---|
| Beta posterior mean | Equals the prior (uninformative 0.5, or the competitor prior if seeded) — correctly uninformative, not wrong, but must be labelled `n_obs=0/1/2` alongside the mean so nobody reads it as measured | Posterior mean has moved from the prior but its credible interval is still wide — REQ-006 correctly calls this "a hypothesis under test," and the CI width itself is the visible signal | CI narrows to where REQ-006's ~80% line becomes meaningful to check |
| Hierarchical shrinkage | `w ≈ n/(n+k) ≈ 0` — fully pooled, which is correct: there is no channel-specific signal yet to trust | `w ≈ 12/(12+k)`, materially short of 1 — visibly still shrunk, matching REQ-022's own worked example | `w ≈ 0.5-0.75` depending on `k`'s exact value — approaching "trusted on its own" |
| Percentile rank (REQ-020) | Undefined/degenerate below a handful of comparable posts in the trailing-90d window — should REFUSE (`AssociationUnmeasurable`-style, matching `strategy/correlation.py`'s precedent) rather than return a percentile against a near-empty comparison set | Meaningful but noisy; a robust central metric (median, not mean) matters most exactly here | Stable enough to trust the reported number |
| Evidence threshold (REQ-005) | The stopping rule itself has not yet been reached, so no promotion attempt should even occur | Same — this is BELOW the ~20-30 threshold by definition, so REQ-005 correctly refuses; REQ-022's example is a pooling example precisely because 12 is too few to act on alone | The threshold is reached; the CI-width-based derivation (see below) is what should be checked, not a bare count |

## REQ-005's threshold: what "derived from variance" can mean

No formula is specified anywhere the requirement can be traced to — the brief states the property
("~20-30 observations... calibrated from that attribute's own observed variance rather than a fixed
constant") without a citation or a worked method (`MEDIA_SYSTEM_BRIEF.md:433`). This is genuinely
`[ASSUMED]` and should be presented to the operator as a decision, not a default.

**Recommended approach** (standard statistics, not project-specific): treat the threshold as a
**credible-interval half-width stopping rule** rather than a fixed count. For a Beta-Binomial posterior,
the CI half-width shrinks roughly as `1/sqrt(n)`; define a target half-width `h` (an operator-set
precision, e.g. "the 90% CI must be no wider than ±8 percentage points before a claim about this
attribute counts as evidence"), and the threshold `n*` is the smallest `n` at which the OBSERVED
posterior's CI half-width first drops below `h`. This literally is "derived from the attribute's own
observed variance" (a low-variance attribute's CI narrows faster and clears the bar sooner; a
high-variance one needs more `n`) rather than a hardcoded count, and it naturally lands "~20-30" for a
moderate `h` against a typical conversion-rate-shaped Beta posterior, without `~20-30` itself ever
appearing as a literal in the code.

This needs a new operator-set precision target — recommend reusing the existing (currently-unused-in-
this-shape) `evidence_thresholds: {}` key (`config/invariants.yaml`, `config/settings.py:335-337`,
verified: it already returns `{}` without raising, documented as "Empty dict is a legitimate value") but
**re-purposing its contents** to hold per-KPI precision targets rather than raw counts, e.g.
`{"percentile_rank": {"credible_level": 0.90, "target_halfwidth": 0.08}}`. This is a genuine design
choice for the planner to confirm with the operator, not something this research resolves — flagged as
Assumption A1 below. Until it is set for a given KPI, the correct behavior is to refuse (matching every
other governance number in this project), not to fall back to a literal 20 or 30, which would be exactly
the hardcoding REQ-005 forbids.

## Standard Stack

### Core

No new packages. Every mechanism in this phase is arithmetic over data already in Postgres, following
`strategy/correlation.py`'s own explicit precedent ("No scipy, and why that is not laziness" —
`strategy/correlation.py:52-58`): the tables involved are small (this project's own scale, dozens to low
hundreds of rows per channel), the formulas are citable in a few lines, and pulling in scipy/numpy would
put a large numerical dependency behind a governance gate for no computational need.

| Need | Tool | Why |
|---|---|---|
| Beta posterior math (mean, CI, sampling) | Hand-rolled + Python stdlib `random.betavariate` | `betavariate` is stdlib (no install), and Beta CI/mean formulas are a few lines; matches the project's existing "hand-roll the small stuff" convention. |
| Percentile rank | Hand-rolled (`sorted(...).index(...)` style, or `statistics` stdlib for the median) | Trailing-90d windows are small per channel; no need for `numpy.percentile`. |
| Rolling median / step-change detection | Hand-rolled, `statistics.median` from stdlib | Same reasoning; `research/velocity.py`'s existing trailing-window pattern (Phase 4) is the style precedent to copy. |

### Supporting

None needed.

### Alternatives Considered

| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| Hand-rolled Beta/shrinkage math | `scipy.stats`, `pymc`, `numpyro` | Rejected for the same reason `strategy/correlation.py` rejected scipy for Cramér's V: this project's data volumes do not need it, and every added dependency goes through the package-legitimacy gate for no computational benefit. Revisit only if a future phase needs genuinely large-N Bayesian inference (e.g., full MCMC over many simultaneous hierarchical levels) that hand-rolled point-estimate shrinkage cannot approximate well enough. |

**Installation:** none required.

## Package Legitimacy Audit

**Not applicable — this phase introduces no new external packages.** Every dependency it needs
(`random`, `statistics`, `math`, `dataclasses`, `psycopg` — already in the stack) is already installed
and already audited by prior phases. If a future planning pass decides a real Bayesian inference library
is warranted after all (see Alternatives Considered), run the full Package Legitimacy Gate protocol at
that time; nothing here should be read as pre-clearing that decision.

**Packages removed due to [SLOP] verdict:** none.
**Packages flagged as suspicious [SUS]:** none.

## Architecture Patterns

### System Architecture Diagram

```
matured publications ──► REQ-004 gate ──► learning/scoring.py ──► post_scores
(metrics_timeseries,        (MATURATION_DAYS,     (percentile rank,        (percentile_rank,
 age >= platform window)     safety-pull excepted)  log transform,          composite_score,
                                                     winsorize,              breakout, negative_
                                                     composite [0,1],        signal_flag)
                                                     safety-floor exclude,
                                                     negative-signal veto)
                                                          │
                                                          ▼
                                        learning/evidence.py (REQ-005)
                                        per-attribute n_obs + observed
                                        variance ──► CI-halfwidth stopping
                                        rule ──► threshold cleared? (fail-
                                        closed on unset precision target)
                                                          │
                              ┌───────────────────────────┼───────────────────────────┐
                              ▼                                                        ▼
                learning/posteriors.py (REQ-022)                     learning/step_change.py (REQ-024)
                per-channel Beta update, shrink toward               30d rolling median per channel,
                platform/global pool; prior may be                   structural-break detection,
                'uninformative' or 'competitor'-seeded                cross-asset correlated-drop check
                (Phase 4 trust-floor-cleared patterns)                          │
                              │                                                 ▼
                              ▼                                     freeze strategy updates for
                    playbook (REQ-006)                               `step_change_freeze_cycles`
                typed PlaybookEntry, no __bool__,                     (fail-closed, unset today)
                evidence_source visible alongside
                posterior_prob/ci/n_obs
                              │
                              ▼
        strategy/cascade.py::activate_strategy, extended (REQ-023)
        challenger vs incumbent, held-out validation disjoint
        from motivating set, symmetric promote/demote threshold,
        rollback = pure status-flip on parent_version_id chain
                              │
                              ▼
              strategy/allocator.py's existing bandit seam
              (Thompson-style confidence signal ranks WHICH
               combinations explore — never how many, per
               Phase 5's construction-order guarantee)
```

### Recommended Project Structure

```
learning/
├── scorecards.py     # EXISTING (Phase 5) — single writer for agent_scorecards/post_scores
├── scoring.py         # NEW — REQ-019/REQ-020: percentile, log, winsorize, composite [0,1]
├── evidence.py         # NEW — REQ-005: variance-derived threshold, fail-closed on unset precision
├── posteriors.py       # NEW — REQ-022: Beta update, hierarchical shrinkage, competitor-prior seeding
├── playbook.py         # NEW — REQ-006: typed PlaybookEntry, single reader/writer, no boolean shortcut
└── step_change.py      # NEW — REQ-024: rolling-median break detection, freeze window
strategy/
├── cascade.py          # EXTENDED — REQ-023: promote/demote/rollback added to activate_strategy's family
└── allocator.py        # EXTENDED — the existing `bandit` callable gets a real implementation
```

### Pattern 1: Fail-closed governance number with a named exception

**What:** every new operator-owned number (the evidence-threshold precision target, the shrinkage
strength `k`, the step-change freeze window, the competitor-prior weight) ships as `null` in `config/
invariants.yaml` and raises a named `InvariantNotSet` subclass when consulted while unset.
**When to use:** any number this phase needs that is not derivable from data already in the database.
**Example:**
```python
# Source: config/settings.py:220-255 (get_competitor_median_min_n), this project's own established
# pattern, extended here for step_change_freeze_cycles per the section above.
def get_step_change_freeze_cycles() -> int:
    value = load_invariants().get("step_change_freeze_cycles")
    if value is None:
        raise InvariantNotSet(
            "step_change_freeze_cycles is null in config/invariants.yaml. "
            "Step-change freezing is refused until an operator sets a number."
        )
    return int(value)
```

### Pattern 2: Typed, provenance-carrying retrieval object — never a bare number

**What:** any function that reads a posterior, a playbook entry, or a scoring result returns a frozen
dataclass carrying the value AND its provenance/uncertainty, never a bare float or a dict.
**When to use:** everywhere REQ-006's "no boolean reads" and the competitor-prior provenance rule apply.
**Example:** see the `PlaybookEntry` dataclass in the REQ-006 section above; the direct precedent in
this codebase is `strategy/correlation.py`'s `PairCorrelation`/`ContingencyTable`
(`strategy/correlation.py:258-345`), which the same session verified refuses to collapse a "could not
measure" case into a plausible-looking `0.0`.

### Anti-Patterns to Avoid

- **A hardcoded `20` or `30` anywhere in `learning/evidence.py`.** REQ-005's own verification text
  explicitly tests for this: "a second test asserts the threshold is derived from observed variance, not
  read from a constant." An AST scan in the style of `strategy/correlation.py`'s ceiling scan
  (`tests/test_correlation_audit.py`) should forbid a numeric literal in the threshold-derivation path.
- **Reading `posterior_prob` without `n_obs`, anywhere.** This is the competitor-prior trap in its most
  concrete form — a high blended mean at `n_obs=0` is not evidence, and any code path that checks one
  without the other silently launders a prior into a fact.
- **Treating a Zernio `PlatformError` (any 4xx) as retryable-forever without distinguishing "gone" from
  "transient."** See the metrics-collector finding above — this is a pre-existing gap, not new to this
  phase, but Phase 6's reward-pool logic (REQ-019) will read `post_scores`/`metrics_timeseries` and
  needs to know that a post that will NEVER get readings is a different case from one that has not
  matured yet.

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---|---|---|---|
| Beta distribution sampling | A custom PRNG/inverse-CDF sampler | `random.betavariate(alpha, beta)` (stdlib) | Already correct, already installed, zero dependency cost. |
| A second single-writer scan pattern | A bespoke enforcement mechanism for `playbook`/`posteriors` | Copy `tests/test_scorecard_writer.py`'s AST-scan shape (Phase 5, REQ-007) | The scan already exists as a template; a new one from scratch risks missing the composed-SQL detection rule (`"INSERT INTO " + table`) that Phase 5 specifically had to add. |
| A confidence-interval library | `scipy.stats.beta.interval` | Hand-rolled percentile-of-Beta-PPF via the closed-form incomplete-beta relationship, or a simple normal approximation for `n` large enough — whichever the planner picks, document the choice's error at small `n` explicitly, since REQ-006's CI is exactly what a caller reads to decide "hypothesis vs. rule" | Matches the project's "no scipy" convention; a normal approximation is measurably wrong at very small `n`, which is precisely when REQ-006 most needs the interval to be honest, so this needs an explicit test at `n=1,2,3` rather than being assumed correct by extrapolation from large-n behavior. |

**Key insight:** this phase's domain is exactly where "add a real stats library" sounds most tempting
and is least necessary — the data volumes this project will ever see per channel per attribute are in
the hundreds, not millions, and every one of Phase 4/5's precedents already proved that hand-rolled,
citable, unit-tested arithmetic is both sufficient and more auditable than a black-box library call.

## Runtime State Inventory

Not applicable — this is a greenfield phase (new tables/columns via migration, new modules), not a
rename/refactor/migration of existing identifiers.

## Common Pitfalls

### Pitfall 1: Laundering a competitor-informed prior into a fact
**What goes wrong:** a playbook entry seeded from a trust-floor-cleared competitor pattern shows a
confident-looking `posterior_prob` at `n_obs=0`, and a later reader (human or agent) treats it as
measured evidence about OUR content.
**Why it happens:** the schema has no provenance field today, so nothing distinguishes the two cases at
read time; this is CLAUDE.md's named worst-failure-mode, freshly reachable via this phase's newest idea.
**How to avoid:** the migration 012 + `PlaybookEntry.evidence_source` design above, plus a gate that
reads `n_obs` specifically before any promotion, never the blended posterior alone.
**Warning signs:** a strategy change citing a playbook entry whose `n_obs` is 0 or very low relative to
its confident-sounding `posterior_prob`.

### Pitfall 2: A percentile/composite score that escapes `[0,1]`
**What goes wrong:** Phase 5's `Hypothesis.threshold` range check (`agents/hypotheses.py:280-289`)
dead-letters the next cascade the moment a `composite_score`-targeting hypothesis is evaluated against
an out-of-range measured value.
**Why it happens:** an unbounded weighted-sum composite formula, chosen without checking the existing
contract.
**How to avoid:** assert the scorer's own output is in `[0,1]` at construction time; never sum raw
`[0,1]` components without normalizing.
**Warning signs:** any composite formula with a `+` between percentile-like terms and no subsequent
division/clamp.

### Pitfall 3: Conflating "not yet matured" with "will never mature" (and with "the post is gone")
**What goes wrong:** REQ-004's gate and REQ-019's reward-pool exclusion need to distinguish three
states — provisional (too young), gone (deleted/removed, terminal), and matured-with-data — and the
current metrics collector only actually distinguishes the first from a generic failure bucket that
covers both "gone" and "transient."
**Why it happens:** `_raise_for_status` treats every non-{200,202,424,429} response identically.
**How to avoid:** the typed `PostNotFound`/`PostGone` exception recommended above, scoped as a narrow
follow-up rather than blocking Phase 6 entry.
**Warning signs:** a publication whose `metrics.fetch_failed` events accumulate for weeks with no
resolution and no distinguishing reason code.

### Pitfall 4: A hardcoded evidence-threshold constant, exactly what REQ-005 forbids
**What goes wrong:** an implementer under time pressure writes `EVIDENCE_MIN_N = 25` because the brief
says "~20-30" and it is the path of least resistance.
**Why it happens:** the brief states the number but not the formula, and a fixed constant trivially
passes every UNIT test that does not specifically check for hardcoding.
**How to avoid:** the AST-scan-forbids-a-literal pattern from `strategy/correlation.py`'s ceiling scan,
applied to `learning/evidence.py`.
**Warning signs:** REQUIREMENTS.md's own verification text names this exact test ("a second test
asserts the threshold is derived from observed variance, not read from a constant") — if that specific
test does not exist, the requirement is not actually met regardless of what the count-based test shows.

## Code Examples

### Beta posterior update with explicit provenance (REQ-006 + competitor-prior)

```python
# Illustrative — not sourced from this codebase (no posterior-update code exists
# yet). Pattern follows the project's existing dataclass-with-no-shortcut style
# (strategy/correlation.py's PairCorrelation).
import random

def update_posterior(prior_alpha: float, prior_beta: float,
                      successes: int, failures: int) -> tuple[float, float]:
    """Beta-Binomial conjugate update. successes/failures are OWN observations
    only -- a competitor-seeded prior never contributes here again after its
    one-time initialization."""
    return prior_alpha + successes, prior_beta + failures

def sample_confidence_signal(alpha: float, beta: float, n_obs: int) -> float:
    """For strategy.allocator's `bandit` seam -- returns a stable confidence
    proxy (own-observation count), NOT a stochastic Thompson draw. See the
    "Thompson sampling" section for why the seam's contract wants this shape."""
    return float(n_obs)
```

### Fail-closed threshold check (REQ-005 pattern, matching `get_pairwise_correlation_ceiling`)

```python
# Source: config/settings.py:258-295 (get_pairwise_correlation_ceiling), the
# exact pattern this phase's new invariant getters should copy.
def get_pairwise_correlation_ceiling() -> float:
    value = load_invariants().get("pairwise_correlation_ceiling")
    if value is None:
        raise CorrelationCeilingNotConfigured(
            "pairwise_correlation_ceiling is null in config/invariants.yaml. ..."
        )
    ceiling = float(value)
    if not math.isfinite(ceiling) or not (0.0 < ceiling <= 1.0):
        raise CorrelationCeilingNotConfigured(f"pairwise_correlation_ceiling is {value!r}. ...")
    return ceiling
```

## State of the Art

Not a framework-version domain — no external library versions are at stake (this phase adds none). The
one "old approach vs. current approach" worth recording is internal to this project:

| Old Approach | Current Approach | When Changed | Impact |
|---|---|---|---|
| Treat `evidence_thresholds: {}` as an inert placeholder | Repurpose it to hold per-KPI CI precision targets that parameterize REQ-005's variance-derived stopping rule | This research, pending operator confirmation | Changes what a future reader of `config/invariants.yaml` should expect this key to contain — flag prominently in the planner's task list so nobody re-implements it as a raw count dict. |

**Deprecated/outdated:** nothing in this phase deprecates prior-phase work; it is purely additive.

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|---|---|---|
| A1 | REQ-005's threshold should be implemented as a CI-half-width stopping rule parameterized by an operator-set precision target (reusing `evidence_thresholds`), rather than any other variance-derived method | REQ-005's threshold | If the operator has a different intended method in mind, the AST-scan-forbids-a-literal control still applies but the specific formula and its "~20-30 in practice" claim would need re-deriving; low risk of being WRONG, moderate risk of being a rework. |
| A2 | The hierarchical-pooling shrinkage strength `k` should equal REQ-005's own evidence-threshold figure | Hierarchical pooling: model and minimum data | If `k` is set materially higher or lower, thin channels shrink more/less aggressively than this document's worked examples assume; does not affect correctness of the mechanism, only the specific numbers in the sensitivity table. |
| A3 | Competitor-derived priors should seed `alpha0/beta0` at prior-initialization time only, never blend per-cycle, and `n_obs` must count own observations exclusively | Competitor-derived priors | If violated (blended per-cycle, or `n_obs` counts competitor posts), REQ-005's evidence gate becomes satisfiable on competitor data alone — this is the specific failure the operator flagged as this project's characteristic risk; HIGH risk if wrong. |
| A4 | A deleted/gone post should be a NEW typed terminal state distinct from `PlatformError`, but the exact Zernio response shape for a deleted post is unobserved and should not be guessed at without a live probe | Why `metrics_timeseries` is actually empty | If Zernio's actual 404-equivalent shape differs from a generic 4xx (e.g., a 200 with an error envelope, matching the `_error_envelope` precedent already in the client), the recommended fix's detection logic would need adjusting; scoped as a follow-up, not blocking. |
| A5 | Thompson-sampling's stochastic per-arm draw is the wrong shape for `strategy.allocator`'s `bandit` seam; a deterministic confidence proxy (own-`n_obs`, or inverse CI width) is the right shape | Thompson sampling over content attributes | If the planner instead wires a raw stochastic draw into the seam, criterion 3's "quota survives a confident bandit" test would still pass (the count is structurally protected), but WHICH combinations land in exploration slots would vary unpredictably week to week in a way that is hard to reason about or explain to the operator; moderate risk, cosmetic rather than correctness-breaking. |
| A6 | REQ-019's negative-signal veto should ship as an explicit typed absence (`negative_signal_unmeasurable`) rather than a substitute proxy signal, for this phase | REQ-019's negative-signal gap | If the operator wants a proxy signal built now instead, this changes scope meaningfully (a new Haiku-classification call site, new cost-ledger entries, and a genuinely unvalidated correlation assumption); low risk either way as long as whichever choice is made is labelled, not silently substituted. |
| A7 | `step_change_freeze_cycles` should be denominated in MONTHLY cycles (matching the cadence pyramid's monthly step-change check), not calendar days | Criterion 7's undefined window | If the operator intends a day-denominated window instead, the getter and its callers need a unit change; low risk, purely a naming/unit decision. |

**If this table is empty:** N/A — see above; none of these are project facts already decided, all need
operator confirmation before becoming locked.

## Open Questions

1. **Does the planner want the evidence-threshold precision target and the shrinkage strength to be set
   together, as one operator decision, given A1/A2 tie them to the same underlying number?**
   - What we know: REQ-005 and REQ-022 both reference "~20-30" in the brief's language, and this
     research recommends reusing that figure for both.
   - What's unclear: whether the operator would want these to be independently tunable in
     `config/invariants.yaml` or intentionally coupled.
   - Recommendation: ship as two separate keys even if their recommended STARTING values are equal,
     since coupling them in code would make a future independent change to either one silently move
     the other — matching this project's general preference for named, separate governance keys.

2. **Is the competitor-prior feature in scope for Phase 6's initial build, or a fast-follow?**
   - What we know: the operator explicitly asked for it to be researched and evaluated; it is
     architecturally sound (prior initialization) but adds real scope (a new migration, a new adapter
     reading Phase 4's pattern output, a new provenance-aware retrieval object).
   - What's unclear: whether the ROADMAP's seven success criteria require it, or whether it is
     additive value on top of them. Re-reading the seven criteria: none of them names competitor data
     explicitly. The provenance SCHEMA WORK (migration 012's provenance columns) is cheap and should
     ship regardless, since it also closes REQ-006's own NOT NULL gap; the ADAPTER that actually reads
     Phase 4 patterns and seeds a prior from them is the part that could be deferred without weakening
     any of the seven criteria.
   - Recommendation: planner should split this explicitly — schema + provenance discipline now,
     competitor-prior adapter as an optional/later task, gated the same way Phase 4/5 gated everything
     behind an unpurchased proxy or an unset invariant.

3. **Should Phase 6 build the substitute negative-signal proxy (comment-sentiment via Haiku), or ship
   the typed-absence-only version and defer the proxy?**
   - What we know: no primary source confirms a comment-sentiment ratio correlates with the platform's
     own internal "negative signal" concept (unfollows, "see less," reports) that REQ-019 actually
     names — building it would itself be introducing an `[M]`-tier assumption into the reward function.
   - What's unclear: whether the operator considers this worth the (small) added cost and complexity
     now, or would rather ship criterion 6's mechanism honestly incomplete on the signal side.
   - Recommendation: ship the typed-absence version first (Assumption A6); revisit once real comment
     data exists to evaluate the proxy's actual correlation, rather than assuming it up front.

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|---|---|---|---|---|
| PostgreSQL (Supabase) | All new tables/migrations | Confirmed reachable this session (queried production directly) | — | — |
| Python stdlib `random`, `statistics`, `math` | Beta sampling, medians, CI math | Yes (stdlib) | Python 3.14.3 (confirmed: `.venv` interpreter) | — |
| Residential proxy (`research_proxy_url`) | Competitor-prior adapter (live scrape) | **No** — confirmed unpurchased (Phase 4 finding, unchanged) | — | Ships as a fail-closed refusal, matching `worker_scraper/proxy.py`'s existing pattern; competitor-prior work is entirely blocked without it |
| `competitor_median_min_n` invariant | Any use of `competitor_posts.outlier_score` as prior input | **No** — `null` today (Phase 4 finding, unchanged) | — | Same fail-closed pattern |
| Zernio live API access for a deleted-post probe | Confirming REQ-019/metrics-collector Assumption A4 | Not attempted this session (would require deleting a live test post and querying analytics against the real API) | — | Ship the interim retry-forever-but-alerting behavior; do not guess at the response shape |

**Missing dependencies with no fallback:** none block Phase 6's core seven-criteria build — every item
above only blocks the competitor-prior adapter and the negative-signal proxy, both explicitly scoped as
optional/deferred in the Open Questions above.

**Missing dependencies with fallback:** the residential proxy and `competitor_median_min_n` (fail-closed
refusal, matching established precedent); the Zernio deleted-post shape (ship the safe interim behavior).

## Validation Architecture

### Test Framework

| Property | Value |
|---|---|
| Framework | pytest (existing project standard, confirmed via every prior phase's test suite) |
| Config file | existing project `pytest.ini`/`pyproject.toml` (unchanged by this phase) |
| Quick run command | `pytest tests/test_learning_*.py tests/test_step_change.py -x -m "not slow"` (new files, naming to match `tests/test_[a-z]*.py` convention already used for chunked runs) |
| Full suite command | `pytest -m "not slow"` (matches Phase 4/5's own full-suite invocation, chunked `tests/test_[a-f]*.py` / `[g-q]*.py` / `[r-z]*.py` to avoid the documented cross-process TRUNCATE lock — see Phase 5's Test Execution section) |

### Phase Requirements → Test Map

| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|---|---|---|---|---|
| REQ-004 | Day-2 TikTok post cannot reach `post_scores`; safety pull succeeds | unit | `pytest tests/test_learning_maturation.py -x` | ❌ Wave 0 |
| REQ-005 | Threshold fires above n, not below; threshold is variance-derived (AST scan for no hardcoded literal) | unit + static | `pytest tests/test_learning_evidence.py -x` | ❌ Wave 0 |
| REQ-006 | Playbook NOT NULL migration; `PlaybookEntry` has no boolean shortcut; single-writer AST scan | unit + static | `pytest tests/test_playbook_writer.py -x` | ❌ Wave 0 |
| REQ-019 | Safety-gate failure excludes from reward pool; negative-signal flag vetoes reinforcement; winsorization before update | unit | `pytest tests/test_learning_scoring.py -x` | ❌ Wave 0 |
| REQ-020 | Percentile rank in `[0,1]`; breakout rate tracked separately; tier reclassification changes benchmark | unit | `pytest tests/test_learning_scoring.py -x` | ❌ Wave 0 |
| REQ-022 | 12-obs channel posterior between raw and pooled; strong contrary evidence not shrunk | unit | `pytest tests/test_posteriors.py -x` | ❌ Wave 0 |
| REQ-023 | Promotion/demotion read the same threshold constant; held-out disjoint from motivating set; rollback restores prior version with no recomputation; rollback frequency logged | unit + integration | `pytest tests/test_strategy_promotion.py -x` | ❌ Wave 0 |
| REQ-024 | Synthetic step-change freezes updates for the defined window; correlated cross-asset drop classified platform-side | unit | `pytest tests/test_step_change.py -x` | ❌ Wave 0 |
| Criterion 2 (noise) | System fed pure noise at correct volume does not fire, across multiple seeds | integration | `pytest tests/test_learning_noise_negative.py -x -m slow` (may be `slow` if it runs a real cascade) | ❌ Wave 0 |
| Competitor-prior (optional) | Prior seeded from a trust-floor-cleared pattern; `n_obs` unaffected; `evidence_source` correctly labelled | unit | `pytest tests/test_competitor_priors.py -x` | ❌ Wave 0 (if in scope — see Open Question 2) |

### Sampling Rate

- **Per task commit:** the relevant new `tests/test_learning_*.py` file, `-x -m "not slow"`.
- **Per wave merge:** full non-slow suite, chunked per Phase 4/5 precedent.
- **Phase gate:** full suite green, plus the seeded mechanism cycle (constructed data) that Phase 5's
  own gate plan used, plus an explicit, named human-verification list of what still needs real cycles —
  not a claim that the mechanism proof is the live proof.

### Wave 0 Gaps

- [ ] `tests/test_learning_maturation.py` — REQ-004
- [ ] `tests/test_learning_evidence.py` — REQ-005, including the AST-scan-for-no-hardcoded-literal test
- [ ] `tests/test_playbook_writer.py` — REQ-006, migration 012's NOT NULL + provenance columns
- [ ] `tests/test_learning_scoring.py` — REQ-019, REQ-020
- [ ] `tests/test_posteriors.py` — REQ-022
- [ ] `tests/test_strategy_promotion.py` — REQ-023, extending `strategy/cascade.py`'s existing test module or a new sibling
- [ ] `tests/test_step_change.py` — REQ-024
- [ ] `tests/test_learning_noise_negative.py` — Criterion 2's negative result
- [ ] Migration `012_playbook_posteriors_provenance.sql` — the NOT NULL + provenance-column changes named throughout this document
- [ ] `config/invariants.yaml` additions: `step_change_freeze_cycles: null`, a re-purposed/expanded `evidence_thresholds`, a shrinkage-strength key, and (if competitor-priors are in scope) a competitor-prior-weight key — all `null` by default

## Security Domain

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---|---|---|
| V2 Authentication | No | This phase adds no new external-facing auth surface. |
| V3 Session Management | No | No new sessions; reuses `run_agent_stage`/`run_structured_call`'s existing one-session-per-stage discipline (REQ-031). |
| V4 Access Control | Yes | REQ-006/REQ-007's single-writer pattern (AST-scanned) is this phase's access-control mechanism — no new tool/permission surface, but a new table pair (`playbook` writer, `posteriors` writer) needs the same scan Phase 5 built for `agent_scorecards`/`post_scores`. |
| V5 Input Validation | Yes | The noise-negative-result test (criterion 2) IS a security control in addition to a correctness one: a metrics pipeline that fires a strategy change on adversarial or corrupted input is an integrity failure with the same shape as a prompt-injection finding Phase 5 closed (T-05-01). Any external-observable input to this phase's scoring path (platform-reported metrics) should be treated with the same "do not trust the shape" discipline `metrics/collector.py::_observations` already applies (booleans excluded, non-numeric skipped and logged rather than coerced). |
| V6 Cryptography | No | No secrets or crypto material touched by this phase. |

### Known Threat Patterns for this stack

| Pattern | STRIDE | Standard Mitigation |
|---|---|---|
| A playbook entry's confident-looking `posterior_prob` at `n_obs=0` (competitor-prior-only) is read as measured fact by a later agent prompt or human reviewer | Tampering (of belief, not data) / Repudiation | The `PlaybookEntry` provenance design above — `evidence_source` and `n_obs` must always travel together in any retrieval path, never `posterior_prob` alone. |
| A corrupted or adversarially-shaped metrics feed (e.g., a compromised or buggy Zernio response) triggers a spurious strategy promotion | Tampering | Criterion 2's noise-negative-result test IS the mitigation, run as a standing regression, not a one-time proof; REQ-005's evidence threshold is itself a rate-limiter against single-observation manipulation. |
| A second, unscanned write path to `playbook`/`posteriors` (mirroring Phase 5's own near-miss with `agent_scorecards`) | Elevation of Privilege | Extend `tests/test_scorecard_writer.py`'s AST scan (or a sibling module built the same way) to cover the two new tables from day one, not as a Phase 6 code-review afterthought — Phase 5's own T-05-13/T-05-04 findings show this class of gap is real and has been caught here before. |
| A deleted/gone post retried forever, exhausting Zernio's rate-limit budget and starving OTHER publications' real readings | Denial of Service (against the system's own data pipeline) | The typed `PostNotFound` recommendation above, scoped as a follow-up; until built, the existing `RATE_LIMIT_RESERVE`/proactive-backoff logic (D-45) bounds the damage per cycle even though it does not eliminate the waste. |

## Sources

### Primary (HIGH confidence — this session's own direct reads)

- `db/migrations/002_full_schema.sql` — full schema for `strategies`, `publications`, `metrics_
  timeseries`, `post_scores`, `posteriors`, `playbook`, `experiments`, `agent_scorecards`, read in full
  this session.
- `metrics/collector.py` — read in full; the maturation windows, gap-detection tiering, and the
  generic-`PlatformError`-is-retryable finding all come from this file.
- `connectors/zernio_client.py` and `connectors/fakes/fake_zernio.py` — read the status-code handling
  and the analytics field lists directly.
- `strategy/correlation.py`, `strategy/allocator.py`, `strategy/cascade.py`, `learning/scorecards.py`,
  `agents/hypotheses.py`, `config/settings.py` — read directly for every code-pattern claim and every
  file:line citation above.
- **Direct read-only queries against the production Supabase database this session**: `publications`,
  `accounts`, `events` (metrics.% category), `channels`, `assets`, confirming the metrics-collector
  finding and the current asset/channel count.
- `.planning/phases/05-agent-team-and-strategy-cascade/05-VERIFICATION.md` and `05-SECURITY.md` —
  read in full; the honest-partition precedent and the `activate_strategy` bootstrap-only finding.
- `.planning/phases/04-research-engine/04-VERIFICATION.md` — read in full; the honest-scoping precedent
  and the `PATTERN_MIN_EXAMPLES`/`PATTERN_MIN_CREATORS` trust-floor citation.
- `.planning/ROADMAP.md`, `.planning/REQUIREMENTS.md` — read in full for Phase 6's criteria, `Depends
  on` line, and REQ-004/005/006/019/020/022/023/024's exact verification text.

### Secondary (MEDIUM confidence)

- `MEDIA_SYSTEM_BRIEF.md` §B2 Stage 7 (cadence pyramid, `[CITED]`) and §B3 (governance layers,
  `[CITED]`) and the hierarchical-pooling/percentile-scoring paragraphs (§A5-adjacent, described but not
  formula-sourced).

### Tertiary (LOW confidence — this research's own synthesis, all logged in the Assumptions Log)

- The CI-half-width formulation of REQ-005's threshold (A1).
- The shrinkage-strength-equals-evidence-threshold symmetry argument (A2).
- The recommendation to use `n_obs`/inverse-CI-width rather than a stochastic Thompson draw as the
  `bandit` seam's confidence signal (A5).
- The competitor-prior schema design (migration 012 columns, A3) — architecturally motivated by this
  session's reading of the schema and the operator's stated concern, not sourced from any external
  authority on Bayesian meta-analysis (which does have a formal literature on this exact problem —
  "informative priors from historical/external data" — that a future pass could consult if the
  simple point-estimate-seeding approach here proves too coarse).

## Metadata

**Confidence breakdown:**
- Data partition (the phase's central deliverable): HIGH — grounded in direct reads of this session's
  own database queries and this codebase's own existing seams (`activate_strategy`, `write_post_score`,
  the `bandit` callable).
- Metrics-collector finding: HIGH — verified by direct production query, not inference.
- Statistical formulas (REQ-005's threshold, REQ-022's shrinkage `k`, the Thompson-sampling mapping):
  LOW-MEDIUM — standard textbook mathematics presented as a recommendation, explicitly not sourced from
  this project's own prior decisions because none exist yet; every one is in the Assumptions Log.
- Competitor-prior architecture: MEDIUM — the schema/provenance design is a direct, careful response to
  a stated risk and follows this codebase's own established patterns closely, but it is new synthesis
  from this session, not a verified prior decision.

**Research date:** 2026-09-06
**Valid until:** re-verify before planning if `config/invariants.yaml`, `db/migrations/`, or
`strategy/cascade.py::activate_strategy` change before this phase is planned — all three are actively
being touched by adjacent work (Phase 2.1, Phase 3's 03-06 in progress) and this research's file:line
citations will drift.
