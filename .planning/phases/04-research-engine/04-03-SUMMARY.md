---
phase: 04-research-engine
plan: 03
subsystem: research
tags: [req-013, identity-isolation, process-boundary, allowlist-env, nodriver, python-314, fail-closed, throwaway-profile, mutation-testing, agpl]
status: complete

requires:
  - phase: 01-foundation
    provides: "config/settings.py REPO_ROOT + ASSETS_DIR; ops/secrets.py machine-scoped DPAPI store and ops/store_secret.py KNOWN registry; tests/test_permission_discipline.py PRODUCTION_PACKAGES drift guard"
  - phase: 03-generation-pipeline
    provides: "db/spend_guard.py CreditBalanceRefusal — the three-outcome, unmeasured-stays-None refusal idiom this plan mirrors; generation/higgsfield_cli.py absolute-path shell=False subprocess + scrubbed-stderr idiom"
  - phase: 04-research-engine
    plan: 01
    provides: "nodriver 0.50.3 / camoufox 0.5.5 approved and pinned at the blocking-human legitimacy checkpoint; D-52's corrected licence record; research/ package and its docstring prohibition on importing a browser driver"
provides:
  - "worker_scraper/: the scraper as a genuinely separate process, holding no orchestrator privilege and proven to hold none at the seam"
  - "worker_scraper/nodriver_patch.py: content-based, idempotent, loudly-failing repair of nodriver's Python 3.14 import breakage, re-applied at every worker start and proven to survive a simulated clean reinstall"
  - "research/identity.py: REQ-013's three checks with the spend_guard refusal family — Violation vs Unverifiable distinguishable, unmeasured values left None"
  - "research/worker_launch.py: allowlist-constructed child environment, spec on stdin, strict result-envelope contract, credential-scrubbed failure messages"
  - "worker_scraper/proxy.py: no proxy => no browser session, for every target, not just platform hosts"
  - "worker_scraper/profile.py: per-run throwaway profile deleted in a finally"
  - "ops/store_secret.py: research_proxy_url registered, so --list reports the machine incomplete until the purchase"
affects: [04-04, 04-05, 04-06, 06-learning-loop]

actuals:
  tokens: 71000
  tasks: 3
  commits: 6

tech-stack:
  added: ["nodriver 0.50.3 (installed, patched)", "camoufox 0.5.5 (installed; browser binary NOT fetched)"]
  patterns:
    - "a third-party defect repaired by CONTENT detection rather than by line number, re-applied at every process start, and never reporting success without verifying the import"
    - "an allowlist-BUILT child environment instead of a scrubbed inherited one — the default is empty and every present name was chosen"
    - "the seam tested from the child's side: pollute the parent process for real and ask the subprocess what it can see"
    - "startup order asserted twice — structurally from the source AST and behaviourally by poisoning two things at once"
    - "an encrypted credential store caught by FILE NAME, because a content scan is structurally blind to DPAPI ciphertext"
    - "a requirement clause that cannot be measured recorded as a SKIP with a named activation secret, never as a pass"

key-files:
  created:
    - worker_scraper/__init__.py
    - worker_scraper/__main__.py
    - worker_scraper/nodriver_patch.py
    - worker_scraper/profile.py
    - worker_scraper/proxy.py
    - research/identity.py
    - research/worker_launch.py
    - tests/test_nodriver_patch.py
    - tests/test_research_identity.py
    - tests/test_worker_launch.py
  modified:
    - requirements.txt
    - ops/store_secret.py
    - tests/test_permission_discipline.py
    - tests/test_no_text_render_bypass.py
    - .planning/REQUIREMENTS.md

key-decisions:
  - "RESEARCH Open Question 1 DECIDED: the scraper is an orchestrator-launched subprocess per job batch — not a second NSSM service, not a long-poll daemon. The deciding reason is not convenience: an allowlist env built at spawn time fails towards isolation, while scrubbing a daemon's inherited environment fails towards leakage"
  - "The nodriver repair is applied at every worker start (04-RESEARCH option (a)) rather than vendored, because it also self-heals after ANY future reinstall, which a vendored wheel does not"
  - "The credential-marker list covers the ORCHESTRATOR'S WHOLE SECRET SURFACE, not only publishing tokens — a worker holding the Supabase service key has not broken REQ-013's letter and has still made the process boundary decorative"
  - "EgressIsolationUnverifiable SUBCLASSES IdentityIsolationViolation (spend_guard's rule), so 'we could not measure' can never escape a handler that catches 'we measured and it is wrong'"
  - "No proxy => the worker refuses to open a browser session for EVERY target, not only platform hosts. STRICTER than the plan text: REQ-013's 'exclusively' has no carve-out, and a carve-out for non-platform hosts is where a CDN or a redirect slips through"
  - "REQ-013 is recorded PARTIAL (2 of 3 clauses). The live egress test SKIPS with a named reason; it is not counted as met"

metrics:
  duration: "~2h"
  completed: 2026-09-04
  suite_before: 1602
  suite_after: 1692
  live_cost_usd: 0.00
---

# Phase 4 Plan 03: Identity isolation and the durable scraper patch — Summary

The scraper became a real process that provably holds none of the orchestrator's secrets, the
library it depends on stopped being one `pip install` away from a silent 3am death, and the one
REQ-013 clause nobody can check yet is recorded as unchecked rather than quietly counted.

## What was built

| Artefact | What it does |
|---|---|
| `worker_scraper/nodriver_patch.py` | Detects nodriver's missing PEP 263 declaration by CONTENT, repairs it, and verifies by actually importing. Runs at every worker start |
| `research/identity.py` | REQ-013's three checks, plus the exception family that keeps "unmeasured" from reading as "fine" |
| `research/worker_launch.py` | Builds the child's environment by allowlist, spawns `python -m worker_scraper` by absolute path, spec on stdin, strict envelope contract |
| `worker_scraper/__main__.py` | Worker entrypoint: entitlement → repair → job, in that order, asserted two ways |
| `worker_scraper/proxy.py` | No proxy configured ⇒ no browser session. For every target |
| `worker_scraper/profile.py` | Per-run throwaway profile, deleted in a `finally` |

## The process-boundary decision (RESEARCH Open Question 1)

**The scraper is an ORCHESTRATOR-LAUNCHED SUBPROCESS per job batch.** Not a second NSSM service,
not a long-poll daemon. Recorded here as the plan directs, with the reasoning that actually decided
it:

1. It satisfies Brief §B6's "separate worker process" with **zero new operational surface** on a
   single-desktop deployment — no second service to install, monitor, restart after a Windows
   Update, or forget on a rebuild.
2. Durability stays where REQ-014 already put it, in `pipeline_runs` / `pipeline_stages`. Scrape
   jobs are idempotent reads, so a run interrupted by a reboot is relaunched rather than resumed. A
   daemon would need its own crash-resume story for nothing.
3. **The isolation argument, which is the real one.** An allowlist env built at spawn time makes the
   child's default environment EMPTY and every present name a deliberate choice. Scrubbing a
   long-lived daemon's inherited environment makes the default EVERYTHING and every absent name a
   thing somebody remembered — and the failure mode of "remembered" is silent.

It also answers who supervises the worker: the same state machine that supervises every other stage.

## REQ-013, split by what a purchase gates

| Clause | Status | How |
|---|---|---|
| 3 — no publishing token in the process environment | **PROVEN** | Tested at the SEAM, not in the builder |
| 2 — no business credential in the browser profile | **PROVEN** | Content scan + encrypted-store name scan; unreadable refuses |
| 1 — egress IP differs from the publisher's, live | **NOT VERIFIED** | Needs a residential proxy nobody has bought. Ships fail-closed; the live test SKIPS |

**Criterion 3 of Phase 4 is therefore PARTIAL — 2 of 3 clauses — and is recorded that way in
`REQUIREMENTS.md`, both at the requirement and in the traceability table.** It is not counted as
met, and the box stays unchecked until the skip becomes a pass.

### Clause 3, proven where it has to hold

The load-bearing test does not inspect `build_worker_env`'s return value and call that a boundary.
It pollutes the **pytest process itself** with a name from every credential family and asks the
**child subprocess** what it can see. That distinction is the whole test: `env=None` inherits, and
`env=None` is what omitting one keyword argument gets you — a builder unit test passes identically
either way.

### Clause 2, and a hole in the plan's own approach

The plan specified content matching: walk the profile, search for configured business domains and
handles. That works for cookie jars and JSON, and it is **structurally blind to the interesting
case**. Chrome's `Login Data` and Firefox's `key4.db` hold passwords encrypted under DPAPI, so a
content scan reads ciphertext, finds no handle, and reports the profile clean while a complete
password store sits in it.

So credential ARTEFACTS are caught by **name**, and presence is the signal. Recorded as deviation
Rule 2 below.

`ads.tiktok.com` is deliberately **absent** from the business-domain list. It is the anonymous
Creative Center surface 04-01 reads with no login at all; listing it would make the research
spine's own legitimate traffic look like a credential leak, and a check that cries wolf on correct
behaviour is a check people learn to ignore. A test pins that absence.

### Clause 1, refused rather than approximated

`check_egress_isolation` returns an `EgressProof` **only when both addresses were actually read and
differ**. Everything else raises, and the two raising outcomes are deliberately different things:

* **`EgressIsolationUnverifiable`** — a leg was never measured (no proxy, unknown publisher
  address, unreadable probe). **The unmeasured address is `None` on the exception, not zero and not
  `""`.** A zero reads as a measurement and this is the absence of one — the distinction 03-06 made
  for `CreditBalanceRefusal.balance` and the one easiest to lose.
* **`IdentityIsolationViolation` with `reason="shared_egress_ip"`** — both addresses were read and
  they are the same. A live breach, and a different instruction to the operator.

`EgressIsolationUnverifiable` **subclasses** `IdentityIsolationViolation`, following
`SpendCapNotConfigured` under `SpendCapExceeded`: every `except IdentityIsolationViolation: refuse`
call site is already correct for the unverifiable case without knowing it exists.

And "no proxy configured" collapses to the worker refusing to build a browser session at all —
never to a soft unverifiable that could read as fine.

### The exact skip reason, which 04-06 and the purchase both key off

`research.identity.NO_PROXY_SKIP_REASON`, emitted verbatim by
`tests/test_research_identity.py::test_live_egress_divergence_through_the_configured_proxy`:

```
REQ-013 clause 1 (live egress divergence) is UNVERIFIED: no residential proxy is stored
under the secrets entry 'research_proxy_url'. Store one with `python -m ops.store_secret
store research_proxy_url` and this check becomes a live assertion with no code change.
Until then REQ-013 is PARTIAL: clauses 2 and 3 are proven, clause 1 refuses fail-closed.
```

`research_proxy_url` is registered in `ops/store_secret.KNOWN`, so `--list` reports the machine
**incomplete** until it is set. That is the honest state and it is deliberately visible.

## The nodriver repair, and proving it is durable

SPIKE-003's defect reproduced exactly on this venv after a fresh install:

```
File ".venv/Lib/site-packages/nodriver/cdp/network.py", line 1345
  #: JSON (<0xB1>Inf).
SyntaxError: Non-UTF-8 code starting with '\xb1' on line 1345, but no encoding declared
```

**The mechanism chosen: applied at process start, not vendored** (04-RESEARCH Pitfall #1, option
(a)). A vendored wheel fixes today's install; a repair that runs at every worker start also
self-heals after *any* future reinstall, which is the failure this whole exercise is about.

Three properties, each with its own test:

* **Content-based detection.** A file is defective exactly when CPython would refuse it: bytes that
  are not valid UTF-8, with no PEP 263 declaration on line 1 or 2. Nothing keys on line 1345 or on
  the filename — the generated file's offsets drift with every upstream regeneration, and a
  detector pinned to a line number stops detecting *silently*.
* **Idempotent.** Two passes leave exactly one declaration; a file already declaring an encoding is
  untouched.
* **Never a silent success.** The repair verifies by actually importing nodriver. A clean write with
  a broken import raises `NodriverPatchFailed`.

Steady state on this machine now: `inspected: 67, repaired: ()`.

### The reinstall simulation, and why it is written the way it is

`test_a_simulated_clean_reinstall_is_repaired_and_then_imports` operates on the **actually-installed
file**, not a fixture copy:

1. run the repair, to reach the state a worker start produces;
2. strip the declaration from the installed file (exactly what `pip install -r requirements.txt`
   does to a hand patch);
3. **subprocess A**: `import nodriver` → must FAIL with the measured `SyntaxError`;
4. **subprocess B**: `ensure_nodriver_importable()` then `import nodriver` → must SUCCEED;
5. restore the original bytes in a `finally`.

Both import checks run in **fresh interpreters**. In-process, a warm module cache would fake a pass
in both directions. Step 3 is not decoration: without it the test passes just as happily against a
repair that has quietly become a no-op, because nodriver would already be importable — which is
precisely how a monkeypatch stops applying without anybody noticing.

An AST tripwire additionally asserts that **no module under `worker_scraper/` or `research/` imports
a browser driver at file scope**, with a negative control. A module-level `import nodriver` executes
before `main()` can call the repair, so it would crash at import time in exactly the situation the
repair exists to survive.

## Mutation verification — five mutations, all caught, all reverted

| # | Mutation | Result |
|---|---|---|
| (a) | `nodriver_patch`: skip the verify-import step | **3 failed** — `test_a_verification_failure_raises_even_when_the_write_succeeded`, `test_the_default_verification_really_imports_nodriver`, `test_a_clean_utf8_file_is_a_no_op_that_still_verifies` |
| (b) | `nodriver_patch`: **comment out the declaration prepend itself** | **3 failed**, including the one that matters: `test_a_simulated_clean_reinstall_is_repaired_and_then_imports` — "the repair did not restore importability" |
| — | `identity`: `EgressIsolationUnverifiable` returns a "probably fine" proof | **1 failed** — `test_no_proxy_configured_refuses_and_leaves_both_ips_unmeasured`. Exactly one, and the right one |
| — | `identity`: a MEASURED collision raised as `Unverifiable` | **1 failed** — `test_two_measured_and_IDENTICAL_ips_are_a_violation_not_an_unverifiable` |
| (c/d) | `worker_launch`: `env=env` → `env=None`, with and without the worker's own re-check | see below |

**The `env=None` mutation produced the most useful result in the plan.** With only the launcher
mutated, three tests failed — but they failed because the **worker's own re-check fired**, and its
error message named real live credentials the child had inherited from the pytest process:
`CLAUDE_CODE_MESSAGING_TOKEN`, `MEDIA_DB_SECRET_ENTRY`, and eleven others. The defence-in-depth
layer was not theoretical; it caught a real leak the moment the primary control was removed.

Removing **both** controls made the boundary test fail on its own terms —
`the worker subprocess inherited orchestrator credentials: [...]` — which confirms the allowlist is
the load-bearing control and the worker's re-check is genuinely a second one, not the same test
twice.

Removing only the worker's re-check turned three tests red, including
`test_the_startup_order_is_what_the_source_actually_says`. Startup order is asserted **structurally**
(the AST of `_dispatch`, in source order) and **behaviourally** (hand the worker a poisoned
environment *and* an unparseable spec, and require it to complain about the environment). 03-05's
lesson applies: a module tested in isolation looks identical to a wired one in a green suite.

## Deviations from Plan

### Auto-fixed and auto-added

**1. [Rule 2 — Missing critical functionality] Credential artefacts caught by name, not only content**

- **Found during:** Task 2, writing the profile scan.
- **Issue:** the plan specified content matching against configured domains and handles. Chrome's
  `Login Data` and Firefox's `key4.db` / `logins.json` are DPAPI-encrypted, so a content scan reads
  ciphertext, matches nothing, and returns "clean" over a full password store.
- **Fix:** `CREDENTIAL_ARTEFACT_NAMES` — presence of the artefact is the violation. Test:
  `test_a_saved_password_store_is_caught_by_its_name_not_its_content`.
- **Commit:** `d212a73`

**2. [Rule 2 — Missing critical functionality] The unproxied refusal covers every target**

- **Issue:** the plan says the worker refuses to build a browser session "for platform targets".
  REQ-013 says "routed exclusively through a residential proxy pool", with no carve-out — and a
  carve-out for non-platform hosts is exactly where a platform CDN, a shortlink or a redirect chain
  reaches a platform from the unproxied address.
- **Fix:** `browser_proxy_for` refuses for **all** targets when no proxy is configured. The
  platform-host list survives to make the refusal *reason* precise
  (`no_proxy_for_platform_target` vs `no_proxy_configured`); it never grants permission to skip the
  proxy. Both refusals are tested.
- **Commit:** `d212a73`

**3. [Rule 2 — Missing critical functionality] The proxy credential is scrubbed out of failure messages**

- **Issue:** the job spec carries the residential proxy URL including its subscription credential,
  and a worker traceback can echo its own spec into stderr, which the launcher puts into a
  `WorkerFailed` somebody logs.
- **Fix:** `_scrub` removes the userinfo and keeps the host — the credential is the secret, the
  address is the debugging information. Test asserts both halves.
- **Commit:** `32dff51`

**4. [Rule 3 — Blocking] `research_proxy_url` had to join `ops/store_secret.KNOWN`**

- **Issue:** `test_the_known_secret_list_covers_every_entry_constant_in_production` (WR-05) fails on
  any `*_ENTRY` constant in a production package that `--list` does not know about.
- **Fix:** registered, with a description that states plainly it is not yet purchased. `--list`
  reporting it MISSING is the correct answer, not a defect.
- **Commit:** `d212a73`

**5. [Rule 3 — Blocking] `worker_scraper` had to join two drift lists**

- **Issue:** `PRODUCTION_PACKAGES` (test_permission_discipline.py) and the irrelevant-package list
  in `test_no_text_render_bypass.py` both fail on an unlisted top-level package — the same guard
  that fired for `research/` in 04-01.
- **Fix:** both, in the same commit that creates the package, as the plan directs. The render-bypass
  exclusion is grounded on a **checkable** fact rather than an assertion: the worker holds no model
  key and an AST scan proves nothing under the package imports the Agent SDK, so it cannot compose
  a generation prompt even by accident.
- **Commit:** `08e9937`

### Deliberate departures from the plan text

- **`ENVELOPE_KEYS` is `("job", "status", "fetched_at")`, and `results`/`error` are not required
  keys.** A nonzero exit means **stdout is empty**, full stop; the worker never writes both an error
  envelope and a nonzero exit, because that gives a future consumer two ways to learn the same
  failure and the two eventually disagree. Job errors reach the launcher as an exit code plus a
  scrubbed stderr tail.
- **The launcher's timeout / malformed-stdout / nonzero-exit tests inject a `command`** rather than
  the worker growing `sleep` and `emit-garbage` debug jobs. The logic under test lives in the
  launcher, and the worker's diagnostic surface stays at the two jobs the plan sanctions (`probe`,
  `env-echo`).
- **`httpx` is not on the worker's forbidden-import list**, though `psycopg`, `supabase`,
  `claude_agent_sdk`, `anthropic`, `ops.secrets`, `db`, `agents`, `orchestrator`, `publish`,
  `generation`, `notify`, `metrics` and `connectors` all are. An HTTP client is not a privilege, and
  banning it would block 04-04 for no security gain. The banned list is about *credentials and
  persistence*, which is the actual prohibition.

## Evidence discipline — what was measured and what was not

- **`[V]` measured here:** nodriver 0.50.3 fails to import on this venv's Python 3.14.3 with the
  exact `SyntaxError` SPIKE-003 recorded; the one-line latin-1 declaration fixes it; 67 files in the
  installed package, one defective; the repair survives a simulated clean reinstall in subprocesses.
- **`[V]` measured here:** with `env=None`, this project's own subprocess inherits live
  orchestrator credentials. That is not a hypothetical.
- **NOT measured, and not claimed:** any block rate for TikTok or Instagram. SPIKE-003's "90%" is a
  **success rate across 31 heterogeneous targets**, not a block-rate projection for our two, and
  nothing in this plan carries it forward as an expectation.
- **NOT measured, and not claimed:** that camoufox's browser runs. `camoufox` the Python package
  imports; `camoufox fetch` downloads a **patched Firefox binary** and was **not** exercised here.
  Phase 3's `faster-whisper` lesson is recorded at the pin in `requirements.txt`: it installed clean
  on 3.14 and then **segfaulted (exit 139)**, and *a segfault is not an exception*, so a `try/except`
  around a native extension is false comfort. 04-04 owns that fetch and owes it a subprocess
  boundary rather than a fallback.
- **NOT measured:** egress divergence. See clause 1 above.

## Licence record (D-52)

`worker_scraper/nodriver_patch.py` carries the licence note at the modification site, because that
is where the next reader will be standing: **this project modifies nodriver, and nodriver is
AGPL-3.0** — verified two ways, PyPI metadata and GitHub's licence API. D-52 (operator, 2026-09-04)
accepts AGPL: internal tooling, never distributed, no third party interacting with it over a
network, so §13's trigger is not met. The modification is what makes that a real decision rather
than a formality.

**Zendriver stays out on REDUNDANCY, never on licence** — nodriver (patched) plus camoufox already
give two independent detection surfaces, and nothing in this plan needs a third. No new text
claiming a licence contrast was written anywhere. Camoufox's own metadata disagrees with itself
(PyPI MIT, `daijro/camoufox` MPL-2.0); the MIT claim is not quoted.

## REQ-003

This phase puts a browser in the tree, so the invariant is asserted rather than assumed:
`test_REQ_003_the_worker_ships_no_engagement_capability` scans the package for `def like`,
`def follow`, `def comment`, `def dm`, `def reply`. Not disabled, not permission-gated — **absent**.
The worker reads public pages and returns bytes.

## Authentication gates

None. Nothing in this plan needed a login, a token or an operator action. The one thing it needs
that does not exist — a residential proxy — is a **purchase**, and it is recorded as a skip with a
named activation path rather than blocking the plan.

## Known Stubs

None. Every module is production-quality and wired. The two diagnostic jobs (`probe`, `env-echo`)
are not stubs standing in for real ones — they are the boundary's own test surface, and real scrape
jobs arrive in 04-04 alongside the browser code that needs them. `check_egress_isolation` is not a
stub either: it is a complete implementation whose *inputs* do not yet exist, which is why it
refuses instead of returning a placeholder.

## Threat Flags

None beyond the plan's register. `T-04-09` (shared egress) is mitigated as far as it can be without
a proxy and honestly recorded as PARTIAL. `T-04-10` (secret leakage into the worker) is mitigated by
the allowlist plus the worker's re-check plus the AST import ban, all three mutation-verified.
`T-04-11` (nodriver import crash after reinstall) is mitigated by the start-time repair and proven
by the reinstall simulation. `T-04-12` (persistent profile) by the throwaway profile with
`finally` deletion. `T-04-SC` by 04-01's operator sign-off; camoufox's **binary** download is
explicitly deferred to 04-04 with the native-extension suspicion attached.

## What the next plans get

- **04-04** — a worker process to put browser code inside, a `JOBS` table to register real scrape
  jobs in, `ensure_nodriver_importable()` already running before dispatch, `browser_proxy_for` that
  refuses without a proxy, and a throwaway profile per run. The camoufox binary fetch is its call,
  with the segfault warning attached.
- **04-06** — `NO_PROXY_SKIP_REASON` as the exact string to key the phase's REQ-013 status off.
- **The operator** — one decision: buy a small residential proxy allotment, store it under
  `research_proxy_url`, and clause 1 becomes a live assertion with no code change.

## Verification

- Full non-slow suite: **1,692 passed, 0 failed**, 48 deselected (baseline 1,602 / 47).
- `python -c "import worker_scraper.nodriver_patch as p; p.ensure_nodriver_importable(); import nodriver"` → **nodriver OK**, `inspected: 67, repaired: ()`.
- The live egress test reports **SKIPPED** with the no-proxy reason, not FAILED and not passed.
- Five mutations applied, all caught, all reverted. Zero vacuous tests found this plan.
- Cost: **$0.00**. No model call, no paid API, no live external request anywhere in this plan.

## Self-Check: PASSED

All eleven created files verified present on disk. All six commit hashes verified in `git log`:
`eb5bd67`, `08e9937`, `46141e6`, `d212a73`, `1ff3d68`, `32dff51`.
