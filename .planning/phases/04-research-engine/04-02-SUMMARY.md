---
phase: 04-research-engine
plan: 02
subsystem: research
tags: [outlier-scoring, median-grain, migration, five-layer-tagging, prompt-injection, cost-ledger, digest, traceability, maturation, fail-closed, mutation-testing]
status: complete

requires:
  - phase: 01-foundation
    provides: "config/settings.py fail-closed invariant readers; db/client.py get_conn + log_event; db/spend_guard.py check_spend_cap and the refusal-subclassing idiom; db/migrations/002_full_schema.sql competitors/competitor_posts/cost_ledger"
  - phase: 02-publish-path
    provides: "metrics/collector.py MATURATION_DAYS + DEFAULT_MATURATION_DAYS and the D-42 taper cadence; publications + metrics_timeseries as the own-performance sources"
  - phase: 03-generation-pipeline
    provides: "orchestrator/agent_stage.run_structured_call as the sanctioned second model entrypoint; generation/copy.py's check-cap -> ledger -> call ordering and its observe-at-call-time test shape; generation/qa_gates.py's injectable classifier seam"
  - phase: 04-research-engine
    plan: 01
    provides: "research/digest.py's DigestModel + renderer + deliver path; config competitor_median_min_n (null, refusing); tests/fixtures/research/ layout"
provides:
  - "db/migrations/006_competitor_median_grain.sql: competitor_medians at the (competitor_id, platform) grain, and competitors.median_views redefined by a real COMMENT ON COLUMN as a display-only rollup"
  - "research/scoring.py: criterion 4's formula partitioned by platform, with per-partition InsufficientHistory and BaselineZero refusals and a fail-closed ScoringConfigNotSet"
  - "research/tagging.py: five-layer closed-vocabulary tagging through run_structured_call (Haiku), ledgered before the call, plus trusted_patterns at the roadmap's floor"
  - "research/digest.py: all four sections, every claim carrying a qualified row reference, own-performance maturation-filtered"
  - "tests/fixtures/research/seeded/ + tests/seeded_research.py: the first MULTI-PLATFORM competitor fixture in the repo, shared by three test files"
affects: [04-03, 04-04, 04-05, 04-06, 05-strategy-cascade, 06-learning-loop]

actuals:
  tokens: 38500
  tasks: 3
  commits: 6

tech-stack:
  added: []
  patterns:
    - "refusal by arithmetic rather than by branch: a refused partition writes a NULL median and the score UPDATE divides by that column, so x/NULL is NULL on every future code path through the file"
    - "the spend_guard subclassing rule INVERTED where the obvious handler is a per-item skip: a config refusal must be a sibling of the item refusals, never their parent"
    - "batch model answers matched to inputs by echoed identity, never by position"
    - "two-sided traceability: a claim line must carry a resolvable row reference AND the entities on the line must be that row's own"
    - "qualified reference tokens ([#post:N] / [#pub:N] / [#posts:a,b]) where a flat id list spans several tables"
    - "a shared multi-platform fixture, so a grain bug surfaces in three test files instead of none"

key-files:
  created:
    - db/migrations/006_competitor_median_grain.sql
    - research/scoring.py
    - research/tagging.py
    - tests/test_scoring.py
    - tests/test_tagging.py
    - tests/seeded_research.py
    - tests/fixtures/research/seeded/competitors.json
    - tests/fixtures/research/seeded/README.md
  modified:
    - research/digest.py
    - tests/test_digest.py
    - tests/conftest.py
    - tests/test_no_text_render_bypass.py

key-decisions:
  - "The outlier denominator lives at (competitor_id, platform) in a new competitor_medians table. competitors.median_views is KEPT because Brief §B5 names it, and redefined by a real COMMENT ON COLUMN as a display-only cross-platform rollup that nothing scores against"
  - "A refused partition is written as a competitor_medians row with median_views NULL and sample_n set, and the score UPDATE divides by that column — so the refusal is arithmetic, not a branch anyone has to remember"
  - "ScoringConfigNotSet is a SIBLING of the partition refusals, not their parent — inverting spend_guard's rule, because the obvious handler here is a per-partition skip and a missing floor caught by it would score nothing while looking fine"
  - "compute_outlier_scores does NOT touch competitors.last_scraped_at, contrary to the plan text: scoring did not scrape, and bumping it would hide a never-fetched competitor from 04-03's scraper"
  - "captured_json must carry views under ONE key with no alias list; normalisation belongs at each ingest seam, because a right-looking guess for the wrong unit reads as views and is not"
  - "The five layer vocabularies are engineering constants, not governance numbers, and stay out of config/invariants.yaml — a category name gates nothing. The pattern FLOORS are treated as governance-adjacent and take the conservative end of the roadmap's stated range"
  - "An all-unclear tag combination is excluded from trusted_patterns regardless of evidence: it routinely clears both numeric floors while meaning the classifier could not place any of them"
  - "OUTLIER_MIN_SCORE is 1.0 by definition (the account's own median), not by tuning — any other number would be an [M] and would need declaring as one"
  - "Own-performance reports EVERY collected metric_name rather than a hardcoded headline subset, because D-44 stores provider-verbatim names and a subset would be this module guessing which field is 'the headline' for platforms it has never seen"
  - "competitor_median_min_n remains null and REFUSING. Every scoring test injects its floor explicitly; two tests exercise the refusal with the invariant genuinely unset, and a third guards them from going vacuous if an operator ever sets it"

metrics:
  duration: "~3h"
  completed: 2026-09-04
  suite_before: 1528
  suite_after: 1602
  live_cost_usd: 0.00
---

# Phase 4 Plan 02: Outlier scoring, tagging, and the full digest Summary

Criterion 4's formula shipped exact and hand-verified, and the thing that made it wrong before it
was ever run — a single `median_views` column serving competitors the schema itself describes as
multi-platform — is now a `(competitor_id, platform)` table with a regression test that reads
`assert 0.25 == 3.0` the moment anyone pools it again.

## What was built

| Artefact | What it does |
|---|---|
| `db/migrations/006_competitor_median_grain.sql` | `competitor_medians` at `(competitor_id, platform)`; `competitors.median_views` redefined by `COMMENT ON COLUMN` as a display-only rollup |
| `research/scoring.py` | `views / that (competitor, platform)'s own median`, trailing 90d, with `InsufficientHistory` / `BaselineZero` per partition and `ScoringConfigNotSet` when the floor is unset |
| `research/tagging.py` | Five closed-vocabulary layers via bounded Haiku `run_structured_call`, ledgered before the call, plus `trusted_patterns` at the 5-examples/2-creators floor |
| `research/digest.py` | Four sections — trends, competitor outliers, recurring patterns, own performance — every claim carrying a qualified row reference, own performance maturation-filtered |
| `tests/fixtures/research/seeded/` | The repo's first **multi-platform** competitor fixture, hand-designed so every mutation has something to disagree with |

## The blocker: it was a grain problem, not a missing GROUP BY

`db/migrations/002_full_schema.sql` says two things that cannot both be honoured with one column:

```sql
-- Plural in the brief: one competitor, many platform handles.
platform_handles JSONB NOT NULL DEFAULT '[]',
-- Statistic, not money.
median_views     DOUBLE PRECISION,
```

`competitor_posts.platform` is per row. So a competitor accumulating TikTok and YouTube posts has
exactly one slot to hold their median in, and multi-platform is the **designed normal case**, not an
edge.

The seeded `Crossposter` makes the consequence concrete. Its TikTok median is **2,500** and its
YouTube median is **250,000**. Pooled, the median is **30,000**, and:

| Post | Correct score | Pooled score | What the operator would read |
|---|---|---|---|
| TikTok, 7,500 views | **3.00x** | 0.25x | a genuine 3x breakout, filtered out as a flop |
| YouTube, 250,000 views | **1.00x** | 8.33x | an utterly ordinary post, promoted as a breakthrough |

Not noisier — **inverted, on both posts, in the direction that makes the bigger platform look like
the better format.** That is criterion 4's own "big accounts get big numbers" failure with platform
scale substituted for account scale, and it is worse than the failure the criterion names because
the output still looks exactly like scores.

**How it was missed is worth recording.** 04-05's plan stated the assumption out loud — "covers
YouTube with zero scoring changes" — which is only true if the median is per-platform. 04-02's plan
implied the opposite. Two plans disagreed **in writing** and neither noticed, because every fixture
in the repo was single-platform by construction, so nothing could have caught it. The fix is
therefore as much `tests/fixtures/research/seeded/` as it is migration 006: one shared fixture with
a genuinely two-platform competitor, used by three test files.

### The refusal is arithmetic, not a branch

A partition below the floor writes a `competitor_medians` row with `median_views` **NULL** and
`sample_n` set, and the score UPDATE divides by that column:

```sql
UPDATE competitor_posts AS p
   SET outlier_score = v.views / cm.median_views
  FROM unnest(%s::bigint[], %s::double precision[]) AS v(post_id, views),
       competitor_medians cm
 WHERE p.id = v.post_id AND cm.competitor_id = %s AND cm.platform = %s
```

`x / NULL IS NULL`, so a refused partition produces NULL scores without a branch anyone has to
remember to write on the next code path through the file. The row still exists and still says
`sample_n = 5`, so "which partitions are below the floor and by how much" is a query rather than a
re-run.

### `competitors.median_views` survives, and is structurally excluded

Kept because Brief §B5 names it, and because the cross-platform median is a legitimate thing to
*show* ("this is a ~30k-views account overall"). Two independent proofs that it is display-only:

- **behavioural** — set it to `1.0` on every row, re-score, and every `outlier_score` is byte-identical;
- **structural** — an AST walk over `research/scoring.py`'s SQL literals asserts that any statement
  mentioning both `median_views` and the `competitors` table is an `UPDATE`. A `SELECT` would mean
  the rollup can reach a score whether or not today's arithmetic happens to use it.

The AST check carries its own anti-vacuity guard (it asserts it can see `competitor_medians` in the
SQL at all), because a walk that finds no SQL passes trivially.

## Criterion 1's checkable proxy

Criterion 1 asks for "a digest the operator would actually read", which is subjective. What shipped
is the structural proxy, and it is **two-sided on purpose**:

1. every indented claim line carries a reference token that resolves to a row the model actually read;
2. the entities rendered **on that line** — the competitor's quoted name, its url, the platform, the
   trend identifier, the pattern's five tag values — are that row's own.

Half 1 alone is passed by a fabricated line that borrows a real id. Half 2 alone is passed by a line
with no id at all. A companion test feeds the checker all three invention shapes (borrowed id, no
id, real id with someone else's name) and asserts each is rejected, so the checker cannot pass
vacuously — 04-01's grounding-check discipline applied to the renderer.

Reference tokens are **qualified**: `[#7]` trend (04-01's format, unchanged), `[#post:7]`,
`[#pub:7]`, `[#posts:1,2,3]`. A bare integer spans four tables here, and an ambiguous trace is one
query away from being no trace. `research_findings.tags` stays a flat int list (04-01's contract);
the qualified breakdown rides in the `research.digest_delivered` event, which is asserted.

### REQ-004 at the display layer

A publication inside its maturation window appears **only** in a pending list carrying its age and
its window — `PendingEntry` has no field capable of holding a metric value. That is deliberate:
a number printed beside a post in a weekly digest is a comparison whether or not the code calls it
one, because the reader does the comparing. Instagram matures at 3 days and TikTok at 10, so a
5-day-old post on each splits — one compared, one pending — and an unknown platform takes
`DEFAULT_MATURATION_DAYS`, the **longest** known window (the 03-05 strictest-not-loosest lesson).

A publication with one reading renders `first reading`, never `+0`. A rendered zero asserts a
measured flat week that nobody measured.

## Tagging: caged, ledgered, floored

Five layers as `Literal` tuples, so the worst a prompt-injected caption (T-04-05) can do is pick a
wrong enum **for its own post**; an out-of-vocabulary value leaves the post untagged with a logged
rejection and its batch-mates unaffected.

Batches are matched to answers **by echoed URL, never by position**. A model returning the right
number of items in the wrong order would otherwise tag every post in a batch with its neighbour's
answer, and nothing anywhere would raise.

`check_spend_cap` → `cost_ledger` INSERT → call, per batch, `generation/copy.py`'s contract. The
test observes the ledger **at call time**, which is what makes it about ordering rather than
presence.

Every vocabulary includes `unclear`, because a closed enum with no "I cannot tell" forces a
confident wrong answer, which is worse than an absent one once it is a row. The consequence is that
the all-unclear combination routinely clears both numeric floors — nine posts across three creators
in the seed — so it is **excluded from `trusted_patterns` regardless of evidence**. Reporting it
would make the digest's best-evidenced entry its least informative one.

## Mutation verification

Seven mutations, every one applied, run, and reverted. Three were the plan's mandatory set for Task 1.

| # | Mutation | Result |
|---|---|---|
| 1 | Floor check removed from `_median_or_refuse` | **5 red**, incl. `DID NOT RAISE InsufficientHistory` |
| 2 | `statistics.median` → `statistics.mean` | **10 red**, incl. `assert 1.013... == 3.0` |
| 3 | **Platform partition removed, medians pooled** | **12 red**, incl. `assert 0.25 == 3.0` and `assert ['all'] == ['tiktok', 'youtube']` |
| 4 | Both pattern floors removed | **3 red** |
| 5 | `cost_ledger` INSERT moved after the model call | **exactly 1 red** — the ordering test. All 21 presence assertions stayed green |
| 6 | Maturation filter removed | **2 red** |
| 7 | Invented competitor line hardcoded into `render_digest` | **1 red** — `line references a row the model never read` |

**Mutation 3 is the blocker's regression guard**, and it fails in the most legible way available:
`assert 0.25 == 3.0`. The three-times-its-own-median TikTok post reading as a quarter of median is
the bug itself, printed by the test runner.

**Mutation 5 is the one worth keeping in mind.** Moving the ledger row one statement later turned
exactly one test red out of twenty-two. Twenty-one assertions about the ledger row's existence,
category, agent role and count all still passed — which is precisely why the ordering test observes
the ledger from inside the classifier rather than after the call returns.

## Deviations from Plan

### Auto-fixed / deliberate departures

**1. [Rule 1 — Bug] `compute_outlier_scores` does NOT bump `competitors.last_scraped_at`**

- **Plan text:** "update the competitor's display rollup + last_scraped_at".
- **Issue:** scoring did not scrape. Bumping it would tell 04-03's scraper that a competitor it has
  never fetched was freshly fetched, and that competitor would be skipped for exactly as long as
  scoring kept running — a starvation bug with no symptom except missing data.
- **Fix:** the rollup is written, `last_scraped_at` is not, and a test
  (`test_scoring_does_not_touch_last_scraped_at`) pins it so a later tidy-up cannot restore the
  plan's wording by accident. A column named for one event is written only by that event.

**2. [Rule 2 — Correctness] `BaselineZero`, a refusal the plan did not ask for**

- **Issue:** a partition above the floor whose median view count is zero has no baseline, and
  `views / 0` raises inside a SQL UPDATE mid-run.
- **Fix:** a distinct partition refusal named after `research/velocity.py`'s `baseline_zero`, and for
  its reason: 0/0 is not "steady" and `inf` is not "a big outlier".

**3. [Evidence] No "headline metrics" subset was invented for own-performance**

- **Plan text:** "latest vs prior collected values for the headline metrics".
- **Issue:** D-44 stores `metric_name` as the provider's own field name, verbatim and
  platform-prefixed (`instagram.reach`, `tiktok.views`), precisely so that no cross-platform
  equivalence is asserted at write time. A hardcoded headline list would be this module guessing
  which provider field is "the headline" for platforms whose field lists are only known at
  collection time — an `[M]` dressed as a constant.
- **Fix:** every collected metric for a matured publication is reported. Recorded here rather than
  silently narrowed; if a headline mapping is ever wanted, D-44 says it belongs in one documented
  read-time place, which this is not yet.

**4. [Design] Batching matched by identity, and one call per batch rather than per post**

The plan says "batch into bounded structured calls" without saying how answers are matched.
Position-matching is the obvious implementation and is the dangerous one, so each item echoes its
`url` and unmatched answers are rejected as `unsolicited_url`.

**5. [Structure] `ScoringConfigNotSet` is a sibling of the partition refusals, not their parent**

`db/spend_guard.py` makes `SpendCapNotConfigured` a **subclass** of `SpendCapExceeded` so the
obvious handler catches the dangerous case too. That rule **inverts** here, and the inversion is the
interesting part: the obvious handler in `scoring.py` is a per-partition `except PartitionRefused:
skip`, so a missing floor caught by it would skip every partition in silence — a run that scored
nothing, refused nothing it could name, and looked fine. The rule is "make the dangerous case
reachable by the obvious handler" only when the obvious handler stops. Here it continues.

**6. [Bookkeeping] `tests/test_no_text_render_bypass.py`'s `research/` exclusion updated**

That tripwire excluded `research/` on the checkable ground that nothing in it composes a generation
prompt. `research/tagging.py` now makes a `run_structured_call`. The exclusion still holds — its
output is a closed enum that never reaches a renderer and nothing is handed to an image or video
model — and the comment now says so explicitly rather than leaving a reader to work it out. The
comment had already anticipated this for 04-04's self-heal.

### One test bug found and fixed during Task 3

`test_the_outlier_section_carries_scores_names_urls_and_tags` initially asserted that a `COMBO_A`
post appears among the outliers. It does not, and **that is the correct behaviour**: all five
`COMBO_A` posts score at or below their own medians (0.25x–0.80x), so the digest's best-evidenced
*pattern* contributes no *outliers* at all. The two sections are threshold-gated independently. The
assertion now states that fact rather than contradicting it.

## Authentication gates

None. No live call of any kind; the tagging model call runs entirely against an injected classifier
in tests. **Cost: $0.00.**

## Known Stubs

None. Every module is production-quality and wired end to end.

Two things are **deliberately absent rather than unfinished**, and both are refusals by design:

- `competitor_median_min_n` is still `null` and still refuses **all** scoring. See the governance
  item below.
- `_default_classifier` has never been executed against the live SDK — it is exercised structurally
  (AST: goes through `run_structured_call`, never `query`; carries `max_budget_usd` and the Haiku
  model) and behaviourally through the injected seam. First live execution belongs to 04-06's
  pipeline run, which is where a real Haiku call has a stage to sit in.

## Threat Flags

None beyond the plan's register. All six threats in it are mitigated and each mitigation has a test:

| Threat | Mitigation, and where it is proven |
|---|---|
| T-04-04 fabricated tiny-n median | `competitor_median_min_n` null=refuse + per-partition `InsufficientHistory`; mutation 1 |
| T-04-04b cross-platform pooling | migration 006's grain + the pooling regression test; **mutation 3** |
| T-04-05 prompt injection via captions | closed-vocabulary `Literal` layers, out-of-vocabulary rejected, batch-mates unaffected |
| T-04-06 unledgered tagging spend | check-cap → ledger → call, observed at call time; **mutation 5** |
| T-04-07 digest claims tracing to nothing | two-sided traceability test; **mutation 7** |
| T-04-08 immature metrics compared | `PendingEntry` cannot hold a value; **mutation 6** |

## Open governance item: `competitor_median_min_n`

**It ships null and REFUSES, and nothing here changed that.** 04-RESEARCH suggests ~10 as
Assumption A2 and says in the same breath that the number is borrowed — the brief's 5–10 floor was
for trusting a *pattern*, never for a median denominator.

Every scoring test injects its floor explicitly. Two tests exercise the refusal with the invariant
genuinely unset, and a third (`test_the_config_getter_is_still_unset`) guards those two from going
vacuous the day somebody sets it. **Until an operator writes a number, `compute_outlier_scores`
raises before touching a row, and the digest's outlier section renders empty with an explicit line
saying it may mean "not enough history" rather than "nothing found".**

For the operator: ~10 is a reasonable starting point and is where RESEARCH points, but it is a
choice, not a finding. It trades noisy scores for small competitors (too low) against starving the
new and small accounts the metric exists to surface (too high), and this system has no observations
of its own yet with which to argue either way.

## Requirements — nothing newly completed, deliberately

The plan's frontmatter lists `[REQ-005, REQ-004, REQ-009]` and **none was checked off**:

- **REQ-004**'s verification contract is about `post_scores` and a `provisional` sentinel no strategy
  path accepts. That is Phase 6. What shipped here is REQ-004's rule applied at the DISPLAY layer —
  real, tested, and not the requirement.
- **REQ-005**'s contract is about a strategy transition and a threshold derived from observed
  variance. Also Phase 6. This plan applies REQ-005's *thinking* to a median denominator with an
  operator-set constant, which is explicitly not the variance-derived threshold the requirement asks
  for.
- **REQ-009** is already `[x]` with a **Partial** traceability note asking each spending phase for
  its own ledger-ordering proof. Phase 4's tagging call site now carries one, and the note has been
  extended to say so. The checkbox was already ticked; the note is the honest place for the
  addition.

## What the next plans get

- **04-03 / 04-04** — a scoring contract to write into: `captured_json` must carry `views` as a
  number under exactly that key, and `posted_at` must be set or the post is invisible to both
  scoring and tagging. `competitors.last_scraped_at` is untouched by anything in this plan, so it
  remains a true scraper signal.
- **04-05** — the reason YouTube ingestion genuinely does need "zero scoring changes": the median is
  per-platform now, so YouTube rows score against YouTube rows. Its `key_link` claim is true as of
  migration 006 and was not before it.
- **04-06** — `compute_outlier_scores` → `tag_posts` → `deliver_digest` is the stage body, in that
  order. Note that the first will raise `ScoringConfigNotSet` until the operator sets the floor,
  which the stage should surface as a refusal rather than a crash.
- **05 / 06** — `trusted_patterns` returns evidence with every pattern (`examples`, `creators`,
  `post_ids`), which is the shape REQ-006's posteriors need as input.

## Verification

- Full non-slow suite: **1,602 passed, 0 failed**, 47 deselected (baseline 1,528 / 47). **+74.**
- Seven mutations applied, all caught, all reverted.
- No live call, no model call, no spend: **$0.00.**

## Self-Check: PASSED

All ten created/modified files verified present on disk; all six commit hashes verified in
`git log` (28d450d, 30bf035, 8de8c12, b047a5c, 5d133c7, ef151d3).
