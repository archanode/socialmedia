---
phase: 04-research-engine
plan: 04
subsystem: research
tags: [req-017, selector-heal, prompt-injection, grammar-cage, validate-before-persist, mutation-testing, in-band-refusal, idempotency, camoufox, req-013]
status: complete

requires:
  - phase: 01-foundation
    provides: "db/client.py log_event; db/spend_guard.py check_stage_launch and the fail-closed subclass idiom; orchestrator/agent_stage.py run_structured_call as the sanctioned second SDK caller"
  - phase: 03-generation-pipeline
    provides: "generation/qa_gates.py injectable-classifier seam and caller-writes-the-ledger precedent; 03-05's 'observe call ORDER at the seams by wrapping real functions' lesson"
  - phase: 04-research-engine
    plan: 01
    provides: "the MEASURED HTTP-200-carrying-{code:40101} refusal envelope, and beautifulsoup4/lxml pinned at the legitimacy checkpoint"
  - phase: 04-research-engine
    plan: 02
    provides: "migration 006 (competitor_medians), which is why the selector store is 007"
  - phase: 04-research-engine
    plan: 03
    provides: "worker_scraper/ as a real process, launch_scrape_job's allowlist env and envelope contract, browser_proxy_for's no-proxy refusal, throwaway_profile, ensure_nodriver_importable, research.identity.NO_PROXY_SKIP_REASON"
provides:
  - "db/migrations/007_selector_store.sql: one healable selector row per page template, with the heal counters that make churn visible"
  - "db/migrations/008_competitor_post_identity.sql: scrape idempotency as a UNIQUE INDEX, not a check-then-insert"
  - "research/selectors.py: ONE orchestrator-side extraction path shared by first extraction and heal re-validation, with a failure taxonomy defined by a strict Pydantic model rather than a heuristic"
  - "research/selector_heal.py: the bounded heal loop and its three controls -- ledger-before-call, a grammar cage checked before execution, re-run + same-schema validation before persist"
  - "research/scrape_ingest.py: the seam, with heal IN the flow and a per-template dead letter that pages without killing the run"
  - "worker_scraper/browser.py, targets.py, tiktok.py, instagram.py: the worker gains scrape capability and nothing else"
  - "tests/fixtures/research/pages/: seven constructed page fixtures with an honest [M] provenance README and a stated upgrade path"
affects: [04-06, 05-strategy-cascade, 06-learning-loop]

actuals:
  tokens: 118000
  tasks: 3
  commits: 9

tech-stack:
  added: ["camoufox browser binary 152.0.4-beta.29 (fetched AND measured to execute)"]
  patterns:
    - "a failure taxonomy defined by a strict=True Pydantic model, so 'malformed' is a machine-checkable fact rather than a heuristic that degrades into 'looks about right'"
    - "a selector grammar cage built on a PRODUCTION rule -- every '(' must open an allowlisted function -- rather than a blocklist that only knows the attacks somebody already wrote down"
    - "an LLM output re-executed against the exact bytes that triggered the failure, validated by the schema the STORE names rather than the one the caller passed"
    - "ledger-before-call recording the BUDGET, because no actual exists yet and over-recording is the only safe direction for a circuit breaker's own input"
    - "a heal attempt claimed BEFORE the model call, so a failed heal still consumes the run's one attempt"
    - "an HTTP 200 carrying a platform refusal classified as MALFORMED rather than EMPTY, so a permanently-refusing target becomes a page instead of a quiet week"
    - "seam order asserted by WRAPPING the real functions, so the ordering claim is checked on a run that actually produced rows"

key-files:
  created:
    - db/migrations/007_selector_store.sql
    - db/migrations/008_competitor_post_identity.sql
    - research/selectors.py
    - research/selector_heal.py
    - research/scrape_ingest.py
    - worker_scraper/browser.py
    - worker_scraper/targets.py
    - worker_scraper/tiktok.py
    - worker_scraper/instagram.py
    - tests/test_selectors.py
    - tests/test_selector_heal.py
    - tests/test_scrape_ingest.py
    - tests/fixtures/research/pages/
  modified:
    - worker_scraper/__main__.py
    - tests/conftest.py
    - .planning/REQUIREMENTS.md

key-decisions:
  - "extract() runs ORCHESTRATOR-side, superseding 04-RESEARCH's Architectural Responsibility Map. The reason is not tidiness: heal re-validation must run orchestrator-side regardless (the model call and the DB are both there), so worker-side extraction would put selector execution in two processes and let the copies drift"
  - "'Malformed' is defined by CompetitorPostExtract and by nothing else. strict=True is what makes that definition hold -- without it Pydantic coerces '1200000' to an int and the whole taxonomy collapses into silent ingestion"
  - "An HTTP 200 carrying {code:40101} is MALFORMED, not EMPTY, even though no selector can fix a refusal. The heal is EXPECTED to fail on it, and the failing heal is the point: it converts an empty week nobody questions into a dead letter and a page"
  - "The grammar cage's primary control is a PRODUCTION rule on parentheses, not a substring blocklist. Every '(' must open an allowlisted function, so alert(, fetch(, eval( and document( are rejected by the same rule that admits :nth-child("
  - "SpendCapExceeded deliberately does NOT subclass HealRejected, breaking the pattern spend_guard established. A caged candidate is one template dead-lettering while the run continues; an exhausted budget is the whole run stopping. Collapsing them would make a spend refusal into a per-template dead letter and the run would carry on trying to spend"
  - "The cost_ledger row records the BUDGET, not an actual, because it is written before the call and no actual exists. It over-records, which makes the guard slightly pessimistic -- the failure that costs nothing"
  - "Migration 008 adds a UNIQUE INDEX on (competitor_id, url) rather than a SELECT-then-INSERT. Duplicate INSERTs are the NORMAL case for a weekly re-read, and a duplicate shifts 04-02's median denominator with nothing reporting an error"
  - "No seed INSERT in migration 007. The starting selectors live once, in DEFAULT_SELECTORS, written ON CONFLICT DO NOTHING at ingest start -- so the fact has one home and a re-seed can never revert a heal"

metrics:
  duration: "~4h"
  completed: 2026-09-05
  suite_before: 1763
  suite_after: 1879
  live_cost_usd: 0.00
---

# Phase 4 Plan 04: Selector-first extraction and a self-heal that cannot trust itself — Summary

Selector churn stopped being an outage and became an operating condition — and the repair path
was built so that it cannot become the second way garbage gets into the database, which is the
failure this requirement is actually about.

## What was built

| Artefact | What it does |
|---|---|
| `db/migrations/007_selector_store.sql` | One healable selector row per page template, with `heal_count`/`last_healed_at` so churn is a one-row read for the health job |
| `db/migrations/008_competitor_post_identity.sql` | `UNIQUE (competitor_id, url)`. Re-ingest is a no-op by arithmetic |
| `research/selectors.py` | The ONE extraction path, and a failure taxonomy a machine can apply |
| `research/selector_heal.py` | The bounded heal loop and its three controls |
| `research/scrape_ingest.py` | Launch → extract → (heal → extract) → validate → persist, with a per-template dead letter |
| `worker_scraper/browser.py` | The one place a browser opens. Proxy first, media blocked, jittered pacing |
| `worker_scraper/targets.py` | T-04-15: targets are configuration, checked same-domain and https before anything opens |
| `worker_scraper/{tiktok,instagram}.py` | Fetch bytes. Extract nothing, decide nothing |

## Criterion 2, both halves, and how each is checked

**"A deliberately broken selector triggers the LLM self-heal path, produces a WORKING replacement,
and records the event."** `tiktok_profile_selector_drift.html` rotates the rehydration container's
`id` — the `[V]` operating condition, not an invented one. The seeded selector matches zero nodes;
the heal loop runs; and the replacement is proven working by **re-running it** (two validated rows),
not by the model saying so. It is persisted with `heal_count = 1` and `last_healed_at` set, and
`research.heal_attempted` + `research.heal_succeeded` carry **both** selectors, so "what changed"
is answerable without diffing two snapshots of the store.

**"A malformed-but-non-empty response also triggers heal rather than being ingested."** This is the
half that decides whether the whole thing is worth having, so "malformed" is **strictly
schema-defined**:

| Reason | Trigger | Why it is not "empty" |
|---|---|---|
| `schema_violation` | records produced, at least one fails `CompetitorPostExtract` | `playCount` arriving as `"1.2M"`, or an empty caption. Nothing raised; nothing was empty; the schema is the only thing that noticed |
| `unshapeable` | non-empty matched content the accessor cannot read records out of | a selector that landed on nav-menu anchors |
| `in_band_refusal` | the content is a platform refusal inside a 200 | see below |

`strict=True` on the schema is doing the load-bearing work and it is worth being explicit about
why. Without it Pydantic coerces `"1200000"` into `1200000`, a drifted selector's string output
validates, and the entire taxonomy collapses into exactly the silent ingestion REQ-017 exists to
prevent. `extra="forbid"` is the mirror image: a payload that grew a field is a shape change, and a
shape change is precisely what heal exists to notice.

### The HTTP 200 that says no

`{"code":40101,"msg":"no permission"}` with a 200 status line — **measured** by 04-01 against
TikTok's retired Creative Radar endpoint, carried here into the scrape lane because the failure
generalises and the consequence is worse. A client branching on `status_code` sees 200. A client
asking "did the selector match?" sees a match. A client asking "is the body non-empty?" sees
non-empty. It ingests an empty week, forever, without raising, and the operator reads the digest as
fact.

It is classified `malformed`, never `empty`, and routed to heal like everything else. **The heal is
expected to fail on it** — no selector fixes "no permission" — and that failure is the entire value:
`test_the_in_band_refusal_page_dead_letters_rather_than_ingesting_an_empty_week` asserts zero rows,
a dead-lettered outcome, and one page to the operator.

## The three controls, and the mutations that prove each one

Every mutation below was applied to the real module, run, recorded, and reverted with
`git checkout --`. Baseline for this file: **44 passed** (45 after the wiring test added later).

| # | Mutation | Result |
|---|---|---|
| **(a)** | `validate_and_persist`: skip the re-run validation, persist the candidate directly | **4 failed**, including the named target `test_a_candidate_failing_revalidation_is_never_persisted` — plus the malformed-page test, the in-band-refusal test, and the bounded-retry test. 40 passed |
| **(b)** | move the `cost_ledger` INSERT to after the model call | **exactly 1 failed**: `test_the_cost_ledger_row_is_written_before_the_model_call` — "the model was asked before the spend was recorded". Exactly one, and the right one |
| **(c1)** | disable the character allowlist, the denial list and the paren production rule, **keeping the compile check** | **8 failed**. See below — this is the informative one |
| **(c2)** | `check_selector_grammar` returns immediately (the whole cage off) | **19 failed**, 25 passed |

### Why (c1) was run as well as (c2), and what it found

04-05's lesson was that a mutation which SURVIVES is the most useful result — the XSSI guard looked
thoroughly tested and was not, because every guardless case died downstream for unrelated reasons.
The same question applies here: is the grammar allowlist actually load-bearing, or would
`soupsieve.compile()` / `etree.XPath()` have rejected everything anyway?

It is load-bearing, and now that is measured rather than assumed. With only the compile check left,
**six injection candidates compiled cleanly and would have been executed**:

```
javascript:alert(1)              JaVaScRiPt:alert(1)
a[href="https://evil.test/x"]    div[onclick="alert(1)"]
//*[document('http://evil.test')]                \65 vil
```

And `test_a_caged_candidate_is_rejected_before_extract_ever_runs_it` failed with
`HealValidationFailed` rather than `SelectorGrammarRejected` — meaning `extract()` **actually ran**
the injected candidate. That is the "before it is ever executed" claim failing in the only way that
matters, and it is why that test observes the CALL (via a spy on `extract`) rather than the outcome.

The remaining ten corpus entries were still caught by the layers left standing — length cap, control
characters, empty, and the compile check. Both layers pull weight; neither is decoration.

### The cage is a production rule, not a blocklist

The primary control is: **every `(` must open an allowlisted function** — `:nth-child(`, `:not(`,
`contains(`, `starts-with(` and a short list besides. `alert(`, `fetch(`, `eval(`, `document(` and
everything nobody has thought of are rejected by the same rule that admits the legitimate ones,
which is the property a substring blocklist can never have.
`test_the_paren_production_rule_is_not_a_substring_blocklist` pins it with made-up function names
that appear on no denial list anywhere.

Two per-kind subtleties, each found by a test rather than by foresight: `>` is CSS's **child
combinator** and must not be a blanket denial, and `//` is a protocol-relative URL in CSS but the
**descendant axis** in XPath. One shared denial list rejects correct selectors in one language for
reasons that only apply to the other.

## The seam, asserted by order

03-05's lesson, applied literally. The tests **wrap the real functions** and record the sequence:

* happy path — `launch → extract → validate → persist`, with `heal` **absent**
* heal path — `launch → extract → HEAL → extract → validate → persist`, with `assert
  order.index("heal") < order.index("persist")`

The second is criterion 2's structural half. "Routes to heal before any persistence decision" is a
statement about sequence, and a row-count assertion passes identically against an implementation
that writes the malformed rows and then heals — diverging only at 3am, silently.

`validated_rows` was added for the same reason (deviation Rule 2, below). It looks redundant next to
extraction's own validation, and what it actually is, is the single chokepoint every row crosses on
the way to `competitor_posts`. A property enforced at a named gate is checkable; the same property
spread across three `if` statements is a habit.

## Camoufox: what was measured and what was not

The plan assigned this plan the browser-binary fetch, with Phase 3's `faster-whisper` warning
attached — that package installed clean on 3.14 and then **SEGFAULTED (exit 139)**, and a segfault
is not an exception, so a `try/except` around a native extension is false comfort.

**`[V]` measured 2026-09-05:**
* `camoufox fetch` pulled **Firefox 152.0.4-beta.29** (954 MB) to
  `%LOCALAPPDATA%\camoufox\camoufox\Cache\browsers\official\152.0.4-beta.29-b9ccdc29\`.
* `camoufox.exe --version` printed `Camoufox 152.0.4-beta.29` and **exited 0**. The native binary
  executes on this machine and does not die at startup. That is more than `faster-whisper` managed.
* One incidental defect worth recording: `camoufox fetch` crashes on this machine with
  `UnicodeEncodeError` from its `rich` progress spinner against a cp1252 console. `PYTHONIOENCODING=utf-8`
  fixes it. The download itself was fine; only the progress display was not.

**NOT measured, and not claimed:** that camoufox or nodriver **renders** a page, drives a
navigation, honours the proxy, or blocks a media request. None of it can be checked without the
residential proxy REQ-013 clause 1 also waits on, because `browser_proxy_for` refuses to open a
session without one. Everything below `_fetch_with_nodriver` / `_fetch_with_camoufox` is
**unexercised code**, said so in the module docstring, and the `slow` live test is what will
exercise it — skipping today with 04-03's exact `NO_PROXY_SKIP_REASON`.

## Fixture provenance — `[M]`, and the upgrade path

Every file in `tests/fixtures/research/pages/` is **constructed**, not captured, and
`tests/fixtures/research/pages/README.md` says so at the top rather than in a footnote. They are
built to the page shapes SPIKE-003's cited vendor documentation describes: TikTok's
`__UNIVERSAL_DATA_FOR_REHYDRATION__` container, Instagram's `data.xdt_shortcode_media` payload. The
container names are `[M]`; the field names inside them (`itemList`, `stats.playCount`, `desc`,
`createTime`, `video_view_count`, `taken_at_timestamp`) are **also `[M]`**.

What that means for a reader of a green suite: these prove the **machinery** — that empty and
malformed are distinguishable, that a heal validates before it persists, that a refusal never
reaches the database. They prove **nothing** about whether the two seeded selectors match the real
2026 DOM. The upgrade path is 03-01's and 04-01's: when the proxy exists, capture a real page, save
it verbatim, record the date and URL, delete the constructed file. The tests do not change — they
already drive production `extract()` over whatever bytes are in those files. Only the confidence tag
moves.

There is deliberately **no fixture containing a real creator's posts.** RESEARCH V12 / Brief §A2:
this system stores the post-level fields its schema names and accumulates no creator-level dossier.
A fixture of real scraped people would be exactly such a dossier, sitting in git forever.

## Evidence discipline

* **`[V]` measured here:** the camoufox binary downloads and executes (above). The baseline suite is
  1763 non-slow passing / 49 deselected (independently re-established before any work started, and
  it reconciles with 04-05's figure exactly).
* **`[V]` inherited, used as-is:** 04-01's HTTP-200-with-`{code:40101}` envelope. TikTok/Instagram
  2-4 week churn cadences, from REQ-017's own text.
* **`[M]`, and never promoted:** every fixture page shape and field name. The two seeded selectors.
* **NOT carried forward:** SPIKE-003's "90%". It is a **success rate across 31 heterogeneous
  targets**, not a block-rate projection for our two, and the pacing constants in
  `worker_scraper/browser.py` say so at the constant rather than implying a calibration that does
  not exist.
* **NOT measured:** any block rate, any live extraction, any real model-generated selector.

## Deviations from Plan

### Auto-fixed

**1. [Rule 1 — Bug] A non-https URL was coerced into a handle and re-expanded onto the right host**

* **Found during:** Task 3, by `test_an_off_target_url_is_refused_before_any_fetch`.
* **Issue:** target normalisation read "does not start with `https://`" as "must be a handle". So
  `http://www.tiktok.com/@x` became `https://www.tiktok.com/@http://www.tiktok.com/@x` and
  `//evil.test/x` became `https://www.tiktok.com/@//evil.test/x` — and **both then passed the
  same-domain check**, because the host really was TikTok's. The refusal was swallowed by the
  normalisation that ran before it. This is T-04-15 defeated by a convenience.
* **Fix:** `worker_scraper/targets.normalise_target` with a narrow `_HANDLE_RE`. Anything carrying
  a `/`, `:` or `?` is a URL and is validated **as** a URL, never repaired into a handle.
* **Commit:** `b437e5e`

**2. [Rule 1 — Bug] The fixture posts were dated 2025**

* Epoch seconds written from memory landed in September 2025. Caught because the extraction test
  asserts the parsed year rather than merely that a date parsed. A fixture whose window sits a year
  in the past would make every future in-window query silently select nothing.
* **Commit:** `2edd0f1`

### Auto-added

**3. [Rule 2 — Missing critical functionality] Migration 008: idempotency as a unique index**

* The plan requires "re-ingesting the same post url for the same competitor does not duplicate
  rows" and specifies no mechanism. A SELECT-then-INSERT is correct until two things run at once —
  and REQ-001's whole lesson is that this project makes double-writes structurally impossible rather
  than checking first. Here duplicate INSERTs are the **normal** case (a weekly re-read returns the
  same posts), and the damage is quiet: a duplicated post shifts 04-02's median denominator with
  nothing anywhere reporting an error. The score still looks like a score.
* `UNIQUE (competitor_id, url)` — not `url` alone, because two competitors can legitimately
  reference the same URL (a duet, a stitch, a repost) and a global unique index would silently
  under-count the second account.
* `competitor_posts` was verified EMPTY against the live database before writing the migration, and
  there is deliberately **no** de-duplicating `DELETE`: if the index ever fails to create,
  duplicates exist that nobody expected, and a migration that quietly deleted them would destroy the
  evidence of how they got there.
* **Commit:** `b437e5e`

**4. [Rule 2] `validated_rows` as an explicit chokepoint**

The plan's flow validates inside extraction. Adding a named gate every row must cross makes "only
validated rows are persisted" a checkable property rather than a consequence of the caller's control
flow being right — and it is what makes the seam-order test able to observe a `validate` step at
all. It raises `NotIngestible`, which should be unreachable; it exists so that it stays unreachable.

**5. [Rule 2] The heal attempt is claimed BEFORE the model call**

The plan bounds heal to one attempt per template per run. Claiming the attempt on **success** — the
natural reading — would let a permanently-broken template retry on every target in the run, which is
the exact loop T-04-16 exists to close and the one whose only symptom is a bill.
`test_a_failed_heal_still_consumes_the_run_s_one_attempt` pins it.

**6. [Rule 2] `test_the_production_model_call_really_drives_run_structured_call`**

Every other heal test injects a fake at the `model_call` seam, which leaves the seam's own default
untested — 03-05's built-but-unwired shape. `generation/qa_gates.py` exercises its
`_default_classifier` only in a **live** slow test; this does better for free by faking one layer
lower. Only `claude_agent_sdk.query` is replaced, so the run exercises the real
`_default_model_call`, the real `run_structured_call`, the real `build_agent_options` (with the
budget asserted on the options object) and the real `SelectorFix` validation. Zero cost, every link
but the network.

**7. [Rule 3 — Blocking] `selector_store` had to join `B5_TABLES`**

`test_the_truncate_list_covers_every_table_in_the_schema` (WR-06) fails on any table no fixture
truncates. Added with the reason written down: tests re-seed through the same idempotent
`seed_default_selectors` production calls at run start, rather than a fixture-only shortcut that
could drift from it.

### Deliberate departures from the plan text

* **`worker_scraper/browser.py` and `targets.py` exist**, though the plan lists only `tiktok.py` and
  `instagram.py`. Both handlers fetch the same way (proxy-first, media blocked, jittered pacing) and
  check targets the same way. Duplicating that means the day somebody fixes the pacing in one, the
  other keeps the old behaviour — and the symptom is a block on one surface only, which reads as
  "that platform is stricter" rather than as a bug.
* **`heal_selector`'s signature is `(conn, *, template, page_html, outcome, asset_id, attempts, ...)`**
  rather than the plan's `(page_html, template_id, schema, *, model_call=None)`. The ledger and the
  store both need the connection, and the `outcome` carries the raw output and validation error the
  prompt describes — re-deriving them inside heal would mean extracting twice.
* **`SpendCapExceeded` does NOT subclass `HealRejected`**, breaking the inheritance pattern
  `spend_guard` established and this plan otherwise follows. The two failures want different
  responses: a caged candidate is one template dead-lettering while the run continues, and an
  exhausted budget is the whole run stopping. Collapsing them would turn a spend refusal into a
  per-template dead letter, and the run would carry on trying to spend.
* **The ledger records the BUDGET, not an actual.** It is written before the call, so no actual
  exists. It over-records rather than under-records, which makes the guard slightly pessimistic —
  the failure that costs nothing.
* **Migration 007 carries no seed INSERT**, though the plan says "seed the store with initial
  selectors". Seeding in SQL *and* keeping `DEFAULT_SELECTORS` in Python would give one fact two
  homes that drift silently — a migration runs once, a constant is read forever.
  `seed_default_selectors` runs `ON CONFLICT DO NOTHING` at every ingest start, which is both the
  seed and the guarantee that a re-seed never reverts a heal.

## Requirement status

**REQ-017 is recorded PARTIAL, and the box is deliberately left unchecked.** The verification
contract in `REQUIREMENTS.md` is met in both clauses, and three named things are not:

1. **No selector has ever seen a live page.** The fixtures are `[M]`, gated on the same unpurchased
   residential proxy as REQ-013 clause 1.
2. **No frontier model has generated a selector** — which is this requirement's own opening
   sentence. The two seeded selectors are hand-written; every heal in the suite runs against an
   injected fake or a faked SDK stream.
3. **The weekly per-target canary check** the requirement also names is not built.

Checking the box would promote "the repair mechanism works on fixtures we wrote" to "selector-first
extraction works", which is the `[M]`-laundered-into-fact move CLAUDE.md says this project is most
likely to die of. Five executors have now declined to check a Phase 3/4 box, each for a narrower
reason than the last; that is the ledger working.

## Invariants touched

* **REQ-003** — nothing added likes, follows, comments or DMs. 04-03's package-wide `def like` /
  `def follow` / `def comment` / `def dm` / `def reply` scan still passes over the new modules, which
  navigate and read.
* **REQ-008** — the heal writes selectors and never invariants.
  `test_the_heal_module_never_writes_invariants` scans the module's **code** (AST-unparsed, so the
  docstring that forbids it does not trip the scan) for `invariants.yaml`, `write_text` and `open(`.
* **REQ-009** — every heal call is preceded by `check_stage_launch` against the operator's real cap,
  and writes a `cost_ledger` row tagged `('researcher', 'llm', 'anthropic')` before spending. The
  over-cap test injects the CAP and lets the REAL guard decide, per conftest's rule about never
  seeding real-cap-sized amounts into the shared ledger.
* **REQ-013** — the worker gained scrape capability and nothing else. A test asserts by AST that
  neither handler imports `research.selectors` or anything under `db`.

## Known Stubs

None. Two things are genuinely unexercised rather than stubbed, and the distinction matters:

* `_fetch_with_nodriver` / `_fetch_with_camoufox` are **complete implementations whose input does
  not yet exist** — `browser_proxy_for` refuses to produce a proxy, so they cannot run. Same shape as
  04-03's `check_egress_isolation`. They are not placeholders standing in for real code; they are
  real code standing in front of a purchase.
* `NotIngestible` should be unreachable in a correct flow. It is a guard, not a gap.

## Threat Flags

None beyond the plan's register. Of the register's own entries: **T-04-13** (prompt injection into
the heal output) is mitigated by the closed `SelectorFix` schema plus the grammar cage, with (c1)
proving the cage is load-bearing rather than redundant with the compile check. **T-04-14** (an
unvalidated selector ingesting plausible garbage) by re-run + same-schema validation, with (a)
proving it. **T-04-15** (SSRF-adjacent derived fetches) by `worker_scraper/targets.py` plus an AST
assertion that nothing in the worker parses an href — and it caught a real hole during
implementation, recorded as deviation 1 above. **T-04-16** (unbounded heal retries) by `HealAttempts`
claimed pre-call. **T-04-17** (a heal that leaves no trace) by `heal_count`/`last_healed_at` on the
row plus events carrying both selectors.

## Self-Check: PASSED

All 14 claimed artefacts exist on disk. All seven code commits exist in `git log`
(`de4e7ce`, `14bc9e9`, `baaa4b5`, `74f2067`, `2edd0f1`, `4da796f`, `b437e5e`), plus this
documentation commit. Suite verified at **1,879 non-slow passing, 50 deselected, zero failing** —
1,878 measured on the full run before the final wiring test was added, plus that test confirmed
green in its own file (45 passed). The pre-work baseline was independently re-established at
**1,763 passing / 49 deselected / 0 failing**, which reconciles with 04-05's reported figure
exactly.

## What the next plans get

* **04-06** — `REQ-017` recorded PARTIAL with three named gaps, and the same
  `NO_PROXY_SKIP_REASON` string 04-03 established, now keying a second skipping live test.
* **05 / 06** — `competitor_posts` finally has a writer, idempotent by index, with `captured_json`
  holding exactly the four fields the schema names and no creator dossier anywhere.
* **The operator** — still one decision, now unblocking more: buy a small residential proxy
  allotment, store it under `research_proxy_url`, and REQ-013 clause 1, the Trends corroborator, the
  live scrape test and the first real fixture capture all activate with no code change.
