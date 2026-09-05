---
phase: 04-research-engine
audited: 2026-09-05
audited_at_commit: 3435a83
remediated_at_commit: 5237a3b
asvs_level: 1
block_on: high
threats_total: 26
threats_closed: 24
threats_open: 0
verdict: SECURED
---

# Phase 4 — Security audit

**Verdict: SECURED.** 24 of 26 register entries closed, **`threats_open: 0`**. Both open entries were `medium`, below the block threshold, and **both have since been fixed** — along with three unregistered findings, two of which I would have registered at `high`.

Audited against the post-code-review tree (`3435a83`), verification performed at L2 depth: boundary placement checked, and the selector cage probed for bypass with 30 candidates rather than read.

## What `threats_open: 0` does and does not mean here

It means nothing declared-and-absent at or above `high`. It does **not** mean clean, and in this phase the gap between those two readings is unusually wide. **The Deferred Verifications and the three unregistered findings carry the real weight of this audit.**

The reason is structural: **almost nothing in this phase has ever run against the live world.** No browser has rendered a page. No proxy exists. No API key exists. The weekly trigger ships dark. Most of this register is verified against constructed inputs, and the audit says so per-entry rather than letting green tests imply live proof.

## Closed — the load-bearing ones

| Threat | Sev | Why it holds |
|---|---|---|
| **T-04-09** identity isolation | critical | Unproxied scraping structurally refused for **every** target, no override parameter, resolved before the browser is selected. WR-01 verified: `publisher_ip` is now stripped before the emptiness test *and* the equality, so `"1.2.3.4\n"` is no longer divergence — see **DV-1**, this is PARTIAL |
| **T-04-13** selector injection | high | Closed `SelectorFix` schema; `check_selector_grammar` is the **first statement** of `validate_and_persist`, before `load_selector` and before `extract`; no other production path executes a model-produced selector (all `extract(` call sites verified on stored/repaired selectors) — see the cage probe below |
| **T-04-14** heal validates before trusting | high | Re-run against the **same** `page_html` that failed, no fetch seam in the module; schema-identity check against the store before extraction; every failure **raises**, none returns falsy |
| **T-04-10** worker env | high | Allowlist construction, never `os.environ.copy()`; `SPEC_ENV_PREFIX` now enforced; in-worker re-assertion first thing at startup; spec on stdin; values never in the message |
| **T-04-04** evidence threshold | high | `competitor_median_min_n: null` → `ScoringConfigNotSet` on `None` **and** on `<1`; `run_score` lets it **propagate** rather than degrade. REQ-005 refuse-not-default verified |
| **T-04-18** API key | high | `developerKey=None` deliberately; key rides `X-goog-api-key`; `raise … from None` on every path so `HttpError.uri` cannot ride out as `__cause__`; `_scrub` on every refusal body — see **DV-4** |
| **T-04-07** digest traceability | high | `row_id` required with no default on every entry model; **no LLM import or call, AST-enforced**; deterministic renderer. *Declared mitigation present — but see UF-2, which defeated it by a vector the mitigation did not cover* |

**REQ-003 verified out-of-register.** No engagement capability anywhere in `worker_scraper/`: two independent scans (package-wide AST, plus a text scan) and a direct read of all eight worker modules. The browser navigates, waits, reads content, and stops.

**Cage probe (T-04-13).** 30 candidates run against the shipped cage. Correctly refused: `document()`, `id()`, `php:function`, `re:test`, `system-property`, `unparsed-entity-uri`, bare grouping (**refused, not crashed** — CR-01's fix verified), `expression(alert(1))`, `javascript:` and protocol-relative URLs. Correctly admitted: ordinary selectors plus the documented index-grouping exemption. **The accepted set is unchanged.** Two properties worth writing down: the production rule matches the **local name only**, so namespaced calls are stopped *solely* by `_check_compiles` — which holds today because no `FunctionNamespace` is registered anywhere (grep-confirmed) and would stop holding if one were. And a pathological-but-legal XPath is admitted within the 200-char cap — a bounded self-DoS.

## Open at audit — both now fixed

| Threat | Sev | The gap | Resolution |
|---|---|---|---|
| **T-04-02** injected identifiers | medium | The declared mitigation — HTML escaping at the Telegram transport — is real but **at the wrong layer**. Escaping does not touch line structure | Closed by UF-2's fix |
| **T-04-12** profile scan | medium | Deletion present and correct; the register's **second clause, a post-run credential scan, was absent from production**. `assert_profile_has_no_business_credential` had no caller outside tests. Worse, `publishing_identifiers()`'s docstring claimed the worker receives the tuple in its job spec — `_build_spec` never set it. **Documentation standing in for a wire** | Fixed `5237a3b`. Scan runs in `throwaway_profile`'s exit path, before deletion, in its own `try/finally` so a finding cannot buy the profile a reprieve. The fixer also collapsed **two** spec builders into one — the REQ-017 canary hand-rolled a near-copy, so adding the key to the sweep alone would have left the canary scanning an empty list |

## Unregistered findings — all three fixed

**UF-2 — the phase's headline guarantee did not hold. Would register at `high`.**
`TrendEntry.identifier` was an unconstrained `str`, interpolated into a claim line, and the lines are `"\n".join`-ed. A third-party string containing a newline plus a well-formed `[#n]` token **emits an additional two-space-indented line the operator reads as fact**. Traceability is *positional* — a two-space indent **is** a claim — so the shape-checking test passed. The input is attacker-influencable: `hashtagName` comes from TikTok's trending surface and anyone can create a hashtag. The same vector reached the renderer through `outlier.url` and `competitor_name`.

Fixed `b84e729` at the **model boundary**, not the renderer: every free-text field is `SingleLine`, folding C0, DEL, C1 (including NEL), U+2028 and U+2029 to spaces. **A `DigestModel` carrying a line break cannot be constructed**, so a future second consumer inherits the property. Scope is derived — a test walks each pydantic model and fails on any unsanitised `str` slot, and checks its own model list the same way.

**UF-1 — the scrubber redacted the wrong representation. Would register at `high`.**
`split_proxy_credential` percent-**decodes** the password and hands the decoded form to Playwright and CDP; `_scrub` redacted the spec's **verbatim** URL and split *that* userinfo. Measured: with the project's own test credential `s3cr3t%2Dpw`, a worker traceback containing the decoded `s3cr3t-pw` came out **unredacted** — travelling to `log_event`, `log.warning` **and Telegram**. This is CR-03's argv lesson reappearing in the log path: a leak in the other encoding is still a leak. Fixed `e7ac1ee`, both encodings. The `>= 4` floor was **kept and repurposed** rather than dropped — it is now the boundary between blind `str.replace` and a token-anchored `re.sub`, because blind-replacing a one-character username shreds the traceback the scrub exists to preserve.

**UF-3 — the egress check had no production caller.**
What enforced REQ-013 clause 1 was `browser_proxy_for`'s refusal, which enforces *"a proxy is configured"*, **not** *"the egress diverges"*. So the day the proxy is purchased, sessions would open and nothing would ever compare the two IPs — a silent breach at exactly the moment the control is first needed. Fixed `0011269`: wired into `run_scrape` behind the proxy branch, before the canary and the sweep, order asserted off the source as well as behaviourally. **Measured `[V]` 2026-09-05:** `checkip.amazonaws.com` returns a bare IPv4 **with a trailing newline** — precisely the WR-01 defect, stripped at both layers.

Unverifiable and breach both **skip** rather than **fail** the stage, matching `run_scrape`'s documented trade (a failed stage costs the operator the three sections that need no scraper). No browser session opens either way; a measured breach also pages. *If a hard stage failure on `shared_egress_ip` is wanted, that is a one-line change and an operator call.*

## Deferred Verifications

**DV-1 — T-04-09 is PARTIAL, and the partial half is the critical one.** REQ-013 clause 1 is **unmeasured** — no proxy exists. Clauses 2 and 3 are proven. The harness fails closed with `None` on every unmeasured leg, and UF-3 now wires it. **Do not read this row as proof the identities diverge.**

**DV-2 — every line below `_fetch_with_nodriver` / `_fetch_with_camoufox` is UNEXERCISED.** No browser in this project has rendered a page, driven a navigation, honoured a proxy, or blocked a media request. What is measured is narrower: camoufox's binary downloads and returns `--version` exit 0. **Treat the first live run as suspect.**

**DV-3 — `_install_proxy_auth` (CDP 407) is unexercised by construction.** No subscription, so no 407 has ever been answered. It also enables request interception that pauses **every** request; the interaction with `setBlockedURLs` is likewise unexercised. Two unproven mechanisms on the same first live request.

**DV-4 — the YouTube header transport is `[M]`, and the module says so.** `X-goog-api-key` is `[V]` against Google's documentation and unverified against the live API. The design is stronger than scrubbing the URI — the key is never in it — but "the API accepts it in a header" is documentation, not observation.

**DV-5 — the page fixtures are CONSTRUCTED, not captured**, and `__IG_POST_DATA__` is an invented element id. The fixtures' own README is explicit about this. Green extraction tests prove the machinery; they prove nothing about whether `DEFAULT_SELECTORS` matches the real 2026 DOM. **The seeded Instagram selector will very likely fail on first live use** — which is the condition the heal path exists for. This is the WINDOWS #4 shape **disclosed rather than laundered**, so it is a DV and not a defect.

**DV-6 — the Creative Center endpoint is undocumented and was found by reading a minified bundle.** It will move. Fixtures plus the capture manifest make the next move a diff; they do not make the current shape stable.

**DV-7 — Google Trends is inert twice over and has never run.** `DEFAULT_TRENDS_TERMS = ()` and the egress gate refuses without the unpurchased proxy. Note a related unscrubbed path: `research/trends.py` has no `_scrub` equivalent, and `TrendsUnavailable`'s text flows into the rendered digest and onward to Telegram.

**DV-8 — the profile scan is proven only against synthetic profiles.** Well-built — it matches artefacts **by name**, catching DPAPI-encrypted stores a content scan would read as clean, and treats an absent directory as *unreadable* rather than clean — but it has never looked at a real browser's output.

**DV-9 — `nodriver` is AGPL-3.0, accepted by D-52** (operator, 2026-09-04). The licence line the register originally carried was wrong in both directions and is void; zendriver's exclusion now rests on redundancy, not licence. An accepted supply-chain condition, not a verified-clean one.

**DV-10 — the whole weekly path ships DARK.** `research_trigger_enabled: false`. Every threat whose exposure depends on the unattended run has been exercised only by tests and manual invocation. **The trigger flipping to `true` is the event that makes this register live.**

## A note on the fix pass's own tests

Three mutations **survived** and each was a finding about the test rather than the fix:

1. **A one-newline payload left `identifier` GREEN.** The identifier is interpolated mid-line, so one newline only *splits* the real line and the forged half inherits the real row id. **Two** newlines are needed to leave a clean forged line terminated by a chosen token. The first test could not have caught the bug it was written for.
2. **Counting "indented lines carrying a reference" left `url` and `competitor_name` GREEN** — the split leaves one half without the suffix, that half is filtered out, and the forged line lands in the slot the real one vacated. The assertion that holds is the count of lines in the *section*.
3. **A longest-first sort test used a 2-char username**, which takes the anchored branch and cannot match inside a longer word, so reversing the sort was invisible.

18 mutations run in total; all now killed.

## Still to do

1. **Read the first live run carefully.** DV-2, DV-3, DV-5 and DV-6 all resolve or fail there, and a new failure mode was accepted knowingly: a browser holding a file handle at exit makes the profile scan raise `ProfileScanUnreadable` and fail the job.
2. **`assert_profile_has_no_business_credential` does `read_bytes()` on every file** — fine on an empty profile, unmeasured against a real Chrome cache. Worth checking before the proxy lands.
3. **The `04-0N-PLAN.md` threat registers still carry the pre-fix mitigation text** for T-04-02 and T-04-12. Completed phase artifacts were deliberately not rewritten; `.planning/REQUIREMENTS.md` and the code docstrings carry the current truth.
