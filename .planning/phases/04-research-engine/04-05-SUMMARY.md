---
phase: 04-research-engine
plan: 05
subsystem: research
tags: [youtube-data-api, google-trends, quota, credential-hygiene, egress-gate, doc-grounded-fakes, isolation, mutation-testing, req-010]
status: complete

requires:
  - phase: 01-foundation
    provides: "ops/secrets.py machine-scoped DPAPI store and ops/store_secret.py KNOWN registry; db/client.py get_conn + log_event; connectors/ports.py ResearchPort; connectors/fakes/base.py FakeAdapterBase; tests/test_permission_discipline.py REQ-010 tripwires"
  - phase: 02-publish-path
    provides: "connectors/tiktok_oauth.py _scrub truncation discipline; db/spend_guard.py check-before-spend ordering"
  - phase: 03-generation-pipeline
    provides: "generation/higgsfield_cli.py CreditBalanceUnavailable refusal idiom -- 'we could not ask' is not 'the answer is nothing'"
  - phase: 04-research-engine
    plan: 01
    provides: "research/ package; research/velocity.py compute/stage/refuse; tests/fixtures/research/ layout; google-api-python-client 2.200.0 pinned and operator-approved"
  - phase: 04-research-engine
    plan: 02
    provides: "migration 006's (competitor_id, platform) median grain, which is what makes a 'youtube' competitor_posts row safe to write; research/scoring.py read_views accessor"
  - phase: 04-research-engine
    plan: 03
    provides: "research/identity.py PROXY_URL_ENTRY and the EgressIsolationUnverifiable unmeasured-refuses rule; worker_scraper/proxy.py no-proxy-no-session precedent"
provides:
  - "research/youtube.py: official-SDK YouTube Data API v3 ingestion, three 1-unit calls per competitor, quota charged before each call and logged, rows into competitor_posts as platform 'youtube'"
  - "research/youtube.py: an API key that structurally cannot reach a URL, a traceback or a DEBUG log line -- injected as X-goog-api-key rather than as the SDK's own query parameter"
  - "research/trends.py: the two-step undocumented Trends endpoint behind a fail-closed egress gate, with strict framing and no partial-parse path"
  - "connectors/fakes/fake_youtube.py: a FailMode-driven fake over doc-grounded envelopes, driving the REAL google-api-python-client request path via an httplib2-shaped transport"
  - "tests/fixtures/research/youtube/ and tests/fixtures/research/google_trends/, both with READMEs that state their grounding CLASS rather than borrowing 04-01's captured-envelope claim"
  - "ops/store_secret.py: youtube_api_key registered, so --list reports the machine incomplete until the operator creates one"
  - "tests/test_permission_discipline.py: a bounded, self-policing escape for the REQ-010 literal tripwire's first genuine false positive"
affects: [04-06, 05-strategy-cascade, 06-learning-loop]

actuals:
  tokens: 30851
  tasks: 2
  commits: 5

tech-stack:
  added: ["google-api-python-client 2.200.0 (INSTALLED; pulls httplib2, google-auth, google-api-core, googleapis-common-protos, proto-plus, uritemplate, pyasn1[-modules], pyparsing -- all cp314-clean, no source build)"]
  patterns:
    - "a credential kept out of the URL rather than scrubbed out of the logs -- structural beats defensive when the leaking code is a third party's"
    - "an httplib2-shaped fake as the SDK equivalent of httpx.MockTransport, so the vendor's own request construction, error raising and retry policy run unmodified against fixtures"
    - "quota as a pre-charged ledger with per-call event logging, so 'what did today cost' is a query rather than an estimate"
    - "an endpoint's own JSON key colliding with a governance tripwire's vocabulary, resolved by a file+value exemption with three enforcements rather than by loosening the tripwire"
    - "grounding class stated as a CLASS ([V]-against-docs vs [V]-against-the-wire vs [M]-doc-derived), so a weaker fixture cannot inherit a stronger neighbour's credibility"
    - "an isolation allowlist that is EMPTY and NAMED, so acquiring the first consumer is a visible act in a diff"

key-files:
  created:
    - research/youtube.py
    - research/trends.py
    - connectors/fakes/fake_youtube.py
    - tests/test_youtube.py
    - tests/test_trends.py
    - tests/fixtures/research/youtube/
    - tests/fixtures/research/google_trends/
  modified:
    - requirements.txt
    - ops/store_secret.py
    - connectors/fakes/__init__.py
    - tests/test_fakes.py
    - tests/test_permission_discipline.py

key-decisions:
  - "The YouTube API key is injected as an `X-goog-api-key` REQUEST HEADER, not via the SDK's `developerKey=`. MEASURED, not stylistic: `developerKey=` puts the key in the query string, from where `googleapiclient.discovery` logs it at DEBUG ON EVERY SUCCESSFUL CALL and `HttpError` embeds it in its own repr. The happy path leaks, not just the error paths"
  - "Every SDK failure is re-raised with `from None`, deliberately losing the exception chain. A printed traceback renders `__cause__`, so chaining an HttpError is a second path the request URI can travel out on. What is lost is the original traceback; what replaces it is status, reason and a truncated body -- which is what a retry-or-dead-letter decision actually reads"
  - "`search.list` is not in the default flow AT ALL and the fake raises if asked for it. At 100 units it costs 33x the entire rest of a per-competitor run, so 'recovering' a mistyped handle by searching for it spends a third of a realistic day's budget guessing"
  - "A 403 quotaExceeded is refused, never retried. The allowance resets at midnight Pacific, so a same-run retry spends units that do not exist while making the log read like a transient blip"
  - "`statistics.viewCount` is coerced from STRING to int at the boundary. Written through, `read_views` would reject every YouTube post as `not_a_number` and the partition would then refuse for insufficient history -- a data-volume symptom with a type-coercion cause"
  - "Trends' `uses_48h` AND `uses_30d` are both written NULL, always. The surface reports a normalised index and no count of any kind, so neither column has an honest value. 04-01 made the same call for popularityCurve and here it is stricter, because there is no publishCnt analogue at all"
  - "The Trends series is TRIMMED to the last 30 points before velocity, so the stored number's baseline and its label agree. A shorter series refuses rather than rebasing (04-01's finding, honoured rather than re-learned)"
  - "The REQ-010 literal tripwire got a bounded exemption rather than a loosened check. `bypassPermissions` is exemptable nowhere; `default` is one of the commonest keys in JSON and a tripwire that cries wolf is a tripwire that gets suppressed"

metrics:
  duration: "~2h"
  completed: 2026-09-05
  suite_before: 1692
  suite_after: 1763
  live_cost_usd: 0.00
---

# Phase 4 Plan 05: YouTube and Google Trends — Summary

The second source arrived with an official SDK that leaks its own credential into
a log line on the happy path, and the third arrived with no supported client at
all — so one was rewired to keep the key out of the URL entirely, and the other
was built to be dormant, isolated and disposable.

## What was built

| Artefact | What it does |
|---|---|
| `research/youtube.py` | `channels.list` → `playlistItems.list` → `videos.list`, three 1-unit calls per competitor, into `competitor_posts` as `platform = 'youtube'`. Quota pre-charged and logged per call; `X-goog-api-key` header transport; every failure a scrubbed `YouTubeUnavailable` |
| `connectors/fakes/fake_youtube.py` | An httplib2-shaped transport over doc-grounded envelopes, so the **real** `google-api-python-client` request path runs unmodified. No composed fallback |
| `research/trends.py` | The two-step undocumented Trends endpoint behind a fail-closed egress gate, strict XSSI/widget/timeline framing, and a refusal for every deviation |
| `tests/fixtures/research/youtube/` | 7 files + README, **DOC-GROUNDED** from Google's published references |
| `tests/fixtures/research/google_trends/` | 4 files + README, **`[M]` DOC-DERIVED** from an undocumented endpoint's framing |

## The finding that changed the design: the SDK leaks the key on the HAPPY path

The plan said to build the client with `google-api-python-client` and static
discovery. Doing that the documented way — `build("youtube", "v3",
developerKey=key)` — was measured before it was trusted, and it puts the key in
the query string:

```
DEBUG googleapiclient.discovery: URL being requested: GET
  https://youtube.googleapis.com/youtube/v3/channels?part=contentDetails&id=UC123
  &key=AIzaSyTEST_SENTINEL_LEAK_CANARY_00000000000&alt=json
```

Three surfaces at once, all confirmed by running it rather than reasoning about
it:

| Surface | Leaks? |
|---|---|
| `HttpError.uri`, and therefore `repr(HttpError)`, and therefore any traceback | **yes** |
| The `HttpError` message body | **yes** |
| `googleapiclient.discovery` logging `"URL being requested: %s %s"` at **DEBUG on every successful call** | **yes** |

The third is the one worth stopping at. **It is not an error path.** Nothing has
gone wrong when it fires; it fires on every successful request, so an operator
who turns logging up to debug a 3am failure writes the API key into the log file
as a side effect of investigating something unrelated.

The plan's framing — "error paths are where a key most often escapes into a log"
— was right about the direction and understated the size.

Scrubbing all three would have been defence keyed to a third party's logger names
and exception formatting. Instead the key is **not put there at all**: the client
is built `developerKey=None` with a `requestBuilder` injecting `X-goog-api-key`
as a request header. Measured result on the same code path: `KEY IN URI: False`,
`KEY IN HttpError REPR: False`, `LOG LEAK HITS: 0`.

**UNVERIFIED, and stated as such:** the header transport is `[V]` against
Google's API-key documentation and `[M]` against the live surface, because no key
exists to test it with. If YouTube Data API v3 rejects the header form, the fix
is one line back to `developerKey=` plus a real logging filter — and the
leak-scan test is already there to prove the replacement.

Two knock-on decisions fell out of the same finding:

* **`raise ... from None` everywhere.** A printed traceback renders `__cause__`,
  so chaining the `HttpError` is a second exit the URI could ride out on. The
  chain is dropped deliberately; the status, reason and a truncated body excerpt
  replace it, which is what a retry-or-dead-letter decision actually reads.
* The leak-scan asserts on `exc.__cause__` as well as on the exception, so that
  decision is enforced rather than remembered.

## The two key scans, and the mutations that prove them

The plan check called the first draft's key-hygiene truth vacuous. Both
replacements are built and both were verified by mutation.

| Mutation | Result |
|---|---|
| `logger.info("youtube client config: %s", {"api_key": api_key})` once at client build | **6 failed** — every parametrization of the leak scan, happy path included |
| Revert to the SDK's own `developerKey=api_key` | **7 failed** — the leak scan across all six paths, plus the structural URI test |
| Disable the `WHERE NOT EXISTS` idempotency guard | **1 failed**, and the right one: `assert [4, 5, 6] == []` |

The leak scan drives ingestion with a sentinel through the happy path **and**
network error, timeout, quotaExceeded, backendError and unresolvable-handle, with
`caplog` at **root and DEBUG** — because the leak it defends against was measured
on a third party's logger at DEBUG, not on ours. Three surfaces are checked, since
a key escapes through whichever one nobody looked at: log records, the exception
(and its `__cause__`), and the `events` rows the forensic trail is made of.

The fixture scan runs against **the real directory on disk**, not a constructed
copy, and carries its own guard-on-the-guard proving both patterns (`[?&]key=`
and `AIza[0-9A-Za-z_-]{20,}`) match a real leak shape before the directory scan is
trusted to have found nothing.

## A mutation SURVIVED, and fixing it is the most useful thing in this plan

Making `strip_xssi` tolerate a missing XSSI guard changed **nothing**. All 22
Trends tests stayed green.

The reason is worth writing down because the test file looked thorough. Every
guardless case in the deviation parametrization happened to die further
downstream for an unrelated reason: HTML fails `json.loads`, and
`{"widgets": []}` fails the TIMESERIES lookup. So the tests asserting "a body
with no guard is refused" were all passing **for reasons that had nothing to do
with the guard**, and the claim "the guard is REQUIRED" was untested while
looking thoroughly tested.

The guard is the cheapest available proof that the JSON API answered rather than
a consent wall, an interstitial or a block page — all of which arrive as HTTP
200, which is 04-01's lesson exactly. So it is now asserted directly, twice: on a
body that is valid JSON with no guard, and on a body that is byte-for-byte the
working fixture minus its guard. The same mutation now fails exactly those two.

Vacuous until caught: **1 test** (arguably 7, counting the parametrization that
was passing for the wrong reason).

## Trends: dormant, isolated, and disposable by construction

| Property | How it is enforced |
|---|---|
| **Cannot run from the wrong IP** | The egress gate runs *before the client argument is even looked at*, so an injected client cannot route around it. Asserted against a **recording transport** — "no request was attempted" is a measurement, not a reading of the code |
| **Cannot half-parse** | Seven parametrized deviations (missing guard, HTML, non-200, unparseable, no TIMESERIES widget, changed second-step framing, missing timeline) all raise `TrendsUnavailable` with a truncated diagnostic. A 500KB body produces a message under 2KB |
| **Cannot be depended on** | An AST scan across `research/`, `orchestrator/` and `worker_scraper/` with an allowlist that is **empty and named**, plus a guard proving the detector fires, plus the digest driven to completion with zero `google` rows |
| **Cannot become the trend-velocity path** | Criterion 5 is already delivered by Creative Center's `popularityCurve` (04-01, live). The digest test seeds a TikTok row and asserts it still renders with no Trends data at all |

Mutating the egress gate to return a proxy unconditionally failed **exactly the
two** egress tests, and nothing else.

`uses_48h` and `uses_30d` are both NULL for every Trends row, and that is
stricter than 04-01's Creative Center call rather than looser: Creative Center at
least had `publishCnt`, a real 30-day count. Trends has a normalised index and no
count of any kind, so neither column has an honest value and neither gets one.
`velocity_ratio` is still computed, legitimately, because the ratio is
scale-invariant.

## Fixture provenance, stated as a class rather than blurred

The plan's output spec asks for this explicitly.

| Directory | Class | Live-captured? |
|---|---|---|
| `tests/fixtures/research/creative_center/` (04-01) | **`[V]` verbatim live envelopes** | yes |
| `tests/fixtures/research/youtube/` | **DOC-GROUNDED** — `[V]` against Google's published `channels.list`/`playlistItems.list`/`videos.list`/errors references, `[M]` against the live surface | **no** |
| `tests/fixtures/research/google_trends/` | **`[M]` DOC-DERIVED** — constructed from the *framing* of an endpoint Google has never documented | **no**, and uncapturable here |

The distinction is load-bearing and both READMEs say so in their first lines. A
doc-grounded fake proves the client parses the shape the vendor documents; it does
not prove the vendor still sends it. 04-01 found the documented Creative Center
endpoint was **dead** precisely because it captured real envelopes — that
evidence does not exist for YouTube yet, and pretending otherwise would be
laundering.

The Trends fixtures could not be captured even in principle from here: the module
refuses to fetch without a proxy nobody has bought. That refusal is the feature.

## Did the live YouTube test run? No — it SKIPPED, with this exact reason

```
SKIPPED [1] tests\test_youtube.py:551: The live YouTube path is UNVERIFIED: no
API key is stored under the secrets entry 'youtube_api_key'. Create a key
restricted to YouTube Data API v3 in the Google Cloud Console (APIs & Services ->
Credentials), then store it with `python ops/store_secret.py youtube_api_key` --
never in a .env file and never in code. This check becomes a live assertion with
no code change once it is stored; until then the doc-grounded fixtures are the
only evidence and they prove parsing, not the surface.
```

`test_the_skip_reason_names_the_secret_that_would_activate_the_live_check` asserts
that the reason names the entry, names the command, and contains the word
`UNVERIFIED` — so the skip can never quietly read as a pass. `ops/store_secret.py
--list` now reports `youtube_api_key` MISSING, which is the honest state.

When a key is stored, the live test performs a real `channels.list` round-trip
and rewrites `channels_list_forhandle.json` with verbatim bytes, upgrading that
directory from doc-grounded to captured. It refuses to write a body that matches
the key patterns, and the committed-fixture scan is the second line.

## Deviations from Plan

### Auto-fixed issues

**1. [Rule 3 — Blocking] The REQ-010 tripwire fired on Google Trends' own envelope key**

- **Found during:** the full-suite run after Task 2.
- **Issue:** `test_no_forbidden_permission_mode_appears_in_production_code` flags
  any bare string literal equal to a forbidden permission mode anywhere in
  production code. The Trends multiline response nests its series under a
  top-level key literally named `default` — `{"default": {"timelineData": [...]}}`
  — so `payload.get("default")` tripped a REQ-010 governance guard. A genuine
  false positive: the value is read off a parsed third-party body and passed to
  nothing.
- **Fix:** not by loosening the check, and not by contorting the parser to avoid
  spelling a JSON key. A narrow exemption keyed to **file and value**, with three
  enforcements so it cannot rot into a hole: `bypassPermissions` is exemptable
  nowhere (it has no innocent spelling; `default` is one of the commonest keys in
  JSON on earth, which is why the blunt check needs a bounded escape at all); a
  stale exemption fails, so a deleted literal cannot leave standing permission
  behind; and an exempted file must contain **no permission machinery at all** —
  no `permission_mode=`, no identifier mentioning permissions.
- **Mutation-verified:** adding `permission_mode="default"` to the exempted file
  is caught by **two independent tests**.
- **Files modified:** `tests/test_permission_discipline.py`
- **Commit:** `fb570af`

### Deliberate departures from the plan text

- **The API key is injected as a header, not via `developerKey=`.** The plan's
  action said "API key from ops/secrets" without specifying the transport, and
  the SDK's obvious route was measured to leak. Reasoning above.
- **`_execute` breaks the exception chain (`from None`).** A deviation from
  normal Python practice, for a stated credential reason rather than a stylistic
  one.
- **`snapshot_interest` is exported alongside the plan's named
  `fetch_interest` / `TrendsUnavailable`.** The artifact spec says the module
  writes `trend_signals`; keeping the write in a separate function means
  `fetch_interest` stays a pure fetch and the row-writing decision (including the
  NULL count columns) lives in one visible place.
- **`DEFAULT_TIMEFRAME` is `today 1-m`, not the more common `today 3-m`.**
  Requesting 90 days and computing a "30-day baseline" from part of it would make
  the stored number's baseline and its label disagree — 04-01's
  `baseline_window_incomplete` finding pointing the other way.

## Authentication gates

None encountered — and that is the design, not luck. Both operator-blocked items
softened to skip reasons rather than blockers:

| Blocked item | State | What it gates |
|---|---|---|
| `youtube_api_key` | MISSING | The live YouTube round-trip only. Ingestion, quota accounting, key hygiene and all 27 non-slow tests run without it |
| `research_proxy_url` | MISSING (since 04-03) | All of Trends. The module is inert until it is stored, which is why shipping an undocumented-endpoint client is safe |

## Known Stubs

**None.** Both modules are production-quality and complete.

One thing that could be mistaken for a stub and is not:
**`research/trends.py` has no consumers, deliberately and provably.** That is the
plan's third must-have (`nothing imports research/trends.py`), enforced by an AST
scan whose allowlist is empty and named so 04-06's single optional hook site has
to be added on purpose. An unwired module is normally a smell; here the wiring's
absence is the requirement.

The YouTube live path is likewise not a stub — it is complete code behind an
operator gate, and it activates with zero code change.

## Threat Flags

No new surface beyond the plan's register. Against it:

| Threat | Disposition |
|---|---|
| **T-04-18** key in code/env/logs/fixtures | **Mitigated, and stronger than planned.** The key is not in the URL at all rather than scrubbed out of it; two enforced scans (sentinel across six paths, real-directory fixture scan); missing-key path refuses fail-closed naming the setup step; store-only, no env-var and no file fallback |
| **T-04-19** quota exhaustion | **Mitigated.** 1-unit endpoints only, `search.list` absent from the flow and refused by the fake, per-call unit logging, run budget refusing *before* the call, quotaExceeded not retried |
| **T-04-20** Trends friction landing on the publisher's IP | **Mitigated, mutation-verified.** No proxy ⇒ no request, gate before the client, no override parameter |
| **T-04-21** Trends framing drifting into silently-wrong parses | **Mitigated, and this is where the surviving mutation was.** Strict guard now directly asserted; no partial-parse path; nothing depends on the output |

## Requirements — nothing newly completed, deliberately

The plan's frontmatter lists `[REQ-013, REQ-009]`, and **neither is checked off**:

- **REQ-013** stays **PARTIAL** exactly as 04-03 recorded it. This plan extends
  the egress discipline to a second, orchestrator-side path — which is new
  coverage — but clause 1 still needs a residential proxy nobody has bought, and
  Trends' gate is another thing *refusing* rather than another thing proven.
  Extending a fail-closed refusal is not the same as verifying the clause.
- **REQ-009** is recorded **Partial** and is neither advanced nor regressed.
  **This plan spends nothing** — no LLM call, no generation call, no paid API,
  `$0.00`. The `QuotaLedger` is REQ-009's *shape* (charge before the call, log
  every charge, refuse before overspending) applied to a non-monetary budget, but
  REQ-009 is about the USD cap and this plan has no call site that could carry
  its ledger-ordering proof. Marking it complete on the strength of a phase that
  never spent is exactly the auto-check STATE already had to undo once for this
  requirement.

## Verification

- Full non-slow suite: **1,763 passed, 0 failed**, 49 deselected (baseline
  1,692 / 48). `tests/test_youtube.py` 27 passed + 1 skipped;
  `tests/test_trends.py` 24 passed.
- Mutation-verified: **6 mutations applied, 5 caught immediately, 1 SURVIVED and
  exposed a real hole that is now closed**, all reverted.
- The YouTube live test reports **SKIPPED** with its reason asserted — never
  failed-by-absence.
- The Trends isolation AST scan proves zero consumers.
- Cost: **$0.00**. No model call anywhere in this plan.

## What 04-06 gets

- `ingest_youtube_competitors(conn, ...)` ready to place in a research stage,
  refusing fail-closed with no key rather than crashing later.
- `research.youtube_quota` events, so a day's unit spend is a `SELECT`.
- `snapshot_interest(...)` behind the same degrade shape, to hook **optionally**
  — and `ALLOWED_IMPORTERS` in `tests/test_trends.py` is where that hook site is
  named when it is added, which is what makes the dependency visible in a diff.
- `youtube_api_key` and `research_proxy_url` both registered in
  `ops/store_secret.py`, so `--list` tells the operator exactly what is still
  missing and what each absence costs.

## Self-Check: PASSED

All eight created paths verified present on disk; all five commit hashes verified
in `git log`.
