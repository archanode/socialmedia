# Phase 4: Research engine - Research

**Researched:** 2026-09-04
**Domain:** web scraping / anti-detect browser automation, identity isolation, official
platform-analytics APIs, LLM self-healing selectors, trend/competitor analytics
**Confidence:** MEDIUM — the phase is structurally gated by SPIKE-003, whose verdict is
**PARTIAL** (desk research done, live block-rate measurement NOT run, blocked on a residential
proxy the operator has not purchased). Several load-bearing claims below are `[M]` by the
project's own tagging discipline, not because this session under-researched them but because no
authoritative source states them more strongly. Where that is true it is said plainly rather than
rounded up.

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| REQ-013 | Identity isolation between research and publishing — scraper egress IP, browser profile, process env must never overlap with the publishing identity | See "REQ-013 identity isolation" under Architecture Patterns and Code Examples; three mechanically-checkable properties identified, two buildable and testable today, one blocked on a proxy purchase (see Environment Availability) |
| REQ-017 | Selector-first extraction with LLM self-heal, triggered on empty OR malformed-but-non-empty results, validated before trust | See "REQ-017 selector self-heal" under Architecture Patterns, Common Pitfalls, and Code Examples; failure taxonomy and validate-before-persist mechanics specified |
</phase_requirements>

## Project Constraints (from CLAUDE.md)

These are locked-decision directives, not preferences — the plan must not contradict them:

- **Evidence discipline is load-bearing for this phase specifically.** Scraping/growth-hacking
  content is saturated with vendor marketing. Every claim below is tagged `[V]`/`[E]`/`[M]`/`[F]`
  per CLAUDE.md, and `[F]` claims (banned-hashtag lists, hook-timing percentages, "account
  warming", "0 to 10K in 30 days") are excluded entirely from anything this research recommends —
  not softened, not encoded as a low-weight prior.
- **Stack is decided, not open for revisiting:** nodriver primary, Camoufox diversity fallback,
  **in a separate worker process**, browser recycled every N jobs, concurrent contexts capped at
  1–2. Do not substitute Playwright/Selenium/Puppeteer without an explicit argument first.
- **Rejected deliberately in Brief §B4** and restated in CLAUDE.md: Celery, Temporal, Prefect,
  Dagster, Redis, any vector database, message brokers. A job queue for the scraper worker must
  reuse the project's existing Postgres-backed durability pattern (`pipeline_runs`/
  `pipeline_stages`), not introduce a broker.
- **REQ-008**: `config/invariants.yaml` is agent-write-denied at the hook layer. Any new
  research-specific threshold (minimum-n floors, evidence thresholds, rate-limit cadences) that is
  a governance number rather than an engineering constant belongs there, fail-closed (`null` =
  refuse), following the exact idiom already used for `spend_cap_usd`,
  `higgsfield_credit_reserve_floor`, and `evidence_thresholds: {}` (verified below).
- **REQ-009**: every LLM call writes `cost_ledger` **before** the platform call. The self-heal LLM
  call is a paid call and must follow Phase 3's proven ordering discipline
  (`tests/test_generation_cost_ledger.py`'s pattern), not be treated as "free because it's rare."
- **REQ-010 / REQ-030 / REQ-031**: `dontAsk` permission discipline, structured output everywhere,
  one SDK session per stage. The self-heal call **must** go through
  `orchestrator.agent_stage.run_structured_call` — the sanctioned second caller of
  `claude_agent_sdk.query` — never a fresh import, or `tests/test_permission_discipline.py`'s
  "query lives in exactly one module" tripwire goes red (confirmed pattern, see Code Examples).
- **"Ask first"**: a residential proxy subscription and any paid scraping-vendor credit pack are
  both **paid services not yet in the running budget** — flag both as operator decisions, do not
  silently provision either.
- **Just do it**: tests, refactors, logging, error handling, and any library-level choice inside
  the decided stack (e.g., BeautifulSoup vs. hand-rolled regex parsing) are within the planner's
  and executor's discretion.

## Summary

TikTok Creative Center is confirmed `[V]` as a free, no-login-required-for-basics, no-scraping
source covering trending hashtags, sounds, creators, and Top Ads — and it should be built **first**
in this phase, because it needs no browser automation, no proxy, and no identity-isolation
machinery at all, and it substantially shrinks how much the scraper actually has to cover.
YouTube Data API v3 is a stable, official, quota-metered REST API (10,000 units/day free,
`search.list` = 100 units) with no surprises found this session. Google Trends has genuinely no
good current answer: `pytrends` is archived (dead, not merely blocked) and the only paths forward
are a hand-rolled undocumented endpoint (a real, ongoing maintenance liability), a gated alpha
official API, or a paid vendor — this phase should treat Trends as a small, isolable, and
explicitly degradable module, not load-bearing infrastructure.

SPIKE-003's own verdict stands as the phase's ceiling on scraper confidence: nodriver 0.50.3 does
not import on this project's Python 3.14 out of the box (a one-line encoding fix resolves it, but
*how that fix is durably applied* is unresolved and matters — see Common Pitfalls #1), Camoufox and
Zendriver both import clean, Zendriver is AGPL-3.0 (~~a licensing decision not made~~ — **corrected
2026-09-04, D-52: so is nodriver, and AGPL is now accepted**), and the cited
"90% benchmark" is a success rate across 31 heterogeneous hardened targets — not a block-rate
projection for TikTok/Instagram under this phase's actual access pattern (100 paced requests,
weekly, sustained). No source anywhere states that number for this phase's actual conditions; this
session found none either.

REQ-013's three checkable properties split cleanly by whether they need a real proxy. **Browser
profile holds no business-account credential** and **process environment holds no publishing
token** are both fully buildable and testable *today*, with no purchase required — they are static
and dynamic checks against things this project already controls. **Egress IP differs from the
publisher's on a live check** genuinely cannot be demonstrated without a real, working proxy
divergent from the home IP; this phase should ship the refusal-shaped harness now (mirroring the
project's own `CreditBalanceUnavailable` idiom: no fallback, no cached value, no silent "probably
fine") and let the live assertion activate the moment the operator buys one. REQ-017's "malformed"
case needs a strict, schema-driven definition rather than a vibe, and a self-healed selector must
never be trusted on its own say-so — it must be re-run and validated against the same schema that
flagged the original failure before it is ever persisted to the selector store.

**Primary recommendation:** Sequence the phase so the two operator-blocked items (proxy purchase,
live block-rate measurement) sit at the end, not the start. Build Creative Center ingestion +
YouTube ingestion + outlier scoring + five-layer tagging + digest assembly first (zero operator
dependency, testable entirely against captured fixtures). Build the nodriver/Camoufox scraper
worker and REQ-013's non-proxy checks second. Treat Google Trends as an isolated, optional module.
Leave the live egress-IP proof and the SPIKE-003 block-rate measurement as the last, explicitly
operator-gated task.

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| TikTok Creative Center ingestion | API / Backend | — | Public JSON/HTML fetch over `httpx`, no login for basics, no browser — same trust tier as the YouTube client, not the scraper |
| YouTube Data API v3 ingestion | API / Backend | — | Official REST API, API-key auth, quota-bound, no identity-isolation concern |
| Google Trends ingestion | API / Backend (isolated egress) | Scraper Worker | A hand-rolled undocumented JSON endpoint, not a rendered page — lighter than full browser automation, but unstable enough to route through the research identity's egress rather than the orchestrator's own, since a block here should not touch anything publish-adjacent |
| Competitor profile/post scraping (TikTok, Instagram) | Scraper Worker (separate process) | — | REQ-013 mandates a dedicated browser profile, its own proxy egress, and a recycled context — structurally cannot share the orchestrator process or its network identity |
| Selector store + LLM self-heal | API / Backend | — | Deterministic selectors execute inside the scraper worker; the repair call is a bounded, budgeted `run_structured_call` from the orchestrator's sanctioned entrypoint — a model call, not a browser action |
| Outlier scoring / five-layer tagging / trend velocity | API / Backend | Database / Storage | Pure computation over already-scraped rows; reads/writes `competitor_posts`, `trend_signals` |
| Weekly digest assembly | API / Backend | Notification (Telegram) | Composes `research_findings` into an operator-readable message; reuses the existing `NotificationPort`, no new tier |
| Identity isolation enforcement | Scraper Worker (runtime) | Database / Storage (config) | The floor/allowlist values (proxy config, credential-scrub rules) live in `config/invariants.yaml` per REQ-008; the check itself runs inside the worker process at every job |

## Standard Stack

### Core

| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| nodriver | 0.50.3 | Primary scraper: drives Chrome directly over CDP, no Playwright fingerprint | Benchmark leader (28/31 "OK") among seven tools tested against 31 hardened targets `[E, SPIKE-003]`; official successor to undetected-chromedriver. **Requires the Python 3.14 encoding patch — see Common Pitfalls #1.** |
| camoufox | 0.5.5 | Diversity fallback scraper: Firefox fork with C++-level fingerprint spoofing | Different detection surface (Gecko, not Chromium/CDP) than nodriver, which is the whole point of a fallback `[V, camoufox README via SPIKE-003]` |
| google-api-python-client | 2.200.0 | YouTube Data API v3 client | The official Google client library `[CITED: developers.google.com/workspace/docs/api/quickstart/python]`, confirmed on this session's live `pip index versions` |
| beautifulsoup4 | 4.15.0 | Deterministic selector-first extraction at steady state | The brief's own recommended pattern (§A2 step 2: "Run those selectors deterministically (BeautifulSoup/lxml)") `[V]` — cheap and fast versus an LLM call per page |
| lxml | 6.1.3 | Fast HTML parser backing BeautifulSoup, and XPath support | Pairs with bs4; XPath is needed because CSS selectors alone can't express every extraction the brief anticipates |
| httpx | 0.28.1 (already pinned, Phase 1) | HTTP client for Creative Center, YouTube, and Google Trends calls | No new dependency — already this project's standard HTTP client `[VERIFIED: requirements.txt:12]` |

### Supporting

| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| zendriver | 0.16.0 | Maintenance fallback if nodriver's single-maintainer, restricted-issue-tracker profile materializes into an actual stall | ~~**Do not adopt as primary without resolving the AGPL-3.0 question first**~~ — **corrected 2026-09-04 (D-52):** nodriver is AGPL-3.0 too, and AGPL is accepted. Not adopted, on redundancy grounds only (see Open Questions #3) |
| pydantic | 2.13.4 (already pinned, Phase 1) | Schema validation gate for every extracted value | Already the project's structured-output standard; this is what makes REQ-017's "malformed" case checkable rather than judgment-call |

### Alternatives Considered

| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| nodriver | Patchright (Playwright fork, `channel=chrome`) | Weaker in the cited benchmark (25/31) but a more actively maintained mainstream fork; worth reconsidering only if nodriver's single-maintainer risk actually materializes |
| DIY Google Trends (hand-rolled endpoint) | Glimpse or a similar paid Trends API | Removes an ongoing "undocumented endpoint" maintenance liability at real monthly cost; the brief itself frames this as acceptable ("treat as a small maintenance item or use a cheap maintained scraper") `[V]` |
| DIY Instagram scraping | ScrapeCreators (~$47/25,000 non-expiring credits) or CreatorCrawl (~$29/mo) | The brief's own "pragmatic hedge" `[M]`: DIY for TikTok (Creative Center covers most of it free anyway), a small vendor credit pack as fallback specifically for Instagram, which has the fastest-rotating internals and the most anti-bot friction |

**Installation:**
```bash
pip install nodriver==0.50.3 camoufox==0.5.5 google-api-python-client==2.200.0 \
            beautifulsoup4==4.15.0 lxml==6.1.3
# zendriver==0.16.0 only if adopted per the AGPL-3.0 decision in Open Questions #3
```

**Version verification:** All five package/version pairs above were confirmed live against the
PyPI index in this session (`pip index versions <pkg>`, run 2026-09-04) — nodriver, camoufox, and
zendriver match SPIKE-003's own 2026-09-02 measurement exactly, so no drift occurred in the
intervening two days `[VERIFIED: pip index versions, this session]`.

## Package Legitimacy Audit

> **Environment limitation, stated rather than silently skipped:** the `gsd-tools`
> `package-legitimacy check` seam was not found in this environment (no `gsd-core/bin` directory,
> no `gsd-tools` on PATH). The verdicts below are manually reasoned from publicly known signals
> (registry age, maintainer identity, GitHub presence) rather than produced by the automated tool.
> Per this phase's own instructions and Phase 3's precedent (03-01 Task 1's blocking-human
> checkpoint), **every new package below must still be gated behind a `checkpoint:human-verify`
> task before install** — the tool being unavailable does not exempt this phase from that gate,
> it removes one layer of automated corroboration.

| Package | Registry | Age | Downloads | Source Repo | Verdict | Disposition |
|---------|----------|-----|-----------|-------------|---------|-------------|
| nodriver | PyPI | Multi-year (successor of undetected-chromedriver, itself multi-year) `[E, SPIKE-003]` | High (project already vetted this in SPIKE-003 as a real, widely-used tool, not a hallucination) | github.com/ultrafunkamsterdam/nodriver | OK, with a caveat | Approved pending human sign-off — single-maintainer / restricted-issue-tracker profile already flagged by SPIKE-003 as a maintenance risk, not a legitimacy risk |
| camoufox | PyPI | Multi-year | Moderate-high, active project | github.com/daijro/camoufox | OK | Approved pending human sign-off |
| zendriver | PyPI | ~1–2 years (fork of nodriver) | Moderate | github.com/cdpdriver/zendriver | OK, license flagged | Approved pending human sign-off AND the AGPL-3.0 decision (Open Questions #3) — do not install until that decision is made if adopted |
| google-api-python-client | PyPI | Long-standing (Google's own org) | Very high | github.com/googleapis/google-api-python-client | OK | Approved pending human sign-off |
| beautifulsoup4 | PyPI | Long-standing (one of the most widely used Python packages) | Very high | Launchpad / crummy.com (pre-GitHub project, well known) | OK | Approved pending human sign-off |
| lxml | PyPI | Long-standing | Very high | github.com/lxml/lxml | OK | Approved pending human sign-off |

**Packages removed due to `[SLOP]` verdict:** none.
**Packages flagged as suspicious `[SUS]`:** none by the automated criteria this session could
apply manually — but see the environment-limitation note above; the planner must still insert the
human checkpoint rather than treating this table as a substitute for it.

## Architecture Patterns

### System Architecture Diagram

```
                      Scheduler (APScheduler, existing)
                                  |
                         trigger: research stage
                                  |
                +-----------------+------------------------------+
                |                 |                               |
     [No-login / API tier]   [No-login / API tier]      [Isolated egress tier]
     TikTok Creative Center   YouTube Data API v3         Google Trends
     (httpx, no browser)      (httpx, API key)           (httpx, hand-rolled
                |                 |                        endpoint, own egress)
                +--------+--------+------------+------------------+
                         |                     |
                         v                     v
              research_findings /   [Scraper Worker -- SEPARATE PROCESS]
              trend_signals rows     dedicated browser profile, proxy egress,
                         |            nodriver primary / Camoufox fallback
                         |            recycled every N jobs, 1-2 concurrent contexts
                         |                     |
                         |          selector-first extraction (BeautifulSoup/lxml)
                         |                     |
                         |            +--------+--------+
                         |            |                 |
                         |     extraction OK     extraction empty/malformed
                         |            |                 |
                         |            |         [self-heal path]
                         |            |         run_structured_call (budgeted, one shot)
                         |            |         -> proposed selector
                         |            |         -> RE-RUN against triggering page
                         |            |         -> validate output against SAME schema
                         |            |         -> only then persist to selector store
                         |            |         -> log heal event
                         |            v                 v
                         |     competitor_posts rows (outlier_score, tags_json)
                         |            |
                         +------------+
                                      v
                     scoring.py: outlier score, five-layer tagging,
                     pattern confidence, trend velocity (rising/peak/saturated)
                                      |
                                      v
                     digest.py: weekly per-asset digest assembly
                                      |
                                      v
                     NotificationPort.page() -> Telegram (existing adapter)
```

Identity isolation (REQ-013) is enforced *inside* the Scraper Worker box: it never shares a
process, browser profile, or egress path with `publish/orchestrator.py`, which continues to run in
the main orchestrator process on the home IP, exactly as it does today.

### Recommended Project Structure

```
research/                         # API-tier package, parallel to generation/, matching the
│                                  # project's established flat top-level convention (NOT
│                                  # brief §B6's tools/research/ — Phase 1-3 already flattened
│                                  # generation/, connectors/, publish/, metrics/ this way)
├── creative_center.py            # TikTok Creative Center HTTP client (no login, no scraping)
├── youtube.py                    # YouTube Data API v3 client
├── trends.py                     # Google Trends hand-rolled endpoint client, fail-closed
├── selectors.py                  # per-page-template selector store + extraction schemas
├── selector_heal.py              # LLM self-heal: run_structured_call caller, validate-before-persist
├── scoring.py                    # outlier score, five-layer tagging, pattern confidence, velocity
├── digest.py                     # weekly per-asset digest assembly
└── identity.py                   # REQ-013 mechanical checks: egress IP diff, profile scan, env scrub

worker_scraper/                   # a SEPARATE PROCESS per Brief §B6 / CLAUDE.md — open question
│                                  # on exact process/service boundary, see Open Questions #1
├── __main__.py                   # entrypoint; polls a Postgres-backed queue (NOT Celery/Redis)
├── profile.py                    # throwaway per-run browser profile (nodriver / Camoufox)
├── proxy.py                      # residential proxy config, fail-closed if unset (REQ-013)
└── tiktok.py / instagram.py      # per-platform scrape routines using research/selectors.py
```

### Pattern 1: Selector-first extraction with validate-before-persist self-heal

**What:** Cache a CSS/XPath selector per page template. Run it deterministically. On empty OR
malformed output, call the LLM once (budgeted), get a candidate selector, re-run it against the
**same page that triggered the failure**, validate the result against the **same schema** that
flagged the original failure, and only persist the new selector if validation passes.

**When to use:** Every extraction path in `worker_scraper/`.

**Example** (schema-first, following this project's own Pydantic-everywhere convention):

```python
# research/selectors.py
from pydantic import BaseModel, Field, PositiveInt

class CompetitorPostExtract(BaseModel):
    """What a successful extraction of one competitor post must look like.

    A value that fails THIS model is "malformed but non-empty" under REQ-017 --
    e.g. a selector that now resolves to a nav-menu link instead of a view count
    will produce a `views` field that is not a PositiveInt, and this model is
    what turns that into a checkable failure rather than a silent bad number.
    """
    views: PositiveInt
    caption: str = Field(min_length=1)
    posted_at_iso: str

# research/selector_heal.py
from orchestrator.agent_stage import run_structured_call  # the SANCTIONED second caller
from pydantic import BaseModel

class SelectorFix(BaseModel):
    selector: str
    selector_kind: str  # "css" | "xpath"
    rationale: str

def heal_selector(page_html: str, template_id: str, schema_name: str) -> SelectorFix:
    """One bounded, budgeted call. Raises if the model never answers -- see
    orchestrator/agent_stage.py:277-293 for why this function must raise rather
    than return a sentinel the caller could mistake for success."""
    return run_structured_call(
        prompt=f"The extraction selector for template {template_id!r} is "
               f"returning empty or malformed data. Page HTML:\n{page_html[:8000]}",
        schema=SelectorFix,
        max_budget_usd=0.05,
    )

def validate_and_persist(candidate: SelectorFix, page_html: str,
                          extract_fn, schema: type[BaseModel]) -> bool:
    """Never trust the LLM's selector on its own say-so. Re-run it against the
    SAME page and validate against the SAME schema before it becomes trusted."""
    try:
        extracted = extract_fn(page_html, candidate.selector, candidate.selector_kind)
        schema.model_validate(extracted)  # raises on malformed, same as the trigger
    except Exception:
        return False  # do NOT persist; log the rejected candidate and escalate
    # persist candidate.selector to the selector store, log the heal event
    return True
```

This mirrors `orchestrator/agent_stage.py`'s own reasoning for why `run_structured_call` raises
rather than returning `None` on failure `[VERIFIED: orchestrator/agent_stage.py:286-293]`:
*"A gate has no such row to write to, and the caller MUST NOT be able to mistake a failed call for
a pass."* The identical property applies to a self-heal call.

### Pattern 2: Fail-closed research configuration, matching the project's existing idiom

**What:** Any research-specific governance number (minimum-n floor, rate-limit cadence,
evidence threshold) lives in `config/invariants.yaml`, `null` by default, refusing rather than
guessing.

**Example**, following the exact pattern already read this session:

```yaml
# config/invariants.yaml -- addition, matching the existing null=fail-closed idiom
# [VERIFIED: config/invariants.yaml:155-181 shows the identical pattern for
# higgsfield_credit_reserve_floor: "null is FAIL-CLOSED. Every generation stage
# launch is refused until an operator writes a number here."]
competitor_median_min_n: null   # minimum in-window posts before a competitor's
                                 # median view count is trusted as an outlier-score
                                 # denominator; null refuses to compute a score
                                 # rather than dividing by a noisy 2-post "median"
```

```python
# config/settings.py -- addition, matching get_credit_reserve_floor's own shape
# [VERIFIED: config/settings.py:155 `def get_credit_reserve_floor() -> Decimal:`]
def get_competitor_median_min_n() -> int:
    value = load_invariants().get("competitor_median_min_n")
    if value is None:
        raise ResearchConfigNotSet(
            "competitor_median_min_n is unset -- outlier scoring refuses rather "
            "than trusting a noisy small-n median. An operator must set this."
        )
    return int(value)
```

### Pattern 3: REQ-013's two proxy-independent checks, buildable today

**What:** The env-token-absence and browser-profile-credential-absence checks need nothing this
project doesn't already have.

```python
# research/identity.py
import os

PUBLISHING_SECRET_MARKERS = ("ZERNIO_API_KEY", "TIKTOK_", "META_", "SUPABASE_SERVICE_")

def assert_no_publishing_token_in_env() -> None:
    """REQ-013 clause 3. Static/dynamic: run at worker_scraper startup."""
    leaked = [k for k in os.environ if any(k.startswith(m) for m in PUBLISHING_SECRET_MARKERS)]
    if leaked:
        raise IdentityIsolationViolation(
            f"scraper process environment carries publishing-adjacent keys: {leaked}"
        )

def assert_profile_has_no_business_credential(profile_dir: "Path") -> None:
    """REQ-013 clause 2. Scan the THROWAWAY browser profile after a session for
    any cookie domain matching a business account handle. Buildable and testable
    with zero proxy -- this only needs the profile directory this project already
    creates per-run."""
    ...
```

The egress-IP-divergence check (clause 1) needs a real proxy and is deliberately **not** shown
here in a form that pretends to work without one — see Environment Availability and Code
Examples below for the fail-closed shape it should take instead.

### Anti-Patterns to Avoid

- **Trusting an LLM-repaired selector without re-validating its output.** This is the exact hazard
  REQ-017 criterion 2 names: "a malformed-but-non-empty response also triggers heal rather than
  being ingested" — the self-heal path itself must not become a second way to ingest garbage.
- **Sharing one browser profile or process between research and publishing.** REQ-013 forbids it
  outright, and the `browser` publishing adapter was already rejected in Phase 2 for the identical
  reason (`.planning/HANDOFF.md`: *"Collapses REQ-013 identity isolation... automating a logged-in
  revenue account is exactly that surface"*).
- **A banned-hashtag blocklist, hardcoded hook-timing percentages, or "account warming" logic.**
  All three are `[F]` folklore, explicitly excluded in CLAUDE.md and `REQUIREMENTS.md`'s Out of
  Scope table. Do not encode any of them, even as a "soft" heuristic.
- **Computing an outlier score from a competitor with too few historical posts.** A 2-post
  "median" is not a median. Apply an explicit minimum-n floor (Pattern 2 above) and a distinct
  `insufficient_history` outcome rather than a fabricated number — mirroring
  `CreditBalanceUnavailable`'s own refusal-not-a-default design
  `[VERIFIED: generation/higgsfield_cli.py:136-146]`.

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| CSS/XPath extraction after page render | A bespoke regex-over-HTML parser | BeautifulSoup + lxml | The brief's own recommended pattern `[V]`; regex-over-HTML is a maintenance trap every professional scraper avoids |
| Anti-detect browser fingerprinting | A custom stealth-patched Playwright/Puppeteer | nodriver (primary) / Camoufox (fallback) | Detection now happens at the automation-protocol layer; a hand-patched Playwright still carries the detectable CDP handshake `[E]` |
| A job queue for the scraper worker | Celery / Redis / any message broker | A Postgres-backed polling table matching `pipeline_runs`/`pipeline_stages`'s own crash-resume pattern | Explicitly rejected in Brief §B4 and restated in CLAUDE.md; the project already has a durable, tested primitive for exactly this |
| Google Trends "official" access | A scraped/guessed private endpoint treated as a stable contract | The hand-rolled two-step JSON endpoint, wrapped in the same fail-closed/degrade shape as `CreditBalanceUnavailable`, with an explicit maintenance-liability comment | `pytrends` proved what happens to an unmaintained wrapper: *"it didn't get blocked—it rotted"* `[CITED: apiserpent.com/blog/pytrends-dead-google-trends-data-2026]` |
| LLM selector self-heal trust | Accepting the LLM's proposed selector because it "ran without error" | Re-run it against the triggering page AND validate the extracted output against the same Pydantic schema that flagged the failure; persist only on validation success | An unvalidated self-heal is a way to silently ingest garbage — REQ-017's own text names this exact hazard |

**Key insight:** every hand-roll temptation in this phase — a bespoke parser, a bespoke stealth
browser, a bespoke queue, a bespoke trust-on-faith self-heal — already has a professional
implementation that closes a specific named failure mode, and CLAUDE.md has independently
pre-rejected two of these categories outright (message-broker queues; banned-hashtag/warming
folklore).

## Common Pitfalls

### Pitfall 1: nodriver's Python 3.14 import fix must be durably applied, not hand-patched once

**What goes wrong:** `pip install nodriver` succeeds silently. `import nodriver` raises
`SyntaxError` at runtime, inside a scheduled unattended job, with no warning at install time.

**Why it happens:** a raw `0xB1` byte with no encoding declaration in `nodriver/cdp/network.py`,
confirmed reproducible on this project's Python 3.14.3 `[VERIFIED: SPIKE-003 README, measured
2026-09-02]`. Upstream issue tracking is fragmented — the project's own SPIKE-003 cites issue
#2293; this session's independent search found a closely related, differently-numbered issue
(#2272, "[nodriver] Python 3.14 support") in the same repository discussing the identical
symptom, and could not fetch either issue's live page to reconcile the numbers (`gh`/authenticated
fetch unavailable in this session). **Treat the exact issue number as unconfirmed `[M]`; treat the
underlying breakage and its one-line fix as confirmed `[V]`, per SPIKE-003's own direct
measurement.**

**How to avoid:** apply the encoding fix in a way that **survives a clean reinstall** — a manual
venv edit does not survive `pip install -r requirements.txt`. Two durable options, neither chosen
here (this is a planning decision, not a research one): (a) a `sitecustomize.py` or import-time
patch that rewrites the file in place at process start, with a test asserting the patch is present
*before* any worker-process import; or (b) vendor a patched wheel/fork the project controls,
matching the precedent already set for `hf.exe` (a vendored binary at an absolute, explicitly
tracked path). **A silent monkeypatch that stops applying after a dependency reinstall is
explicitly worse than the crash it fixes** — CLAUDE.md says so directly about this exact package.

**Warning signs:** any `pip install -r requirements.txt` that reinstalls nodriver from a clean
wheel without re-running whatever applies the patch.

### Pitfall 2: TikTok/Instagram churn breaks selectors on a predictable, known cycle

**What goes wrong:** a selector that worked last week silently returns empty or wrong data this
week.

**Why it happens:** TikTok's frontend changes every 2–4 weeks, its internal endpoints every 4–8
weeks; Instagram rotates GraphQL `doc_id` values every 2–4 weeks as a **deliberate** anti-scrape
measure `[V, Brief §A2]`.

**How to avoid:** selector-first + LLM self-heal + a weekly canary check per target, exactly as
REQ-017 specifies. Never treat "it worked yesterday" as evidence it will work this run.

### Pitfall 3: A fabricated median from too few competitor posts

**What goes wrong:** a brand-new competitor with 2 posts, one of which went viral, produces a
"median" that makes every subsequent post's outlier score meaningless.

**How to avoid:** an explicit minimum-n floor (Pattern 2), with a distinct `insufficient_history`
outcome — not a fabricated number, not a silent skip.

### Pitfall 4: Treating a "success rate" benchmark as a block-rate projection

**What goes wrong:** a plan states or implies "we expect a ~10% block rate" based on the cited
benchmark.

**Why it's wrong:** the 90% figure is a **success** rate across 31 heterogeneous hardened targets
in **one-shot page loads**, not a block rate for TikTok/Instagram under this phase's actual access
pattern (100 paced requests, sustained, weekly). This project's own two targets
(`tiktok-user`, `instagram-post`) were the benchmark's **easy cases** — all seven tools tested,
including vanilla Playwright, scored "OK" on both `[E, SPIKE-003, verified against the primary
source]`. No source anywhere — this session searched independently and found none — publishes a
block rate for this phase's actual conditions.

**How to avoid:** report the live half's own measured numbers when it eventually runs; never carry
the 90% figure into a plan as an expectation.

### Pitfall 5: Meta's Ad Library and Content Library are dead ends for this phase's use case

Ad Library returns competitor **ad** creative with spend/impressions as ranges only, and
**explicitly does not include organic posts** `[V, Brief §A2]`. Meta Content Library is
academic/nonprofit-only via ICPSR `[V]`. Neither serves REQ-013's organic-competitor-post use
case — do not plan around either as a data source for this phase.

## Code Examples

### The `run_structured_call` contract the self-heal path must use

```python
# orchestrator/agent_stage.py:251-259 -- quoted verbatim, this is the exact
# signature the self-heal path calls into.
def run_structured_call(
    prompt: str,
    schema: type[BaseModel],
    *,
    system_prompt: str | None = None,
    model: str | None = None,
    max_budget_usd: float | None = None,
    query_fn: Callable[..., Any] | None = None,
) -> BaseModel:
```
`[VERIFIED: orchestrator/agent_stage.py:251-259]` This is the **sanctioned second caller** of the
SDK's `query` entrypoint — `qa_gates.py` established the precedent in Phase 3 rather than widening
`tests/test_permission_discipline.py`'s "query lives in exactly one module" tripwire
`[VERIFIED: .planning/phases/03-generation-pipeline/03-01-SUMMARY.md, "Two existing guards fired"
section]`. The self-heal path must import this function, not `claude_agent_sdk.query` directly.

### The fail-closed refusal shape REQ-013's egress-IP check should follow

```python
# generation/higgsfield_cli.py:136-146 -- quoted verbatim, the pattern to mirror
class CreditBalanceUnavailable(HiggsfieldCLIError):
    """
    The live credit balance could not be read.

    A distinct type, and the distinction is the whole point. "The vendor says
    120 credits remain" and "we could not ask the vendor" are different facts,
    and only one of them authorises spending. Collapsing them -- returning a
    default, a cached figure, or `None` that a caller compares with `or 0` --
    turns an unreachable vendor into "plenty of credits", which is the exact
    inversion `db/spend_guard.py` refuses to make for the USD cap.
    """
```
`[VERIFIED: generation/higgsfield_cli.py:136-146]` The egress-IP-divergence check should raise an
equally distinct `EgressIsolationUnverifiable` (no proxy configured / proxy unreachable) rather
than defaulting to "assume isolated" — the exact inversion this docstring already warns against,
applied to a different resource.

## State of the Art

| Old Approach | Current Approach | When Changed | Impact |
|--------------|------------------|---------------|--------|
| `pytrends` | Archived, read-only; hand-rolled endpoint or a paid vendor | 2025-04-17 `[V]` | Any code importing `pytrends` is dead on arrival — it is not merely rate-limited, it is unmaintained against a moving target |
| Vanilla Playwright / stealth-patched Playwright for anti-detect scraping | nodriver (direct CDP) / Camoufox (Firefox-based) | ~2025–2026, per the cited May-2026 benchmark `[E]` | Detection moved to the automation-protocol layer; JS-level stealth patches on top of Playwright/Puppeteer no longer suffice on their own |
| Instagram logged-out hashtag/keyword search | Removed entirely, still gone | 2024 `[V]` | Keyword/hashtag discovery on IG is unavailable logged-out; TikTok Creative Center + YouTube must carry cross-platform trend proxying instead |
| Camoufox described as stalled ("a year gap in maintenance due to a personal situation") | Resumed active development; project ownership/stewardship reported moving toward a team (Clover Labs) rather than the sole original maintainer | 2026-08 onward `[M]` — see Assumptions Log A1 | Somewhat lowers, but does not eliminate, the single-maintainer risk SPIKE-003 flagged for both nodriver and Camoufox |

**Deprecated/outdated:** `pytrends` (archived, do not use); `rebrowser-playwright` (unmaintained
since Sept 2024 and the weakest score in the cited benchmark anyway — not worth adopting even as a
fallback).

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | Camoufox's stewardship moving toward "Clover Labs" and continued active maintenance | State of the Art | Sourced from web-search snippets of uncertain authority, not fetched from the primary repo this session. If wrong, SPIKE-003's "single maintainer, one person deep" framing still fully applies and nothing structurally changes — but the planner should not lean on this as a confirmed maintenance de-risking |
| A2 | Recommended minimum-n floor (~10 in-window posts) before a competitor's median-views denominator is trusted for outlier scoring | Architecture Patterns / Common Pitfalls #3 | The brief only sets a 5–10-example floor for *pattern* trust, not the median denominator itself. Too low a floor produces noisy scores for small competitors; too high starves the exact new/small accounts the metric exists to surface. Needs operator/planner confirmation, not treated as sourced fact |
| A3 | Recommended trailing window for competitor outlier-score computation, matching REQ-020's trailing-90-day convention for consistency | Common Pitfalls #3 | Not independently sourced for research context specifically — borrowed from a different phase's requirement for consistency. A shorter/longer window changes what counts as "recent" for the baseline |
| A4 | The scraper worker's process/service boundary (a second Python process polling a DB queue vs. a second NSSM service vs. an orchestrator-launched subprocess) | Architecture Patterns / Open Questions #1 | This is a design recommendation, not confirmed against existing precedent — Phases 1–3 have no second long-running process today. Picking wrong commits the operator to maintaining an unfamiliar operational shape |
| A5 | The specific validate-before-persist mechanics for a self-healed selector (re-run against the triggering page + schema-validate before persisting) | Architecture Patterns Pattern 1 | Original design reasoning, grounded in general LLM-self-heal literature found via web search (Kadoa, dev.to writeups), not a single authoritative source. A subtly different validation gate could still admit a plausible-but-wrong selector |
| A6 | Package-legitimacy verdicts for nodriver, camoufox, zendriver, google-api-python-client, beautifulsoup4, lxml | Package Legitimacy Audit | The automated `gsd-tools` legitimacy-check seam was unavailable in this environment; verdicts are manually reasoned. A supply-chain risk signal the automated tool would have caught could be missed — MUST be human-verified before install, per Phase 3's own precedent |
| A7 | TikTok Creative Center's rate limits | Open Questions #2 | No documentation of any rate limit was found this session for the no-login basic-browsing surface. An unthrottled polling cadence could trigger a block despite this being the phase's "safe," no-scraping source |

**If this table is empty:** N/A — it is not empty. Every item above needs explicit confirmation
before being treated as a locked decision.

## Open Questions

1. **What process/service boundary hosts `worker_scraper`?** A second long-running Python process
   polling a Postgres queue, a second NSSM service, or something launched/monitored by the
   existing orchestrator? Phases 1–3 have no precedent for a second persistent process — CLAUDE.md
   and the brief both say "separate worker process," but not how it is supervised on this
   single-desktop, LocalSystem-service deployment. Recommendation: decide this explicitly in
   planning rather than let an executor improvise it.
   > **RESOLVED (plan 04-03):** orchestrator-launched subprocess per job batch with an
   > allowlist-constructed environment — no second service, no polling daemon; durability stays in
   > `pipeline_runs`/`pipeline_stages` on the orchestrator side. Rationale recorded in 04-03's
   > objective.

2. **Does TikTok Creative Center publish or imply any rate limit for the no-login surface?**
   Nothing was found this session beyond "free and open... no login needed for basics." Recommend
   an operator-conservative default cadence (e.g., once per day per asset) until a real limit is
   observed, and treat any 429/403 response as the actual discovery mechanism — mirroring the
   project's own D-45 precedent (parse and honor whatever rate-limit signal a response carries,
   rather than assuming one exists or doesn't).
   > **RESOLVED (plan 04-01):** as recommended — once-daily cadence constant, proactive
   > 429/Retry-After honoring per D-45, backoff tested.

3. **Zendriver's AGPL-3.0 license.** CLAUDE.md states explicitly: *"this is a licensing decision
   this project has not made."* Surfaced here, not resolved — per the phase's own explicit
   instruction not to decide it in research.
   > **SUPERSEDED BY D-52 (operator, 2026-09-04), recorded at 04-01 execution.** The premise was
   > wrong: `nodriver` — this phase's PRIMARY scraper — is ALSO AGPL-3.0, verified against PyPI's
   > `license` metadata for 0.50.3 and GitHub's licence API for `UltrafunkAmsterdam/nodriver`.
   > SPIKE-003's "nodriver's more permissive licensing" was asserted without checking. D-52
   > ACCEPTS AGPL for this project (internal tooling, never distributed, no third-party network
   > interaction) and keeps nodriver primary. **Consequence: zendriver may no longer be excluded
   > on licence grounds** — it is excluded on redundancy, argued on its own terms.
   >
   > *(Original resolution, retained for the record:)*
   > **RESOLVED: deliberately deferred to operator.** zendriver is neither approved nor installed
   > (04-01 Task 1 records it flagged-not-decided; 04-03 carries a MUST-NOT-install prohibition
   > until the AGPL decision is made).

4. **When does the operator buy a residential proxy, and from which provider?** SPIKE-003's live
   half has still not run. This phase's task ordering should not block on it (see Environment
   Availability) — the proxy-dependent work should be the last task, not a blocking first one.
   > **RESOLVED: deliberately deferred to operator.** Plans 04-03/04-06 ship the fail-closed
   > refusal harness (`EgressIsolationUnverifiable`) with skip-marked live tests whose skip
   > reasons are themselves asserted; the purchase converts them to live assertions with zero
   > code change. Declared as `user_setup` in both plans.

5. **Is Google Trends worth building for v1 at all**, given the brief's own framing of it as "a
   small maintenance item"? Consider shipping the phase without it — TikTok Creative Center +
   YouTube may be sufficient trend coverage for the first real cycle — and revisiting Trends only
   if a concrete gap shows up in practice, rather than building a fragile module against a
   near-certain-to-break undocumented endpoint speculatively.
   > **RESOLVED (plan 04-05):** built, but as an isolated optional module that is structurally
   > load-bearing for nothing (an AST scan proves zero consumers), degrades to `TrendsUnavailable`
   > on any deviation, and refuses to run at all without an isolated research egress — so it is
   > dormant until the proxy purchase and criterion 5 never depends on it.

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| Residential proxy subscription | REQ-013 criterion 1 (live egress-IP divergence), SPIKE-003's live measurement half, any actual scraping run | ✗ | — | Build and test the fail-closed refusal harness now (mirroring `CreditBalanceUnavailable`); defer the live divergence assertion and the block-rate measurement to a `pytest -m slow`/manual step until purchased |
| TikTok-for-Business login (optional) | Full Top Ads database depth (retention curves beyond the free surface) | ✗ | — | Ship against the no-login subset (Trends, basic Top Ads, hashtag/keyword browsing) first; treat full Top Ads depth as a stretch goal |
| Chrome/Chromium (for nodriver) | nodriver | Not checked this session — this environment cannot launch a browser to verify | — | Verify at plan/execution time per nodriver's own install-check convention (a `health_check()`-style startup probe, matching `generation/higgsfield_cli.py:377-406`'s precedent for the vendored `hf.exe` binary) |
| A second long-running process/service for `worker_scraper` | REQ-013's process isolation | Not yet decided | — | See Open Questions #1 |

**Missing dependencies with no fallback:** none — every gap above has either a stated fallback or
a deferred-but-buildable path.

**Missing dependencies with fallback:** residential proxy (build the harness now, exercise it
later); TikTok-for-Business login (ship the no-login subset first).

## Validation Architecture

### Test Framework

| Property | Value |
|----------|-------|
| Framework | pytest (existing project standard) |
| Config file | `pyproject.toml` `[VERIFIED: pyproject.toml:6-7, markers = ["slow: real-subprocess/network-heavy tests run at wave merge", ...]]` |
| Quick run command | `pytest tests/ -q -m "not slow"` |
| Full suite command | `pytest tests/ -q -m "slow or not slow"` |

### Phase Requirements → Test Map

| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|-------------|
| REQ-013 | Browser profile holds no business-account credential | unit | `pytest tests/test_research_identity.py::test_profile_has_no_business_credential -x` | ❌ Wave 0 |
| REQ-013 | Process env holds no publishing token | unit | `pytest tests/test_research_identity.py::test_no_publishing_token_in_scraper_env -x` | ❌ Wave 0 |
| REQ-013 | Egress IP differs from publisher's on a live check | e2e (slow, requires configured proxy) | `pytest tests/test_research_identity.py::test_live_egress_ip_differs_from_publisher -m slow` | ❌ Wave 0 |
| REQ-017 | A deliberately broken selector triggers self-heal and produces a working replacement | integration | `pytest tests/test_selector_heal.py::test_broken_selector_triggers_heal_and_produces_working_replacement -x` | ❌ Wave 0 |
| REQ-017 | A malformed-but-non-empty response triggers heal rather than being ingested | integration | `pytest tests/test_selector_heal.py::test_malformed_non_empty_triggers_heal_not_ingestion -x` | ❌ Wave 0 |
| REQ-017 | A rejected self-heal candidate (fails re-validation) is never persisted | integration | `pytest tests/test_selector_heal.py::test_invalid_candidate_is_never_persisted -x` | ❌ Wave 0 |
| — | Outlier score formula, minimum-n refusal | unit | `pytest tests/test_scoring.py -x` | ❌ Wave 0 |
| — | Trend velocity staging (rising/peak/saturated), <30-day history degrade | unit | `pytest tests/test_trend_velocity.py -x` | ❌ Wave 0 |

### Sampling Rate

- **Per task commit:** `pytest tests/ -q -m "not slow"`
- **Per wave merge:** `pytest tests/ -q -m "slow or not slow"`
- **Phase gate:** Full suite green before `/gsd:verify-work`

### Wave 0 Gaps

- [ ] `tests/test_research_identity.py` — covers REQ-013 (all three clauses; the live-egress test
      must skip/xfail cleanly, not fail hard, when no proxy is configured — matching the
      fail-closed-but-not-fatal-to-the-suite shape of other operator-gated live tests in this repo)
- [ ] `tests/test_selector_heal.py` — covers REQ-017
- [ ] `tests/test_scoring.py`, `tests/test_trend_velocity.py` — cover the outlier-score and
      velocity formulas, including the minimum-n and <30-day-history refusal paths
- [ ] `tests/fixtures/research/` — captured, verbatim response envelopes for Creative Center,
      YouTube, and (if built) Google Trends, matching the `tests/fixtures/generation/` precedent
      set by Phase 3 for exactly this reason (WINDOWS #4: *"a fake that invents its own shape
      proves nothing"*)
- [ ] Framework install: `pip install nodriver==0.50.3 camoufox==0.5.5
      google-api-python-client==2.200.0 beautifulsoup4==4.15.0 lxml==6.1.3` — gated behind the
      package-legitimacy human checkpoint (see Package Legitimacy Audit)

## Security Domain

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---------------|---------|-------------------|
| V2 Authentication | Yes | YouTube API key stored via the existing machine-scoped DPAPI secret store (`ops/secrets.py`), never in code or `.env` `[VERIFIED: ops/secrets.py header]` |
| V4 Access Control | Yes | `config/invariants.yaml` remains agent-write-denied at the hook layer (REQ-008); any new research threshold added there inherits that protection automatically |
| V5 Input Validation | Yes | Every scraped/API value passes a Pydantic schema before use — this is what makes REQ-017's "malformed" case checkable at all, not a style preference |
| V6 Cryptography | No new surface | No new crypto introduced by this phase |
| V12 Files and Resources | Yes | Scraped competitor data retention follows the brief's own GDPR guidance: aggregate and discard identifiable data once patterns are extracted, no persistent dossiers on named creators `[informational, Brief §A2]` |

### Known Threat Patterns for This Stack

| Pattern | STRIDE | Standard Mitigation |
|---------|--------|----------------------|
| Credential leakage via subprocess/browser-profile logs or exception messages | Information Disclosure | Apply the same `_scrub`/`_fingerprint` idiom already proven in `generation/higgsfield_cli.py:150-186` to any secret touching `worker_scraper`'s environment, stdout, or logs |
| Selector-heal prompt injection: hostile page content is fed to an LLM as part of the self-heal prompt | Tampering / Elevation of Privilege | Constrain the self-heal schema to `{selector, selector_kind, rationale}` only; validate the returned selector against a plain CSS/XPath grammar allowlist (reject `javascript:`, absolute URLs, anything resembling script injection) before it is ever executed |
| A scraped response used to construct a follow-up request URL (SSRF-adjacent) | Tampering | Validate/allowlist domains before any follow-up fetch derived from scraped content |
| Sharing egress/session between research and publishing identities | Spoofing (platform-side IP-clustering treats them as one operator) | REQ-013's structural isolation, enforced in `research/identity.py` at every worker job, not merely at design time |

## Sources

### Primary (HIGH confidence)

- `MEDIA_SYSTEM_BRIEF.md` §A2 "The research engine — what can actually be collected" (read in
  full this session) — TikTok Creative Center, YouTube Data API, Google Trends, identity
  isolation, outlier scoring, five-layer tagging, pattern confidence, trend velocity formulas
- `.planning/spikes/003-scraper-viability/README.md` (read in full this session) — nodriver/
  Camoufox/Zendriver measured import status, the "90% is a success rate, not a block rate"
  correction, AGPL-3.0 flag on Zendriver
- `db/migrations/002_full_schema.sql:125-207` — verbatim `competitors`, `competitor_posts`,
  `research_findings`, `trend_signals` schema
- `generation/higgsfield_cli.py`, `connectors/ports.py`, `connectors/fakes/fake_zernio.py`,
  `orchestrator/agent_stage.py` (read in full this session) — the port/fake/credential-watch/
  sanctioned-second-caller patterns this phase must follow
- `pip index versions` for nodriver, camoufox, zendriver, google-api-python-client,
  beautifulsoup4, lxml — run live in this session, 2026-09-04
- developers.google.com/workspace/docs/api/quickstart/python — official YouTube API client name
  and install instructions

### Secondary (MEDIUM confidence)

- [TikTok Creative Center for Advertisers (2026 Guide)](https://bir.ch/blog/tiktok-creative-center) — no-login basic browsing confirmed
- [pytrends Is Dead: Google Trends Data in 2026 - Serpent API](https://apiserpent.com/blog/pytrends-dead-google-trends-data-2026) — archive date and "rotted, not blocked" framing
- [YouTube API Quota Explained (2026) - OutlierKit](https://outlierkit.com/resources/youtube-api-quota/) and related result pages — `search.list` = 100 units, 10,000/day free tier confirmed across multiple independent secondary sources
- [Kadoa — Introducing Self-Healing Web Scrapers](https://www.kadoa.com/blog/autogenerate-self-healing-web-scrapers) and [dev.to — When the Scraper Breaks Itself](https://dev.to/viniciuspuerto/when-the-scraper-breaks-itself-building-a-self-healing-css-selector-repair-system-312d) — general LLM self-heal validate-before-persist pattern
- [daijro/camoufox GitHub](https://github.com/daijro/camoufox) and related result pages — maintenance status transition, `[M]` per Assumptions Log A1

### Tertiary (LOW confidence)

- Various proxy-pricing aggregator blog posts surfaced during search — deliberately **not**
  repeated as figures here; the brief's own `$2–20/month` order-of-magnitude estimate and
  SPIKE-003's `[M]` tag on proxy pricing stand unchanged by this session's search, which found the
  same class of undisclosed-methodology vendor content the project's evidence discipline already
  excludes

## Metadata

**Confidence breakdown:**
- Standard stack: MEDIUM — nodriver/Camoufox/Zendriver versions and import status are `[V]`
  (measured directly, twice, two days apart); Google Trends has no strong answer to give, by
  design of the situation, not a research shortfall
- Architecture: MEDIUM — REQ-013's non-proxy checks and REQ-017's validate-before-persist pattern
  are grounded in this project's own established idioms (`CreditBalanceUnavailable`,
  `run_structured_call`); the process/service boundary for `worker_scraper` is an open design
  question, not settled research
- Pitfalls: HIGH for the two spike-derived pitfalls (measured this project, this Python, this
  session's registry check); MEDIUM for the general self-heal/median pitfalls (design reasoning,
  not literature-sourced)

**Research date:** 2026-09-04
**Valid until:** ~14 days for the scraping-specific claims (TikTok/Instagram churn is a 2–8 week
cycle, and package/registry state can shift faster than that); ~30 days for the official-API and
schema-grounded claims (YouTube quota structure, `db/migrations` schema) which move far more slowly
