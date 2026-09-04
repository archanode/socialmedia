---
spike: 003
idea: autonomous-multi-brand-media
name: scraper-viability
type: comparison
validates: "Given nodriver and Camoufox through a residential proxy, when 100 paced requests hit public TikTok and Instagram pages, then the block rate confirms or refutes the cited 90% benchmark for these two targets"
verdict: PARTIAL
related: []
tags: [scraping, nodriver, camoufox, zendriver, proxies, phase-04, req-013, req-017, desk-research]
---

# Spike 003: Scraper viability

Numbered to match `GSD_KICKOFF.md` §6 SPIKE-003, not GSD's own sequential ordering, so the ID
stays stable across documents.

**Status: desk-research half COMPLETE, measurement half NOT RUN.** Verdict `PARTIAL` for the same
reason spikes 001 and 002 were: the remaining half needs something nobody has yet — here, a
residential proxy subscription and a night of paced live traffic. The block-rate question this
spike exists to answer is still open, and no number below pretends otherwise.

Desk research done 2026-09-02. Three findings were **measured on this machine**, not read off a
page; they are marked as such. Everything else is transcribed from the source named, not recalled.

## What This Validates

Given nodriver and Camoufox through a residential proxy, when 100 paced requests hit public TikTok
and Instagram pages, then the block rate confirms or refutes the cited 90% benchmark for these two
targets. Gates Phase 4 (Research engine). Related: REQ-013 (identity isolation — the scraper rides
a residential pool, never the home IP), REQ-017 (selector-first + LLM self-heal).

---

## Read this first: the "90%" is a SUCCESS rate, and our two targets were the benchmark's easy cases

The number the spike statement cites traces to exactly one place, and desk research pinned it down:

> **`[E]` ianlpaterson.com, "Anti-Detect Browser Benchmark 2026", published 2026-05-13, updated
> 2026-08-15.** Seven tools, 31 anti-bot targets in four categories, three independent sweeps in
> one night, headed mode, one residential Mac Studio IP. Success = an "OK" verdict rather than
> blocked or gated. nodriver: 28 OK / 3 gated / 0 blocked. Camoufox: 25 OK / 3 gated / 3 blocked.
> No vendor affiliation disclosed; tools were free or already on hand.

Two corrections this forces on how the spike statement reads:

1. **It is a success rate across 31 heterogeneous hardened targets, not a block rate for TikTok or
   Instagram.** "90% block rate" is a phrase that appears nowhere in the source. The roadmap's
   Spikes table already states this correctly ("28/31 (90%) against hardened targets `[E]`"); the
   one-line spike statement compresses it in a way that invites misreading. Recorded here so the
   misreading stops propagating.
2. **`tiktok-user` and `instagram-post` were among the 31 targets, and ALL SEVEN tools — including
   vanilla Playwright — scored OK on both.** `[E]`, same source. Our two specific targets were the
   benchmark's easy cases for a single headed fetch from a residential IP. The hard cases were
   elsewhere (Google-family and dedicated anti-bot vendors).

So the benchmark does NOT predict our failure mode. It measured one-shot page loads; Phase 4 needs
~100 paced requests per run, sustained weekly, per platform — and **no source found publishes a
block rate for that pattern on these targets**. That is not a research gap I failed to close; it is
the reason the measurement half exists. There is no desk number to confirm or refute — only our own
to establish. The live half should therefore report absolute block rates per target per tool, not a
comparison against 90%.

## Measured on this machine, 2026-09-02 `[V]`

This project runs Python 3.14.3. Each tool was probed in a throwaway venv (deleted afterwards; no
project code touched).

| Probe | Result |
|---|---|
| `pip install nodriver` (0.50.3, latest) | installs — **but `import nodriver` FAILS** |
| the failure | `SyntaxError: Non-UTF-8 code starting with '\xb1'` at `nodriver/cdp/network.py:1345` — a raw 0xB1 byte (`±`) in a generated comment, no encoding declaration |
| one-line fix | inserting `# -*- coding: latin-1 -*-` at the top of that file → **import succeeds on 3.14.3** |
| `pip install camoufox` (0.5.5) → `import camoufox` | **OK on 3.14.3** |
| `pip install zendriver` (0.16.0) → `import zendriver` | **OK on 3.14.3** |

**The brief's primary recommendation does not import on this project's Python, out of the box.**
The breakage was reported upstream in February 2026 (ultrafunkamsterdam/undetected-chromedriver
issue #2293, against 0.48.1) and is still present in the May 2026 release seven months later. The
fix is trivial — a vendored one-line patch or a post-install step — but a trivial bug shipping
unfixed for two releases is itself a data point about maintenance, and Phase 4 puts this library in
an unattended weekly loop. Note also that a Camoufox import succeeding does not mean the browser
runs: `camoufox fetch` downloads the actual browser binary, which was not exercised.

## The tools

### nodriver `[V]` from primary sources except where noted

- The repo states it is "the official successor of the Undetected-Chromedriver python package".
  Drives Chrome directly over CDP — no webdriver, no Selenium. Needs Chrome/Chromium installed;
  otherwise a light pip install. 4.7k stars.
- Latest PyPI release 0.50.3, 2026-05-13. `requires-python >=3.9`; classifiers stop at 3.13 —
  consistent with the measured 3.14 breakage above.
- Single maintainer. Issues on the nodriver repo are restricted; bug reports get routed to the
  undetected-chromedriver tracker. `[M]` (observed via the issue tracker and the fork's claim
  below, not stated by the author anywhere primary).

### Zendriver — the fork the maintenance situation produced `[V]`

- cdpdriver/zendriver states verbatim: *"This package is a fork of `ultrafunkamsterdam/nodriver`,
  created to add new features, compile unmerged bugfixes, and increase community engagement"* and
  *"contributions to the original `nodriver` repo are heavily restricted … several pull requests
  open to fix critical bugs which have been left unaddressed for many months."* That is the fork's
  own framing — it has an interest in nodriver looking unmaintained — but the 3.14 breakage we
  measured is independent corroboration.
- 0.16.0 installs and imports clean on 3.14.3 (measured above).
- **License is AGPL-3.0**, ~~vs nodriver's more permissive licensing~~. **THAT COMPARISON WAS
  WRONG, corrected 2026-09-04.** `nodriver` is **AGPL-3.0 too** — verified from two independent
  sources: PyPI's metadata for 0.50.3 carries the full AGPL text in its `license` field, and
  GitHub's license API returns `spdx_id: AGPL-3.0` for `UltrafunkAmsterdam/nodriver`. So AGPL was
  never the thing that distinguished Zendriver from the decided primary; it was already inside the
  decided stack, and this document previously implied otherwise.

  Camoufox, for the record, is the only permissive option of the three — and its own metadata
  disagrees with itself: PyPI says MIT, `daijro/camoufox` says **MPL-2.0**. MPL-2.0 is file-level
  copyleft, so using it as a library imposes nothing on our code either way, but do not quote the
  MIT claim.

  **D-52, operator, 2026-09-04: AGPL ACCEPTED. `nodriver` stays primary.** Rationale unchanged from
  the paragraph this replaces and it applies to nodriver exactly as it did to Zendriver — internal
  tooling, never distributed, no third party interacting with it over a network, so §13's trigger is
  not met. Note the system DOES modify nodriver (the 3.14 encoding patch), which is what makes this
  a real decision rather than a formality.

  **Consequence: excluding Zendriver on licence grounds is no longer a principled line.** If it stays
  out, that must be on maintenance or redundancy grounds, argued on its own terms — not on a licence
  the primary already carries.
- The live half should run BOTH nodriver (patched) and Zendriver; if their block rates match,
  Phase 4 gets to choose on maintenance and license alone.

### Camoufox `[V]` from primary sources

- A Firefox fork purpose-built as "an open source anti-detect browser built for webscraping & AI
  agents". Fingerprint properties (navigator, screen, WebGL, geolocation, timezone …) are spoofed
  at the C++ implementation level — "undetectable through JavaScript inspection" (repo's claim
  about its own mechanism, so `[M]` as an effectiveness claim, `[V]` as a description of approach).
  This is a genuinely different detection surface from nodriver's Chrome-over-CDP, which is what
  makes it worth keeping as the diversity fallback the brief recommends.
- Driven through the Playwright API (sync and async). Browser MPL-2.0; Python wrapper MIT.
  Windows, Linux, macOS supported. PyPI 0.5.5, 2026-08-18; `requires-python >=3.10,<4.0`;
  imports on 3.14.3 (measured).
- **Maintenance is honest but wobbly, in the repo's own words:** "There has been a year gap in
  maintenance due to a personal situation. Camoufox has gone down in performance … Camoufox is
  currently under active development." Active again (a 0.5.6 beta shipped 2026-09-01), after a
  year-long stall, under a single maintainer. Same structural risk as nodriver, one person deep.

## Block-rate numbers that circulate — a negative result, recorded deliberately

Searches for a published "90% block rate" (or any percentage) for scraping TikTok/Instagram found
**no primary publisher of any such figure**. What circulates instead:

- Proxy and scraping-API vendors publishing "99.x% success rate" self-measurements with no
  disclosed per-target methodology. These are the class of claim the evidence discipline excludes:
  **none of their numbers are recorded in this file, deliberately.** A wrong number gets optimized
  toward; a missing one gets measured.
- **Proxyway** is the one outfit found that publishes proxy performance research with a disclosed
  methodology (annual Proxy Market Research; custom scripts, named targets, response-code +
  page-title success checks). Existence and methodology `[V]` from proxyway.com. Its numbers stay
  `[M]` here for three reasons: it is affiliate-funded, the methodology is shared with vendors in
  advance ("treat the results as their best rather than default configuration" — their caveat), and
  its social-media target set does not isolate TikTok/Instagram block rates under sustained pacing.

## Residential proxies `[M]` — order-of-magnitude only, verify at purchase

Secondary comparison sites converge on a three-tier market: enterprise (Bright Data, Oxylabs)
roughly $4–8+/GB list price, mid-market (Decodo, ex-Smartproxy) roughly $2–3.50/GB, budget
(IPRoyal, DataImpulse) roughly $1–7/GB with pay-as-you-go options. All `[M]`: aggregator numbers,
volume- and promo-dependent, not read off vendor pricing pages for this spike. The brief's
$5–20/month line item is consistent with low-GB research use, but the real driver is **GB consumed
per 100 page loads with media blocked** — a number the live half should record, because it converts
price-per-GB into price-per-research-cycle, which is what REQ-009's cost ledger needs.

## What logged-out pages expose today

Both summaries below come from Scrapfly's technical blog — current (2026-08-10 and 2026-08-28),
code-backed, but written by a scraping-API vendor to sell one. Everything is `[M]` until the live
half reproduces it.

**TikTok** — profile and video pages render logged-out, with full metadata embedded as JSON in a
`__UNIVERSAL_DATA_FOR_REHYDRATION__` script tag (the successor to `SIGI_STATE`). Comments and any
interaction (including scroll-driven pagination) are login-gated in some regions/content types.
Anonymous visitors hit rate limits ("Rate Limit Exceeded" / "Access Denied") after a few requests.
Defenses named: rate limiting, behavioral detection, TLS/header/IP fingerprinting. Separately, the
brief already establishes `[V]` that **TikTok Creative Center needs no scraping at all** and is the
single highest-value research source — the scraper is for competitor profiles/posts, not trends.

**Instagram** — public profiles, posts, reels and comments are reachable logged-out, including via
the GraphQL `doc_id` endpoint. Login-gated: hashtag/keyword browsing (removed from logged-out
access in 2024, still gone — matching the brief `[V]`), current stories, full follower/following
lists. Claimed limits: ~200 requests/hour/IP; datacenter IPs blocked instantly (consistent with the
brief's REQ-013 rationale). The `doc_id` values rotate every 2–4 weeks as deliberate anti-scrape
churn — already `[V]` in REQ-017, and the reason selector-first + self-heal is the design.

The trend across both platforms is progressive closure (Instagram lost hashtags in 2024; Reddit
closed entirely in 2026). Logged-out viability is a **snapshot, not a guarantee** — which is an
argument for REQ-017's self-heal being load-bearing, not optional, and for re-running this spike's
live half if Phase 4 slips by months.

## What desk research CANNOT settle

1. **The block rate itself** — 100 paced requests per target per tool through a residential proxy.
   No published source measures this pattern on these targets. This is the spike.
2. Whether the embedded-JSON extraction paths (`__UNIVERSAL_DATA_FOR_REHYDRATION__`, IG GraphQL)
   actually work from our proxy pool on current page builds, or serve degraded/gated variants.
3. GB consumed per 100 page loads (drives real proxy cost; see REQ-009).
4. Whether Camoufox's post-stall builds hold up in practice — "gone down in performance" is the
   maintainer's own warning.
5. Whether patched-nodriver and Zendriver behave identically against these two targets.

## Next: the measurement half

1. Buy a small residential proxy allotment (any mid-tier provider; this is a measurement, not a
   commitment — do not let the provider choice here harden into Phase 4's provider).
2. Fix the driver first: either vendor the one-line encoding patch for nodriver 0.50.3 on Python
   3.14, or substitute Zendriver — decide and record which before measuring, since the result binds
   to the tool measured.
3. 100 requests per platform per tool — public profile and post pages, realistic pacing (tens of
   seconds between requests, jittered), media blocked, fresh browser profile per REQ-013. Record
   per request: HTTP status, block/gate/OK verdict, whether embedded JSON parsed, bytes consumed.
4. Report absolute block rates per target per tool, plus GB per 100 pages. Compare nodriver vs
   Camoufox (the spike's comparison), and patched-nodriver vs Zendriver (the maintenance question).
5. Verdict: VALIDATED if block rates are low enough that Phase 4's weekly cadence fits inside them
   with headroom; INVALIDATED if either platform effectively blocks paced logged-out access — and
   per the roadmap: *"If SPIKE-001 or SPIKE-003 returns INVALIDATED, stop and report before
   replanning."* An INVALIDATED here reshapes Phase 4 around Creative Center + official APIs +
   paid data, so it is a real branch, not a formality.

---

## Sources

Fetched 2026-09-02 unless noted. Vendor marketing pages with undisclosed methodology are
deliberately excluded from this list.

- <https://ianlpaterson.com/blog/anti-detect-browser-benchmark-patchright-nodriver-curl-cffi/> — the benchmark: methodology, per-target matrix, scores
- <https://github.com/ultrafunkamsterdam/nodriver> — successor claim, requirements
- <https://pypi.org/project/nodriver/> — 0.50.3, 2026-05-13, requires-python, classifiers
- ultrafunkamsterdam/undetected-chromedriver issue #2293 — the Python 3.14 SyntaxError, reported 2026-02-23 (as surfaced in search; direct fetch 404s unauthenticated)
- <https://github.com/cdpdriver/zendriver> — fork rationale verbatim, AGPL-3.0
- <https://github.com/daijro/camoufox> — mechanism, licensing, maintenance warning verbatim
- <https://pypi.org/project/camoufox/> — 0.5.5, 2026-08-18, requires-python
- Local measurement, this machine, 2026-09-02 — Python 3.14.3 venv probes of nodriver/camoufox/zendriver (transcribed in full above)
- <https://scrapfly.io/blog/posts/how-to-scrape-tiktok-python-json> (2026-08-10) — TikTok logged-out surface
- <https://scrapfly.io/blog/posts/how-to-scrape-instagram> (2026-08-28) — Instagram logged-out surface
- <https://proxyway.com/research/proxy-market-research-2026> — the one disclosed-methodology proxy research found
