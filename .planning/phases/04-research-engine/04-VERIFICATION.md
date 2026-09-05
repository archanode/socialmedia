---
phase: 04
slug: research-engine
status: gaps_found
verified: 2026-09-05
criteria_total: 5
criteria_met: 1
criteria_partial: 4
criteria_not_met: 0
score: 1/5 ROADMAP success criteria MET; 4 PARTIAL, each with the missing half named
behavior_unverified: 0
overrides_applied: 0
gaps:
  - truth: "Criterion 1 — a weekly digest per asset produced from REAL COLLECTED DATA"
    status: partial
    reason: >-
      The structural proxy holds and was re-proven independently. But of the digest's four
      sections only TRENDS has real data behind it, and only in the test database. The
      production database is at migration 004: `competitor_medians`, `selector_store` and
      migrations 005-008 are absent, so the research pipeline cannot execute in production at
      all. Production also holds 0 competitors, 0 metrics_timeseries rows and 0 trend_signals.
    artifacts:
      - path: "db/migrations/006_competitor_median_grain.sql"
        issue: "Applied to the test project only. Production `schema_migrations` stops at 004."
      - path: "research/digest.py:429-468"
        issue: "WR-04 unfixed — `_build_outliers` has no `posted_at` predicate and no aged-out score is ever cleared, so the section drifts to an all-time top-N under a header that claims a trailing window."
    missing:
      - "Apply migrations 005-008 to the production project"
      - "Close WR-04: window the outlier read and NULL scores that leave the scoring window"
      - "Populate `competitors` for at least one asset"
  - truth: "Criterion 2 — a deliberately broken selector triggers the LLM self-heal path"
    status: partial
    reason: >-
      The heal LOOP is met end to end and is the strongest-tested thing in the phase. The LLM
      inside it is not: every heal in the suite is driven by an injected fake or a faked SDK
      stream. No frontier model has ever produced a selector, no selector has ever seen a live
      page, and the seeded Instagram selector `script#__IG_POST_DATA__` is an invented element
      id that will not match any real Instagram page. REQ-017 is NOT met and is correctly
      unchecked.
    artifacts:
      - path: "research/selectors.py:807"
        issue: "`script#__IG_POST_DATA__` — invented id, confirmed present only in this repo's own constructed fixtures"
    missing:
      - "One live page capture through the proxy, and one real model-generated selector"
  - truth: "Criterion 3 — the scraper worker's egress IP differs from the publisher's ON A LIVE CHECK"
    status: partial
    reason: >-
      2 of 3 clauses proven. Clause 1 is UNMEASURED and cannot be measured: no residential
      proxy exists. Verified independently this session that the live check SKIPS (`3 skipped`,
      not `3 passed`).
    artifacts:
      - path: "tests/test_research_identity.py:621"
        issue: "pytest.skip(NO_PROXY_SKIP_REASON) — blocked on an unpurchased residential proxy"
    missing:
      - "A residential proxy subscription stored under `research_proxy_url`"
  - truth: "Criterion 4 — outlier scores computed as views ÷ that account's median in the same window"
    status: partial
    reason: >-
      The arithmetic and the (competitor_id, platform) grain are exact and unit-proven. The
      PRODUCTION PATH COMPUTES NOTHING: `competitor_median_min_n` ships null and
      `ScoringConfigNotSet` propagates, failing the `research_score` stage by design. No
      outlier score has ever been computed outside a test that passes the floor explicitly.
    artifacts:
      - path: "config/invariants.yaml:125"
        issue: "`competitor_median_min_n: null` — an operator governance number, unset"
    missing:
      - "An operator value for `competitor_median_min_n`"
  - truth: "The weekly run completes reliably enough to deliver a digest"
    status: failed
    reason: >-
      NEW FINDING, measured this session and recorded nowhere in 04-REVIEW.md or 04-SECURITY.md.
      The live end-to-end run failed on 1 of 2 attempts with
      `ResultError: Reached maximum budget ($0.1)` from the live Haiku tagging call.
      `tag_posts` has no exception handler around the classifier, so the error propagates
      through `run_score`, fails the stage, and `research_digest` never runs — the exact
      failure shape CR-04 fixed for the scrape stage, still live in the score stage for a
      transient model error.
    artifacts:
      - path: "research/tagging.py:520-590"
        issue: "No `except` around the classifier call; any model-call failure kills the whole weekly digest"
      - path: "research/tagging.py:238"
        issue: "`TAGGING_LLM_COST_USD = 0.0050` is a fixed estimate described as 'conservative'. A real call was refused at $0.10 — the ledger under-records by at least 20x, which is precisely the condition its own docstring says makes REQ-009's breaker trip LATE."
    missing:
      - "Degrade tagging failure to a recorded skipped source rather than a stage failure"
      - "Validate `TAGGING_LLM_COST_USD` against a measured cost, or raise it"
human_verification:
  - test: "Read the live-delivered digest end to end (04-VALIDATION.md's one Manual-Only row for criterion 1)"
    expected: "Every line specific, sourced, and actionable — not generic prose"
    why_human: "'Genuinely worth reading' is subjective. The structural proxy passing does not close it, and 04-VALIDATION.md says so explicitly."
  - test: "Decide whether a transient tagging-model failure should cost the operator the whole weekly digest"
    expected: "An operator call: degrade-and-continue (matching run_scrape's contract) vs fail-the-stage"
    why_human: "run_score deliberately fails closed for ScoringConfigNotSet. Whether that same treatment is right for a transient SDK error is a policy decision, not a bug fix."
  - test: "Set or decline `competitor_median_min_n`"
    expected: "A number, or an explicit decision to keep refusing"
    why_human: "A governance number in a file agents cannot write (REQ-008)."
---

# Phase 04: Research Engine — Verification Report

**Phase Goal (ROADMAP):** A weekly per-asset research digest the operator would actually read,
and a deliberately broken selector that self-heals without human intervention.

**Verified:** 2026-09-05
**Status:** gaps_found — 1 of 5 success criteria MET, 4 PARTIAL
**Verification method:** direct code inspection with file:line citations; the full non-slow suite
run in three chunks in this session (2,041 passed, 0 failed); direct read-only queries against
BOTH the production Supabase project and the test project; behavioural probes executed against
the shipped functions (grammar cage, velocity formula, digest sanitiser, scrubber, renderer);
and **two live runs of the phase's own end-to-end test**, one of which failed.

This report treats every SUMMARY.md, REVIEW.md and SECURITY.md claim as a hypothesis to
falsify. Where it agrees with them it says so and names the evidence it gathered itself.

---

## The distinction this document exists to make

Almost nothing in this phase has run against the live world. The honest partition:

| Tier | What is in it |
|---|---|
| **Proven LIVE** | TikTok Creative Center ingest → staged `trend_signals` with velocity and stage. Reproduced by me this session: 3 real rows, `dollyparton` 2.22x, `worththesearch` 2.75x, `sohochic` 1.48x, all `rising`. One live Haiku tagging call, one `cost_ledger` row. |
| **Proven against CONSTRUCTED inputs** | The whole selector/heal/extract machinery; both identity-isolation clauses that are provable without a proxy; the digest's traceability and threshold gating; the outlier arithmetic; the worker process boundary; YouTube parsing. |
| **NOT proven at all** | Any browser rendering any page. Any proxy. Any real Instagram or TikTok DOM. Any model-generated selector. The live YouTube surface. Google Trends. The unattended weekly trigger. Egress divergence. |

`04-SECURITY.md`'s ten Deferred Verifications are, on inspection, accurate and if anything
understated. Every DV I re-checked held. Two additions of my own are at the end.

---

## Criterion-by-Criterion Verdict

### Criterion 1: A weekly digest per asset from real collected data, genuinely worth reading

**Status: PARTIAL.** The checkable proxy HOLDS. "Produced from real collected data" is true for
one of the digest's four sections, in the test database only, and is **structurally impossible
in production today**.

**What would have to be true, and what I checked:**

*The proxy (all four legs verified independently):*

1. **Row-id traceability, both halves.** `tests/test_digest.py:640-700` asserts not only that
   every claim line carries a resolvable `[#id]` but that the entities rendered *on that line*
   are that row's own — competitor name, url, platform, tag values. Half 1 alone would pass a
   fabricated line borrowing a real id; half 2 alone would pass a line with no id. The test is
   mutation-verified against a hardcoded invented competitor line. Green.
2. **No LLM in assembly, AST-enforced.** `tests/test_digest.py:257-273` and `:792-803` parse
   `research/digest.py` and assert no model import and no model call survives. Green. Confirmed
   by reading the module: it is a deterministic renderer.
3. **Threshold gating and honest empty states.** Verified by executing `render_digest` myself
   on an empty model: every section emits an explicit, differently-worded empty line, and
   `_scope_prefix` distinguishes "nothing found" from "not asked" for a portfolio-level digest.
   I also confirmed the competitor header names its own skip using the *shared* constant —
   `research.digest.SCRAPE_SOURCE == orchestrator.stages.research_stage.SCRAPE_SOURCE == 'scrape'`,
   so the two cannot drift:
   `COMPETITOR OUTLIERS — COMPETITOR SCRAPE SKIPPED THIS RUN (no_proxy_configured); anything below comes from API-tier ingest only`
4. **REQ-004 maturation filtering.** `_build_own_performance` (`research/digest.py:472-540`)
   splits publications on `metrics/collector.MATURATION_DAYS`, defaulting an unknown platform to
   the LONGEST window, not the shortest. Immature publications render in a separate section
   carrying age and **no numbers**.

*The post-execution security fix, verified behaviourally rather than read:*
`DigestModel` fields are `SingleLine`. I executed it:
`TrendEntry(identifier='evil\n  fake claim [#999]\nx')` yields `'evil   fake claim [#999] x'`,
and ``U+2028`` / ``U+0085`` in `competitor_name` and a newline in `url` are folded to spaces. **A
`DigestModel` carrying a line break cannot be constructed.** UF-2's fix is real and is at the
model boundary, so a future second consumer inherits it.

*How much real data is actually behind it — the part that decides this criterion:*

I queried both databases directly rather than trusting any SUMMARY.

**Production project** (`publications = 2`, matching Phase 2's live post, so this is the real
one):

```
schema_migrations: 001, 002, 003, 004        <-- stops at 004
competitor_medians  -> relation does not exist
selector_store      -> relation does not exist
assets 2 | competitors 0 | trend_signals 0 | metrics_timeseries 0
cost_ledger 0 | research_findings 0
```

**Migrations 005 through 008 have never been applied to production.** The research pipeline
could not complete a single sub-stage there today — `research_score` would fail on a missing
`competitor_medians`, `research_scrape` on a missing `selector_store`. This is a standing
deployment lag rather than something Phase 4 introduced (005 belongs to Phase 2/3), but it is
the literal answer to "is a weekly digest per asset produced": **no, and it cannot be.**

**Test project** — where the live run actually happened — after my own live re-run:
`trend_signals 3` (real, live), `competitor_posts 24`, `competitor_medians 4`, `cost_ledger 1`,
`selector_store 0`.

Section by section, what a real weekly run would have behind it today:

| Section | Real data? | Why |
|---|---|---|
| TRENDS | **Yes, live** | Creative Center needs no key, no proxy, no browser. 3 real rows, reproduced by me. |
| COMPETITOR OUTLIERS | **No** | `competitor_median_min_n: null` → `ScoringConfigNotSet` → the stage fails. Even if it did not, production has 0 competitors. |
| RECURRING PATTERNS | **No** | Needs tagged competitor posts, which need the scraper (skipped, no proxy) or YouTube (skipped, no key). |
| OWN PERFORMANCE | **No** | Production `metrics_timeseries` is empty — the condition Phase 2's own addendum predicted and left open. |

So: **one section of four, and only outside production.** The digest that would be delivered is
the one I rendered above — four honest empty lines and two SOURCE SKIPPED lines. That is a
well-built degraded digest, and the phase deserves credit for making it *look* degraded rather
than quiet. It is not yet the artefact criterion 1 describes.

**One unfixed defect that attacks this criterion's substance directly.** 04-REVIEW.md's WR-04 is
**not fixed** — I checked: `research/digest.py` contains no `posted_at` reference anywhere, and
`research/scoring.py`'s only `outlier_score = NULL` write is for unusable posts *inside* the
window (`scoring.py:456`). So a post scored 4.2x in January still carries 4.2 in June and will
be surfaced above genuinely recent posts, under a header reading "Window: trailing 36h". Latent
today only because scoring refuses; it activates the moment the operator sets the floor.

**And one new failure, measured:** see the "Live run reliability" section below. The digest was
lost outright on one of my two live attempts.

---

### Criterion 2: A broken selector triggers the LLM self-heal path and produces a working replacement

**Status: PARTIAL.** The heal loop is MET and is the best-tested thing in the phase. The **LLM**
in "LLM self-heal path" has never run.

**What is genuinely demonstrated** (`tests/test_selector_heal.py`, 24 tests, all green in this
session's run):

- `test_a_broken_selector_heals_to_a_working_replacement_and_is_recorded` — rotates the
  container id on a fixture page, drives the real loop, and proves the replacement WORKS by
  **re-running it** and getting validated rows. Persisted with `heal_count`/`last_healed_at`;
  `research.heal_attempted` + `research.heal_succeeded` carry old and new selector.
- "Malformed" is defined by a `strict=True` Pydantic model, not a heuristic. Three malformed
  reasons all route to heal and none is ingested: `schema_violation` (a `playCount` arriving as
  the display string `"1.2M"`), `unshapeable`, and `in_band_refusal` for the
  HTTP-200-carrying-`{"code":40101}` shape 04-01 **measured** on TikTok.
- Three controls, each mutation-verified: ledger-before-call, grammar cage before execution,
  re-run + same-schema validation before persist.

**The grammar cage, probed rather than read.** I ran 8 candidates against the shipped
`check_selector_grammar`. CR-01's fix is real: legal XPath grouping is now **refused, not
crashed** —

```
REFUSE xpath //div[(@id='x')]                  ('(' at position 6 does not open an allowlisted ...)
REFUSE xpath //a[contains(@href,'x') and (1=1)]
REFUSE css   div, (span)
REFUSE xpath //div[document(1)]  |  //*[php:function('x')]  |  css javascript: URL
ADMIT  css   div.post-card       |  xpath //div[@id='c']//a
```

The refusal type is `SelectorGrammarRejected`, which is what every caller dead-letters on — so
the CR-01 3am scenario (an `AttributeError` escaping `except HealRejected`, failing the scrape
stage, taking the whole digest) is closed. The accepted set is unchanged, matching
`04-SECURITY.md`'s 30-candidate probe.

**What is NOT demonstrated, and it is the criterion's own adjective:**

- **No frontier model has ever generated a selector.** `HEAL_MODEL = "claude-sonnet-5"` is
  wired and the production path is proven to reach `run_structured_call` with a real budget
  (`test_the_production_model_call_really_drives_run_structured_call` fakes only
  `claude_agent_sdk.query`) — but it has never produced an answer. Every heal in the suite is
  driven by an injected fake.
- **No selector has ever seen a live page.** `tests/fixtures/research/pages/README.md` is
  admirably explicit that every fixture is `[M]` CONSTRUCTED.
- **The seeded Instagram selector is an invented id.** Confirmed: `research/selectors.py:807`
  ships `script#__IG_POST_DATA__`, and that string exists nowhere outside this repo's own
  fixtures. DV-5's prediction that it "will very likely fail on first live use" is, on the
  evidence, an understatement — it is near-certain. That is the condition the heal path exists
  for, and it is disclosed rather than laundered, which is why it is a DV and not a defect.

REQ-017 is correctly recorded **NOT met** in `.planning/REQUIREMENTS.md`, and the box is
correctly unchecked. The canary (`run_selector_canary`) is built and exercised, but **cannot
execute today**: `run_scrape` returns at the no-proxy branch before reaching it.

---

### Criterion 3: Scraper egress differs from publisher's; no business credential in profile; no publishing token in process env

**Status: PARTIAL — 2 of 3 clauses. The unmeasured clause is the critical one.**

| Clause | Verdict | Evidence I gathered |
|---|---|---|
| 2 — no business credential in the browser profile | **PROVEN** | `tests/test_research_identity.py` green. Content scan **plus** a name scan for DPAPI-encrypted stores a content scan is structurally blind to; an unreadable profile REFUSES rather than passing. |
| 3 — no publishing token in the process environment | **PROVEN AT THE SEAM** | `tests/test_worker_launch.py` green — the pytest process is polluted with every credential family and the child subprocess is asked what it can see. Allowlist-built env, never `os.environ.copy()`. |
| 1 — egress IP differs, **on a live check** | **UNMEASURED** | No proxy exists. Verified by running it. |

**A skip cannot be mistaken for a pass — checked, not assumed.** I ran the three operator-gated
live tests directly:

```
3 skipped in 4.14s
SKIPPED tests/test_research_identity.py:621  REQ-013 clause 1 (live egress divergence) is UNVERIFIED: no
        residential proxy is stored under the secrets entry 'research_proxy_url'...
SKIPPED tests/test_scrape_ingest.py:938      (same reason)
SKIPPED tests/test_youtube.py:769            The live YouTube path is UNVERIFIED: no API key...
```

pytest reports `3 skipped`, never `3 passed`; each reason names the secret, the command, and the
word UNVERIFIED. `test_every_operator_gated_check_still_skips_with_its_named_reason` asserts
this by AST and **fails the moment a secret is stored** — so a deferral cannot silently become a
forgetting. This is the strongest deferral discipline I have seen in this project.

**UF-3's fix is real and I verified the wiring, not the claim.** Before it,
`worker_scraper/proxy.py::browser_proxy_for` enforced *"a proxy is configured"*, not *"the
egress diverges"* — so the purchase would have activated a permission without a measurement.
`check_egress_isolation` is now called at `orchestrator/stages/research_stage.py:806`, **before
any fetch**, before the canary and the sweep, with a measured breach paging and an unmeasurable
leg skipping. `research/egress.py` (a module created after the code review and therefore never
reviewed) supplies the two probes; its docstring is candid about the three things it does not
measure, including that under D-29 the bridge provider's address is unmeasurable from here so
the publisher leg is this machine's own egress.

**Also verified in the current tree** (each was a live-first-use hazard):

- CR-03: the proxy credential is off Chrome's argv — `split_proxy_credential` returns
  scheme/host/user/pass separately.
- UF-1: I executed `_scrub` against the project's own test credential. **Both** encodings are
  redacted: `http://<redacted>@px.example.com:8000 and decoded <redacted> here`.
- T-04-12: `assert_profile_has_no_business_credential` now runs in production, in
  `throwaway_profile`'s exit path, **before** the delete, in its own `try/finally` so a finding
  cannot buy the profile a reprieve (`worker_scraper/profile.py:103-118`).
- `set_blocked_ur_ls`: I introspected the installed binding —
  `(url_patterns: Optional[List[BlockPattern]] = None, urls: Optional[List[str]] = None)`. The
  code passes `urls=` by keyword. Positionally it would have called `.to_json()` on plain
  strings and killed the driver on first live use. Fixed and correct.

---

### Criterion 4: Outlier scores as views ÷ that account's median in the same window

**Status: PARTIAL. Two facts, and I am certifying exactly one of them.**

**Fact 1 — the computation is exact, and I certify it.** `research/scoring.py:420-435`:

```sql
UPDATE competitor_posts AS p
   SET outlier_score = v.views / cm.median_views
  FROM unnest(...) AS v(post_id, views), competitor_medians cm
 WHERE p.id = v.post_id AND cm.competitor_id = %s AND cm.platform = %s
```

The denominator comes from `competitor_medians` by JOIN at the `(competitor_id, platform)`
grain (migration 006, `PRIMARY KEY (competitor_id, platform)`), over `WINDOW_DAYS = 90` with a
`posted_at` predicate on both ends. There is no expression into which a cross-platform median
could be substituted. `competitors.median_views` is written as a **labelled display-only
rollup** and is read nowhere in `research/`. A refused partition writes a row with a NULL
median, so the UPDATE produces a NULL score **by arithmetic rather than by a branch** — a
partition that refused cannot leak a score. `tests/test_scoring.py` is green, including the
grain-proof test where a two-platform, order-of-magnitude competitor fails under pooling.

**Fact 2 — the production path computes nothing, and I certify that too.**
`config/invariants.yaml:125` ships `competitor_median_min_n: null`. `_resolve_floor` raises
`ScoringConfigNotSet` on `None` and on `<1`, and `run_score` lets it **propagate** — its
docstring argues, correctly, that catching it would render an empty outlier section every week
with a footnote nobody reads. So **no outlier score has ever been computed on a path that reads
the invariant.** Every green scoring test passes the floor explicitly.

Those are different claims and the phase should not be credited with the second. The formula is
right; nothing has run it for real. Add WR-04 (above) and the criterion's own words — "in the
same window" — are true of the score and **not** true of what the digest surfaces.

---

### Criterion 5: Trend velocity as trailing-48h against trailing-30d, staged in `trend_signals`

**Status: MET.** This is the one criterion with genuine live proof, and I reproduced it myself
rather than accepting 04-01's or 04-06's record of it.

I ran `tests/test_creative_center.py::test_live_creative_center_end_to_end` — **passed** — and
then read the rows out of the database directly:

```
trend_signals: 3 rows
  ('dollyparton',     'rising', 2.223, uses_30d=391354)
  ('worththesearch',  'rising', 2.754, uses_30d=81035)
  ('sohochic',        'rising', 1.478, uses_30d=3831282)
```

Real anonymous HTTPS against the endpoint 04-01 discovered by reading a minified bundle. No key,
no proxy, no browser — the `[V]` no-login claim holds.

**CR-02's fix verified behaviourally, not read.** The review measured a flat series staging
`saturated` at n=90 and `rising` at n=7. I executed the shipped functions:

```
n=7  -> 1.0 peak      n=30 -> 1.0 peak      n=90 -> 1.0 peak
compute_velocity(10, 60) -> 2.5 rising
```

A flat curve is neutral in every legal window. The divisor now derives from the series actually
supplied (`velocity.py:263`), and `compute_velocity` takes `baseline_windows` keyword-only so no
positional caller can supply it by accident. `stage_for` additionally demotes a mid-band ratio to
`saturated` when the trailing window does not contain the series maximum.

**Two caveats, neither fatal, both worth recording:**

1. From Creative Center, `trend_signals.uses_48h` is **always NULL** and the ratio is derived
   from the popularity curve's last 2 points against the whole series — the same rate ratio the
   criterion names, but not two stored counts. The module docstring (`creative_center.py:61-78`)
   states this plainly rather than letting a reader assume otherwise.
2. **WR-09 is unfixed.** There is no unique index on `trend_signals (platform, kind, identifier,
   day)` — I checked every migration. `snapshot_trends` is check-then-insert, so two overlapping
   runs both insert, and `build_digest` reads every row in the window with no deduplication. The
   digest would double-render the claim and double-count the closing tally. Latent only because
   the trigger is dark; a manual `trigger_research_pipeline` racing the Monday cron is exactly
   the scenario that activates it.

---

## Live run reliability — a new finding, measured here

`test_live_the_weekly_research_run_end_to_end` is the phase's headline evidence. I ran it twice.

| Attempt | Result |
|---|---|
| 1 | **FAILED** — `claude_agent_sdk._errors.ResultError: Claude Code returned an error result: Reached maximum budget ($0.1) (exit code: 1)`, raised from the live Haiku tagging call |
| 2 | **PASSED** (59s) |

Both attempts used `clean_b5_tables`, so the input was the same three fixture-seeded posts. The
failure is non-deterministic and it is not recorded in `04-REVIEW.md`, `04-SECURITY.md` or any
SUMMARY.

Two consequences, both of which I confirmed by reading the code rather than inferring:

**1. A transient model failure costs the entire weekly digest.** `tag_posts`
(`research/tagging.py:394-590`) has no `except` anywhere around the classifier call. The error
propagates through `run_score` → `resume_run` fails the stage and breaks → `research_digest`
never runs. This is precisely the shape CR-04 fixed for the scrape stage, where the code comment
now argues at length that losing "the trends and own-performance sections that need no scraper
at all" is unacceptable. The identical argument applies here and the identical hole is open.
`run_score`'s fail-closed posture is deliberate and correct for `ScoringConfigNotSet` — a
governance refusal *should* page. A budget blip is not that.

**2. The ledger constant is measured to be wrong.** `TAGGING_LLM_COST_USD = Decimal("0.0050")`
is a fixed per-call amount whose comment calls it "conservative" and warns that under-recording
"makes REQ-009's breaker trip LATE". The `cost_ledger` row I read after the passing run is
exactly that constant:

```
(1, 1, 'researcher', 'anthropic', 'llm', Decimal('0.0050'), 'tagging:1:1', 2026-09-05 12:57:10Z)
```

The `$0.0050` figure in `04-06-SUMMARY.md` is therefore the **constant, not a measurement** — and
the SDK refused a call from the same code path at `$0.10`. Whatever the CLI's accounting includes,
the ledger is under-recording by at least 20x on the failure path, which is the exact condition
the comment names. REQ-009's rolling-sum breaker is reading a number that has never been
validated against anything.

---

## Deferred Verifications from 04-SECURITY.md — re-checked

| DV | Finding |
|---|---|
| DV-1 T-04-09 PARTIAL | **Accurate.** Confirmed by running the live check: it skips. |
| DV-2 no browser has rendered a page | **Accurate.** Nothing below `_fetch_with_nodriver`/`_fetch_with_camoufox` is exercised. |
| DV-3 `_install_proxy_auth` unexercised | **Accurate**, and worse than stated in one respect: it and `setBlockedURLs` fire on the same first live request, and the `set_blocked_ur_ls` keyword defect proves that path had never executed. |
| DV-4 YouTube header transport is `[M]` | **Accurate.** `developerKey=None` + `X-goog-api-key` confirmed at `youtube.py:304,341`. Live surface unverified — the gated test skips. |
| DV-5 fixtures CONSTRUCTED, `__IG_POST_DATA__` invented | **Accurate and if anything understated.** Confirmed the id appears only in this repo. |
| DV-6 Creative Center endpoint undocumented | **Accurate**, and the only source still working — my live run used it successfully today. |
| DV-7 Trends inert twice over | **Accurate.** `DEFAULT_TRENDS_TERMS = ()` plus the egress gate. |
| DV-8 profile scan proven only on synthetic profiles | **Accurate.** |
| DV-9 nodriver AGPL-3.0, accepted by D-52 | Accepted condition, not verified-clean. Unchanged. |
| DV-10 the whole weekly path ships DARK | **Accurate.** `config/invariants.yaml:138 research_trigger_enabled: false`; `scheduler.py:143,188` registers `trigger:research` only when true. |

**Two additions of my own, neither previously recorded:**

- **DV-11 — production is at migration 004.** Every threat and control in this register that
  depends on migrations 006/007/008 is unexercisable in production. The register is written
  against a database schema that exists only in the test project.
- **DV-12 — the live run is flaky and the failure is unhandled.** See above. `04-SECURITY.md`'s
  "read the first live run carefully" item should be extended: the *second* live run is where
  this surfaced.

---

## Code Review Findings — status in the current tree

`04-REVIEW.md` frontmatter still reads `status: issues_found` (4 critical, 10 warning, 8 info)
and carries no resolution section. I checked each against the code rather than against the
commit log, because two were fixed without a dedicated commit.

| Finding | Status | How I checked |
|---|---|---|
| CR-01 cage crashes on legal grouping | **FIXED** | Probed 8 candidates; `SelectorGrammarRejected`, not `AttributeError` |
| CR-02 velocity divisor ignores the window | **FIXED** | Executed: flat series → 1.0 at n=7/30/90 |
| CR-03 proxy credential on argv | **FIXED** | `split_proxy_credential`; no userinfo in `browser_args` |
| CR-04 worker failure kills the digest | **FIXED** | `except (HealRejected, WorkerFailed)` dead-letters (`scrape_ingest.py:341`) |
| WR-01 publisher IP unstripped | **FIXED** | Stripped at both layers (`identity.py`, `egress.py:98`) |
| WR-02 `httplib2.HttpLib2Error` escapes | **FIXED** | commit `2f44cd8` |
| WR-03 media block after navigation | **FIXED** | `browser.py:232-245`, block installed on `about:blank` before `tab.get(url)`; `browser = None` before the `try` |
| **WR-04 outlier section unwindowed** | **OPEN** | No `posted_at` anywhere in `digest.py`; no aged-out NULL write in `scoring.py` |
| WR-05 YouTube check-then-insert | **FIXED** | commit `9c1a1f8` |
| WR-06 `SPEC_ENV_PREFIX` unenforced | **FIXED** | commit `3435a83` |
| WR-07 YouTube tagged from empty caption | **FIXED** | commit `5b25d9f` |
| **WR-08 mid-job dead letter discards row count** | **OPEN, and the comment now overstates its case** | `_dead_letter(...)` returns `rows_written=0` (`scrape_ingest.py:481`). The new CR-04 comment justifies this with "a `WorkerFailed` means the launcher returned no envelope, so this job persisted nothing" — true for `WorkerFailed`, **false for `HealRejected`**, which the same clause also catches after pages 1–2 have already committed. |
| **WR-09 no unique constraint on `trend_signals`** | **OPEN** | No such index in any migration |
| **WR-10 launcher timeout ignores in-worker pacing** | **OPEN** | `DEFAULT_TIMEOUT_S = 900` still hardcoded; `pace()` still `uniform(20,55)` per page |
| IN-01 … IN-08 | **OPEN** | Info-tier; IN-01 (the traceability checker exempts any line starting with `"No "`) is the one with any teeth, and it is small |

Four unfixed warnings, all of which fire on the unattended path, plus the new tagging finding.

---

## Requirements Coverage

| Requirement | REQUIREMENTS.md status | This session's finding |
|---|---|---|
| REQ-013 Identity isolation | Partial — 2 of 3 clauses | **Confirmed exactly as written.** Clause 1 skips; I ran it. The note was corrected by `558c484` after it described two harnesses as if they were controls — that correction is accurate. |
| REQ-017 Selector-first + LLM self-heal | Partial — contract MET, requirement NOT | **Confirmed.** Box correctly unchecked. Canary built but unreachable while no proxy exists. |
| REQ-009 Spend capped in code | Partial | Phase 4's one spending site carries check-cap → ledger → call, mutation-verified. **New concern:** the ledger AMOUNT is an unvalidated constant measured to be ≥20x low. Ordering is right; magnitude is not. |
| REQ-004 Maturation window | (Phase 2/6) | Phase 4's digest half is correct — matured and pending split, no numbers on immature rows. |
| REQ-005 Evidence threshold | Traces to Phase 06 | Phase 4 applies the *thinking* (min-n refusal, refuse-not-default). Not scored here. |
| REQ-003 No automated outbound engagement | Complete | Re-confirmed by 04-SECURITY's two independent scans; no `.click(`, no `send_keys`, no engagement verbs in `research/` or `worker_scraper/`. |
| SPIKE-003 | PARTIAL, measurement half NOT RUN | Confirmed at `.planning/spikes/003-scraper-viability/README.md:7`. Blocked on the same unpurchased proxy. Correctly recorded rather than laundered. |

No orphaned requirements. ROADMAP names REQ-013 and REQ-017 for Phase 4; both appear in the
traceability table pointing at Phase 04 with honest Partial verdicts.

---

## Test Execution

Run directly in this session against the real networked test project, in three chunks because a
single run exceeds the foreground cap:

| Chunk | Result |
|---|---|
| `tests/test_[a-f]*.py` | **696 passed**, 12 deselected (3m25s) |
| `tests/test_[g-q]*.py` | **614 passed**, 31 deselected (7m44s) |
| `tests/test_[r-z]*.py` | **731 passed**, 8 deselected (7m57s) |
| **Total** | **2,041 passed, 0 failed** — matching the expected count exactly |

`pytest --collect-only -q tests/` → **2,092 collected**; 2,092 − 51 deselected `slow` = 2,041. The
14 phase-4 test files account for **504** of them.

Live/`slow` tests run individually:

| Test | Result |
|---|---|
| `test_live_creative_center_end_to_end` | **PASSED** |
| `test_live_the_weekly_research_run_end_to_end` | **FAILED** then **PASSED** — see "Live run reliability" |
| `test_live_egress_divergence_through_the_configured_proxy` | **SKIPPED** (no proxy) |
| `test_a_live_scrape_through_the_real_worker_and_a_configured_proxy` | **SKIPPED** (no proxy) |
| `test_live_youtube_channels_round_trip` | **SKIPPED** (no key) |

**A note on the run, for whoever repeats it.** Three chunk runs errored with 696/731/3
`psycopg.errors.QueryCanceled: statement timeout` at session setup before I got clean numbers.
The cause is not a phase defect: `tests/conftest.py` takes a cross-process lock and prints
*"another pytest run holds the database; waiting for it to finish rather than corrupting both
runs"*. A second verifier was running the same suite against the same test project concurrently.
Serialising the runs made every chunk green. The guard behaved correctly — it refused to
corrupt both runs — but it surfaces as 700 setup errors rather than one clear message, which is
worth knowing before anyone reads such a run as a phase failure.

---

## Anti-Patterns

Scanned `research/`, `worker_scraper/`, `orchestrator/stages/research_stage.py` and migrations
006–008 for `TBD` / `FIXME` / `XXX` / `HACK` / `TODO`: **none found.** No debt markers, no
placeholder returns, no stubbed handlers. The modules are unusually heavily commented and the
comments are load-bearing arguments rather than restatements.

One documentation-integrity note, in the spirit of the same standard: the CR-04 comment at
`research/scrape_ingest.py:337-340` asserts a justification that holds for one of the two
exception types its own `except` clause catches (see WR-08 above). A correct fix with a comment
that over-claims is the shape this project is careful about elsewhere.

---

## Human Verification Required

1. **Read a live-delivered digest end to end.** 04-VALIDATION.md's single Manual-Only row for
   criterion 1 is still open and the structural proxy passing does not close it. Note that today
   the honest thing to read is a four-empty-section degraded digest — which is worth reading for
   what it says about the *degradation reporting*, not about the findings.
2. **Decide the tagging-failure policy.** Should a transient model error cost the whole weekly
   digest? `run_scrape` says no for its dependency; `run_score` currently says yes for its own.
   That asymmetry should be intentional or removed.
3. **Set or decline `competitor_median_min_n`.** REQ-008 makes this an operator-only edit. Until
   it is set, criterion 4 has no production path.
4. **The residential proxy purchase.** Criterion 3 clause 1, criterion 2's live half, REQ-017,
   SPIKE-003's measurement half and DV-2/3/5/7 all resolve or fail on the same purchase. It is
   the single highest-leverage unblock in the phase.
5. **The YouTube API key.** The only remaining non-scraper route to competitor rows.

---

## Gaps Summary

The engineering in this phase is of a high standard and its self-reporting is more honest than
most verification documents. `04-SECURITY.md`'s central sentence — "almost nothing in this phase
has ever run against the live world" — is accurate, and every DV I re-checked held. Where this
report differs from the phase's own account, it differs by addition, not correction.

**One criterion is MET.** Criterion 5, and it is genuinely live: I fetched real Creative Center
data myself and read the three staged rows out of the database.

**Four are PARTIAL, and the missing halves cluster into three causes:**

1. **An unpurchased residential proxy** blocks criterion 3 clause 1, criterion 2's live half,
   REQ-017's first two gaps, SPIKE-003's measurement, and four Deferred Verifications. The
   refusals are fail-closed and the skips are machine-asserted to stay skips, which is the right
   way to be blocked.
2. **An unset governance number** (`competitor_median_min_n`) means criterion 4's correct
   arithmetic has never run on a path that reads the invariant, and a real weekly run fails at
   `research_score` today by design.
3. **Two things that are nobody's deferral and should be fixed.** Production is at migration 004,
   so the pipeline cannot execute there at all — which is the plainest reason criterion 1 is not
   met. And the live end-to-end run failed 1 of 2 attempts on an unhandled tagging-model error
   that takes the whole digest with it, on a ledger constant measured to be at least 20x low.

Four warning-tier review findings (WR-04, WR-08, WR-09, WR-10) remain open in the tree, all four
firing on the unattended path, and `04-REVIEW.md`'s frontmatter still reads `issues_found`.

**Recommendation:** do not flip `research_trigger_enabled` to true. Beyond the two operator items
the phase already names, the trigger would today start a weekly job that cannot run in production
(no migrations), computes no outlier scores (no floor), and loses its entire output to a
transient model error roughly as often as it succeeds.

---

*Verified: 2026-09-05*
*Verifier: Claude (gsd-verifier)*
*Evidence gathered independently: 2,041-test suite run in three chunks, 5 live/gated test runs,
direct read-only queries against both the production and test Supabase projects, and 6 behavioural
probes executed against shipped functions.*
