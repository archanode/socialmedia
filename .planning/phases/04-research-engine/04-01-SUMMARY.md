---
phase: 04-research-engine
plan: 01
subsystem: research
tags: [creative-center, tiktok, trend-velocity, digest, httpx, rate-limiting, fixtures, fail-closed]
status: complete

requires:
  - phase: 01-foundation
    provides: "config/settings.py fail-closed invariant readers, db/client.py get_conn + log_event, connectors/ports.py NotificationPort, connectors/fakes/base.py FakeAdapterBase, notify/ NullNotifier"
  - phase: 02-publish-path
    provides: "connectors/tiktok_oauth.py _scrub truncation discipline; metrics/collector.py D-45 rate-limit precedent; db/migrations/002_full_schema.sql trend_signals + research_findings"
  - phase: 03-generation-pipeline
    provides: "generation/higgsfield_cli.py CreditBalanceUnavailable refusal idiom; tests/fixtures/generation/ verbatim-envelope precedent (WINDOWS #4)"
provides:
  - "research/ package: the API-tier ingest spine, proven end to end against a LIVE source with no login, no browser and no proxy"
  - "research/creative_center.py: the DISCOVERED live endpoint (POST /CreativeOne/KnowledgeAPI/GetHashtagList), typed client, in-band-refusal detection, Retry-After honouring, day-idempotent snapshot_trends"
  - "research/velocity.py: criterion 5's formula with VelocityUnmeasurable refusal semantics"
  - "research/digest.py: build -> render -> persist -> page with per-line row-id traceability and an AST-proven absence of any model call"
  - "connectors/fakes/fake_creative_center.py: the first research fake grounded in captured envelopes rather than placeholders"
  - "tests/fixtures/research/creative_center/: six verbatim live envelopes + provenance README + capture manifest, for 04-02..04-06"
  - "config: competitor_median_min_n (null, refuses) and research_trigger_enabled (false) with their settings.py getters"
affects: [04-02, 04-03, 04-04, 04-05, 04-06, 05-strategy-cascade, 06-learning-loop]

actuals:
  tokens: 96000
  tasks: 3
  commits: 5

tech-stack:
  added: ["beautifulsoup4 4.15.0", "lxml 6.1.3", "google-api-python-client 2.200.0 (pinned, installed by 04-05)", "nodriver 0.50.3 (pinned, installed by 04-03)", "camoufox 0.5.5 (pinned, installed by 04-03)"]
  patterns:
    - "endpoint discovery by walking the site's own route manifest into its lazy chunk, rather than trusting a documented path"
    - "in-band refusal detection: HTTP 200 carrying a rejection body is a refusal, and the status line is not the signal"
    - "unit discipline at the column boundary: an index may drive a ratio but may never fill a column named for a count"
    - "cadence as the proactive rate-limit control where no quota header exists to be proactive with"
    - "fake loads its envelopes from the fixture files at construction, with no composed fallback"
    - "traceability asserted per LINE, not per message: the row id must sit on the same line as the claim it explains"

key-files:
  created:
    - research/__init__.py
    - research/creative_center.py
    - research/velocity.py
    - research/digest.py
    - connectors/fakes/fake_creative_center.py
    - tests/test_creative_center.py
    - tests/test_digest.py
    - tests/test_trend_velocity.py
    - tests/fixtures/research/creative_center/
  modified:
    - requirements.txt
    - config/invariants.yaml
    - config/settings.py
    - connectors/fakes/__init__.py
    - tests/test_fakes.py
    - tests/test_permission_discipline.py
    - tests/test_no_text_render_bypass.py
    - .planning/phases/04-research-engine/04-01-PLAN.md
    - .planning/phases/04-research-engine/04-RESEARCH.md

key-decisions:
  - "The documented creative_radar_api endpoint is RETIRED for anonymous callers and returns HTTP 200 carrying {code: 40101, msg: 'no permission'} — the live surface is POST /CreativeOne/KnowledgeAPI/GetHashtagList, found by walking the trends page's own route manifest into static/js/async/2424.*.js"
  - "trend_signals.uses_48h is written NULL, ALWAYS, and deliberately: publishCnt is a trailing-window total, so differencing two daily snapshots yields (arrivals − expiries), not a 48-hour count. There is no honest 48h count on this surface and none is fabricated"
  - "velocity_ratio is derived from the source's normalised popularity curve, which is legitimate only because the ratio is scale-invariant — the normalisation constant cancels. The row is self-describing: uses_48h NULL means the curve basis"
  - "A curve shorter than the requested window is VelocityUnmeasurable('baseline_window_incomplete'), not a noisier measurement — and it fires on real data (a 90-day request returned a 62-point curve)"
  - "competitor_median_min_n ships null and REFUSES; 04-RESEARCH's ~10 is Assumption A2, borrowed from a pattern-trust floor rather than sourced for a median denominator"
  - "The staging cutoffs are analytical constants in research/velocity.py, NOT config/invariants.yaml, because nothing in this phase reads a stage as a decision trigger — REQ-008 covers thresholds that gate strategy"
  - "D-52 correction applied: nodriver is AGPL-3.0 too, so zendriver's exclusion is redundancy, never licence"

metrics:
  duration: "~2h"
  completed: 2026-09-04
  suite_before: 1432
  suite_after: 1528
  live_cost_usd: 0.00
---

# Phase 4 Plan 01: Creative Center tracer Summary

One live TikTok trending hashtag travelled the whole research spine on day one — anonymous HTTPS
fetch, velocity staging, a `trend_signals` row, a persisted digest, an operator page — and the
endpoint every source names turned out to be dead.

## What was built

| Artefact | What it does |
|---|---|
| `research/creative_center.py` | Typed `httpx` client for the anonymous Creative Center surface; in-band refusal detection; `Retry-After` honouring in both RFC 9110 forms; day-idempotent `snapshot_trends` |
| `research/velocity.py` | Criterion 5 (`trailing_48h / (trailing_30d / 15)`), three-way staging, and `VelocityUnmeasurable` |
| `research/digest.py` | `DigestModel` → deterministic plain text → `research_findings` row → one `NotificationPort.page`, with every claim carrying its source row id |
| `connectors/fakes/fake_creative_center.py` | The first research fake grounded in captured envelopes; also exposes an `httpx.MockTransport` so the production client runs unmodified |
| `tests/fixtures/research/creative_center/` | Six verbatim live envelopes, a provenance README, and a capture manifest |

## The finding that mattered most: the endpoint moved, and it fails as a 200

`04-01-PLAN.md`, `04-RESEARCH.md` and every public write-up name the `creative_radar_api` family.
For an anonymous caller it is retired:

```
GET https://ads.tiktok.com/creative_radar_api/v1/popular_trend/hashtag/list?...
  -> HTTP 200
  {"code":40101,"msg":"no permission","request_id":"..."}
```

**HTTP 200 with the refusal in the body.** A client branching on `response.status_code` would have
read that as success and ingested nothing, forever, without ever raising — the `fake_research`
docstring's silent-stall hazard arriving through the front door rather than through a broken
selector. It is captured as a fixture and the parser refuses on it explicitly.

The live surface was found by walking the trends page's own route manifest
(`route-manifest-main.*.js`) into its lazily-loaded chunk (`static/js/async/2424.7fa18601.js`),
which contains the request builder verbatim:

```
POST https://ads.tiktok.com/CreativeOne/KnowledgeAPI/GetHashtagList
{"timeRange": 7|30|90, "countryCode": "US", "industryID": ..., "page": 1, "limit": N}
-> {"BaseResp": {"StatusCode": 0}, "items": [...], "pagination": {...}}
```

**The `[V]` no-login claim HOLDS.** No login, no cookies, no browser, no proxy, no signed headers —
plain `httpx` from this machine's own IP. The phase's sequencing (Creative Center first, precisely
because it needs none of the operator-blocked machinery) is intact. The path changed; the premise
did not.

## Measured limits of the anonymous surface — `[V]`, and only what was measured

| Fact | Evidence |
|---|---|
| `limit` is clamped to **3** items | `limit: 20` returned 3 with `pagination.limit` rewritten to 3; `limit: 2` returned 2 with `hasMore: true`. Both directions, so 3 is a ceiling rather than the trending population |
| `pagination.totalCount` is **not** a population count | It reported `3` under both `limit: 20` and `limit: 2`. Nothing treats it as "how many exist" |
| `timeRange` accepts only 7 / 30 / 90 | The bundle's own enum; anything else returns an empty list with `StatusCode: 0`, so the client refuses out-of-enum values locally rather than shipping a silent nothing |
| **No rate-limit header of any kind** on any response | Recorded per-capture in `manifest.json` — and recorded as a deliberate negative result, not a gap |

**Rate limits remain unknown, and that is stated rather than papered over.** Six requests spaced two
seconds apart is not a probe, and inventing a requests-per-hour figure from it would be exactly the
`[M]`-into-fact laundering CLAUDE.md warns about. 04-RESEARCH Assumption A7 is still open. What
shipped instead: the reactive half of D-45 in full (`Retry-After` parsed in both forms, one bounded
retry, backoff written to the event log), and CADENCE as the proactive half — `SNAPSHOT_CADENCE_HOURS
= 24` — because `metrics/collector.py`'s "stop before the 429" needs a remaining-quota header and
this surface sends none.

## The unit problem, and why `uses_48h` is always NULL

Each item carries two numbers that look interchangeable and are not:

* `publishCnt` — an integer count of posts using the hashtag **within the requested window**.
* `popularityCurve` — a daily series whose values are a **normalised popularity index**: floats,
  window maximum exactly `100`, no unit.

Two consequences, both load-bearing:

1. **`velocity_ratio` comes from the curve, and that is legitimate**, because
   `sum(last 2) / (sum(all 30) / 15) == mean(last 2) / mean(all 30)` — any constant multiplier over
   the whole series cancels. The levels are meaningless; the ratio is not.
2. **`uses_48h` is written NULL, always.** The obvious shortcut is wrong: `publishCnt` is a
   *trailing-window total*, so `publishCnt(t) − publishCnt(t−2d)` equals (posts added in the last two
   days) − (posts that fell off the back of the 30-day window), and those terms are not separable
   from outside. The result would look like a 48-hour count and sit in a column named for one while
   being neither. `uses_30d` **is** populated, from a 30-day request, because there the name and the
   number agree.

The row is therefore self-describing without a schema change: `uses_48h IS NULL` means the curve
basis, and `research.trend_staged` records `basis` explicitly for anyone querying.

**This is a partial miss against the plan's must-have** ("wrote trend_signals rows … with uses
counts"), stated plainly rather than smoothed over: one of the two count columns is populated with a
real measurement and the other is honestly empty. Filling it would have satisfied the wording and
falsified the row.

## The tracer, live

`tests/test_creative_center.py::test_live_creative_center_end_to_end` (`-m slow`) passed:

- live fetch → 3 real trending hashtags;
- staged into `trend_signals` (`platform` tiktok, `kind` hashtag, `stage` in the CHECK set,
  `velocity_ratio` > 0, `uses_30d` > 0);
- digest built, persisted to `research_findings` (`source_type` `digest`, `tags` = the source row
  ids), rendered, and paged once to a recording `NotificationPort`;
- every named trend in the rendered body carries `[#<row_id>]` **on the same line**.

Real staging spread from the captured 30-day envelope: `sohochic` 1.206 → **rising**,
`tiktokshopbacktoschool` 0.598 → **saturated**, `creatorcareerprogram` 0.270 → **saturated**.

> **CORRECTION, 2026-09-05 (04 review CR-02).** This paragraph originally read: "The same
> `sohochic` over a 90-day window stages **peak** at 0.929 — the window is part of the claim, which
> is why it is stored alongside it." **Both halves of that were wrong.**
>
> **The number was wrong.** `velocity_from_daily_series` divided by a hardcoded
> `BASELINE_WINDOWS = 30/2 = 15` no matter how long the supplied series was, so every non-30-day
> window came out scaled by `30/n`. 0.929 is 1/3 of the true value. Re-measured against the same
> captured envelope (`tests/fixtures/research/creative_center/hashtag_list_90d_us.json`) after the
> fix: `sohochic` over 90 days is **2.788 → rising**, not 0.929 → peak. The sign of the finding
> inverts — the hashtag the 30-day window called rising is rising harder over 90 days, where the
> original text had it flattening off. Also re-measured from the same 90-day envelope: `rushready`
> **1.091 → saturated** (mid-band ratio, and the series maximum sits outside the trailing window,
> which is the branch `stage_for`'s `history` argument exists for), and `quietonthecreek` still
> **refused** on `baseline_window_incomplete` with its 62-point curve. The 30-day figures above are
> unaffected — 30 was the only window the old divisor was correct for, which is why this survived
> to review.
>
> **The claim about storage was wrong.** The window is NOT stored alongside the ratio.
> `trend_signals` (`db/migrations/002_full_schema.sql`) has `velocity_ratio`, `stage`, `uses_48h`,
> `uses_30d` and `detected_at`, and no column naming the baseline period, so a 90-day row and a
> 30-day row are indistinguishable once written. `research/trends.py::_trailing_baseline` keeps its
> own rows honest by trimming to 30 days before calling in; `research/creative_center.py` passes
> `period_days` straight through and does not. That gap is real, is unfixed, and is recorded in
> `research/velocity.py`'s module docstring — closing it needs a schema column and a decision about
> existing rows, which is a migration, not a fix-pass edit. The production stage uses the default
> 30-day window, so no row written to date is affected by either defect.

Cost: **$0.00**. No model call anywhere in this plan, by design and proven by AST.

## Refusal semantics, proven on real data

`VelocityUnmeasurable` fires on a genuinely observed case rather than a constructed one: the captured
90-day envelope contains `quietonthecreek` with a **62-point curve for a 90-day request** — the
hashtag did not exist for the whole window. It gets **no row**, and
`research.velocity_refused` records the identifier, the reason and the series length.

Accepting it silently would have been wrong in the worst direction: brand-new hashtags, the exact
population a trend detector exists to surface, would all have been compared against a shorter
baseline than the stored number claims, and all of them would have looked calm.

Other refusals: `baseline_zero` (no `inf`, no `0.0`, no "0/0 means steady"), `window_missing`,
`window_negative`, `series_too_short`.

## Mutation verification

Three mutations applied, run, and reverted:

| Mutation | Result |
|---|---|
| `_existing_today` always returns an empty set (idempotency guard removed) | `test_rerunning_the_same_day_writes_no_duplicate_rows` FAILED (`[4,5,6] == []`). Exactly one test, and the right one |
| `baseline_window_incomplete` raise made unreachable (refusal falls through to a computed ratio) | `test_a_short_series_refuses_rather_than_quietly_rebasing` and `test_an_unmeasurable_identifier_gets_no_row_and_a_logged_refusal` both FAILED |
| `RISING_RATIO_MIN` 1.20 → 1.25 | `test_the_cutoff_VALUES_are_pinned_not_merely_referenced` and `test_hardcoded_ratios_stage_as_documented[1.2-rising]` FAILED |

**The third mutation exposed a hole in my own test and it is worth recording.** The boundary
parametrization computed its inputs *from* the constants, so moving a constant moved the test input
with it and every row still passed — a test that looks like it pins a threshold and pins only the
comparison operator. Both forms now exist deliberately: symbolic rows catch `>=` becoming `>`,
literal rows and an explicit `== 1.20` catch the value moving. Neither catches the other's mutation.
Vacuous until caught: **1 test**.

The grounding check carries its own guard for the same reason — a subset assertion passes trivially
against an empty set, so `test_the_grounding_check_would_actually_catch_an_invention` feeds it a
field (`engagementScore`) the live surface has never sent and asserts it is rejected.

## Deviations from Plan

### Auto-fixed issues

**1. [Rule 1 — Bug] `parse_retry_after` crashed on a malformed header**

- **Found during:** Task 2, by a test written against the parser's own contract.
- **Issue:** `email.utils.parsedate_to_datetime` **raises** `ValueError` on an unparseable string on
  Python 3.14 rather than returning `None`. A garbage `Retry-After` would have taken down an entire
  nightly ingest — over a response the client was already giving up on.
- **Fix:** wrapped in `try/except (TypeError, ValueError)` returning `None`, with the reason in a
  comment so a later tidy-up does not remove it.
- **Commit:** `51eb726`

**2. [Rule 1 — Bug] `stage_for` mis-staged a perfectly flat series**

- **Found during:** Task 3, by `test_a_flat_series_stages_peak`.
- **Issue:** the peak-position branch used `argmax`, and a flat series has thirty equal maxima with
  `max()` returning the **first** — so a hashtag sitting exactly at its plateau staged `saturated`,
  the one outcome that branch exists to distinguish it from.
- **Fix:** compare the trailing window's own maximum against the series maximum. Tie-safe by
  construction rather than by luck.
- **Commit:** `57dd8d8`

**3. [Rule 1 — Bug] `TrendingHashtag.industry_ids` rejected real envelopes**

- **Found during:** Task 2, on the first run against a captured body.
- **Issue:** the model declared `list[str]`; the surface sends `industryIDs: [22000000000]` — JSON
  **numbers**. Pydantic v2 correctly refuses to coerce, so every ingest containing an industry-tagged
  hashtag would have raised.
- **Fix:** a `mode="before"` validator stringifying, matching what the site's own bundle does
  (`.map(e => String(e))`).
- **Note:** this is a small live instance of the whole argument for fixtures. A fake built from a
  guessed shape would have emitted strings, the grounding test would have passed against it, and the
  mismatch would have waited for production.
- **Commit:** `28c8416`

**4. [Rule 1 — Evidence] The plan's zendriver rationale was void, and is corrected in place**

- **Issue:** `04-01-PLAN.md` Task 1 and `04-RESEARCH.md` both excluded zendriver as AGPL-3.0 "pending
  a licensing decision this project has not made". **`nodriver` — the phase's primary scraper — is
  also AGPL-3.0**, verified against PyPI's `license` metadata for 0.50.3 and GitHub's licence API.
  SPIKE-003 asserted a contrast with "nodriver's more permissive licensing" without checking it, and
  the plan inherited the error.
- **Fix:** D-52 (operator, 2026-09-04) accepts AGPL — internal tooling, never distributed, no
  third-party network interaction. Both documents corrected in place with the correction marked
  rather than silently rewritten. zendriver stays out on **redundancy** (nodriver + camoufox already
  give two independent detection surfaces); the licence line is gone.
- **Also recorded:** camoufox's own metadata disagrees with itself — PyPI says MIT,
  `daijro/camoufox` says MPL-2.0. The MIT claim is not quoted anywhere.
- **Commit:** `6b09f38`

**5. [Rule 3 — Blocking] `research/` tripped a second drift guard**

- **Issue:** `tests/test_no_text_render_bypass.py::test_the_scanned_package_list_has_not_drifted`
  fails on any top-level package that is neither scanned nor explicitly listed as irrelevant. Not the
  guard named in the plan (`test_permission_discipline.py`, which was handled in the package's own
  commit as instructed).
- **Fix:** listed as irrelevant with a **checkable** ground rather than an assertion — nothing in
  `research/` composes a generation prompt, and the digest path is AST-proven to make no model call at
  all — plus the condition under which that stops being true.
- **Commit:** `51eb726`

### Deliberate departures from the plan text

- **`compute_velocity(uses_48h, uses_30d)` kept its exported name but its parameters are documented
  as `trailing_48h` / `trailing_30d`.** The formula is unit-agnostic (see above); naming the
  parameters for counts would have invited exactly the mixing the module warns against.
- **No `publishCnt`-delta velocity basis was built**, though the plan directs deriving the 48h figure
  from accumulated snapshot deltas. That derivation is not sound against a trailing-window total —
  reasoning above. Recorded as a finding, not skipped work: if a later plan needs a count-based
  basis, the honest route is a source that reports a *daily* count, not a differenced cumulative one.
- **Task 1's checkpoint was not re-asked.** The operator had already approved all five packages with
  per-package evidence; that evidence is recorded in `requirements.txt` rather than re-derived.

## Authentication gates

None. This is the whole reason Creative Center leads the phase: no login, no token, no purchase, no
operator action of any kind was needed at any point.

## Known Stubs

None. Every module in this plan is production-quality and wired end to end; nothing returns a
hardcoded empty value or a placeholder. `uses_48h` is NULL by a documented decision, not by an
unfinished code path, and `competitor_median_min_n` is null by governance design with a getter that
refuses — 04-02's outlier scoring will hit that refusal, which is the intent.

## Threat Flags

None beyond the plan's own register. `T-04-01` (hammering an undocumented surface) is mitigated by
the daily cadence plus `Retry-After` honouring; `T-04-02` (hostile identifiers reaching Telegram) by
verbatim storage with escaping delegated to `notify/telegram.py` and asserted by
`test_a_hostile_identifier_is_stored_and_rendered_verbatim`; `T-04-03` (silent empty ingest) by
`research.empty_ingest` plus digest sections that render "no data" explicitly rather than vanishing;
`T-04-SC` (pip installs) by the operator's sign-off.

One thing worth flagging forward rather than filing as a threat: **the discovered endpoint is
undocumented and was found by reading a minified bundle.** It will move again. The fixtures, the
capture manifest and the slow re-capture test exist so that the next move is a diff rather than an
investigation.

## What the next plans get

- **04-02** — `trend_signals` rows to build the full digest on, `DigestModel`'s section-list shape,
  and `get_competitor_median_min_n()` already refusing.
- **04-03** — `nodriver` / `camoufox` pinned and approved, with the 3.14 import breakage carried
  forward in `requirements.txt`; `research_trigger_enabled` already false.
- **04-05** — `google-api-python-client` pinned and approved.
- **04-06** — the cadence constant, the trigger flag, and a working `snapshot_trends` → `deliver_digest`
  path to wrap in a pipeline stage.

## Requirements — nothing newly completed, deliberately

The plan's frontmatter lists `[REQ-008, REQ-009]`, and **neither was checked off**, because neither
was newly satisfied here:

- **REQ-008** was already Complete at 01-05. The two keys added to `config/invariants.yaml` inherit
  its hook protection automatically; adding a key to a protected file does not re-prove the file is
  protected.
- **REQ-009** is recorded **Partial** in `REQUIREMENTS.md`, and this plan neither advances nor
  regresses it. **This plan spends nothing** — no LLM call, no generation call, no paid API — so it
  has no call site that could carry the ledger-ordering proof REQ-009's note asks each spending
  phase for. Marking it complete on the strength of a phase that never spent would be exactly the
  auto-check STATE already had to undo once for this requirement.

## Verification

- Full non-slow suite: **1,528 passed, 0 failed**, 47 deselected (baseline 1,432 / 46).
- Slow live tracer: **1 passed** against the live surface.
- Mutation-verified: 3 mutations, all caught, all reverted.

## Self-Check: PASSED

All created files verified present on disk; all five commit hashes verified in `git log`.
