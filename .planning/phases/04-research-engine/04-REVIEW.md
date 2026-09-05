---
phase: 04-research-engine
reviewed: 2026-09-05T00:00:00Z
depth: deep
files_reviewed: 30
files_reviewed_list:
  - research/__init__.py
  - research/creative_center.py
  - research/velocity.py
  - research/digest.py
  - research/scoring.py
  - research/tagging.py
  - research/selectors.py
  - research/selector_heal.py
  - research/scrape_ingest.py
  - research/identity.py
  - research/worker_launch.py
  - research/youtube.py
  - research/trends.py
  - worker_scraper/__init__.py
  - worker_scraper/__main__.py
  - worker_scraper/browser.py
  - worker_scraper/targets.py
  - worker_scraper/tiktok.py
  - worker_scraper/instagram.py
  - worker_scraper/proxy.py
  - worker_scraper/profile.py
  - worker_scraper/nodriver_patch.py
  - orchestrator/stages/research_stage.py
  - orchestrator/main.py
  - orchestrator/scheduler.py
  - db/migrations/006_competitor_median_grain.sql
  - db/migrations/007_selector_store.sql
  - db/migrations/008_competitor_post_identity.sql
  - connectors/fakes/fake_creative_center.py
  - connectors/fakes/fake_youtube.py
findings:
  critical: 4
  warning: 10
  info: 8
  total: 22
status: remediated
# Was `issues_found` when written 2026-09-05. All four Criticals (grammar-cage
# AttributeError, hardcoded velocity divisor, proxy credential on argv,
# WorkerFailed escaping the dead letter) and WR-01, WR-02, WR-05, WR-06, WR-07
# are fixed and committed, plus the security pass's UF-1/UF-2/UF-3 and T-04-12
# (b84e729, e7ac1ee, 0011269, 5237a3b). Re-verified in the tree by
# 04-VALIDATION's binding pass rather than taken from a report. STILL OPEN:
# WR-04 (outlier section unwindowed), WR-08 (rows_written=0 after a mid-job
# HealRejected), WR-09 (no unique index on trend_signals), WR-10 (900s timeout
# vs 20-55s pacing), and 8 Infos.
---

# Phase 4: Code Review Report

**Reviewed:** 2026-09-05
**Depth:** deep
**Files Reviewed:** 30
**Status:** issues_found

## Summary

The invariant spine of this phase holds up under attack. I tried specifically to break the
things the phase claims and could not:

- **Fail-closed governance holds.** `ScoringConfigNotSet` is genuinely a sibling of
  `PartitionRefused`, `_resolve_floor` runs *before* the partition loop, and the loop's
  `except PartitionRefused` cannot swallow it. `run_score` lets it propagate; `resume_run`
  fails the stage and pages. There is no handler that skips a partition and reports success.
- **The median partition cannot be bypassed.** `competitor_medians` has
  `PRIMARY KEY (competitor_id, platform)`, the score UPDATE joins on both columns, and
  `competitors.median_views` is written but never read anywhere in `research/`.
- **REQ-003 is clean.** No `like`/`follow`/`comment`/`dm`/`reply`, no `.click(`, no
  `send_keys` anywhere in `research/`, `worker_scraper/` or the research stage. The worker
  navigates and reads.
- **The YouTube key never reaches a URL.** `developerKey=None` plus an `X-goog-api-key`
  request builder, `raise ... from None` throughout, `_scrub` as a second line. No path
  reintroduces `developerKey=`.
- **In-band refusals are handled in every HTTP client this phase added.** `creative_center`
  (`code != 0`, `BaseResp.StatusCode`, `items: null`), `trends` (XSSI guard required before
  `json.loads`), `selectors.in_band_refusal` in the scrape lane. I found no `status_code`-only
  success branch.
- **The heal cannot execute an uncaged candidate.** `check_selector_grammar` is the first
  statement of `validate_and_persist`, which is the only caller of `extract` with a
  model-produced string, and the paren production rule is a real production rule, not a
  blocklist.

What is wrong is concentrated in four places, and three of the four fire on the *unattended*
path: a cage that raises the wrong exception type, a velocity formula that silently returns a
wrong-but-plausible number outside its default window, a proxy credential handed to a browser
on `argv`, and a worker failure that costs the operator the entire weekly digest despite the
module's own contract saying it must not.

---

## Narrative Findings (AI reviewer)

### Critical Issues

#### CR-01: The grammar cage raises `AttributeError`, not `SelectorGrammarRejected`, on a paren with no function name — and that escapes every handler

**File:** `research/selector_heal.py:331-337`

**Issue:** `_check_paren_productions` searches for an identifier before each `(`:

```python
name = re.search(r"[A-Za-z][A-Za-z0-9-]*$", prefix)
if name is None or name.group(0).lower() not in functions:
    _reject(
        f"'(' at position {index} does not open an allowlisted "
        f"{kind} function (got {name.group(0)!r} if any)",   # <-- name is None here
```

When `name is None` the short-circuit sends control into the f-string, which dereferences
`name.group(0)` on `None`. Verified by execution against this repo's venv:

```
AttributeError | 'div, (span)'                       css   | 'NoneType' object has no attribute 'group'
AttributeError | "//div[(@id='x')]"                  xpath | 'NoneType' object has no attribute 'group'
AttributeError | "//a[contains(@href,'x') and (1=1)]" xpath | 'NoneType' object has no attribute 'group'
```

The last two are ordinary, legal XPath 1.0 grouping — exactly what a frontier model asked to
repair a selector will produce. The failure scenario at 3am:

1. `run_scrape` → `ingest_competitor_posts` → `heal_selector` → `validate_and_persist`
2. `check_selector_grammar` raises `AttributeError`
3. `ingest_competitor_posts:284` catches only `HealRejected`, so it propagates
4. `resume_run` fails the `research_scrape` stage and `break`s — **`research_score` and
   `research_digest` never run.** A grouped paren in one model answer costs the whole
   weekly digest.

The same path in `_canary_one:645` also catches only `HealRejected`, so the canary is equally
exposed. The security property (the candidate is never executed) survives; the availability
and error-taxonomy properties do not, and `SelectorGrammarRejected` is documented as the
refusal a caller dead-letters on.

**Fix:**
```python
        got = name.group(0) if name is not None else None
        if name is None or got.lower() not in functions:
            _reject(
                f"'(' at position {index} does not open an allowlisted "
                f"{kind} function (got {got!r})",
                candidate=selector,
            )
```
Add a regression case to `tests/test_selector_heal.py`'s injection corpus for
`"//div[(@id='x')]"` and `"div, (span)"`, asserting `SelectorGrammarRejected` specifically —
`pytest.raises(HealRejected)` would pass on the current code only if `AttributeError`
subclassed it, which it does not, so the assertion must name the class.

---

#### CR-02: `velocity_from_daily_series` divides by a hardcoded 30/2 regardless of `expected_days`, inverting the stage for 7- and 90-day windows

**File:** `research/velocity.py:196-199` (with `research/velocity.py:69`, `research/creative_center.py:685`)

**Issue:** `velocity_from_daily_series(values, expected_days=N)` sums the whole series and
hands it to `compute_velocity`, which always divides by `BASELINE_WINDOWS = 30/2 = 15`. The
`expected_days` parameter only loosens the `baseline_window_incomplete` refusal; it never
reaches the arithmetic. So the ratio is `mean(last 2) / mean(all)` **only when n == 30**, and
is scaled by `30/n` otherwise. Measured against the real functions:

```
n=30 flat series -> 1.0000   (correct: "peak")
n=90 flat series -> 0.3333   (stages "saturated")
n=7  flat series -> 4.2857   (stages "rising")
```

A perfectly flat popularity curve is neither rising nor decaying, and this reports it as both
depending on which legal window was requested. `fetch_trending_hashtags` explicitly validates
`period_days in (7, 30, 90)` and `snapshot_trends(period_days=...)` passes it straight
through to `expected_days`, so 7 and 90 are supported inputs, not misuse. The resulting
`velocity_ratio` and `stage` are written to `trend_signals` and rendered verbatim in the
digest — a number the operator reads as fact.

Corroborating evidence that this is a real defect and not a misreading: `research/trends.py`
works around it. `_trailing_baseline` trims the Trends series to exactly
`BASELINE_WINDOW_DAYS` points *before* calling velocity, with a docstring explaining that
handing it 90 days "would produce a number whose claim nobody could reconstruct from the
row." `creative_center.py` does no such trim. Also, `04-01-SUMMARY.md` records
"`sohochic` over a 90-day window stages **peak** at 0.929" as a measured result — that number
is 1/3 of the true ratio (2.79), and 2.79 stages `rising`.

The production stage currently uses the default (30), so today's dark-triggered pipeline is
unaffected. That is luck, not a control.

**Fix:** derive the divisor from the series actually supplied.
```python
    trailing = sum(values[-TRAILING_WINDOW_DAYS:])
    baseline_windows = len(values) / TRAILING_WINDOW_DAYS
    try:
        return compute_velocity(trailing, sum(values), baseline_windows=baseline_windows)
```
and in `compute_velocity`, take `baseline_windows: float = BASELINE_WINDOWS` and use it for
`baseline = trailing_30d / baseline_windows`. Add a test asserting
`velocity_from_daily_series([1.0]*n, expected_days=n) == 1.0` for n in (7, 30, 90) — a flat
series must be neutral in every window, which is the property that pins the divisor.

---

#### CR-03: The residential-proxy credential is passed to the browser on `argv`, where the whole phase went out of its way not to put it

**File:** `worker_scraper/browser.py:201` (and `worker_scraper/browser.py:241`)

**Issue:**
```python
browser_args=[
    f"--proxy-server={proxy_url}",
```
`proxy_url` is the full residential-proxy URL *including its subscription userinfo* — that is
why `research/worker_launch.py::_scrub` exists, why the job spec travels on stdin, and why
`EgressProof.proxy_host` deliberately strips userinfo before being logged. `worker_launch.py`
states the rule in its own docstring: "The job spec goes in on STDIN, never on argv: … an argv
is visible to every process on the machine through the process list." This line puts the
credential on the Chrome process's command line, where any local process can read it, and
where it will also land in any crash dump or process-monitor trace. It is also the one place
the launcher's `_scrub` cannot reach, because the leak is not in our stderr.

Secondary, and independently disqualifying: Chromium's documented `--proxy-server` grammar is
`[<scheme>://]<host>[:<port>]` — embedded `user:pass@` is not part of it, and Chrome answers a
proxy 407 with an interactive auth prompt that a headless run cannot satisfy. The camoufox
path has the same shape: Playwright's proxy option takes `username` / `password` as separate
keys, not embedded in `server`. So on first live use with an authenticated residential pool —
which is the only kind that exists — both drivers are likely to fail auth, and the argv leak
will already have happened.

Both drivers are marked unexercised in the module docstring, which is honest, but this is
shipped code that runs unattended the moment `research_proxy_url` is stored.

**Fix:** split the credential out of the URL at the driver boundary and never put it on argv.
```python
from urllib.parse import urlsplit

parts = urlsplit(proxy_url)
server = f"{parts.scheme}://{parts.hostname}:{parts.port}"
# nodriver / Chrome: pass only the server; supply credentials via a CDP
# Network.setExtraHTTPHeaders Proxy-Authorization, or via Fetch.authRequired.
browser_args=[f"--proxy-server={server}", ...]
# camoufox / Playwright:
proxy={"server": server, "username": parts.username, "password": parts.password}
```
Add a test asserting no element of `browser_args` contains `parts.password`, and assert the
same of the camoufox `proxy["server"]` string.

---

#### CR-04: A worker failure kills the digest, contradicting `run_scrape`'s own stated contract

**File:** `research/scrape_ingest.py:284` (with `research/worker_launch.py:97`, `orchestrator/stages/research_stage.py:688-696`)

**Issue:** `ingest_competitor_posts` wraps `_run_one_job` in `except HealRejected` only.
`_run_one_job:330` calls `launch(...)`, which raises `WorkerFailed` — a bare `RuntimeError` —
for a timeout, a nonzero exit, unparseable stdout, a malformed envelope, or a job-level error.
None of those is a `HealRejected`, so the exception escapes the per-template dead letter,
escapes `run_scrape`, and reaches `resume_run:~650`, which fails the stage, pages, and
`break`s the loop. **`research_score` and `research_digest` never execute.**

That directly contradicts the design this file argues for in two places:

- `ingest_competitor_posts` docstring: "ONE dead letter per broken template, and the run
  CONTINUES … letting it abort the run would mean one platform's redesign silently costs a
  week of every other platform's data too."
- `run_scrape` docstring: "COMPLETES when no proxy is configured; it does not fail. A failed
  stage … halts the run … so a missing purchase would cost the operator the three sections
  that do not need it."

`_canary_one:584` gets this right (`except Exception` around `launch`), which shows the intent
and makes the omission in the sweep an oversight rather than a decision.

The trigger is routine, not exotic. `worker_launch.DEFAULT_TIMEOUT_S` is 900s and
`worker_scraper/browser.pace()` sleeps a jittered 20–55s **between every page**, so a
competitor with more than roughly 20 handles is guaranteed to be killed; a hung navigation, a
browser segfault (camoufox's `BrowserUnavailable` docstring notes a segfault kills the process
outright), or a single 403 page is enough on any roster size. One competitor's bad night
costs the entire weekly deliverable — including the trends and own-performance sections that
need no scraper at all.

**Fix:** dead-letter a failed worker the same way a failed heal is dead-lettered.
```python
        except (HealRejected, WorkerFailed) as exc:
            outcomes.append(
                _dead_letter(
                    conn,
                    job=job,
                    notifier=notifier,
                    reason=f"{getattr(exc, 'reason', 'worker_failed')}: {exc}",
                )
            )
            continue
```
(import `WorkerFailed` alongside `launch_scrape_job`). Add a test that injects a `launch`
raising `WorkerFailed` for the first of two jobs and asserts the second job still ingests and
`IngestReport.outcomes[0].status == "dead_lettered"`. Separately, bound
`DEFAULT_TIMEOUT_S` against the pacing budget, or refuse to build a `ScrapeJob` whose target
count cannot fit inside the launcher timeout at `PAGE_DELAY_MAX_S`.

---

### Warnings

#### WR-01: `check_egress_isolation` strips the scraper IP but not the publisher IP, so a whitespace difference reads as divergence

**File:** `research/identity.py:518-541`

**Issue:** `scraper_ip` is `.strip()`ed at line 526 before the comparison; `publisher_ip` is
used exactly as supplied. An IP read from an echo service, a file, or a `subprocess` capture
routinely carries a trailing newline. `"1.2.3.4" != "1.2.3.4\n"` → the function returns an
`EgressProof` asserting REQ-013 clause 1 is satisfied when both identities are on the *same*
address. This is the one function in the phase whose entire purpose is to refuse an
unverifiable result, and it fails open on the most likely input defect. The author clearly
knew raw probe output needs normalising — that is why `scraper_ip` is stripped.

No production caller exists yet (test-only), so this is latent rather than live.

**Fix:**
```python
    publisher_ip = publisher_ip.strip()
    if not publisher_ip:
        raise EgressIsolationUnverifiable(..., reason="publisher_ip_unknown", publisher_ip=None)
    ...
    scraper_ip = scraper_ip.strip()
    if scraper_ip == publisher_ip:
```
Add a test passing `publisher_ip="203.0.113.7\n"` and `probe` returning `"203.0.113.7"`, and
assert `IdentityIsolationViolation` with `reason="shared_egress_ip"`.

---

#### WR-02: `_execute` does not catch `httplib2.HttpLib2Error`, and its comment claims a broad clause that does not exist

**File:** `research/youtube.py:491-498`

**Issue:** the handler covers `HttpError` and `(TimeoutError, ConnectionError, OSError)`. The
comment says `httplib2.HttpLib2Error` "is caught below by the broad clause only if it ever
appears" — there is no broad clause below; `_execute` ends at line 498. Verified against the
installed package:

```
HttpLib2Error mro: (HttpLib2Error, Exception, BaseException, object)
ServerNotFoundError is OSError? False
```

httplib2 converts `socket.gaierror` into `ServerNotFoundError`, so **an ordinary DNS failure**
— the single most common transient in an unattended 3am job — escapes as a non-`YouTubeUnavailable`.
`run_ingest:278` catches only `YouTubeUnavailable`, so the "a dead source DEGRADES, it does
not kill the stage" contract does not hold for the most likely dead-source case: the ingest
stage fails, `resume_run` breaks, and the digest is lost. Same blast radius as CR-04 from a
different door.

**Fix:**
```python
    except httplib2.HttpLib2Error as exc:
        raise YouTubeUnavailable(
            f"YouTube {endpoint} was unreachable: "
            f"{type(exc).__name__}: {_scrub(str(exc), key)}"
        ) from None
```
placed alongside the `OSError` clause, and correct the comment. Add a fake-transport case
raising `httplib2.ServerNotFoundError` and assert `YouTubeUnavailable`.

---

#### WR-03: Media blocking is installed *after* the navigation it is supposed to pay for, and a cancelled `nodriver.start()` orphans a browser

**File:** `worker_scraper/browser.py:210-220`

**Issue:** two problems in one block.

```python
tab = await browser.get(url)                                   # navigation happens here
await tab.send(nodriver.cdp.network.set_blocked_ur_ls(...))    # blocking installed here
```
`BLOCKED_MEDIA_PATTERNS` is documented as "the single largest lever on the running cost of the
scrape lane" because a residential proxy is billed by the gigabyte. It is applied after the
only navigation in the function, so every image, font and video segment of the page has
already crossed the metered proxy. `--blink-settings=imagesEnabled=false` covers images but
not `*.mp4`/`*.m4s`/`*.woff2`/`*.ts`, which is most of the payload on a TikTok profile.

Second: `asyncio.run(asyncio.wait_for(_drive(), 60))` can cancel `_drive()` while it is
suspended inside `await nodriver.start(...)`, before `browser` is bound and before the
`try/finally` is entered. The Chrome process spawned by `start()` is then never stopped, and
the worker process exits, leaving an orphaned browser holding the throwaway profile directory
that `throwaway_profile`'s `finally` will then fail to delete. On a weekly cadence with a
flaky proxy that is a slow leak of both processes and disk.

**Fix:** send `set_blocked_ur_ls` on the tab before navigating (open `about:blank`, install
the block list, then `tab.get(url)`), and restructure the lifecycle so the stop is
unconditional:
```python
browser = None
try:
    browser = await nodriver.start(...)
    tab = await browser.get("about:blank")
    await tab.send(nodriver.cdp.network.set_blocked_ur_ls(list(BLOCKED_MEDIA_PATTERNS)))
    await tab.get(url)
    ...
finally:
    if browser is not None:
        browser.stop()
```
with the `wait_for` wrapping only the inner work, or a second `finally` in the outer sync
function that kills any surviving child.

---

#### WR-04: The digest's outlier section has no time window, and `outlier_score` is never cleared when a post ages out

**File:** `research/digest.py:378-387` (with `research/scoring.py:452-458`)

**Issue:** `_build_outliers` selects on `outlier_score IS NOT NULL AND outlier_score > 1.0`
with no `posted_at` predicate. `compute_outlier_scores` only touches posts inside
`WINDOW_DAYS = 90`, and the only `outlier_score = NULL` write is for `unusable` posts *inside*
that window. So a post scored 4.2x in January still carries `outlier_score = 4.2` in June, and
`_build_outliers` will keep surfacing it, ordered above genuinely recent posts, in a digest
whose own header reads "Window: trailing 36h of staged signals". The operator reads
"COMPETITOR OUTLIERS" as this week's finding; after a few months the section is dominated by
the all-time top ten and stops responding to anything the scraper does.

**Fix:** window the read, and clear scores that leave the scoring window.
```python
        "WHERE c.asset_id = %s AND p.outlier_score IS NOT NULL AND p.outlier_score > %s "
        "AND p.posted_at >= %s "
```
(threading `generated_at - timedelta(days=scoring.WINDOW_DAYS)` through from `build_digest`),
plus in `compute_outlier_scores`, after the partition loop:
```sql
UPDATE competitor_posts p SET outlier_score = NULL
  FROM competitors c
 WHERE c.id = p.competitor_id AND c.asset_id = %s
   AND p.outlier_score IS NOT NULL
   AND (p.posted_at IS NULL OR p.posted_at < %s)
```

---

#### WR-05: YouTube's `_write_post` uses check-then-insert and claims it cannot race; with migration 008 a race now raises instead of skipping

**File:** `research/youtube.py:634-636, 756-764`

**Issue:** the docstring says idempotency is "enforced by an `INSERT ... WHERE NOT EXISTS`
rather than by reading first and hoping: the check and the write are then one statement, so a
re-run cannot interleave with itself into a duplicate." That is not true under READ COMMITTED
— `INSERT ... SELECT ... WHERE NOT EXISTS` is the textbook check-then-act race; two concurrent
transactions both see no row and both insert. Migration 008 (added later, by 04-04) put a
`UNIQUE (competitor_id, url)` index on the table, so the loser now raises
`UniqueViolation`, which in psycopg poisons the whole transaction — every subsequent statement
in `ingest_youtube_competitors`, including the quota `log_event` rows, fails. It is also
inconsistent with `scrape_ingest.persist_posts`, which does the right thing against the same
index.

Migration 008's own header argues this exact point ("a check-then-act is correct right up
until two things run at once and then it is silently wrong") for the sibling writer.

**Fix:**
```python
    row = conn.execute(
        "INSERT INTO competitor_posts "
        "(competitor_id, platform, url, captured_json, posted_at) "
        "VALUES (%s, 'youtube', %s, %s, %s) "
        "ON CONFLICT (competitor_id, url) DO NOTHING RETURNING id",
        (competitor_id, url, json.dumps(captured), posted_at),
    ).fetchone()
```

---

#### WR-06: `SPEC_ENV_PREFIX` is declared and documented but never enforced — a spec can set any variable in the child

**File:** `research/worker_launch.py:90, 160-165`

**Issue:**
```python
SPEC_ENV_PREFIX = "SCRAPER_"   # ":: Names the spec may add on top"
...
    extra = spec.get("env")
    if isinstance(extra, Mapping):
        for name, value in extra.items():
            env[str(name)] = str(value)
```
The prefix is never checked. `spec["env"]` can set or override `PATH`, `PYTHONPATH`,
`COMSPEC`, `SystemRoot` — every value the allowlist deliberately constructs — subject only to
`assert_no_publishing_token_in_env`, which matches credential-ish *names* and would not blink
at `PATH`. The whole argument of this module is "the default is empty and every name present
was chosen"; an unenforced prefix means the last word belongs to whoever builds the spec. No
current caller sets `env` (`_build_spec` never does), so this is a latent hole and a dead
constant, not a live vulnerability.

**Fix:**
```python
        for name, value in extra.items():
            key = str(name)
            if not key.startswith(SPEC_ENV_PREFIX):
                raise IdentityIsolationViolation(
                    f"spec['env'] may only set {SPEC_ENV_PREFIX}* names; got {key!r}. "
                    "Everything else is constructed by the allowlist.",
                    reason="spec_env_outside_prefix",
                )
            env[key] = str(value)
```
with a test asserting `build_worker_env({"env": {"PATH": "C:\\evil"}})` refuses.

---

#### WR-07: YouTube posts are tagged from an empty caption, and the guessed five-tuple is stored as a fact

**File:** `research/tagging.py:426-429` (with `research/youtube.py:743-752`)

**Issue:** `tag_posts` builds each prompt line as
`str((captured or {}).get("caption", ""))`. `research/youtube.py::_write_post` writes
`captured_json = {"source": ..., "video": <verbatim item>, "views": N}` — there is **no
`caption` key**. So every YouTube post reaches Haiku as `caption: ` (empty) and the model is
still required to answer with a value from each of the five closed vocabularies. Whatever it
returns is written to `tags_json`, feeds `trusted_patterns`, and is rendered on the outlier
line in the digest as `topic/job/hook/structure/packaging`. Nothing downstream can tell a tag
derived from content apart from one derived from an empty string — which is the
`[M]`-into-fact laundering CLAUDE.md names as this project's most likely cause of death.
(The `unclear` escape hatch mitigates the worst case only if the model uses it, and
all-unclear combinations are the one thing `trusted_patterns` excludes.)

**Fix:** either populate the caption at the YouTube ingest boundary —
`captured["caption"] = (item.get("snippet") or {}).get("title")` plus `description`, which is
the honest analogue — or skip untaggable posts explicitly:
```python
        posts = tuple(
            (url, caption)
            for _pid, _cid, url, captured in chunk
            if (caption := str((captured or {}).get("caption", "")).strip())
        )
```
logging `research.tag_skipped_no_text` for the rest so "not tagged" stays distinguishable from
"tagged from nothing". A test should assert that a `captured_json` with no caption produces no
`tags_json` write.

---

#### WR-08: A mid-job dead letter discards the row count for pages already persisted, and reports `rows_written=0` while rows exist

**File:** `research/scrape_ingest.py:334-383`

**Issue:** `_run_one_job` accumulates `written` locally across the job's pages. If page 3 of a
4-page job fails to heal, `heal_selector` raises, the local `written` (pages 1–2, already
committed) is lost with the frame, and `_dead_letter` returns
`TemplateOutcome(..., rows_written=0)`. `IngestReport.rows_written` — the number the stage
reports into `pipeline_stages.output_json` and the number an operator reads as "N new posts
this week" — therefore under-reports actual database state. The same shape recurs when a
second page in a job needs a heal the run has already spent (`HealAlreadyAttempted`), which is
the *normal* outcome for a multi-page job after one heal.

**Fix:** make the partial count visible.
```python
class _PartialIngest(Exception):
    def __init__(self, cause, written): self.cause, self.written = cause, written
```
raise it from `_run_one_job` around the heal call, and in `ingest_competitor_posts` add
`exc.written` to `total_written` and to the dead letter's `rows_written` before continuing.
Simpler alternative: have `_run_one_job` accept a mutable counter the caller owns.

---

#### WR-09: `snapshot_trends` idempotency is check-then-insert with no constraint behind it

**File:** `research/creative_center.py:591-608, 675-721`

**Issue:** `_existing_today` reads today's identifiers, then the loop inserts the rest.
`trend_signals` has no unique constraint on `(platform, kind, identifier, day)`, so two
overlapping runs — a manual `trigger_research_pipeline` alongside the Monday cron, or a resume
racing a reaper-relaunch — both see nothing and both insert. Duplicate trend rows are then
double-rendered in the digest (`build_digest` reads every row in the 36h window, no
deduplication) and double-counted in the closing "N trend signal(s)" tally. Migration 008 made
exactly this argument for `competitor_posts` and fixed it structurally; `trend_signals` did
not get the same treatment.

**Fix:** add a migration with a partial unique index and switch to
`ON CONFLICT DO NOTHING`, keeping `_existing_today` only as the batch-read optimisation:
```sql
CREATE UNIQUE INDEX IF NOT EXISTS uq_trend_signals_daily
    ON trend_signals (platform, kind, identifier, (date_trunc('day', detected_at)));
```

---

#### WR-10: The launcher timeout does not account for in-worker pacing, so a large roster is guaranteed to be killed with everything discarded

**File:** `research/worker_launch.py:54` (with `worker_scraper/browser.py:72-73`, `orchestrator/stages/research_stage.py:364-400`)

**Issue:** `DEFAULT_TIMEOUT_S = 900`. `pace()` sleeps `uniform(20.0, 55.0)` between every page,
mean 37.5s, and `scrape_jobs_for` puts *all* of a competitor's TikTok handles into one job.
A competitor with 25 handles has an expected in-worker sleep budget of ~900s before any fetch
time at all, so the job is killed at the timeout — and by the envelope contract a nonzero exit
means stdout is empty, so **every page already fetched over the metered proxy is discarded**.
The worst case is silent-ish (a `WorkerFailed` page) but repeats every week with no
self-correction, and combined with CR-04 it takes the digest with it.

**Fix:** derive the timeout from the job rather than hardcoding it —
`timeout_s = BASE_TIMEOUT_S + len(spec["targets"]) * (PAGE_DELAY_MAX_S + NAVIGATION_TIMEOUT_S)`
— or cap targets per job in `scrape_jobs_for` and emit one `ScrapeJob` per chunk so a timeout
loses one chunk instead of one competitor.

---

### Info

#### IN-01: The digest traceability checker exempts any line starting with `"No "`

**File:** `tests/test_digest.py:675`

`claims = [body for body in _claim_lines(text) if not body.startswith("No ")]`. The exemption
exists for the legitimately-indented empty-section lines, but it is a prefix string, so a
fabricated indented claim beginning "No competitor is beating you this week" would be filtered
out of the claim set and the criterion-1 guarantee would not apply to it. Prefer marking the
empty-section lines structurally (e.g. render them with a `--` sentinel prefix the checker
recognises, or hold a set of the exact empty-section strings the renderer can produce) so the
exemption is enumerable rather than pattern-matched.

#### IN-02: Dead sub-expression in the quota branch

**File:** `research/youtube.py:479`

`if reason == "quotaExceeded" or status == 403 and reason == "quotaExceeded":` — the second
operand is unreachable given the first. Reduce to `if reason == "quotaExceeded":`, or make the
status genuinely part of the test if that was the intent.

#### IN-03: `_scrub` misses short credential fragments and does naive substring replacement

**File:** `research/worker_launch.py:199-201`

`if len(fragment) >= 4` silently leaves a 1–3 character password in the text, and
`text.replace(fragment, "<redacted>")` on a username like `user` mangles unrelated words in
the same stderr tail. Prefer redacting the whole `userinfo` span and any exact-match token,
and drop the length threshold in favour of "redact unless the fragment is empty".

#### IN-04: `SelectorGrammarRejected.template_id` is always `""`

**File:** `research/selector_heal.py:304-309`

`_reject` hardcodes `template_id=""`, so a caller reading `exc.template_id` on a caged
candidate gets an empty string, and `_dead_letter`'s reason loses the template name it
otherwise has. Thread the template through `check_selector_grammar` (or re-raise in
`validate_and_persist` with the real id attached).

#### IN-05: An unreadable secret store fails the scrape stage instead of skipping it

**File:** `research/scrape_ingest.py:206-219` (compare `research/trends.py:260-276`)

`read_proxy_url` lets any exception from `ops.secrets.get_secret` (corrupt store, DPAPI
failure) propagate out of `run_scrape`, failing the stage and — per CR-04's mechanism —
costing the digest. `research/trends._read_proxy_secret` catches exactly this and returns
`None` into its refusal, with the comment "unreadable is UNMEASURED, and unmeasured must never
read as 'fine'". Mirror that here: an unreadable store should produce the same loud
`research.scrape_skipped` no-op as an absent one, with a distinct reason code.

#### IN-06: Startup repairs and exception breadth in the worker

**File:** `worker_scraper/__main__.py:180`, `worker_scraper/nodriver_patch.py:237`

`ensure_nodriver_importable()` runs on every worker start, including for `probe`, `env-echo`
and camoufox-selected jobs, so a broken nodriver install blocks jobs that do not need it.
`except BaseException` around the verify probe also swallows `KeyboardInterrupt` and
`SystemExit` into a `NodriverPatchFailed`. Narrow to `except Exception` and gate the repair on
`select_browser(spec) == "nodriver"` once the spec is available (which requires moving it
after `_read_spec` — weigh that against the asserted startup order before changing).

#### IN-07: Dead normalisation in `post_url`

**File:** `worker_scraper/instagram.py:257`

`shortcode.strip('/')` is unreachable in practice: `expand` is only called when
`_HANDLE_RE` matched, and that pattern rejects `/`. Harmless, but it implies a normalisation
the caller no longer performs.

#### IN-08: Per-competitor ingest log reports cumulative counters

**File:** `research/youtube.py:709-718`

`written=len(result.written_ids)` and `skipped_existing=len(result.skipped_existing)` are
run-cumulative, emitted inside the per-competitor loop, so the event reads as if competitor 5
wrote every row competitors 1–5 wrote. Snapshot the lengths before the `_write_post` loop and
log the delta.

---

_Reviewed: 2026-09-05_
_Reviewer: Claude (gsd-code-reviewer)_
_Depth: deep_
